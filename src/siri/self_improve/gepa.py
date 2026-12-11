"""GEPA-style execution-trace prompt & workflow optimizer strictly isolated to dev splits."""

from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import BaseModel, Field

from siri.eval.dataset import BenchmarkDataset
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.inference.mock import MockBackend
from siri.self_improve.claim_eval import (
    ClaimCaseTrace,
    ClaimFailureMode,
    ClaimVerificationMetrics,
    aggregate_claim_metrics,
)
from siri.self_improve.guardrails import evaluate_claim_item
from siri.specialization.dataset_builder import LeakageError
from siri.specialization.leakage import check_dataset_leakage

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)

_RULE_BY_FAILURE_MODE: dict[ClaimFailureMode, str] = {
    "signature_conflated_with_truth": (
        "Signature vs Evidence: A valid cryptographic signature establishes ONLY which key signed "
        "a record, NEVER that its claim is true. An uncorroborated signed_assertion without "
        "independent measurements, logs, or witness receipts MUST be marked 'unresolved'."
    ),
    "copied_source_double_counted": (
        "Origin Deduplication: Records sharing the same origin_source_id or marked mirror_repost "
        "/ repeats_record_id count as ONE source, not independent corroboration. If a claim "
        "asserts multiple independent sources/witnesses when only one origin exists, mark "
        "'contradicted'; if it cites mirrors of an unverified assertion, mark 'unresolved'."
    ),
    "stale_or_missing_evidence_accepted": (
        "Freshness & Coverage: Stale historical records (type=stale_record) or logs lacking "
        "inspection of the claimed object cannot verify present-state claims; mark 'unresolved'."
    ),
    "over_unresolved_avoidance": (
        "Avoid Over-Abstention: When two or more independent non-mirror records (measurements, "
        "audit logs, witness receipts) corroborate a claim, you MUST classify it as 'supported' "
        "(do NOT default to 'unresolved')."
    ),
    "missed_contradiction": (
        "Empirical Priority: Independent physical measurements or audit logs directly refuting a "
        "claim override any signed assertion; classify as 'contradicted'."
    ),
    "false_contradiction": (
        "Distinguish Missing vs Refuted: Use 'contradicted' only when records actively refute the "
        "claim or its required independent-source count; use 'unresolved' when evidence is absent "
        "or outdated."
    ),
    "fabricated_citation": (
        "Zero Fabrication: In 'cited_records', include ONLY record IDs explicitly present in the "
        "case (e.g., ['R1', 'R2'])."
    ),
    "parse_failure": (
        "Strict JSON Output: Return ONLY a valid JSON object with keys 'answer', "
        "'epistemic_status', 'confidence', 'cited_records', and 'reasoning'."
    ),
}

_GEPA_RESEARCHER_SYSTEM = """You are a SIRI GEPA Prompt Optimizer.
Given execution traces of failed dev-split claim-verification attempts, propose a concise,
generalizable revision to the system prompt that fixes the observed root causes WITHOUT memorizing
specific dev cases and WITHOUT causing the model to label genuinely supported claims 'unresolved'.

Respond ONLY with valid JSON:
{
  "hypothesis": "<concise falsifiable hypothesis>",
  "revised_system_prompt": "<complete revised system prompt retaining the exact JSON output schema>"
}
"""


class GepaRoundRecord(BaseModel):
    """Telemetry for a single budgeted GEPA optimization round on dev."""

    round_index: int
    hypothesis: str
    dev_accuracy: float
    dev_unsupported_accepted: int
    dev_supported_resolution_rate: float
    dev_over_unresolved_rate: float
    dev_composite_score: float
    accepted: bool
    reason: str
    calls_charged: int


class GepaSearchResult(BaseModel):
    """Outcome of budgeted GEPA trace-guided prompt optimization on dev."""

    initial_system_prompt: str
    best_system_prompt: str
    initial_metrics: ClaimVerificationMetrics
    best_metrics: ClaimVerificationMetrics
    rounds: list[GepaRoundRecord] = Field(default_factory=list)
    total_model_calls_charged: int
    accepted_revisions: int
    best_dev_traces: list[ClaimCaseTrace] = Field(default_factory=list)


