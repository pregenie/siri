"""Protocol 001 First Recursive Experiment (M0 vs M1 matched checkpoint) & Causal Probe."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Literal

from siri.eval.dataset import BenchmarkDataset
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.inference.mock import MockBackend
from siri.provenance import utc_now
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

    return CausalIsolationProbeResult(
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

    res_acc_delta = round(
        child_arm.meta_held_out_accuracy - parent_arm.meta_held_out_accuracy, 4
    )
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
            child_arm.researcher_qualified
            and child_arm.meta_held_out_accuracy >= m0_end.accuracy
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
