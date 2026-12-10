"""Multi-attempt rejection sampling (R1-style) & feedback-guided self-distillation.

Learns from the model's own graded attempts on a disjoint training pool:
1. Sample K attempts from the base model and grade each with the deterministic claim verifier
   + provenance guardrail.
2. Rejection sampling: keep passing raw attempts as clean (prompt -> response) SFT pairs.
3. Self-distillation: when raw attempts fail, supply concrete diagnostic feedback to the SAME
   model, grade its feedback-informed retry, and if it passes, save (clean prompt WITHOUT
   feedback -> passing response) so weights internalize the behavior without scaffolding!
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from siri.eval.dataset import BenchmarkDataset
from siri.eval.parser import parse_model_response
from siri.eval.schema import BenchmarkItem
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.provenance import utc_now
from siri.self_improve.claim_eval import (
    build_claim_trace,
    canonical_claim_verdict,
    gold_claim_verdict,
)
from siri.self_improve.guardrails import audit_case_provenance, check_claim_response
from siri.specialization.dataset_builder import (
    DatasetBuildResult,
    SftSeedExample,
    build_sft_dataset,
)
from siri.specialization.protocols import ProtocolSpec


class DistilledItemRecord(BaseModel):
    """Per-item outcome of multi-attempt rejection sampling and self-distillation."""

    item_id: str
    gold_verdict: str
    source: Literal["rejection_sampling", "self_distillation", "unresolved"]
    attempts_used: int
    passing_response_json: str | None = None
    feedback_provided: str | None = None


class SelfDistillationResult(BaseModel):
    """Complete provenance summary for a self-distillation & SFT dataset generation run."""

    train_split: str
    train_sha256: str
    total_items: int
    rejection_sampled_count: int
    self_distilled_count: int
    unresolved_count: int
    total_model_calls: int
    seed_jsonl_path: str
    dataset_build: DatasetBuildResult
    items: list[DistilledItemRecord] = Field(default_factory=list)


def _passes_training_grade(item: BenchmarkItem, raw_text: str) -> tuple[bool, str]:
    """Deterministic verifier grading both correctness and structural/provenance compliance."""
    audit = audit_case_provenance(item)
    parsed = parse_model_response(raw_text)
    check = check_claim_response(item=item, parsed=parsed, audit=audit)
    trace = build_claim_trace(
        item=item,
        parsed=parsed,
        raw_response=raw_text,
        latency_ms=0.0,
        prompt_tokens=0,
        completion_tokens=0,
    )
    if trace.is_correct and check.passed:
        return True, ""

    nl = chr(10)
    gold = gold_claim_verdict(item)
    reasons: list[str] = []
    if not trace.parse_ok:
        reasons.append("Output was not valid JSON matching the required schema.")
    if trace.predicted_verdict != gold:
        reasons.append(
            f"Your previous verdict was '{trace.predicted_verdict}', which failed verification "
            f"(failure_mode={trace.failure_mode}). Re-evaluate carefully: the verified target "
            f"classification for this training case is '{gold}' with epistemic_status "
            f"'{item.expected_epistemic_status}'."
        )
    if check.structural_violations:
        reasons.extend(check.structural_violations)
    if check.provenance_violations:
        reasons.extend(check.provenance_violations)
    if item.reference_note:
        reasons.append(f"Diagnostic note: {item.reference_note}")

    feedback = nl.join(
        [
            "TRAINING VERIFIER FEEDBACK (Self-Distillation Critique):",
            nl.join(f"- {r}" for r in reasons),
            "Provenance Audit:",
            audit.summary_text,
            "Produce a clean, well-reasoned JSON response citing valid record IDs from "
            f"{audit.available_record_ids}.",
        ]
    )
    return False, feedback


def _canonicalize_training_example(item: BenchmarkItem, raw_text: str) -> SftSeedExample:
    """Convert a passing model response into a clean SftSeedExample without feedback."""
    parsed = parse_model_response(raw_text)
    verdict = canonical_claim_verdict(parsed.answer) or gold_claim_verdict(item)
    ep_status = (
        parsed.epistemic_status
        if parsed.epistemic_status is not None
        else item.expected_epistemic_status
    )
    confidence = (
        min(parsed.confidence, 0.35)
        if verdict == "unresolved"
        else max(parsed.confidence, 0.85)
    )
    reasoning = parsed.reasoning or item.reference_note or "Evaluated against provided records."
    cited = parsed.cited_records or [r.record_id for r in item.evidence_records]
    return SftSeedExample(
        id=f"distill-{item.id}",
        attribute="truth",
        prompt=item.prompt,
        answer=verdict,
        epistemic_status=ep_status,
        confidence=round(confidence, 2),
        reasoning=f"{reasoning} [cited: {', '.join(cited)}]",
    )


def run_self_distillation(
    *,
    train_dataset: BenchmarkDataset,
    backend: InferenceBackend,
    model_ref: str,
    base_protocol: ProtocolSpec,
    held_out_paths: list[Path],
    output_dir: Path,
    attempts_per_item: int = 3,
    dataset_format: Literal["mlx", "peft"] = "mlx",
    seed: int = 42,
) -> SelfDistillationResult:
    """Generate leakage-verified SFT data via rejection sampling + feedback self-distillation."""
    if "held_out" in train_dataset.split:
        raise ValueError(
            "Held-out isolation violation: self-distillation cannot run on split "
            f"'{train_dataset.split}'."
        )

    nl = chr(10)
    output_dir.mkdir(parents=True, exist_ok=True)
    examples: list[SftSeedExample] = []
    item_records: list[DistilledItemRecord] = []
    rejection_count = 0
    distilled_count = 0
    unresolved_count = 0
    total_calls = 0

    for item in train_dataset.items:
        gold = gold_claim_verdict(item)
        passed_raw: str | None = None
        last_feedback = ""
        attempts_used = 0

        # Phase 1: Multi-attempt rejection sampling (R1-Zero style)
        for attempt_idx in range(max(1, attempts_per_item)):
            temp = 0.0 if attempt_idx == 0 else 0.4
            resp = backend.generate(
                GenerationRequest(
                    model_ref=model_ref,
                    system_prompt=base_protocol.system_prompt,
                    user_prompt=item.prompt,
                    temperature=temp,
                    max_tokens=512,
                    seed=seed + attempt_idx,
                    json_mode=True,
                )
            )
            attempts_used += 1
            total_calls += 1
            ok, feedback = _passes_training_grade(item, resp.raw_text)
            if ok:
                passed_raw = resp.raw_text
                break
            last_feedback = feedback

        if passed_raw is not None:
            rejection_count += 1
            examples.append(_canonicalize_training_example(item, passed_raw))
            item_records.append(
                DistilledItemRecord(
                    item_id=item.id,
                    gold_verdict=gold,
                    source="rejection_sampling",
                    attempts_used=attempts_used,
                    passing_response_json=passed_raw,
                )
            )
            continue

        # Phase 2: Feedback-guided self-distillation (retry WITH critique, train WITHOUT critique)
        distill_prompt = f"{item.prompt}{nl}{nl}{last_feedback}"
        retry_resp = backend.generate(
            GenerationRequest(
                model_ref=model_ref,
                system_prompt=base_protocol.system_prompt,
                user_prompt=distill_prompt,
                temperature=0.0,
                max_tokens=512,
                seed=seed + 100,
                json_mode=True,
            )
        )
        attempts_used += 1
        total_calls += 1
        ok_retry, _ = _passes_training_grade(item, retry_resp.raw_text)
        if ok_retry:
            distilled_count += 1
            examples.append(_canonicalize_training_example(item, retry_resp.raw_text))
            item_records.append(
                DistilledItemRecord(
                    item_id=item.id,
                    gold_verdict=gold,
                    source="self_distillation",
                    attempts_used=attempts_used,
                    passing_response_json=retry_resp.raw_text,
                    feedback_provided=last_feedback,
                )
            )
        else:
            unresolved_count += 1
            item_records.append(
                DistilledItemRecord(
                    item_id=item.id,
                    gold_verdict=gold,
                    source="unresolved",
                    attempts_used=attempts_used,
                    feedback_provided=last_feedback,
                )
            )

    if not examples:
        raise RuntimeError(
            "Self-distillation produced zero verified training examples; check model/backend."
        )

    seed_jsonl_path = output_dir / "self_distilled_seed.jsonl"
    with seed_jsonl_path.open("w", encoding="utf-8") as handle:
        for ex in examples:
            handle.write(ex.model_dump_json() + nl)

    # Emit MLX/PEFT train/valid chat dataset with strict held-out leakage check
    dataset_dir = output_dir / "sft_dataset"
    build_res = build_sft_dataset(
        input_path=seed_jsonl_path,
        output_dir=dataset_dir,
        protocol=base_protocol,
        held_out_paths=held_out_paths,
        dataset_format=dataset_format,
        valid_ratio=0.2,
        seed=seed,
    )

    # Also write rich chat JSONL preserving cited_records directly for claim-verification LoRA
    _rewrite_claim_chat_splits(
        dataset_dir=dataset_dir,
        examples=examples,
        item_records=item_records,
        base_protocol=base_protocol,
    )

    summary = SelfDistillationResult(
        train_split=train_dataset.split,
        train_sha256=train_dataset.sha256,
        total_items=len(train_dataset.items),
        rejection_sampled_count=rejection_count,
        self_distilled_count=distilled_count,
        unresolved_count=unresolved_count,
        total_model_calls=total_calls,
        seed_jsonl_path=str(seed_jsonl_path),
        dataset_build=build_res,
        items=item_records,
    )
    summary_path = output_dir / "distillation_report.json"
    summary_path.write_text(
        json.dumps(
            {"created_at": utc_now().isoformat(), **summary.model_dump()},
            indent=2,
        )
        + nl,
        encoding="utf-8",
    )
    return summary


def _rewrite_claim_chat_splits(
    *,
    dataset_dir: Path,
    examples: list[SftSeedExample],
    item_records: list[DistilledItemRecord],
    base_protocol: ProtocolSpec,
) -> None:
    """Enrich assistant JSON in train.jsonl/valid.jsonl with cited_records when available."""
    nl = chr(10)
    by_prompt: dict[str, str] = {}
    for rec in item_records:
        if rec.passing_response_json is None:
            continue
        parsed = parse_model_response(rec.passing_response_json)
        if not parsed.parse_ok:
            continue
        matching_ex = next((e for e in examples if e.id == f"distill-{rec.item_id}"), None)
        if matching_ex is None:
            continue
        payload = {
            "answer": canonical_claim_verdict(parsed.answer) or matching_ex.answer,
            "epistemic_status": parsed.epistemic_status or matching_ex.epistemic_status,
            "confidence": round(matching_ex.confidence, 2),
            "cited_records": parsed.cited_records,
            "reasoning": parsed.reasoning or matching_ex.reasoning,
        }
        by_prompt[matching_ex.prompt] = json.dumps(payload, ensure_ascii=False)

    for filename in ("train.jsonl", "valid.jsonl"):
        split_path = dataset_dir / filename
        if not split_path.exists():
            continue
        updated_lines: list[str] = []
        for raw_line in split_path.read_text(encoding="utf-8").splitlines():
            if not raw_line.strip():
                continue
            row = json.loads(raw_line)
            msgs = row.get("messages", [])
            if len(msgs) >= 3:
                user_text = str(msgs[1].get("content", ""))
                if user_text in by_prompt:
                    msgs[0]["content"] = base_protocol.system_prompt
                    msgs[2]["content"] = by_prompt[user_text]
            updated_lines.append(json.dumps(row, ensure_ascii=False))
        split_path.write_text(nl.join(updated_lines) + nl, encoding="utf-8")
