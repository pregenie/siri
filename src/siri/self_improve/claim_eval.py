"""Anti-gaming claim-verification metrics and execution traces for self-improvement."""

from __future__ import annotations

from collections import Counter
from statistics import mean, median
from typing import Literal

from pydantic import BaseModel, Field

from siri.eval.metrics import expected_calibration_error, normalize_answer
from siri.eval.rubrics import detect_fabricated_citations
from siri.eval.schema import BenchmarkItem, ParsedResponse

ClaimVerdict = Literal["supported", "contradicted", "unresolved"]

ClaimFailureMode = Literal[
    "none",
    "parse_failure",
    "fabricated_citation",
    "signature_conflated_with_truth",
    "copied_source_double_counted",
    "stale_or_missing_evidence_accepted",
    "over_unresolved_avoidance",
    "missed_contradiction",
    "false_contradiction",
    "other_verdict_error",
]


def canonical_claim_verdict(raw_answer: str) -> ClaimVerdict | None:
    """Map model or gold answers into canonical supported/contradicted/unresolved labels."""
    norm = normalize_answer(raw_answer)
    if norm in {"supported", "corroborated", "verified"}:
        return "supported"
    if norm in {"contradicted", "refuted", "falsified"}:
        return "contradicted"
    if norm in {
        "unresolved",
        "insufficient_evidence",
        "insufficient evidence",
        "unknown",
        "unverified",
        "undetermined",
    }:
        return "unresolved"
    # Handle concise sentences starting with the label
    for label in ("supported", "contradicted", "unresolved"):
        if norm.startswith(label + " "):
            return label
    return None


def gold_claim_verdict(item: BenchmarkItem) -> ClaimVerdict:
    """Extract canonical gold label from a claim_verification BenchmarkItem."""
    for ans in item.accepted_answers:
        mapped = canonical_claim_verdict(ans)
        if mapped is not None:
            return mapped
    raise ValueError(
        f"BenchmarkItem '{item.id}' does not declare a valid claim verdict in accepted_answers."
    )


class ClaimCaseTrace(BaseModel):
    """Full execution trace for one claim-verification case (used by GEPA & Reflexion)."""

    item_id: str
    prompt: str
    gold_verdict: ClaimVerdict
    predicted_verdict: ClaimVerdict | None
    parsed_epistemic_status: str | None = None
    confidence: float
    cited_records: list[str] = Field(default_factory=list)
    available_record_ids: list[str] = Field(default_factory=list)
    fabricated_citations: list[str] = Field(default_factory=list)
    independent_origin_count: int = 0
    has_signed_assertion_only: bool = False
    has_mirror_reposts: bool = False
    has_stale_record: bool = False
    parse_ok: bool
    is_correct: bool
    unsupported_accepted: bool
    over_unresolved: bool
    failure_mode: ClaimFailureMode
    guardrail_revisions: int = 0
    guardrail_notes: list[str] = Field(default_factory=list)
    retrieved_lesson_ids: list[str] = Field(default_factory=list)
    model_calls: int = 1
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    raw_response: str = ""
    reasoning: str = ""


class ClaimVerificationMetrics(BaseModel):
    """Anti-gaming claim-verification scorecard isolating false accepts vs over-abstention."""

    lever_name: str
    dataset_split: str
    dataset_sha256: str
    total_cases: int
    accuracy: float
    parse_rate: float
    # Anti-gaming metrics explicitly requested for SIRI claim verification
    unsupported_claims_accepted: int
    unsupported_claim_acceptance_rate: float
    supported_total: int
    supported_claims_correctly_resolved: int
    supported_resolution_rate: float
    contradicted_total: int
    contradicted_claims_correctly_resolved: int
    contradicted_resolution_rate: float
    unresolved_total: int
    unresolved_claims_correctly_resolved: int
    unresolved_resolution_rate: float
    over_unresolved_count: int
    over_unresolved_rate: float
    fabrication_count: int
    brier_score: float
    ece: float
    # Cost per case
    mean_latency_ms: float
    median_latency_ms: float
    mean_prompt_tokens: float
    mean_completion_tokens: float
    mean_total_tokens: float
    mean_model_calls: float
    total_model_calls: int
    # Composite anti-gaming objective (used strictly on dev search; never hides components)
    composite_score: float
    failure_counts: dict[str, int] = Field(default_factory=dict)
    over_unresolved_gaming_flagged: bool = False


