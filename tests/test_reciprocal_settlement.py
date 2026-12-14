"""Conformance tests for all 5 independent acceptance tests in SIRI_PRODUCTION_DEBT_SETTLEMENT."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.exchange.reciprocal_settlement import (
    FractionalLendingViolation,
    InsufficientFallbackTriggerError,
    InsufficientUnreservedCapacityError,
    NonLegalGovernanceViolation,
    ReciprocalSettlementMachine,
    UnauthorizedResourceError,
    booking_minutes,
    check_reciprocal_settlement_fsm_spec,
    two_member_shapley_shares,
)
from siri.exchange.state_machine import UsuryGuardViolation


def test_acceptance_1_exclusive_locking_prevents_concurrent_double_pledging(
    tmp_path: Path,
) -> None:
    """Acceptance Test 1: Offer the same asset or capacity interval to two loans concurrently;
    total confirmed allocations must stay within verified availability."""
    m = ReciprocalSettlementMachine(f"sqlite:///{tmp_path / 'acc1.db'}")
    m.register_capacity_slot(
        asset_id="dryer-1",
        owner_id="orig-a",
        asset_kind="equipment",
        unit="unit",
        total_available=1,
    )
    m.register_capacity_slot(
        asset_id="sorter-1",
        owner_id="debtor-b",
        asset_kind="sorter",
        unit="hours",
        total_available=5,
        normal_output_rate_per_hour=200,
        conservative_output_rate_per_hour=160,
    )

    m.create_obligation(
        obligation_id="loan-1",
        debtor_id="debtor-b",
        creditor_id="orig-a",
        originator_asset_id="dryer-1",
        advance_asset_quantity=1,
        verified_principal=800,
        unit_label="accepted_kg",
        truth_evidence_ref="ev-1",
        fallback_asset_id="sorter-1",
    )

    # Attempting to pledge the SAME dryer-1 OR the SAME sorter-1 interval to a second loan fails!
    with pytest.raises(InsufficientUnreservedCapacityError, match="Cannot double-pledge"):
        m.create_obligation(
            obligation_id="loan-2",
            debtor_id="debtor-b",
            creditor_id="orig-a",
            originator_asset_id="dryer-1",
            advance_asset_quantity=1,
            verified_principal=160,
            unit_label="accepted_kg",
            truth_evidence_ref="ev-2",
            fallback_asset_id="sorter-1",
        )

    slot_orig = m.get_capacity_slot("dryer-1")
    slot_fb = m.get_capacity_slot("sorter-1")
    assert slot_orig is not None and Fraction(slot_orig.reserved_exact) == Fraction(1)
    assert slot_fb is not None and Fraction(slot_fb.reserved_exact) == Fraction(5)


def test_acceptance_2_clock_forward_zero_interest_zero_markup_zero_legal(tmp_path: Path) -> None:
    """Acceptance Test 2: Move clock forward with constant contributions -> debt and gain
    remain identical; fractional lending, interest, fixed advance markup, and courts forbidden."""
    m = ReciprocalSettlementMachine(f"sqlite:///{tmp_path / 'acc2.db'}")
    m.register_capacity_slot(
        asset_id="a1", owner_id="orig", asset_kind="tool", unit="unit", total_available=1
    )
    m.register_capacity_slot(
        asset_id="f1",
        owner_id="debtor",
        asset_kind="mill",
        unit="hours",
        total_available=10,
        normal_output_rate_per_hour=100,
        conservative_output_rate_per_hour=80,
    )

    with pytest.raises(FractionalLendingViolation):
        m.create_obligation(
            obligation_id="bad-frac",
            debtor_id="debtor",
            creditor_id="orig",
            originator_asset_id="a1",
            advance_asset_quantity=1,
            verified_principal=800,
            unit_label="kg",
            truth_evidence_ref="ev",
            fallback_asset_id="f1",
            backing_ratio=0.8,
        )
    with pytest.raises(UsuryGuardViolation):
        m.create_obligation(
            obligation_id="bad-rate",
            debtor_id="debtor",
            creditor_id="orig",
            originator_asset_id="a1",
            advance_asset_quantity=1,
            verified_principal=800,
            unit_label="kg",
            truth_evidence_ref="ev",
            fallback_asset_id="f1",
            interest_rate=0.01,
        )
    with pytest.raises(UsuryGuardViolation, match="fixed markup"):
        m.create_obligation(
            obligation_id="bad-markup",
            debtor_id="debtor",
            creditor_id="orig",
            originator_asset_id="a1",
            advance_asset_quantity=1,
            verified_principal=800,
            unit_label="kg",
            truth_evidence_ref="ev",
            fallback_asset_id="f1",
            fixed_advance_markup=25,
        )
    with pytest.raises(NonLegalGovernanceViolation):
        m.create_obligation(
            obligation_id="bad-legal",
            debtor_id="debtor",
            creditor_id="orig",
            originator_asset_id="a1",
            advance_asset_quantity=1,
            verified_principal=800,
            unit_label="kg",
            truth_evidence_ref="ev",
            fallback_asset_id="f1",
            legal_enforcement_involved=True,
        )

    m.create_obligation(
        obligation_id="clean-ob",
        debtor_id="debtor",
        creditor_id="orig",
        originator_asset_id="a1",
        advance_asset_quantity=1,
        verified_principal=800,
        unit_label="kg",
        truth_evidence_ref="ev-clean",
        fallback_asset_id="f1",
    )
    assert m.balance_after_elapsed_days("clean-ob", 0.0) == Fraction(800)
    assert m.balance_after_elapsed_days("clean-ob", 3650.0) == Fraction(800)


def test_acceptance_3_idempotent_replay_conflict_flagging_and_undisputed_split(
    tmp_path: Path,
) -> None:
    """Acceptance Test 3: Exact replay is a no-op; conflicting quantity under same receipt ID
    is flagged for review without mutating balance; undisputed part processes while disputed holds;
    silence/unanswered_message cannot trigger fallback."""
    m = ReciprocalSettlementMachine(f"sqlite:///{tmp_path / 'acc3.db'}")
    m.register_capacity_slot(
        asset_id="a1", owner_id="orig", asset_kind="tool", unit="unit", total_available=1
    )
    m.register_capacity_slot(
        asset_id="f1",
        owner_id="debtor",
        asset_kind="sorter",
        unit="hours",
        total_available=5,
        normal_output_rate_per_hour=200,
        conservative_output_rate_per_hour=160,
    )
    m.create_obligation(
        obligation_id="ob-3",
        debtor_id="debtor",
        creditor_id="orig",
        originator_asset_id="a1",
        advance_asset_quantity=1,
        verified_principal=800,
        unit_label="kg",
        truth_evidence_ref="ev-3",
        fallback_asset_id="f1",
    )

    # Silence alone cannot trigger fallback
    with pytest.raises(InsufficientFallbackTriggerError):
        m.trigger_fallback(
            obligation_id="ob-3", trigger_kind="unanswered_message", verifier_id="ver-1"
        )

    # Partition/disagreement: 400 kg undisputed credits immediately; 100 kg disputed held pending
    r1 = m.record_primary_delivery(
        obligation_id="ob-3",
        settlement_id="rcpt-1",
        undisputed_qty=400,
        disputed_qty=100,
        verifier_id="ver-1",
    )
    assert r1.status == "credited"
    assert r1.remaining_after_exact == "400"
    assert r1.disputed_exact == "100"

    # Exact replay -> no-op
    r1_dup = m.record_primary_delivery(
        obligation_id="ob-3",
        settlement_id="rcpt-1",
        undisputed_qty=400,
        disputed_qty=100,
        verifier_id="ver-1",
    )
    assert r1_dup.status == "idempotent_replay_noop"
    assert r1_dup.remaining_after_exact == "400"

    # Conflicting quantity under SAME receipt ID -> flagged for independent review, balance safe!
    r1_conflict = m.record_primary_delivery(
        obligation_id="ob-3",
        settlement_id="rcpt-1",
        undisputed_qty=550,
        disputed_qty=0,
        verifier_id="ver-2",
    )
    assert r1_conflict.status == "conflict_flagged"
    assert r1_conflict.remaining_after_exact == "400"
    replay = m.replay("ob-3")
    assert replay.conflict_count == 1
    assert replay.disputed_pending_exact == "100"
    assert replay.consistent is True


def test_acceptance_4_and_5_worked_shapley_booking_access_revocation_and_failed_project(
    tmp_path: Path,
) -> None:
    """Acceptance Tests 4 & 5: Exact Shapley (60/40 of 100 kg), 800 kg -> 500 kg -> 90 min +
    45/2 min buffer -> 240 kg leaves 60 kg -> final 60 kg revokes access & releases reserve;
    failed project creates zero output-share debt while Account 2 verified service still settles."""
    assert two_member_shapley_shares(40, 20, 100) == (Fraction(60), Fraction(40))
    assert two_member_shapley_shares(0, 0, 0) == (Fraction(0), Fraction(0))
    assert booking_minutes(800, 160) == Fraction(300)

    m = ReciprocalSettlementMachine(f"sqlite:///{tmp_path / 'acc45.db'}")
    m.register_capacity_slot(
        asset_id="dryer-attach", owner_id="orig", asset_kind="dryer", unit="unit", total_available=2
    )
    m.register_capacity_slot(
        asset_id="sorter-b",
        owner_id="debtor",
        asset_kind="sorter",
        unit="hours",
        total_available=5,
        normal_output_rate_per_hour=200,
        conservative_output_rate_per_hour=160,
        authorized_operators=["debtor", "facility-op"],
    )

    m.create_obligation(
        obligation_id="ob-800",
        debtor_id="debtor",
        creditor_id="orig",
        originator_asset_id="dryer-attach",
        advance_asset_quantity=1,
        verified_principal=800,
        unit_label="accepted_kg",
        truth_evidence_ref="ev-800",
        fallback_asset_id="sorter-b",
        contribution_service_spec="Commissioned dryer -> 1 maintenance visit",
        contribution_comp_amount=1,
    )

    # Deliver 500 kg primary -> 300 kg remain -> surplus fallback hours released dynamically!
    p1 = m.record_primary_delivery(
        obligation_id="ob-800",
        settlement_id="prim-500",
        undisputed_qty=500,
        verifier_id="ver-indep",
    )
    assert p1.remaining_after_exact == "300"
    # Initial lock was 800/160 = 5h; needed now is 300/160 = 15/8 h; released = 25/8 h
    assert Fraction(p1.released_fallback_hours_exact) == Fraction(25, 8)

    # Exact booking plan: 90 min scheduled + 45/2 (22.5) min buffer
    plan = m.compute_substitute_booking("ob-800")
    assert Fraction(plan.scheduled_minutes_exact) == Fraction(90)
    assert Fraction(plan.buffer_minutes_exact) == Fraction(45, 2)

    m.trigger_fallback(
        obligation_id="ob-800",
        trigger_kind="debtor_reported_inability",
        verifier_id="ver-indep",
    )

    # Unauthorized operator is rejected
    with pytest.raises(UnauthorizedResourceError, match="not authorized to operate"):
        m.record_substitute_output(
            obligation_id="ob-800",
            settlement_id="bad-op",
            asset_id="sorter-b",
            operator_id="stranger",
            accepted_output_qty=100,
            verifier_id="ver-indep",
        )

    # Substitute delivers 240 kg -> exactly 60 kg remain (matching buffer 45/2 min at 160 kg/hr)
    s1 = m.record_substitute_output(
        obligation_id="ob-800",
        settlement_id="sub-240",
        asset_id="sorter-b",
        operator_id="facility-op",
        accepted_output_qty=240,
        verifier_id="ver-indep",
    )
    assert s1.remaining_after_exact == "60"
    assert booking_minutes(60, 160) == Fraction(45, 2)

    # Remaining 60 kg delivered -> Settled, access revoked, all fallback capacity released!
    s2 = m.record_substitute_output(
        obligation_id="ob-800",
        settlement_id="sub-60",
        asset_id="sorter-b",
        operator_id="facility-op",
        accepted_output_qty=60,
        verifier_id="ver-indep",
    )
    assert s2.state == "Settled"
    assert s2.access_revoked is True
    lock = m.get_lock("ob-800", "debtor_fallback")
    assert lock is not None and lock.status == "Released" and lock.access_revoked is True
    sorter_slot = m.get_capacity_slot("sorter-b")
    assert sorter_slot is not None and Fraction(sorter_slot.reserved_exact) == Fraction(0)

    # Account 3: Shapley shares on 100 kg surplus -> (60, 40)
    assert m.record_production_surplus_shapley(
        obligation_id="ob-800",
        originator_only_surplus=40,
        debtor_only_surplus=20,
        combined_surplus=100,
    ) == (Fraction(60), Fraction(40))

    # Failed project with peer co-commitment: zero surplus creates ZERO debt,
    # while Account 2 verified service still settles cleanly!
    m.register_capacity_slot(
        asset_id="peer-sorter",
        owner_id="peer-co",
        asset_kind="sorter",
        unit="hours",
        total_available=4,
        normal_output_rate_per_hour=200,
        conservative_output_rate_per_hour=100,
        authorized_operators=["peer-co"],
    )
    m.create_obligation(
        obligation_id="ob-failed-proj",
        debtor_id="asset-light-member",
        creditor_id="orig",
        originator_asset_id="dryer-attach",
        advance_asset_quantity=1,
        verified_principal=200,
        unit_label="accepted_kg",
        truth_evidence_ref="ev-peer",
        fallback_asset_id="peer-sorter",
        peer_cocommitter_authorized=True,
        contribution_service_spec="Commissioning visit",
        contribution_comp_amount=1,
    )
    # Harvest fails (-50 net surplus) -> Shapley returns (0, 0), NEVER adds debt!
    assert m.record_production_surplus_shapley(
        obligation_id="ob-failed-proj",
        originator_only_surplus=0,
        debtor_only_surplus=0,
        combined_surplus=-50,
    ) == (Fraction(0), Fraction(0))
    assert m.balance_after_elapsed_days("ob-failed-proj", 30.0) == Fraction(200)
    m.settle_contribution_compensation(
        obligation_id="ob-failed-proj", amount_settled=1, verifier_id="ver-indep"
    )
    assert m.replay("ob-failed-proj").contribution_comp_settled_exact == "1"

    # Pledged fallback physically breaks -> AwaitingReplacementCapacity, frozen balance, no seizure
    broken = m.report_fallback_unavailable(
        obligation_id="ob-failed-proj", reason="bearing_seized"
    )
    assert broken.state == "AwaitingReplacementCapacity"
    assert Fraction(broken.remaining_principal_exact) == Fraction(200)

    # Replacement fallback attached -> resumes cleanly
    m.register_capacity_slot(
        asset_id="backup-sorter",
        owner_id="peer-co-2",
        asset_kind="sorter",
        unit="hours",
        total_available=4,
        normal_output_rate_per_hour=200,
        conservative_output_rate_per_hour=100,
        authorized_operators=["peer-co-2"],
    )
    resumed = m.attach_replacement_fallback(
        obligation_id="ob-failed-proj",
        replacement_asset_id="backup-sorter",
        peer_cocommitter_authorized=True,
    )
    assert resumed.state == "CompensatingViaResources"


def test_formal_check_and_cli_settlement_demo(tmp_path: Path) -> None:
    formal = check_reciprocal_settlement_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True

    runner = CliRunner()
    env = {"SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_settle.db'}", "COLUMNS": "160"}
    res = runner.invoke(app, ["exchange", "settlement-demo"], env=env)
    assert res.exit_code == 0, res.stdout
    assert "scheduled=90 min, buffer=45/2 min" in res.stdout
    assert "state=Settled" in res.stdout
    assert "access_revoked=True" in res.stdout
    assert "shapley_shares=(60, 40)" in res.stdout


pytestmark = pytest.mark.usefixtures("signed_scenario")