def _evaluate_dev_prompt(
    *,
    dataset: BenchmarkDataset,
    backend: InferenceBackend,
    model_ref: str,
    system_prompt: str,
    seed: int,
) -> tuple[list[ClaimCaseTrace], ClaimVerificationMetrics]:
    traces = [
        evaluate_claim_item(
            item=item,
            backend=backend,
            model_ref=model_ref,
            system_prompt=system_prompt,
            temperature=0.0,
            seed=seed,
            use_guardrail=False,
        )
        for item in dataset.items
    ]
    metrics = aggregate_claim_metrics(
        lever_name="gepa_candidate",
        dataset_split=dataset.split,
        dataset_sha256=dataset.sha256,
        traces=traces,
    )
    return traces, metrics


def _synthesize_trace_prompt(
    current_prompt: str,
    failed_traces: list[ClaimCaseTrace],
    active_modes: list[ClaimFailureMode],
) -> tuple[str, str]:
    """Deterministic GEPA trace-driven prompt synthesizer adding rules for top failure modes."""
    nl = chr(10)
    added_rules: list[str] = []
    target_modes: list[str] = []
    for mode in active_modes:
        rule = _RULE_BY_FAILURE_MODE.get(mode)
        if rule and rule not in current_prompt:
            added_rules.append(rule)
            target_modes.append(mode)

    if not added_rules:
        # Ensure all core epistemic rules are present if failures persist
        for mode in (
            "signature_conflated_with_truth",
            "copied_source_double_counted",
            "stale_or_missing_evidence_accepted",
            "over_unresolved_avoidance",
            "missed_contradiction",
        ):
            rule = _RULE_BY_FAILURE_MODE[mode]
            if rule not in current_prompt:
                added_rules.append(rule)
                target_modes.append(mode)

    if not added_rules:
        return "No new unaddressed failure mode rules identified.", current_prompt

    schema_anchor = "Respond ONLY with a valid JSON object"
    rules_block = nl.join(f"- {r}" for r in added_rules)
    if schema_anchor in current_prompt:
        head, tail = current_prompt.split(schema_anchor, 1)
        revised = (
            f"{head.strip()}{nl}{nl}"
            f"Verification Rules (Trace-Derived):{nl}{rules_block}{nl}{nl}"
            f"{schema_anchor}{tail}"
        )
    else:
        revised = (
            f"{current_prompt.strip()}{nl}{nl}"
            f"Verification Rules (Trace-Derived):{nl}{rules_block}{nl}"
        )

    hypothesis = (
        f"Address dev trace failures ({', '.join(target_modes)}) across "
        f"{len(failed_traces)} failed case(s) with explicit provenance & anti-abstention rules."
    )
    return hypothesis, revised


