"""Controlled 5-lever ablation ladder isolating what actually drives improvement.

Runs the exact same fresh held-out cases through:
  0. Base control model (neutral schema prompt)
  1. + Revised instructions (GEPA execution-trace prompt learned strictly on dev)
  2. + Reflexion memory (leakage-checked lessons extracted from dev failures)
  3. + Evidence retrieval & verification guardrail (provenance audit + revision loop)
  4. + Trained adapter (optional: self-distilled LoRA weights evaluated BARE without scaffolding)

Reports unsupported claims accepted, supported claims correctly resolved, over-unresolved rate,
fabrications, calibration, and cost per case (tokens, calls, latency) with marginal deltas.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

from siri.eval.dataset import BenchmarkDataset
from siri.inference.base import InferenceBackend
from siri.provenance import utc_now
from siri.self_improve.claim_eval import (
    ClaimVerificationMetrics,
    aggregate_claim_metrics,
)
from siri.self_improve.gepa import GepaSearchResult, optimize_prompt_gepa
from siri.self_improve.guardrails import evaluate_claim_item
from siri.self_improve.memory import ReflexionMemoryStore
from siri.specialization.protocols import ProtocolSpec


class LeverDelta(BaseModel):
    """Marginal change contributed by adding a specific improvement lever."""

    lever_name: str
    compared_to: str
    accuracy_delta: float
    unsupported_accepted_delta: int
    supported_resolution_delta: float
    over_unresolved_rate_delta: float
    composite_score_delta: float
    mean_tokens_delta: float
    mean_calls_delta: float
    mean_latency_ms_delta: float


class LeverLadderReport(BaseModel):
    """Full reproducible report for the controlled SIRI lever ablation ladder."""

    suite: str
    dev_split: str
    held_out_split: str
    held_out_sha256: str
    base_model_ref: str
    adapter_model_ref: str | None = None
    gepa_accepted_revisions: int
    gepa_dev_calls_charged: int
    memory_lesson_count: int
    levers: list[ClaimVerificationMetrics] = Field(default_factory=list)
    marginal_deltas: list[LeverDelta] = Field(default_factory=list)
    winning_lever: str
    gaming_detected_levers: list[str] = Field(default_factory=list)
    artifact_dir: str | None = None


def _run_held_out_lever(
    *,
    lever_name: str,
    held_out: BenchmarkDataset,
    backend: InferenceBackend,
    model_ref: str,
    system_prompt: str,
    memory_store: ReflexionMemoryStore | None = None,
    use_guardrail: bool = False,
    inject_pre_audit: bool = True,
    max_revisions: int = 1,
    seed: int = 42,
) -> ClaimVerificationMetrics:
    traces = []
    for item in held_out.items:
        lessons = memory_store.retrieve(item, top_k=3) if memory_store is not None else []
        mem_block = memory_store.format_memory_block(lessons) if memory_store is not None else ""
        trace = evaluate_claim_item(
            item=item,
            backend=backend,
            model_ref=model_ref,
            system_prompt=system_prompt,
            temperature=0.0,
            seed=seed,
            memory_context=mem_block,
            use_guardrail=use_guardrail,
            inject_pre_audit=inject_pre_audit,
            max_revisions=max_revisions,
            retrieved_lesson_ids=[lesson.lesson_id for lesson in lessons],
        )
        traces.append(trace)

    return aggregate_claim_metrics(
        lever_name=lever_name,
        dataset_split=held_out.split,
        dataset_sha256=held_out.sha256,
        traces=traces,
    )


def _compute_delta(
    current: ClaimVerificationMetrics,
    previous: ClaimVerificationMetrics,
) -> LeverDelta:
    return LeverDelta(
        lever_name=current.lever_name,
        compared_to=previous.lever_name,
        accuracy_delta=round(current.accuracy - previous.accuracy, 4),
        unsupported_accepted_delta=(
            current.unsupported_claims_accepted - previous.unsupported_claims_accepted
        ),
        supported_resolution_delta=round(
            current.supported_resolution_rate - previous.supported_resolution_rate, 4
        ),
        over_unresolved_rate_delta=round(
            current.over_unresolved_rate - previous.over_unresolved_rate, 4
        ),
        composite_score_delta=round(current.composite_score - previous.composite_score, 4),
        mean_tokens_delta=round(current.mean_total_tokens - previous.mean_total_tokens, 1),
        mean_calls_delta=round(current.mean_model_calls - previous.mean_model_calls, 3),
        mean_latency_ms_delta=round(current.mean_latency_ms - previous.mean_latency_ms, 2),
    )


def run_claim_lever_ladder(
    *,
    dev_dataset: BenchmarkDataset,
    held_out_dataset: BenchmarkDataset,
    base_backend: InferenceBackend,
    base_model_ref: str,
    researcher_backend: InferenceBackend,
    researcher_model_ref: str,
    control_protocol: ProtocolSpec,
    adapter_backend: InferenceBackend | None = None,
    adapter_model_ref: str | None = None,
    gepa_rounds: int = 2,
    seed: int = 42,
    artifacts_dir: Path | None = None,
) -> LeverLadderReport:
    """Execute the controlled lever-by-lever ablation experiment on fresh held-out cases."""
    held_out_paths = [Path(held_out_dataset.source_path)]

    # Learn Lever 1 (GEPA prompt) strictly on dev
    gepa_result: GepaSearchResult = optimize_prompt_gepa(
        dev_dataset=dev_dataset,
        eval_backend=base_backend,
        eval_model_ref=base_model_ref,
        researcher_backend=researcher_backend,
        researcher_model_ref=researcher_model_ref,
        initial_system_prompt=control_protocol.system_prompt,
        held_out_paths=held_out_paths,
        budget_rounds=gepa_rounds,
        seed=seed,
    )

    # Learn Lever 2 (Reflexion memory) strictly from initial + residual dev traces
    initial_dev_traces = [
        evaluate_claim_item(
            item=item,
            backend=base_backend,
            model_ref=base_model_ref,
            system_prompt=control_protocol.system_prompt,
            temperature=0.0,
            seed=seed,
        )
        for item in dev_dataset.items
    ]
    memory_store = ReflexionMemoryStore()
    memory_store.extract_from_dev_traces(
        traces=initial_dev_traces + gepa_result.best_dev_traces,
        dataset_split=dev_dataset.split,
        held_out_paths=held_out_paths,
    )

    # Evaluate every lever on the IDENTICAL fresh held_out split
    lever0 = _run_held_out_lever(
        lever_name="0_base_control",
        held_out=held_out_dataset,
        backend=base_backend,
        model_ref=base_model_ref,
        system_prompt=control_protocol.system_prompt,
        seed=seed,
    )
    lever1 = _run_held_out_lever(
        lever_name="1_revised_instructions",
        held_out=held_out_dataset,
        backend=base_backend,
        model_ref=base_model_ref,
        system_prompt=gepa_result.best_system_prompt,
        seed=seed,
    )
    lever2 = _run_held_out_lever(
        lever_name="2_reflexion_memory",
        held_out=held_out_dataset,
        backend=base_backend,
        model_ref=base_model_ref,
        system_prompt=gepa_result.best_system_prompt,
        memory_store=memory_store,
        seed=seed,
    )
    lever3 = _run_held_out_lever(
        lever_name="3_evidence_guardrail",
        held_out=held_out_dataset,
        backend=base_backend,
        model_ref=base_model_ref,
        system_prompt=gepa_result.best_system_prompt,
        memory_store=memory_store,
        use_guardrail=True,
        max_revisions=1,
        seed=seed,
    )

    levers = [lever0, lever1, lever2, lever3]
    deltas = [
        _compute_delta(lever1, lever0),
        _compute_delta(lever2, lever1),
        _compute_delta(lever3, lever2),
    ]

    if adapter_backend is not None and adapter_model_ref is not None:
        # Evaluate the trained LoRA adapter BARE (neutral control prompt, no guardrail)
        # to measure genuine weight internalization and lower cost per case!
        lever4 = _run_held_out_lever(
            lever_name="4_trained_adapter_bare",
            held_out=held_out_dataset,
            backend=adapter_backend,
            model_ref=adapter_model_ref,
            system_prompt=control_protocol.system_prompt,
            memory_store=None,
            use_guardrail=False,
            seed=seed,
        )
        # Evaluate the trained LoRA adapter + post-hoc provenance guardrail combined
        # (inject_pre_audit=False preserves the exact clean prompt distribution on pass 1,
        # triggering targeted revision ONLY when a structural or provenance violation occurs)
        lever5 = _run_held_out_lever(
            lever_name="5_adapter_plus_guardrail",
            held_out=held_out_dataset,
            backend=adapter_backend,
            model_ref=adapter_model_ref,
            system_prompt=control_protocol.system_prompt,
            memory_store=None,
            use_guardrail=True,
            inject_pre_audit=False,
            max_revisions=1,
            seed=seed,
        )
        levers.extend([lever4, lever5])
        deltas.append(_compute_delta(lever4, lever0))
        deltas.append(_compute_delta(lever5, lever4))

    non_gaming = [lv for lv in levers if not lv.over_unresolved_gaming_flagged]
    pool = non_gaming if non_gaming else levers
    winner = max(
        pool,
        key=lambda lv: (
            lv.composite_score,
            lv.accuracy,
            -lv.unsupported_claims_accepted,
            -lv.mean_total_tokens,
        ),
    )

    artifact_dir_str: str | None = None
    if artifacts_dir is not None:
        nl = chr(10)
        run_dir = artifacts_dir / "ladder" / f"{held_out_dataset.name}_{seed}"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "gepa_best_prompt.txt").write_text(
            gepa_result.best_system_prompt + nl, encoding="utf-8"
        )
        memory_store.save(run_dir / "reflexion_memory.json")
        artifact_dir_str = str(run_dir)

    report = LeverLadderReport(
        suite=held_out_dataset.name,
        dev_split=dev_dataset.split,
        held_out_split=held_out_dataset.split,
        held_out_sha256=held_out_dataset.sha256,
        base_model_ref=base_model_ref,
        adapter_model_ref=adapter_model_ref,
        gepa_accepted_revisions=gepa_result.accepted_revisions,
        gepa_dev_calls_charged=gepa_result.total_model_calls_charged,
        memory_lesson_count=len(memory_store.lessons),
        levers=levers,
        marginal_deltas=deltas,
        winning_lever=winner.lever_name,
        gaming_detected_levers=[
            lv.lever_name for lv in levers if lv.over_unresolved_gaming_flagged
        ],
        artifact_dir=artifact_dir_str,
    )

    if artifacts_dir is not None and artifact_dir_str is not None:
        (Path(artifact_dir_str) / "ladder_report.json").write_text(
            json.dumps({"created_at": utc_now().isoformat(), **report.model_dump()}, indent=2)
            + chr(10),
            encoding="utf-8",
        )

    return report
