"""Tests for SIRI Credits savings, automatic CPU/GPU/storage Work Unit earnings & PWA API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.exclusion import ProvenActorExcludedError, ProvenExclusionRegistry
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.crypto_gate.schema import TruthObservation
from siri.exchange.reciprocal_settlement import FractionalLendingViolation
from siri.exchange.siri_credits import (
    CreditIntegrityViolation,
    SiriCreditsLedger,
    check_siri_credits_fsm_spec,
)
from siri.exchange.state_machine import UsuryGuardViolation
from siri.node.server import create_node_app
from siri.pool.schema import StandingPolicy, UnitSpec
from siri.pool.state_machine import PoolScheduler


def test_siri_credits_fsm_formal_proof() -> None:
    formal = check_siri_credits_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True


def test_automatic_pool_cpu_and_storage_earnings_increment_savings_with_strict_conservation(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'credits.db'}"
    ledger = SiriCreditsLedger(db_url)
    sched = PoolScheduler(db_url)
    marcus_kp = Ed25519KeyPair(key_id="marcus")
    devon_kp = Ed25519KeyPair(key_id="devon")
    sam_kp = Ed25519KeyPair(key_id="sam-verifier")

    # 1. Marcus locks 100 real shop Production Credits 1:1 into SIRI Credits
    ledger.register_backing_capacity(
        asset_id="marcus-shop-1",
        owner_id="marcus",
        asset_kind="machine_shop",
        unit="production_credits",
        total_available=100,
    )
    with pytest.raises(FractionalLendingViolation):
        ledger.lock_backing_to_credits(
            entry_id="bad-frac",
            asset_id="marcus-shop-1",
            member_id="marcus",
            credits=50,
            verifier_id="sam-verifier",
            backing_ratio=0.5,
        )
    with pytest.raises(UsuryGuardViolation):
        ledger.lock_backing_to_credits(
            entry_id="bad-usury",
            asset_id="marcus-shop-1",
            member_id="marcus",
            credits=50,
            verifier_id="sam-verifier",
            interest_rate=0.04,
        )

    ledger.lock_backing_to_credits(
        entry_id="lock-100",
        asset_id="marcus-shop-1",
        member_id="marcus",
        credits=100,
        verifier_id="sam-verifier",
        signer_keypair=marcus_kp,
    )
    ledger.fund_job_escrow(
        entry_id="esc-1",
        job_id="job-eval-1",
        requester_id="marcus",
        credits=40,
    )

    # 2. Devon's opted-in retired laptop completes a PoolScheduler unit verified by Sam's device
    sched.enroll_device(
        device_id="devon-laptop",
        owner_id="devon",
        hardware_class="old_pc",
        policy=StandingPolicy(
            allowed_workload_classes=["public_truth_eval"],
            max_memory_gb=4.0,
            min_independent_evidence=0,
        ),
        available=True,
        offered_memory_gb=4.0,
        max_concurrent_units=1,
    )
    sched.enroll_device(
        device_id="sam-verifier-pc",
        owner_id="sam-verifier",
        hardware_class="server",
        policy=StandingPolicy(allowed_workload_classes=["public_truth_eval"], max_memory_gb=8.0),
        available=True,
        offered_memory_gb=8.0,
        max_concurrent_units=0,
        can_verify=True,
    )
    job_snap = sched.submit_job(
        job_id="job-eval-1",
        requester_id="marcus",
        origin_device_id="marcus-phone",
        workload_class="public_truth_eval",
        workload_version="v1",
        goal="Evaluate dryer insulation model",
        completion_condition="Verified",
        units=[UnitSpec(unit_id="u-cpu-1", required_memory_gb=2.0)],
        required_independent_evidence=0,
    )
    assert job_snap.state == "Running"
    sched.submit_result(
        unit_id="u-cpu-1",
        device_id="devon-laptop",
        lease_generation=1,
        result_payload={"answer": "verified"},
    )
    sched.verify_unit(unit_id="u-cpu-1", verifier_device_id="sam-verifier-pc", accepted=True)

    # Auto-settle verified PoolScheduler unit -> Devon earns 12 SIRI Credits automatically!
    p1 = ledger.settle_verified_pool_unit(
        job_id="job-eval-1",
        unit_id="u-cpu-1",
        credits_for_unit=12,
        resource_kind="cpu_hours",
        verifier_keypair=sam_kp,
    )
    assert p1.status == "applied"
    assert p1.recipient_balance_after_exact == "12"

    # Replaying exact same pool settlement is a safe no-op (never double-pays!)
    p1_dup = ledger.settle_verified_pool_unit(
        job_id="job-eval-1",
        unit_id="u-cpu-1",
        credits_for_unit=12,
        resource_kind="cpu_hours",
    )
    assert p1_dup.status == "idempotent_replay_noop"

    # Self-verification blocked!
    with pytest.raises(CreditIntegrityViolation, match="cannot self-credit"):
        ledger.credit_verified_work(
            entry_id="self-cheat",
            job_id="job-eval-1",
            worker_owner_id="devon",
            resource_kind="storage_gb_hours",
            work_units=6,
            credits_per_work_unit=1,
            verifier_id="devon",
        )

    # Devon also earns 6 SIRI Credits from verified storage hosting -> 18 SIRI Credits saved!
    ledger.credit_verified_work(
        entry_id="sto-6",
        job_id="job-eval-1",
        worker_owner_id="devon",
        resource_kind="storage_gb_hours",
        work_units=6,
        credits_per_work_unit=1,
        verifier_id="rosa-verifier",
    )
    # Unbacked printing beyond remaining escrow (22 left, tries 50) -> BLOCKED!
    with pytest.raises(CreditIntegrityViolation, match="unbacked printing"):
        ledger.credit_verified_work(
            entry_id="print-50",
            job_id="job-eval-1",
            worker_owner_id="devon",
            resource_kind="gpu_hours",
            work_units=50,
            credits_per_work_unit=1,
            verifier_id="sam-verifier",
        )

    # Savings hold exact value over 365 days (0% interest, 0 holding fees)
    assert ledger.get_savings("devon", elapsed_days=365.0).savings_balance_exact == "18"

    # Devon spends 15 SIRI Credits for Marcus's shop repair -> 3 SIRI Credits remain in savings
    ledger.spend_savings(
        entry_id="spend-15",
        from_member_id="devon",
        to_member_id="marcus",
        credits=15,
        sender_keypair=devon_kp,
        notes="Bicycle frame repair",
    )
    sav = ledger.get_savings("devon")
    assert sav.savings_balance_exact == "3"
    assert sav.earned_from_compute_exact == "12"
    assert sav.earned_from_storage_exact == "6"

    # Proven excluded bank cannot receive or spend SIRI Credits!
    t0 = datetime.now(tz=UTC)
    ProvenExclusionRegistry(db_url).record_proven_exclusion(
        exclusion_id="ex-bank",
        actor_id="mega-bank",
        actor_category="bank",
        violation_kind="fractional_unbacked_issuance",
        corroborating_observations=[
            TruthObservation(
                observation_id="o1",
                origin_source_id="a1",
                observed_at=t0 - timedelta(seconds=5),
                supports_claim=True,
            ),
            TruthObservation(
                observation_id="o2",
                origin_source_id="a2",
                observed_at=t0 - timedelta(seconds=5),
                supports_claim=True,
            ),
        ],
    )
    with pytest.raises(ProvenActorExcludedError):
        ledger.spend_savings(
            entry_id="pay-bank",
            from_member_id="devon",
            to_member_id="mega-bank",
            credits=1,
        )

    # Full independent conservation audit: 100 circulating == 100 locked backing!
    audit = ledger.audit_conservation()
    assert audit.strict_conservation_holds is True
    assert Fraction(audit.total_circulating_credits_exact) == Fraction(100)
    assert Fraction(audit.net_locked_backing_exact) == Fraction(100)


def test_siri_credits_pwa_api_and_cli_demo(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'credits_api.db'}"
    web_app = create_node_app(database_url=db_url)
    with TestClient(web_app) as client:
        assert "SIRI Credits Savings &amp; Computer Work Earnings" in client.get("/").text
        assert (
            client.post(
                "/api/exchange/assets",
                json={
                    "asset_id": "shop-1",
                    "owner_id": "marcus",
                    "asset_kind": "shop",
                    "unit": "pc",
                    "total_available": "100",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/credits/lock-backing",
                json={
                    "entry_id": "lb-1",
                    "asset_id": "shop-1",
                    "member_id": "marcus",
                    "credits": "100",
                    "verifier_id": "sam",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/credits/fund-escrow",
                json={
                    "entry_id": "fe-1",
                    "job_id": "j1",
                    "requester_id": "marcus",
                    "credits": "30",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/credits/record-work",
                json={
                    "entry_id": "wk-1",
                    "job_id": "j1",
                    "worker_owner_id": "devon",
                    "resource_kind": "cpu_hours",
                    "work_units": "18",
                    "credits_per_work_unit": "1",
                    "verifier_id": "sam",
                },
            ).status_code
            == 200
        )
        assert client.get("/api/credits/savings/devon").json()["savings_balance_exact"] == "18"
        assert (
            client.post(
                "/api/credits/spend",
                json={
                    "entry_id": "sp-1",
                    "from_member_id": "devon",
                    "to_member_id": "marcus",
                    "credits": "15",
                },
            ).status_code
            == 200
        )
        assert client.get("/api/credits/savings/devon").json()["savings_balance_exact"] == "3"
        assert client.get("/api/credits/audit").json()["strict_conservation_holds"] is True

    runner = CliRunner()
    env = {"SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_credits.db'}", "COLUMNS": "160"}
    res = runner.invoke(app, ["exchange", "credits-demo"], env=env)
    assert res.exit_code == 0, res.stdout
    assert "balance=3" in res.stdout
    assert "conserved=True" in res.stdout