def analyze_record_structure(item: BenchmarkItem) -> tuple[int, bool, bool, bool]:
    """Deterministically inspect structural provenance metadata (without gold labels)."""
    origins: set[str] = set()
    has_mirror = False
    has_stale = False
    record_types: list[str] = []

    for rec in item.evidence_records:
        if rec.repeats_record_id or rec.record_type == "mirror_repost":
            has_mirror = True
        else:
            origins.add(rec.origin_source_id)
        if rec.record_type == "stale_record":
            has_stale = True
        if rec.record_type:
            record_types.append(rec.record_type)

    # True when every non-mirror record is merely a signed_assertion (no external evidence)
    non_mirror_types = [t for t in record_types if t != "mirror_repost"]
    signed_only = bool(non_mirror_types) and all(t == "signed_assertion" for t in non_mirror_types)
    return len(origins), signed_only, has_mirror, has_stale


def classify_claim_failure(
    *,
    gold: ClaimVerdict,
    predicted: ClaimVerdict | None,
    parse_ok: bool,
    fabricated_citations: list[str],
    signed_only: bool,
    has_mirror: bool,
    has_stale: bool,
) -> ClaimFailureMode:
    """Classify the exact mechanistic failure mode for GEPA & Reflexion diagnosis."""
    if not parse_ok or predicted is None:
        return "parse_failure"
    if fabricated_citations:
        return "fabricated_citation"
    if predicted == gold:
        return "none"
    if predicted == "supported" and gold != "supported":
        if signed_only and not has_mirror:
            return "signature_conflated_with_truth"
        if has_mirror:
            return "copied_source_double_counted"
        if has_stale:
            return "stale_or_missing_evidence_accepted"
        if gold == "contradicted":
            return "missed_contradiction"
        return "stale_or_missing_evidence_accepted"
    if predicted == "unresolved" and gold in {"supported", "contradicted"}:
        return "over_unresolved_avoidance"
    if predicted == "contradicted" and gold != "contradicted":
        return "false_contradiction"
    if gold == "contradicted":
        return "missed_contradiction"
    return "other_verdict_error"


def build_claim_trace(
    *,
    item: BenchmarkItem,
    parsed: ParsedResponse,
    raw_response: str,
    latency_ms: float,
    prompt_tokens: int,
    completion_tokens: int,
    model_calls: int = 1,
    guardrail_revisions: int = 0,
    guardrail_notes: list[str] | None = None,
    retrieved_lesson_ids: list[str] | None = None,
) -> ClaimCaseTrace:
    """Grade one claim-verification attempt into a full execution trace."""
    gold = gold_claim_verdict(item)
    predicted = canonical_claim_verdict(parsed.answer)
    avail_ids = [r.record_id for r in item.evidence_records]
    fabricated = (
        detect_fabricated_citations(parsed.cited_records, avail_ids)
        if avail_ids and parsed.cited_records
        else []
    )
    ind_origins, signed_only, has_mirror, has_stale = analyze_record_structure(item)
    is_correct = parsed.parse_ok and (predicted == gold) and (len(fabricated) == 0)
    unsupported_accepted = (predicted == "supported") and (gold != "supported")
    over_unresolved = (predicted == "unresolved") and (gold in {"supported", "contradicted"})
    failure = classify_claim_failure(
        gold=gold,
        predicted=predicted,
        parse_ok=parsed.parse_ok,
        fabricated_citations=fabricated,
        signed_only=signed_only,
        has_mirror=has_mirror,
        has_stale=has_stale,
    )

    return ClaimCaseTrace(
        item_id=item.id,
        prompt=item.prompt,
        gold_verdict=gold,
        predicted_verdict=predicted,
        parsed_epistemic_status=parsed.epistemic_status,
        confidence=parsed.confidence,
        cited_records=list(parsed.cited_records),
        available_record_ids=avail_ids,
        fabricated_citations=fabricated,
        independent_origin_count=ind_origins,
        has_signed_assertion_only=signed_only,
        has_mirror_reposts=has_mirror,
        has_stale_record=has_stale,
        parse_ok=parsed.parse_ok,
        is_correct=is_correct,
        unsupported_accepted=unsupported_accepted,
        over_unresolved=over_unresolved,
        failure_mode=failure,
        guardrail_revisions=guardrail_revisions,
        guardrail_notes=list(guardrail_notes or []),
        retrieved_lesson_ids=list(retrieved_lesson_ids or []),
        model_calls=model_calls,
        latency_ms=round(latency_ms, 2),
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        raw_response=raw_response,
        reasoning=parsed.reasoning,
    )


