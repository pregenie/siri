"""Run the real signed order workflow against an isolated, disposable town."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.exchange.siri_credits import SiriCreditsLedger
from siri.exchange.value import (
    Acceptance,
    Attestation,
    Backing,
    Delivery,
    Fund,
    Order,
    digest,
)


def demo() -> str:
    with TemporaryDirectory() as folder:
        ledger = SiriCreditsLedger(f"sqlite:///{Path(folder) / 'town.db'}")
        buyer, helper, witness = [Ed25519KeyPair(key_id=m) for m in ("marcus", "devon", "sam")]
        for key in buyer, helper, witness:
            ledger.pin(key.key_id, key.public_key_hex, "reviewer" if key == witness else "member")
        ledger.register_backing_capacity(
            asset_id="solar",
            owner_id="marcus",
            asset_kind="electricity",
            unit="kWh",
            total_available=100,
        )
        b = Backing(
            action="lock",
            entry_id="issue",
            member_id="marcus",
            asset_id="solar",
            asset_kind="electricity",
            unit="kWh",
            quantity="100",
            reviewer="sam",
            evidence_sha256=digest({"demo": "meter log"}),
        )
        ledger.apply_backing(
            Attestation(
                backing=b, signatures=[k.sign_payload(b.model_dump()) for k in (buyer, witness)]
            )
        )
        order = Order(
            order_id="water-training",
            sponsor="marcus",
            provider="devon",
            beneficiary="marcus",
            reviewer="sam",
            purpose="knowledge",
            service="community",
            need_sha256=digest({"demo": "learn irrigation monitoring"}),
            acceptance_sha256=digest({"demo": "independently diagnose a new pump trace"}),
        )
        q = ledger.quote(order)
        ledger.fund(
            Fund(quote=q, signatures=[k.sign_payload(q.model_dump()) for k in (buyer, helper)])
        )
        d = Delivery(
            action="accept",
            quote_sha256=digest(q.model_dump()),
            metric=q.metric,
            quantity=1,
            before=0,
            after=1,
            output_sha256=digest({"demo": "independent skill test"}),
            evidence_sha256=digest({"demo": "reviewer's test results"}),
            ai_assistance_sha256=digest({"demo": "AI-assisted learning exercise"}),
        )
        ledger.accept(
            order.order_id,
            Acceptance(
                delivery=d,
                signatures=[k.sign_payload(d.model_dump()) for k in (buyer, helper, witness)],
            ),
        )
        ledger.spend_savings(
            entry_id="repair",
            from_member_id="devon",
            to_member_id="marcus",
            credits=9,
            sender_keypair=helper,
        )
        return (
            f"Simulation. Earned {q.reward} for a demonstrated skill, spent 9. "
            f"balance={ledger.get_savings('devon').savings_balance_exact} "
            f"conserved={ledger.audit_conservation().strict_conservation_holds}"
        )
