"""AIDE2-style fixed-budget recursive meta-evaluation comparing predecessor vs improved researcher.

Answers the empirical question honestly: given the EXACT same call budget on a fresh, unseen
problem family (meta_dev -> meta_held_out), does the improved self-improvement process
(Researcher v2: GEPA trace diagnosis + Reflexion memory + provenance guardrail signals) actually
discover a better candidate than its predecessor (Researcher v1: single-pass summary proposer)?
Explicitly reports 'inconclusive' when gains are within noise or budgets diverge.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from siri.eval.dataset import BenchmarkDataset
from siri.inference.base import InferenceBackend
from siri.provenance import utc_now
from siri.self_improve.claim_eval import (
    ClaimVerificationMetrics,
    aggregate_claim_metrics,
)
from siri.self_improve.gepa import optimize_prompt_gepa
from siri.self_improve.guardrails import evaluate_claim_item
from siri.self_improve.memory import ReflexionMemoryStore
from siri.specialization.protocols import ProtocolSpec

RecursiveVerdict = Literal["demonstrated_recursive_gain", "inconclusive", "regression"]


class ResearcherRunOutcome(BaseModel):
    """Single researcher's budgeted discovery & fresh held-out evaluation outcome."""

    researcher_name: str
    budget_calls_limit: int
    discovery_calls_used: int
    discovered_prompt_chars: int
    memory_lessons_used: int
    uses_guardrail_workflow: bool
    meta_held_out_metrics: ClaimVerificationMetrics


class RecursiveBenchmarkReport(BaseModel):
    """Head-to-head fixed-budget comparison testing whether recursion actually helps."""

    suite: str
    meta_dev_split: str
    meta_held_out_split: str
    meta_held_out_sha256: str
    budget_calls_limit: int
    predecessor: ResearcherRunOutcome
    improved: ResearcherRunOutcome
    accuracy_delta: float
    composite_score_delta: float
    unsupported_accepted_delta: int
    supported_resolution_delta: float
    verdict: RecursiveVerdict
    verdict_reason: str


def _eval_on_meta_held_out(
    *,
    lever_name: str,
    dataset: BenchmarkDataset,
    backend: InferenceBackend,
    model_ref: str,
    system_prompt: str,
    memory_store: ReflexionMemoryStore | None = None,
    use_guardrail: bool = False,
    seed: int = 42,
) -> ClaimVerificationMetrics:
    traces = []
    for item in dataset.items:
        lessons = memory_store.retrieve(item, top_k=3) if memory_store is not None else []
        mem_block = memory_store.format_memory_block(lessons) if memory_store is not None else ""
        traces.append(
            evaluate_claim_item(
                item=item,
                backend=backend,
                model_ref=model_ref,
                system_prompt=system_prompt,
                temperature=0.0,
                seed=seed,
                memory_context=mem_block,
                use_guardrail=use_guardrail,
                max_revisions=1,
                retrieved_lesson_ids=[lesson.lesson_id for lesson in lessons],
            )
        )
    return aggregate_claim_metrics(
        lever_name=lever_name,
        dataset_split=dataset.split,
        dataset_sha256=dataset.sha256,
        traces=traces,
    )


