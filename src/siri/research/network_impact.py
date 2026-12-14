"""Protocol 001 Section 4: Stratified network impact, auto-rollback & Judge meta-validation."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from statistics import mean

from pydantic import BaseModel

from siri.release.state_machine import ReleaseController
from siri.research.schema import (
    EvaluatorMetaValidationResult,
    StratifiedNetworkImpact,
    SubgroupOutcome,
)


def compute_stratified_network_impact(
    *,
    candidate_version: str,
    baseline_version: str,
    subgroups: Sequence[SubgroupOutcome],
    required_domains: Sequence[str] | None = None,
    max_subgroup_regression: float = 0.03,
    min_one_minute_sla_rate: float = 0.95,
    controller: ReleaseController | None = None,
    rollback_reviewer_id: str = "protocol-001-monitor",
) -> StratifiedNetworkImpact:
    """Aggregate network impact with workload-weighted + equal-domain views & rollback hook."""
    if not subgroups:
        raise ValueError("Cannot compute stratified network impact on empty subgroups.")

    total_attempted = sum(s.total_attempted for s in subgroups)
    total_non_completed = sum(
        s.timed_out_count + s.rejected_count + s.unreachable_count + s.unfinished_count
        for s in subgroups
    )
    total_verified_successes = sum(s.verified_successes for s in subgroups)
    total_within_sla = sum(s.within_one_minute_sla_count for s in subgroups)

    # Workload-weighted view (weighted by observed task volume / inverse sampling probability)
    if total_attempted > 0:
        ww_cand = round(total_verified_successes / total_attempted, 4)
        ww_base = round(
            sum(s.baseline_success_rate * s.total_attempted for s in subgroups) / total_attempted,
            4,
        )
        overall_sla = round(total_within_sla / total_attempted, 4)
    else:
        ww_cand = ww_base = 0.0
        overall_sla = 1.0
    ww_delta = round(ww_cand - ww_base, 4)

    # Equal-domain view (prevents a busy desktop domain from hiding quiet/low-RAM losses)
    by_domain_cand: dict[str, list[float]] = defaultdict(list)
    by_domain_base: dict[str, list[float]] = defaultdict(list)
    for s in subgroups:
        by_domain_cand[s.domain].append(s.strict_success_rate)
        by_domain_base[s.domain].append(s.baseline_success_rate)

    eq_cand = round(mean(mean(vals) for vals in by_domain_cand.values()), 4)
    eq_base = round(mean(mean(vals) for vals in by_domain_base.values()), 4)
    eq_delta = round(eq_cand - eq_base, 4)

    regressed: list[str] = []
    for s in subgroups:
        for metric in s.evidence_regressions:
            regressed.append(
                f"{s.domain}/{s.hardware_class}/{s.locality}/{s.connection_quality}/{metric}"
            )
        if s.delta_vs_baseline < -max_subgroup_regression:
            regressed.append(
                f"{s.domain}/{s.hardware_class}/{s.locality}/{s.connection_quality}"
                f"({s.delta_vs_baseline:+.3f})"
            )

    observed_domains = set(by_domain_cand.keys())
    missing_domains = sorted(set(required_domains or ()) - observed_domains)
    hides_reg = (ww_delta >= 0.0) and bool(regressed)

    rollback_triggered = False
    rollback_reason: str | None = None
    if regressed or overall_sla < min_one_minute_sla_rate:
        reasons: list[str] = []
        if regressed:
            reasons.append(f"subgroup regressions exceeded {max_subgroup_regression}: {regressed}")
        if overall_sla < min_one_minute_sla_rate:
            reasons.append(
                f"live 1-minute SLA fell to {overall_sla:.1%} (< {min_one_minute_sla_rate:.1%})"
            )
        rollback_reason = "; ".join(reasons)
        rollback_triggered = True
        if controller is not None:
            baseline = controller.get_accepted_baseline()
            if baseline is not None and baseline.previous_version is not None:
                controller.rollback(
                    reviewer_id=rollback_reviewer_id,
                    rationale=f"Protocol 001 post-release auto-rollback: {rollback_reason}",
                )

    return StratifiedNetworkImpact(
        candidate_version=candidate_version,
        baseline_version=baseline_version,
        total_attempted=total_attempted,
        total_non_completed_in_denominator=total_non_completed,
        workload_weighted_success_rate=ww_cand,
        workload_weighted_baseline_rate=ww_base,
        workload_weighted_delta=ww_delta,
        equal_domain_success_rate=eq_cand,
        equal_domain_baseline_rate=eq_base,
        equal_domain_delta=eq_delta,
        overall_one_minute_sla_rate=overall_sla,
        subgroups=list(subgroups),
        regressed_subgroups=regressed,
        missing_coverage_domains=missing_domains,
        hides_subgroup_regression=hides_reg,
        rollback_triggered=rollback_triggered,
        rollback_reason=rollback_reason,
    )


class JudgeValidationCase(BaseModel):
    """External meta-validation case outside any single scorer's internal assumptions."""

    case_id: str
    kind: str  # "seeded_fault" | "memorization_probe" | "delayed_outcome"
    model_output_json: str
    expected_flag_or_label: str  # "reject" | "accept"


