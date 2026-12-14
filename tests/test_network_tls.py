"""Exercise both directions of trust on an actual TLS socket, entirely on loopback."""

from __future__ import annotations

import ipaddress
import json
import socket
import ssl
import threading
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Request, Response
from network_fixtures import verify_fixture

from siri.node import network
from siri.node.server import create_node_app


def certificate(folder: Path) -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ident = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    crt = (
        x509.CertificateBuilder()
        .issuer_name(ident)
        .subject_name(ident)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(seconds=30))
        .not_valid_after(now + timedelta(minutes=5))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False
        )
        .sign(key, hashes.SHA256())
    )
    cert = folder / "test.crt"
    priv = folder / "private.pem"
    cert.write_bytes(crt.public_bytes(serialization.Encoding.PEM))
    priv.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    priv.chmod(0o600)
    return str(cert), str(priv)


def test_independent_tls_admission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = f"sqlite:///{tmp_path}/node.db"
    client_db = f"sqlite:///{tmp_path}/client.db"
    config = tmp_path / "sessions.json"
    monkeypatch.setenv("SIRI_NETWORK_TRUST_DB", client_db)
    monkeypatch.setenv("SIRI_NETWORK_SESSIONS", str(config))
    cert, priv = certificate(tmp_path)
    node = create_node_app(database_url=db)
    seen: list[str] = []

    @node.middleware("http")
    async def requests(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        seen.append(request.url.path)
        return await call_next(request)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"https://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(
            uvicorn.Config(
                node, ssl_certfile=cert, ssl_keyfile=priv, access_log=False, log_level="error"
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.025)
            assert server.started
            context = ssl.create_default_context(cafile=cert)
            path = "/api/monitor"
            with httpx.Client(
                base_url=origin,
                verify=context,
                trust_env=False,
                event_hooks=network.session_hooks(origin),
            ) as client:
                with pytest.raises(httpx.ConnectError):
                    client.get(path)
                host = node.state.pairing
                ch = host.create_challenge(host_node_id="host", lan_ip="127.0.0.1")
                pair = host.claim_challenge(
                    challenge_code=ch.challenge_code, phone_device_id="fixture"
                )
                config.write_text(
                    json.dumps({origin: {"node": pair.token, "expires": int(time.time()) + 60}})
                )
                config.chmod(0o600)
                with pytest.raises(httpx.ConnectError):
                    client.get(path)
                assert not seen
                f = network.fingerprint(pair.token)
                verify_fixture(client_db, "node", origin, f)
                assert client.get(path).status_code == 403
                verify_fixture(db, "device", pair.pairing_id, f)
                assert client.get(path).status_code == 200
                assert client.post("/api/pair/logout").status_code == 200
                assert client.get(path).status_code == 401
                config.write_text("{}")
                with pytest.raises(httpx.ConnectError):
                    client.get(path)
                assert seen == [path, path, "/api/pair/logout", path]
        finally:
            server.should_exit = True
            thread.join(5)
            assert not thread.is_alive()
