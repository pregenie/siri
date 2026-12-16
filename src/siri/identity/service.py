"""Single command boundary for the local CLI and the browser. All arguments are signed."""

from __future__ import annotations

import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from siri.exchange.settlement import identity, serialize
from siri.identity.records import Data, Denied, authority, fields, require, sha, sign, verify
from siri.identity.vault import key
from siri.storage.database import create_session_factory
from siri.storage.models import WorkspaceItem
from siri.storage.participation import DeviceRisk


def row(session: Session, kind: str, *parts: str) -> WorkspaceItem | None:
    return session.get(WorkspaceItem, (kind, sha({"id": list(parts)})))


def put(session: Session, kind: str, parts: list[str], subject: str, data: Data) -> WorkspaceItem:
    require(row(session, kind, *parts) is None, "Record already exists", "conflict")
    obj = WorkspaceItem(kind=kind, key=sha({"id": parts}), subject=subject, data=data)
    session.add(obj)
    session.flush()
    return obj


def items(session: Session, kind: str, subject: str | None = None) -> list[WorkspaceItem]:
    query = select(WorkspaceItem).where(WorkspaceItem.kind == kind)
    if subject is not None:
        query = query.where(WorkspaceItem.subject == subject)
    return list(session.scalars(query.order_by(WorkspaceItem.created_at, WorkspaceItem.key)))


@dataclass
class Principal:
    owner: str
    device: str
    grant: Data
    state: Data
    proof: Data
    ledger: str

    def scope(self, s: str) -> None:
        require(s in self.grant["scopes"], "Grant lacks " + s)
        if self.state["pending"] and s not in {
            "jobs.read",
            "profile.read",
            "sensors.local",
            "workspace.write",
        }:
            raise Denied("Recovery reconciliation pending", "stale")

    def member(self, db: Session) -> str:
        self.scope("accounts.read")
        link = row(db, "membership", self.ledger, self.owner)
        require(link, "No independently proven membership on this ledger")
        assert link
        member = str(link.data["member"])
        require(identity(db, member).public_key_hex == link.data["key"], "Membership key changed")
        return member


def signed_request(
    profile: Data, ledger: str, op: str, args: Data, *, sid: str = "", nonce: str = ""
) -> Data:
    state = authority(profile["chain"])
    request = {
        "purpose": "siri.command.v1",
        "op": op,
        "args": args,
        "owner": state["owner"],
        "head": sha(profile["chain"][-1]),
        "audience": ledger,
        "expires": int(time.time()) + 90,
        "session": sid,
        "nonce": nonce or secrets.token_hex(18),
    }
    return {"chain": profile["chain"], "proof": sign(key(profile["device"]), request)}


def monitor_device(
    db: Session, public: str, now: int, op: str, previous: WorkspaceItem | None, proof: Data
) -> None:
    """Only count authenticated requests. Allow safe withdrawal and locking."""
    if op in {"lock", "withdraw-device", "personal-stop"}:
        return
    risk = db.get(DeviceRisk, public)
    if risk is None:
        risk = DeviceRisk(public=public, window=now, commands=0, suspended=False, reason="")
        db.add(risk)
    require(not risk.suspended, "Device quarantined. Recover with a separate key", "conflict")
    if now - risk.window >= 60:
        risk.window, risk.commands = now, 0
    if not previous:
        risk.commands += 1
    conflict = previous is not None and previous.data["digest"] != sha(proof)
    if conflict or risk.commands > 120:
        risk.suspended = True
        risk.window = now
        risk.reason = "Operation ID conflict" if conflict else "Device request burst"
        reason = risk.reason
        db.commit()
        raise Denied(reason, "conflict")


