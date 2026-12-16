"""Opt-in personal worker for an enrolled laptop or server. No public-pool operations."""

from __future__ import annotations

import base64
import json
import math
import os
import re
import secrets
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from getpass import getpass
from importlib.metadata import entry_points
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from siri.identity import vault
from siri.identity.records import (
    Data,
    Denied,
    authority,
    fields,
    require,
    sha,
    sign,
    strict,
    verify,
)
from siri.identity.service import signed_request
from siri.node.network import external_session
from siri.workspace.personal import LABEL, SCOPE

Handler = Callable[[Any], Any]
Transport = Callable[[Data], Data]


def public(key: ec.EllipticCurvePrivateKey) -> str:
    return (
        key.public_key()
        .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        .hex()
    )


def _derive(key: ec.EllipticCurvePrivateKey, peer: str, record: Data) -> AESGCM:
    shared = key.exchange(
        ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(peer))
    )
    k = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=bytes.fromhex(record["id"]),
        info=record["purpose"].encode(),
    ).derive(shared)
    return AESGCM(k)


def seal(
    profile: Data,
    key: ec.EllipticCurvePrivateKey,
    device: str,
    remote_key: str,
    task: str,
    ident: str,
    payload: Any,
    *,
    result: bool,
) -> Data:
    state = authority(profile["chain"])
    sender = vault.key(profile["device"])
    action = "result" if result else "request"
    body: Data = {
        "purpose": f"siri.personal.{action}.v1",
        "owner": state["owner"],
        "head": sha(profile["chain"][-1]),
        "ledger": state["devices"][sender.public_key_hex]["audience"],
        "expires": int(time.time()) + 300,
        "task": task,
        "id": ident,
        "peer": device,
        "key": public(key),
        "iv": secrets.token_hex(12),
    }
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
    require(len(raw) <= 262128, "Personal task too large")
    encrypted = _derive(key, remote_key, body).encrypt(
        bytes.fromhex(body["iv"]), raw, sha(body).encode()
    )
    return sign(sender, {**body, "data": base64.b64encode(encrypted).decode()})


def decrypt(key: ec.EllipticCurvePrivateKey, body: Data) -> Any:
    header = {k: v for k, v in body.items() if k != "data"}
    plain = _derive(key, body["key"], header).decrypt(
        bytes.fromhex(body["iv"]),
        base64.b64decode(body["data"], validate=True),
        sha(header).encode(),
    )
    return json.loads(plain)


def statistics(values: Any) -> Data:
    require(
        isinstance(values, list)
        and 0 < len(values) <= 16000
        and all(type(x) in {float, int} and math.isfinite(x) for x in values),
        "Expected a list of numbers",
    )
    total = math.fsum(values)
    return {
        "count": len(values),
        "minimum": min(values),
        "maximum": max(values),
        "sum": total,
        "mean": total / len(values),
    }


def word_count(value: Any) -> Data:
    require(isinstance(value, str), "Expected text")
    return {"words": len(value.split()), "characters": len(value)}


class PersonalWorker:
    def __init__(self, profile: Data, transport: Transport, handlers: dict[str, Handler]):
        self.profile = profile
        self.transport = transport
        self.state = authority(profile["chain"])
        self.signing = vault.key(profile["device"])
        self.device = self.signing.public_key_hex
        grant = self.state["devices"].get(self.device)
        require(
            grant and SCOPE in grant["scopes"] and not self.state["pending"],
            "This device needs private task permission.",
        )
        assert grant
        self.ledger = grant["audience"]
        self.head = sha(profile["chain"][-1])
        self.handlers = handlers
        require(
            1 <= len(handlers) <= 12 and all(re.fullmatch(LABEL, k) for k in handlers),
            "Choose one to twelve installed tasks.",
        )
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.session = ""
        self.until = 0
        self.seen: set[str] = set()

    def call(self, op: str, **args: Any) -> Data:
        return self.transport(signed_request(self.profile, self.ledger, op, args, sid=self.session))

    def start(self) -> None:
        session = self.call("unlock")
        self.session = session["session"]
        self.until = session["expires"]
        self.offer()

    def offer(self) -> None:
        offer = sign(
            self.signing,
            {
                "purpose": "siri.personal.offer.v1",
                "owner": self.state["owner"],
                "ledger": self.ledger,
                "head": self.head,
                "expires": min(self.until, int(time.time()) + 600),
                "key": public(self.key),
                "tasks": sorted(self.handlers),
            },
        )
        self.call("personal-offer", offer=offer)

    def handle(self, packet: Data) -> Data:
        body = verify(packet, purpose="siri.personal.request.v1")
        fields(
            body,
            "purpose",
            "owner",
            "ledger",
            "head",
            "key",
            "id",
            "peer",
            "task",
            "iv",
            "expires",
            "data",
        )
        other = packet["public"]
        grant = self.state["devices"].get(other)
        now = int(time.time())
        require(
            grant
            and SCOPE in grant["scopes"]
            and grant["expires"] > now
            and grant["audience"] == self.ledger
            and other != self.device
            and body["owner"] == self.state["owner"]
            and body["ledger"] == self.ledger
            and body["head"] == self.head
            and body["peer"] == self.device
            and now < body["expires"] <= now + 900
            and body["task"] in self.handlers
            and body["id"] not in self.seen,
            "Task cannot be verified",
        )
        message = decrypt(self.key, body)
        self.seen.add(body["id"])

        def finish(value: Data) -> Data:
            return seal(
                self.profile,
                self.key,
                other,
                body["key"],
                body["task"],
                body["id"],
                value,
                result=True,
            )

        try:
            result = self.handlers[body["task"]](message)
            return finish({"ok": True, "value": result})
        except Exception:
            return finish({"ok": False})

    def poll(self) -> bool:
        job = self.call("personal-take")
        if not job.get("packet"):
            return False
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.handle, job["packet"])
            while True:
                try:
                    response = future.result(timeout=6)
                    break
                except TimeoutError:
                    if future.done():
                        raise
                    if self.call("personal-take").get("running") != job["running"]:
                        return False
        self.call("personal-finish", packet=response)
        return True

    def stop(self) -> None:
        if self.session:
            self.call("lock")
            self.session = ""