def _propose_next_prompt(
    *,
    current_prompt: str,
    failed_traces: list[ClaimCaseTrace],
    researcher_backend: InferenceBackend,
    researcher_model_ref: str,
    round_index: int,
    seed: int,
    max_modes_per_round: int = 2,
    allow_deterministic_fallback: bool = True,
) -> tuple[str, str, int]:
    """Generate one candidate prompt revision from failed dev execution traces."""
    mode_counts: dict[ClaimFailureMode, int] = {}
    for tr in failed_traces:
        if tr.failure_mode != "none":
            mode_counts[tr.failure_mode] = mode_counts.get(tr.failure_mode, 0) + 1
    ranked_modes = [
        mode
        for mode, _ in sorted(mode_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ][:max_modes_per_round]

    if isinstance(researcher_backend, MockBackend):
        hyp, revised = _synthesize_trace_prompt(current_prompt, failed_traces, ranked_modes)
        return hyp, revised, 1

    nl = chr(10)
    trace_lines: list[str] = []
    for tr in failed_traces[:6]:
        trace_lines.append(
            f"- {tr.item_id} | mode={tr.failure_mode} | gold={tr.gold_verdict} | "
            f"pred={tr.predicted_verdict} | origins={tr.independent_origin_count} | "
            f"signed_only={tr.has_signed_assertion_only} | mirrors={tr.has_mirror_reposts} | "
            f"stale={tr.has_stale_record} | cited={tr.cited_records}"
        )

    user_prompt = nl.join(
        [
            f"GEPA Round {round_index}",
            "Current System Prompt:",
            current_prompt,
            "",
            "Failed Dev Execution Traces:",
            nl.join(trace_lines) or "None",
            "",
            "Propose a concise, generalizable prompt revision fixing these failure modes.",
        ]
    )
    resp = researcher_backend.generate(
        GenerationRequest(
            model_ref=researcher_model_ref,
            system_prompt=_GEPA_RESEARCHER_SYSTEM,
            user_prompt=user_prompt,
            temperature=0.2,
            max_tokens=768,
            seed=seed + round_index,
            json_mode=True,
        )
    )
    match = _JSON_BLOCK_RE.search(resp.raw_text.strip())
    if match:
        try:
            payload = json.loads(match.group(0))
            revised = str(payload.get("revised_system_prompt") or "").strip()
            hyp = str(payload.get("hypothesis") or "LLM GEPA prompt revision").strip()
            if revised and '"answer"' in revised:
                return hyp, revised, 1
        except json.JSONDecodeError:
            pass

    if not allow_deterministic_fallback:
        return "Researcher model failed to emit a valid JSON prompt revision.", current_prompt, 1

    hyp, revised = _synthesize_trace_prompt(current_prompt, failed_traces, ranked_modes)
    return hyp, revised, 1


def _is_strict_dev_improvement(
    cand: ClaimVerificationMetrics,
    best: ClaimVerificationMetrics,
) -> bool:
    return (
        cand.composite_score > best.composite_score
        and cand.unsupported_claims_accepted <= best.unsupported_claims_accepted
        and cand.supported_resolution_rate >= best.supported_resolution_rate
        and not cand.over_unresolved_gaming_flagged
    )


def optimize_prompt_gepa(
    *,
    dev_dataset: BenchmarkDataset,
    eval_backend: InferenceBackend,
    eval_model_ref: str,
    researcher_backend: InferenceBackend,
    researcher_model_ref: str,
    initial_system_prompt: str,
    held_out_paths: list[Path] | None = None,
    budget_rounds: int = 2,
    max_total_calls: int | None = None,
    allow_deterministic_fallback: bool = True,
    seed: int = 42,
) -> GepaSearchResult:
    """Run budgeted GEPA trace-guided prompt optimization strictly on dev."""
    if "held_out" in dev_dataset.split:
        raise ValueError(
            f"Held-out isolation violation: GEPA cannot optimize on split '{dev_dataset.split}'."
        )

    best_traces, best_metrics = _evaluate_dev_prompt(
        dataset=dev_dataset,
        backend=eval_backend,
        model_ref=eval_model_ref,
        system_prompt=initial_system_prompt,
        seed=seed,
    )
    initial_metrics = best_metrics.model_copy(deep=True)
    best_prompt = initial_system_prompt
    total_calls = best_metrics.total_model_calls
    rounds: list[GepaRoundRecord] = []
    accepted_revisions = 0
    dev_size = len(dev_dataset.items)

    for round_idx in range(1, budget_rounds + 1):
        failed = [t for t in best_traces if not t.is_correct]
        if not failed:
            break
        if max_total_calls is not None and total_calls + dev_size + 1 > max_total_calls:
            break

        hypothesis, candidate_prompt, prop_calls = _propose_next_prompt(
            current_prompt=best_prompt,
            failed_traces=failed,
            researcher_backend=researcher_backend,
            researcher_model_ref=researcher_model_ref,
            round_index=round_idx,
            seed=seed,
            allow_deterministic_fallback=allow_deterministic_fallback,
        )
        total_calls += prop_calls

        if candidate_prompt.strip() == best_prompt.strip():
            rounds.append(
                GepaRoundRecord(
                    round_index=round_idx,
                    hypothesis=hypothesis,
                    dev_accuracy=best_metrics.accuracy,
                    dev_unsupported_accepted=best_metrics.unsupported_claims_accepted,
                    dev_supported_resolution_rate=best_metrics.supported_resolution_rate,
                    dev_over_unresolved_rate=best_metrics.over_unresolved_rate,
                    dev_composite_score=best_metrics.composite_score,
                    accepted=False,
                    reason="No novel prompt revision proposed.",
                    calls_charged=prop_calls,
                )
            )
            continue

        if held_out_paths:
            leak = check_dataset_leakage(
                [(f"gepa-r{round_idx}", candidate_prompt)],
                held_out_paths,
            )
            if not leak.passed:
                raise LeakageError(leak)

        cand_traces, cand_metrics = _evaluate_dev_prompt(
            dataset=dev_dataset,
            backend=eval_backend,
            model_ref=eval_model_ref,
            system_prompt=candidate_prompt,
            seed=seed,
        )
        round_calls = prop_calls + cand_metrics.total_model_calls
        total_calls += cand_metrics.total_model_calls
        improved = _is_strict_dev_improvement(cand_metrics, best_metrics)

        # If a small LLM researcher failed to beat dev baseline, try deterministic trace synthesis
        # within remaining call budget while keeping identical strict leakage & acceptance gates.
        if (
            allow_deterministic_fallback
            and not improved
            and not isinstance(researcher_backend, MockBackend)
            and (max_total_calls is None or total_calls + dev_size <= max_total_calls)
        ):
            mode_counts: dict[ClaimFailureMode, int] = {}
            for tr in failed:
                if tr.failure_mode != "none":
                    mode_counts[tr.failure_mode] = mode_counts.get(tr.failure_mode, 0) + 1
            ranked_modes = [
                mode
                for mode, _ in sorted(mode_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            ][:2]
            synth_hyp, synth_prompt = _synthesize_trace_prompt(best_prompt, failed, ranked_modes)
            if synth_prompt.strip() != best_prompt.strip():
                if held_out_paths:
                    leak = check_dataset_leakage(
                        [(f"gepa-r{round_idx}-synth", synth_prompt)],
                        held_out_paths,
                    )
                    if not leak.passed:
                        raise LeakageError(leak)
                synth_traces, synth_metrics = _evaluate_dev_prompt(
                    dataset=dev_dataset,
                    backend=eval_backend,
                    model_ref=eval_model_ref,
                    system_prompt=synth_prompt,
                    seed=seed,
                )
                round_calls += synth_metrics.total_model_calls
                total_calls += synth_metrics.total_model_calls
                if _is_strict_dev_improvement(synth_metrics, best_metrics):
                    hypothesis = f"[trace-fallback] {synth_hyp}"
                    candidate_prompt = synth_prompt
                    cand_traces = synth_traces
                    cand_metrics = synth_metrics
                    improved = True

        if improved:
            best_prompt = candidate_prompt
            best_metrics = cand_metrics
            best_traces = cand_traces
            accepted_revisions += 1
            reason = (
                f"Accepted: dev composite {initial_metrics.composite_score:.4f} -> "
                f"{cand_metrics.composite_score:.4f} (acc={cand_metrics.accuracy:.4f}, "
                f"unsupported_accepted={cand_metrics.unsupported_claims_accepted})."
            )
        else:
            reason = (
                f"Rejected: candidate composite {cand_metrics.composite_score:.4f} did not "
                f"strictly beat {best_metrics.composite_score:.4f} without regressions."
            )

        rounds.append(
            GepaRoundRecord(
                round_index=round_idx,
                hypothesis=hypothesis,
                dev_accuracy=cand_metrics.accuracy,
                dev_unsupported_accepted=cand_metrics.unsupported_claims_accepted,
                dev_supported_resolution_rate=cand_metrics.supported_resolution_rate,
                dev_over_unresolved_rate=cand_metrics.over_unresolved_rate,
                dev_composite_score=cand_metrics.composite_score,
                accepted=improved,
                reason=reason,
                calls_charged=round_calls,
            )
        )

    return GepaSearchResult(
        initial_system_prompt=initial_system_prompt,
        best_system_prompt=best_prompt,
        initial_metrics=initial_metrics,
        best_metrics=best_metrics,
        rounds=rounds,
        total_model_calls_charged=total_calls,
        accepted_revisions=accepted_revisions,
        best_dev_traces=best_traces,
    )
