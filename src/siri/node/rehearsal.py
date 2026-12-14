"""Authenticated in-process clients for disposable drills and tests only."""

from __future__ import annotations

import threading
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.crypto_gate.rehearsal import Rehearsal
from siri.node.network import admit, connection_terms, fingerprint


def witness_link(scenario: Rehearsal, channel: str, endpoint: str, credential: str) -> None:
    from secrets import token_hex

    kp = Ed25519KeyPair("system-" + token_hex(6))
    scenario.enroll(kp)
    terms = connection_terms(channel, endpoint, credential)
    scenario.prepare("connect", "network/" + channel, kp, terms, 0)
    with scenario._factory.begin() as db:
        admit(db, kp.key_id, terms)


def witness_pairing(app: FastAPI, claim: dict[str, Any]) -> None:
    if not hasattr(app.state, "rehearsal"):
        app.state.rehearsal = Rehearsal()
        app.state.trust_database = app.state.rehearsal.url
    witness_link(app.state.rehearsal, "device", claim["pairing_id"], fingerprint(claim["token"]))


def paired_client(app: FastAPI) -> TestClient:
    """Consume an actual challenge, then independently admit the temporary system."""
    pairing = app.state.pairing
    ch = pairing.create_challenge(
        host_node_id="fixture",
        lan_ip="127.0.0.1",
        allowed_scopes=["node:status", "node:control", "pool:submit", "p2p:sync", "write"],
    )
    claim = pairing.claim_challenge(challenge_code=ch.challenge_code, phone_device_id="fixture")
    witness_pairing(app, claim.model_dump())
    assert claim.token
    return TestClient(
        app, base_url="https://testserver", headers={"X-SIRI-Phone-Token": claim.token}
    )


class LockedTestClient:
    """Thread-safe wrapper around Starlette TestClient for concurrent local HTTP workers."""

    def __init__(self, inner: TestClient) -> None:
        self.inner = inner
        self._lock = threading.Lock()

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        with self._lock:
            return self.inner.request(method, url, **kwargs)

    def close(self) -> None:
        return None
