"""Mathematically gated Capability & Site-Aware Training Router (OpenDiLoCo-aligned).

Computes exact device efficiency, Young-Daly optimal checkpoint intervals, cache-hit vs WAN
transfer costs, and multi-site wall-clock speedup S(G) with straggler pruning. All tunable
thresholds live in `RoutingPolicyParams` so SIRI's AI can audit optimality against an
exhaustive oracle and self-evolve the routing policy under strict proof-gating.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from siri.pool.schema import AcceleratorKind, DataClass, PoolDeviceView

TrainingTopologyMode = Literal[
    "waiting_for_capacity",
    "single_site_parallel",
    "site_local_diloco",
]


class RoutingPolicyParams(BaseModel):
    """Bounded, serializable routing policy that SIRI's AI can audit and proof-gated evolve."""

    policy_version: str = "router-v1.0"
    min_diloco_local_minutes: float = Field(default=30.0, ge=1.0, le=240.0)
    max_comm_overhead_ratio: float = Field(default=0.15, ge=0.02, le=0.50)
    min_multi_site_speedup: float = Field(default=1.15, ge=1.02, le=3.0)
    merge_efficiency_alpha: float = Field(default=0.85, ge=0.50, le=1.0)
    cache_miss_penalty_weight: float = Field(default=1.0, ge=0.1, le=5.0)
    churn_penalty_weight: float = Field(default=1.0, ge=0.1, le=5.0)
    min_training_tok_s: float = Field(default=8.0, ge=1.0, le=200.0)


def _default_training_accelerators() -> list[AcceleratorKind]:
    return ["apple_silicon", "cuda", "rocm"]


class TrainingJobCapabilitySpec(BaseModel):
    """Capability, site-locality, and sync-cost specification for a training or eval unit."""

    base_model_ref: str = "mlx-community/Qwen2.5-1.5B-Instruct-4bit"
    base_model_size_mb: float = Field(default=1000.0, gt=0.0)
    adapter_size_mb: float = Field(default=10.5, gt=0.0)
    required_memory_gb: float = Field(default=8.0, gt=0.0)
    required_accelerators: list[AcceleratorKind] = Field(
        default_factory=_default_training_accelerators
    )
    min_tok_s: float | None = Field(default=None, gt=0.0)
    require_cached_model: bool = False
    preferred_site_id: str | None = None
    data_class: DataClass = "public"
    required_site_id: str | None = None
    required_organization_id: str | None = None
    local_train_minutes: float = Field(default=10.0, gt=0.0)
    checkpoint_save_seconds: float = Field(default=0.25, gt=0.0)
    verification_overhead_seconds: float = Field(default=15.0, ge=0.0)
    max_comm_overhead_ratio: float | None = Field(default=None, gt=0.0, le=1.0)
    is_training_unit: bool = True


class DeviceEfficiencyEstimate(BaseModel):
    """Exact mathematical efficiency breakdown for one candidate device on one job."""

    device_id: str
    owner_id: str
    site_id: str
    accelerator_kind: AcceleratorKind
    eligible: bool
    ineligible_reason: str | None = None
    has_cached_model: bool
    measured_tok_s: float
    upload_mbps: float
    optimal_checkpoint_seconds: float
    cache_fetch_seconds: float
    churn_loss_fraction: float
    sync_seconds: float
    comm_overhead_ratio: float
    effective_efficiency: float
    effective_throughput_score: float


class TopologyPlan(BaseModel):
    """Mathematically justified routing decision (single-site parallel vs site-local DiLoCo)."""

    mode: TrainingTopologyMode
    policy_version: str
    selected_device_ids: list[str] = Field(default_factory=list)
    selected_site_ids: list[str] = Field(default_factory=list)
    pruned_device_ids: list[str] = Field(default_factory=list)
    best_single_site_throughput: float = 0.0
    planned_effective_throughput: float = 0.0
    predicted_net_speedup: float = 0.0
    max_selected_comm_ratio: float = 0.0
    unmet_requirement: str | None = None
    rationale: str = ""
    device_estimates: list[DeviceEfficiencyEstimate] = Field(default_factory=list)