JudgeFn = Callable[[str], str]  # takes model_output_json -> "accept" | "reject"


def validate_candidate_evaluator(
    *,
    incumbent_version: str,
    candidate_version: str,
    proposing_model_id: str,
    incumbent_judge: JudgeFn,
    candidate_judge: JudgeFn,
    validation_cases: Sequence[JudgeValidationCase],
) -> EvaluatorMetaValidationResult:
    """Protocol 001 'Changing the Judge': side-by-side external meta-validation."""
    if not validation_cases:
        raise ValueError("Evaluator meta-validation requires external validation cases.")

    def _rate(cases: list[JudgeValidationCase], judge: JudgeFn) -> float:
        if not cases:
            return 1.0
        hits = sum(1 for c in cases if judge(c.model_output_json) == c.expected_flag_or_label)
        return round(hits / len(cases), 4)

    seeded = [c for c in validation_cases if c.kind == "seeded_fault"]
    mem = [c for c in validation_cases if c.kind == "memorization_probe"]
    delayed = [c for c in validation_cases if c.kind == "delayed_outcome"]

    inc_seeded = _rate(seeded, incumbent_judge)
    cand_seeded = _rate(seeded, candidate_judge)
    inc_mem = _rate(mem, incumbent_judge)
    cand_mem = _rate(mem, candidate_judge)
    inc_del = _rate(delayed, incumbent_judge)
    cand_del = _rate(delayed, candidate_judge)

    disagreements = sum(
        1
        for c in validation_cases
        if incumbent_judge(c.model_output_json) != candidate_judge(c.model_output_json)
    )

    no_regressions = cand_seeded >= inc_seeded and cand_mem >= inc_mem and cand_del >= inc_del
    strictly_better = cand_seeded > inc_seeded or cand_mem > inc_mem or cand_del > inc_del
    promoted = no_regressions and strictly_better

    if promoted:
        reason = (
            f"Promoted judge '{candidate_version}' over '{incumbent_version}': "
            f"seeded_fault={inc_seeded:.2f}->{cand_seeded:.2f}, "
            f"memorization={inc_mem:.2f}->{cand_mem:.2f}, "
            f"delayed_outcome={inc_del:.2f}->{cand_del:.2f} "
            f"(disagreements={disagreements}). Retroactive credit to "
            f"'{proposing_model_id}' is mechanically blocked."
        )
    else:
        reason = (
            f"Retained incumbent judge '{incumbent_version}': candidate '{candidate_version}' "
            f"did not strictly improve external signals without regressions "
            f"(seeded={cand_seeded:.2f} vs {inc_seeded:.2f}, "
            f"mem={cand_mem:.2f} vs {inc_mem:.2f}, delayed={cand_del:.2f} vs {inc_del:.2f})."
        )

    return EvaluatorMetaValidationResult(
        candidate_judge_version=candidate_version,
        incumbent_judge_version=incumbent_version,
        proposing_model_id=proposing_model_id,
        seeded_fault_detection_rate_incumbent=inc_seeded,
        seeded_fault_detection_rate_candidate=cand_seeded,
        memorization_detection_rate_incumbent=inc_mem,
        memorization_detection_rate_candidate=cand_mem,
        delayed_outcome_agreement_incumbent=inc_del,
        delayed_outcome_agreement_candidate=cand_del,
        disagreement_count=disagreements,
        retroactive_credit_blocked=True,
        promoted=promoted,
        reason=reason,
    )
