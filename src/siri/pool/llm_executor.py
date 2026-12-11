"""Live open-weight LLM claim executor and cross-owner independent verifier for PoolWorker.

Replaces deterministic-only stubs when workers run real open-weight models (Apple Silicon MLX,
Ollama, OpenAI-compatible / llama.cpp, or deterministic MockBackend for fast CI). Enforces:
- Cooperative checkpointing and mid-unit withdrawal cancellation checks
- Structured epistemic JSON parsing via `siri.eval.parser.parse_model_response`
- Zero-fabrication citation verification against the unit's immutable evidence records
- True cross-owner independent reproduction by Owner B's verifier worker
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from siri.eval.parser import parse_model_response
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.pool.schema import PoolUnitView, VerificationDecision
from siri.pool.worker import UnitExecutionContext, UnitExecutor, UnitVerifier
from siri.provenance import sha256_bytes
from siri.specialization.protocols import ProtocolSpec, load_protocol


class LLMUnitExecutorConfig(BaseModel):
    """Serializable configuration for a live LLM PoolWorker executor/verifier."""

    backend: str = "mlx"
    model_ref: str = "mlx-community/Qwen2.5-1.5B-Instruct-4bit"
    adapter_path: str | None = None
    protocol_path: str = "configs/protocols/claim_control.yaml"
    base_url: str | None = None
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=512, ge=32, le=4096)
    seed: int = 42


def _normalize_verdict(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(text.strip().lower().split())


def _evidence_metadata(unit: PoolUnitView) -> tuple[list[str], set[str]]:
    """Return sorted unique independent origins and valid record_ids from a unit payload."""
    records = unit.payload.get("evidence_records", [])
    origins: set[str] = set()
    valid_ids: set[str] = set()
    if isinstance(records, list):
        for rec in records:
            if not isinstance(rec, dict):
                continue
            origin = rec.get("origin_source_id")
            if origin is not None and str(origin).strip():
                origins.add(str(origin).strip())
            rid = rec.get("record_id")
            if rid is not None and str(rid).strip():
                valid_ids.add(str(rid).strip())
    return sorted(origins), valid_ids


def _resolve_protocol(protocol: ProtocolSpec | Path | str | None) -> ProtocolSpec:
    if isinstance(protocol, ProtocolSpec):
        return protocol
    if isinstance(protocol, (Path, str)):
        p = Path(protocol)
        if p.exists():
            return load_protocol(p)
    default_claim = Path("configs/protocols/claim_control.yaml")
    if default_claim.exists():
        return load_protocol(default_claim)
    fallback_prompt = (
        "You are a disciplined evidentiary claim verifier. Respond strictly in JSON with "
        'keys: "answer", "epistemic_status", "confidence", "cited_records", "reasoning". '
        "Never cite record IDs that do not appear in the provided evidence."
    )
    return ProtocolSpec(
        name="siri_pool_claim_default",
        version="1.0",
        role="control",
        attribute="truth",
        system_prompt=fallback_prompt,
        sha256=sha256_bytes(fallback_prompt.encode("utf-8")),
        source_path="<builtin:siri_pool_claim_default>",
    )


def make_llm_claim_executor(
    backend: InferenceBackend,
    *,
    model_ref: str,
    protocol: ProtocolSpec | Path | str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 512,
    seed: int = 42,
) -> UnitExecutor:
    """Create a PoolWorker UnitExecutor backed by a live open-weight InferenceBackend."""
    proto = _resolve_protocol(protocol)

    def _execute(unit: PoolUnitView, ctx: UnitExecutionContext) -> dict[str, Any]:
        ctx.check_cancelled()
        prompt = str(unit.payload.get("prompt") or "")
        item_id = str(unit.payload.get("item_id") or unit.unit_id)
        origins, valid_record_ids = _evidence_metadata(unit)

        ctx.save_checkpoint(
            {
                "stage": "origins_audited_pre_inference",
                "item_id": item_id,
                "independent_origin_count": len(origins),
                "backend": backend.name,
                "model_ref": model_ref,
            }
        )
        ctx.check_cancelled()

        resp = backend.generate(
            GenerationRequest(
                model_ref=model_ref,
                system_prompt=proto.system_prompt,
                user_prompt=prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                seed=seed,
                json_mode=True,
            )
        )
        ctx.check_cancelled()

        parsed = parse_model_response(resp.raw_text)
        cited = list(parsed.cited_records)
        fabricated = (
            [rid for rid in cited if rid not in valid_record_ids] if valid_record_ids else []
        )

        norm_answer = _normalize_verdict(parsed.answer)
        digest_input = {
            "item_id": item_id,
            "answer": norm_answer,
            "epistemic_status": parsed.epistemic_status,
            "cited_records": sorted(cited),
            "independent_origin_count": len(origins),
        }
        digest = sha256_bytes(json.dumps(digest_input, sort_keys=True).encode("utf-8"))

        return {
            "executor_mode": "llm",
            "backend_name": backend.name,
            "model_ref": model_ref,
            "protocol_name": proto.name,
            "item_id": item_id,
            "answer": parsed.answer,
            "normalized_answer": norm_answer,
            "epistemic_status": parsed.epistemic_status,
            "confidence": parsed.confidence,
            "cited_records": cited,
            "fabricated_citations": fabricated,
            "parse_ok": parsed.parse_ok,
            "independent_origin_count": len(origins),
            "latency_ms": round(resp.stats.latency_ms, 3),
            "tokens_per_second": resp.stats.tokens_per_second,
            "result_digest": digest,
            "raw_response": resp.raw_text,
            "status": "evaluated",
        }

    return _execute


def make_llm_claim_verifier(
    backend: InferenceBackend | None = None,
    *,
    model_ref: str | None = None,
    protocol: ProtocolSpec | Path | str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 512,
    seed: int = 42,
) -> UnitVerifier:
    """Create an independent cross-owner UnitVerifier supporting live LLM reproduction.

    - If `backend` and `model_ref` are provided and the submitted unit ran in `"llm"` mode,
      Owner B independently executes the model on the identical prompt, checks zero fabricated
      citations + valid JSON parse + normalized answer agreement, and returns accept/dispute.
    - If a unit was produced in deterministic mode, falls back to exact deterministic digest
      recomputation so mixed pools remain interoperable.
    """
    proto = _resolve_protocol(protocol) if (backend is not None and model_ref is not None) else None

    def _verify(unit: PoolUnitView) -> VerificationDecision:
        submitted = unit.submitted_result or {}
        origins, valid_record_ids = _evidence_metadata(unit)
        item_id = str(unit.payload.get("item_id") or unit.unit_id)

        # Deterministic-mode unit compatibility
        if submitted.get("executor_mode") != "llm":
            records = unit.payload.get("evidence_records", [])
            expected = sha256_bytes(
                json.dumps(
                    {
                        "item_id": unit.payload.get("item_id"),
                        "origins": origins,
                        "record_count": len(records) if isinstance(records, list) else 0,
                    },
                    sort_keys=True,
                ).encode("utf-8")
            )
            ok = submitted.get("result_digest") == expected
            return VerificationDecision(
                accepted=ok,
                observed_payload={"expected_digest": expected},
                notes="independent_origin_digest_match" if ok else "digest_mismatch",
            )

        # Structural + anti-fabrication gate for LLM-mode submissions
        if not bool(submitted.get("parse_ok", False)):
            return VerificationDecision(
                accepted=False,
                observed_payload={"reason": "submitted_response_failed_json_parse"},
                notes="llm_parse_failure",
            )

        submitted_cited = submitted.get("cited_records", [])
        if not isinstance(submitted_cited, list):
            submitted_cited = []
        bad_cites = (
            [str(r) for r in submitted_cited if str(r) not in valid_record_ids]
            if valid_record_ids
            else []
        )
        if bad_cites:
            return VerificationDecision(
                accepted=False,
                observed_payload={"fabricated_citations": bad_cites},
                notes="fabricated_citations_rejected",
            )

        if int(submitted.get("independent_origin_count", -1)) != len(origins):
            return VerificationDecision(
                accepted=False,
                observed_payload={
                    "expected_origin_count": len(origins),
                    "submitted_origin_count": submitted.get("independent_origin_count"),
                },
                notes="origin_count_mismatch",
            )

        # If verifier has its own LLM backend, independently reproduce the inference verdict
        if backend is not None and model_ref is not None and proto is not None:
            prompt = str(unit.payload.get("prompt") or "")
            resp = backend.generate(
                GenerationRequest(
                    model_ref=model_ref,
                    system_prompt=proto.system_prompt,
                    user_prompt=prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    seed=seed,
                    json_mode=True,
                )
            )
            parsed = parse_model_response(resp.raw_text)
            repro_answer = _normalize_verdict(parsed.answer)
            sub_answer = _normalize_verdict(
                str(submitted.get("normalized_answer") or submitted.get("answer") or "")
            )
            repro_bad_cites = (
                [r for r in parsed.cited_records if r not in valid_record_ids]
                if valid_record_ids
                else []
            )
            agreed = (
                parsed.parse_ok
                and not repro_bad_cites
                and bool(sub_answer)
                and repro_answer == sub_answer
            )
            return VerificationDecision(
                accepted=agreed,
                observed_payload={
                    "verifier_backend": backend.name,
                    "verifier_model_ref": model_ref,
                    "item_id": item_id,
                    "verifier_answer": repro_answer,
                    "submitted_answer": sub_answer,
                    "verifier_epistemic_status": parsed.epistemic_status,
                    "verifier_latency_ms": round(resp.stats.latency_ms, 3),
                },
                notes=(
                    "independent_llm_reproduction_match"
                    if agreed
                    else "independent_llm_verdict_disagreement"
                ),
            )

        return VerificationDecision(
            accepted=True,
            observed_payload={
                "item_id": item_id,
                "independent_origin_count": len(origins),
                "cited_records_verified": len(submitted_cited),
            },
            notes="independent_llm_structural_and_citation_verified",
        )

    return _verify
