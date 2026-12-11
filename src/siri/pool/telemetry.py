"""Pool telemetry, bottleneck attribution, and Quarter-End scaling reporter (SIRI Alpha 1).

Computes deterministic operational and scaling metrics directly from persisted PoolScheduler
records and replayable PoolJobExport bundles:
- Queue wait, time to first verified result, time to final verified result, verified cases/hour
- Separate counts of interface, compute, and verification devices/owners and hardware classes
- Measured stop delay, withdrawals, checkpoints, lease renewals/expirations, and OOM splits
- Bytes transferred, hosting/electricity costs, and energy per case ("unknown" when unavailable)
- Bottleneck attribution (memory, bandwidth, independent verification, evidence hold, capacity)
- 1-worker vs. multi-worker scaling comparisons holding the workload fixed
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from siri.pool.evidence import as_utc
from siri.pool.schema import (
    HardwareClass,
    JobState,
    PoolDeviceView,
    PoolEventView,
    PoolJobExport,
)
from siri.pool.state_machine import PoolScheduler

LimitingStage = Literal[
    "none",
    "memory",
    "bandwidth",
    "independent_verification",
    "evidence_hold",
    "worker_capacity",
]


class ResourceMeasurements(BaseModel):
    """Optional external measurements attached to a pool job run."""

    bytes_sent: int = Field(default=0, ge=0)
    bytes_received: int = Field(default=0, ge=0)
    energy_wh: float | None = Field(default=None, ge=0.0)
    hosting_cost_usd: float | None = Field(default=None, ge=0.0)
    electricity_cost_usd: float | None = Field(default=None, ge=0.0)
    bandwidth_limit_bytes_per_unit: int = Field(default=5_000_000, gt=0)


class PoolJobTelemetry(BaseModel):
    """Complete operational, resilience, resource, and bottleneck metrics for one pool job."""

    job_id: str
    workload_class: str
    workload_version: str
    final_state: JobState
    per_job_human_approvals: int
    capacity_only_failures: int
    total_leaf_units: int
    verified_units: int
    disputed_units: int
    held_units: int
    cancelled_units: int

    interface_devices: list[str] = Field(default_factory=list)
    compute_devices: list[str] = Field(default_factory=list)
    compute_owners: list[str] = Field(default_factory=list)
    verifier_devices: list[str] = Field(default_factory=list)
    verifier_owners: list[str] = Field(default_factory=list)
    hardware_classes: list[HardwareClass] = Field(default_factory=list)

    submitted_at: str
    first_leased_at: str | None = None
    first_verified_at: str | None = None
    final_verified_at: str | None = None

    queue_wait_seconds: float | None = None
    mean_unit_queue_wait_seconds: float | None = None
    max_unit_queue_wait_seconds: float | None = None
    waiting_for_capacity_seconds: float = 0.0
    held_for_evidence_seconds: float = 0.0
    time_to_first_verified_seconds: float | None = None
    time_to_final_verified_seconds: float | None = None
    verified_cases_per_hour: float | None = None

    withdrawals_observed: int = 0
    max_stop_delay_ms: float | None = None
    lease_renewals: int = 0
    lease_expirations: int = 0
    checkpoints_saved: int = 0
    oom_events: int = 0
    late_or_stale_receipts_ignored: int = 0
    duplicate_verifications_ignored: int = 0

    bytes_sent: int = 0
    bytes_received: int = 0
    total_bytes_transferred: int = 0
    energy_wh: float | None = None
    energy_per_case_wh: float | Literal["unknown"] = "unknown"
    energy_probe_sources: list[str] = Field(default_factory=list)
    hosting_cost_usd: float | None = None
    electricity_cost_usd: float | None = None

    limiting_stage: LimitingStage = "none"
    bottleneck_signals: list[str] = Field(default_factory=list)


class PoolScalingPoint(BaseModel):
    """One measurement point in a fixed-workload scaling sweep (1, 2, ..., N workers)."""

    label: str
    worker_count: int = Field(ge=1)
    verifier_count: int = Field(default=1, ge=0)
    telemetry: PoolJobTelemetry
    speedup_vs_baseline: float | None = None
    scaling_efficiency: float | None = None


class PoolScalingReport(BaseModel):
    """Comparative scaling report across 1-worker and multi-worker pool runs."""

    workload_class: str
    workload_version: str
    workload_held_fixed: bool
    fixed_leaf_unit_count: int
    baseline_worker_count: int
    baseline_verified_cases_per_hour: float | None = None
    max_speedup: float | None = None
    points: list[PoolScalingPoint] = Field(default_factory=list)
    dominant_bottlenecks: list[str] = Field(default_factory=list)


class QuarterEndDecisionSummary(BaseModel):
    """Aggregated Quarter-End Decisions #1 (usability/control) & #2 (pool scaling) summary."""

    total_jobs: int
    completed_jobs: int
    active_or_waiting_jobs: int
    total_per_job_human_approvals: int
    total_capacity_only_failures: int
    max_stop_delay_ms: float | None = None
    all_withdrawals_within_policy_bound: bool
    distinct_interface_devices: int
    distinct_compute_devices: int
    distinct_verifier_devices: int
    distinct_hardware_classes: list[HardwareClass] = Field(default_factory=list)
    decision_1_zero_approval_target_met: bool
    decision_1_zero_capacity_failure_target_met: bool
    jobs: list[PoolJobTelemetry] = Field(default_factory=list)


