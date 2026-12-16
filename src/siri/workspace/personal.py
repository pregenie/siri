"""Owner-only encrypted work. No public pool, rewards, reputation or verifier votes."""

from __future__ import annotations

import base64
import re
import time

from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy.orm import Session

from siri.identity.records import Data, fields, require, sha, verify
from siri.identity.service import Principal, items, put
from siri.node.network import verify as verify_connection
from siri.storage.models import WorkspaceItem

OPS = {
    "personal-offer",
    "personal-list",
    "personal-send",
    "personal-take",
    "personal-finish",
    "personal-check",
    "personal-cancel",
    "personal-stop",
}
SCOPE = "personal.compute"
OFFER = "private-worker"
JOB = "private-work"
LABEL = r"[a-z][a-z0-9_-]{0,39}"


def _validate_key(value: str) -> None:
    require(isinstance(value, str) and re.fullmatch("04[0-9a-f]{128}", value), "Invalid public key")
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(value))


def _signed(p: Principal, packet: Data, activity: str, now: int) -> Data:
    body = verify(packet, p.device, "siri.personal." + activity + ".v1")
    common = ["purpose", "owner", "ledger", "head", "expires", "key"]
    if activity == "offer":
        fields(body, *common, "tasks")
        tasks = body["tasks"]
        require(
            isinstance(tasks, list)
            and 1 <= len(tasks) <= 12
            and all(isinstance(k, str) and re.fullmatch(LABEL, k) for k in tasks),
            "Unknown task",
        )
    else:
        fields(body, *common, "id", "task", "peer", "iv", "data")
        require(
            isinstance(body["id"], str)
            and re.fullmatch("[0-9a-f]{32}", body["id"])
            and isinstance(body["task"], str)
            and re.fullmatch(LABEL, body["task"])
            and isinstance(body["peer"], str)
            and re.fullmatch("[0-9a-f]{64}", body["peer"])
            and body["peer"] != p.device
            and isinstance(body["iv"], str)
            and re.fullmatch("[0-9a-f]{24}", body["iv"])
            and isinstance(body["data"], str)
            and 17 <= len(base64.b64decode(body["data"], validate=True)) <= 262144,
            "Invalid encrypted work",
        )
    require(
        body["owner"] == p.owner
        and body["ledger"] == p.ledger
        and body["head"] == p.proof["body"]["head"]
        and type(body["expires"]) is int
        and now < body["expires"] <= now + 900,
        "Stale or foreign work",
        "stale",
    )
    _validate_key(body["key"])
    return body


def _current(db: Session, p: Principal, d: Data, now: int) -> bool:
    public = d["device"]
    grant = p.state["devices"].get(public)
    if not (
        grant
        and grant["audience"] == p.ledger
        and grant["expires"] > now
        and SCOPE in grant["scopes"]
        and d["head"] == p.proof["body"]["head"]
        and d["until"] > now
    ):
        return False
    try:
        verify_connection(db, "workspace", p.ledger, public)
    except PermissionError:
        return False
    return True


def withdraw(db: Session, p: Principal) -> None:
    """Stop offering and cancel unfinished work. A sealed result belongs to its requester."""
    for item in items(db, OFFER, p.owner) + items(db, JOB, p.owner):
        data = item.data
        # A one-shot worker signs out immediately after depositing its answer. Keep
        # that reply until collection or expiry. Retrieval rechecks both grants.
        if data.get("sender") == p.device or (
            data["device"] == p.device and not data.get("result")
        ):
            db.delete(item)
    db.flush()


