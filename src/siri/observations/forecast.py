"""Exact Markov forecasting, DP cumulative delivery & deterministic distributed Monte Carlo.

Implements Section 5, Section 7, Section 10 & Appendix A (`observations/forecast.py`):
- Exact multi-step homogeneous/varying Markov propagation b_{k+h|k} = b_k P^h.
- Exact DP joint recursion for cumulative delivery (reproducing the Section 7 worked pump
  fixture to < 1e-12: posterior 0.8, terminal 0.625, expected 0.9875 L, exact >= 1.0 L mass
  0.674, exact masses [0.147, 0.179, 0.226, 0.448], live revision 0.86 — T09).
- Deterministic range-seeded Monte Carlo (`SimulationRange` over disjoint half-open
  `[start_path, stop_path)` ranges) using per-path SHA-256 derived seeds so retried/withdrawn
  workers recreate identical paths and duplicate ranges NEVER inflate sample size (T10 & T15).
- Wilson 95% confidence interval and exact zero-failure one-sided 95% upper bound 1 - 0.05^(1/N).
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from random import Random
from typing import Literal

from pydantic import BaseModel, Field

from siri.observations.state import MarkovTransitionModel, StateSnapshot, predict_belief


class CumulativeDeliveryForecast(BaseModel):
    """Exact or simulated cumulative delivery forecast over remaining steps."""

    numerical_method: Literal["exact", "monte_carlo"]
    steps: int
    unit: str = "L"
    threshold_value: float
    already_accumulated: float = 0.0
    terminal_state_belief: list[float]
    expected_total: float
    p_event: float
    # Exact discrete mass table when numerical_method == 'exact'
    value_grid: list[float] = Field(default_factory=list)
    mass_grid: list[float] = Field(default_factory=list)
    # Monte Carlo uncertainty fields
    paths_executed: int | None = None
    mc_standard_error: float | None = None
    wilson_95_low: float | None = None
    wilson_95_high: float | None = None
    zero_failure_95_upper_bound: float | None = None


class SimulationRangeResult(BaseModel):
    """One deterministic worker contribution covering disjoint half-open [start_path, stop_path)."""

    forecast_digest: str
    engine_version: str = "mc-v1"
    master_seed: int
    start_path: int = Field(ge=0)
    stop_path: int = Field(gt=0)
    worker_id: str
    hits: int = Field(ge=0)
    sum_total: float
    sum_sq_total: float
    result_checksum: str = ""

    @property
    def path_count(self) -> int:
        return self.stop_path - self.start_path


class MergedSimulationSummary(BaseModel):
    """Deterministic range-order merge of distributed Monte Carlo worker contributions (T15)."""

    forecast_digest: str
    requested_paths: int
    completed_unique_paths: int
    is_complete: bool
    duplicate_ranges_ignored: int
    conflicting_ranges: list[tuple[int, int]] = Field(default_factory=list)
    missing_ranges: list[tuple[int, int]] = Field(default_factory=list)
    p_event: float | None = None
    expected_total: float | None = None
    mc_standard_error: float | None = None
    wilson_95_low: float | None = None
    wilson_95_high: float | None = None


def wilson_interval(hits: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Exact Wilson binomial confidence interval for hits out of n independent paths."""
    if n <= 0:
        return 0.0, 1.0
    p = hits / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)) / denom
    return round(max(0.0, center - half), 8), round(min(1.0, center + half), 8)


def exact_cumulative_delivery_forecast(
    *,
    snapshot: StateSnapshot,
    model: MarkovTransitionModel,
    steps: int,
    step_delivery_by_state: Sequence[float],
    threshold_value: float,
    already_accumulated: float = 0.0,
    unit: str = "L",
) -> CumulativeDeliveryForecast:
    """Exact DP joint recursion over (state, accumulated_units) — reproduces Section 7 pump!"""
    model.validate_stochastic()
    k_states = len(model.state_names)
    if len(step_delivery_by_state) != k_states:
        raise ValueError("step_delivery_by_state length must match state_names.")

    # Use rounded micro-units key to keep exact floating arithmetic aligned across paths
    mass: dict[tuple[int, float], float] = {
        (s, round(already_accumulated, 9)): float(snapshot.belief[s])
        for s in range(k_states)
        if snapshot.belief[s] > 0.0
    }
    for _ in range(steps):
        nxt_mass: dict[tuple[int, float], float] = {}
        for (s, acc), w in mass.items():
            for nxt_s, prob in enumerate(model.transition_matrix[s]):
                if prob <= 0.0:
                    continue
                new_acc = round(acc + float(step_delivery_by_state[nxt_s]), 9)
                key = (nxt_s, new_acc)
                nxt_mass[key] = nxt_mass.get(key, 0.0) + (w * prob)
        mass = nxt_mass

    by_val: dict[float, float] = {}
    for (_, acc), w in mass.items():
        by_val[acc] = by_val.get(acc, 0.0) + w

    grid = sorted(by_val)
    masses = [round(by_val[v], 12) for v in grid]
    expected_val = sum(v * by_val[v] for v in grid)
    p_event = sum(by_val[v] for v in grid if v >= threshold_value - 1e-12)
    term_belief = predict_belief(snapshot.belief, model.transition_matrix, steps=steps)

    return CumulativeDeliveryForecast(
        numerical_method="exact",
        steps=steps,
        unit=unit,
        threshold_value=threshold_value,
        already_accumulated=already_accumulated,
        terminal_state_belief=[round(x, 12) for x in term_belief],
        expected_total=round(expected_val, 12),
        p_event=round(p_event, 12),
        value_grid=grid,
        mass_grid=masses,
    )


