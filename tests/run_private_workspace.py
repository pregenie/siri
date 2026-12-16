"""Local, disposable multi-device acceptance test. Use only synthetic public queries."""

from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import ipaddress
import json
import os
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import uvicorn

from siri.config import get_settings
from siri.crypto_gate.rehearsal import Simulation
from siri.identity import vault
from siri.identity.records import Data
from siri.identity.service import Commands
from siri.node import network
from siri.node.desktop import LocalChat
from siri.node.server import create_node_app
from siri.workspace.coordinator import private_app
from siri.workspace.worker import PersonalWorker


def temporary_tls(home: Path) -> tuple[Path, Path, str]:
    """Pin exactly one disposable server certificate in the browser and Python."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "SIRI test only")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=2))
        .not_valid_after(now + timedelta(minutes=10))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    pem, private = home / "cert.pem", home / "private.pem"
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    private.chmod(0o600)
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    der = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return pem, private, base64.b64encode(hashlib.sha256(der).digest()).decode()


def run(home: Path, real: bool, research: bool, https: bool) -> None:
    from network_fixtures import verify_fixture
    from test_private_devices import household

    url = f"sqlite:///{home}/temporary.db"
    commands = Commands(url)
    sim = Simulation()
    accounts = household(url, commands, sim)
    if research:
        # Same isolated test ledger. The account, approvals and provider login expire with it.
        root = accounts[0]
        grants = copy.deepcopy(root["chain"][-1]["body"]["devices"])
        grants[vault.key(root["device"]).public_key_hex]["scopes"].extend(
            ["inputs.send", "research.read"]
        )
        new = vault.advance(root, grants)
        for account in accounts[:4]:
            account["chain"] = new["chain"]
        provider = "https://api.crossref.org"
        token = secrets.token_hex(32)
        service = home / "operator-session"
        service.write_text(
            json.dumps({provider: {"service": token, "expires": int(time.time()) + 250}})
        )
        service.chmod(0o600)
        os.environ["SIRI_NETWORK_TRUST_DB"] = url
        os.environ["SIRI_NETWORK_SESSIONS"] = str(service)
        verify_fixture(url, "service", provider, network.fingerprint(token), sim)
    # Issue a later list so one paired browser must really refresh a stale grant.
    latest = vault.advance(accounts[0], accounts[0]["chain"][-1]["body"]["devices"])
    for account in accounts[:4]:
        account["chain"] = latest["chain"]
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    pin = ""
    cert, private = None, None
    trust = ssl.create_default_context()
    scheme = "https" if https else "http"
    origin = f"{scheme}://127.0.0.1:{port}/"
    if https:
        cert, private, pin = temporary_tls(home)
        trust = ssl.create_default_context(cafile=str(cert))
    app = (
        private_app(url, origin.rstrip("/"))
        if https
        else create_node_app(database_url=url, bind_port=port)
    )
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="warning", ssl_certfile=cert, ssl_keyfile=private)
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    local = LocalChat(get_settings()) if real else None

    def chat(d: Data) -> Data:
        if d["question"] == "Which fruit did I ask about?":
            assert len(d["history"]) == 1 and "ripe lemon" in d["history"][0]["question"]
            assert d["history"][0]["answer"]
        if local:
            return {
                "model": "installed",
                "text": local.answer(
                    "auto", d["question"], history=d["history"], context=d["context"]
                ),
            }
        return {"model": "test", "text": "A ripe lemon is usually yellow."}

    headers = {"X-SIRI-Remote-Client": "1"} if https else {}
    with httpx.Client(trust_env=False, base_url=origin, verify=trust, headers=headers) as client:

        def transport(packet: Data) -> Data:
            res = client.post("/api/v2/command", headers={"X-SIRI-Workspace": "1"}, json=packet)
            res.raise_for_status()
            return dict(res.json())

        worker = PersonalWorker(accounts[3], transport, {"chat": chat, "alphabetize": sorted})
        stop = threading.Event()

        def operate() -> None:
            while not stop.wait(1.8):
                worker.poll()

        worker.start()
        poller = threading.Thread(target=operate, daemon=True)
        poller.start()
        try:
            subprocess.run(
                ["node", str(Path(__file__).parent / "workspace" / "personal.cjs")],
                input=json.dumps(
                    {"origin": origin, "pin": pin, "profiles": accounts[:3], "research": research}
                ).encode(),
                check=True,
                timeout=230,
            )
        finally:
            stop.set()
            poller.join(timeout=10)
            worker.stop()
            if local:
                local.close()
            server.should_exit = True
            thread.join(timeout=4)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--real", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--research", action="store_true")
    group.add_argument("--https", action="store_true")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        run(Path(temporary), options.real, options.research, options.https)
