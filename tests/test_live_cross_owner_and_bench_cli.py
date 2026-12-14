"""Tests for one-command cross-owner P2P reproduction, bench-trial CLI & live pool worker CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.eval.dataset import load_benchmark
from siri.inference.mock import MockBackend
from siri.node.rehearsal import paired_client
from siri.node.server import create_node_app
from siri.release.bundle import (
    attach_signed_candidate,
    attach_signed_evaluation,
    attach_signed_test_contract,
    compute_artifact_tree_sha256,
    create_signed_proposal_bundle,
    load_release_bundle,
    save_release_bundle,
    verify_signed_release_bundle,
)
from siri.release.reproduce import reproduce_and_cosign_bundle
from siri.release.schema import FrozenCandidate, FrozenTestContract, ReleaseVerificationReport
from siri.release.state_machine import ReleaseController
from siri.specialization.protocols import load_protocol


def _create_evaluated_owner_a_bundle(tmp_path: Path) -> tuple[Path, Path, str]:
    adapter_dir = tmp_path / "owner_a_adapter"
    adapter_dir.mkdir(parents=True, exist_ok=True)
    (adapter_dir / "adapter_config.json").write_text(
        json.dumps({"lora_rank": 8, "lora_alpha": 16}) + chr(10), encoding="utf-8"
    )
    (adapter_dir / "adapters.safetensors").write_bytes(b"SIRI-LORA-BYTES-CYCLE1")

    manifest = compute_artifact_tree_sha256(adapter_dir)
    held_out = load_benchmark(Path("benchmarks"), suite="claim_verification_v1", split="held_out")

    proposer_kp = Ed25519KeyPair(key_id="owner-a-proposer")
    test_author_kp = Ed25519KeyPair(key_id="independent-test-author")
    implementer_kp = Ed25519KeyPair(key_id="owner-a-trainer")
    verifier_kp = Ed25519KeyPair(key_id="owner-a-verifier")

    bundle = create_signed_proposal_bundle(
        release_id="rel-cycle1-p2p-repro",
        baseline_version="qwen2.5-1.5b-control",
        proposer_keypair=proposer_kp,
        summary="Self-distilled LoRA + post-hoc guardrail",
        predicted_benefit="+33% held-out claim accuracy",
    )
    contract = FrozenTestContract(
        contract_version="claim_verification_v1-1.0",
        protected_dataset_sha256=held_out.sha256,
        scoring_version="claim_eval_v1",
        baseline_version="qwen2.5-1.5b-control",
        min_accuracy_gain=0.05,
        max_brier_increase=0.0,
        max_fabrication_count=0,
    )
    bundle = attach_signed_test_contract(
        bundle, test_author_keypair=test_author_kp, contract=contract
    )
    candidate = FrozenCandidate(
        candidate_version="claim-verifier-mlx-lora-v1",
        artifact_sha256=manifest.tree_sha256,
        runtime_spec=f"mlx::qwen2.5::{manifest.tree_sha256}",
    )
    bundle = attach_signed_candidate(
        bundle,
        implementer_keypair=implementer_kp,
        candidate=candidate,
        artifact_manifest=manifest,
    )
    eval_rep = ReleaseVerificationReport(
        reporter_id=verifier_kp.key_id,
        role="verifier",
        candidate_version=candidate.candidate_version,
        candidate_artifact_sha256=manifest.tree_sha256,
        baseline_version=contract.baseline_version,
        protected_dataset_sha256=held_out.sha256,
        scoring_version=contract.scoring_version,
        accuracy_delta=0.4444,
        brier_delta=-0.086,
        max_observed_domain_regression=0.0,
        median_latency_ms=13.5,
        fabrication_count=0,
        passed_all_criteria=True,
    )
    bundle = attach_signed_evaluation(bundle, verifier_keypair=verifier_kp, report=eval_rep)
    bundle_path = save_release_bundle(bundle, tmp_path / "owner_a_evaluated.bundle.json")
    return adapter_dir, bundle_path, manifest.tree_sha256


@pytest.mark.usefixtures("signed_scenario")
def test_cross_owner_p2p_reproduce_cosign_and_auto_evolve(tmp_path: Path) -> None:
    adapter_dir, bundle_path, tree_sha = _create_evaluated_owner_a_bundle(tmp_path)
    owner_a_app = create_node_app(
        database_url=f"sqlite:///{tmp_path / 'owner_a.db'}",
        host_node_id="owner-a-node",
        artifact_roots=[adapter_dir],
    )
    owner_b_bundle_out = tmp_path / "owner_b_reproduced.bundle.json"
    owner_b_ctrl = ReleaseController(f"sqlite:///{tmp_path / 'owner_b_release.db'}")
    reproducer_kp = Ed25519KeyPair(key_id="owner-b-independent-reproducer")

    with paired_client(owner_a_app) as client_a:
        res = reproduce_and_cosign_bundle(
            bundle=load_release_bundle(bundle_path),
            reproducer_keypair=reproducer_kp,
            benchmarks_dir=Path("benchmarks"),
            suite="claim_verification_v1",
            control_protocol=load_protocol(Path("configs/protocols/claim_control.yaml")),
            base_backend=MockBackend(profile="control"),
            base_model_ref="qwen2.5-1.5b-control",
            adapter_backend_factory=lambda p: (
                MockBackend(profile="specialized"),
                f"qwen2.5::{p}",
            ),
            out_bundle_path=owner_b_bundle_out,
            peer_urls=["http://owner-a.local"],
            peer_client_factory=lambda _u: client_a,
            controller=owner_b_ctrl,
            auto_evolve=True,
        )

    assert res.pulled_from_peer == "http://owner-a.local"
    assert res.adapter_tree_sha256 == tree_sha
    assert res.passed_all_criteria is True
    assert res.accuracy_delta > 0.3
    assert res.import_result is not None
    assert res.import_result.auto_evolved is True
    assert res.import_result.accepted_baseline_version == "claim-verifier-mlx-lora-v1"

    ver = verify_signed_release_bundle(load_release_bundle(owner_b_bundle_out))
    assert ver.valid is True
    assert ver.stage_reached == "Reproduced"
    assert "reproducer" in ver.verified_signers


@pytest.mark.usefixtures("signed_scenario")
def test_cli_reproduce_bundle_and_two_step_physical_bench_trial(tmp_path: Path) -> None:
    adapter_dir, bundle_path, _ = _create_evaluated_owner_a_bundle(tmp_path)
    out_bundle = tmp_path / "cli_reproduced.bundle.json"
    db_url = f"sqlite:///{tmp_path / 'cli_cross.db'}"
    env = {"SIRI_DATABASE_URL": db_url, "COLUMNS": "160"}
    runner = CliRunner()

    # 1. CLI cross-owner reproduction + auto-evolution
    repro_res = runner.invoke(
        app,
        [
            "release",
            "reproduce-bundle",
            str(bundle_path),
            "--reproducer-id",
            "owner-b-cli",
            "--out-bundle",
            str(out_bundle),
            "--artifact-dir",
            str(adapter_dir),
            "--backend",
            "mock",
            "--import",
            "--auto-evolve",
        ],
        env=env,
    )
    assert repro_res.exit_code == 0, repro_res.stdout
    assert "Cross-owner reproduction complete" in repro_res.stdout
    assert "auto_evolved=True" in repro_res.stdout

    # 2. Real two-step physical bench trial: met outcome
    c1 = runner.invoke(
        app,
        [
            "observe",
            "commit-pump-prediction",
            "--trial-id",
            "bench-trial-01",
            "--meets-threshold",
            "--confidence",
            "0.9",
            "--sensor-db",
            "69.4",
            "--sensor-kpa",
            "43.0",
        ],
        env=env,
    )
    assert c1.exit_code == 0, c1.stdout
    assert "PredictionCommitted" in c1.stdout

    r1 = runner.invoke(
        app,
        [
            "observe",
            "reveal-pump-outcome",
            "--trial-id",
            "bench-trial-01",
            "--measured-litres",
            "1.18",
            "--uncertainty-litres",
            "0.02",
            "--measurer-id",
            "owner-b-bench",
        ],
        env=env,
    )
    assert r1.exit_code == 0, r1.stdout
    assert "outcome=met" in r1.stdout
    assert "correct=True" in r1.stdout

    # 3. Threshold-spanning uncertainty MUST resolve as 'unresolved' (anti-fabrication gate)
    c2 = runner.invoke(
        app,
        [
            "observe",
            "commit-pump-prediction",
            "--trial-id",
            "bench-trial-02",
            "--meets-threshold",
            "--confidence",
            "0.7",
            "--sensor-db",
            "65.1",
            "--sensor-kpa",
            "35.0",
        ],
        env=env,
    )
    assert c2.exit_code == 0, c2.stdout
    r2 = runner.invoke(
        app,
        [
            "observe",
            "reveal-pump-outcome",
            "--trial-id",
            "bench-trial-02",
            "--measured-litres",
            "1.01",
            "--uncertainty-litres",
            "0.04",
            "--measurer-id",
            "owner-b-bench",
        ],
        env=env,
    )
    assert r2.exit_code == 0, r2.stdout
    assert "outcome=unresolved" in r2.stdout
