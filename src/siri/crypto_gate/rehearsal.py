"""Signed synthetic inputs for demos only. Each instance owns a new throwaway ledger."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TypeVar

from siri.crypto_gate import participation as gate
from siri.crypto_gate.primitives import Ed25519KeyPair, SignedEnvelope
from siri.provenance import utc_now
from siri.storage.database import create_session_factory

T = TypeVar("T")


class Rehearsal:
    def __init__(self) -> None:
        self._folder = TemporaryDirectory(prefix="siri-rehearsal-")
        self.url = f"sqlite:///{Path(self._folder.name) / 'scenario.db'}"
        self._factory = create_session_factory(self.url)
        self._inspectors = [Ed25519KeyPair(f"example-inspector-{i}") for i in range(2)]
        with self._factory.begin() as db:
            for kp in self._inspectors:
                gate.pin(db, kp.key_id, kp.public_key_hex, kp.key_id, kp.key_id, "*")

    def enroll(self, *actors: str | Ed25519KeyPair) -> None:
        with self._factory.begin() as db:
            for actor in actors:
                kp = Ed25519KeyPair(actor) if isinstance(actor, str) else actor
                gate.pin(db, kp.key_id, kp.public_key_hex, kp.key_id, kp.key_id)

    def _supply(self, intent: gate.Data) -> None:
        with self._factory.begin() as db:
            for witness in self._inspectors:
                gate.observe(
                    db,
                    witness.sign_payload(
                        {
                            "purpose": "siri.observation.v1",
                            "witness": witness.key_id,
                            "claim": gate.digest(intent),
                            "observed": int(utc_now().timestamp()),
                            "method": "inspection",
                            "verdict": "supports",
                            "source_sha256": gate.digest({"example": intent, "by": witness.key_id}),
                        }
                    ),
                )

    def prepare(
        self, action: str, context: str, kp: Ed25519KeyPair, payload: gate.Data, amount: int
    ) -> None:
        from fractions import Fraction

        with self._factory.begin() as db:
            intent = gate.intent_for(
                db, action, context, {kp.key_id: kp.public_key_hex}, payload, Fraction(amount)
            )
        self._supply(intent)

    def mesh(self, action: str, actor: str, env: SignedEnvelope) -> None:
        with self._factory.begin() as db:
            gate.pin(db, actor, env.public_key_hex, actor, actor)
            intent = gate.intent_for(
                db, action, "mesh/" + action, {actor: env.public_key_hex}, env.payload
            )
        self._supply(intent)

    def prior(self, actor: str, context: str) -> None:
        def prior_receipt() -> None:
            with self._factory.begin() as db:
                gate.outcome(db, actor, context, gate.digest({"example": actor}), "fulfilled")

        self.run(prior_receipt)

    def run(self, operation: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        seen = set()
        while True:
            try:
                return operation(*args, **kwargs)
            except gate.Held as exc:
                if (
                    not exc.intent
                    or not exc.reason.startswith("Two fresh")
                    or gate.digest(exc.intent) in seen
                ):
                    raise
                seen.add(gate.digest(exc.intent))
                self._supply(exc.intent)