class Commands:
    def __init__(self, database_url: str, *, checkout: bool = False):
        self.factory = create_session_factory(database_url)
        self.checkout = checkout
        self.network_views: dict[str, Callable[[], Data]] = {}
        self.trusted: set[tuple[str, str]] = set()
        from siri.identity.records import strict

        self.origins: dict[str, str] = {}
        self.inventory_signer = None
        if trust := os.environ.get("SIRI_CATALOG_TRUST"):
            pins = strict(Path(trust).read_bytes())
            require(
                all(isinstance(pk, str) and len(bytes.fromhex(pk)) == 32 for pk in pins.values()),
                "Invalid origin pins",
            )
            self.origins = pins
        if pem := os.environ.get("SIRI_INVENTORY_KEY"):
            path = Path(pem)
            require(
                path.is_file() and not path.stat().st_mode & 0o077, "Private inventory key required"
            )
            config = strict(path.read_bytes())
            fields(config, "inventory_seed")
            self.inventory_signer = key(config["inventory_seed"])
        with self.factory.begin() as db:
            serialize(db)
            setting = row(db, "schema", "community-v1")
            if not setting:
                setting = put(
                    db,
                    "schema",
                    ["community-v1"],
                    "local",
                    {"ledger": secrets.token_hex(16), "version": 1},
                )
            self.ledger = str(setting.data["ledger"])

    def execute(self, request: Data, *, via_node: bool = False, private_only: bool = False) -> Data:
        fields(request, "chain", "proof")
        chain = request["chain"]
        state = authority(chain)
        proof = request["proof"]
        cmd = verify(proof, purpose="siri.command.v1")
        fields(
            cmd, "purpose", "op", "args", "owner", "head", "audience", "expires", "nonce", "session"
        )
        now = int(time.time())
        device = proof["public"]
        owner = state["owner"]
        grant = state["devices"].get(device)
        require(
            cmd["owner"] == owner
            and cmd["head"] == sha(chain[-1])
            and grant
            and now < grant["expires"]
            and device not in state["revoked"],
            "Stale or revoked device",
            "stale",
        )
        require(grant["audience"] == self.ledger == cmd["audience"], "Wrong ledger")
        require(
            type(cmd["expires"]) is int
            and now < cmd["expires"] <= now + 120
            and isinstance(cmd["nonce"], str)
            and 24 <= len(cmd["nonce"]) <= 96,
            "Expired proof",
            "stale",
        )
        p = Principal(owner, device, grant, state, proof, self.ledger)
        op, args = cmd["op"], cmd["args"]
        require(
            isinstance(op, str) and isinstance(args, dict) and isinstance(cmd["session"], str),
            "Malformed operation",
            "invalid",
        )
        with self.factory.begin() as db:
            serialize(db)
            if private_only and op == "unlock":
                from siri.node.network import verify as verify_connection

                try:
                    verify_connection(db, "workspace", self.ledger, device)
                except PermissionError as exc:
                    raise Denied("Device verification is required for this node.") from exc
            head = row(db, "head", owner)
            # A restored kit can only extend the exact, previously observed ledger history.
            # Never adopt an older branch or freeze a current account on a stale recovery.
            if head is None or head.data.get("digest") != cmd["head"]:
                new_events = chain[head.data["length"] if head else 0 :]
                if state["pending"] or any(e["body"].get("pending") for e in new_events):
                    require(
                        head
                        and new_events
                        and not head.data.get("frozen")
                        and new_events[0]["body"]["previous"] == head.data["digest"]
                        and new_events[0]["body"]["pending"],
                        "Recovery needs current ledger history",
                        "stale",
                    )
                    link = row(db, "membership", self.ledger, owner)
                    if link:
                        require(
                            identity(db, link.data["member"]).public_key_hex == link.data["key"],
                            "Membership changed",
                        )
            if head:
                require(
                    not head.data.get("frozen"),
                    "Conflicting history. Reconciliation required",
                    "conflict",
                )
                length = head.data["length"]
                require(len(chain) >= length, "Earlier authority rejected", "stale")
                if sha(chain[length - 1]) != head.data["digest"]:
                    head.data = {**head.data, "frozen": True}
                    db.commit()
                    raise Denied("Conflicting signed heads", "conflict")
            else:
                require(op == "unlock", "Prove device possession first", "unauthenticated")
                head = put(db, "head", [owner], owner, {})
            if head.data.get("digest") != cmd["head"]:
                require(op == "unlock", "Reopen after authority change", "stale")
                for event in chain[head.data.get("length", 0) :]:
                    put(db, "authority", [owner, str(event["body"].get("epoch", 0))], owner, event)
                head.data = {"length": len(chain), "digest": cmd["head"]}
            nonce = [owner, device, cmd["nonce"]]
            prev = row(db, "operation", *nonce)
            monitor_device(db, device, now, op, prev, proof)
            if prev:
                require(op != "unlock", "Replayed unlock", "stale")
            if op == "unlock":
                fields(args)
                p.scope("profile.read")
                sid = secrets.token_hex(20)
                until = min(grant["expires"], now + 900)
                put(
                    db,
                    "session",
                    [sid],
                    owner,
                    {"device": device, "expires": until, "head": cmd["head"]},
                )
                result = {
                    "session": sid,
                    "expires": until,
                    "owner": owner,
                    "grant": grant,
                    "epoch": state["epoch"],
                }
            else:
                active = row(db, "session", cmd["session"])
                require(
                    active
                    and active.subject == owner
                    and active.data["device"] == device
                    and active.data["head"] == cmd["head"]
                    and active.data["expires"] > now,
                    "Unlock this device",
                    "unauthenticated",
                )
                assert active
                if (
                    via_node or op == "investigate" or op.startswith(("message-", "personal-"))
                ) and op not in {"lock", "personal-stop"}:
                    from siri.node.network import verify as verify_connection

                    try:
                        verify_connection(db, "workspace", self.ledger, device)
                    except PermissionError as exc:
                        raise Denied("This device needs current independent verification.") from exc
                if prev:
                    require(
                        op in {"settle", "round", "delivery", "publish"},
                        "Replayed operation",
                        "stale",
                    )
                    p.member(db)
                    return dict(prev.data["result"])
                if op == "lock":
                    fields(args)
                    from siri.workspace.personal import withdraw

                    withdraw(db, p)
                    db.delete(active)
                    result = {"locked": True}
                else:
                    result = self.dispatch(db, p, op, args)
            put(
                db,
                "operation",
                nonce,
                owner,
                {
                    "digest": sha(proof),
                    "op": op,
                    "result": result if op in {"settle", "round", "delivery", "publish"} else None,
                },
            )
        if op == "investigate":
            from siri.workspace.research import investigate

            return investigate(args["kind"], args["query"])
        if op in {"message-send", "message-poll"} and result.pop("_forward", False):
            from siri.identity.messages import forward

            return forward(args["document"], result)
        return result

    def dispatch(self, db: Session, p: Principal, op: str, args: Data) -> Data:
        from siri.exchange.workspace import OPS, trade
        from siri.workspace.personal import OPS as PRIVATE_OPS
        from siri.workspace.personal import route as route_private

        if op in PRIVATE_OPS:
            return route_private(db, p, op, args)
        if op in {"message-connect", "message-block", "message-send", "message-poll"}:
            from siri.identity.messages import dispatch

            return dispatch(db, p, op, args)
        if op in OPS:
            return trade(db, p, op, args, self)
        if op == "investigate":
            fields(args, "kind", "query")
            p.scope("research.read")
            p.scope("inputs.send")
            return {}
        if op == "verify-provider":
            import httpx

            from siri.node.network import service_access

            fields(args, "url")
            p.scope("workspace.write")
            require(
                args["url"] in {"https://cdn.jsdelivr.net", "https://huggingface.co"},
                "Unknown provider",
            )
            try:
                service_access(args["url"])
            except httpx.HTTPError as exc:
                raise Denied("Provider is unverified") from exc
            return {"verified": True}
        if op == "node-chat":
            from pydantic import TypeAdapter

            from siri.live.schema import Name, Question

            p.scope("inputs.send")
            fields(args, "room", "item")
            TypeAdapter(Name).validate_python(args["room"])
            item = Question.model_validate(args["item"])
            require(item.source == "workspace-chat", "Invalid chat source")
            return args
        if op == "network-view":
            fields(args, "view")
            name = args["view"]
            require(isinstance(name, str) and name in self.network_views, "Unknown view")
            p.scope("research.read" if name == "learning" else "inputs.send")
            return self.network_views[name]()
        if op == "guide-status":
            from siri.identity.local_status import status

            return status(db, p, args)
        if op == "capability-plan":
            from siri.identity.capability_plan import plan

            return plan(db, p, args)
        if op in {"resources", "limits", "withdraw-device"}:
            from siri.identity.contributions import resources

            return resources(db, p, op, args)
        if op == "statement":
            from siri.exchange.statements import statement

            return statement(db, p, args)
        if op == "jobs":
            from siri.exchange.statements import jobs

            fields(args)
            p.scope("jobs.read")
            link = row(db, "membership", self.ledger, p.owner)
            if not link:
                return {"jobs": []}
            require(
                identity(db, link.data["member"]).public_key_hex == link.data["key"], "Key changed"
            )
            return {"jobs": jobs(db, link.data["member"])}
        if op in {"inputs", "panel", "capture", "coverage"}:
            from siri.observations.registry import register

            return register(db, p, op, args)
        if op == "me":
            fields(args)
            p.scope("profile.read")
            return {
                "owner": p.owner,
                "device": p.device,
                "state": p.state,
                "ledger": self.ledger,
                "checkout": self.checkout,
                "linked": bool(row(db, "membership", self.ledger, p.owner)),
            }
        if op == "audit":
            fields(args)
            p.scope("workspace.write")
            return {
                "events": [
                    {"op": r.data["op"], "at": r.created_at.isoformat()}
                    for r in items(db, "operation", p.owner)[-50:]
                ]
            }
        if op == "link":
            p.scope("accounts.read")
            fields(args, "member", "consent", "proof")
            member = args["member"]
            pinned = identity(db, member)
            payload = {
                "purpose": "siri.membership.v1",
                "owner": p.owner,
                "ledger": self.ledger,
                "member": member,
                "key": pinned.public_key_hex,
            }
            require(
                verify(args["proof"], pinned.public_key_hex, payload["purpose"]) == payload
                and verify(args["consent"], p.state["root"], payload["purpose"]) == payload,
                "Proof of prior control and fresh owner authorization required",
            )
            put(db, "membership", [self.ledger, p.owner], p.owner, payload)
            put(db, "member", [self.ledger, member], p.owner, args)
            return {"member": member}
        raise Denied("Unsupported operation", "invalid")