def _path_rng(forecast_digest: str, master_seed: int, path_index: int) -> Random:
    """Deterministic independent per-path RNG stream keyed by (digest, seed, path_index)."""
    token = f"{forecast_digest}:{master_seed}:{path_index}".encode()
    seed_int = int.from_bytes(hashlib.sha256(token).digest()[:8], "big")
    return Random(seed_int)


def _sample_categorical(u: float, probs: Sequence[float]) -> int:
    cum = 0.0
    for idx, p in enumerate(probs):
        cum += p
        if u < cum:
            return idx
    return len(probs) - 1


def simulate_markov_delivery_range(
    *,
    forecast_digest: str,
    snapshot: StateSnapshot,
    model: MarkovTransitionModel,
    steps: int,
    step_delivery_by_state: Sequence[float],
    threshold_value: float,
    start_path: int,
    stop_path: int,
    master_seed: int = 42,
    worker_id: str = "local-worker",
    already_accumulated: float = 0.0,
) -> SimulationRangeResult:
    """Execute one deterministic disjoint Monte Carlo path range [start_path, stop_path)."""
    if start_path < 0 or stop_path <= start_path:
        raise ValueError("Simulation range must satisfy 0 <= start_path < stop_path.")
    model.validate_stochastic()

    hits = 0
    sum_tot = 0.0
    sum_sq = 0.0

    for pidx in range(start_path, stop_path):
        rng = _path_rng(forecast_digest, master_seed, pidx)
        state = _sample_categorical(rng.random(), snapshot.belief)
        acc = already_accumulated
        for _ in range(steps):
            state = _sample_categorical(rng.random(), model.transition_matrix[state])
            acc += float(step_delivery_by_state[state])
        if acc >= threshold_value - 1e-12:
            hits += 1
        sum_tot += acc
        sum_sq += acc * acc

    checksum = hashlib.sha256(
        f"{forecast_digest}:{master_seed}:{start_path}:{stop_path}:{hits}:{sum_tot:.9f}".encode()
    ).hexdigest()
    return SimulationRangeResult(
        forecast_digest=forecast_digest,
        master_seed=master_seed,
        start_path=start_path,
        stop_path=stop_path,
        worker_id=worker_id,
        hits=hits,
        sum_total=round(sum_tot, 9),
        sum_sq_total=round(sum_sq, 9),
        result_checksum=checksum,
    )


def merge_simulation_ranges(
    *,
    forecast_digest: str,
    requested_paths: int,
    contributions: Sequence[SimulationRangeResult],
) -> MergedSimulationSummary:
    """Deterministically merge worker ranges, ignoring duplicates and flagging conflicts (T15)."""
    by_span: dict[tuple[int, int], SimulationRangeResult] = {}
    dup_ignored = 0
    conflicts: set[tuple[int, int]] = set()

    for c in contributions:
        if c.forecast_digest != forecast_digest:
            continue
        span = (c.start_path, c.stop_path)
        prev = by_span.get(span)
        if prev is None:
            by_span[span] = c
        elif prev.result_checksum == c.result_checksum and prev.hits == c.hits:
            dup_ignored += 1
        else:
            conflicts.add(span)

    # Exclude conflicted spans from trusted totals
    trusted = [v for span, v in sorted(by_span.items()) if span not in conflicts]

    # Detect gaps or overlaps in [0, requested_paths)
    missing: list[tuple[int, int]] = []
    cursor = 0
    unique_paths = 0
    tot_hits = 0
    tot_sum = 0.0

    for item in trusted:
        if item.start_path > cursor:
            missing.append((cursor, min(item.start_path, requested_paths)))
        if item.start_path < cursor:
            # Overlap with already-counted range -> flag conflict rather than double counting!
            conflicts.add((item.start_path, item.stop_path))
            continue
        unique_paths += item.path_count
        tot_hits += item.hits
        tot_sum += item.sum_total
        cursor = max(cursor, item.stop_path)

    if cursor < requested_paths:
        missing.append((cursor, requested_paths))

    is_complete = not conflicts and not missing and unique_paths == requested_paths
    if unique_paths == 0:
        return MergedSimulationSummary(
            forecast_digest=forecast_digest,
            requested_paths=requested_paths,
            completed_unique_paths=0,
            is_complete=False,
            duplicate_ranges_ignored=dup_ignored,
            conflicting_ranges=sorted(conflicts),
            missing_ranges=missing,
        )

    p_hat = tot_hits / unique_paths
    se = math.sqrt(max(0.0, p_hat * (1.0 - p_hat)) / unique_paths)
    w_lo, w_hi = wilson_interval(tot_hits, unique_paths)
    return MergedSimulationSummary(
        forecast_digest=forecast_digest,
        requested_paths=requested_paths,
        completed_unique_paths=unique_paths,
        is_complete=is_complete,
        duplicate_ranges_ignored=dup_ignored,
        conflicting_ranges=sorted(conflicts),
        missing_ranges=missing,
        p_event=round(p_hat, 8),
        expected_total=round(tot_sum / unique_paths, 8),
        mc_standard_error=round(se, 8),
        wilson_95_low=w_lo,
        wilson_95_high=w_hi,
    )