def young_daly_checkpoint_seconds(
    *,
    save_seconds: float,
    interruption_hazard_per_hr: float,
    min_interval_s: float = 15.0,
    max_interval_s: float = 1800.0,
) -> float:
    """Exact Young-Daly optimal checkpoint interval: sqrt(2 * t_save / lambda)."""
    if interruption_hazard_per_hr <= 0.0:
        return max_interval_s
    lam_per_s = interruption_hazard_per_hr / 3600.0
    opt = math.sqrt((2.0 * max(0.01, save_seconds)) / lam_per_s)
    return round(max(min_interval_s, min(max_interval_s, opt)), 2)


def _transfer_seconds(size_mb: float, bandwidth_mbps: float) -> float:
    if bandwidth_mbps <= 0.0:
        return float("inf")
    # 1 MB = 8 megabits
    return (size_mb * 8.0) / bandwidth_mbps


def estimate_device_efficiency(
    device: PoolDeviceView,
    job: TrainingJobCapabilitySpec,
    policy: RoutingPolicyParams | None = None,
) -> DeviceEfficiencyEstimate:
    """Evaluate hard eligibility & exact mathematical efficiency eta_i for one device."""
    pol = policy or RoutingPolicyParams()
    dp = device.policy
    has_cache = job.base_model_ref in dp.cached_model_refs
    eff_mem = min(device.offered_memory_gb, dp.max_memory_gb)
    tok_s = dp.measured_tok_s if dp.measured_tok_s is not None else (
        25.0 if dp.accelerator_kind != "none" else 2.0
    )
    up_mbps = dp.upload_mbps if dp.upload_mbps is not None else 25.0
    local_s = job.local_train_minutes * 60.0

    ckpt_s = young_daly_checkpoint_seconds(
        save_seconds=job.checkpoint_save_seconds,
        interruption_hazard_per_hr=dp.interruption_hazard_per_hr,
    )
    lam_per_s = dp.interruption_hazard_per_hr / 3600.0
    # Fraction of wall time lost to checkpoint saving + expected Poisson rework
    raw_churn_loss = (job.checkpoint_save_seconds / ckpt_s) + (lam_per_s * ckpt_s * 0.5)
    churn_loss = min(0.80, round(raw_churn_loss * pol.churn_penalty_weight, 4))

    cache_s = 0.0 if has_cache else _transfer_seconds(job.base_model_size_mb, up_mbps)
    sync_s = (2.0 * _transfer_seconds(job.adapter_size_mb, up_mbps)) + (
        job.verification_overhead_seconds
    )
    comm_ratio = round(sync_s / max(1.0, local_s), 4)

    # Hard capability checks (invariants that AI policy evolution may NEVER violate)
    ineligible_reason: str | None = None
    min_tok_req = job.min_tok_s if job.min_tok_s is not None else (
        pol.min_training_tok_s if job.is_training_unit else 1.0
    )
    if device.status != "enrolled" or not device.available:
        ineligible_reason = "device_unavailable"
    elif job.data_class not in dp.allowed_data_classes:
        ineligible_reason = f"data_class_not_allowed:{job.data_class}"
    elif job.required_site_id is not None and dp.site_id != job.required_site_id:
        ineligible_reason = f"outside_required_site:{dp.site_id}!={job.required_site_id}"
    elif (
        job.required_organization_id is not None
        and dp.organization_id != job.required_organization_id
    ):
        ineligible_reason = (
            f"outside_required_org:{dp.organization_id}!={job.required_organization_id}"
        )
    elif job.data_class == "site_private" and (
        job.required_site_id is None and job.required_organization_id is None
    ):
        ineligible_reason = "site_private_requires_explicit_site_or_org_boundary"
    elif eff_mem < job.required_memory_gb:
        ineligible_reason = f"memory_gb<{job.required_memory_gb}"
    elif job.required_accelerators and dp.accelerator_kind not in job.required_accelerators:
        ineligible_reason = f"accelerator_mismatch:{dp.accelerator_kind}"
    elif tok_s < min_tok_req:
        ineligible_reason = f"tok_s<{min_tok_req}"
    elif job.require_cached_model and not has_cache:
        ineligible_reason = f"model_not_cached:{job.base_model_ref}"
    elif job.max_comm_overhead_ratio is not None and comm_ratio > job.max_comm_overhead_ratio:
        ineligible_reason = f"comm_ratio>{job.max_comm_overhead_ratio}"

    denom = local_s + (cache_s * pol.cache_miss_penalty_weight) + (local_s * churn_loss) + sync_s
    eta = round(local_s / max(1.0, denom), 4)
    # Effective useful throughput = tok_s * efficiency * (1 - churn_loss)
    site_bonus = 1.05 if (job.preferred_site_id and dp.site_id == job.preferred_site_id) else 1.0
    eff_tp = round(tok_s * eta * site_bonus, 4) if ineligible_reason is None else 0.0

    return DeviceEfficiencyEstimate(
        device_id=device.device_id,
        owner_id=device.owner_id,
        site_id=dp.site_id,
        accelerator_kind=dp.accelerator_kind,
        eligible=(ineligible_reason is None),
        ineligible_reason=ineligible_reason,
        has_cached_model=has_cache,
        measured_tok_s=tok_s,
        upload_mbps=up_mbps,
        optimal_checkpoint_seconds=ckpt_s,
        cache_fetch_seconds=round(cache_s, 2),
        churn_loss_fraction=churn_loss,
        sync_seconds=round(sync_s, 2),
        comm_overhead_ratio=comm_ratio,
        effective_efficiency=eta,
        effective_throughput_score=eff_tp,
    )


