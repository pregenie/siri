"""Conformance tests for SIRI's production-backed community transaction system & AI matching."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.eval.dataset import load_benchmark
from siri.exchange.ai_matching import (
    ProductionOffer,
    ProductionRequest,
    evaluate_arbitrage_opportunity,
    run_matcher_search,
)
from siri.exchange.schema import (
    CapacityReservation,
    ReceiptConfirmation,
    SupplementalClaim,
    TransactionValuation,
    WorkEvidence,
)
from siri.exchange.state_machine import (
    EvidenceReuseError,
    TransactionEngine,
    UsuryGuardViolation,
    check_transaction_state_machine_spec,
)


def _valuation() -> TransactionValuation:
    return TransactionValuation(
        claimed_value_units=30.0,
        recipient_marginal_benefit_units=50.0,
        provider_opportunity_cost_units=25.0,
        local_alternative_cost_units=50.0,
    )


def test_anti_usury_authorization_anti_double_counting_and_reproduction(tmp_path: Path) -> None:
    engine = TransactionEngine(f"sqlite:///{tmp_path / 'ex1.db'}")
    engine.propose_transaction(
        tx_id="tx-1",
        provider_id="alice",
        recipient_id="bob",
        activity_context="grain_drying",
        committed_quantity=100.0,
        unit="bushels",
        valuation=_valuation(),
    )

    # Cannot reserve capacity until BOTH parties voluntarily authorize
    engine.authorize(tx_id="tx-1", party_id="alice")
    with pytest.raises(PermissionError, match="Mutual authorization required"):
        engine.reserve_capacity(
            tx_id="tx-1",
            reservation=CapacityReservation(
                reservation_id="res-1",
                resource_id="dryer-1",
                reserved_units=4.0,
                resource_unit="hours",
                owner_authorized_by="alice",
            ),
        )

    engine.authorize(tx_id="tx-1", party_id="bob")
    engine.reserve_capacity(
        tx_id="tx-1",
        reservation=CapacityReservation(
            reservation_id="res-1",
            resource_id="dryer-1",
            reserved_units=4.0,
            resource_unit="hours",
            owner_authorized_by="alice",
        ),
    )

    # Anti-usury guard mechanically blocks time-only claim growth
    with pytest.raises(UsuryGuardViolation):
        engine.add_supplemental_claim(
            tx_id="tx-1",
            actor_id="alice",
            claim=SupplementalClaim(
                claim_id="c-usury",
                evidence_id="ev-time-1",
                contribution_kind="time_only_interest",
                additional_value_units=4.0,
                opportunity_cost_basis_units=0.0,
                description="Interest for 30 days passing.",
            ),
        )

    # Substantiated ongoing physical storage contribution IS allowed
    engine.add_supplemental_claim(
        tx_id="tx-1",
        actor_id="alice",
        claim=SupplementalClaim(
            claim_id="c-storage",
            evidence_id="ev-storage-1",
            contribution_kind="storage_provided",
            additional_value_units=5.0,
            opportunity_cost_basis_units=4.0,
            description="Verified aerated grain storage for 14 days.",
        ),
    )

    engine.record_work_evidence(
        tx_id="tx-1",
        evidence=WorkEvidence(
            evidence_id="ev-work-1",
            tx_id="tx-1",
            performed_quantity=100.0,
            method_description="Dried to 14% moisture.",
            observer_id="meter-1",
        ),
    )

    # Partial fulfillment (60 of 100) + idempotent retry (does not double-count!) + final 40
    part1 = engine.record_receipt_and_settle(
        tx_id="tx-1",
        receipt=ReceiptConfirmation(
            receipt_id="rcpt-1",
            confirmed_by="bob",
            received_quantity=60.0,
            accepted=True,
        ),
        idempotency_key="idem-part-1",
        voluntary_disclosure=True,
    )
    assert part1.state == "PartiallyFulfilled"
    assert part1.delivered_quantity == pytest.approx(60.0)
    assert part1.settled_value_units == pytest.approx(23.0)  # 30 * 0.6 + 5 storage

    # Replaying exact same idempotency_key leaves delivered_quantity unchanged
    retry = engine.record_receipt_and_settle(
        tx_id="tx-1",
        receipt=ReceiptConfirmation(
            receipt_id="rcpt-1",
            confirmed_by="bob",
            received_quantity=60.0,
            accepted=True,
        ),
        idempotency_key="idem-part-1",
    )
    assert retry.delivered_quantity == pytest.approx(60.0)

    # Complete remaining 40 -> Settled & marked remedied
    final = engine.record_receipt_and_settle(
        tx_id="tx-1",
        receipt=ReceiptConfirmation(
            receipt_id="rcpt-2",
            confirmed_by="bob",
            received_quantity=40.0,
            accepted=True,
        ),
        idempotency_key="idem-part-2",
    )
    assert final.state == "Settled"
    assert final.settled_value_units == pytest.approx(35.0)
    assert final.failure_remedied is True

    # Independent verifier reproduces settlement bit-for-bit; counterparties cannot self-verify
    with pytest.raises(PermissionError, match="distinct from both provider and recipient"):
        engine.reproduce_settlement(tx_id="tx-1", verifier_id="alice")

    repro = engine.reproduce_settlement(tx_id="tx-1", verifier_id="verifier-indep")
    assert repro.matches is True
    assert repro.reproduced_settled_value_units == pytest.approx(35.0)

    # Second transaction attempting to reuse 'ev-work-1' is blocked (anti-double-counting)
    engine.propose_transaction(
        tx_id="tx-2",
        provider_id="alice",
        recipient_id="carol",
        activity_context="grain_drying",
        committed_quantity=50.0,
        unit="bushels",
        valuation=_valuation(),
    )
    engine.authorize(tx_id="tx-2", party_id="alice")
    engine.authorize(tx_id="tx-2", party_id="carol")
    engine.reserve_capacity(
        tx_id="tx-2",
        reservation=CapacityReservation(
            reservation_id="res-2",
            resource_id="dryer-2",
            reserved_units=2.0,
            resource_unit="hours",
            owner_authorized_by="alice",
        ),
    )
    with pytest.raises(EvidenceReuseError):
        engine.record_work_evidence(
            tx_id="tx-2",
            evidence=WorkEvidence(
                evidence_id="ev-work-1",
                tx_id="tx-2",
                performed_quantity=50.0,
                method_description="Attempted double count.",
                observer_id="meter-1",
            ),
        )

    # Context-scoped commitment record captures fulfilled + disclosed + remedied
    rec = engine.get_member_commitment_record(
        member_id="alice", activity_context="grain_drying"
    )
    assert rec.fulfilled_count == 1
    assert rec.voluntary_disclosures == 1
    assert rec.remedied_failures == 1


def test_formal_exchange_fsm_arbitrage_ai_matcher_and_cli(tmp_path: Path) -> None:
    formal = check_transaction_state_machine_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True

    offers = [
        ProductionOffer(
            offer_id="off-reliable",
            provider_id="mill-west",
            community_id="west",
            good_or_service="milled_lumber",
            available_quantity=100.0,
            opportunity_cost_per_unit=20.0,
            provider_reliability=0.98,
        ),
        ProductionOffer(
            offer_id="off-risky",
            provider_id="mill-south",
            community_id="south",
            good_or_service="milled_lumber",
            available_quantity=100.0,
            opportunity_cost_per_unit=19.0,
            provider_reliability=0.60,
        ),
    ]
    requests = [
        ProductionRequest(
            request_id="req-1-large",
            recipient_id="builder-north",
            community_id="north",
            community_size_tier="large",
            good_or_service="milled_lumber",
            requested_quantity=100.0,
            marginal_benefit_per_unit=35.0,
            haul_cost_per_unit_by_community={"west": 4.0, "south": 4.0},
        ),
        ProductionRequest(
            request_id="req-2-small",
            recipient_id="coop-village",
            community_id="village",
            community_size_tier="small",
            good_or_service="milled_lumber",
            requested_quantity=80.0,
            marginal_benefit_per_unit=48.0,
            haul_cost_per_unit_by_community={"west": 3.0, "south": 5.0},
        ),
    ]

    arb_ok = evaluate_arbitrage_opportunity(
        offer=offers[0],
        request=requests[1],
        transfer_and_handling_cost_per_unit=3.0,
        independent_evidence_present=True,
    )
    assert arb_ok.legitimate_arbitrage is True
    assert arb_ok.net_real_surplus_per_unit == pytest.approx(25.0)

    arb_no_ev = evaluate_arbitrage_opportunity(
        offer=offers[0],
        request=requests[1],
        transfer_and_handling_cost_per_unit=3.0,
        independent_evidence_present=False,
    )
    assert arb_no_ev.legitimate_arbitrage is False

    search = run_matcher_search(offers=offers, requests=requests)
    assert search.software_improvement_found is True
    assert search.best.matcher_name == "surplus_and_trust_aware"
    assert search.best.passed_all_guards is True
    assert search.best.trust_weighted_surplus > search.baseline.trust_weighted_surplus

    assert len(load_benchmark(Path("benchmarks"), suite="exchange_v1", split="dev").items) == 3
    assert (
        len(load_benchmark(Path("benchmarks"), suite="exchange_v1", split="held_out").items) == 5
    )

    runner = CliRunner()
    env = {"SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_ex.db'}", "COLUMNS": "160"}
    demo_res = runner.invoke(app, ["exchange", "demo"], env=env)
    assert demo_res.exit_code == 0, demo_res.stdout
    assert "usury_blocked=True" in demo_res.stdout
    assert "matches=True" in demo_res.stdout

    match_res = runner.invoke(app, ["exchange", "search-matcher"], env=env)
    assert match_res.exit_code == 0, match_res.stdout
    assert '"software_improvement_found": true' in match_res.stdout


pytestmark = pytest.mark.usefixtures("signed_scenario")
