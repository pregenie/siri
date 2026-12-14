"""Tests for SIRI Alpha 1 Pool Telemetry, Bottleneck Attribution & Quarter-End Scaling Reporter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from siri.node.rehearsal import paired_client
from siri.node.schema import DeviceConditionSnapshot
from siri.node.server import create_node_app
from siri.pool.schema import StandingPolicy, UnitSpec, VerificationDecision
from siri.pool.state_machine import PoolScheduler
from siri.pool.telemetry import (
    PoolJobTelemetry,
    PoolScalingPoint,
    ResourceMeasurements,
    build_quarter_end_summary,
    compare_scaling_runs,
    compute_scheduler_job_telemetry,
    render_scaling_report_markdown,
)
from siri.pool.worker import PoolCoordinatorClient, PoolWorker, WorkerConfig


def _run_deterministic_workload(
    tmp_path: Path,
    *,
    db_name: str,
    job_id: str,
    unit_count: int,
    worker_count: int,
    seconds_per_unit_wave: int,
    include_verifier_wait: bool = False,
    include_withdrawal: bool = False,
    energy_wh: float | None = None,
) -> tuple[PoolScheduler, PoolJobTelemetry]:
    """Run a deterministic simulated workload with exact timestamps for reproducible telemetry."""
    sched = PoolScheduler(f"sqlite:///{tmp_path / db_name}")
    t0 = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)

    # Submit with zero workers initially -> 10s capacity wait
    specs = [
        UnitSpec(unit_id=f"{job_id}-u{i}", payload={"idx": i}, required_memory_gb=2.0)
        for i in range(unit_count)
    ]
    sched.submit_job(
        job_id=job_id,
        requester_id="alice",
        origin_device_id="phone-alice",
        workload_class="public_truth_eval",
        workload_version="truth@1.0",
        goal="Deterministic scaling benchmark",
        completion_condition="All leaf units verified",
        units=specs,
        required_independent_evidence=0,
        now=t0,
    )

    # Enroll compute workers at t0 + 10s
    t = t0 + timedelta(seconds=10)
    hw_classes: list[Any] = ["laptop", "old_pc", "gpu_workstation", "server"]
    for w in range(worker_count):
        sched.enroll_device(
            device_id=f"worker-{w}",
            owner_id=f"owner-w{w}",
            hardware_class=hw_classes[w % len(hw_classes)],
            policy=StandingPolicy(require_verified_evidence=False, max_stop_delay_ms=1000.0),
            available=True,
            offered_memory_gb=8.0,
            max_concurrent_units=1,
            can_verify=False,
            now=t,
        )

    if not include_verifier_wait:
        sched.enroll_device(
            device_id="verifier-indep",
            owner_id="owner-verifier",
            hardware_class="old_pc",
            policy=StandingPolicy(require_verified_evidence=False),
            available=True,
            offered_memory_gb=4.0,
            max_concurrent_units=0,
            can_verify=True,
            now=t,
        )

    sched.tick(now=t)

    # Optionally withdraw worker-0 mid-run after 1st wave
    withdrew = False
    while True:
        units = sched.list_units(job_id)
        leased = [u for u in units if u.state == "Leased"]
        submitted = [u for u in units if u.state == "Submitted"]
        if not leased and not submitted:
            if include_verifier_wait:
                break
            break

        if leased:
            for u in leased:
                assert u.leased_device_id is not None
                sched.start_unit(
                    unit_id=u.unit_id,
                    device_id=u.leased_device_id,
                    lease_generation=u.lease_generation,
                    now=t + timedelta(seconds=1),
                )
            t = t + timedelta(seconds=seconds_per_unit_wave)
            if include_withdrawal and not withdrew and worker_count >= 2:
                withdrew = True
                sched.withdraw_device(
                    device_id="worker-0",
                    reason="owner_unplugged",
                    stop_delay_ms=125.5,
                    now=t,
                )
                # Submit remaining non-withdrawn running units
                for u in sched.list_units(job_id):
                    if u.state == "Running" and u.leased_device_id is not None:
                        sched.submit_result(
                            unit_id=u.unit_id,
                            device_id=u.leased_device_id,
                            lease_generation=u.lease_generation,
                            result_payload={"verdict": "supported"},
                            now=t,
                        )
                sched.tick(now=t)
                continue

            for u in leased:
                assert u.leased_device_id is not None
                sched.submit_result(
                    unit_id=u.unit_id,
                    device_id=u.leased_device_id,
                    lease_generation=u.lease_generation,
                    result_payload={"verdict": "supported"},
                    now=t,
                )

        if include_verifier_wait and all(u.state == "Submitted" for u in sched.list_units(job_id)):
            t = t + timedelta(seconds=15)
            sched.enroll_device(
                device_id="verifier-indep",
                owner_id="owner-verifier",
                hardware_class="old_pc",
                policy=StandingPolicy(require_verified_evidence=False),
                available=True,
                offered_memory_gb=4.0,
                max_concurrent_units=0,
                can_verify=True,
                now=t,
            )
            sched.tick(now=t)
            include_verifier_wait = False

        if not include_verifier_wait:
            for u in sched.list_units(job_id):
                if u.state == "Submitted":
                    t = t + timedelta(seconds=2)
                    sched.verify_unit(
                        unit_id=u.unit_id,
                        verifier_device_id="verifier-indep",
                        accepted=True,
                        observed_payload={"verdict": "supported"},
                        now=t,
                    )

        if sched.get_job_status(job_id).state == "Completed":
            break

    meas = ResourceMeasurements(
        bytes_sent=1024 * unit_count,
        bytes_received=2048 * unit_count,
        energy_wh=energy_wh,
        hosting_cost_usd=0.0,
        electricity_cost_usd=0.02 if energy_wh is not None else None,
    )
    tel = compute_scheduler_job_telemetry(sched, job_id, measurements=meas)
    return sched, tel


def test_job_telemetry_timing_roles_unknown_energy_and_withdrawal(tmp_path: Path) -> None:
    """Verify exact timing, role separation, unknown energy labeling, and stop-delay capture."""
    sched, tel = _run_deterministic_workload(
        tmp_path,
        db_name="tel_single.db",
        job_id="job-tel-1",
        unit_count=4,
        worker_count=2,
        seconds_per_unit_wave=20,
        include_withdrawal=True,
        energy_wh=None,
    )

    assert tel.final_state == "Completed"
    assert tel.per_job_human_approvals == 0
    assert tel.capacity_only_failures == 0
    assert tel.verified_units == 4
    assert tel.queue_wait_seconds == 10.0
    assert tel.waiting_for_capacity_seconds >= 10.0
    assert tel.time_to_first_verified_seconds is not None
    assert tel.time_to_final_verified_seconds is not None
    assert tel.time_to_final_verified_seconds >= tel.time_to_first_verified_seconds
    assert tel.verified_cases_per_hour is not None and tel.verified_cases_per_hour > 0.0

    # Role separation & hardware classes
    assert tel.interface_devices == ["phone-alice"]
    assert tel.verifier_devices == ["verifier-indep"]
    assert tel.verifier_owners == ["owner-verifier"]
    assert len(tel.compute_devices) >= 1
    assert "laptop" in tel.hardware_classes
    assert "old_pc" in tel.hardware_classes

    # Unavailable energy MUST be labeled literally "unknown"
    assert tel.energy_wh is None
    assert tel.energy_per_case_wh == "unknown"

    # Withdrawal stop delay captured
    assert tel.withdrawals_observed >= 1
    assert tel.max_stop_delay_ms == 125.5

    # Quarter-end summary across scheduler
    summary = build_quarter_end_summary(sched)
    assert summary.total_jobs == 1
    assert summary.completed_jobs == 1
    assert summary.decision_1_zero_approval_target_met is True
    assert summary.decision_1_zero_capacity_failure_target_met is True
    assert summary.all_withdrawals_within_policy_bound is True
    assert summary.distinct_interface_devices == 1
    assert summary.distinct_verifier_devices == 1


def test_scaling_comparison_1_vs_2_vs_4_workers_and_markdown(tmp_path: Path) -> None:
    """Compare 1, 2, and 4 workers on identical workload and verify speedup & Markdown table."""
    _, tel_1 = _run_deterministic_workload(
        tmp_path,
        db_name="scale1.db",
        job_id="scale-1w",
        unit_count=8,
        worker_count=1,
        seconds_per_unit_wave=30,
        energy_wh=12.0,
    )
    _, tel_2 = _run_deterministic_workload(
        tmp_path,
        db_name="scale2.db",
        job_id="scale-2w",
        unit_count=8,
        worker_count=2,
        seconds_per_unit_wave=30,
        energy_wh=None,
    )
    _, tel_4 = _run_deterministic_workload(
        tmp_path,
        db_name="scale4.db",
        job_id="scale-4w",
        unit_count=8,
        worker_count=4,
        seconds_per_unit_wave=30,
        energy_wh=16.0,
    )

    assert tel_1.energy_per_case_wh == 1.5
    assert tel_2.energy_per_case_wh == "unknown"
    assert tel_4.energy_per_case_wh == 2.0

    report = compare_scaling_runs(
        [
            PoolScalingPoint(label="4-workers", worker_count=4, verifier_count=1, telemetry=tel_4),
            PoolScalingPoint(label="1-worker", worker_count=1, verifier_count=1, telemetry=tel_1),
            PoolScalingPoint(label="2-workers", worker_count=2, verifier_count=1, telemetry=tel_2),
        ]
    )
    assert report.workload_held_fixed is True
    assert report.fixed_leaf_unit_count == 8
    assert [p.worker_count for p in report.points] == [1, 2, 4]
    assert report.points[0].speedup_vs_baseline == 1.0
    assert report.points[1].speedup_vs_baseline is not None
    assert report.points[2].speedup_vs_baseline is not None
    assert report.points[2].speedup_vs_baseline > report.points[1].speedup_vs_baseline > 1.0

    md = render_scaling_report_markdown(report)
    assert "SIRI Pool Scaling Report" in md
    assert "unknown" in md
    assert "1-worker" in md
    assert "4-workers" in md


def test_bottleneck_attribution_verifier_memory_bandwidth_and_evidence(tmp_path: Path) -> None:
    """Verify bottleneck attribution distinguishes verifier waits, OOM memory, and bandwidth."""
    # 1. Independent verification bottleneck
    _, tel_ver = _run_deterministic_workload(
        tmp_path,
        db_name="bn_ver.db",
        job_id="bn-ver",
        unit_count=2,
        worker_count=1,
        seconds_per_unit_wave=10,
        include_verifier_wait=True,
    )
    assert tel_ver.limiting_stage == "independent_verification"
    assert any("independent_verification" in s for s in tel_ver.bottleneck_signals)

    # 2. Memory (OOM) bottleneck
    sched_oom = PoolScheduler(f"sqlite:///{tmp_path / 'bn_oom.db'}")
    t0 = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    sched_oom.enroll_device(
        device_id="small-dev",
        owner_id="owner-a",
        hardware_class="laptop",
        policy=StandingPolicy(require_verified_evidence=False, max_memory_gb=4.0),
        available=True,
        offered_memory_gb=4.0,
        now=t0,
    )
    sched_oom.submit_job(
        job_id="bn-oom",
        requester_id="req",
        origin_device_id="phone-1",
        workload_class="public_truth_eval",
        workload_version="v1",
        goal="OOM test",
        completion_condition="done",
        units=[UnitSpec(unit_id="u-big", required_memory_gb=2.0, splittable=True)],
        required_independent_evidence=0,
        now=t0,
    )
    u = sched_oom.list_units("bn-oom")[0]
    sched_oom.start_unit(
        unit_id=u.unit_id,
        device_id="small-dev",
        lease_generation=u.lease_generation,
        now=t0 + timedelta(seconds=1),
    )
    sched_oom.report_memory_exhaustion(
        unit_id=u.unit_id,
        device_id="small-dev",
        lease_generation=u.lease_generation,
        observed_required_memory_gb=8.0,
        split_payloads=[{"part": 1}, {"part": 2}],
        now=t0 + timedelta(seconds=5),
    )
    tel_oom = compute_scheduler_job_telemetry(sched_oom, "bn-oom")
    assert tel_oom.oom_events == 1
    assert tel_oom.limiting_stage == "memory"

    # 3. Bandwidth bottleneck
    sched_bw = PoolScheduler(f"sqlite:///{tmp_path / 'bn_bw.db'}")
    sched_bw.enroll_device(
        device_id="fast-dev",
        owner_id="owner-a",
        hardware_class="laptop",
        policy=StandingPolicy(require_verified_evidence=False),
        available=True,
        offered_memory_gb=8.0,
        now=t0,
    )
    sched_bw.submit_job(
        job_id="bn-bw",
        requester_id="req",
        origin_device_id="phone-1",
        workload_class="public_truth_eval",
        workload_version="v1",
        goal="BW test",
        completion_condition="done",
        units=[UnitSpec(unit_id="u-bw", required_memory_gb=2.0)],
        required_independent_evidence=0,
        now=t0,
    )
    tel_bw = compute_scheduler_job_telemetry(
        sched_bw,
        "bn-bw",
        measurements=ResourceMeasurements(
            bytes_sent=10_000_000,
            bytes_received=2_000_000,
            bandwidth_limit_bytes_per_unit=5_000_000,
        ),
    )
    assert tel_bw.limiting_stage == "bandwidth"
    assert tel_bw.total_bytes_transferred == 12_000_000


def test_http_telemetry_endpoints_end_to_end(tmp_path: Path) -> None:
    """Fetch per-job telemetry and quarter-end summary over HTTP via PoolCoordinatorClient."""
    db_url = f"sqlite:///{tmp_path / 'tel_http.db'}"
    app = create_node_app(database_url=db_url)
    client = PoolCoordinatorClient(coordinator_url="http://testserver", client=paired_client(app))

    client.submit_job(
        job_id="job-http-tel",
        submitter_id="alice",
        origin_device_id="phone-1",
        unit_specs=[UnitSpec(unit_id="ht-1", payload={"q": "test"}, required_memory_gb=2.0)],
        required_independent_evidence=0,
    )

    def healthy() -> DeviceConditionSnapshot:
        return DeviceConditionSnapshot(
            is_idle=True, is_plugged_in=True, is_on_wifi=True, available_ram_gb=16.0
        )

    w_a = PoolWorker(
        config=WorkerConfig(
            device_id="w-a",
            owner_id="owner-a",
            policy=StandingPolicy(require_verified_evidence=False),
            offered_memory_gb=8.0,
            can_verify=False,
        ),
        client=PoolCoordinatorClient(
            coordinator_url="http://testserver", client=paired_client(app)
        ),
        unit_executor=lambda u, ctx: {"ans": "ok"},
        condition_probe=healthy,
    )
    w_b = PoolWorker(
        config=WorkerConfig(
            device_id="w-b",
            owner_id="owner-b",
            policy=StandingPolicy(require_verified_evidence=False),
            offered_memory_gb=4.0,
            max_concurrent_units=0,
            can_verify=True,
        ),
        client=PoolCoordinatorClient(
            coordinator_url="http://testserver", client=paired_client(app)
        ),
        unit_verifier=lambda u: VerificationDecision(
            accepted=True, observed_payload=u.submitted_result
        ),
        condition_probe=healthy,
    )
    w_a.enroll()
    w_b.enroll()
    w_a.run_once()
    w_b.run_once()

    tel = client.get_job_telemetry(
        "job-http-tel",
        bytes_sent=w_a.client.total_bytes_sent,
        bytes_received=w_a.client.total_bytes_received,
    )
    assert tel.final_state == "Completed"
    assert tel.verified_units == 1
    assert tel.energy_per_case_wh == "unknown"
    assert tel.total_bytes_transferred > 0

    summary = client.get_pool_telemetry_summary()
    assert summary.total_jobs == 1
    assert summary.completed_jobs == 1
    assert summary.decision_1_zero_approval_target_met is True
    assert summary.decision_1_zero_capacity_failure_target_met is True
