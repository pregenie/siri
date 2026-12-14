"""Synthetic witnesses and per-mailbox sign-ins on disposable test ledgers."""

import json
import secrets
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from siri.crypto_gate import participation as gate
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.crypto_gate.rehearsal import Simulation
from siri.node.network import admit, connection_terms, fingerprint
from siri.storage.database import create_session_factory


def verify_fixture(
    url: str, channel: str, endpoint: str, credential: str, sim: Simulation | None = None
) -> None:
    sim = sim or Simulation()
    actor = "fixture-" + secrets.token_hex(6)
    terms = connection_terms(channel, endpoint, credential)
    with create_session_factory(url).begin() as db:
        sim.bootstrap(db)
        sim.join(db, actor, Ed25519KeyPair(actor))
        intent = gate.intent_for(db, "connect", "network/" + channel, {actor: None}, terms)
        sim.supply(db, intent)
        admit(db, actor, terms)


def mailbox_sessions(
    client: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch, users: list[str]
) -> None:
    tokens = {user: secrets.token_hex(32) for user in users}
    sessions = root / "logins.json"
    sessions.write_text(
        json.dumps(
            {
                fingerprint(t): {"mailbox": u, "expires": int(time.time()) + 300}
                for u, t in tokens.items()
            }
        )
    )
    url = f"sqlite:///{root}/trust.db"
    sim = Simulation()
    for user, token in tokens.items():
        verify_fixture(url, "mailbox", user, fingerprint(token), sim)
    monkeypatch.setenv("SIRI_RELAY_SESSIONS", str(sessions))
    monkeypatch.setenv("SIRI_NETWORK_TRUST_DB", url)

    def login(req: httpx.Request) -> None:
        path = req.url.path.split("/")
        if len(path) > 2 and path[1] == "relay" and path[2] in ("poll", "enqueue", "ack"):
            user = json.loads(req.content)["sender_pubkey_hex"] if path[2] == "enqueue" else path[3]
            req.headers["Authorization"] = "Bearer " + tokens[user]

    client.event_hooks["request"].append(login)