def _parse_iso(ts: str) -> datetime:
    return as_utc(datetime.fromisoformat(ts))


def _state_dwell_seconds(
    events: Sequence[PoolEventView],
    *,
    target_state: str,
    submitted_at: datetime,
    end_at: datetime,
) -> float:
    """Integrate cumulative wall seconds a job spent in `target_state` from its event log."""
    total = 0.0
    in_state_since: datetime | None = None

    for ev in events:
        ev_time = _parse_iso(ev.created_at)
        if ev.event_type == "job_submitted":
            if ev.to_state == target_state:
                in_state_since = ev_time
        elif ev.event_type == "job_state_changed":
            if in_state_since is not None and ev.to_state != target_state:
                total += max(0.0, (ev_time - in_state_since).total_seconds())
                in_state_since = None
            elif in_state_since is None and ev.to_state == target_state:
                in_state_since = ev_time
        elif ev.event_type == "job_cancelled" and in_state_since is not None:
            total += max(0.0, (ev_time - in_state_since).total_seconds())
            in_state_since = None

    if in_state_since is not None:
        total += max(0.0, (end_at - in_state_since).total_seconds())
    return round(total, 6)


def _detect_bottleneck(
    *,
    export: PoolJobExport,
    oom_events: int,
    waiting_for_capacity_seconds: float,
    held_for_evidence_seconds: float,
    total_bytes_transferred: int,
    bandwidth_limit_bytes_per_unit: int,
) -> tuple[LimitingStage, list[str]]:
    """Attribute the primary limiting stage from persisted pool events and byte volume."""
    signals: list[str] = []
    verifier_waits = 0
    memory_waits = 0
    capacity_waits = 0
    evidence_holds = 0

    for ev in export.events:
        reason = (ev.reason or "").lower()
        if "independent_verifier_unavailable" in reason:
            verifier_waits += 1
        elif "oom" in reason or ev.event_type in {
            "unit_split_on_oom",
            "unit_memory_raised_on_oom",
        }:
            memory_waits += 1
        elif ev.event_type == "job_state_changed" and ev.to_state == "WaitingForCapacity":
            capacity_waits += 1
        elif ev.event_type == "unit_held_for_evidence" or (
            ev.event_type == "job_state_changed" and ev.to_state == "HeldForEvidence"
        ):
            evidence_holds += 1

    if export.status.unmet_requirement == "independent_verifier_unavailable":
        verifier_waits += 1

    leaf_count = max(1, export.status.total_leaf_units)
    bytes_per_unit = total_bytes_transferred / leaf_count
    bandwidth_limited = bytes_per_unit >= float(bandwidth_limit_bytes_per_unit)

    if oom_events > 0 or memory_waits > 0:
        signals.append(f"memory:oom_events={oom_events},memory_waits={memory_waits}")
    if verifier_waits > 0:
        signals.append(f"independent_verification:verifier_waits={verifier_waits}")
    if bandwidth_limited:
        signals.append(f"bandwidth:bytes_per_unit={int(bytes_per_unit)}")
    if evidence_holds > 0 or held_for_evidence_seconds > 0.0:
        signals.append(
            f"evidence_hold:events={evidence_holds},seconds={round(held_for_evidence_seconds, 3)}"
        )
    if capacity_waits > 0 or waiting_for_capacity_seconds > 0.0:
        signals.append(
            f"worker_capacity:waits={capacity_waits},"
            f"seconds={round(waiting_for_capacity_seconds, 3)}"
        )

    if oom_events > 0 or memory_waits > 0:
        return "memory", signals
    if verifier_waits > 0:
        return "independent_verification", signals
    if bandwidth_limited:
        return "bandwidth", signals
    if evidence_holds > 0 or held_for_evidence_seconds > 0.0:
        return "evidence_hold", signals
    if capacity_waits > 0 or waiting_for_capacity_seconds > 0.0:
        return "worker_capacity", signals
    return "none", signals


