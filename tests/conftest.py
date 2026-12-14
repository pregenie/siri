"""Synthetic, independently signed evidence for pre-existing economic simulations only.

Used by opted-in tests and the temporary workspace Market simulation.
New admission tests use their own evidence with no injected observations.
"""

from fractions import Fraction
from typing import Any

import pytest
from sqlalchemy.orm import Session

from siri.crypto_gate import participation as gate
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.provenance import utc_now
from siri.storage.models import CreditIdentityRecord
from siri.storage.participation import Admission, PrincipalPin


@pytest.fixture
def signed_scenario(monkeypatch: pytest.MonkeyPatch) -> None:
    prepare_witnesses(monkeypatch)


def prepare_witnesses(monkeypatch: pytest.MonkeyPatch) -> None:
    witnesses = [Ed25519KeyPair("test-inspector-" + str(i)) for i in range(2)]
    intent_for, sources = gate.intent_for, gate._sources

    def enroll(
        db: Session,
        action: str,
        context: str,
        parties: dict[str, str | None],
        terms: dict[str, Any],
        exposure: Fraction = Fraction(),
    ) -> dict[str, Any]:
        for kp in witnesses:
            gate.pin(db, kp.key_id, kp.public_key_hex, kp.key_id, kp.key_id, "*")
        for actor, public in parties.items():
            if not db.get(PrincipalPin, actor):
                credit = db.get(CreditIdentityRecord, actor)
                key = public or (
                    credit.public_key_hex if credit else Ed25519KeyPair(actor).public_key_hex
                )
                gate.pin(db, actor, key, actor, actor)
            if exposure > 10 and action != "engage":
                gate.outcome(db, actor, context, gate.digest({"prior": actor}), "fulfilled")
        return intent_for(db, action, context, parties, terms, exposure)

    def collect(
        db: Session, intent: gate.Data, *, historical: Admission | None = None
    ) -> list[tuple[gate.Attestation, PrincipalPin, str]]:
        if historical is None:
            for witness in witnesses:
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
                            "source_sha256": gate.digest(
                                {"signed_test": intent, "by": witness.key_id}
                            ),
                        }
                    ),
                )
        return sources(db, intent, historical=historical)

    monkeypatch.setattr(gate, "intent_for", enroll)
    monkeypatch.setattr(gate, "_sources", collect)


@pytest.fixture(autouse=True)
def temporary_workspace_market(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Supply only the separate UI suite's throwaway Market with inspection keys.

    The workspace's cross-process nodes do not inherit these keys. Its historical
    deposits use a synthetic escrow principal, never a real participant.
    """
    module = request.module
    if not (
        module.__name__.split(".")[-1].startswith("test_workspace_")
        and getattr(getattr(module, "Market", None), "__module__", "").endswith(
            "test_workspace_exchange"
        )
    ):
        return
    request.getfixturevalue("signed_scenario")
    prepare_deposits(module.Market, monkeypatch)


def prepare_deposits(market: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import secrets

    from siri.exchange.settlement import post

    escrow = Ed25519KeyPair("escrow:fixture")

    def seed(
        m: Any, to: str, qty: str, source: str = "escrow:fixture", *, resource: str = "fixture"
    ) -> None:
        with m.c.factory.begin() as db:
            gate.serialize(db)
            if not db.get(CreditIdentityRecord, escrow.key_id):
                db.add(
                    CreditIdentityRecord(
                        member_id=escrow.key_id, public_key_hex=escrow.public_key_hex, role="member"
                    )
                )
                db.flush()
                # Real history exists before checkout. Keep historical setup writes
                # outside the UI test's per-statement crash and recovery exercise.
                for member in ("devon", "marcus", "learner"):
                    gate.outcome(
                        db, member, "credits/market", gate.digest({"prior": member}), "fulfilled"
                    )
            sender = escrow if source == escrow.key_id else m.t.keys[source]
            entry = secrets.token_hex(12)
            amount = Fraction(qty)
            label = resource if resource in {"compute", "storage"} else "transfer"
            proof = sender.sign_payload(
                {
                    "entry_id": entry,
                    "entry_kind": "SpendSavings",
                    "from": source,
                    "to": to,
                    "credits": str(amount),
                    "notes": resource,
                    **({"resource": label, "units": "0"} if label != "transfer" else {}),
                }
            )
            post(
                db,
                entry=entry,
                kind="SpendSavings",
                amount=amount,
                source=source,
                destination=to,
                resource=label,
                notes=resource,
                units="0",
                verifier=source,
                proof=proof.model_dump(),
            )

    monkeypatch.setattr(market, "post", seed)
