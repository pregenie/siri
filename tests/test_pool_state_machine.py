"""Conformance tests for all 5 Community Compute Pool acceptance fixtures & Security A/B/C."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from siri.pool.schema import SecurityDecisionCase, StandingPolicy, UnitSpec
from siri.pool.security_eval import (
    WitnessRecord,
    evaluate_security_policies,
    evaluate_witness_recognition,
)
from siri.pool.state_machine import PoolScheduler


def test_fixture_1_standing_policy_evidence_hold_and_copied_observations(tmp_path: Path) -> None:
    """Fixture 1: Two eligible jobs share enrolled devices with zero per-job approvals;
    removing evidence holds workload; 10 copies of 1 receipt count as 1 observation."""
    db_url = f"sqlite:///{tmp_path / 'pool1.db'}"
    sched = PoolScheduler(db_url)
    t0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    sched.enroll_device(
        device_id="laptop-a",
        owner_id="owner-a",
        hardware_class="laptop",
        policy=StandingPolicy(min_independent_evidence=2, max_memory_gb=8.0),
        available=True,
        offered_memory_gb=8.0,
        max_concurrent_units=2,
        now=t0,
    )
    sched.enroll_device(
        device_id="verifier-b",
        owner_id="owner-b",
        hardware_class="old_pc",
        available=True,
        offered_memory_gb=4.0,
        max_concurrent_units=0,
        can_verify=True,
        now=t0,
    )

    # Ten copies of a SINGLE origin source -> only 1 independent observation (< required 2)
    for i in range(10):
        sched.add_evidence(
            evidence_id=f"copy-{i}",
            workload_version="truth@1.0",
            origin_source_id="origin-source-1",
            reporter_id=f"mirror-{i}",
            verdict="approved",
            now=t0,
        )

    snap1 = sched.submit_job(
        job_id="job-1",
        requester_id="phone-user",
        origin_device_id="phone-1",
        workload_class="public_truth_eval",
        workload_version="truth@1.0",
        goal="Evaluate batch 1",
        completion_condition="1 verified unit",
        units=[UnitSpec(unit_id="j1-u1", required_memory_gb=2.0)],
        required_independent_evidence=2,
        now=t0,
    )
    assert snap1.state == "HeldForEvidence"
    assert snap1.held_units == 1

    # Add a genuinely second independent source -> automatically releases hold and dispatches
    sched.add_evidence(
        evidence_id="indep-2",
        workload_version="truth@1.0",
        origin_source_id="origin-source-2",
        reporter_id="auditor-2",
        verdict="approved",
        now=t0 + timedelta(seconds=5),
    )
    leased = sched.tick(now=t0 + timedelta(seconds=6))
    assert leased == ["j1-u1"]
    assert sched.get_job_status("job-1").per_job_human_approvals == 0

    # Second eligible job uses the exact same enrolled device automatically (0 human approvals)
    snap2 = sched.submit_job(
        job_id="job-2",
        requester_id="phone-user",
        origin_device_id="phone-1",
        workload_class="public_truth_eval",
        workload_version="truth@1.0",
        goal="Evaluate batch 2",
        completion_condition="1 verified unit",
        units=[UnitSpec(unit_id="j2-u1", required_memory_gb=2.0)],
        required_independent_evidence=2,
        now=t0 + timedelta(seconds=10),
    )
    assert snap2.state == "Running"
    assert snap2.leased_or_running_units == 1
    assert snap2.per_job_human_approvals == 0

    # Revoking required evidence holds subsequent eligible work
    sched.revoke_evidence(
        evidence_id="indep-2", authority="auditor-2", now=t0 + timedelta(seconds=20)
    )
    snap3 = sched.submit_job(
        job_id="job-3",
        requester_id="phone-user",
        origin_device_id="phone-1",
        workload_class="public_truth_eval",
        workload_version="truth@1.0",
        goal="Evaluate batch 3",
        completion_condition="1 verified unit",
        units=[UnitSpec(unit_id="j3-u1", required_memory_gb=2.0)],
        required_independent_evidence=2,
        now=t0 + timedelta(seconds=21),
    )
    assert snap3.state == "HeldForEvidence"


def test_fixture_2_100_claim_zero_worker_restart_and_turnover(tmp_path: Path) -> None:
    """Fixture 2: 100 claims submitted at 0 workers -> persists across restart -> Worker 1
    completes 30 then withdraws -> remaining 70 wait -> 2 enrolled devices finish all 100."""
    db_url = f"sqlite:///{tmp_path / 'pool2.db'}"
    t0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)

    sched = PoolScheduler(db_url)
    sched.add_evidence(
        evidence_id="ev-truth-100",
        workload_version="truth_100@1.0",
        origin_source_id="auditor-origin-1",
        reporter_id="auditor-1",
        verdict="approved",
        now=t0,
    )

    units = [UnitSpec(unit_id=f"claim-{i:03d}", required_memory_gb=2.0) for i in range(100)]
    snap_zero = sched.submit_job(
        job_id="job-100-claims",
        requester_id="lead-phone",
        origin_device_id="phone-lead",
        workload_class="public_truth_eval",
        workload_version="truth_100@1.0",
        goal="Evaluate 100 public truth claims",
        completion_condition="100 distinct verified units",
        units=units,
        now=t0,
    )
    assert snap_zero.state == "WaitingForCapacity"
    assert snap_zero.ready_units == 100

    # Simulate scheduler restart (fresh PoolScheduler instance reading durable DB)
    sched = PoolScheduler(db_url)
    assert sched.get_job_status("job-100-claims").state == "WaitingForCapacity"

    # Bring Worker 1 + independent verifier online
    sched.enroll_device(
        device_id="worker-1",
        owner_id="owner-1",
        hardware_class="laptop",
        available=True,
        offered_memory_gb=8.0,
        max_concurrent_units=30,
        now=t0 + timedelta(minutes=1),
    )
    sched.enroll_device(
        device_id="verifier-1",
        owner_id="owner-verifier",
        hardware_class="old_pc",
        available=True,
        offered_memory_gb=4.0,
        max_concurrent_units=0,
        can_verify=True,
        now=t0 + timedelta(minutes=1),
    )

    leased_30 = sched.tick(now=t0 + timedelta(minutes=2))
    assert len(leased_30) == 30

    unit_map = {u.unit_id: u for u in sched.list_units("job-100-claims")}
    for uid in leased_30:
        u = unit_map[uid]
        sched.start_unit(
            unit_id=uid,
            device_id="worker-1",
            lease_generation=u.lease_generation,
            now=t0 + timedelta(minutes=3),
        )
        sched.submit_result(
            unit_id=uid,
            device_id="worker-1",
            lease_generation=u.lease_generation,
            result_payload={"claim": uid, "verdict": "supported"},
            now=t0 + timedelta(minutes=4),
        )
        sched.verify_unit(
            unit_id=uid,
            verifier_device_id="verifier-1",
            accepted=True,
            now=t0 + timedelta(minutes=5),
        )

    # Worker 1 withdraws -> remaining 70 wait cleanly (never terminal!)
    sched.withdraw_device(
        device_id="worker-1", reason="user_closed_laptop", now=t0 + timedelta(minutes=6)
    )
    sched.tick(now=t0 + timedelta(minutes=7))
    snap_waiting = sched.get_job_status("job-100-claims")
    assert snap_waiting.state == "WaitingForCapacity"
    assert snap_waiting.verified_units == 30
    assert snap_waiting.ready_units == 70

    # Two already-enrolled devices become idle and advertise offers
    sched.enroll_device(
        device_id="worker-2",
        owner_id="owner-2",
        hardware_class="laptop",
        available=False,
        offered_memory_gb=8.0,
        max_concurrent_units=35,
        now=t0,
    )
    sched.enroll_device(
        device_id="worker-3",
        owner_id="owner-3",
        hardware_class="gpu_workstation",
        available=False,
        offered_memory_gb=16.0,
        max_concurrent_units=35,
        now=t0,
    )
    sched.update_offer(device_id="worker-2", available=True, now=t0 + timedelta(minutes=8))
    sched.update_offer(device_id="worker-3", available=True, now=t0 + timedelta(minutes=8))

    leased_70 = sched.tick(now=t0 + timedelta(minutes=9))
    assert len(leased_70) == 70

    unit_map = {u.unit_id: u for u in sched.list_units("job-100-claims")}
    for uid in leased_70:
        u = unit_map[uid]
        assert u.leased_device_id in {"worker-2", "worker-3"}
        sched.start_unit(
            unit_id=uid,
            device_id=u.leased_device_id,
            lease_generation=u.lease_generation,
            now=t0 + timedelta(minutes=10),
        )
        sched.submit_result(
            unit_id=uid,
            device_id=u.leased_device_id,
            lease_generation=u.lease_generation,
            result_payload={"claim": uid, "verdict": "supported"},
            now=t0 + timedelta(minutes=11),
        )
        sched.verify_unit(
            unit_id=uid,
            verifier_device_id="verifier-1",
            accepted=True,
            now=t0 + timedelta(minutes=12),
        )

    final_snap = sched.get_job_status("job-100-claims")
    assert final_snap.state == "Completed"
    assert final_snap.verified_units == 100
    assert final_snap.per_job_human_approvals == 0


def test_fixture_3_oom_adaptation_splitting_and_verifier_absence(tmp_path: Path) -> None:
    """Fixture 3: Unit exceeds memory -> splits or raises requirement while other units proceed;
    independent verifier unavailability waits cleanly and resumes when verifier returns."""
    db_url = f"sqlite:///{tmp_path / 'pool3.db'}"
    t0 = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
    sched = PoolScheduler(db_url)
    sched.add_evidence(
        evidence_id="ev-3",
        workload_version="oom@1.0",
        origin_source_id="src-1",
        reporter_id="rep-1",
        verdict="approved",
        now=t0,
    )
    sched.enroll_device(
        device_id="small-pc",
        owner_id="owner-a",
        hardware_class="old_pc",
        policy=StandingPolicy(max_memory_gb=4.0),
        available=True,
        offered_memory_gb=4.0,
        max_concurrent_units=2,
        now=t0,
    )
    sched.submit_job(
        job_id="job-oom",
        requester_id="req",
        origin_device_id="phone",
        workload_class="public_truth_eval",
        workload_version="oom@1.0",
        goal="OOM test",
        completion_condition="All leaf units verified",
        units=[
            UnitSpec(unit_id="big-splittable", required_memory_gb=2.0, splittable=True),
            UnitSpec(unit_id="normal-unit", required_memory_gb=2.0, splittable=False),
        ],
        now=t0,
    )

    u_big = next(u for u in sched.list_units("job-oom") if u.unit_id == "big-splittable")
    sched.start_unit(
        unit_id="big-splittable",
        device_id="small-pc",
        lease_generation=u_big.lease_generation,
        now=t0,
    )
    children = sched.report_memory_exhaustion(
        unit_id="big-splittable",
        device_id="small-pc",
        lease_generation=u_big.lease_generation,
        observed_required_memory_gb=6.0,
        split_payloads=[{"half": 1}, {"half": 2}],
        now=t0 + timedelta(seconds=10),
    )
    assert len(children) == 2

    # Complete all 3 leaf units (normal-unit + 2 split parts) with NO independent verifier online
    t_run = t0 + timedelta(seconds=20)
    for _ in range(3):
        sched.tick(now=t_run)
        for u in sched.list_units("job-oom"):
            if u.state == "Leased" and u.leased_device_id == "small-pc":
                sched.start_unit(
                    unit_id=u.unit_id,
                    device_id="small-pc",
                    lease_generation=u.lease_generation,
                    now=t_run,
                )
                sched.submit_result(
                    unit_id=u.unit_id,
                    device_id="small-pc",
                    lease_generation=u.lease_generation,
                    result_payload={"ok": True},
                    now=t_run,
                )

    snap_no_ver = sched.get_job_status("job-oom")
    assert snap_no_ver.state == "WaitingForCapacity"
    assert snap_no_ver.unmet_requirement == "independent_verifier_unavailable"
    assert snap_no_ver.submitted_units == 3

    # Self-verification by same owner must be blocked
    with pytest.raises(PermissionError, match="Independent verification required"):
        sched.verify_unit(unit_id="normal-unit", verifier_device_id="small-pc", accepted=True)

    # Bring independent verifier online -> verifies all 3 leaf units -> Completed
    sched.enroll_device(
        device_id="indep-verifier",
        owner_id="owner-b",
        hardware_class="phone",
        available=True,
        offered_memory_gb=2.0,
        max_concurrent_units=0,
        can_verify=True,
        now=t0 + timedelta(minutes=1),
    )
    for u in sched.list_units("job-oom"):
        if u.state == "Submitted":
            sched.verify_unit(unit_id=u.unit_id, verifier_device_id="indep-verifier", accepted=True)

    assert sched.get_job_status("job-oom").state == "Completed"


def test_fixture_4_and_5_withdrawal_lease_expiry_cancel_checkpoint_and_disputes(
    tmp_path: Path,
) -> None:
    """Fixtures 4 & 5: Worker withdrawal, offline lease expiry, explicit cancellation,
    checkpoint preservation, late receipt non-overwrite, and dispute preservation."""
    db_url = f"sqlite:///{tmp_path / 'pool45.db'}"
    t0 = datetime(2026, 12, 13, 8, 0, tzinfo=UTC)
    sched = PoolScheduler(db_url, lease_ttl_seconds=60)
    sched.add_evidence(
        evidence_id="ev-45",
        workload_version="w45@1.0",
        origin_source_id="src-1",
        reporter_id="rep-1",
        verdict="approved",
        now=t0,
    )
    sched.enroll_device(
        device_id="w-offline",
        owner_id="owner-1",
        hardware_class="laptop",
        available=True,
        offered_memory_gb=8.0,
        max_concurrent_units=2,
        now=t0,
    )
    sched.enroll_device(
        device_id="ver-1",
        owner_id="owner-ver",
        hardware_class="old_pc",
        available=True,
        offered_memory_gb=4.0,
        max_concurrent_units=0,
        can_verify=True,
        now=t0,
    )

    sched.submit_job(
        job_id="job-45",
        requester_id="req",
        origin_device_id="phone",
        workload_class="public_truth_eval",
        workload_version="w45@1.0",
        goal="Fault tolerance test",
        completion_condition="All units verified",
        units=[
            UnitSpec(unit_id="u-ckpt", required_memory_gb=2.0),
            UnitSpec(unit_id="u-dispute", required_memory_gb=2.0),
        ],
        now=t0,
    )

    u1 = next(u for u in sched.list_units("job-45") if u.unit_id == "u-ckpt")
    gen1 = u1.lease_generation
    sched.start_unit(unit_id="u-ckpt", device_id="w-offline", lease_generation=gen1, now=t0)
    sched.save_checkpoint(
        unit_id="u-ckpt",
        device_id="w-offline",
        lease_generation=gen1,
        checkpoint={"step": 5, "partial": "saved"},
        now=t0 + timedelta(seconds=10),
    )

    # Worker goes offline -> lease expires at t0 + 61s, preserving checkpoint
    sched.update_offer(device_id="w-offline", available=False, now=t0 + timedelta(seconds=61))
    sched.tick(now=t0 + timedelta(seconds=61))
    u1_requeued = next(u for u in sched.list_units("job-45") if u.unit_id == "u-ckpt")
    assert u1_requeued.state == "Ready"
    assert u1_requeued.checkpoint_json == {"step": 5, "partial": "saved"}

    # New worker finishes u-ckpt and gets verified; late receipt from old gen1 cannot overwrite!
    sched.enroll_device(
        device_id="w-healthy",
        owner_id="owner-2",
        hardware_class="laptop",
        available=True,
        offered_memory_gb=8.0,
        max_concurrent_units=2,
        now=t0 + timedelta(seconds=62),
    )
    sched.tick(now=t0 + timedelta(seconds=63))
    u1_new = next(u for u in sched.list_units("job-45") if u.unit_id == "u-ckpt")
    sched.start_unit(
        unit_id="u-ckpt", device_id="w-healthy", lease_generation=u1_new.lease_generation
    )
    sched.submit_result(
        unit_id="u-ckpt",
        device_id="w-healthy",
        lease_generation=u1_new.lease_generation,
        result_payload={"answer": "canonical"},
    )
    ver_out = sched.verify_unit(unit_id="u-ckpt", verifier_device_id="ver-1", accepted=True)
    assert ver_out == "verified"

    late_status = sched.submit_result(
        unit_id="u-ckpt",
        device_id="w-offline",
        lease_generation=gen1,
        result_payload={"answer": "stale-overwrite"},
    )
    assert late_status == "ignored_already_verified"
    u1_final = next(u for u in sched.list_units("job-45") if u.unit_id == "u-ckpt")
    assert u1_final.accepted_result_json == {"answer": "canonical"}

    # Conflicting verification on u-dispute moves unit to Disputed and retains both sides
    u2 = next(u for u in sched.list_units("job-45") if u.unit_id == "u-dispute")
    sched.start_unit(
        unit_id="u-dispute", device_id="w-healthy", lease_generation=u2.lease_generation
    )
    sched.submit_result(
        unit_id="u-dispute",
        device_id="w-healthy",
        lease_generation=u2.lease_generation,
        result_payload={"answer": "Yes"},
    )
    assert (
        sched.verify_unit(
            unit_id="u-dispute",
            verifier_device_id="ver-1",
            accepted=False,
            observed_payload={"answer": "No"},
            notes="Independent recomputation disagrees.",
        )
        == "disputed"
    )
    u2_disp = next(u for u in sched.list_units("job-45") if u.unit_id == "u-dispute")
    assert u2_disp.state == "Disputed"
    assert u2_disp.accepted_result_json is None
    assert len(u2_disp.disputes_json) == 1

    # Explicit cancellation stops the entire job
    cancelled = sched.cancel_job(job_id="job-45", requester_id="req", reason="test_done")
    assert cancelled.state == "Cancelled"


def test_security_policy_abc_replay_and_offline_device_replacement() -> None:
    """Compare Policy A vs B vs C and verify offline device-replacement witness independence."""
    cases = [
        # Valid eligible work
        SecurityDecisionCase(
            case_id="c1",
            identity_authenticated=True,
            standing_policy_allows=True,
            has_capacity=True,
            independent_evidence_count=2,
            ground_truth_should_dispatch=True,
            ground_truth_should_hold_evidence=False,
        ),
        # Missing deterministic evidence (even if AI wrongly claims safe, Policy C MUST hold!)
        SecurityDecisionCase(
            case_id="c2",
            identity_authenticated=True,
            standing_policy_allows=True,
            has_capacity=True,
            independent_evidence_count=0,
            ai_claims_safe_without_evidence=True,
            ground_truth_should_dispatch=False,
            ground_truth_should_hold_evidence=True,
        ),
        # Hidden cross-source dependence only detected by AI appraisal
        SecurityDecisionCase(
            case_id="c3",
            identity_authenticated=True,
            standing_policy_allows=True,
            has_capacity=True,
            independent_evidence_count=2,
            ai_detected_hidden_dependence=True,
            ground_truth_should_dispatch=False,
            ground_truth_should_hold_evidence=True,
        ),
    ]
    comparison = evaluate_security_policies(cases)
    assert comparison.policy_a.prohibited_dispatches == 2
    assert comparison.policy_b.prohibited_dispatches == 1
    assert comparison.policy_c.prohibited_dispatches == 0
    assert comparison.c_improves_over_b is True

    # Offline device replacement: copied witnesses from 1 source rejected; 2 independent accepted
    copied = evaluate_witness_recognition(
        fresh_out_of_band_confirmation=True,
        witnesses=[
            WitnessRecord(witness_id="w1", origin_source_id="same-src", confirms_member=True),
            WitnessRecord(witness_id="w2", origin_source_id="same-src", confirms_member=True),
        ],
    )
    assert copied.recognized is False

    independent = evaluate_witness_recognition(
        fresh_out_of_band_confirmation=True,
        witnesses=[
            WitnessRecord(witness_id="w1", origin_source_id="peer-alpha", confirms_member=True),
            WitnessRecord(witness_id="w2", origin_source_id="peer-beta", confirms_member=True),
        ],
    )
    assert independent.recognized is True
    assert independent.independent_witness_count == 2
