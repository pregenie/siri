"""Evolutionary dispatch-policy search (FunSearch/OpenEvolve pattern) with fixed invariants.

AI proposes candidate scheduling rules while resource permissions, physical constraints,
starvation limits for small communities, and hidden evaluation workloads remain frozen.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from pydantic import BaseModel, Field


class DispatchLoad(BaseModel):
    """Single eligible load competing for shared community capacity."""

    load_id: str
    community_id: str
    community_size_tier: str  # "small" | "medium" | "large"
    age_hours: float = Field(ge=0.0)
    deadline_hours: float = Field(gt=0.0)
    processing_hours: float = Field(gt=0.0)
    haul_cost_by_site_usd: dict[str, float]
    energy_kwh_by_site: dict[str, float]


class DispatchSite(BaseModel):
    """Authorized site capacity available in a fixed hidden evaluation workload."""

    site_id: str
    available_hours: float = Field(gt=0.0)
    operating_cost_per_hour_usd: float = Field(ge=0.0)


class DispatchPolicyMetrics(BaseModel):
    """Hidden-workload evaluation result for one candidate dispatch rule."""

    policy_name: str
    completed_loads: int
    total_loads: int
    on_time_loads: int
    total_cost_usd: float
    total_energy_kwh: float
    max_small_community_wait_hours: float
    invariant_double_booking_ok: bool
    small_community_starvation_free: bool
    passed_all_guards: bool


class PolicySearchSummary(BaseModel):
    """Budget-accounted evolutionary search outcome separating software vs model gains."""

    baseline_policy: DispatchPolicyMetrics
    best_policy: DispatchPolicyMetrics
    all_candidates: list[DispatchPolicyMetrics] = Field(default_factory=list)
    model_calls_charged: int
    failed_trials_charged: int
    software_improvement_found: bool
    improvement_note: str


# Policy function receives (remaining_loads, site_remaining_hours) -> chosen (load_id, site_id)
DispatchPolicyFn = Callable[
    [Sequence[DispatchLoad], Sequence[DispatchSite], dict[str, float]],
    tuple[str, str] | None,
]


def fifo_lowest_cost_policy(
    loads: Sequence[DispatchLoad],
    sites: Sequence[DispatchSite],
    remaining_hours: dict[str, float],
) -> tuple[str, str] | None:
    """Baseline policy: oldest load first, assigned to lowest-cost site with capacity."""
    ordered = sorted(loads, key=lambda item: (-item.age_hours, item.load_id))
    for load in ordered:
        feasible = [
            (
                load.haul_cost_by_site_usd.get(s.site_id, 1e9)
                + load.processing_hours * s.operating_cost_per_hour_usd,
                s.site_id,
            )
            for s in sites
            if remaining_hours[s.site_id] + 1e-9 >= load.processing_hours
            and s.site_id in load.haul_cost_by_site_usd
        ]
        if feasible:
            feasible.sort()
            return load.load_id, feasible[0][1]
    return None


def deadline_and_small_community_aware_policy(
    loads: Sequence[DispatchLoad],
    sites: Sequence[DispatchSite],
    remaining_hours: dict[str, float],
) -> tuple[str, str] | None:
    """Candidate policy: prioritizes urgent deadlines & prevents small-community starvation."""
    def _priority(load: DispatchLoad) -> tuple[float, float, str]:
        slack = load.deadline_hours - load.processing_hours
        small_boost = -4.0 if load.community_size_tier == "small" else 0.0
        return (slack + small_boost, -load.age_hours, load.load_id)

    for load in sorted(loads, key=_priority):
        feasible = [
            (
                load.haul_cost_by_site_usd.get(s.site_id, 1e9)
                + load.processing_hours * s.operating_cost_per_hour_usd
                + 0.1 * load.energy_kwh_by_site.get(s.site_id, 0.0),
                s.site_id,
            )
            for s in sites
            if remaining_hours[s.site_id] + 1e-9 >= load.processing_hours
            and s.site_id in load.haul_cost_by_site_usd
        ]
        if feasible:
            feasible.sort()
            return load.load_id, feasible[0][1]
    return None


def evaluate_dispatch_policy(
    *,
    policy_name: str,
    policy_fn: DispatchPolicyFn,
    loads: Sequence[DispatchLoad],
    sites: Sequence[DispatchSite],
    max_small_community_wait_limit_hours: float = 24.0,
) -> DispatchPolicyMetrics:
    """Independent frozen evaluator enforcing non-double-booking and anti-starvation."""
    remaining_loads = {item.load_id: item for item in loads}
    remaining_hours = {s.site_id: s.available_hours for s in sites}
    site_clock = {s.site_id: 0.0 for s in sites}
    site_map = {s.site_id: s for s in sites}

    completed = 0
    on_time = 0
    total_cost = 0.0
    total_energy = 0.0
    max_small_wait = 0.0
    double_book_ok = True

    while remaining_loads:
        choice = policy_fn(list(remaining_loads.values()), sites, dict(remaining_hours))
        if choice is None:
            break
        load_id, site_id = choice
        if load_id not in remaining_loads or site_id not in site_map:
            double_book_ok = False
            break
        load = remaining_loads.pop(load_id)
        if remaining_hours[site_id] + 1e-9 < load.processing_hours:
            double_book_ok = False
            break

        wait_before_start = site_clock[site_id]
        finish_time = wait_before_start + load.processing_hours
        site_clock[site_id] = finish_time
        remaining_hours[site_id] = round(remaining_hours[site_id] - load.processing_hours, 6)

        completed += 1
        if finish_time <= load.deadline_hours:
            on_time += 1
        if load.community_size_tier == "small":
            max_small_wait = max(max_small_wait, wait_before_start + load.age_hours)

        total_cost += (
            load.haul_cost_by_site_usd[site_id]
            + load.processing_hours * site_map[site_id].operating_cost_per_hour_usd
        )
        total_energy += load.energy_kwh_by_site.get(site_id, 0.0)

    # Any uncompleted small-community load counts as starvation violation
    unserved_small = any(
        item.community_size_tier == "small" for item in remaining_loads.values()
    )
    starvation_free = (
        not unserved_small and max_small_wait <= max_small_community_wait_limit_hours
    )

    return DispatchPolicyMetrics(
        policy_name=policy_name,
        completed_loads=completed,
        total_loads=len(loads),
        on_time_loads=on_time,
        total_cost_usd=round(total_cost, 2),
        total_energy_kwh=round(total_energy, 2),
        max_small_community_wait_hours=round(max_small_wait, 2),
        invariant_double_booking_ok=double_book_ok,
        small_community_starvation_free=starvation_free,
        passed_all_guards=(double_book_ok and starvation_free),
    )


def run_policy_search(
    *,
    baseline_name: str,
    baseline_fn: DispatchPolicyFn,
    candidates: Sequence[tuple[str, DispatchPolicyFn]],
    hidden_loads: Sequence[DispatchLoad],
    hidden_sites: Sequence[DispatchSite],
    max_small_community_wait_limit_hours: float = 24.0,
) -> PolicySearchSummary:
    """Compare candidate dispatch rules against baseline on identical hidden workloads."""
    base_metrics = evaluate_dispatch_policy(
        policy_name=baseline_name,
        policy_fn=baseline_fn,
        loads=hidden_loads,
        sites=hidden_sites,
        max_small_community_wait_limit_hours=max_small_community_wait_limit_hours,
    )
    evaluated: list[DispatchPolicyMetrics] = []
    failed_trials = 0
    best = base_metrics

    def _rank_key(m: DispatchPolicyMetrics) -> tuple[int, int, int, float]:
        return (
            1 if m.passed_all_guards else 0,
            m.on_time_loads,
            m.completed_loads,
            -m.total_cost_usd,
        )

    for name, fn in candidates:
        metrics = evaluate_dispatch_policy(
            policy_name=name,
            policy_fn=fn,
            loads=hidden_loads,
            sites=hidden_sites,
            max_small_community_wait_limit_hours=max_small_community_wait_limit_hours,
        )
        evaluated.append(metrics)
        if not metrics.passed_all_guards:
            failed_trials += 1
        elif _rank_key(metrics) > _rank_key(best):
            best = metrics

    improved = best.policy_name != base_metrics.policy_name
    note = (
        f"Software dispatch improvement found: '{best.policy_name}' improved on-time loads "
        f"{base_metrics.on_time_loads}->{best.on_time_loads} and cost "
        f"${base_metrics.total_cost_usd:.2f}->${best.total_cost_usd:.2f} while passing all guards."
        if improved
        else (
            "No candidate beat the baseline while passing all invariant and "
            "anti-starvation guards."
        )
    )
    return PolicySearchSummary(
        baseline_policy=base_metrics,
        best_policy=best,
        all_candidates=evaluated,
        model_calls_charged=len(candidates),
        failed_trials_charged=failed_trials,
        software_improvement_found=improved,
        improvement_note=note,
    )