def compute_job_telemetry(
    export: PoolJobExport,
    *,
    devices: Sequence[PoolDeviceView] = (),
    measurements: ResourceMeasurements | None = None,
) -> PoolJobTelemetry:
    """Compute complete operational and scaling telemetry from a replayable PoolJobExport."""
    meas = measurements or ResourceMeasurements()
    submitted_dt = _parse_iso(export.created_at)
    updated_dt = _parse_iso(export.updated_at)

    device_by_id = {d.device_id: d for d in devices}
    events = export.events

    # Track unit-level first lease and verification times
    first_lease_by_unit: dict[str, datetime] = {}
    verified_times: list[datetime] = []
    first_leased_dt: datetime | None = None

    withdrawals_observed = 0
    stop_delays: list[float] = []
    lease_renewals = 0
    lease_expirations = 0
    checkpoints_saved = 0
    oom_events = 0
    late_or_stale = 0
    dup_verifications = 0
    capacity_only_failures = 0

    participating_device_ids: set[str] = set()

    for ev in events:
        ev_dt = _parse_iso(ev.created_at)
        if ev.device_id:
            participating_device_ids.add(ev.device_id)

        if ev.event_type == "unit_leased":
            if first_leased_dt is None or ev_dt < first_leased_dt:
                first_leased_dt = ev_dt
            if ev.unit_id and ev.unit_id not in first_lease_by_unit:
                first_lease_by_unit[ev.unit_id] = ev_dt
        elif ev.event_type == "unit_verified":
            verified_times.append(ev_dt)
        elif ev.event_type in {"unit_requeued_on_withdrawal", "device_withdrawn"}:
            withdrawals_observed += 1
            raw_delay = ev.details.get("stop_delay_ms")
            if isinstance(raw_delay, (int, float)):
                stop_delays.append(float(raw_delay))
        elif ev.event_type == "lease_renewed":
            lease_renewals += 1
        elif ev.event_type == "lease_expired":
            lease_expirations += 1
        elif ev.event_type == "unit_checkpointed":
            checkpoints_saved += 1
        elif ev.event_type in {"unit_split_on_oom", "unit_memory_raised_on_oom"}:
            oom_events += 1
        elif ev.event_type in {"late_receipt_ignored", "stale_receipt_ignored"}:
            late_or_stale += 1
        elif ev.event_type == "duplicate_verification_ignored":
            dup_verifications += 1
        elif ev.event_type == "job_state_changed" and ev.to_state in {
            "Cancelled",
            "InvalidWorkload",
        }:
            reason_l = (ev.reason or "").lower()
            if "capacity" in reason_l or "scarcity" in reason_l:
                capacity_only_failures += 1

    # Also collect stop delays recorded directly on participating devices
    for dev_id in participating_device_ids:
        dev = device_by_id.get(dev_id)
        if dev is not None and dev.stop_delay_ms is not None:
            stop_delays.append(dev.stop_delay_ms)

    # Role separation counts
    interface_devices = sorted({export.origin_device_id})
    compute_devices = sorted(
        {u.submitted_by_device_id for u in export.units if u.submitted_by_device_id}
    )
    compute_owners = sorted(
        {u.submitted_by_owner_id for u in export.units if u.submitted_by_owner_id}
    )
    verifier_devices = sorted(
        {u.verified_by_device_id for u in export.units if u.verified_by_device_id}
    )
    verifier_owners = sorted(
        {u.verified_by_owner_id for u in export.units if u.verified_by_owner_id}
    )

    all_role_devices = participating_device_ids | set(compute_devices) | set(verifier_devices)
    hw_classes: list[HardwareClass] = sorted(
        {
            device_by_id[did].hardware_class
            for did in all_role_devices
            if did in device_by_id
        }
    )

    # Queue wait per unit (from unit created_at to first lease)
    unit_waits: list[float] = []
    for u in export.units:
        if u.unit_id in first_lease_by_unit:
            u_created = _parse_iso(u.created_at)
            wait_s = max(0.0, (first_lease_by_unit[u.unit_id] - u_created).total_seconds())
            unit_waits.append(wait_s)

    queue_wait_s = (
        round(max(0.0, (first_leased_dt - submitted_dt).total_seconds()), 6)
        if first_leased_dt is not None
        else None
    )
    mean_unit_wait_s = (
        round(sum(unit_waits) / len(unit_waits), 6) if unit_waits else None
    )
    max_unit_wait_s = round(max(unit_waits), 6) if unit_waits else None

    first_verified_dt = min(verified_times) if verified_times else None
    final_verified_dt = max(verified_times) if verified_times else None

    t_first_ver_s = (
        round(max(0.0, (first_verified_dt - submitted_dt).total_seconds()), 6)
        if first_verified_dt is not None
        else None
    )
    t_final_ver_s = (
        round(max(0.0, (final_verified_dt - submitted_dt).total_seconds()), 6)
        if final_verified_dt is not None
        else None
    )

    verified_count = export.status.verified_units
    cases_per_hour: float | None = None
    if verified_count > 0 and t_final_ver_s is not None and t_final_ver_s > 0.0:
        cases_per_hour = round(verified_count / (t_final_ver_s / 3600.0), 4)

    end_dt = final_verified_dt or updated_dt
    waiting_cap_s = _state_dwell_seconds(
        events,
        target_state="WaitingForCapacity",
        submitted_at=submitted_dt,
        end_at=end_dt,
    )
    held_ev_s = _state_dwell_seconds(
        events,
        target_state="HeldForEvidence",
        submitted_at=submitted_dt,
        end_at=end_dt,
    )

    total_bytes = meas.bytes_sent + meas.bytes_received
    measured_unit_energies: list[float] = []
    probe_sources: set[str] = set()
    for u in export.units:
        if u.state != "Verified":
            continue
        payload_dict = u.accepted_result or u.submitted_result
        if not isinstance(payload_dict, dict):
            continue
        em = payload_dict.get("energy_measurement")
        if not isinstance(em, dict):
            continue
        src = em.get("source_kind")
        if isinstance(src, str) and src and src != "unknown":
            probe_sources.add(src)
        if em.get("measured") is True and isinstance(em.get("energy_wh"), (int, float)):
            val = float(em["energy_wh"])
            if val >= 0.0:
                measured_unit_energies.append(val)

    resolved_energy_wh: float | None = meas.energy_wh
    if (
        resolved_energy_wh is None
        and verified_count > 0
        and len(measured_unit_energies) == verified_count
    ):
        resolved_energy_wh = round(sum(measured_unit_energies), 6)

    energy_per_case: float | Literal["unknown"]
    if resolved_energy_wh is None or verified_count <= 0:
        energy_per_case = "unknown"
    else:
        energy_per_case = round(resolved_energy_wh / verified_count, 6)

    limiting_stage, signals = _detect_bottleneck(
        export=export,
        oom_events=oom_events,
        waiting_for_capacity_seconds=waiting_cap_s,
        held_for_evidence_seconds=held_ev_s,
        total_bytes_transferred=total_bytes,
        bandwidth_limit_bytes_per_unit=meas.bandwidth_limit_bytes_per_unit,
    )

    leaf_units = [u for u in export.units if u.state != "Split"]
    cancelled_units = sum(1 for u in leaf_units if u.state == "Cancelled")

    return PoolJobTelemetry(
        job_id=export.job_id,
        workload_class=export.workload_class,
        workload_version=export.workload_version,
        final_state=export.status.state,
        per_job_human_approvals=export.status.per_job_human_approvals,
        capacity_only_failures=capacity_only_failures,
        total_leaf_units=export.status.total_leaf_units,
        verified_units=verified_count,
        disputed_units=export.status.disputed_units,
        held_units=export.status.held_units,
        cancelled_units=cancelled_units,
        interface_devices=interface_devices,
        compute_devices=compute_devices,
        compute_owners=compute_owners,
        verifier_devices=verifier_devices,
        verifier_owners=verifier_owners,
        hardware_classes=hw_classes,
        submitted_at=export.created_at,
        first_leased_at=first_leased_dt.isoformat() if first_leased_dt else None,
        first_verified_at=first_verified_dt.isoformat() if first_verified_dt else None,
        final_verified_at=final_verified_dt.isoformat() if final_verified_dt else None,
        queue_wait_seconds=queue_wait_s,
        mean_unit_queue_wait_seconds=mean_unit_wait_s,
        max_unit_queue_wait_seconds=max_unit_wait_s,
        waiting_for_capacity_seconds=waiting_cap_s,
        held_for_evidence_seconds=held_ev_s,
        time_to_first_verified_seconds=t_first_ver_s,
        time_to_final_verified_seconds=t_final_ver_s,
        verified_cases_per_hour=cases_per_hour,
        withdrawals_observed=withdrawals_observed,
        max_stop_delay_ms=round(max(stop_delays), 3) if stop_delays else None,
        lease_renewals=lease_renewals,
        lease_expirations=lease_expirations,
        checkpoints_saved=checkpoints_saved,
        oom_events=oom_events,
        late_or_stale_receipts_ignored=late_or_stale,
        duplicate_verifications_ignored=dup_verifications,
        bytes_sent=meas.bytes_sent,
        bytes_received=meas.bytes_received,
        total_bytes_transferred=total_bytes,
        energy_wh=resolved_energy_wh,
        energy_per_case_wh=energy_per_case,
        energy_probe_sources=sorted(probe_sources),
        hosting_cost_usd=meas.hosting_cost_usd,
        electricity_cost_usd=meas.electricity_cost_usd,
        limiting_stage=limiting_stage,
        bottleneck_signals=signals,
    )


