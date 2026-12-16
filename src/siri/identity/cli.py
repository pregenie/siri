"""Offline-first terminal. No secret flags, shell interpolation or persisted unlocked token."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from getpass import getpass
from pathlib import Path

import typer

from siri.config import get_settings
from siri.identity import pairing, vault
from siri.identity.records import Data, Denied, authority, require, sha, sign, strict
from siri.identity.service import Commands, signed_request


def emit(data: Data) -> None:
    typer.echo(json.dumps(data, ensure_ascii=True, sort_keys=True))


def password(label: str = "Device passphrase", fresh: bool = False) -> str:
    value = getpass(label + ": ")
    if fresh:
        require(getpass("Repeat passphrase: ") == value, "Passphrases differ")
    return value


def read(path: Path | None) -> Data:
    require(path, "Specify --file", "invalid")
    assert path
    return strict(path.read_bytes(), 8 * 1024 * 1024)


def persist(path: Path, profile: Data, secret: str, replace: bool = False) -> None:
    envelope = vault.seal(profile, secret, "device")
    require(vault.unseal(envelope, secret, "device") == profile, "Restart verification failed")
    vault.write(path, envelope, replace=replace)


def run(
    op: str, home: Path, file: Path | None, out: Path | None, expected: str, label: str
) -> Data:
    path = home / "device.json"
    if op == "origin-init":
        require(out, "Specify the local inventory key file with --out")
        assert out
        private = vault.seed()
        vault.write(out, {"inventory_seed": private})
        return {"inventory_public": vault.key(private).public_key_hex}
    if op == "draft":
        draft = read(file)
        require(out, "Specify a new output path")
        assert out
        vault.write(out, draft)
        return {"draft": "private"}
    if op == "lock":
        return {"locked": True, "scope": "Each invocation closes its own session"}
    if op == "verify":
        state = vault.check(
            vault.unseal(read(file), password("Kit passphrase"), "owner-kit"), expected
        )
        return {"owner": state["owner"], "verified": True}
    if op == "respond":
        require(out, "Specify --out")
        assert out
        device, response = pairing.respond(read(file))
        persist(
            home / "request.json",
            {"device": device, "inv": response["body"]["invitation"]},
            password(fresh=True),
        )
        vault.write(out, response)
        return {"compare": sha(response)[:12]}
    if op == "finish":
        secret = password()
        request = vault.unseal(read(home / "request.json"), secret, "device")
        chain = read(file)["chain"]
        state = authority(chain)
        require(
            sha(chain[-2]) == request["inv"]["body"]["head"]
            and state["owner"] == request["inv"]["body"]["owner"]
            and vault.key(request["device"]).public_key_hex in state["devices"],
            "Not approved",
        )
        persist(path, {"chain": chain, "label": label, "device": request["device"]}, secret)
        return {"owner": state["owner"]}
    if op in {"create", "restore"}:
        # Recovery verifies the kit before any ledger access.
        if op == "restore":
            profile = vault.restore(read(file), password("Kit passphrase"), expected, "offline")
        else:
            profile = vault.create(label, "offline")
        persist(path, profile, password(fresh=True))
        return {
            "owner": authority(profile["chain"])["owner"],
            "locked": True,
            "next": "Use identity authorize to approve this local ledger",
        }
    require(path.is_file(), "No local device vault", "unauthenticated")
    secret = password()
    profile = vault.unseal(read(path), secret, "device")
    state = authority(profile["chain"])
    device = vault.key(profile["device"]).public_key_hex
    require(device in state["devices"], "Revoked device")
    if op in {"optional-link", "optional-check", "optional-unlink"}:
        require(profile.get("root"), "Owner device only")
        if op == "optional-unlink":
            profile.pop("provider", None)
        else:
            from siri.identity.optional_oidc import browser_sign_in

            config = read(file)
            emit({"issuer": config["issuer"], "scope": "openid", "client": config["client"]})
            require(typer.confirm("Open this optional provider?", default=False), "Canceled")
            verified = browser_sign_in(config)
            if op == "optional-check":
                require(profile.get("provider") == verified, "No matching device link")
                return {"known_device": True, "owner": state["owner"]}
            require(not profile.get("provider"), "Unlink before replacing the optional provider")
            profile["provider"] = verified
        persist(path, profile, secret, True)
        return {"optional_link": bool(profile.get("provider"))}
    if op in {"show", "unlock", "list"}:
        return {"state": state, "device": device, "session": "closed after this operation"}
    if op == "backup":
        require(profile.get("root") and out, "Owner and --out required")
        assert out
        kit = password("Kit passphrase", fresh=True)
        require(kit != secret, "Use a separate kit passphrase")
        vault.write(out, vault.backup(profile, kit))
        return {"owner": state["owner"], "backup": "encrypted"}
    if op in {"invite", "invite-private"}:
        require(profile.get("root") and out, "Owner and --out required")
        assert out
        vault.write(
            out,
            pairing.invite(
                profile, state["devices"][device]["audience"], personal=op == "invite-private"
            ),
        )
        return {"invitation": "created", "expires_in": 300}
    commands = Commands(get_settings().resolved_database_url())
    ledger = commands.ledger
    if op in {"rotate", "revoke", "approve", "authorize", "reconcile"}:
        require(profile.get("root"), "Owner only")
        devices = dict(state["devices"])
        require(not state["pending"] or op == "reconcile", "Reconcile first", "stale")
        if op == "approve":
            require(out, "Specify --out")
            assert out
            profile = pairing.approve(profile, read(file), typer.prompt("Comparison code"))
        else:
            if op == "revoke":
                require(expected in devices and expected != device, "Check the device fingerprint")
                del devices[expected]
            if op == "reconcile":
                require(state["pending"], "No pending recovery")
                from siri.identity.service import row

                with commands.factory() as db:
                    head = row(db, "head", state["owner"])
                    require(
                        head
                        and not head.data.get("frozen")
                        and head.data["digest"] == sha(profile["chain"][-2]),
                        "No matching head at this node",
                        "stale",
                    )
            if op in {"authorize", "reconcile"}:
                require(
                    typer.confirm("Bind read access to " + ledger + "?", default=False), "Canceled"
                )
                from siri.identity.records import READ

                scopes = list(READ)
                for scope in (
                    "inputs.send",
                    "market.list",
                    "market.order",
                    "resources.offer",
                    "research.read",
                    "personal.compute",
                ):
                    if typer.confirm("Grant " + scope + "?", default=False):
                        scopes.append(scope)
                devices[device] = vault.grant(profile["label"], scopes, ledger)
            profile = vault.advance(
                profile, devices, rotate=op == "rotate", revoke=[expected] if op == "revoke" else []
            )
        persist(path, profile, secret, True)
        if op == "approve" and out:
            vault.write(out, {"chain": profile["chain"]})
        state = authority(profile["chain"])
        if state["devices"][device]["audience"] != ledger:
            return {"owner": state["owner"], "epoch": state["epoch"], "node": "pending"}
        op = "me"
    sid = commands.execute(signed_request(profile, ledger, "unlock", {}))["session"]

    def execute(name: str, args: Data) -> Data:
        return commands.execute(signed_request(profile, ledger, name, args, sid=sid), via_node=True)

    try:
        if op == "shell":
            while True:
                cmd = typer.prompt("siri").strip()
                if cmd in {"/exit", "/lock"}:
                    break
                entry = {
                    "/credits": "statement",
                    "/market": "market",
                    "/sensors": "inputs",
                    "/jobs": "jobs",
                    "/orders": "orders",
                    "/id": "me",
                    "/audit": "audit",
                }.get(cmd)
                emit(
                    execute(entry, {})
                    if entry
                    else {"commands": "/credits /market /sensors /jobs /orders /id /audit /lock"}
                )
            return {"locked": True}
        args = read(file) if file else {}
        if op == "feed-export":
            require(out, "Specify the export file with --out")
            assert out
            preview = execute("feed-preview", args)
            emit(preview)
            require(typer.confirm("Sign this discovery projection?", default=False), "Canceled")
            delta = execute(
                op, {**args, "signature": sign(vault.key(profile["device"]), preview["body"])}
            )
            vault.write(out, delta)
            return {"exported": len(delta["updates"])}
        if op == "link":
            require(profile.get("root"), "Owner required")
            args = {
                "member": args["body"]["member"],
                "proof": args,
                "consent": sign(vault.key(profile["root"]), args["body"]),
            }
        if op in {"offer", "counter", "accept", "decline"}:
            args = {"action": op, "terms": args}
            op = "round"
        if op == "confirm":
            import secrets
            import time

            from siri.identity.records import fields

            fields(args, "order")
            review = execute("review", args)
            require(
                profile.get("root")
                and review["checkout"]
                and "market.spend" in state["devices"][device]["scopes"],
                "Independent review required. Real checkout disabled",
            )
            terms = review["terms"]
            until = min(int(time.time()) + 90, terms["listing"]["expires"])
            emit(review)
            require(
                typer.confirm(
                    "Sign this test debit to " + terms["listing"]["seller"] + "?", default=False
                ),
                "Canceled",
            )
            require(password() == secret and time.time() < until, "Fresh owner proof required")
            args = {
                **args,
                "debit": sign(
                    vault.key(profile["root"]),
                    {
                        "purpose": "siri.debit.v1",
                        "terms": terms,
                        "head": sha(profile["chain"][-1]),
                        "device": device,
                        "nonce": secrets.token_hex(18),
                        "expires": until,
                        "available": review["available"],
                    },
                ),
            }
            op = "settle"
        if op in {"publish", "withdraw", "round", "delivery", "sync", "link", "capture", "panel"}:
            emit({"operation": op, "ledger": ledger, "review": args})
            require(typer.confirm("Authorize exactly this operation?", default=False), "Canceled")
        if op in {"limits", "withdraw-device"}:
            require(profile.get("root"), "Owner approval required")
            emit(args)
            require(
                typer.confirm("Change the device contribution policy?", default=False), "Canceled"
            )
        result = execute(op, args)
        if out:
            signed = sign(
                vault.key(profile["device"]),
                {"purpose": "siri.export.v1", "ledger": ledger, "result": result},
            )
            vault.write(out, signed)
        return result
    finally:
        execute("lock", {})


def command(op: str) -> Callable[..., None]:
    def invoke(
        file: Path | None = None,
        out: Path | None = None,
        expected: str = "",
        label: str = "Local device",
        home: Path | None = None,
    ) -> None:
        try:
            emit(
                run(
                    op,
                    home or Path(os.getenv("SIRI_VAULT", str(Path.home() / ".siri"))),
                    file,
                    out,
                    expected,
                    label,
                )
            )
        except Denied as e:
            emit({"error": e.code, "message": str(e)})
            raise typer.Exit(
                {
                    "unauthenticated": 3,
                    "unauthorized": 4,
                    "stale": 5,
                    "insufficient": 6,
                    "conflict": 7,
                    "unreachable": 8,
                }.get(e.code, 2)
            ) from e
        except (KeyError, ValueError, PermissionError, OSError, TypeError, AttributeError) as e:
            emit({"error": "invalid", "message": "Check file, permission, destination and proof"})
            raise typer.Exit(2) from e

    return invoke


def install(app: typer.Typer) -> None:
    groups = {
        "identity": "create show unlock lock backup verify restore "
        "authorize reconcile rotate link audit optional-link optional-check optional-unlink",
        "device": (
            "list invite invite-private respond approve finish revoke jobs resources "
            "limits withdraw-device"
        ),
        "credits": "statement",
        "market": "draft publish withdraw orders offer counter accept "
        "decline review confirm receipt delivery sync origin-init feed-export",
        "sensors": "capture panel coverage",
    }
    aliases = {
        "credits": {"show": "statement"},
        "market": {"search": "market"},
        "sensors": {"list": "inputs", "define": "capture"},
        "device": {"pair": "invite"},
    }
    for name, ops in groups.items():
        sub = typer.Typer(
            help="Private SIRI "
            + name
            + " operations. Use --file for a public request or encrypted kit."
        )
        for op in ops.split():
            sub.command(op)(command(op))
        for label, target in aliases.get(name, {}).items():
            sub.command(label)(command(target))
        app.add_typer(sub, name=name)
    app.command("shell", help="Unlock one interactive local workspace session.")(command("shell"))
