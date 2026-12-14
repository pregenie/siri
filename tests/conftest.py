"""Synthetic, independently signed evidence for pre-existing economic simulations only.

Used by opted-in tests and the temporary workspace Market simulation.
New admission tests use their own evidence with no injected observations.
"""

from fractions import Fraction
from typing import Any

import pytest
from sqlalchemy.orm import Session

from siri.crypto_gate import constitution as law
from siri.crypto_gate import participation as gate
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.crypto_gate.rehearsal import Simulation
from siri.storage.models import CreditIdentityRecord
from siri.storage.participation import Admission, ObservationTime, PrincipalPin


@pytest.fixture
def signed_scenario(monkeypatch: pytest.MonkeyPatch) -> None:
    prepare_witnesses(monkeypatch)


def prepare_witnesses(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = Simulation()
    generated: dict[str, Ed25519KeyPair] = {}
    init = Ed25519KeyPair.__init__

    def remember(self: Ed25519KeyPair, *args: Any, **kwargs: Any) -> None:
        init(self, *args, **kwargs)
        generated[self.public_key_hex] = self

    monkeypatch.setattr(Ed25519KeyPair, "__init__", remember)
    intent_for, sources = gate.intent_for, gate._sources

    def enroll(
        db: Session,
        action: str,
        context: str,
        parties: dict[str, str | None],
        terms: dict[str, Any],
        exposure: Fraction = Fraction(),
    ) -> dict[str, Any]:
        if not law.head(db, "policy"):
            sim.bootstrap(db)
        if law.current(db).body["network"] == sim.network:
            for actor, public in parties.items():
                if not law.head(db, "enrollment", actor):
                    credit = db.get(CreditIdentityRecord, actor)
                    key = public or (credit.public_key_hex if credit else "")
                    kp = generated[key] if key else Ed25519KeyPair(actor)
                    sim.join(db, actor, kp, context=context)
                if exposure > 10 and action != "engage":
                    sim.history(db, actor, context)
        return intent_for(db, action, context, parties, terms, exposure)

    def collect(
        db: Session,
        intent: gate.Data,
        *,
        historical: Admission | None = None,
        required: list[str] | None = None,
    ) -> list[tuple[gate.Attestation, PrincipalPin, str]]:
        if (
            historical is None
            and required is None
            and law.current(db).body["network"] == sim.network
        ):
            sim.supply(db, intent)
            if intent["critical"]:
                for stamp in db.query(ObservationTime):
                    stamp.received = min(stamp.received, law.now() - 31)
        return sources(db, intent, historical=historical, required=required)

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
                    gate.intent_for(
                        db,
                        "SpendSavings",
                        "credits/market",
                        {member: m.t.keys[member].public_key_hex},
                        {},
                        Fraction(15),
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