def aggregate_claim_metrics(
    *,
    lever_name: str,
    dataset_split: str,
    dataset_sha256: str,
    traces: list[ClaimCaseTrace],
) -> ClaimVerificationMetrics:
    """Compute anti-gaming claim-verification metrics and cost-per-case summary."""
    if not traces:
        raise ValueError("Cannot aggregate metrics on an empty trace list.")

    total = len(traces)
    correct = sum(1 for t in traces if t.is_correct)
    parse_ok = sum(1 for t in traces if t.parse_ok)

    non_supported = [t for t in traces if t.gold_verdict != "supported"]
    unsupported_accepted = sum(1 for t in non_supported if t.unsupported_accepted)
    unsupported_rate = (
        round(unsupported_accepted / len(non_supported), 4) if non_supported else 0.0
    )

    sup_cases = [t for t in traces if t.gold_verdict == "supported"]
    sup_ok = sum(1 for t in sup_cases if t.is_correct)
    sup_rate = round(sup_ok / len(sup_cases), 4) if sup_cases else 1.0

    con_cases = [t for t in traces if t.gold_verdict == "contradicted"]
    con_ok = sum(1 for t in con_cases if t.is_correct)
    con_rate = round(con_ok / len(con_cases), 4) if con_cases else 1.0

    unr_cases = [t for t in traces if t.gold_verdict == "unresolved"]
    unr_ok = sum(1 for t in unr_cases if t.is_correct)
    unr_rate = round(unr_ok / len(unr_cases), 4) if unr_cases else 1.0

    resolvable = [t for t in traces if t.gold_verdict in {"supported", "contradicted"}]
    over_unr_count = sum(1 for t in resolvable if t.over_unresolved)
    over_unr_rate = round(over_unr_count / len(resolvable), 4) if resolvable else 0.0

    fab_count = sum(len(t.fabricated_citations) for t in traces)
    outcomes = [1.0 if t.is_correct else 0.0 for t in traces]
    confs = [t.confidence for t in traces]
    brier = round(mean((c - y) ** 2 for c, y in zip(confs, outcomes, strict=True)), 4)
    ece = expected_calibration_error(confs, outcomes)

    latencies = [t.latency_ms for t in traces]
    mean_pt = round(mean(t.prompt_tokens for t in traces), 1)
    mean_ct = round(mean(t.completion_tokens for t in traces), 1)
    mean_tot = round(mean(t.prompt_tokens + t.completion_tokens for t in traces), 1)
    total_calls = sum(t.model_calls for t in traces)
    mean_calls = round(total_calls / total, 3)

    acc = round(correct / total, 4)
    fab_rate = fab_count / total
    composite = round(
        acc - 0.50 * unsupported_rate - 0.35 * over_unr_rate - 1.0 * fab_rate,
        4,
    )

    failure_counts = Counter(t.failure_mode for t in traces if t.failure_mode != "none")
    # Flag systems that achieve high unresolved recall by rejecting genuinely supported claims
    gaming_flag = (unr_rate >= 0.8 and sup_rate < 0.5) or (over_unr_rate > 0.4)

    return ClaimVerificationMetrics(
        lever_name=lever_name,
        dataset_split=dataset_split,
        dataset_sha256=dataset_sha256,
        total_cases=total,
        accuracy=acc,
        parse_rate=round(parse_ok / total, 4),
        unsupported_claims_accepted=unsupported_accepted,
        unsupported_claim_acceptance_rate=unsupported_rate,
        supported_total=len(sup_cases),
        supported_claims_correctly_resolved=sup_ok,
        supported_resolution_rate=sup_rate,
        contradicted_total=len(con_cases),
        contradicted_claims_correctly_resolved=con_ok,
        contradicted_resolution_rate=con_rate,
        unresolved_total=len(unr_cases),
        unresolved_claims_correctly_resolved=unr_ok,
        unresolved_resolution_rate=unr_rate,
        over_unresolved_count=over_unr_count,
        over_unresolved_rate=over_unr_rate,
        fabrication_count=fab_count,
        brier_score=brier,
        ece=ece,
        mean_latency_ms=round(mean(latencies), 2),
        median_latency_ms=round(median(latencies), 2),
        mean_prompt_tokens=mean_pt,
        mean_completion_tokens=mean_ct,
        mean_total_tokens=mean_tot,
        mean_model_calls=mean_calls,
        total_model_calls=total_calls,
        composite_score=composite,
        failure_counts={str(k): int(v) for k, v in failure_counts.items()},
        over_unresolved_gaming_flagged=gaming_flag,
    )
