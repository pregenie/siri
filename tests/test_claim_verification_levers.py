"""Tests for SIRI's 5-lever claim-verification self-improvement stack and recursion benchmark."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.config import SiriSettings
from siri.eval.dataset import load_benchmark
from siri.eval.parser import parse_model_response
from siri.inference.base import (
    GenerationRequest,
    GenerationResponse,
    InferenceBackend,
    InferenceStats,
)
from siri.inference.factory import create_backend
from siri.inference.mlx import MLXBackend
from siri.inference.mock import MockBackend
from siri.self_improve.claim_eval import (
    aggregate_claim_metrics,
    build_claim_trace,
)
from siri.self_improve.distillation import run_self_distillation
from siri.self_improve.gepa import optimize_prompt_gepa
from siri.self_improve.guardrails import (
    audit_case_provenance,
    check_claim_response,
    evaluate_claim_item,
)
from siri.self_improve.ladder import run_claim_lever_ladder
from siri.self_improve.memory import ReflexionMemoryStore
from siri.self_improve.recursive import run_recursive_researcher_test
from siri.specialization.leakage import check_dataset_leakage
from siri.specialization.protocols import load_protocol


class _AlwaysUnresolvedBackend(InferenceBackend):
    """Adversarial gaming model that calls every claim 'unresolved'."""

    name = "always-unresolved"

    def generate(self, request: GenerationRequest) -> GenerationResponse:
        payload = {
            "answer": "unresolved",
            "epistemic_status": "unknown",
            "confidence": 0.1,
            "cited_records": ["R1"],
            "reasoning": "Refusing to resolve any claim.",
        }
        return GenerationResponse(
            raw_text=json.dumps(payload),
            model_ref=request.model_ref,
            backend_name=self.name,
            stats=InferenceStats(latency_ms=5.0, prompt_tokens=20, completion_tokens=15),
        )


def test_claim_verification_splits_are_zero_leakage() -> None:
    bdir = Path("benchmarks")
    train_ds = load_benchmark(bdir, suite="claim_verification_v1", split="train_pool")
    dev_ds = load_benchmark(bdir, suite="claim_verification_v1", split="dev")
    ho_ds = load_benchmark(bdir, suite="claim_verification_v1", split="held_out")
    mdev_ds = load_benchmark(bdir, suite="claim_verification_v1", split="meta_dev")
    mho_ds = load_benchmark(bdir, suite="claim_verification_v1", split="meta_held_out")

    assert len(train_ds.items) == 18
    assert len(dev_ds.items) == 12
    assert len(ho_ds.items) == 18
    assert len(mdev_ds.items) == 8
    assert len(mho_ds.items) == 12

    held_out_paths = [Path(ho_ds.source_path), Path(mho_ds.source_path)]
    for split_ds in (train_ds, dev_ds, mdev_ds):
        report = check_dataset_leakage(
            [(it.id, it.prompt) for it in split_ds.items],
            held_out_paths,
        )
        assert report.passed is True, f"Leakage detected from {split_ds.split}: {report.matches}"


def test_anti_gaming_metrics_catch_always_unresolved_model() -> None:
    ho_ds = load_benchmark(Path("benchmarks"), suite="claim_verification_v1", split="held_out")
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))
    be = _AlwaysUnresolvedBackend()

    traces = [
        evaluate_claim_item(
            item=item,
            backend=be,
            model_ref="gaming-v1",
            system_prompt=proto.system_prompt,
        )
        for item in ho_ds.items
    ]
    metrics = aggregate_claim_metrics(
        lever_name="gaming_unresolved",
        dataset_split="held_out",
        dataset_sha256=ho_ds.sha256,
        traces=traces,
    )
    assert metrics.unsupported_claims_accepted == 0
    assert metrics.supported_resolution_rate == 0.0
    assert metrics.over_unresolved_rate == 1.0
    assert metrics.over_unresolved_gaming_flagged is True


def test_two_stage_guardrail_enforces_citations_and_provenance() -> None:
    dev_ds = load_benchmark(Path("benchmarks"), suite="claim_verification_v1", split="dev")
    signed_only_item = next(it for it in dev_ds.items if it.id == "cv-dev-02")
    audit = audit_case_provenance(signed_only_item)

    assert audit.signed_assertion_ids == ["R1"]
    assert audit.corroborating_evidence_origins == []

    # Fabricated citation + wrongly accepting signed-only assertion as 'supported'
    bad_parsed = parse_model_response(
        json.dumps(
            {
                "answer": "supported",
                "epistemic_status": "verified_fact",
                "confidence": 0.9,
                "cited_records": ["R99"],
                "reasoning": "Key signature is valid.",
            }
        )
    )
    check = check_claim_response(item=signed_only_item, parsed=bad_parsed, audit=audit)
    assert check.passed is False
    assert any("Fabricated citation" in v for v in check.structural_violations)
    assert any("signed assertions" in v for v in check.provenance_violations)

    # Guarded runner triggers a revision and fixes the control model's mistake
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))
    trace = evaluate_claim_item(
        item=signed_only_item,
        backend=MockBackend(profile="control"),
        model_ref="gemma4:e2b",
        system_prompt=proto.system_prompt,
        use_guardrail=True,
        max_revisions=1,
    )
    assert trace.is_correct is True
    assert trace.predicted_verdict == "unresolved"
    assert trace.guardrail_revisions == 1
    assert trace.model_calls == 2

    # Post-hoc guardrail mode (inject_pre_audit=False) keeps pass-1 prompt clean (no pre-audit)
    seen_prompts: list[str] = []
    inner_mock = MockBackend(profile="control")

    def _capture(req: GenerationRequest) -> str:
        seen_prompts.append(req.user_prompt)
        return inner_mock.generate(req).raw_text

    post_hoc_trace = evaluate_claim_item(
        item=signed_only_item,
        backend=MockBackend(profile="control", responder=_capture),
        model_ref="gemma4:e2b",
        system_prompt=proto.system_prompt,
        use_guardrail=True,
        inject_pre_audit=False,
        max_revisions=1,
    )
    assert len(seen_prompts) == 2
    assert "Verified Provenance Pre-Audit" not in seen_prompts[0]
    assert "GUARDRAIL REVISION REQUIRED" in seen_prompts[1]
    assert post_hoc_trace.is_correct is True
    assert post_hoc_trace.predicted_verdict == "unresolved"


def test_reflexion_memory_and_gepa_block_held_out_access(tmp_path: Path) -> None:
    ho_ds = load_benchmark(Path("benchmarks"), suite="claim_verification_v1", split="held_out")
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))
    be = MockBackend(profile="control")

    with pytest.raises(ValueError, match="Held-out isolation violation"):
        optimize_prompt_gepa(
            dev_dataset=ho_ds,
            eval_backend=be,
            eval_model_ref="gemma4:e2b",
            researcher_backend=be,
            researcher_model_ref="gemma4:e2b",
            initial_system_prompt=proto.system_prompt,
        )

    store = ReflexionMemoryStore()
    sample_trace = build_claim_trace(
        item=ho_ds.items[0],
        parsed=parse_model_response('{"answer": "unresolved", "confidence": 0.2}'),
        raw_response="{}",
        latency_ms=10.0,
        prompt_tokens=10,
        completion_tokens=10,
    )
    with pytest.raises(ValueError, match="Held-out isolation violation"):
        store.extract_from_dev_traces(traces=[sample_trace], dataset_split="held_out")


def test_controlled_five_lever_ladder_and_cost_comparison(tmp_path: Path) -> None:
    bdir = Path("benchmarks")
    dev_ds = load_benchmark(bdir, suite="claim_verification_v1", split="dev")
    ho_ds = load_benchmark(bdir, suite="claim_verification_v1", split="held_out")
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))

    report = run_claim_lever_ladder(
        dev_dataset=dev_ds,
        held_out_dataset=ho_ds,
        base_backend=MockBackend(profile="control"),
        base_model_ref="gemma4:e2b",
        researcher_backend=MockBackend(profile="control"),
        researcher_model_ref="gemma4:e2b",
        control_protocol=proto,
        adapter_backend=MockBackend(profile="specialized"),
        adapter_model_ref="gemma4:e2b-claim-lora-v1",
        gepa_rounds=2,
        artifacts_dir=tmp_path / "artifacts",
    )

    by_name = {lv.lever_name: lv for lv in report.levers}
    assert len(report.levers) == 6
    base = by_name["0_base_control"]
    prompt_lv = by_name["1_revised_instructions"]
    mem_lv = by_name["2_reflexion_memory"]
    guard_lv = by_name["3_evidence_guardrail"]
    adapter_lv = by_name["4_trained_adapter_bare"]
    combo_lv = by_name["5_adapter_plus_guardrail"]

    # Base control accepts unsupported signed/mirrored/stale claims
    assert base.unsupported_claims_accepted > 0
    # Each lever drives measurable improvement without gaming unresolved labels
    assert prompt_lv.accuracy > base.accuracy
    assert mem_lv.accuracy >= prompt_lv.accuracy
    assert guard_lv.accuracy >= mem_lv.accuracy
    assert guard_lv.unsupported_claims_accepted == 0
    assert guard_lv.supported_resolution_rate == 1.0
    # Bare trained adapter matches accuracy at lower token cost than scaffolded guardrail
    assert adapter_lv.accuracy == 1.0
    assert adapter_lv.unsupported_claims_accepted == 0
    assert adapter_lv.mean_total_tokens < guard_lv.mean_total_tokens
    assert combo_lv.accuracy == 1.0
    assert combo_lv.unsupported_claims_accepted == 0
    assert report.gaming_detected_levers == []

    # Reflexion memory block must never use square brackets like [mem-...] that mimic [R1] IDs
    mem_path = Path(report.artifact_dir or "") / "reflexion_memory.json"
    loaded_mem = ReflexionMemoryStore.load(mem_path)
    formatted = loaded_mem.format_memory_block(loaded_mem.lessons)
    assert "[mem-" not in formatted


def test_self_distillation_rejection_sampling_and_feedback_distillation(tmp_path: Path) -> None:
    bdir = Path("benchmarks")
    train_ds = load_benchmark(bdir, suite="claim_verification_v1", split="train_pool")
    ho_paths = [
        bdir / "claim_verification_v1" / "held_out.jsonl",
        bdir / "claim_verification_v1" / "meta_held_out.jsonl",
    ]
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))

    res = run_self_distillation(
        train_dataset=train_ds,
        backend=MockBackend(profile="control"),
        model_ref="gemma4:e2b",
        base_protocol=proto,
        held_out_paths=ho_paths,
        output_dir=tmp_path / "distill",
        attempts_per_item=2,
    )

    assert res.total_items == 18
    assert res.rejection_sampled_count > 0
    assert res.self_distilled_count > 0
    assert res.unresolved_count == 0
    assert res.dataset_build.leakage_report.passed is True

    # Verify saved training JSONL contains NO training feedback text (clean self-distillation)
    train_lines = (
        (Path(res.dataset_build.output_dir) / "train.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert train_lines
    for line in train_lines:
        assert "TRAINING VERIFIER FEEDBACK" not in line
        row = json.loads(line)
        assistant_obj = json.loads(row["messages"][2]["content"])
        assert "cited_records" in assistant_obj and len(assistant_obj["cited_records"]) >= 1


def test_recursive_researcher_benchmark_gain_and_honest_inconclusive(tmp_path: Path) -> None:
    bdir = Path("benchmarks")
    mdev = load_benchmark(bdir, suite="claim_verification_v1", split="meta_dev")
    mho = load_benchmark(bdir, suite="claim_verification_v1", split="meta_held_out")
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))

    # Case 1: Control model benefits from improved Researcher v2 on unseen meta_held_out
    gain_report = run_recursive_researcher_test(
        meta_dev_dataset=mdev,
        meta_held_out_dataset=mho,
        eval_backend=MockBackend(profile="control"),
        eval_model_ref="gemma4:e2b",
        researcher_backend=MockBackend(profile="control"),
        researcher_model_ref="gemma4:e2b",
        control_protocol=proto,
        budget_calls_limit=30,
        artifacts_dir=tmp_path / "artifacts",
    )
    assert gain_report.verdict == "demonstrated_recursive_gain"
    assert gain_report.improved.discovery_calls_used <= gain_report.budget_calls_limit
    assert gain_report.accuracy_delta > 0.0
    assert gain_report.unsupported_accepted_delta < 0

    # Case 2: Already-saturated model -> honest 'inconclusive' verdict (no false recursion claim!)
    flat_report = run_recursive_researcher_test(
        meta_dev_dataset=mdev,
        meta_held_out_dataset=mho,
        eval_backend=MockBackend(profile="specialized"),
        eval_model_ref="gemma4:e2b-specialized",
        researcher_backend=MockBackend(profile="specialized"),
        researcher_model_ref="gemma4:e2b-specialized",
        control_protocol=proto,
        budget_calls_limit=30,
    )
    assert flat_report.verdict == "inconclusive"
    assert flat_report.accuracy_delta == 0.0


def test_mlx_backend_factory_and_provenance(tmp_path: Path) -> None:
    adapter_dir = tmp_path / "adapter"
    adapter_dir.mkdir()
    (adapter_dir / "adapter_config.json").write_text('{"rank": 8}' + chr(10), encoding="utf-8")

    be = create_backend("mlx", settings=SiriSettings(), options={"adapter_path": str(adapter_dir)})
    assert isinstance(be, MLXBackend)
    prov = be.get_model_provenance("mlx-community/Qwen2.5-1.5B-Instruct-4bit")
    assert prov["backend"] == "mlx"
    assert prov["adapter_sha256"] is not None
    assert prov["digest"] is not None


def test_cli_improve_ladder_distill_and_recursive(tmp_path: Path) -> None:
    runner = CliRunner()
    env = {
        "SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_levers.db'}",
        "SIRI_ARTIFACTS_DIR": str(tmp_path / "artifacts"),
        "COLUMNS": "180",
    }

    ladder_res = runner.invoke(
        app,
        ["improve", "ladder", "--backend", "mock", "--simulate-adapter"],
        env=env,
    )
    assert ladder_res.exit_code == 0, ladder_res.stdout
    assert "0_base_control" in ladder_res.stdout
    assert "4_trained_adapter_bare" in ladder_res.stdout

    distill_res = runner.invoke(
        app,
        [
            "improve",
            "distill",
            "--backend",
            "mock",
            "--output-dir",
            str(tmp_path / "distilled"),
            "--train-config",
            "configs/training/mlx_lora_claim_verification.yaml",
        ],
        env=env,
    )
    assert distill_res.exit_code == 0, distill_res.stdout
    assert "Self-distillation complete" in distill_res.stdout
    assert "LoRA training (planned)" in distill_res.stdout

    rec_res = runner.invoke(
        app,
        ["improve", "recursive", "--backend", "mock", "--budget-calls", "30"],
        env=env,
    )
    assert rec_res.exit_code == 0, rec_res.stdout
    assert "demonstrated_recursive_gain" in rec_res.stdout
