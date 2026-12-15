"""Synthetic identities, real signed commands, temporary SQL stores and loopback transports."""

from __future__ import annotations

import json
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from network_fixtures import verify_fixture

from siri.crypto_gate.rehearsal import Simulation
from siri.identity import messages, vault
from siri.identity.records import READ, Data, Denied, sha, sign
from siri.identity.service import Commands, signed_request
from siri.node.mesh import block_public_dns
from siri.node.network import fingerprint
from siri.node.relay import create_relay_app
from siri.node.server import create_node_app


class User:
    def __init__(self, url: str, sim: Simulation) -> None:
        self.node = Commands(url)
        self.ledger = self.node.ledger
        self.profile = vault.create("participant", self.ledger)
        self.device = vault.key(self.profile["device"])
        self.route = vault.key(vault.seed())
        self.address = self.route.public_key_hex
        self.sid = ""
        self.permit(True)
        verify_fixture(url, "workspace", self.ledger, self.device.public_key_hex, sim)

    def permit(self, enable: bool) -> None:
        grant = vault.grant("device", [*READ, messages.GRANT] if enable else READ, self.ledger)
        self.profile = vault.advance(self.profile, {self.device.public_key_hex: grant})
        self.sid = self.call("unlock")["session"]

    def call(self, op: str, **args: object) -> Data:
        return self.node.execute(
            signed_request(self.profile, self.ledger, op, args, sid=self.sid), via_node=True
        )

    def envelope(self, peer: User, *, ack: list[str] | None = None) -> Data:
        body: Data = {
            "purpose": messages.PUSH if ack is None else messages.PULL,
            "source": self.ledger,
            "target": peer.ledger,
            "peer": peer.address,
            "expires": int(time.time()) + 90,
        }
        if ack is None:
            body.update(id=secrets.token_hex(16), packet={"type": 1, "body": "A" * 128})
        else:
            body.update(ack=ack)
        return sign(self.route, body)

    def poll(self, peer: User, *ack: str) -> list[Data]:
        result = self.call("message-poll", document=self.envelope(peer, ack=list(ack)))
        assert not result.get("relayOffline")
        return list(result["messages"])


def introduce(a: User, b: User) -> Data:
    expires = int(time.time()) + 3600
    invite = sign(
        a.device,
        {
            "purpose": "siri.message.invite.v1",
            "ledger": a.ledger,
            "route": a.address,
            "expires": expires,
            "identity": "A" * 43,
            "prekey": "B" * 43,
        },
    )
    reply = sign(
        b.device,
        {
            "purpose": "siri.message.reply.v1",
            "ledger": b.ledger,
            "route": b.address,
            "expires": expires,
            "identity": "C" * 43,
            "invite": sha(invite),
            "hello": {"type": 0, "body": "D" * 128},
        },
    )
    return {"invite": invite, "reply": reply}