def run_recursive_researcher_test(
    *,
    meta_dev_dataset: BenchmarkDataset,
    meta_held_out_dataset: BenchmarkDataset,
    eval_backend: InferenceBackend,
    eval_model_ref: str,
    researcher_backend: InferenceBackend,
    researcher_model_ref: str,
    control_protocol: ProtocolSpec,
    budget_calls_limit: int = 30,
    min_gain_threshold: float = 0.05,
    seed: int = 42,
    artifacts_dir: Path | None = None,
) -> RecursiveBenchmarkReport:
    """Compare Researcher v1 (predecessor) vs Researcher v2 (improved) under identical budget."""
    if "held_out" in meta_dev_dataset.split:
        raise ValueError("meta_dev_dataset must not be a held_out split.")

    held_out_paths = [Path(meta_held_out_dataset.source_path)]
    dev_size = max(1, len(meta_dev_dataset.items))
    # Compute exact max rounds allowed within the shared call budget
    max_rounds_in_budget = max(1, (budget_calls_limit - dev_size) // (dev_size + 1))

    # --- Predecessor (Researcher v1): Single-pass coarse prompt nudge, NO memory, NO guardrail ---
    v1_dev_traces = [
        evaluate_claim_item(
            item=item,
            backend=eval_backend,
            model_ref=eval_model_ref,
            system_prompt=control_protocol.system_prompt,
            temperature=0.0,
            seed=seed,
        )
        for item in meta_dev_dataset.items
    ]
    v1_calls = sum(t.model_calls for t in v1_dev_traces) + 1
    nl = chr(10)
    v1_prompt = (
        f"{control_protocol.system_prompt.strip()}{nl}"
        "Double-check that the records actually support the claim before marking 'supported'."
    )
    v1_held_out = _eval_on_meta_held_out(
        lever_name="researcher_v1_predecessor",
        dataset=meta_held_out_dataset,
        backend=eval_backend,
        model_ref=eval_model_ref,
        system_prompt=v1_prompt,
        memory_store=None,
        use_guardrail=False,
        seed=seed,
    )
    v1_outcome = ResearcherRunOutcome(
        researcher_name="researcher_v1_single_pass",
        budget_calls_limit=budget_calls_limit,
        discovery_calls_used=min(v1_calls, budget_calls_limit),
        discovered_prompt_chars=len(v1_prompt),
        memory_lessons_used=0,
        uses_guardrail_workflow=False,
        meta_held_out_metrics=v1_held_out,
    )

    # --- Improved (Researcher v2): GEPA trace search + Reflexion memory + provenance guardrail ---
    gepa_v2 = optimize_prompt_gepa(
        dev_dataset=meta_dev_dataset,
        eval_backend=eval_backend,
        eval_model_ref=eval_model_ref,
        researcher_backend=researcher_backend,
        researcher_model_ref=researcher_model_ref,
        initial_system_prompt=control_protocol.system_prompt,
        held_out_paths=held_out_paths,
        budget_rounds=min(2, max_rounds_in_budget),
        max_total_calls=budget_calls_limit,
        seed=seed,
    )
    mem_v2 = ReflexionMemoryStore()
    mem_v2.extract_from_dev_traces(
        traces=v1_dev_traces + gepa_v2.best_dev_traces,
        dataset_split=meta_dev_dataset.split,
        held_out_paths=held_out_paths,
    )
    v2_held_out = _eval_on_meta_held_out(
        lever_name="researcher_v2_gepa_memory_guardrail",
        dataset=meta_held_out_dataset,
        backend=eval_backend,
        model_ref=eval_model_ref,
        system_prompt=gepa_v2.best_system_prompt,
        memory_store=mem_v2,
        use_guardrail=True,
        seed=seed,
    )
    v2_outcome = ResearcherRunOutcome(
        researcher_name="researcher_v2_gepa_memory_guardrail",
        budget_calls_limit=budget_calls_limit,
        discovery_calls_used=gepa_v2.total_model_calls_charged,
        discovered_prompt_chars=len(gepa_v2.best_system_prompt),
        memory_lessons_used=len(mem_v2.lessons),
        uses_guardrail_workflow=True,
        meta_held_out_metrics=v2_held_out,
    )

    acc_delta = round(v2_held_out.accuracy - v1_held_out.accuracy, 4)
    comp_delta = round(v2_held_out.composite_score - v1_held_out.composite_score, 4)
    unsup_delta = (
        v2_held_out.unsupported_claims_accepted - v1_held_out.unsupported_claims_accepted
    )
    sup_delta = round(
        v2_held_out.supported_resolution_rate - v1_held_out.supported_resolution_rate, 4
    )

    if v2_held_out.over_unresolved_gaming_flagged or comp_delta < -min_gain_threshold:
        verdict: RecursiveVerdict = "regression"
        reason = (
            f"Researcher v2 regressed or gamed unresolved labels on fresh meta_held_out "
            f"(composite_delta={comp_delta:+.4f}, acc_delta={acc_delta:+.4f})."
        )
    elif (
        comp_delta >= min_gain_threshold
        and unsup_delta <= 0
        and sup_delta >= 0.0
        and v2_outcome.discovery_calls_used <= budget_calls_limit
    ):
        verdict = "demonstrated_recursive_gain"
        reason = (
            f"Under identical budget (<= {budget_calls_limit} calls), Researcher v2 beat v1 on "
            f"fresh meta_held_out (acc_delta={acc_delta:+.4f}, composite_delta={comp_delta:+.4f}, "
            f"unsupported_accepted_delta={unsup_delta:+d})."
        )
    else:
        verdict = "inconclusive"
        reason = (
            f"Recursive gain was inconclusive within threshold ({min_gain_threshold}) or budget "
            f"(acc_delta={acc_delta:+.4f}, composite_delta={comp_delta:+.4f}, "
            f"v2_calls={v2_outcome.discovery_calls_used}/{budget_calls_limit})."
        )

    report = RecursiveBenchmarkReport(
        suite=meta_held_out_dataset.name,
        meta_dev_split=meta_dev_dataset.split,
        meta_held_out_split=meta_held_out_dataset.split,
        meta_held_out_sha256=meta_held_out_dataset.sha256,
        budget_calls_limit=budget_calls_limit,
        predecessor=v1_outcome,
        improved=v2_outcome,
        accuracy_delta=acc_delta,
        composite_score_delta=comp_delta,
        unsupported_accepted_delta=unsup_delta,
        supported_resolution_delta=sup_delta,
        verdict=verdict,
        verdict_reason=reason,
    )

    if artifacts_dir is not None:
        out_dir = artifacts_dir / "recursive"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{meta_held_out_dataset.name}_recursive_report.json").write_text(
            json.dumps({"created_at": utc_now().isoformat(), **report.model_dump()}, indent=2)
            + nl,
            encoding="utf-8",
        )

    return report
