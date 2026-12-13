"""Closed-loop Learning from Outcomes: Evidence Value g_{i,z}, Risk R, Ablation & Strategy Loop.

Implements the 8-step improvement cycle and Appendices I & J of SIRI Learning from Outcomes v1.1:
1. Operational decision-cost scorer R = (c_w*FN_w + c_s*FN_s + c_f*FP + c_u*U + C_obs + C_delay
   + C_compute) / N kept separate from proper probability Brier loss.
2. Empirical observation-value learner g_{i,z} = L(a_i^-, y_i) - L(a_{i,z}^+, y_i) with explicit
   stop option, acquisition cost subtraction, and selection-propensity overlap guard.
3. Single-factor ablation error localizer & deterministic follow-up experiment proposer (Appendix
   I & J / T29): verifies count conservation across strata, quantifies corrected vs introduced
   errors, catches Brier-vs-weak-miss tradeoffs, and demands a fresh unseen cohort.
4. Persistent `OutcomeLearningLoop` linking resolved `TemporalClaimLedger` outcomes to `PolicyTrial`
   history so SIRI learns which research operators actually transfer across unseen tasks while
   blocking spent-cohort reuse and objective self-approval (T30).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from statistics import fmean
from typing import Literal

from pydantic import BaseModel, Field

from siri.observations.claims import TemporalClaimLedger
from siri.provenance import utc_now


class OperationalRiskWeights(BaseModel):
    """Pre-declared operational penalty weights (never modifiable by a candidate itself)."""

    cost_missed_weak: float = Field(default=5.0, ge=0.0)
    cost_missed_severe: float = Field(default=50.0, ge=0.0)
    cost_false_alarm: float = Field(default=2.0, ge=0.0)
    cost_abstention: float = Field(default=1.0, ge=0.0)


class OperationalRiskBreakdown(BaseModel):
    """Separates probability Brier loss from actual operational decision cost R."""

    eligible_cycles: int
    brier_loss: float
    false_alarms: int
    missed_weak: int
    missed_severe: int
    abstentions: int
    total_errors: int
    operational_risk_per_cycle: float


def compute_operational_risk(
    *,
    eligible_cycles: int,
    brier_loss: float,
    false_alarms: int,
    missed_weak: int,
    missed_severe: int,
    abstentions: int = 0,
    observation_cost_total: float = 0.0,
    delay_cost_total: float = 0.0,
    compute_cost_total: float = 0.0,
    weights: OperationalRiskWeights | None = None,
) -> OperationalRiskBreakdown:
    """Compute exact v1.1 operational risk R per eligible episode alongside Brier."""
    if eligible_cycles <= 0:
        raise ValueError("eligible_cycles must be > 0.")
    w = weights or OperationalRiskWeights()
    num = (
        w.cost_missed_weak * missed_weak
        + w.cost_missed_severe * missed_severe
        + w.cost_false_alarm * false_alarms
        + w.cost_abstention * abstentions
        + observation_cost_total
        + delay_cost_total
        + compute_cost_total
    )
    return OperationalRiskBreakdown(
        eligible_cycles=eligible_cycles,
        brier_loss=round(brier_loss, 6),
        false_alarms=false_alarms,
        missed_weak=missed_weak,
        missed_severe=missed_severe,
        abstentions=abstentions,
        total_errors=false_alarms + missed_weak + missed_severe,
        operational_risk_per_cycle=round(num / eligible_cycles, 6),
    )


class MaskedObservationEpisode(BaseModel):
    """One paired masked-panel replay episode measuring loss without vs with candidate z."""

    episode_id: str
    candidate_sensor: str
    loss_without: float = Field(ge=0.0)
    loss_with: float = Field(ge=0.0)
    acquisition_cost: float = Field(default=0.0, ge=0.0)
    selection_propensity: float = Field(default=1.0, gt=0.0, le=1.0)


class EvidenceSelectionRanking(BaseModel):
    """Empirical net gain ranking across candidate observations + explicit stop option."""

    selected_action: str
    expected_net_gain: float
    candidate_net_gains: dict[str, float]
    low_overlap_candidates: list[str] = Field(default_factory=list)
    rationale: str


def learn_evidence_value_g_iz(
    episodes: Sequence[MaskedObservationEpisode],
    *,
    min_propensity_overlap: float = 0.10,
) -> EvidenceSelectionRanking:
    """Learn z* = argmax_z [E(L(a^-, y) - L(a^+, y) | D) - C(z, D)] with stop option = 0."""
    by_sensor: dict[str, list[MaskedObservationEpisode]] = {}
    for ep in episodes:
        by_sensor.setdefault(ep.candidate_sensor, []).append(ep)

    net_gains: dict[str, float] = {"stop_no_extra_observation": 0.0}
    low_overlap: list[str] = []

    for sensor, rows in sorted(by_sensor.items()):
        if any(r.selection_propensity < min_propensity_overlap for r in rows):
            low_overlap.append(sensor)
            continue
        # Inverse-propensity weighted empirical paired gain minus acquisition cost
        weights = [1.0 / r.selection_propensity for r in rows]
        w_sum = sum(weights)
        weighted_net = (
            sum(
                w * ((r.loss_without - r.loss_with) - r.acquisition_cost)
                for w, r in zip(weights, rows, strict=True)
            )
            / w_sum
        )
        net_gains[sensor] = round(weighted_net, 6)

    best_action = max(net_gains, key=lambda k: (net_gains[k], k == "stop_no_extra_observation"))
    best_val = net_gains[best_action]
    return EvidenceSelectionRanking(
        selected_action=best_action,
        expected_net_gain=best_val,
        candidate_net_gains=net_gains,
        low_overlap_candidates=sorted(low_overlap),
        rationale=(
            f"Selected '{best_action}' with empirical net gain {best_val:+.6f} "
            f"(excluded {len(low_overlap)} low-overlap candidates)."
        ),
    )


class AblationModelMetrics(BaseModel):
    """Exact counts and Brier for one ablation variant on one evaluation stratum."""

    model_key: str
    brier: float = Field(ge=0.0, le=1.0)
    false_alarm: int = Field(ge=0)
    missed_weak: int = Field(ge=0)
    missed_severe: int = Field(ge=0)
    errors: int = Field(ge=0)


class FollowUpExperimentProposal(BaseModel):
    """Structured Appendix J diagnostic follow-up proposal (never authorizes a release)."""

    status: Literal["research_only"] = "research_only"
    corrected_decisions: int
    introduced_errors: int
    still_wrong: int
    worsened_categories: list[str] = Field(default_factory=list)
    delta_error_counts: dict[str, int] = Field(default_factory=dict)
    next_comparison: str
    new_evaluation_cohort_required: bool = True
    single_factor_attribution: str = ""


def diagnose_ablation_and_propose_next_experiment(
    *,
    strata_metrics: dict[str, dict[str, AblationModelMetrics]],
    corrected_decisions: int,
    introduced_errors: int,
    still_wrong: int,
) -> FollowUpExperimentProposal:
    """Verify stratum count conservation, localize gain vs tradeoff & propose next step (T29)."""
    required_blocks = {"all", "stable", "possibly_transient"}
    if set(strata_metrics) != required_blocks:
        raise ValueError(
            f"Expected strata {sorted(required_blocks)}, got {sorted(strata_metrics)}."
        )

    # Verify per-row error sum and stratum conservation (all == stable + possibly_transient)
    for block_name, models in strata_metrics.items():
        for key, m in models.items():
            if m.false_alarm + m.missed_weak + m.missed_severe != m.errors:
                raise ValueError(f"Inconsistent error total in {block_name}/{key}.")

    for key in ("selected", "sensor_only_change", "refreshed"):
        if key not in strata_metrics["all"]:
            raise ValueError(f"Missing required ablation comparator '{key}'.")
        a = strata_metrics["all"][key]
        s = strata_metrics["stable"][key]
        t = strata_metrics["possibly_transient"][key]
        if (
            a.false_alarm != s.false_alarm + t.false_alarm
            or a.missed_weak != s.missed_weak + t.missed_weak
            or a.missed_severe != s.missed_severe + t.missed_severe
        ):
            raise ValueError(f"Stratum count conservation failed for '{key}'.")

    sel = strata_metrics["all"]["selected"]
    sens = strata_metrics["all"]["sensor_only_change"]
    ref = strata_metrics["all"]["refreshed"]

    delta_counts = {
        "false_alarm": sel.false_alarm - sens.false_alarm,
        "missed_weak": sel.missed_weak - sens.missed_weak,
        "missed_severe": sel.missed_severe - sens.missed_severe,
    }
    worsened = [k for k, v in delta_counts.items() if v > 0]

    # Single-factor attribution: how much of Brier drop came from sensor vs window?
    sensor_brier_gain = round(ref.brier - sens.brier, 6)
    window_brier_gain = round(sens.brier - sel.brier, 6)
    attribution = (
        f"sensor_change_brier_gain={sensor_brier_gain:+.6f}, "
        f"window_change_brier_gain={window_brier_gain:+.6f}"
    )

    if sel.brier < sens.brier and worsened:
        next_action = "compare objective, calibration and threshold at fixed sensor pair"
    elif worsened:
        next_action = "investigate window regression at fixed sensor pair"
    else:
        next_action = "replicate across independent systems"

    return FollowUpExperimentProposal(
        corrected_decisions=corrected_decisions,
        introduced_errors=introduced_errors,
        still_wrong=still_wrong,
        worsened_categories=worsened,
        delta_error_counts=delta_counts,
        next_comparison=next_action,
        new_evaluation_cohort_required=True,
        single_factor_attribution=attribution,
    )


class PolicyTrialRecord(BaseModel):
    """Versioned outer-loop trial record (including failed/rejected experiments and real cost)."""

    trial_id: str
    operator_name: str
    context_tag: str
    parent_version: str
    candidate_version: str
    cohort_sha256: str
    dev_gain: float
    prospective_gain: float
    search_cost: float = Field(ge=0.0)
    verification_cost: float = Field(ge=0.0)
    promoted: bool
    created_at: datetime = Field(default_factory=utc_now)


class StrategyRecommendation(BaseModel):
    """Next research operator recommended from empirical transfer history (Step 8)."""

    recommended_operator: str
    expected_transfer_rate: float
    expected_net_gain_per_unit_cost: float
    trials_analyzed: int
    rejected_overfit_count: int
    matured_ledger_failures_seen: int
    rationale: str


class OutcomeLearningLoop:
    """Connects live TemporalClaimLedger outcomes to PolicyTrial strategy learning (Steps 5-8)."""

    def __init__(self, ledger_path: Path | None = None) -> None:
        self.ledger_path = ledger_path
        self.trials: list[PolicyTrialRecord] = []
        self.spent_cohort_sha256s: set[str] = set()
        self.matured_failure_summaries: list[dict[str, object]] = []
        if ledger_path is not None and ledger_path.exists():
            self._load(ledger_path)

    def _load(self, path: Path) -> None:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = PolicyTrialRecord.model_validate_json(line)
            self.trials.append(row)
            self.spent_cohort_sha256s.add(row.cohort_sha256)

    def record_policy_trial(self, trial: PolicyTrialRecord) -> PolicyTrialRecord:
        """Append a completed trial (win OR rejected overfit) and mark its final cohort spent."""
        if trial.cohort_sha256 in self.spent_cohort_sha256s:
            raise ValueError(
                f"Cohort reuse blocked (T30): final evaluation cohort '{trial.cohort_sha256}' "
                "was already opened in a previous trial; a fresh cohort is required."
            )
        self.trials.append(trial)
        self.spent_cohort_sha256s.add(trial.cohort_sha256)
        if self.ledger_path is not None:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            with self.ledger_path.open("a", encoding="utf-8") as fp:
                fp.write(trial.model_dump_json() + chr(10))
        return trial

    def ingest_matured_outcomes(
        self,
        claim_ledger: TemporalClaimLedger,
        *,
        high_loss_threshold: float = 0.25,
    ) -> int:
        """Pull resolved high-loss live outcomes from TemporalClaimLedger to guide research."""
        added = 0
        seen_ids = {str(item["score_event_id"]) for item in self.matured_failure_summaries}
        active = claim_ledger.active_scores()
        eligible = {
            ev.score_event_id
            for ev in active
            if ev.outcome_status == "resolved"
            and ev.brier_loss is not None
            and ev.brier_loss >= high_loss_threshold
        }
        self.matured_failure_summaries = [
            row for row in self.matured_failure_summaries if row["score_event_id"] in eligible
        ]
        for ev in active:
            if ev.score_event_id in seen_ids:
                continue
            if ev.score_event_id in eligible:
                self.matured_failure_summaries.append(
                    {
                        "score_event_id": ev.score_event_id,
                        "target_id": ev.target_id,
                        "model_version": ev.model_version,
                        "lead_seconds": ev.lead_seconds,
                        "brier_loss": ev.brier_loss,
                    }
                )
                added += 1
        return added

    def recommend_next_operator(
        self,
        *,
        candidate_operators: Sequence[str],
        context_tag: str | None = None,
    ) -> StrategyRecommendation:
        """Rank research operators by empirical prospective net return per unit research cost."""
        if not candidate_operators:
            raise ValueError("candidate_operators must be non-empty.")

        scored: list[tuple[float, float, str]] = []
        rejected_overfits = sum(
            1 for t in self.trials if t.dev_gain > 0 and (t.prospective_gain <= 0 or not t.promoted)
        )

        for op in candidate_operators:
            matching = [
                t
                for t in self.trials
                if t.operator_name == op and (context_tag is None or t.context_tag == context_tag)
            ]
            if not matching:
                # Optimistic exploration prior for untested operators (bounded)
                scored.append((0.001, 0.5, op))
                continue
            transfer_rate = sum(1 for t in matching if t.promoted and t.prospective_gain > 0) / len(
                matching
            )
            mean_net_per_cost = fmean(
                t.prospective_gain / max(0.01, t.search_cost + t.verification_cost)
                for t in matching
            )
            scored.append((round(mean_net_per_cost, 6), round(transfer_rate, 4), op))

        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        best_net, best_tr, best_op = scored[0]
        return StrategyRecommendation(
            recommended_operator=best_op,
            expected_transfer_rate=best_tr,
            expected_net_gain_per_unit_cost=best_net,
            trials_analyzed=len(self.trials),
            rejected_overfit_count=rejected_overfits,
            matured_ledger_failures_seen=len(self.matured_failure_summaries),
            rationale=(
                f"Recommended operator '{best_op}' (transfer_rate={best_tr:.1%}, "
                f"prospective_gain/cost={best_net:+.6f}) across {len(self.trials)} trials "
                f"({rejected_overfits} dev-overfits rejected, "
                f"{len(self.matured_failure_summaries)} live ledger failures queued)."
            ),
        )

    def snapshot_json(self) -> str:
        return json.dumps(
            {
                "trials_count": len(self.trials),
                "spent_cohorts": sorted(self.spent_cohort_sha256s),
                "matured_failures": self.matured_failure_summaries,
            },
            indent=2,
        )
