"""Tests for Sifris Credits savings, automatic CPU/GPU/storage Work Unit earnings & PWA API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest
from credit_cases import Town
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.exclusion import ProvenActorExcludedError, ProvenExclusionRegistry
from siri.crypto_gate.schema import TruthObservation
from siri.exchange.siri_credits import (
    CreditIntegrityViolation,
    check_siri_credits_fsm_spec,
)
from siri.exchange.value import Acceptance, digest
from siri.node.rehearsal import paired_client
from siri.node.server import create_node_app
from siri.pool.schema import StandingPolicy, UnitSpec
from siri.pool.state_machine import PoolScheduler


def test_siri_credits_fsm_formal_proof() -> None:
    formal = check_siri_credits_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True


def test_automatic_signed_pool_earnings_with_strict_conservation(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'credits.db'}"
    town = Town(db_url)
    ledger = town.ledger
    town.start()
    devon_kp = town.keys["devon"]
    sched = PoolScheduler(db_url)
    task = digest({"workload_class": "public_truth_eval", "workload_version": "v1", "payload": {}})
    order = town.order("case").model_copy(
        update={
            "service": "evaluation",
            "job_id": "job-eval-1",
            "unit_id": "u-cpu-1",
            "task_sha256": task,
        }
    )
    q = ledger.quote(order)
    ledger.fund(town.terms(q))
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
        owner_id="sam",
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
    d = town.delivery(q).model_copy(
        update={"output_sha256": digest({"answer": "verified"}), "lease_generation": 1}
    )

    def verify(signed: Acceptance) -> str:
        return sched.verify_unit(
            unit_id="u-cpu-1",
            verifier_device_id="sam-verifier-pc",
            accepted=True,
            observed_payload={"credit": signed.model_dump()},
        )

    with pytest.raises(CreditIntegrityViolation):
        verify(town.accept(q, d.model_copy(update={"lease_generation": 2})))
    assert sched.list_units("job-eval-1")[0].state == "Submitted"
    assert ledger.get_savings("devon").savings_balance_exact == "0"
    assert verify(town.accept(q, d)) == "verified"
    assert verify(town.accept(q, d)) == "already_verified"
    assert ledger.get_savings("devon", elapsed_days=365).savings_balance_exact == "1/1000"
    assert ledger.get_savings("sam").savings_balance_exact == "1/20000"
    assert ledger.receipt("case")["state"] == "paid"
    # Retain exact savings and spending checks with a fractional amount.
    ledger.spend_savings(
        entry_id="spend",
        from_member_id="devon",
        to_member_id="marcus",
        credits="1/2000",
        sender_keypair=devon_kp,
    )
    assert ledger.get_savings("devon").savings_balance_exact == "1/2000"
    assert ledger.get_savings("devon").earned_from_compute_exact == "1/1000"

    # Proven excluded bank cannot receive or spend Sifris Credits!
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
    web_app = create_node_app(isolated_fixture=True, database_url=db_url)
    with paired_client(web_app) as client:
        classic = client.get("/classic.html").text
        assert "Sifris Credits Savings &amp; Computer Work Earnings" in classic
        Town(db_url).earn(client)
        assert client.post("/api/credits/record-work", json={"work_units": "99"}).status_code == 410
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
            == 400
        )
        # The separately signed path is exercised in the preceding ledger test.
        assert client.get("/api/credits/savings/devon").json()["savings_balance_exact"] == "18"
        assert client.get("/api/credits/audit").json()["strict_conservation_holds"] is True

    runner = CliRunner()
    env = {"SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_credits.db'}", "COLUMNS": "160"}
    res = runner.invoke(app, ["exchange", "credits-demo"], env=env)
    assert res.exit_code == 0, res.stdout
    assert "balance=3" in res.stdout
    assert "conserved=True" in res.stdout


pytestmark = pytest.mark.usefixtures("signed_scenario")
