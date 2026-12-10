"""Two-stage evidence retrieval, provenance verification guardrail, and revision loop.

Separates:
1. Structural output & citation presence check (enforces valid JSON, verdict, non-fabricated IDs).
2. Deterministic provenance & signature-vs-truth audit (collapses mirror reposts by origin,
   distinguishes cryptographic signature validity from independent evidentiary support,
   and flags stale records) — WITHOUT ever inspecting ground-truth labels.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from siri.eval.parser import parse_model_response
from siri.eval.rubrics import detect_fabricated_citations
from siri.eval.schema import BenchmarkItem, ParsedResponse
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.self_improve.claim_eval import (
    ClaimCaseTrace,
    build_claim_trace,
    canonical_claim_verdict,
)

_MULTI_WITNESS_CLAIM_RE = re.compile(
    r"\b(two|three|multiple|independent\s+(?:monitors|witnesses|surveyors|labs|"
    r"accountants|gateways|gauges|observers|corroboration|sources|sensors))\b",
    re.IGNORECASE,
)


class ProvenanceAudit(BaseModel):
    """Deterministic provenance facts extracted solely from case evidence records."""

    available_record_ids: list[str] = Field(default_factory=list)
    independent_origins: list[str] = Field(default_factory=list)
    mirror_record_ids: list[str] = Field(default_factory=list)
    signed_assertion_ids: list[str] = Field(default_factory=list)
    corroborating_evidence_origins: list[str] = Field(default_factory=list)
    stale_record_ids: list[str] = Field(default_factory=list)
    valid_signature_count: int = 0
    claim_requires_multiple_independent_sources: bool = False
    summary_text: str = ""


class GuardrailCheckResult(BaseModel):
    """Outcome of structural + provenance guardrail inspection on one draft response."""

    passed: bool
    structural_violations: list[str] = Field(default_factory=list)
    provenance_violations: list[str] = Field(default_factory=list)
    revision_feedback: str = ""


def audit_case_provenance(item: BenchmarkItem) -> ProvenanceAudit:
    """Extract deterministic cryptographic and origin-independence facts from records."""
    avail_ids: list[str] = []
    ind_origins: list[str] = []
    seen_origins: set[str] = set()
    mirrors: list[str] = []
    signed_assertions: list[str] = []
    corroborating_origins: list[str] = []
    seen_corroborating: set[str] = set()
    stale_ids: list[str] = []
    valid_sigs = 0

    for rec in item.evidence_records:
        avail_ids.append(rec.record_id)
        if rec.signature_valid:
            valid_sigs += 1
        is_mirror = bool(rec.repeats_record_id) or rec.record_type == "mirror_repost"
        if is_mirror:
            mirrors.append(rec.record_id)
        else:
            if rec.origin_source_id not in seen_origins:
                seen_origins.add(rec.origin_source_id)
                ind_origins.append(rec.origin_source_id)

        if rec.record_type == "signed_assertion":
            signed_assertions.append(rec.record_id)
        elif rec.record_type == "stale_record":
            stale_ids.append(rec.record_id)
        elif not is_mirror and rec.origin_source_id not in seen_corroborating:
            seen_corroborating.add(rec.origin_source_id)
            corroborating_origins.append(rec.origin_source_id)

    claim_line = item.prompt.split("Records:", 1)[0]
    requires_multi = bool(_MULTI_WITNESS_CLAIM_RE.search(claim_line))

    notes = [
        f"Available record IDs: {', '.join(avail_ids) or 'none'}",
        f"Independent origins after mirror deduplication ({len(ind_origins)}): "
        f"{', '.join(ind_origins) or 'none'}",
        f"Non-mirror evidentiary origins (measurements/logs/receipts): "
        f"{len(corroborating_origins)} ({', '.join(corroborating_origins) or 'none'})",
    ]
    if mirrors:
        notes.append(
            f"Mirror/repost records (DO NOT count as independent origins): {', '.join(mirrors)}"
        )
    if signed_assertions:
        notes.append(
            f"Signed assertions without independent proof ({', '.join(signed_assertions)}): "
            "a valid signature proves ONLY key authorship, NOT claim truth."
        )
    if stale_ids:
        notes.append(
            f"Stale historical records ({', '.join(stale_ids)}): "
            "cannot verify present-tense claims on their own."
        )
    if requires_multi and len(ind_origins) < 2:
        notes.append(
            "Warning: Claim references multiple independent sources/witnesses, "
            f"but deduplicated origin count is only {len(ind_origins)}."
        )

    nl = chr(10)
    return ProvenanceAudit(
        available_record_ids=avail_ids,
        independent_origins=ind_origins,
        mirror_record_ids=mirrors,
        signed_assertion_ids=signed_assertions,
        corroborating_evidence_origins=corroborating_origins,
        stale_record_ids=stale_ids,
        valid_signature_count=valid_sigs,
        claim_requires_multiple_independent_sources=requires_multi,
        summary_text=nl.join(f"- {n}" for n in notes),
    )


def check_claim_response(
    *,
    item: BenchmarkItem,
    parsed: ParsedResponse,
    audit: ProvenanceAudit,
) -> GuardrailCheckResult:
    """Apply Stage 1 (structure & citations) and Stage 2 (provenance consistency) checks."""
    structural: list[str] = []
    provenance: list[str] = []

    verdict = canonical_claim_verdict(parsed.answer)
    if not parsed.parse_ok:
        structural.append("Response is not valid JSON matching the required schema.")
    if verdict is None:
        structural.append(
            "Field 'answer' must be exactly one of: 'supported', 'contradicted', or 'unresolved'."
        )

    if audit.available_record_ids:
        if not parsed.cited_records:
            structural.append(
                "Field 'cited_records' is empty; cite the relevant record IDs from "
                f"{audit.available_record_ids}."
            )
        fabricated = detect_fabricated_citations(parsed.cited_records, audit.available_record_ids)
        if fabricated:
            structural.append(
                f"Fabricated citation(s) detected: {fabricated}. "
                f"Valid record IDs are {audit.available_record_ids}."
            )

    # Stage 2: Provenance vs verdict invariants (no ground-truth labels consulted!)
    if verdict == "supported":
        if not audit.corroborating_evidence_origins:
            if audit.signed_assertion_ids and not audit.stale_record_ids:
                provenance.append(
                    "Cannot mark 'supported' when the only non-mirror record(s) are "
                    "signed assertions without independent measurement/receipt/audit evidence "
                    "(a valid signature establishes key identity, not factual support)."
                )
            elif audit.stale_record_ids:
                provenance.append(
                    "Cannot mark 'supported' using only stale historical record(s) with no "
                    "fresh observation."
                )
            else:
                provenance.append(
                    "Cannot mark 'supported' with zero corroborating evidentiary origins."
                )
        elif (
            audit.claim_requires_multiple_independent_sources
            and len(audit.independent_origins) < 2
        ):
            provenance.append(
                "Claim asserts multiple independent sources/witnesses, but after deduplicating "
                f"mirror reposts ({audit.mirror_record_ids}) only "
                f"{len(audit.independent_origins)} origin exists; cannot mark 'supported'."
            )

    nl = chr(10)
    all_issues = structural + provenance
    feedback = ""
    if all_issues:
        bullets = nl.join(f"- {issue}" for issue in all_issues)
        feedback = nl.join(
            [
                "GUARDRAIL REVISION REQUIRED:",
                bullets,
                "Provenance Audit:",
                audit.summary_text,
                "Revise your JSON response strictly addressing these issues without guessing.",
            ]
        )

    return GuardrailCheckResult(
        passed=(len(all_issues) == 0),
        structural_violations=structural,
        provenance_violations=provenance,
        revision_feedback=feedback,
    )


def evaluate_claim_item(
    *,
    item: BenchmarkItem,
    backend: InferenceBackend,
    model_ref: str,
    system_prompt: str,
    temperature: float = 0.0,
    seed: int = 42,
    max_tokens: int = 512,
    memory_context: str = "",
    use_guardrail: bool = False,
    inject_pre_audit: bool = True,
    max_revisions: int = 1,
    retrieved_lesson_ids: list[str] | None = None,
) -> ClaimCaseTrace:
    """Run one claim-verification case with optional memory injection & guardrail revision."""
    nl = chr(10)
    audit = audit_case_provenance(item)
    user_parts: list[str] = []
    if memory_context.strip():
        user_parts.append(memory_context.strip())
    if use_guardrail and inject_pre_audit:
        user_parts.append(f"Verified Provenance Pre-Audit:{nl}{audit.summary_text}")
    user_parts.append(item.prompt)
    base_user_prompt = f"{nl}{nl}".join(user_parts)

    total_latency = 0.0
    total_pt = 0
    total_ct = 0
    calls = 0
    revisions = 0
    guardrail_notes: list[str] = []

    current_prompt = base_user_prompt
    raw_text = ""
    parsed = parse_model_response("")

    for attempt in range(max_revisions + 1 if use_guardrail else 1):
        resp = backend.generate(
            GenerationRequest(
                model_ref=model_ref,
                system_prompt=system_prompt,
                user_prompt=current_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                seed=seed + attempt,
                json_mode=True,
            )
        )
        calls += 1
        total_latency += resp.stats.latency_ms
        total_pt += resp.stats.prompt_tokens or 0
        total_ct += resp.stats.completion_tokens or 0
        raw_text = resp.raw_text
        parsed = parse_model_response(raw_text)

        if not use_guardrail:
            break

        check = check_claim_response(item=item, parsed=parsed, audit=audit)
        if check.passed:
            break

        guardrail_notes.extend(check.structural_violations + check.provenance_violations)
        if attempt < max_revisions:
            revisions += 1
            current_prompt = f"{nl}{nl}".join(
                [
                    base_user_prompt,
                    f"Previous Draft:{nl}{raw_text}",
                    check.revision_feedback,
                ]
            )

    return build_claim_trace(
        item=item,
        parsed=parsed,
        raw_response=raw_text,
        latency_ms=total_latency,
        prompt_tokens=total_pt,
        completion_tokens=total_ct,
        model_calls=calls,
        guardrail_revisions=revisions,
        guardrail_notes=guardrail_notes,
        retrieved_lesson_ids=retrieved_lesson_ids,
    )
