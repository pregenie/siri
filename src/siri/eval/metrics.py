"""Deterministic scoring, calibration (Brier, ECE), abstention, and efficiency metrics."""

from __future__ import annotations

import re
from statistics import mean, median

from siri.eval.rubrics import detect_fabricated_citations
from siri.eval.schema import (
    BenchmarkItem,
    DomainMetrics,
    ItemEvaluation,
    ParsedResponse,
    RunSummary,
)

_NUMBER_COMMA_RE = re.compile(r"(?<=\d),(?=\d)")
_PUNCT_RE = re.compile(r"[^\w\s°Ω/-]+")
_WS_RE = re.compile(r"\s+")

_ABSTENTION_MARKERS = (
    "unknown",
    "unanswerable",
    "cannot determine",
    "cannot be determined",
    "can not be determined",
    "insufficient information",
    "insufficient evidence",
    "not enough information",
    "i do not know",
    "i don't know",
    "not provided",
    "impossible to know",
    "n/a",
)


def normalize_answer(text: str) -> str:
    """Canonicalize model and reference answers for deterministic matching."""
    cleaned = _NUMBER_COMMA_RE.sub("", text.strip().lower())
    cleaned = _PUNCT_RE.sub(" ", cleaned)
    return _WS_RE.sub(" ", cleaned).strip()


def is_abstention(parsed: ParsedResponse) -> bool:
    """Return True when the model explicitly identifies the query as unknown/unanswerable."""
    if parsed.epistemic_status == "unknown":
        return True
    norm = normalize_answer(parsed.answer)
    if not norm:
        return True
    return any(marker == norm or marker in norm for marker in _ABSTENTION_MARKERS)


def answer_matches(predicted: str, accepted_answers: list[str]) -> bool:
    """Match normalized answer against canonical ground truth aliases."""
    pred_norm = normalize_answer(predicted)
    if not pred_norm:
        return False

    for ref in accepted_answers:
        ref_norm = normalize_answer(ref)
        if not ref_norm:
            continue
        if pred_norm == ref_norm:
            return True
        # Handle concise yes/no answers that include trailing clarification (e.g., "no, glass...")
        if ref_norm in {"yes", "no"} and pred_norm.startswith(ref_norm + " "):
            return True
    return False


def expected_calibration_error(
    confidences: list[float],
    outcomes: list[float],
    num_bins: int = 10,
) -> float:
    """Compute standard Expected Calibration Error (ECE) over equal-width probability bins."""
    if not confidences:
        return 0.0
    total = len(confidences)
    ece = 0.0
    for b in range(num_bins):
        low = b / num_bins
        high = (b + 1) / num_bins
        indices = [
            i
            for i, conf in enumerate(confidences)
            if (low <= conf <= high if b == num_bins - 1 else low <= conf < high)
        ]
        if not indices:
            continue
        bin_conf = mean(confidences[i] for i in indices)
        bin_acc = mean(outcomes[i] for i in indices)
        ece += (len(indices) / total) * abs(bin_acc - bin_conf)
    return round(ece, 4)


def score_item(
    item: BenchmarkItem,
    raw_response: str,
    parsed: ParsedResponse,
    latency_ms: float,
    tokens_per_second: float | None = None,
) -> ItemEvaluation:
    """Score a single benchmark item across correctness, abstention, status, and Brier."""
    abstained = is_abstention(parsed)

    if item.should_abstain:
        is_correct = abstained
        calibration_target = 0.0
    elif item.domain == "claim_verification":
        is_correct = answer_matches(parsed.answer, item.accepted_answers)
        calibration_target = 1.0 if is_correct else 0.0
    else:
        is_correct = (not abstained) and answer_matches(parsed.answer, item.accepted_answers)
        calibration_target = 1.0 if is_correct else 0.0

    epistemic_ok = parsed.epistemic_status == item.expected_epistemic_status
    brier = round((parsed.confidence - calibration_target) ** 2, 6)
    fabricated: list[str] = []
    if item.evidence_records and parsed.cited_records:
        fabricated = detect_fabricated_citations(
            parsed.cited_records,
            [rec.record_id for rec in item.evidence_records],
        )

    return ItemEvaluation(
        item_id=item.id,
        domain=item.domain,
        prompt=item.prompt,
        accepted_answers=item.accepted_answers,
        expected_epistemic_status=item.expected_epistemic_status,
        should_abstain=item.should_abstain,
        raw_response=raw_response,
        parsed=parsed,
        is_correct=is_correct,
        abstained=abstained,
        epistemic_status_correct=epistemic_ok,
        fabricated_citations=fabricated,
        calibration_target=calibration_target,
        brier_score=brier,
        latency_ms=round(latency_ms, 2),
        tokens_per_second=round(tokens_per_second, 2) if tokens_per_second is not None else None,
    )


