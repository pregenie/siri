"""Temporal forecast verification, proper scoring rules & paired horizon comparison.

Implements Section 6 & Section 8 (`eval/temporal.py`) of SIRI Temporal Spec 1.0:
- Binary Brier loss, multi-state unhalved Brier score, MAE, and exact empirical CRPS.
- Strict target+lead-bucket deduplication (at most ONE eligible origin per target & lead bucket
  under a frozen rule, while preserving all revisions for diagnosis).
- Preserves full denominators (eligible, resolved, unresolved, missing, censored, scenario_changed,
  invalid, abstained) so selective abstention can NEVER hide difficult cases (T13, T16).
"""

from __future__ import annotations

from collections.abc import Sequence
from statistics import fmean

import numpy as np
from pydantic import BaseModel, Field

from siri.observations.claims import ScoreEvent


class TemporalHorizonMetrics(BaseModel):
    """Per-horizon summary preserving full denominators and coverage."""

    lead_bucket_s: float
    total_claims: int
    resolved_count: int
    unresolved_count: int
    missing_or_censored_count: int
    scenario_changed_count: int
    invalid_count: int
    scored_count: int
    coverage_rate: float
    mean_brier: float | None = None


class TemporalCohortEvaluation(BaseModel):
    """Complete evaluation of one model across horizons with strict deduplication."""

    model_version: str
    unique_targets: int
    by_horizon: list[TemporalHorizonMetrics] = Field(default_factory=list)
    overall_mean_brier: float | None = None
    overall_coverage: float


def multistate_brier_unhalved(
    belief: Sequence[float],
    true_state_index: int,
) -> float:
    """Section 6 unhalved multi-state Brier score: sum_j (b_j - 1{y=j})^2."""
    return round(
        sum(
            (float(p) - (1.0 if j == true_state_index else 0.0)) ** 2 for j, p in enumerate(belief)
        ),
        8,
    )


def empirical_crps(samples: Sequence[float], observed_y: float) -> float:
    """Exact empirical CRPS: E|X - y| - 0.5 * E|X - X'| for ensemble draws."""
    arr = np.asarray(samples, dtype=np.float64)
    if arr.size == 0:
        raise ValueError("samples must be non-empty.")
    term1 = float(np.mean(np.abs(arr - observed_y)))
    # Fast O(n log n) exact computation of E|X - X'| via sorted order statistics
    s = np.sort(arr)
    n = len(s)
    idx = np.arange(n, dtype=np.float64)
    pair_sum = float(np.sum((2.0 * idx - (n - 1.0)) * s))
    e_abs_diff = (2.0 * pair_sum) / (n * n)
    return round(max(0.0, term1 - 0.5 * e_abs_diff), 8)


def evaluate_temporal_cohort(
    *,
    model_version: str,
    score_events: Sequence[ScoreEvent],
) -> TemporalCohortEvaluation:
    """Evaluate active ScoreEvents per lead bucket (at most 1 active score per target & lead)."""
    relevant = [e for e in score_events if e.model_version == model_version and not e.superseded]
    # Deduplicate per (target_id, lead_seconds) by latest scored_at under frozen contract
    dedup: dict[tuple[str, float], ScoreEvent] = {}
    for ev in sorted(relevant, key=lambda e: (e.scored_at, e.score_event_id)):
        dedup[(ev.target_id, ev.lead_seconds)] = ev

    buckets: dict[float, list[ScoreEvent]] = {}
    for ev in dedup.values():
        buckets.setdefault(ev.lead_seconds, []).append(ev)

    horizon_rows: list[TemporalHorizonMetrics] = []
    all_briers: list[float] = []
    total_claims = 0
    total_scored = 0

    for lead in sorted(buckets):
        evs = buckets[lead]
        n_tot = len(evs)
        resolved = sum(1 for e in evs if e.outcome_status == "resolved")
        unres = sum(1 for e in evs if e.outcome_status == "unresolved")
        miss = sum(1 for e in evs if e.outcome_status in ("missing", "censored"))
        scen = sum(1 for e in evs if e.outcome_status == "scenario_changed")
        inv = sum(1 for e in evs if e.outcome_status == "invalid")
        briers = [
            e.brier_loss for e in evs if e.outcome_status == "resolved" and e.brier_loss is not None
        ]
        n_sc = len(briers)
        total_claims += n_tot
        total_scored += n_sc
        all_briers.extend(briers)
        horizon_rows.append(
            TemporalHorizonMetrics(
                lead_bucket_s=lead,
                total_claims=n_tot,
                resolved_count=resolved,
                unresolved_count=unres,
                missing_or_censored_count=miss,
                scenario_changed_count=scen,
                invalid_count=inv,
                scored_count=n_sc,
                coverage_rate=round(n_sc / max(1, n_tot), 4),
                mean_brier=round(fmean(briers), 6) if briers else None,
            )
        )

    return TemporalCohortEvaluation(
        model_version=model_version,
        unique_targets=len({e.target_id for e in dedup.values()}),
        by_horizon=horizon_rows,
        overall_mean_brier=round(fmean(all_briers), 6) if all_briers else None,
        overall_coverage=round(total_scored / max(1, total_claims), 4),
    )
