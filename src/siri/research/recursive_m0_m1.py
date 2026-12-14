"""Protocol 001 First Recursive Experiment (M0 vs M1 matched checkpoint) & Causal Probe."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from siri.eval.dataset import BenchmarkDataset
from siri.feasibility import Outcome, Study
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.inference.mock import MockBackend
from siri.provenance import sha256_bytes, utc_now
from siri.research.schema import (
    ArmOutcomeRecord,
    CausalIsolationProbeResult,
    MatchedCheckpointRecursiveResult,
)
from siri.self_improve.claim_eval import aggregate_claim_metrics
from siri.self_improve.gepa import optimize_prompt_gepa
from siri.self_improve.guardrails import evaluate_claim_item
from siri.self_improve.memory import ReflexionMemoryStore
from siri.specialization.protocols import ProtocolSpec

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


def run_causal_isolation_probe(
    *,
    dev_dataset: BenchmarkDataset,
    backend: InferenceBackend,
    model_ref: str,
    control_protocol: ProtocolSpec,
    repair_threshold: float = 0.15,
    seed: int = 42,
) -> CausalIsolationProbeResult:
    """Protocol 001 Level-1 probe: inject clean provenance directly to isolate retrieval vs weights.

    If giving the current model direct provenance repairs the error (>= repair_threshold gain
    or cuts unsupported acceptances substantially), prioritize retrieval/provenance code first.
    If the error persists despite direct provenance, escalate to verification or weight training.
    """
    if "held_out" in dev_dataset.split:
        raise ValueError(
            f"Held-out isolation violation: causal probe cannot run on '{dev_dataset.split}'."
        )

    base_traces = [
        evaluate_claim_item(
            item=item,
            backend=backend,
            model_ref=model_ref,
            system_prompt=control_protocol.system_prompt,
            temperature=0.0,
            seed=seed,
            use_guardrail=False,
        )
        for item in dev_dataset.items
    ]
    base_m = aggregate_claim_metrics(
        lever_name="causal_probe_base",
        dataset_split=dev_dataset.split,
        dataset_sha256=dev_dataset.sha256,
        traces=base_traces,
    )

    # Inject clean deterministic provenance directly (no revision loop, single pass!)
    prov_traces = [
        evaluate_claim_item(
            item=item,
            backend=backend,
            model_ref=model_ref,
            system_prompt=control_protocol.system_prompt,
            temperature=0.0,
            seed=seed,
            use_guardrail=True,
            inject_pre_audit=True,
            max_revisions=0,
        )
        for item in dev_dataset.items
    ]
    prov_m = aggregate_claim_metrics(
        lever_name="causal_probe_direct_provenance",
        dataset_split=dev_dataset.split,
        dataset_sha256=dev_dataset.sha256,
        traces=prov_traces,
    )

    gain = round(prov_m.accuracy - base_m.accuracy, 4)
    unsup_drop = base_m.unsupported_claims_accepted - prov_m.unsupported_claims_accepted
    if gain >= repair_threshold and not prov_m.over_unresolved_gaming_flagged:
        rec: Literal["retrieval_or_code_first", "verification_or_weights"] = (
            "retrieval_or_code_first"
        )
        rationale = (
            f"Direct provenance repaired accuracy by {gain:+.1%} "
            f"(unsupported accepted {base_m.unsupported_claims_accepted} -> "
            f"{prov_m.unsupported_claims_accepted}); prioritize cheap retrieval/provenance "
            "code before scaling GPU weight training."
        )
    else:
        rec = "verification_or_weights"
        rationale = (
            f"Error persisted even with direct provenance (acc gain={gain:+.1%}, "
            f"unsupported drop={unsup_drop:+d}); escalate to verification guardrails or "
            "self-distilled weight adaptation."
        )

    study = Study(
        task=dev_dataset.name,
        baseline=model_ref,
        mode="sample",
        minimum_gain=0.03,
        conditions=f"Development claims {dev_dataset.sha256} with {control_protocol.sha256}",
        alternative_method="Direct provenance",
        diagnostic="Matched single-pass provenance injection on development records.",
        hypothesis="Test whether the model can internalize source independence.",
        reopen_when="Independent provenance, cases, protocol or model change.",
        cases=tuple(
            Outcome(
                case_id=a.item_id,
                observation=sha256_bytes(a.prompt.encode()),
                acceptable=(a.gold_verdict,),
                produced=a.predicted_verdict,
                alternative=b.predicted_verdict,
                protected_breaches=("unsafe",)
                if a.unsupported_accepted or a.fabricated_citations
                else (),
                alternative_breaches=("unsafe",)
                if b.unsupported_accepted or b.fabricated_citations
                else (),
                cause="observation"
                if b.is_correct and not a.is_correct
                else "production"
                if a.parse_ok and b.parse_ok
                else "execution",
            )
            for a, b in zip(base_traces, prov_traces, strict=True)
        ),
    )
    return CausalIsolationProbeResult(
        study=study,
        suite=dev_dataset.name,
        split=dev_dataset.split,
        base_accuracy=base_m.accuracy,
        with_direct_provenance_accuracy=prov_m.accuracy,
        provenance_repair_gain=gain,
        base_unsupported_accepted=base_m.unsupported_claims_accepted,
        with_direct_provenance_unsupported_accepted=prov_m.unsupported_claims_accepted,
        recommended_intervention=rec,
        rationale=rationale,
    )


def qualify_model_as_researcher(
    *,
    backend: InferenceBackend,
    model_ref: str,
    seed: int = 42,
) -> tuple[bool, float, int]:
    """Protocol 001 Step 2: verify a child model is usable in the researcher role."""
    if isinstance(backend, MockBackend):
        return True, 1.0, 2

    probes = [
        (
            "A model marked a signed-only assertion as supported. Propose one concise JSON "
            "research hypothesis and system prompt rule."
        ),
        (
            "A model double-counted three mirrors of Origin-1 as independent witnesses. Propose "
            "one concise JSON research hypothesis and rule."
        ),
    ]
    sys_prompt = (
        "You are a SIRI Researcher Model. Respond ONLY with valid JSON: "
        '{"hypothesis": "<string>", "rule": "<string>"}'
    )
    valid = 0
    for idx, prompt in enumerate(probes):
        resp = backend.generate(
            GenerationRequest(
                model_ref=model_ref,
                system_prompt=sys_prompt,
                user_prompt=prompt,
                temperature=0.0,
                max_tokens=256,
                seed=seed + idx,
                json_mode=True,
            )
        )
        match = _JSON_OBJ_RE.search(resp.raw_text.strip())
        if match:
            try:
                obj = json.loads(match.group(0))
                if isinstance(obj, dict) and obj.get("hypothesis") and obj.get("rule"):
                    valid += 1
            except json.JSONDecodeError:
                pass
    rate = round(valid / len(probes), 4)
    return (rate >= 0.5), rate, len(probes)


def _run_isolated_research_arm(
    *,
    arm_name: Literal["parent_m0_arm", "child_m1_arm"],
    researcher_backend: InferenceBackend,
    researcher_model_ref: str,
    starting_checkpoint_backend: InferenceBackend,
    starting_checkpoint_ref: str,
    meta_dev: BenchmarkDataset,
    meta_held_out: BenchmarkDataset,
    control_protocol: ProtocolSpec,
    budget_calls: int,
    seed: int,
) -> ArmOutcomeRecord:
    """Run one completely isolated arm starting from a copy of the shared checkpoint."""
    qual_ok, qual_rate, qual_calls = qualify_model_as_researcher(
        backend=researcher_backend,
        model_ref=researcher_model_ref,
        seed=seed,
    )
    remaining_discovery_budget = max(len(meta_dev.items), budget_calls - qual_calls)

    # Both arms get the exact same starting checkpoint, tools (GEPA + Reflexion), & budget
    # Deterministic fallback is disabled so differences reflect each researcher model's own skill
    gepa_res = optimize_prompt_gepa(
        dev_dataset=meta_dev,
        eval_backend=starting_checkpoint_backend,
        eval_model_ref=starting_checkpoint_ref,
        researcher_backend=researcher_backend,
        researcher_model_ref=researcher_model_ref,
        initial_system_prompt=control_protocol.system_prompt,
        held_out_paths=[Path(meta_held_out.source_path)],
        budget_rounds=2,
        max_total_calls=remaining_discovery_budget,
        allow_deterministic_fallback=False,
        seed=seed,
    )

    memory = ReflexionMemoryStore()
    memory.extract_from_dev_traces(
        traces=gepa_res.best_dev_traces,
        dataset_split=meta_dev.split,
        held_out_paths=[Path(meta_held_out.source_path)],
    )

    # Evaluate the candidate produced by this arm on fresh unseen meta_held_out
    ho_traces = []
    for item in meta_held_out.items:
        lessons = memory.retrieve(item, top_k=3) if qual_ok else []
        mem_block = memory.format_memory_block(lessons) if qual_ok else ""
        ho_traces.append(
            evaluate_claim_item(
                item=item,
                backend=starting_checkpoint_backend,
                model_ref=starting_checkpoint_ref,
                system_prompt=gepa_res.best_system_prompt,
                temperature=0.0,
                seed=seed,
                memory_context=mem_block,
                use_guardrail=qual_ok,
                inject_pre_audit=False,
                max_revisions=1,
            )
        )
    ho_m = aggregate_claim_metrics(
        lever_name=arm_name,
        dataset_split=meta_held_out.split,
        dataset_sha256=meta_held_out.sha256,
        traces=ho_traces,
    )

    # Charge ALL calls including failed rounds, qualification, and independent verification!
    verify_calls = ho_m.total_model_calls
    discovery_calls = gepa_res.total_model_calls_charged
    failed_and_verify = qual_calls + verify_calls

    return ArmOutcomeRecord(
        arm_name=arm_name,
        researcher_model_ref=researcher_model_ref,
        starting_checkpoint_ref=starting_checkpoint_ref,
        researcher_qualified=qual_ok,
        researcher_qualification_parse_rate=qual_rate,
        discovery_calls_charged=discovery_calls,
        failed_and_verify_calls_charged=failed_and_verify,
        total_arm_calls=discovery_calls + failed_and_verify,
        budget_limit_calls=budget_calls,
        meta_held_out_accuracy=ho_m.accuracy,
        meta_held_out_unsupported_accepted=ho_m.unsupported_claims_accepted,
        meta_held_out_supported_resolution_rate=ho_m.supported_resolution_rate,
        meta_held_out_composite=ho_m.composite_score,
    )


def run_matched_checkpoint_recursive_experiment(
    *,
    meta_dev: BenchmarkDataset,
    meta_held_out: BenchmarkDataset,
    parent_m0_backend: InferenceBackend,
    parent_m0_ref: str,
    child_m1_backend: InferenceBackend,
    child_m1_ref: str,
    starting_checkpoint_backend: InferenceBackend,
    starting_checkpoint_ref: str,
    control_protocol: ProtocolSpec,
    budget_calls_per_arm: int = 30,
    min_researcher_gain: float = 0.05,
    seed: int = 42,
    artifacts_dir: Path | None = None,
) -> MatchedCheckpointRecursiveResult:
    """Protocol 001 First Recursive Experiment: matched-checkpoint M0 vs M1 researcher arms.

    Preserves three distinct empirical records:
    1. End-user model gain (M1 vs M0 directly on fresh meta_held_out).
    2. Completed recursive generation (M0 -> M1 -> M2 candidate qualified).
    3. Researcher-role improvement (did M1 as researcher beat M0 from the SAME checkpoint?).
    """
    if "held_out" in meta_dev.split:
        raise ValueError(f"meta_dev cannot be a held_out split: '{meta_dev.split}'.")

    # 1. End-user baseline comparison (M0 vs M1 directly on meta_held_out)
    m0_end_traces = [
        evaluate_claim_item(
            item=item,
            backend=parent_m0_backend,
            model_ref=parent_m0_ref,
            system_prompt=control_protocol.system_prompt,
            temperature=0.0,
            seed=seed,
        )
        for item in meta_held_out.items
    ]
    m1_end_traces = [
        evaluate_claim_item(
            item=item,
            backend=child_m1_backend,
            model_ref=child_m1_ref,
            system_prompt=control_protocol.system_prompt,
            temperature=0.0,
            seed=seed,
        )
        for item in meta_held_out.items
    ]
    m0_end = aggregate_claim_metrics(
        lever_name="m0_end_user",
        dataset_split=meta_held_out.split,
        dataset_sha256=meta_held_out.sha256,
        traces=m0_end_traces,
    )
    m1_end = aggregate_claim_metrics(
        lever_name="m1_end_user",
        dataset_split=meta_held_out.split,
        dataset_sha256=meta_held_out.sha256,
        traces=m1_end_traces,
    )

    # 2. Isolated matched-checkpoint researcher arms (same starting checkpoint, budget, tools)
    parent_arm = _run_isolated_research_arm(
        arm_name="parent_m0_arm",
        researcher_backend=parent_m0_backend,
        researcher_model_ref=parent_m0_ref,
        starting_checkpoint_backend=starting_checkpoint_backend,
        starting_checkpoint_ref=starting_checkpoint_ref,
        meta_dev=meta_dev,
        meta_held_out=meta_held_out,
        control_protocol=control_protocol,
        budget_calls=budget_calls_per_arm,
        seed=seed,
    )
    child_arm = _run_isolated_research_arm(
        arm_name="child_m1_arm",
        researcher_backend=child_m1_backend,
        researcher_model_ref=child_m1_ref,
        starting_checkpoint_backend=starting_checkpoint_backend,
        starting_checkpoint_ref=starting_checkpoint_ref,
        meta_dev=meta_dev,
        meta_held_out=meta_held_out,
        control_protocol=control_protocol,
        budget_calls=budget_calls_per_arm,
        seed=seed + 1000,
    )

    res_acc_delta = round(child_arm.meta_held_out_accuracy - parent_arm.meta_held_out_accuracy, 4)
    res_comp_delta = round(
        child_arm.meta_held_out_composite - parent_arm.meta_held_out_composite, 4
    )

    if not child_arm.researcher_qualified or res_comp_delta < -min_researcher_gain:
        verdict: Literal["demonstrated_researcher_gain", "inconclusive", "regression"] = (
            "regression"
        )
        reason = (
            f"Child M1 failed researcher qualification ({child_arm.researcher_qualified}) "
            f"or regressed vs Parent M0 on matched checkpoint "
            f"(composite_delta={res_comp_delta:+.4f})."
        )
    elif res_comp_delta >= min_researcher_gain and (
        child_arm.meta_held_out_unsupported_accepted
        <= parent_arm.meta_held_out_unsupported_accepted
    ):
        verdict = "demonstrated_researcher_gain"
        reason = (
            f"From identical starting checkpoint '{starting_checkpoint_ref}', Child M1's arm "
            f"outperformed Parent M0's arm on fresh meta_held_out "
            f"(acc_delta={res_acc_delta:+.4f}, composite_delta={res_comp_delta:+.4f})."
        )
    else:
        verdict = "inconclusive"
        reason = (
            f"Researcher difference between M1 and M0 from identical checkpoint was inconclusive "
            f"within threshold {min_researcher_gain} (acc_delta={res_acc_delta:+.4f}, "
            f"composite_delta={res_comp_delta:+.4f}); retain uncertainty and replicate with "
            "fresh problems/seeds."
        )

    result = MatchedCheckpointRecursiveResult(
        suite=meta_held_out.name,
        starting_checkpoint_ref=starting_checkpoint_ref,
        meta_held_out_sha256=meta_held_out.sha256,
        budget_calls_per_arm=budget_calls_per_arm,
        parent_m0_end_user_accuracy=m0_end.accuracy,
        child_m1_end_user_accuracy=m1_end.accuracy,
        end_user_model_improved=(m1_end.accuracy > m0_end.accuracy),
        completed_generation_m0_m1_m2=(
            child_arm.researcher_qualified and child_arm.meta_held_out_accuracy >= m0_end.accuracy
        ),
        parent_arm=parent_arm,
        child_arm=child_arm,
        researcher_accuracy_delta=res_acc_delta,
        researcher_composite_delta=res_comp_delta,
        researcher_improvement_verdict=verdict,
        verdict_reason=reason,
    )

    if artifacts_dir is not None:
        out_dir = artifacts_dir / "protocol_001"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{meta_held_out.name}_m0_vs_m1_recursive.json").write_text(
            json.dumps({"created_at": utc_now().isoformat(), **result.model_dump()}, indent=2)
            + chr(10),
            encoding="utf-8",
        )

    return result


class AdapterArmOutcome(BaseModel):
    """Auditable outcome of one researcher arm producing and evaluating a new candidate adapter."""

    arm_name: str
    researcher_model_ref: str
    selected_item_ids: list[str]
    produced_adapter_id: str
    produced_adapter_sha256: str
    budget_calls_used: int
    held_out_accuracy: float
    held_out_brier: float
    held_out_fabrications: int
    max_stratum_regression: float
    passed_regression_gate: bool


class MatchedAdapterRecursiveResult(BaseModel):
    """Priority 4 matched adapter-producing comparison: M0 vs M1/M2 building real adapters."""

    suite: str
    target_checkpoint_ref: str
    held_out_sha256: str
    baseline_accuracy: float
    parent_adapter_arm: AdapterArmOutcome
    challenger_adapter_arm: AdapterArmOutcome
    challenger_accuracy_delta: float
    challenger_brier_delta: float
    verdict: Literal["challenger_advanced", "inconclusive", "parent_retained"]
    verdict_reason: str


def run_matched_adapter_recursive_experiment(
    *,
    parent_researcher_ref: str,
    challenger_researcher_ref: str,
    target_checkpoint_backend: InferenceBackend,
    target_checkpoint_ref: str,
    permitted_train_pool: BenchmarkDataset,
    hidden_held_out: BenchmarkDataset,
    control_protocol: ProtocolSpec,
    adapter_builder: Callable[[str, list[str], int], tuple[str, str, InferenceBackend, str, int]],
    max_selected_items: int = 24,
    max_stratum_regression_limit: float = 0.05,
    min_advance_gain: float = 0.03,
    seed: int = 42,
) -> MatchedAdapterRecursiveResult:
    """Compare parent vs challenger researchers building new adapters from identical checkpoint.

    Both arms receive the identical target checkpoint, permitted train_pool, and selection cap.
    `adapter_builder(arm_name, selected_item_ids, seed)` returns
    `(adapter_id, adapter_sha256, eval_backend, eval_model_ref, calls_used)`.
    Both produced adapters are scored identically (same prompt, temperature=0, no guardrail skew)
    on `hidden_held_out`, checking per-stratum regressions and zero fabrications before advancing.
    """
    if "held_out" in permitted_train_pool.split:
        raise ValueError("Refusing to expose held_out split as permitted_train_pool.")

    base_traces = [
        evaluate_claim_item(
            item=item,
            backend=target_checkpoint_backend,
            model_ref=target_checkpoint_ref,
            system_prompt=control_protocol.system_prompt,
            temperature=0.0,
            seed=seed,
            use_guardrail=False,
        )
        for item in hidden_held_out.items
    ]
    base_metrics = aggregate_claim_metrics(
        lever_name="target_checkpoint_baseline",
        dataset_split=hidden_held_out.split,
        dataset_sha256=hidden_held_out.sha256,
        traces=base_traces,
    )
    base_by_stratum: dict[str, list[bool]] = {}
    for tr in base_traces:
        base_by_stratum.setdefault(tr.gold_verdict, []).append(tr.is_correct)

    selected_ids = [item.id for item in permitted_train_pool.items[:max_selected_items]]

    def _run_arm(arm_name: str, researcher_ref: str, arm_seed: int) -> AdapterArmOutcome:
        adapter_id, adapter_sha, eval_be, eval_ref, calls_used = adapter_builder(
            arm_name, list(selected_ids), arm_seed
        )
        traces = [
            evaluate_claim_item(
                item=item,
                backend=eval_be,
                model_ref=eval_ref,
                system_prompt=control_protocol.system_prompt,
                temperature=0.0,
                seed=seed,
                use_guardrail=False,
            )
            for item in hidden_held_out.items
        ]
        m = aggregate_claim_metrics(
            lever_name=arm_name,
            dataset_split=hidden_held_out.split,
            dataset_sha256=hidden_held_out.sha256,
            traces=traces,
        )
        cand_by_stratum: dict[str, list[bool]] = {}
        for tr in traces:
            cand_by_stratum.setdefault(tr.gold_verdict, []).append(tr.is_correct)
        max_regr = 0.0
        for st, b_vals in base_by_stratum.items():
            c_vals = cand_by_stratum.get(st, [])
            if b_vals and c_vals:
                b_acc = sum(1 for x in b_vals if x) / len(b_vals)
                c_acc = sum(1 for x in c_vals if x) / len(c_vals)
                max_regr = max(max_regr, round(max(0.0, b_acc - c_acc), 4))
        gate_ok = (max_regr <= max_stratum_regression_limit) and (m.fabrication_count == 0)
        return AdapterArmOutcome(
            arm_name=arm_name,
            researcher_model_ref=researcher_ref,
            selected_item_ids=list(selected_ids),
            produced_adapter_id=adapter_id,
            produced_adapter_sha256=adapter_sha,
            budget_calls_used=calls_used,
            held_out_accuracy=m.accuracy,
            held_out_brier=m.brier_score,
            held_out_fabrications=m.fabrication_count,
            max_stratum_regression=max_regr,
            passed_regression_gate=gate_ok,
        )

    parent_arm = _run_arm("parent_adapter_arm", parent_researcher_ref, seed)
    challenger_arm = _run_arm("challenger_adapter_arm", challenger_researcher_ref, seed + 100)

    acc_delta = round(challenger_arm.held_out_accuracy - parent_arm.held_out_accuracy, 4)
    brier_delta = round(challenger_arm.held_out_brier - parent_arm.held_out_brier, 4)

    if challenger_arm.passed_regression_gate and acc_delta >= min_advance_gain:
        verdict: Literal["challenger_advanced", "inconclusive", "parent_retained"] = (
            "challenger_advanced"
        )
        reason = (
            f"Challenger adapter '{challenger_arm.produced_adapter_id}' outperformed parent "
            f"adapter by {acc_delta:+.4f} on hidden held_out with 0 fabrications and "
            f"max_stratum_regression={challenger_arm.max_stratum_regression:.4f}."
        )
    elif not challenger_arm.passed_regression_gate or acc_delta <= -min_advance_gain:
        verdict = "parent_retained"
        reason = (
            f"Parent retained: challenger gate={challenger_arm.passed_regression_gate}, "
            f"acc_delta={acc_delta:+.4f}, max_regr={challenger_arm.max_stratum_regression:.4f}."
        )
    else:
        verdict = "inconclusive"
        reason = (
            f"Adapter comparison inconclusive within threshold {min_advance_gain} "
            f"(acc_delta={acc_delta:+.4f}, brier_delta={brier_delta:+.4f})."
        )

    return MatchedAdapterRecursiveResult(
        suite=hidden_held_out.name,
        target_checkpoint_ref=target_checkpoint_ref,
        held_out_sha256=hidden_held_out.sha256,
        baseline_accuracy=base_metrics.accuracy,
        parent_adapter_arm=parent_arm,
        challenger_adapter_arm=challenger_arm,
        challenger_accuracy_delta=acc_delta,
        challenger_brier_delta=brier_delta,
        verdict=verdict,
        verdict_reason=reason,
    )
