"""Tests for 3-family multi-hash, hybrid Merkle-WOTS+ PQ signatures & live Dual-Gate guard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.post_quantum import (
    MerkleWOTSKeyPair,
    compute_multihash_bytes,
    verify_multihash_bytes,
)
from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    verify_signed_envelope,
)
from siri.crypto_gate.schema import TrustProfile, TruthObservation
from siri.node.artifacts import ArtifactIntegrityError, pull_verified_artifact_from_peers
from siri.node.rehearsal import paired_client
from siri.node.security_guard import DualGateMeshGuard, run_security_audit_and_benchmark
from siri.node.server import create_node_app
from siri.provenance import utc_now
from siri.release.bundle import compute_artifact_tree_sha256


def test_three_family_multihash_and_hybrid_pq_signatures() -> None:
    data = b"SIRI-SOVEREIGN-MODEL-WEIGHTS-001"
    mh = compute_multihash_bytes(data)
    assert verify_multihash_bytes(data, mh) is True
    # Breaking or mutating ANY single hash family is rejected
    assert verify_multihash_bytes(data, mh.model_copy(update={"sha3_256": "00" * 32})) is False
    assert verify_multihash_bytes(data, mh.model_copy(update={"blake2b_256": "ff" * 32})) is False

    # Hybrid Ed25519 + Merkle-WOTS+ PQ signing & verification
    kp = Ed25519KeyPair(key_id="household-pq-1", pq_keypair=MerkleWOTSKeyPair(tree_height=3))
    env = kp.sign_payload({"release": "cycle2-v2", "accuracy": 0.778})
    assert env.multihash is not None
    assert env.pq_signature is not None
    assert (
        verify_signed_envelope(
            env,
            require_multihash=True,
            require_hybrid_pq=True,
            expected_pq_root_hex=kp.pq_root_hex,
        )
        is True
    )

    # Classical-only envelope is rejected when require_hybrid_pq=True
    classical_kp = Ed25519KeyPair(key_id="classical-only")
    classical_env = classical_kp.sign_payload({"msg": "no-pq"})
    assert verify_signed_envelope(classical_env, require_multihash=True) is True
    assert (
        verify_signed_envelope(classical_env, require_multihash=True, require_hybrid_pq=True)
        is False
    )


def test_multihash_artifact_manifest_and_p2p_rejection(tmp_path: Path) -> None:
    adapter = tmp_path / "lora_v2"
    adapter.mkdir()
    (adapter / "adapters.safetensors").write_bytes(b"GENUINE-ADAPTER-BYTES")
    manifest = compute_artifact_tree_sha256(adapter)
    assert manifest.tree_sha3_256 is not None
    assert manifest.tree_blake2b_256 is not None
    assert manifest.files[0].sha3_256 is not None
    assert manifest.files[0].blake2b_256 is not None

    # Peer advertises matching sha256 but corrupted sha3_256 -> puller rejects it!
    bad_manifest = manifest.model_copy(
        update={
            "files": [manifest.files[0].model_copy(update={"sha3_256": "aa" * 32})],
        }
    )
    bad_app = FastAPI()

    @bad_app.get("/api/p2p/artifacts/{tree_sha}/manifest")
    def _m(tree_sha: str) -> dict[str, Any]:
        return bad_manifest.model_dump()

    @bad_app.get("/api/p2p/artifacts/{tree_sha}/file/{rel:path}")
    def _f(tree_sha: str, rel: str) -> Response:
        return Response(content=b"GENUINE-ADAPTER-BYTES", media_type="application/octet-stream")

    with (
        TestClient(bad_app) as client,
        pytest.raises(ArtifactIntegrityError, match="sha3_256_mismatch"),
    ):
        pull_verified_artifact_from_peers(
            expected_tree_sha256=manifest.tree_sha256,
            peer_urls=["http://10.0.9.9:8420"],
            dest_dir=tmp_path / "pulled",
            client_factory=lambda _u: client,
        )


def test_live_dual_gate_mesh_guard_http_endpoints_and_plain_english_receipts(
    tmp_path: Path,
) -> None:
    node_app = create_node_app(
        database_url=f"sqlite:///{tmp_path / 'sec_node.db'}",
        host_node_id="household-sec",
    )
    now = utc_now()
    kp = Ed25519KeyPair(key_id="peer-newcomer", pq_keypair=MerkleWOTSKeyPair(tree_height=3))
    env = kp.sign_payload({"action": "accept_checkpoint", "step": 60})

    with paired_client(node_app) as client:
        # A requester cannot certify itself by supplying its own witnesses.
        ok_resp = client.post(
            "/api/p2p/security/evaluate",
            json={
                "action": "accept_checkpoint",
                "peer_id": "peer-newcomer",
                "signed_envelope": env.model_dump(mode="json"),
                "truth_observations": [
                    TruthObservation(
                        observation_id="o1",
                        origin_source_id="home-a",
                        observed_at=now,
                        supports_claim=True,
                    ).model_dump(mode="json"),
                    TruthObservation(
                        observation_id="o2",
                        origin_source_id="home-b",
                        observed_at=now,
                        supports_claim=True,
                    ).model_dump(mode="json"),
                ],
                "trust_profile": TrustProfile(
                    peer_id="peer-newcomer",
                    activity_context="compute_pool",
                    is_newcomer=True,
                ).model_dump(mode="json"),
                "requested_exposure_units": 5.0,
            },
        )
        assert ok_resp.status_code == 200
        ok_data = ok_resp.json()
        assert ok_data["status"] == "blocked"
        assert ok_data["hybrid_pq_verified"] is True
        assert ok_data["truth_verified"] is False

        # 2. Same valid hybrid PQ key asking for huge exposure with zero Truth -> BLOCKED!
        env2 = kp.sign_payload({"action": "adopt_release", "version": "evil-v9"})
        bad_resp = client.post(
            "/api/p2p/security/evaluate",
            json={
                "action": "adopt_release",
                "peer_id": "peer-newcomer",
                "signed_envelope": env2.model_dump(mode="json"),
                "truth_observations": [],
                "trust_profile": TrustProfile(
                    peer_id="peer-newcomer",
                    activity_context="model_release",
                    is_newcomer=True,
                ).model_dump(mode="json"),
                "requested_exposure_units": 999.0,
            },
        )
        assert bad_resp.status_code == 200
        bad_data = bad_resp.json()
        assert bad_data["status"] == "blocked"
        assert "even though its signature was valid" in bad_data["plain_english_summary"]

        receipts = client.get("/api/p2p/security/receipts").json()
        assert receipts["receipt_count"] == 2


def test_hostile_security_audit_benchmark_and_cli() -> None:
    report = run_security_audit_and_benchmark()
    assert report.all_attacks_defeated is True
    assert report.stolen_hybrid_key_blocked is True
    assert report.tampered_pq_proof_blocked is True
    assert report.wots_leaf_replay_blocked is True
    assert report.truth_only_shamir_blocked is True
    assert report.honest_dual_gate_verified is True
    assert report.hybrid_verify_ms < 250.0  # comfortably fast on any hardware

    # Verify CLI command exits 0 and prints plain-English receipts
    runner = CliRunner()
    res = runner.invoke(app, ["crypto", "security-audit"], env={"COLUMNS": "160"})
    assert res.exit_code == 0, res.stdout
    assert "SECURITY AUDIT: ALL ATTACKS DEFEATED" in res.stdout
    assert isinstance(DualGateMeshGuard().receipts, list)