def install(app: FastAPI, commands: Commands, *, private_origin: str = "") -> None:
    from siri.live.api import local_only
    from siri.workspace import personal

    def permitted(request: Request) -> bool:
        if not private_origin:
            return local_only(request)
        h = request.headers
        return (
            request.url.scheme == "https"
            and private_origin == "https://" + h.get("host", "")
            and h.get("origin", private_origin) == private_origin
            and h.get("sec-fetch-site", "same-origin") in {"same-origin", "none"}
        )

    @app.get("/api/v2/status")
    async def status(request: Request) -> JSONResponse:
        if not permitted(request):
            return JSONResponse({"error": "unauthorized"}, 403)
        return JSONResponse(
            {"ledger": commands.ledger, "checkout": commands.checkout},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v2/listings")
    def listings() -> JSONResponse:
        # Even public discovery needs a signed, current market.read session.
        return JSONResponse({"error": "Use the signed market command."}, 401)

    @app.post("/api/v2/command")
    async def command(request: Request) -> JSONResponse:
        from starlette.concurrency import run_in_threadpool

        from siri.identity.records import strict

        h = request.headers
        if (
            not permitted(request)
            or h.get("x-siri-workspace") != "1"
            or h.get("content-type") != "application/json"
        ):
            return JSONResponse({"error": "unauthorized"}, 403)
        length = h.get("content-length", "")
        if (
            not length.isdecimal()
            or len(length) > 6
            or int(length) > 524288
            or "transfer-encoding" in h
        ):
            return JSONResponse({"error": "invalid"}, 413)
        try:
            parsed = strict(await request.body())
            if private_origin:
                require(
                    parsed["proof"]["body"]["op"] in personal.OPS | {"unlock", "lock", "me"},
                    "Only personal device operations are enabled on this origin.",
                )
            result = await run_in_threadpool(
                commands.execute, parsed, via_node=True, private_only=bool(private_origin)
            )
            return JSONResponse(result, headers={"Cache-Control": "no-store"})
        except Denied as e:
            return JSONResponse(
                {"error": e.code, "message": str(e)},
                {
                    "unauthenticated": 401,
                    "unauthorized": 403,
                    "stale": 409,
                    "conflict": 409,
                    "insufficient": 422,
                    "unreachable": 503,
                }.get(e.code, 400),
            )
        except (TypeError, ValueError, KeyError, AttributeError, PermissionError, RecursionError):
            return JSONResponse(
                {"error": "invalid", "message": "Invalid or unapproved record"}, 400
            )
