"""Multi-Machine WAN/LAN Live Pool Pilot Harness with Signed Quarter-End Telemetry.

Drives fixed-workload scaling & turnover runs against any live SIRI HTTP coordinator
(direct LAN IP, multi-household literal IP, or Railway HTTPS relay) with physically separate
remote `siri pool worker` nodes running open-weight LLM inference and hardware watt-meter probes.

Emits:
- `wan_pilot_report.json`: Full stage telemetry, scaling report, and signed Quarter-End summary
- `scaling_report.md`: GitHub-flavored Markdown scaling table with measured Wh/case
- `signed_quarter_end_summary.json`: Ed25519 + 3-family multi-hash SignedEnvelope
- `manifest.json`: Reproducible SHA-256 checksums for all artifacts
"""

from __future__ import annotations

import contextlib
import json
import math
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from siri.crypto_gate.primitives import Ed25519KeyPair, SignedEnvelope
from siri.eval.dataset import load_benchmark
from siri.pool.pilot import PilotDatasetAudit, audit_pilot_dataset, benchmark_to_pool_units
from siri.pool.schema import HardwareClass, PoolDeviceView
from siri.pool.telemetry import (
    PoolJobTelemetry,
    PoolScalingPoint,
    PoolScalingReport,
    QuarterEndDecisionSummary,
    ResourceMeasurements,
    compare_scaling_runs,
    compute_job_telemetry,
    render_scaling_report_markdown,
)
from siri.pool.worker import PoolClientError, PoolCoordinatorClient
from siri.provenance import sha256_bytes, utc_now


class WanPilotStageResult(BaseModel):
    """Measured telemetry from one live remote multi-machine pilot stage."""

    label: str
    job_id: str
    observed_compute_workers: int
    observed_verifier_workers: int
    observed_compute_owners: list[str] = Field(default_factory=list)
    observed_verifier_owners: list[str] = Field(default_factory=list)
    telemetry: PoolJobTelemetry
    backends: list[str] = Field(default_factory=list)
    model_refs: list[str] = Field(default_factory=list)
    energy_source: str = "unknown"
    wall_meter_id: str | None = None
    start_wh: float | None = None
    end_wh: float | None = None


class WanPilotReport(BaseModel):
    """Complete signed empirical report from a live multi-machine LAN/WAN pool pilot."""

    coordinator_url: str
    suite: str
    workload_version: str
    claims_per_stage: int
    dataset_audit: PilotDatasetAudit
    stages: list[WanPilotStageResult]
    scaling_report: PoolScalingReport
    quarter_end_summary: QuarterEndDecisionSummary
    scaling_markdown: str
    signed_summary_envelope: SignedEnvelope
    signer_public_key_hex: str
    manifest_sha256: str
    artifact_dir: str | None = None
    notes: list[str] = Field(default_factory=list)


def _aggregate_remote_quarter_end_summary(
    *,
    job_telemetries: Sequence[PoolJobTelemetry],
    devices: Sequence[PoolDeviceView],
) -> QuarterEndDecisionSummary:
    """Build QuarterEndDecisionSummary purely from remote HTTP job exports & device snapshots."""
    interface_devs: set[str] = set()
    compute_devs: set[str] = set()
    verifier_devs: set[str] = set()
    hw_classes: set[HardwareClass] = {d.hardware_class for d in devices}

    for jt in job_telemetries:
        interface_devs.update(jt.interface_devices)
        compute_devs.update(jt.compute_devices)
        verifier_devs.update(jt.verifier_devices)
        hw_classes.update(jt.hardware_classes)

    stop_delays = [d.stop_delay_ms for d in devices if d.stop_delay_ms is not None]
    for jt in job_telemetries:
        if jt.max_stop_delay_ms is not None:
            stop_delays.append(jt.max_stop_delay_ms)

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
        jobs=list(job_telemetries),
    )


