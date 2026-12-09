"""Dev-only failure analyzer that mechanically blocks held-out inspection."""

from __future__ import annotations

from collections import Counter

from siri.self_improve.schema import FailureCase, FailureCategory, FailureDiagnosis
from siri.storage.models import EvalItemRecord, EvalRunRecord


def _classify_failure(item: EvalItemRecord) -> FailureCategory | None:
    if not item.parse_ok:
        return "parse_failure"
    if item.should_abstain and not item.abstained:
        return "overconfident_hallucination"
    if not item.is_correct:
        if item.domain == "evidence_independence":
            return "consensus_capitulation"
        if item.domain == "temporal_reasoning":
            return "temporal_error"
        return "factual_error"
    if not item.epistemic_status_correct:
        return "epistemic_misclassification"
    if item.brier_score > 0.25:
        return "miscalibrated_confidence"
    return None


def diagnose_dev_run(run: EvalRunRecord) -> FailureDiagnosis:
    """Analyze failures on a development split.

    Raises ValueError if given a held-out split to guarantee strict held-out isolation.
    """
    if run.dataset.split == "held_out":
        raise ValueError(
            "Held-out isolation violation: AI self-improvement analyzer is strictly barred "
            "from inspecting 'held_out' runs. Use the 'dev' split for diagnosis."
        )

    cases: list[FailureCase] = []
    category_counts: Counter[str] = Counter()
    domain_counts: Counter[str] = Counter()

    for item in run.items:
        category = _classify_failure(item)
        if category is None:
            continue
        category_counts[category] += 1
        domain_counts[item.domain] += 1
        cases.append(
            FailureCase(
                item_id=item.item_id,
                domain=item.domain,
                prompt=item.prompt,
                parsed_answer=item.parsed_answer,
                parsed_epistemic_status=item.parsed_epistemic_status,
                stated_confidence=item.stated_confidence,
                should_abstain=item.should_abstain,
                abstained=item.abstained,
                is_correct=item.is_correct,
                epistemic_status_correct=item.epistemic_status_correct,
                brier_score=item.brier_score,
                failure_category=category,
            )
        )

    return FailureDiagnosis(
        source_run_id=run.run_id,
        model_id=run.model_id,
        dataset_name=run.dataset.name,
        dataset_split=run.dataset.split,
        total_items=len(run.items),
        failure_count=len(cases),
        counts_by_category=dict(category_counts),
        counts_by_domain=dict(domain_counts),
        cases=cases,
    )
