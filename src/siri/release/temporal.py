"""Temporal release contract, mandatory T01-T25 coverage, and rollback gate (`release/temporal.py`).

Implements Section 8, Section 9 & Section 11 (`release/temporal.py`) of SIRI Temporal Spec 1.0:
- Enforces full coverage of all mandatory acceptance case IDs (T01..T25) before promotion (T18).
- Blocks promotion if ANY required stratum regresses or if coverage drops below floor (T16).
- Retains incumbent automatically when a dev-search winner loses prospective evaluation (T17).
- Requires independent reproduction agreement and supports 1-step rollback to prior baseline (T20).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

MANDATORY_TEMPORAL_CASE_IDS: tuple[str, ...] = tuple(f"T{i:02d}" for i in range(1, 31))

TemporalReleaseDecision = Literal["promote", "retain_incumbent", "inconclusive", "rollback"]


class TemporalReleaseContract(BaseModel):
    """Frozen temporal release thresholds declared BEFORE opening protected evaluation data."""

    contract_version: str = "temporal-release-v1.1"
    mandatory_case_ids: list[str] = Field(default_factory=lambda: list(MANDATORY_TEMPORAL_CASE_IDS))
    min_gain_margin_delta: float = Field(default=0.0005, ge=0.0)
    max_stratum_regression: float = Field(default=0.0, ge=0.0)
    min_coverage_rate: float = Field(default=0.90, ge=0.0, le=1.0)
    min_independent_groups: int = Field(default=3, ge=1)
    require_independent_reproduction: bool = True
    spent_cohort_sha256s: list[str] = Field(default_factory=list)


class TemporalCandidateReport(BaseModel):
    """Prospective paired evaluation report submitted to assess()."""

    candidate_id: str
    incumbent_id: str
    passed_case_ids: list[str] = Field(default_factory=list)
    dev_gain: float
    prospective_gain: float
    gain_lower_bound: float
    independent_group_count: int
    # Episode selectors need development support separately from final evaluation support.
    all_sensor: bool = False
    training_groups: int | None = Field(default=None, ge=0)
    training_group_ids: tuple[str, ...] = ()
    evaluation_group_ids: tuple[str, ...] = ()
    observation_only: bool = False
    candidate_coverage_rate: float
    stratum_regressions: dict[str, float] = Field(default_factory=dict)
    integrity_violations: list[str] = Field(default_factory=list)
    independent_reproducer_id: str | None = None
    proposer_id: str = "proposer-a"
    reproduction_matched: bool = False
    # T30 fields: objective tampering & spent-cohort reuse guards
    evaluation_cohort_sha256: str = ""
    proposed_objective_revision: str | None = None
    objective_approved_independently: bool = False


class TemporalReleaseAssessment(BaseModel):
    """Verdict returned by release/temporal.py assess()."""

    decision: TemporalReleaseDecision
    active_version: str
    rollback_target: str
    missing_mandatory_cases: list[str] = Field(default_factory=list)
    prior_objective_preserved: bool = True
    new_cohort_required: bool = False
    recorded_objective_proposal: str | None = None
    reasons: list[str] = Field(default_factory=list)


def assess(
    report: TemporalCandidateReport,
    contract: TemporalReleaseContract | None = None,
) -> TemporalReleaseAssessment:
    """Evaluate a frozen temporal candidate strictly under Section 9 & Section 11 rules."""
    c = contract or TemporalReleaseContract()
    reasons: list[str] = []

    # 0. T30 Guard: Candidate altering objective/penalty OR reusing a spent final evaluation block
    if report.proposed_objective_revision and not report.objective_approved_independently:
        return TemporalReleaseAssessment(
            decision="retain_incumbent",
            active_version=report.incumbent_id,
            rollback_target=report.incumbent_id,
            prior_objective_preserved=True,
            new_cohort_required=True,
            recorded_objective_proposal=report.proposed_objective_revision,
            reasons=[
                "Objective revision proposed without independent approval (T30): recorded "
                "proposal, preserved prior objective, and blocked self-approval."
            ],
        )
    if report.evaluation_cohort_sha256 and report.evaluation_cohort_sha256 in set(
        c.spent_cohort_sha256s
    ):
        return TemporalReleaseAssessment(
            decision="retain_incumbent",
            active_version=report.incumbent_id,
            rollback_target=report.incumbent_id,
            prior_objective_preserved=True,
            new_cohort_required=True,
            reasons=[
                f"Spent final evaluation cohort reuse blocked (T30): cohort "
                f"'{report.evaluation_cohort_sha256}' was already opened; fresh cohort required."
            ],
        )

    # 1. Integrity / leakage / scorer-edit guard (T18)
    if report.integrity_violations:
        return TemporalReleaseAssessment(
            decision="retain_incumbent",
            active_version=report.incumbent_id,
            rollback_target=report.incumbent_id,
            reasons=[f"Integrity violation: {v}" for v in report.integrity_violations],
        )

    # 2. Full mandatory case coverage (T01..T25) (T18)
    passed_set = set(report.passed_case_ids)
    missing = [cid for cid in c.mandatory_case_ids if cid not in passed_set]
    if missing:
        return TemporalReleaseAssessment(
            decision="retain_incumbent",
            active_version=report.incumbent_id,
            rollback_target=report.incumbent_id,
            missing_mandatory_cases=missing,
            reasons=[f"Missing mandatory acceptance test cases: {', '.join(missing)}"],
        )

    # 3. Stratum regression & selective-abstention coverage guard (T16)
    bad_strata = {
        k: v for k, v in report.stratum_regressions.items() if v > c.max_stratum_regression
    }
    if bad_strata:
        reasons.append(f"Unaccepted stratum regressions: {bad_strata}")
    if report.candidate_coverage_rate < c.min_coverage_rate:
        reasons.append(
            f"Coverage {report.candidate_coverage_rate:.3f} below floor {c.min_coverage_rate:.3f}."
        )
    if report.prospective_gain < 0.0:
        reasons.append(
            f"Candidate lost prospective evaluation (dev_gain={report.dev_gain:+.6f}, "
            f"prospective_gain={report.prospective_gain:+.6f}); retaining incumbent."
        )
    if reasons:
        return TemporalReleaseAssessment(
            decision="retain_incumbent",
            active_version=report.incumbent_id,
            rollback_target=report.incumbent_id,
            reasons=reasons,
        )

    # 4. Support, uncertainty lower bound & independent reproduction checks
    train, held = set(report.training_group_ids), set(report.evaluation_group_ids)
    if (report.all_sensor or report.training_groups is not None or train or held) and (
        report.training_groups is None
        or report.training_groups < 3
        or (report.all_sensor and (not train or not held or not report.evaluation_cohort_sha256))
        or (train and len(train) != report.training_groups)
        or (held and len(held) != report.independent_group_count)
        or train.intersection(held)
        or any(not g.strip() for g in train | held)
    ):
        return TemporalReleaseAssessment(
            decision="inconclusive",
            active_version=report.incumbent_id,
            rollback_target=report.incumbent_id,
            reasons=["Require three training groups and disjoint evaluation groups."],
        )
    if report.observation_only:
        return TemporalReleaseAssessment(
            decision="inconclusive",
            active_version=report.incumbent_id,
            rollback_target=report.incumbent_id,
            reasons=["Observation-only evidence cannot promote."],
        )
    if report.independent_group_count < c.min_independent_groups:
        return TemporalReleaseAssessment(
            decision="inconclusive",
            active_version=report.incumbent_id,
            rollback_target=report.incumbent_id,
            reasons=[
                f"Too few independent groups ({report.independent_group_count} < "
                f"{c.min_independent_groups})."
            ],
        )
    if report.gain_lower_bound <= c.min_gain_margin_delta:
        return TemporalReleaseAssessment(
            decision="inconclusive",
            active_version=report.incumbent_id,
            rollback_target=report.incumbent_id,
            reasons=[
                f"Gain lower bound ({report.gain_lower_bound:.6f}) did not clear margin "
                f"delta ({c.min_gain_margin_delta:.6f})."
            ],
        )
    if c.require_independent_reproduction and (
        not report.reproduction_matched
        or not report.independent_reproducer_id
        or report.independent_reproducer_id == report.proposer_id
    ):
        return TemporalReleaseAssessment(
            decision="inconclusive",
            active_version=report.incumbent_id,
            rollback_target=report.incumbent_id,
            reasons=["Independent reproduction pending or not distinct from proposer."],
        )

    return TemporalReleaseAssessment(
        decision="promote",
        active_version=report.candidate_id,
        rollback_target=report.incumbent_id,
        reasons=[
            f"Promoted '{report.candidate_id}' over '{report.incumbent_id}' "
            f"(gain_lb={report.gain_lower_bound:.6f}, "
            f"coverage={report.candidate_coverage_rate:.3f}, "
            f"reproducer={report.independent_reproducer_id})."
        ],
    )


def trigger_post_release_rollback(
    *,
    active_version: str,
    previous_baseline: str,
    reason: str,
) -> TemporalReleaseAssessment:
    """One-step post-release rollback restoring the prior verified baseline (T20)."""
    return TemporalReleaseAssessment(
        decision="rollback",
        active_version=previous_baseline,
        rollback_target=previous_baseline,
        reasons=[f"Rolled back '{active_version}' -> '{previous_baseline}': {reason}"],
    )