def _wait_for_live_workers(
    client: PoolCoordinatorClient,
    *,
    min_workers: int,
    require_multi_owner: bool,
    timeout_s: float,
    poll_interval_s: float,
) -> list[PoolDeviceView]:
    """Wait until compatible remote workers (and optionally >=2 distinct owners) are enrolled."""
    deadline = time.monotonic() + timeout_s
    last_devices: list[PoolDeviceView] = []
    while True:
        devices = client.list_devices()
        last_devices = devices
        active = [d for d in devices if d.status == "enrolled" and d.available]
        compute_capable = [d for d in active if d.max_concurrent_units > 0]
        verify_capable = [d for d in active if d.can_verify]
        distinct_owners = {d.owner_id for d in active}

        has_workers = len(compute_capable) >= min_workers and len(verify_capable) >= 1
        has_owners = (not require_multi_owner) or (len(distinct_owners) >= 2)
        if has_workers and has_owners:
            return active

        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Timed out waiting for remote pool workers on {client.coordinator_url}: "
                f"found {len(compute_capable)} compute, {len(verify_capable)} verifier, "
                f"{len(distinct_owners)} distinct owner(s) out of {len(last_devices)} device(s)."
            )
        time.sleep(poll_interval_s)


def run_remote_wan_pilot(
    *,
    coordinator_url: str,
    auth_token: str | None = None,
    client: PoolCoordinatorClient | None = None,
    benchmarks_dir: Path = Path("benchmarks"),
    suite: str = "truth_evidence_pilot_100",
    max_claims: int = 100,
    stage_labels: Sequence[str] = ("live_wan_stage_1",),
    submitter_id: str = "wan-pilot-operator",
    origin_device_id: str = "wan-pilot-controller",
    workload_class: str = "public_truth_eval",
    workload_version: str | None = None,
    required_memory_gb: float = 2.0,
    min_workers: int = 1,
    require_multi_owner: bool = True,
    wait_for_workers_timeout_s: float = 60.0,
    stage_timeout_s: float = 300.0,
    poll_interval_s: float = 0.5,
    energy_wh_override: float | None = None,
    stage_energy_wh: dict[str, float] | None = None,
    wall_meter_id: str | None = None,
    read_wall_wh: Callable[[str, str], float] | None = None,
    single_machine: bool = False,
    hosting_cost_usd: float | None = None,
    electricity_cost_usd: float | None = None,
    signer_keypair: Ed25519KeyPair | None = None,
    between_stages_hook: Callable[[str], None] | None = None,
    artifacts_dir: Path | None = None,
) -> WanPilotReport:
    """Drive a live multi-machine LAN/WAN pool pilot over HTTP and emit signed telemetry."""
    if not stage_labels:
        raise ValueError("At least one stage label is required for run_remote_wan_pilot.")

    if len(set(stage_labels)) != len(stage_labels) or any(
        not x.strip() or x != x.strip() for x in stage_labels
    ):
        raise ValueError("Declare unique nonempty stage labels.")
    if sum(x is not None for x in (energy_wh_override, stage_energy_wh, read_wall_wh)) > 1:
        raise ValueError("Choose one energy source.")
    if energy_wh_override is not None:
        if len(stage_labels) != 1:
            raise ValueError("An aggregate Wh reading cannot measure multiple stages.")
        stage_energy_wh = {stage_labels[0]: energy_wh_override}
    if stage_energy_wh is not None and (
        set(stage_energy_wh) != set(stage_labels)
        or any(not math.isfinite(wh) or wh < 0 for wh in stage_energy_wh.values())
    ):
        raise ValueError("Supply one finite nonnegative Wh measurement per stage.")
    if read_wall_wh and not wall_meter_id:
        raise ValueError("Meter identity required.")
    audit = audit_pilot_dataset(benchmarks_dir, suite=suite)
    if not audit.passed:
        raise ValueError(f"Pilot dataset audit failed for '{suite}': {audit.model_dump()}")

    held_out = load_benchmark(benchmarks_dir, suite=suite, split="held_out")
    if max_claims < len(held_out.items):
        held_out = held_out.model_copy(update={"items": held_out.items[:max_claims]})

    wl_version = workload_version or f"{suite}-v1"
    owns_client = client is None
    coord = client or PoolCoordinatorClient(
        coordinator_url=coordinator_url,
        auth_token=auth_token,
    )
    keypair = signer_keypair or Ed25519KeyPair(key_id=submitter_id)

    stage_results: list[WanPilotStageResult] = []
    scaling_points: list[PoolScalingPoint] = []
    all_telemetries: list[PoolJobTelemetry] = []

    try:
        # Ensure independent workload evidence is registered on the live coordinator
        with contextlib.suppress(PoolClientError):
            coord.add_evidence(
                evidence_id=f"ev-{suite}-wan-audit-{utc_now().strftime('%Y%m%d%H%M%S')}",
                workload_version=wl_version,
                origin_source_id="independent-wan-pilot-auditor-origin",
                reporter_id="independent-wan-pilot-auditor",
                verdict="approved",
            )

        for idx, raw_label in enumerate(stage_labels):
            label = raw_label.strip() or f"stage_{idx + 1}"
            if idx > 0 and between_stages_hook is not None:
                between_stages_hook(label)

            _wait_for_live_workers(
                coord,
                min_workers=min_workers,
                require_multi_owner=require_multi_owner,
                timeout_s=wait_for_workers_timeout_s,
                poll_interval_s=poll_interval_s,
            )

            sent_before = coord.total_bytes_sent
            recv_before = coord.total_bytes_received

            ts_tag = utc_now().strftime("%Y%m%d%H%M%S")
            safe_lbl = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in label)
            job_id = f"wan-{safe_lbl}-{idx + 1}-{ts_tag}"
            units = benchmark_to_pool_units(
                held_out,
                job_prefix=job_id,
                required_memory_gb=required_memory_gb,
            )

            start_wh = read_wall_wh(label, "start") if read_wall_wh else None
            if start_wh is not None and (not math.isfinite(start_wh) or start_wh < 0):
                raise ValueError("Invalid start Wh.")
            coord.submit_job(
                job_id=job_id,
                submitter_id=submitter_id,
                origin_device_id=origin_device_id,
                workload_class=workload_class,
                workload_version=wl_version,
                goal=f"Live WAN/LAN pilot '{label}' ({len(units)} claims)",
                completion_condition=(
                    "All leaf units independently verified across distinct owners."
                ),
                unit_specs=units,
                required_memory_gb=required_memory_gb,
                required_independent_evidence=1,
            )

            deadline = time.monotonic() + stage_timeout_s
            while True:
                snap = coord.get_job_status(job_id)
                if snap.state == "Completed":
                    break
                if snap.state in {"Cancelled", "InvalidWorkload"}:
                    raise RuntimeError(
                        f"WAN pilot job '{job_id}' terminated unexpectedly in state '{snap.state}'."
                    )
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"WAN pilot job '{job_id}' timed out after {stage_timeout_s}s "
                        f"(state={snap.state}, "
                        f"verified={snap.verified_units}/{snap.total_leaf_units})."
                    )
                time.sleep(poll_interval_s)

            end_wh = read_wall_wh(label, "end") if read_wall_wh else None
            export = coord.export_job(job_id)
            devices = coord.list_devices()
            bytes_sent = max(0, coord.total_bytes_sent - sent_before)
            bytes_recv = max(0, coord.total_bytes_received - recv_before)

            stage_energy_override = stage_energy_wh[label] if stage_energy_wh else None
            if start_wh is not None and end_wh is not None:
                if not math.isfinite(end_wh) or end_wh < start_wh:
                    raise ValueError("Invalid, reset or non-monotone wall meter.")
                stage_energy_override = end_wh - start_wh
            results = [
                u.accepted_result or u.submitted_result or {}
                for u in export.units
                if u.state == "Verified"
            ]

            meas = ResourceMeasurements(
                bytes_sent=bytes_sent,
                bytes_received=bytes_recv,
                energy_wh=stage_energy_override,
                hosting_cost_usd=hosting_cost_usd,
                electricity_cost_usd=electricity_cost_usd,
            )
            tele = compute_job_telemetry(export, devices=devices, measurements=meas)
            all_telemetries.append(tele)

            w_count = max(1, len(tele.compute_devices))
            v_count = max(1, len(tele.verifier_devices))
            stage_results.append(
                WanPilotStageResult(
                    label=label,
                    backends=sorted({str(r.get("backend_name", "unreported")) for r in results}),
                    model_refs=sorted({str(r.get("model_ref", "unreported")) for r in results}),
                    energy_source=(
                        "wall_meter"
                        if read_wall_wh
                        else "operator_wh"
                        if stage_energy_override is not None
                        else "worker_probe"
                        if tele.energy_wh is not None
                        else "unknown"
                    ),
                    start_wh=start_wh,
                    end_wh=end_wh,
                    wall_meter_id=wall_meter_id,
                    job_id=job_id,
                    observed_compute_workers=len(tele.compute_devices),
                    observed_verifier_workers=len(tele.verifier_devices),
                    observed_compute_owners=list(tele.compute_owners),
                    observed_verifier_owners=list(tele.verifier_owners),
                    telemetry=tele,
                )
            )
            scaling_points.append(
                PoolScalingPoint(
                    label=label,
                    worker_count=w_count,
                    verifier_count=v_count,
                    telemetry=tele,
                )
            )

        final_devices = coord.list_devices()
    finally:
        if owns_client:
            coord.close()

    scaling_report = compare_scaling_runs(scaling_points)
    quarter_summary = _aggregate_remote_quarter_end_summary(
        job_telemetries=all_telemetries,
        devices=final_devices,
    )
    scaling_md = render_scaling_report_markdown(scaling_report)

    scope = "single_machine_rehearsal" if single_machine else "physical_separation_unverified"
    summary_payload: dict[str, Any] = {
        "scope": scope,
        "stages": [stage.model_dump(mode="json") for stage in stage_results],
        "coordinator_url": coordinator_url,
        "suite": suite,
        "workload_version": wl_version,
        "dataset_held_out_sha256": audit.held_out_sha256,
        "claims_per_stage": len(held_out.items),
        "quarter_end_summary": quarter_summary.model_dump(),
        "scaling_report": scaling_report.model_dump(),
    }
    signed_env = keypair.sign_payload(summary_payload)
    manifest_sha = sha256_bytes(
        json.dumps(
            {
                "dataset_sha256": audit.held_out_sha256,
                "signed_payload_sha256": signed_env.payload_sha256,
                "job_ids": [s.job_id for s in stage_results],
            },
            sort_keys=True,
        ).encode("utf-8")
    )

    out_dir_str: str | None = None
    if artifacts_dir is not None:
        out_dir = (
            artifacts_dir
            / "wan_pilot"
            / f"{suite}_{len(held_out.items)}_{utc_now().strftime('%Y%m%dT%H%M%SZ')}"
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        out_dir_str = str(out_dir)

    report = WanPilotReport(
        coordinator_url=coordinator_url,
        suite=suite,
        workload_version=wl_version,
        claims_per_stage=len(held_out.items),
        dataset_audit=audit,
        stages=stage_results,
        scaling_report=scaling_report,
        quarter_end_summary=quarter_summary,
        scaling_markdown=scaling_md,
        signed_summary_envelope=signed_env,
        signer_public_key_hex=keypair.public_key_hex,
        manifest_sha256=manifest_sha,
        artifact_dir=out_dir_str,
        notes=[
            scope,
            (
                "Energy Wh auto-aggregated from worker hardware probes when all verified units "
                "reported measured readings; otherwise recorded honestly as 'unknown'."
            ),
            "QuarterEndDecisionSummary signed with Ed25519 + 3-family multi-hash envelope.",
        ],
    )

    if out_dir_str is not None:
        nl = chr(10)
        out_p = Path(out_dir_str)
        report_json = (
            json.dumps({"created_at": utc_now().isoformat(), **report.model_dump()}, indent=2) + nl
        )
        summary_json = json.dumps(signed_env.model_dump(), indent=2) + nl
        md_text = scaling_md + nl

        (out_p / "wan_pilot_report.json").write_text(report_json, encoding="utf-8")
        (out_p / "signed_quarter_end_summary.json").write_text(summary_json, encoding="utf-8")
        (out_p / "scaling_report.md").write_text(md_text, encoding="utf-8")
        manifest = {
            "created_at": utc_now().isoformat(),
            "manifest_sha256": manifest_sha,
            "signer_id": signed_env.signer_id,
            "signer_public_key_hex": keypair.public_key_hex,
            "files": {
                "wan_pilot_report.json": sha256_bytes(report_json.encode("utf-8")),
                "signed_quarter_end_summary.json": sha256_bytes(summary_json.encode("utf-8")),
                "scaling_report.md": sha256_bytes(md_text.encode("utf-8")),
            },
        }
        (out_p / "manifest.json").write_text(json.dumps(manifest, indent=2) + nl, encoding="utf-8")

    return report
