"""Tests for multi-suite cross-generalization benchmarking across 4 unseen held-out suites."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from siri.cli import app
from siri.eval.multi_suite import run_cross_suite_benchmark
from siri.inference.mock import MockBackend


def test_cross_suite_benchmark_evaluates_all_four_suites_and_writes_reports(
    tmp_path: Path,
) -> None:
    report = run_cross_suite_benchmark(
        model_family="mock-family",
        control_backend=MockBackend(profile="control"),
        control_ref="mock-control",
        candidate_backend=MockBackend(profile="specialized"),
        candidate_ref="mock-specialized",
        max_items_per_suite=6,
        artifacts_dir=tmp_path / "artifacts",
    )
    assert report.suites_evaluated == [
        "claim_verification_v1",
        "truth_v1",
        "trust_v1",
        "truth_evidence_pilot_100",
    ]
    assert len(report.comparisons) == 4
    assert report.candidate_equal_suite_accuracy is not None
    assert report.equal_suite_accuracy_delta is not None
    assert report.equal_suite_accuracy_delta > 0.0
    assert report.regressed_suites == []
    assert report.artifact_dir is not None
    assert (Path(report.artifact_dir) / "cross_suite_report.json").exists()
    assert (Path(report.artifact_dir) / "cross_suite_report.md").exists()


def test_cli_eval_cross_suite_smoke(tmp_path: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "eval",
            "cross-suite",
            "--backend",
            "mock",
            "--model-ref",
            "mock-base",
            "--simulate-candidate",
            "--max-items",
            "4",
        ],
        env={"SIRI_ARTIFACTS_DIR": str(tmp_path / "artifacts"), "COLUMNS": "160"},
    )
    assert res.exit_code == 0, res.stdout
    assert "claim_verification_v1" in res.stdout
    assert "truth_evidence_pilot_100" in res.stdout


def test_build_multi_suite_joint_sft_dataset_zero_leakage(tmp_path: Path) -> None:
    from siri.eval.multi_suite import build_multi_suite_joint_sft_dataset

    res = build_multi_suite_joint_sft_dataset(output_dir=tmp_path / "ms_sft")
    assert res.leakage_passed is True
    assert set(res.suites_included) == {
        "claim_verification_v1",
        "truth_v1",
        "trust_v1",
        "truth_evidence_pilot_100",
    }
    assert res.total_train_messages >= 100
    assert (Path(res.dataset_dir) / "train.jsonl").exists()
    assert (Path(res.dataset_dir) / "valid.jsonl").exists()


def test_qwen25_3b_config_uses_multi_suite_joint_dataset_and_guards() -> None:
    from siri.specialization.trainer import load_training_config

    cfg = load_training_config(Path("configs/training/mlx_lora_qwen25_3b_claim.yaml"))
    assert cfg.base_model_ref == "mlx-community/Qwen2.5-3B-Instruct-4bit"
    assert cfg.specialization_mode == "joint"
    assert str(cfg.dataset_dir) == "artifacts/datasets/multi_suite_joint_v2_clean"
    guard_set = {str(p) for p in cfg.held_out_guard}
    assert "benchmarks/truth_v1/held_out.jsonl" in guard_set
    assert "benchmarks/trust_v1/held_out.jsonl" in guard_set
    assert "benchmarks/truth_evidence_pilot_100/held_out.jsonl" in guard_set


def test_cross_model_replication_aggregator_and_cli_manifest(tmp_path: Path) -> None:
    import json

    from siri.eval.multi_suite import aggregate_cross_model_reports
    from siri.provenance import sha256_bytes

    artifacts = tmp_path / "artifacts"
    models = [
        ("mlx-community/Qwen2.5-1.5B-Instruct-4bit", "siri-qwen25-15b-multi-suite-mlx-lora"),
        ("mlx-community/gemma-3-1b-it-4bit", "siri-gemma3-1b-multi-suite-mlx-lora"),
        ("mlx-community/Qwen2.5-3B-Instruct-4bit", "siri-qwen25-3b-multi-suite-mlx-lora"),
    ]
    for fam, cand in models[:2]:
        run_cross_suite_benchmark(
            model_family=fam,
            control_backend=MockBackend(profile="control"),
            control_ref=fam,
            candidate_backend=MockBackend(profile="specialized"),
            candidate_ref=cand,
            max_items_per_suite=4,
            artifacts_dir=artifacts,
        )

    # Partial replication: 2/3 complete, Qwen2.5-3B still queued
    partial = aggregate_cross_model_reports(
        cross_suite_dir=artifacts / "cross_suite",
        output_dir=artifacts / "cross_suite" / "summary_partial",
    )
    assert partial.all_required_families_replicated is False
    assert set(partial.replicated_families) == {"Qwen2.5-1.5B", "gemma-3-1b"}
    assert partial.missing_families == ["Qwen2.5-3B"]

    # Add 3rd model family -> 3/3 replication complete
    run_cross_suite_benchmark(
        model_family=models[2][0],
        control_backend=MockBackend(profile="control"),
        control_ref=models[2][0],
        candidate_backend=MockBackend(profile="specialized"),
        candidate_ref=models[2][1],
        max_items_per_suite=4,
        artifacts_dir=artifacts,
    )

    out_dir = artifacts / "cross_suite" / "summary_full"
    full = aggregate_cross_model_reports(
        cross_suite_dir=artifacts / "cross_suite",
        output_dir=out_dir,
    )
    assert full.all_required_families_replicated is True
    assert full.missing_families == []
    assert len(full.entries) == 3

    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_sha256"] == full.manifest_sha256
    assert manifest["all_required_families_replicated"] is True
    for fname, expected_sha in manifest["output_files"].items():
        assert sha256_bytes((out_dir / fname).read_bytes()) == expected_sha

    runner = CliRunner()
    cli_res = runner.invoke(
        app,
        ["eval", "cross-model-summary", "--cross-suite-dir", str(artifacts / "cross_suite")],
        env={"SIRI_ARTIFACTS_DIR": str(artifacts), "COLUMNS": "180"},
    )
    assert cli_res.exit_code == 0, cli_res.stdout
    assert "3/3 replicated" in cli_res.stdout
    assert "Manifest SHA-256:" in cli_res.stdout