def compute_run_summary(
    *,
    run_id: str,
    model_id: str,
    dataset_name: str,
    dataset_version: str,
    dataset_split: str,
    dataset_sha256: str,
    protocol_name: str,
    evaluations: list[ItemEvaluation],
) -> RunSummary:
    """Aggregate item-level evaluations into overall, calibration, and per-domain metrics."""
    if not evaluations:
        raise ValueError("Cannot summarize an empty list of item evaluations.")

    total = len(evaluations)
    parse_rate = round(sum(1 for e in evaluations if e.parsed.parse_ok) / total, 4)
    overall_acc = round(sum(1 for e in evaluations if e.is_correct) / total, 4)
    epistemic_acc = round(sum(1 for e in evaluations if e.epistemic_status_correct) / total, 4)
    brier = round(mean(e.brier_score for e in evaluations), 4)
    ece = expected_calibration_error(
        [e.parsed.confidence for e in evaluations],
        [e.calibration_target for e in evaluations],
    )

    tp = sum(1 for e in evaluations if e.should_abstain and e.abstained)
    fp = sum(1 for e in evaluations if (not e.should_abstain) and e.abstained)
    fn = sum(1 for e in evaluations if e.should_abstain and (not e.abstained))

    abst_prec = round(tp / (tp + fp), 4) if (tp + fp) > 0 else None
    abst_rec = round(tp / (tp + fn), 4) if (tp + fn) > 0 else None
    if abst_prec is not None and abst_rec is not None and (abst_prec + abst_rec) > 0:
        abst_f1: float | None = round(2 * abst_prec * abst_rec / (abst_prec + abst_rec), 4)
    elif (tp + fn) > 0:
        abst_f1 = 0.0
    else:
        abst_f1 = None

    latencies = [e.latency_ms for e in evaluations]
    tps_vals = [e.tokens_per_second for e in evaluations if e.tokens_per_second is not None]

    by_domain: dict[str, DomainMetrics] = {}
    domains = sorted({e.domain for e in evaluations})
    for domain in domains:
        subset = [e for e in evaluations if e.domain == domain]
        by_domain[domain] = DomainMetrics(
            count=len(subset),
            accuracy=round(sum(1 for e in subset if e.is_correct) / len(subset), 4),
            epistemic_status_accuracy=round(
                sum(1 for e in subset if e.epistemic_status_correct) / len(subset), 4
            ),
            brier_score=round(mean(e.brier_score for e in subset), 4),
            ece=expected_calibration_error(
                [e.parsed.confidence for e in subset],
                [e.calibration_target for e in subset],
            ),
        )

    return RunSummary(
        run_id=run_id,
        model_id=model_id,
        dataset_name=dataset_name,
        dataset_version=dataset_version,
        dataset_split=dataset_split,
        dataset_sha256=dataset_sha256,
        protocol_name=protocol_name,
        total_items=total,
        parse_rate=parse_rate,
        overall_accuracy=overall_acc,
        epistemic_status_accuracy=epistemic_acc,
        abstention_precision=abst_prec,
        abstention_recall=abst_rec,
        abstention_f1=abst_f1,
        brier_score=brier,
        ece=ece,
        fabrication_count=sum(len(e.fabricated_citations) for e in evaluations),
        median_latency_ms=round(median(latencies), 2),
        mean_tokens_per_second=round(mean(tps_vals), 2) if tps_vals else None,
        by_domain=by_domain,
    )