def test_consent_replay_expiry_and_revocation(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/node.db"
    sim = Simulation()
    a, b, c = (User(url, sim) for _ in range(3))
    binding = introduce(a, b)
    with pytest.raises(Denied):
        c.call("message-connect", **binding)
    doc = a.envelope(b)
    a.call("message-connect", **binding)
    with pytest.raises(Denied):
        a.call("message-send", document=doc)
    b.call("message-connect", **binding)
    for body in [
        {**doc["body"], "target": "0" * 32},
        {**doc["body"], "peer": c.address},
        {**doc["body"], "expires": 1},
        {**doc["body"], "text": "forbidden"},
        {**doc["body"], "packet": {"type": 1, "body": "bad"}},
    ]:
        with pytest.raises(Denied):
            a.call("message-send", document=sign(a.route, body))
    with pytest.raises(Denied):
        a.call("message-send", document={**doc, "signature": "0" * 128})
    for _ in range(2):
        assert a.call("message-send", document=doc)["queued"] == sha(doc)
    with pytest.raises(Denied, match="conflict"):
        a.call(
            "message-send",
            document=sign(a.route, {**doc["body"], "packet": {"type": 1, "body": "B" * 128}}),
        )
    with pytest.raises(Denied):
        c.call("message-poll", document=b.envelope(a, ack=[]))
    assert b.poll(a) == [doc]
    assert b.poll(a, sha(doc)) == []
    a.call("message-send", document=doc)
    assert b.poll(a) == []
    b.permit(False)
    with pytest.raises(Denied, match="Grant lacks"):
        b.poll(a)
    with pytest.raises(Denied):
        a.call("message-send", document=a.envelope(b))
    b.permit(True)
    b.call("message-block", route=b.address)
    with pytest.raises(Denied):
        b.call("message-connect", **binding)
    with pytest.raises(Denied):
        a.call("message-send", document=a.envelope(b))


@contextmanager
def serving(app: FastAPI) -> Iterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(160):
                if server.started:
                    break
                thread.join(0.05)
            assert server.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()


def test_two_ledgers_direct_then_durable_relay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a_url, b_url, trust, mail = (
        f"sqlite:///{tmp_path}/{name}.db" for name in ("a", "b", "trust", "mail")
    )
    a = User(a_url, Simulation())
    sim = Simulation()
    b = User(b_url, sim)
    binding = introduce(a, b)
    a.call("message-connect", **binding)
    b.call("message-connect", **binding)
    monkeypatch.setenv("SIRI_NETWORK_TRUST_DB", trust)
    monkeypatch.setenv("SIRI_MESSAGE_RELAY_DB", mail)
    monkeypatch.delenv("SIRI_MESSAGE_RELAY", raising=False)
    routes, sessions, logins = (tmp_path / name for name in ("routes", "sessions", "logins"))
    monkeypatch.setenv("SIRI_MESSAGE_ROUTES", str(routes))
    monkeypatch.setenv("SIRI_NETWORK_SESSIONS", str(sessions))
    monkeypatch.setenv("SIRI_RELAY_SESSIONS", str(logins))
    sessions.touch(mode=0o600)
    expires = int(time.time()) + 600
    app = create_node_app(database_url=b_url)
    pairing = app.state.pairing
    challenge = pairing.create_challenge(
        host_node_id="test", lan_ip="127.0.0.1", allowed_scopes=["messages:deliver"]
    )
    token = pairing.claim_challenge(
        challenge_code=challenge.challenge_code, phone_device_id="sender"
    ).token
    verify_fixture(b_url, "device", challenge.pairing_id, fingerprint(token), sim)
    sim = Simulation()
    first, second = a.envelope(b), a.envelope(b)
    with serving(app) as direct:
        routes.write_text(json.dumps({b.ledger: direct}))
        sessions.write_text(json.dumps({direct: {"node": token, "expires": expires}}))
        with pytest.raises(Denied):
            a.call("message-send", document=first)
        verify_fixture(trust, "node", direct, fingerprint(token), sim)
        with block_public_dns():
            assert a.call("message-send", document=first)["via"] == "direct"
            assert b.poll(a) == [first]
            assert b.poll(a, sha(first)) == []
        with httpx.Client(trust_env=False, base_url=direct) as client:
            assert client.post("/api/messages/deliver", json=first).status_code == 401
            headers = {"X-SIRI-Phone-Token": token}
            assert client.get("/api/monitor", headers=headers).status_code == 403
            assert client.post("/api/messages/deliver", headers=headers, json={}).status_code == 403
    alice, bob = secrets.token_hex(32), secrets.token_hex(32)
    logins.write_text(
        json.dumps(
            {
                fingerprint(t): {"mailbox": u.ledger, "expires": expires}
                for t, u in ((alice, a), (bob, b))
            }
        )
    )
    for t, u in ((alice, a), (bob, b)):
        verify_fixture(trust, "mailbox", u.ledger, fingerprint(t), sim)

    def login(relay: str, secret: str) -> None:
        monkeypatch.setenv("SIRI_MESSAGE_RELAY", relay)
        verify_fixture(trust, "relay", relay, fingerprint(secret), sim)
        sessions.write_text(
            json.dumps(
                {
                    relay: {"relay": secret, "expires": expires},
                    direct: {"node": token, "expires": expires},
                }
            )
        )

    with serving(create_relay_app()) as relay:
        login(relay, alice)
        with block_public_dns():
            assert a.call("message-send", document=second)["via"] == "relay"
        with httpx.Client(trust_env=False, base_url=relay) as client:
            body = b.envelope(a, ack=[])
            assert client.post("/relay/messages/poll", json=body).status_code == 401
            assert (
                client.post(
                    "/relay/messages/poll", json=body, headers={"Authorization": "Bearer " + alice}
                ).status_code
                == 403
            )
    with serving(create_relay_app()) as relay:
        login(relay, bob)
        with block_public_dns():
            assert b.poll(a) == [second]
            assert b.poll(a, sha(second)) == []
            assert b.poll(a) == []
    with pytest.raises(Denied):
        messages.post("https://example.invalid", "/relay/messages/send", second, relay=True)


def test_private_workspace_assets_and_both_offline_caches(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from siri.live import WEB
    from siri.node.export_pwa import export_github_pages_pwa

    site = tmp_path / "site"
    export_github_pages_pwa(site)
    with TestClient(create_node_app(database_url=f"sqlite:///{tmp_path}/assets.db")) as client:
        node_cache = client.get("/sw.js").text
        for name in (
            "dictation.js",
            "messages.js",
            "messages.css",
            "siri_olm.js",
            "siri_olm_bg.wasm",
        ):
            raw = (WEB / name).read_bytes()
            assert (site / "live" / name).read_bytes() == raw
            assert client.get("/live/" + name).content == raw
            assert name in node_cache and name in (site / "sw.js").read_text()