def _multi_site_effective_throughput(
    chosen: Sequence[DeviceEfficiencyEstimate],
    *,
    alpha: float,
) -> tuple[float, float]:
    """Compute wall-clock multi-site throughput & max comm ratio for a fixed local horizon."""
    if not chosen:
        return 0.0, 0.0
    if len(chosen) == 1:
        return chosen[0].effective_throughput_score, chosen[0].comm_overhead_ratio

    max_comm = max(e.comm_overhead_ratio for e in chosen)
    # Wall-clock fixed horizon: fast sites do more local steps; slow sites do fewer (no stall)
    raw_sum = sum(e.measured_tok_s * (1.0 - e.churn_loss_fraction) for e in chosen)
    # Account for worst-case sync barrier + cold cache fetch across participating sites
    max_cache_ratio = max(
        e.cache_fetch_seconds / max(1.0, e.sync_seconds / max(1e-4, e.comm_overhead_ratio))
        if e.comm_overhead_ratio > 0.0
        else 0.0
        for e in chosen
    )
    eff = (alpha * raw_sum) / (1.0 + max_comm + max_cache_ratio)
    return round(eff, 4), round(max_comm, 4)


def plan_training_topology(
    *,
    devices: Sequence[PoolDeviceView],
    job: TrainingJobCapabilitySpec,
    policy: RoutingPolicyParams | None = None,
) -> TopologyPlan:
    """Select mathematically optimal single-site vs pruned multi-site DiLoCo training topology."""
    pol = policy or RoutingPolicyParams()
    estimates = [estimate_device_efficiency(d, job, pol) for d in devices]
    eligible = sorted(
        [e for e in estimates if e.eligible],
        key=lambda e: (-e.effective_throughput_score, e.device_id),
    )

    if not eligible:
        accels = "|".join(job.required_accelerators) if job.required_accelerators else "any"
        return TopologyPlan(
            mode="waiting_for_capacity",
            policy_version=pol.policy_version,
            unmet_requirement=(
                f"compatible_training_worker(accel={accels}, mem>={job.required_memory_gb}GB)"
            ),
            rationale="No currently enrolled available device meets hard capability requirements.",
            device_estimates=estimates,
        )

    best_single = eligible[0]
    best_single_tp = best_single.effective_throughput_score

    # Check whether multi-site DiLoCo is even eligible by local horizon & distinct sites
    by_site: dict[str, DeviceEfficiencyEstimate] = {}
    for est in eligible:
        if est.site_id not in by_site:
            by_site[est.site_id] = est
    site_reps = sorted(
        by_site.values(),
        key=lambda e: (-e.effective_throughput_score, e.device_id),
    )

    max_comm_cap = (
        min(pol.max_comm_overhead_ratio, job.max_comm_overhead_ratio)
        if job.max_comm_overhead_ratio is not None
        else pol.max_comm_overhead_ratio
    )

    if (
        not job.is_training_unit
        or job.local_train_minutes < pol.min_diloco_local_minutes
        or len(site_reps) < 2
    ):
        return TopologyPlan(
            mode="single_site_parallel",
            policy_version=pol.policy_version,
            selected_device_ids=[best_single.device_id],
            selected_site_ids=[best_single.site_id],
            pruned_device_ids=[e.device_id for e in eligible[1:]],
            best_single_site_throughput=best_single_tp,
            planned_effective_throughput=best_single_tp,
            predicted_net_speedup=1.0,
            max_selected_comm_ratio=best_single.comm_overhead_ratio,
            rationale=(
                f"Single-site execution selected (local_train={job.local_train_minutes:.0f}m "
                f"< min_diloco={pol.min_diloco_local_minutes:.0f}m or <2 sites); "
                f"routed to highest-efficiency device '{best_single.device_id}' "
                f"(eta={best_single.effective_efficiency:.2f}, "
                f"cache={best_single.has_cached_model})."
            ),
            device_estimates=estimates,
        )

    # Greedy optimal subset construction with straggler/slow-WAN pruning:
    # Add a site ONLY if its comm_ratio <= cap AND adding it strictly increases net throughput!
    chosen: list[DeviceEfficiencyEstimate] = [site_reps[0]]
    cur_tp, cur_comm = _multi_site_effective_throughput(chosen, alpha=pol.merge_efficiency_alpha)
    pruned: list[str] = []

    for cand in site_reps[1:]:
        if cand.comm_overhead_ratio > max_comm_cap:
            pruned.append(cand.device_id)
            continue
        trial = chosen + [cand]
        trial_tp, trial_comm = _multi_site_effective_throughput(
            trial, alpha=pol.merge_efficiency_alpha
        )
        if trial_tp > cur_tp and trial_comm <= max_comm_cap:
            chosen = trial
            cur_tp, cur_comm = trial_tp, trial_comm
        else:
            pruned.append(cand.device_id)

    speedup = round(cur_tp / max(1e-6, best_single_tp), 4)
    if len(chosen) >= 2 and speedup >= pol.min_multi_site_speedup:
        return TopologyPlan(
            mode="site_local_diloco",
            policy_version=pol.policy_version,
            selected_device_ids=[e.device_id for e in chosen],
            selected_site_ids=[e.site_id for e in chosen],
            pruned_device_ids=pruned,
            best_single_site_throughput=best_single_tp,
            planned_effective_throughput=cur_tp,
            predicted_net_speedup=speedup,
            max_selected_comm_ratio=cur_comm,
            rationale=(
                f"Site-local DiLoCo selected across {len(chosen)} sites: "
                f"predicted net speedup {speedup:.2f}x >= {pol.min_multi_site_speedup:.2f}x "
                f"(max comm_ratio={cur_comm:.3f} <= {max_comm_cap:.3f})."
            ),
            device_estimates=estimates,
        )

    return TopologyPlan(
        mode="single_site_parallel",
        policy_version=pol.policy_version,
        selected_device_ids=[best_single.device_id],
        selected_site_ids=[best_single.site_id],
        pruned_device_ids=[e.device_id for e in eligible[1:]],
        best_single_site_throughput=best_single_tp,
        planned_effective_throughput=best_single_tp,
        predicted_net_speedup=1.0,
        max_selected_comm_ratio=best_single.comm_overhead_ratio,
        rationale=(
            f"Single-site parallel retained: multi-site speedup {speedup:.2f}x did not clear "
            f"minimum margin {pol.min_multi_site_speedup:.2f}x after sync/merge discount."
        ),
        device_estimates=estimates,
    )