def run_worker(
    coordinator: Annotated[str, typer.Option(help="Verified HTTPS node origin.")],
    home: Annotated[Path | None, typer.Option(help="Paired CLI vault directory.")] = None,
    approvals: Annotated[
        Path | None, typer.Option(help="Latest signed device list exported by the owner.")
    ] = None,
    chat: Annotated[bool, typer.Option(help="Offer local model inference.")] = False,
    task: Annotated[
        list[str] | None, typer.Option(help="Allow an installed siri.private_tasks entry point.")
    ] = None,
    basic: Annotated[bool, typer.Option(help="Offer word counts and numeric summaries.")] = False,
    continuous: Annotated[
        bool, typer.Option(help="Renew signed sessions while approvals remain valid.")
    ] = False,
    once: bool = False,
) -> None:
    """Offer a paired computer for this owner's private tasks while this process runs."""
    from siri.config import get_settings
    from siri.node.desktop import LocalChat

    home = home or Path(os.getenv("SIRI_VAULT", str(Path.home() / ".siri")))
    origin = coordinator.rstrip("/")
    secret = getpass("Paired device passphrase: ")
    profile = vault.unseal(
        strict((home / "device.json").read_bytes(), 8 * 1024 * 1024), secret, "device"
    )
    del secret
    if approvals:
        chain = strict(approvals.read_bytes())["chain"]
        old = profile["chain"]
        require(
            authority(chain)["owner"] == authority(old)["owner"]
            and len(chain) >= len(old)
            and sha(chain[len(old) - 1]) == sha(old[-1]),
            "Stale device list",
        )
        profile["chain"] = chain
    external_session(origin)
    engine = LocalChat(get_settings()) if chat else None

    def answer(payload: Data) -> Data:
        assert engine
        fields(payload, "question", "history", "context")
        require(
            isinstance(payload["question"], str)
            and len(payload["question"]) <= 3000
            and isinstance(payload["context"], str)
            and len(payload["context"]) <= 4000
            and isinstance(payload["history"], list)
            and len(payload["history"]) <= 4
            and all(
                isinstance(turn, dict)
                and set(turn) == {"question", "answer"}
                and all(isinstance(s, str) and len(s) <= 1000 for s in turn.values())
                for turn in payload["history"]
            ),
            "Invalid model request",
        )
        decision: Data = {}
        text = engine.answer(
            "auto",
            payload["question"],
            decision=decision,
            history=payload["history"],
            context=payload["context"],
        )
        return {"text": text, "model": decision.get("label", "Local AI")}

    handlers: dict[str, Handler] = {}
    if basic:
        handlers.update({"statistics": statistics, "word_count": word_count})
    if engine:
        require(engine.inspect().active, "No compatible installed local model.")
        handlers["chat"] = answer
    for name in task or []:
        require(name not in {"word_count", "statistics", "chat"}, "Reserved built-in task")
        matches = list(entry_points(group="siri.private_tasks", name=name))
        require(
            name not in handlers and len(matches) == 1 and re.fullmatch(LABEL, name),
            "Missing or ambiguous installed task",
        )
        handlers[name] = matches[0].load()
    with httpx.Client(trust_env=False, timeout=15, follow_redirects=False) as client:

        def transport(data: Data) -> Data:
            headers = {**external_session(origin), "X-SIRI-Workspace": "1"}
            res = client.post(origin + "/api/v2/command", json=data, headers=headers)
            if not res.is_success:
                raise Denied("Check the node session, approvals and device verification.")
            return dict(res.json())

        worker = PersonalWorker(profile, transport, handlers)
        try:
            worker.start()
            typer.echo(
                "Offering "
                + ", ".join(sorted(handlers))
                + " for this owner's devices. Ctrl+C stops."
            )
            renew = time.monotonic() + 450
            while True:
                if time.time() >= worker.until - 30:
                    if (
                        not continuous
                        or worker.state["devices"][worker.device]["expires"] <= time.time() + 30
                    ):
                        break
                    worker.stop()
                    worker.start()
                    renew = time.monotonic() + 450
                if time.monotonic() >= renew:
                    worker.offer()
                    renew = time.monotonic() + 450
                if worker.poll() and once:
                    break
                time.sleep(3)
        except KeyboardInterrupt:
            pass
        finally:
            if engine:
                engine.close()
            worker.stop()
