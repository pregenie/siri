"""Tests for sovereign P2P artifact/adapter distribution, cross-owner bundles & two-owner pilot."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.node.artifacts import (
    ArtifactIntegrityError,
    ContentAddressedArtifactStore,
    pull_verified_artifact_from_peers,
)
from siri.node.p2p import SyncHttpClient
from siri.node.rehearsal import paired_client
from siri.node.server import create_node_app
from siri.pool.pilot_runner import run_two_owner_http_pilot
from siri.release.bundle import (
    attach_signed_candidate,
    attach_signed_evaluation,
    attach_signed_reproduction,
    attach_signed_test_contract,
    compute_artifact_tree_sha256,
    create_signed_proposal_bundle,
    save_release_bundle,
)
from siri.release.schema import FrozenCandidate, FrozenTestContract, ReleaseVerificationReport
from siri.release.state_machine import ReleaseController


def _make_sample_adapter_dir(root: Path) -> Path:
    adapter_dir = root / "claim-verifier-lora-v1"
    adapter_dir.mkdir(parents=True, exist_ok=True)
    (adapter_dir / "adapter_config.json").write_text(
        json.dumps({"lora_rank": 8, "lora_alpha": 16}) + chr(10),
        encoding="utf-8",
    )
    (adapter_dir / "adapters.safetensors").write_bytes(b"SIRI-MOCK-LORA-WEIGHTS-V1-0001")
    return adapter_dir


def test_p2p_content_addressed_artifact_pull_tamper_failover_and_cache(tmp_path: Path) -> None:
    adapter_dir = _make_sample_adapter_dir(tmp_path / "owner_a_adapters")
    manifest = compute_artifact_tree_sha256(adapter_dir)

    # Peer 1 (tampered): advertises valid manifest, serves corrupted safetensors bytes!
    tampered_app = FastAPI()

    @tampered_app.get("/api/p2p/artifacts/{tree_sha}/manifest")
    def _bad_manifest(tree_sha: str) -> dict[str, Any]:
        return manifest.model_dump()

    @tampered_app.get("/api/p2p/artifacts/{tree_sha}/file/{rel_path:path}")
    def _bad_file(tree_sha: str, rel_path: str) -> Response:
        return Response(content=b"TAMPERED-MALICIOUS-BYTES", media_type="application/octet-stream")

    # Peer 2 (honest SIRI node): serves verified content-addressed adapter directory
    honest_app = create_node_app(
        database_url=f"sqlite:///{tmp_path / 'peer2.db'}",
        host_node_id="owner-a-node",
        artifact_roots=[adapter_dir],
    )

    with TestClient(tampered_app) as bad_client, paired_client(honest_app) as good_client:
        # Path traversal directly against honest node is strictly blocked
        traversal_resp = good_client.get(
            f"/api/p2p/artifacts/{manifest.tree_sha256}/file/..%2F..%2Fetc%2Fpasswd"
        )
        assert traversal_resp.status_code in {400, 403, 404}

        # Listing advertises the adapter manifest cleanly
        listing = good_client.get("/api/p2p/artifacts").json()
        assert listing["artifact_count"] == 1
        assert listing["artifacts"][0]["tree_sha256"] == manifest.tree_sha256

        def _factory(peer_url: str) -> SyncHttpClient:
            if "tampered" in peer_url:
                return bad_client
            return good_client

        # Tampered peer alone MUST fail integrity check
        with pytest.raises(ArtifactIntegrityError):
            pull_verified_artifact_from_peers(
                expected_tree_sha256=manifest.tree_sha256,
                peer_urls=["http://tampered.peer"],
                dest_dir=tmp_path / "owner_b_fail",
                client_factory=_factory,
            )

        # Multi-peer failover rejects tampered Peer 1 and succeeds from honest Peer 2!
        owner_b_store = ContentAddressedArtifactStore()
        dest = tmp_path / "owner_b_adapters" / "claim-verifier-lora-v1"
        pull_res = pull_verified_artifact_from_peers(
            expected_tree_sha256=manifest.tree_sha256,
            peer_urls=["http://tampered.peer", "http://honest.peer"],
            dest_dir=dest,
            client_factory=_factory,
            local_store=owner_b_store,
        )
        assert pull_res.cache_hit is False
        assert pull_res.source_peer == "http://honest.peer"
        assert "http://tampered.peer" in pull_res.rejected_peers
        assert compute_artifact_tree_sha256(dest).tree_sha256 == manifest.tree_sha256
        assert owner_b_store.get_manifest(manifest.tree_sha256) is not None

        # Second pull hits local verified cache with zero network requests!
        cache_res = pull_verified_artifact_from_peers(
            expected_tree_sha256=manifest.tree_sha256,
            peer_urls=["http://tampered.peer"],
            dest_dir=dest,
            client_factory=_factory,
        )
        assert cache_res.cache_hit is True
        assert cache_res.source_peer == "local_cache"


@pytest.mark.usefixtures("signed_scenario")
def test_cross_owner_signed_bundle_with_p2p_adapter_handoff_and_cli(tmp_path: Path) -> None:
    adapter_dir = _make_sample_adapter_dir(tmp_path / "owner_a_adapters")
    manifest = compute_artifact_tree_sha256(adapter_dir)

    # Independent Ed25519 keypairs across separately controlled owners/roles
    proposer_kp = Ed25519KeyPair(key_id="owner-a-proposer")
    test_author_kp = Ed25519KeyPair(key_id="owner-b-test-author")
    implementer_kp = Ed25519KeyPair(key_id="owner-a-trainer")
    verifier_kp = Ed25519KeyPair(key_id="owner-b-verifier")
    reproducer_kp = Ed25519KeyPair(key_id="owner-c-reproducer")

    bundle = create_signed_proposal_bundle(
        release_id="rel-claim-lora-v1",
        baseline_version="qwen2.5-1.5b-control",
        proposer_keypair=proposer_kp,
        summary="Self-distilled claim-verification LoRA + post-hoc guardrail",
        predicted_benefit="+33.4% held-out accuracy and -86% unsupported claims accepted",
    )
    contract = FrozenTestContract(
        contract_version="claim_verification_v1-contract-1",
        protected_dataset_sha256="149cf4368a000000000000000000000000000000000000000000000000000000",
        scoring_version="claim_eval_v1",
        baseline_version="qwen2.5-1.5b-control",
        min_accuracy_gain=0.05,
        max_brier_increase=0.0,
        max_fabrication_count=0,
    )
    bundle = attach_signed_test_contract(
        bundle,
        test_author_keypair=test_author_kp,
        contract=contract,
    )
    candidate = FrozenCandidate(
        candidate_version="claim-verifier-mlx-lora-v1",
        artifact_sha256=manifest.tree_sha256,
        runtime_spec=f"mlx::qwen2.5-1.5b-4bit::{manifest.tree_sha256}",
        training_lineage_ref="cycle-1-self-distilled",
    )
    bundle = attach_signed_candidate(
        bundle,
        implementer_keypair=implementer_kp,
        candidate=candidate,
        artifact_manifest=manifest,
    )
    eval_report = ReleaseVerificationReport(
        role="verifier",
        reporter_id=verifier_kp.key_id,
        candidate_version=candidate.candidate_version,
        candidate_artifact_sha256=manifest.tree_sha256,
        baseline_version=contract.baseline_version,
        protected_dataset_sha256=contract.protected_dataset_sha256,
        scoring_version=contract.scoring_version,
        accuracy_delta=0.334,
        brier_delta=-0.135,
        max_observed_domain_regression=0.0,
        median_latency_ms=373.0,
        fabrication_count=0,
        failed_mandatory_tests=[],
        passed_all_criteria=True,
    )
    bundle = attach_signed_evaluation(
        bundle,
        verifier_keypair=verifier_kp,
        report=eval_report,
    )
    repro_report = eval_report.model_copy(
        update={"role": "reproducer", "reporter_id": reproducer_kp.key_id}
    )
    bundle = attach_signed_reproduction(
        bundle,
        reproducer_keypair=reproducer_kp,
        report=repro_report,
    )

    bundle_file = save_release_bundle(bundle, tmp_path / "rel-claim-lora-v1.bundle.json")

    # Owner B pulls the exact LoRA adapter P2P from Owner A (zero HF Hub) & imports via CLI
    owner_a_app = create_node_app(
        database_url=f"sqlite:///{tmp_path / 'owner_a.db'}",
        host_node_id="owner-a-node",
        artifact_roots=[adapter_dir],
    )
    owner_b_adapter = tmp_path / "owner_b_synced_adapter"
    with paired_client(owner_a_app) as client_a:
        pull_verified_artifact_from_peers(
            expected_tree_sha256=manifest.tree_sha256,
            peer_urls=["http://owner-a.local"],
            dest_dir=owner_b_adapter,
            client_factory=lambda _u: client_a,
        )

    owner_b_db = f"sqlite:///{tmp_path / 'owner_b_release.db'}"
    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "release",
            "verify-bundle",
            str(bundle_file),
            "--artifact-dir",
            str(owner_b_adapter),
            "--import",
            "--auto-evolve",
        ],
        env={"SIRI_DATABASE_URL": owner_b_db, "COLUMNS": "160"},
    )
    assert res.exit_code == 0, res.stdout
    assert "Imported verified bundle" in res.stdout
    assert "auto_evolved=True" in res.stdout

    # One-step local rollback remains intact on Owner B's node
    ctrl = ReleaseController(owner_b_db)
    rolled = ctrl.rollback(reviewer_id="owner-b-human", rationale="verify rollback path")
    assert rolled.current_version == "qwen2.5-1.5b-control"


def test_two_owner_http_pilot_scaling_and_turnover(tmp_path: Path) -> None:
    report = run_two_owner_http_pilot(
        benchmarks_dir=Path("benchmarks"),
        suite="truth_evidence_pilot_100",
        max_claims=12,
        worker_counts=[1, 2],
        unit_delay_s=0.001,
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        artifacts_dir=tmp_path / "artifacts",
    )

    assert report.dataset_audit.passed is True
    assert report.claims_per_run == 12
    assert len(report.scaling_report.points) == 2
    assert report.scaling_report.workload_held_fixed is True
    assert report.turnover_telemetry.final_state == "Completed"
    assert report.turnover_telemetry.verified_units == 12
    assert report.turnover_telemetry.capacity_only_failures == 0
    assert report.quarter_end_summary.decision_1_zero_approval_target_met is True
    assert report.quarter_end_summary.decision_1_zero_capacity_failure_target_met is True
    assert report.quarter_end_summary.all_withdrawals_within_policy_bound is True
    assert (Path(report.artifact_dir or "") / "scaling_report.md").exists()