def route(db: Session, p: Principal, op: str, args: Data) -> Data:
    p.scope(SCOPE)
    now = int(time.time())
    head = p.proof["body"]["head"]
    if op == "personal-stop":
        fields(args)
        withdraw(db, p)
        return {"stopped": True}
    workers: dict[str, WorkspaceItem] = {}
    for w in items(db, OFFER, p.owner):
        d = w.data
        if _current(db, p, d, now) and d["packet"]["body"]["expires"] > now:
            workers[d["device"]] = w
        else:
            db.delete(w)
    jobs: dict[str, WorkspaceItem] = {}
    for j in items(db, JOB, p.owner):
        d = j.data
        if (
            d["until"] <= now
            or d["head"] != head
            or d["sender"] not in p.state["devices"]
            or (d["device"] not in workers and not d.get("result"))
        ):
            db.delete(j)
        else:
            jobs[d["id"]] = j
    db.flush()
    worker = workers.get(p.device)
    if op == "personal-offer":
        fields(args, "offer")
        body = _signed(p, args["offer"], "offer", now)
        if worker:
            require(
                worker.data["packet"]["body"]["key"] == body["key"], "Stop the old worker first"
            )
        offer = {
            "device": p.device,
            "head": head,
            "until": now + 30,
            "packet": args["offer"],
            "served": worker.data["served"] if worker else 0,
        }
        if worker:
            worker.data = offer
        else:
            put(db, OFFER, [p.owner, p.device], p.owner, offer)
        return {"ready": True}
    if op == "personal-list":
        fields(args)
        busy = {j.data["device"] for j in jobs.values() if not j.data.get("result")}
        return {
            "workers": [
                {"offer": w.data["packet"], "busy": key in busy, "until": w.data["until"]}
                for key, w in sorted(workers.items(), key=lambda v: v[1].data["served"])
            ]
        }
    if op == "personal-send":
        fields(args, "packet", "offer")
        body = _signed(p, args["packet"], "request", now)
        target = workers.get(body["peer"])
        require(
            target
            and sha(target.data["packet"]) == args["offer"]
            and body["task"] in target.data["packet"]["body"]["tasks"],
            "Device no longer offers this task",
            "stale",
        )
        assert target
        require(
            not any(
                j.data["device"] == body["peer"] and not j.data.get("result") for j in jobs.values()
            ),
            "Device busy",
            "stale",
        )
        require(
            sum(j.data["sender"] == p.device for j in jobs.values()) < 32, "Too many pending jobs"
        )
        ident = body["id"]
        put(db, "private-receipt", [p.owner, ident], p.owner, {"at": now})
        put(
            db,
            JOB,
            [p.owner, ident],
            p.owner,
            {
                "id": ident,
                "sender": p.device,
                "head": head,
                "device": body["peer"],
                "packet": args["packet"],
                "until": min(now + 300, body["expires"]),
                "targetKey": target.data["packet"]["body"]["key"],
                "taken": False,
            },
        )
        target.data = {**target.data, "served": target.data["served"] + 1}
        return {"id": ident}
    if op == "personal-take":
        fields(args)
        require(worker, "Start this worker again", "stale")
        assert worker
        worker.data = {**worker.data, "until": now + 30}
        for job in jobs.values():
            d = job.data
            if d["device"] != p.device or d.get("result"):
                continue
            if not _current(db, p, {**d, "device": d["sender"]}, now):
                db.delete(job)
                continue
            if d["taken"]:
                return {"running": d["id"]}
            job.data = {**d, "taken": True}
            return {"running": d["id"], "packet": d["packet"]}
        return {"running": ""}
    if op == "personal-finish":
        fields(args, "packet")
        response = _signed(p, args["packet"], "result", now)
        current = jobs.get(response["id"])
        require(current and worker, "Expired job", "stale")
        assert current
        d = current.data
        require(
            d["device"] == p.device
            and d["taken"]
            and not d.get("result")
            and response["peer"] == d["sender"]
            and response["key"] == d["targetKey"]
            and response["task"] == d["packet"]["body"]["task"]
            and _current(db, p, {**d, "device": d["sender"]}, now),
            "Mismatched work",
        )
        current.data = {**d, "packet": None, "result": args["packet"]}
        return {"finished": True}
    fields(args, "id")
    current = jobs.get(args["id"])
    if not current:
        return {"state": "unavailable"}
    d = current.data
    require(d["sender"] == p.device, "Unknown work")
    if op == "personal-cancel":
        db.delete(current)
        return {"state": "cancelled"}
    if d.get("result"):
        if not _current(db, p, d, now):
            db.delete(current)
            return {"state": "unavailable"}
        return {"state": "complete", "packet": d["result"]}
    return {"state": "running" if d["taken"] else "waiting"}