def compute_scheduler_job_telemetry(
    scheduler: PoolScheduler,
    job_id: str,
    *,
    measurements: ResourceMeasurements | None = None,
) -> PoolJobTelemetry:
    """Convenience wrapper computing telemetry directly from a live PoolScheduler."""
    export = scheduler.export_job_record(job_id)
    devices = scheduler.list_devices()
    return compute_job_telemetry(export, devices=devices, measurements=measurements)


def compare_scaling_runs(points: Sequence[PoolScalingPoint]) -> PoolScalingReport:
    """Compare 1-worker vs. multi-worker runs on a fixed workload for Quarter-End Decision #2."""
    if not points:
        raise ValueError("At least one PoolScalingPoint is required for a scaling comparison.")

    ordered = sorted(points, key=lambda p: (p.worker_count, p.verifier_count, p.label))
    base = ordered[0]
    base_wl_class = base.telemetry.workload_class
    base_wl_ver = base.telemetry.workload_version
    base_leaf = base.telemetry.total_leaf_units

    workload_held_fixed = all(
        p.telemetry.workload_class == base_wl_class
        and p.telemetry.workload_version == base_wl_ver
        and p.telemetry.total_leaf_units == base_leaf
        for p in ordered
    )

    base_cph = base.telemetry.verified_cases_per_hour
    enriched: list[PoolScalingPoint] = []
    speedups: list[float] = []
    bottlenecks: set[str] = set()

    for pt in ordered:
        cph = pt.telemetry.verified_cases_per_hour
        speedup: float | None = None
        efficiency: float | None = None
        if base_cph is not None and base_cph > 0.0 and cph is not None:
            speedup = round(cph / base_cph, 4)
            ratio = pt.worker_count / base.worker_count
            efficiency = round(speedup / ratio, 4)
            speedups.append(speedup)

        if pt.telemetry.limiting_stage != "none":
            bottlenecks.add(pt.telemetry.limiting_stage)

        enriched.append(
            pt.model_copy(
                update={
                    "speedup_vs_baseline": speedup,
                    "scaling_efficiency": efficiency,
                }
            )
        )

    return PoolScalingReport(
        workload_class=base_wl_class,
        workload_version=base_wl_ver,
        workload_held_fixed=workload_held_fixed,
        fixed_leaf_unit_count=base_leaf,
        baseline_worker_count=base.worker_count,
        baseline_verified_cases_per_hour=base_cph,
        max_speedup=max(speedups) if speedups else None,
        points=enriched,
        dominant_bottlenecks=sorted(bottlenecks),
    )


