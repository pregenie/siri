"""Authentication, independent admission, transport, per-action scopes and revocation."""

from __future__ import annotations

import json
import secrets
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from network_fixtures import verify_fixture
from starlette.websockets import WebSocketDisconnect

from siri.crypto_gate import constitution as law
from siri.crypto_gate.rehearsal import Simulation
from siri.node import network
from siri.node.network import fingerprint
from siri.node.relay import create_relay_app
from siri.node.server import create_node_app
from siri.storage.database import create_session_factory
from siri.storage.participation import Admission, PrincipalPin


def test_anonymous_and_untrusted_device(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite:///{tmp_path}/node.db"
    app = create_node_app(database_url=url, require_pairing_for_remote=False)
    with TestClient(app, base_url="https://testserver") as c:
        for name in (
            "monitor",
            "pool/jobs",
            "research/status",
            "release/baseline",
            "p2p/identity",
            "p2p/security/damper",
            "p2p/peers",
            "p2p/artifacts",
            "ask/status",
            "v2/listings",
        ):
            assert c.get("/api/" + name).status_code == 401, name
        for name in ("p2p/ask", "p2p/sync", "pool/submit", "pair/create", "research/tick"):
            assert c.post("/api/" + name, json={}).status_code == 401, name
        assert c.get("/api/v2/status", headers={"X-SIRI-Remote-Client": "yes"}).status_code == 403
        assert c.get("/api/live/room", headers={"X-SIRI-Remote-Client": "yes"}).status_code == 403

        assert c.get("/live/").is_success
        assert c.get("/api/live/room/state").status_code == 401
        assert c.post("/api/live/room/ask", json={}).status_code == 401
        with pytest.raises(WebSocketDisconnect), c.websocket_connect("/api/live/room/stream"):
            pytest.fail("Guest accessed a node journal")

        def login() -> tuple[str, str]:
            ch = app.state.pairing.create_challenge(
                host_node_id="node", lan_ip="127.0.0.1", allowed_scopes=["node:status"]
            )
            data = {"challenge_code": ch.challenge_code, "phone_device_id": "reader"}
            reply = c.post("/api/pair/claim", json=data)
            assert reply.is_success
            assert c.post("/api/pair/claim", json=data).status_code == 400
            return ch.pairing_id, reply.json()["token"]

        pairing, token = login()
        c.headers["X-SIRI-Phone-Token"] = token
        assert c.get("/api/monitor").status_code == 403
        assert c.get("/api/live/room/state").status_code == 403
        sim = Simulation()
        verify_fixture(url, "device", pairing, fingerprint(token), sim)
        assert c.get("/api/monitor").status_code == 200
        assert c.get("/api/p2p/records").status_code == 403
        assert c.post("/api/pool/submit", json={}).status_code == 403
        assert c.post("/api/research/tick", json={}).status_code == 403
        headers = {"X-SIRI-Remote-Client": "yes", "X-SIRI-Phone-Token": token}
        assert c.get("http://testserver/api/monitor", headers=headers).status_code == 403
        with monkeypatch.context() as patch:
            future = law.now() + law.DAY
            patch.setattr(law, "now", lambda: future)
            assert c.get("/api/monitor").status_code == 403
        with create_session_factory(url).begin() as db:
            decision = db.query(Admission).one()
            who = next(iter(decision.intent["parties"]))
            pin = db.get(PrincipalPin, who)
            assert pin
            pin.active = False
        assert c.get("/api/monitor").status_code == 403
        assert c.post("/api/pair/logout").is_success
        assert c.get("/api/monitor").status_code == 401
        other, new_token = login()
        c.headers["X-SIRI-Phone-Token"] = new_token
        assert c.get("/api/monitor").status_code == 403
        verify_fixture(url, "device", other, fingerprint(new_token), sim)
        assert c.get("/api/monitor").is_success
        app.state.pairing.revoke_phone(phone_device_id="reader")
        assert c.get("/api/monitor").status_code == 401


def test_no_network_attempt_before_login_and_destination_trust(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"sqlite:///{tmp_path}/system.db"
    sim = Simulation()
    path = tmp_path / "sessions"
    monkeypatch.setenv("SIRI_NETWORK_SESSIONS", str(path))
    monkeypatch.setenv("SIRI_NETWORK_TRUST_DB", url)
    origin = "https://example.invalid"
    token = secrets.token_hex(32)
    calls = []

    def endpoint(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.host)
        assert req.headers["X-SIRI-Phone-Token"] == token
        return httpx.Response(200)

    with httpx.Client(
        transport=httpx.MockTransport(endpoint), event_hooks=network.session_hooks(origin)
    ) as client:

        def rejected(target: str = origin) -> None:
            with pytest.raises(httpx.ConnectError):
                client.get(target + "/api/monitor")

        rejected()
        path.write_text(
            json.dumps(
                {origin: {"node": token, "service": token, "expires": int(time.time()) + 120}}
            )
        )
        path.chmod(0o600)
        rejected()
        verify_fixture(url, "node", origin, fingerprint(token), sim)
        with pytest.raises(httpx.ConnectError):
            network.service_access(origin + "/model")
        with pytest.raises(httpx.ConnectError):
            network.external_session("http://example.invalid", token=token)
        rejected("https://other.invalid")
        rejected("https://example.invalid:8443")
        assert not calls
        assert client.get(origin + "/api/monitor").is_success
        verify_fixture(url, "service", origin, fingerprint(token), sim)
        network.service_access(origin + "/model")
        path.chmod(0o644)
        rejected()
        path.chmod(0o600)
        path.write_text(
            json.dumps({origin: {"node": secrets.token_hex(32), "expires": int(time.time()) + 120}})
        )
        rejected()
        path.write_text(json.dumps({origin: {"node": token, "expires": int(time.time())}}))
        rejected()
        path.write_text("{}")
        rejected()
        assert calls == ["example.invalid"]


def test_mailbox_requires_current_login_and_exact_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"sqlite:///{tmp_path}/relay.db"
    monkeypatch.setenv("SIRI_NETWORK_TRUST_DB", url)
    path = tmp_path / "sessions"
    monkeypatch.setenv("SIRI_RELAY_SESSIONS", str(path))
    who = "a" * 64
    token = secrets.token_hex(32)
    auth = {"Authorization": "Bearer " + token}

    def login(offset: int) -> None:
        path.write_text(
            json.dumps({fingerprint(token): {"mailbox": who, "expires": int(time.time()) + offset}})
        )

    app = create_relay_app()
    with TestClient(app, base_url="https://testserver") as c:
        target = "/relay/poll/" + who
        assert c.get(target).status_code == 401
        assert c.post("/relay/enqueue", json={}).status_code == 401
        c.headers.update(auth)
        login(60)
        assert c.get(target).status_code == 403
        verify_fixture(url, "mailbox", who, fingerprint(token))
        assert c.get(target).is_success
        assert c.get("/relay/poll/" + "b" * 64).status_code == 403
        assert c.post("/relay/ack/other/123").status_code == 403
        login(-1)
        assert c.get(target).status_code == 401
    with TestClient(app) as c:
        assert c.get(target, headers=auth).status_code == 403


def test_stream_rechecks_logout(tmp_path: Path) -> None:
    app = create_node_app(database_url=f"sqlite:///{tmp_path}/journal.db")
    ch = app.state.pairing.create_challenge(host_node_id="host", lan_ip="127.0.0.1")
    token = app.state.pairing.claim_challenge(
        challenge_code=ch.challenge_code, phone_device_id="observer"
    ).token
    protocols = ["siri.live", token]
    with TestClient(app) as c:
        with (
            pytest.raises(WebSocketDisconnect),
            c.websocket_connect("/api/live/room/stream", subprotocols=protocols),
        ):
            pytest.fail("Unverified device accessed a journal")
        verify_fixture(app.state.trust_database, "device", ch.pairing_id, fingerprint(token))
        with c.websocket_connect("/api/live/room/stream", subprotocols=protocols) as ws:
            assert ws.accepted_subprotocol == "siri.live"
            assert c.post("/api/pair/logout", headers={"X-SIRI-Phone-Token": token}).is_success
            ws.send_json({})
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 1008