def build_quarter_end_summary(
    scheduler: PoolScheduler,
    *,
    measurements_by_job: dict[str, ResourceMeasurements] | None = None,
) -> QuarterEndDecisionSummary:
    """Aggregate Quarter-End Decisions #1 and #2 telemetry across all persisted pool jobs."""
    devices = scheduler.list_devices()
    job_snaps = scheduler.list_jobs()
    meas_map = measurements_by_job or {}

    job_telemetries = [
        compute_job_telemetry(
            scheduler.export_job_record(snap.job_id),
            devices=devices,
            measurements=meas_map.get(snap.job_id),
        )
        for snap in job_snaps
    ]

    interface_devs: set[str] = set()
    compute_devs: set[str] = set()
    verifier_devs: set[str] = set()
    hw_classes: set[HardwareClass] = {d.hardware_class for d in devices}

    for jt in job_telemetries:
        interface_devs.update(jt.interface_devices)
        compute_devs.update(jt.compute_devices)
        verifier_devs.update(jt.verifier_devices)

    stop_delays = [d.stop_delay_ms for d in devices if d.stop_delay_ms is not None]
    within_bound = all(
        (d.stop_delay_ms is None) or (d.stop_delay_ms <= d.policy.max_stop_delay_ms)
        for d in devices
    )

    total_approvals = sum(jt.per_job_human_approvals for jt in job_telemetries)
    total_cap_failures = sum(jt.capacity_only_failures for jt in job_telemetries)
    completed = sum(1 for jt in job_telemetries if jt.final_state == "Completed")
    active_states = {
        "Submitted",
        "Ready",
        "Running",
        "WaitingForCapacity",
        "HeldForEvidence",
    }
    active_or_waiting = sum(1 for jt in job_telemetries if jt.final_state in active_states)

    return QuarterEndDecisionSummary(
        total_jobs=len(job_telemetries),
        completed_jobs=completed,
        active_or_waiting_jobs=active_or_waiting,
        total_per_job_human_approvals=total_approvals,
        total_capacity_only_failures=total_cap_failures,
        max_stop_delay_ms=round(max(stop_delays), 3) if stop_delays else None,
        all_withdrawals_within_policy_bound=within_bound,
        distinct_interface_devices=len(interface_devs),
        distinct_compute_devices=len(compute_devs),
        distinct_verifier_devices=len(verifier_devs),
        distinct_hardware_classes=sorted(hw_classes),
        decision_1_zero_approval_target_met=(total_approvals == 0),
        decision_1_zero_capacity_failure_target_met=(total_cap_failures == 0),
        jobs=job_telemetries,
    )


def render_scaling_report_markdown(report: PoolScalingReport) -> str:
    """Render a concise GitHub-flavored Markdown scaling table for research notes."""
    max_spd = f"{report.max_speedup}x" if report.max_speedup is not None else "n/a"
    bottleneck_text = (
        ", ".join(report.dominant_bottlenecks) if report.dominant_bottlenecks else "none"
    )
    lines = [
        f"## SIRI Pool Scaling Report — `{report.workload_class}` ({report.workload_version})",
        "",
        f"- Workload held fixed: **{'yes' if report.workload_held_fixed else 'NO'}** "
        f"({report.fixed_leaf_unit_count} leaf units)",
        f"- Baseline workers: **{report.baseline_worker_count}**",
        f"- Max observed speedup: **{max_spd}**",
        f"- Dominant bottlenecks: **{bottleneck_text}**",
        "",
        "| Run | Workers | Verifiers | Queue Wait (s) | First Verified (s) | Final Verified (s) "
        "| Verified/hr | Speedup | Energy/case (Wh) | Limiting Stage |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for pt in report.points:
        t = pt.telemetry
        q_wait = f"{t.queue_wait_seconds:.2f}" if t.queue_wait_seconds is not None else "n/a"
        t_first = (
            f"{t.time_to_first_verified_seconds:.2f}"
            if t.time_to_first_verified_seconds is not None
            else "n/a"
        )
        t_final = (
            f"{t.time_to_final_verified_seconds:.2f}"
            if t.time_to_final_verified_seconds is not None
            else "n/a"
        )
        cph = f"{t.verified_cases_per_hour:.1f}" if t.verified_cases_per_hour is not None else "n/a"
        spd = f"{pt.speedup_vs_baseline:.2f}x" if pt.speedup_vs_baseline is not None else "n/a"
        energy = (
            "unknown"
            if t.energy_per_case_wh == "unknown"
            else f"{t.energy_per_case_wh:.4f}"
        )
        lines.append(
            f"| {pt.label} | {pt.worker_count} | {pt.verifier_count} | {q_wait} | {t_first} "
            f"| {t_final} | {cph} | {spd} | {energy} | {t.limiting_stage} |"
        )
    return "\n".join(lines)
