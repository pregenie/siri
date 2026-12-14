"""Tests for Ed25519-signed Cross-Owner Release & Reproduction Bundles."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.node.server import create_node_app
from siri.release.bundle import (
    BundleIntegrityViolation,
    attach_signed_candidate,
    attach_signed_evaluation,
    attach_signed_reproduction,
    attach_signed_test_contract,
    compute_artifact_tree_sha256,
    create_signed_proposal_bundle,
    import_verified_bundle_into_controller,
    load_release_bundle,
    save_release_bundle,
    verify_signed_release_bundle,
)
from siri.release.schema import (
    FrozenCandidate,
    FrozenTestContract,
    ReleaseVerificationReport,
)
from siri.release.state_machine import ReleaseController


def _make_adapter_dir(root: Path) -> Path:
    adapter = root / "claim-verifier-mlx-lora-v1"
    adapter.mkdir(parents=True, exist_ok=True)
    (adapter / "adapter_config.json").write_text(
        json.dumps({"lora_rank": 8, "lora_alpha": 16, "num_layers": 8}),
        encoding="utf-8",
    )
    (adapter / "adapters.safetensors").write_bytes(b"MOCK-MLX-LORA-WEIGHTS-V1")
    return adapter


@pytest.mark.usefixtures("signed_scenario")
def test_cross_owner_signed_lora_bundle_http_import_auto_evolve_and_rollback(
    tmp_path: Path,
) -> None:
    """Two-owner signed bundle handoff: hash adapter dir -> co-sign -> HTTP import -> rollback."""
    adapter_dir = _make_adapter_dir(tmp_path)
    manifest = compute_artifact_tree_sha256(adapter_dir)
    assert manifest.file_count == 2
    assert manifest.total_bytes > 0

    kp_proposer = Ed25519KeyPair(key_id="owner1-proposer")
    kp_test_author = Ed25519KeyPair(key_id="owner2-test-author")
    kp_verifier = Ed25519KeyPair(key_id="owner2-verifier")
    kp_reproducer = Ed25519KeyPair(key_id="owner3-reproducer")

    dataset_sha = "sha256-pilot-100-held-out-frozen"
    contract = FrozenTestContract(
        contract_version="1.0",
        protected_dataset_sha256=dataset_sha,
        scoring_version="truth-eval@1.0",
        baseline_version="gemma4-e2b-control",
        min_accuracy_gain=0.04,
        max_brier_increase=0.0,
        max_domain_regression=0.01,
        max_latency_ms=4000.0,
        max_fabrication_count=0,
        mandatory_test_ids=["zero_leakage", "citation_non_fabrication"],
    )
    candidate = FrozenCandidate(
        candidate_version="gemma4-e2b-claim-lora-v1",
        artifact_sha256=manifest.tree_sha256,
        runtime_spec="mlx-lm@0.21-apple-m4",
        training_lineage_ref="cycle-mlx-distill-001",
    )

    # Stage 1-4: Proposal -> Independent Test Freeze -> Candidate Freeze -> Independent Verification
    b = create_signed_proposal_bundle(
        release_id="rel-mlx-001",
        baseline_version="gemma4-e2b-control",
        proposer_keypair=kp_proposer,
        summary="Self-distilled MLX LoRA adapter for claim verification",
        predicted_benefit="+8% held-out accuracy with zero citation fabrication",
    )
    b = attach_signed_test_contract(b, test_author_keypair=kp_test_author, contract=contract)
    b = attach_signed_candidate(
        b,
        implementer_keypair=kp_proposer,
        candidate=candidate,
        artifact_manifest=manifest,
    )
    eval_report = ReleaseVerificationReport(
        reporter_id=kp_verifier.key_id,
        role="verifier",
        candidate_version=candidate.candidate_version,
        candidate_artifact_sha256=candidate.artifact_sha256,
        baseline_version="gemma4-e2b-control",
        protected_dataset_sha256=dataset_sha,
        scoring_version="truth-eval@1.0",
        accuracy_delta=0.08,
        brier_delta=-0.03,
        max_observed_domain_regression=0.0,
        median_latency_ms=410.0,
        fabrication_count=0,
        failed_mandatory_tests=[],
        passed_all_criteria=True,
    )
    b_eval = attach_signed_evaluation(b, verifier_keypair=kp_verifier, report=eval_report)

    # Save Evaluated bundle to disk for transfer to independent reproducer
    bundle_file = save_release_bundle(b_eval, tmp_path / "rel-mlx-001.bundle.json")
    loaded_eval = load_release_bundle(bundle_file)

    # Partial import on Owner 1 stays at Evaluated (MUST NOT promote without reproduction!)
    app = create_node_app(database_url=f"sqlite:///{tmp_path / 'release_node.db'}")
    with TestClient(app) as tc:
        imp_partial = tc.post(
            "/api/release/bundles/import",
            json={"bundle": loaded_eval.model_dump(), "auto_evolve": True},
        )
        assert imp_partial.status_code == 200
        assert imp_partial.json()["final_state"] == "Evaluated"
        assert imp_partial.json()["auto_evolved"] is False
        assert imp_partial.json()["accepted_baseline_version"] == "gemma4-e2b-control"

        # Independent reproducer verifies local adapter dir & co-signs reproduction report
        ver_before = verify_signed_release_bundle(loaded_eval, artifact_dir=adapter_dir)
        assert ver_before.valid is True
        assert ver_before.stage_reached == "Evaluated"

        repro_report = eval_report.model_copy(
            update={
                "reporter_id": kp_reproducer.key_id,
                "role": "reproducer",
                "accuracy_delta": 0.078,
                "median_latency_ms": 425.0,
            }
        )
        b_repro = attach_signed_reproduction(
            loaded_eval, reproducer_keypair=kp_reproducer, report=repro_report
        )

        # Verify bundle over HTTP with pinned expected public keys
        pinned_keys = {
            kp_proposer.key_id: kp_proposer.public_key_hex,
            kp_test_author.key_id: kp_test_author.public_key_hex,
            kp_verifier.key_id: kp_verifier.public_key_hex,
            kp_reproducer.key_id: kp_reproducer.public_key_hex,
        }
        v_resp = tc.post(
            "/api/release/bundles/verify",
            json={"bundle": b_repro.model_dump(), "expected_keys": pinned_keys},
        )
        assert v_resp.status_code == 200
        assert v_resp.json()["valid"] is True
        assert v_resp.json()["stage_reached"] == "Reproduced"

        # Import co-signed Reproduced bundle idempotently with proof-gated auto_evolve=True
        imp_final = tc.post(
            "/api/release/bundles/import",
            json={
                "bundle": b_repro.model_dump(),
                "expected_keys": pinned_keys,
                "auto_evolve": True,
            },
        )
        assert imp_final.status_code == 200
        data = imp_final.json()
        assert data["final_state"] == "Promoted"
        assert data["auto_evolved"] is True
        assert data["accepted_baseline_version"] == "gemma4-e2b-claim-lora-v1"
        assert data["previous_baseline_version"] == "gemma4-e2b-control"
        assert data["replay"]["consistent"] is True

        # Replay endpoint & baseline endpoint reflect promoted state
        assert tc.get("/api/release/proposals/rel-mlx-001/replay").json()["consistent"] is True
        assert (
            tc.get("/api/release/baseline").json()["current_version"]
            == "gemma4-e2b-claim-lora-v1"
        )

        # One-step local rollback restores prior baseline
        rb = tc.post(
            "/api/release/rollback",
            json={"reviewer_id": "owner1", "rationale": "rollback_drill"},
        )
        assert rb.status_code == 200
        assert rb.json()["current_version"] == "gemma4-e2b-control"
        assert tc.get("/api/release/proposals/rel-mlx-001/replay").json()["consistent"] is True


@pytest.mark.usefixtures("signed_scenario")
def test_sybil_key_reuse_tampering_and_fabrication_are_mechanically_blocked(
    tmp_path: Path,
) -> None:
    """Enforce Ed25519 key-independence, artifact-hash tampering checks, and fabrication gate."""
    adapter_dir = _make_adapter_dir(tmp_path)
    manifest = compute_artifact_tree_sha256(adapter_dir)

    kp_prop = Ed25519KeyPair(key_id="proposer-a")
    shared_priv = Ed25519PrivateKey.generate()
    kp_ver = Ed25519KeyPair(key_id="verifier-b", private_key=shared_priv)
    # Attacker tries to impersonate a separate reproducer with the SAME Ed25519 key!
    kp_fake_repro = Ed25519KeyPair(key_id="reproducer-c-sybil", private_key=shared_priv)

    contract = FrozenTestContract(
        contract_version="1.0",
        protected_dataset_sha256="sha-ds-1",
        scoring_version="v1",
        baseline_version="base-v0",
        min_accuracy_gain=0.02,
    )
    cand = FrozenCandidate(
        candidate_version="cand-v1",
        artifact_sha256=manifest.tree_sha256,
        runtime_spec="mlx",
    )

    b = create_signed_proposal_bundle(
        release_id="rel-sec-1",
        baseline_version="base-v0",
        proposer_keypair=kp_prop,
        summary="Test",
        predicted_benefit="+5%",
    )
    b = attach_signed_test_contract(b, test_author_keypair=kp_ver, contract=contract)
    b = attach_signed_candidate(b, implementer_keypair=kp_prop, candidate=cand)

    good_ev = ReleaseVerificationReport(
        reporter_id=kp_ver.key_id,
        role="verifier",
        candidate_version="cand-v1",
        candidate_artifact_sha256=manifest.tree_sha256,
        baseline_version="base-v0",
        protected_dataset_sha256="sha-ds-1",
        scoring_version="v1",
        accuracy_delta=0.06,
        brier_delta=-0.01,
        max_observed_domain_regression=0.0,
        median_latency_ms=300.0,
    )
    b = attach_signed_evaluation(b, verifier_keypair=kp_ver, report=good_ev)

    # 1. Sybil key reuse blocked on attach
    with pytest.raises(BundleIntegrityViolation, match="Key independence violation"):
        attach_signed_reproduction(
            b,
            reproducer_keypair=kp_fake_repro,
            report=good_ev.model_copy(
                update={"reporter_id": kp_fake_repro.key_id, "role": "reproducer"}
            ),
        )

    # 2. Tampering with evaluation score invalidates Ed25519 signature & HTTP import rejects (403)
    assert b.evaluation_envelope is not None
    tampered_payload = dict(b.evaluation_envelope.payload)
    tampered_report = dict(tampered_payload["report"])
    tampered_report["accuracy_delta"] = 0.99
    tampered_payload["report"] = tampered_report
    tampered_env = b.evaluation_envelope.model_copy(update={"payload": tampered_payload})
    tampered_bundle = b.model_copy(update={"evaluation_envelope": tampered_env})
    v_tampered = verify_signed_release_bundle(tampered_bundle)
    assert v_tampered.valid is False
    assert "verifier:invalid_ed25519_signature" in v_tampered.errors

    app = create_node_app(database_url=f"sqlite:///{tmp_path / 'sec_node.db'}")
    with TestClient(app) as tc:
        r_bad = tc.post(
            "/api/release/bundles/import",
            json={"bundle": tampered_bundle.model_dump(), "auto_evolve": True},
        )
        assert r_bad.status_code == 403

    # 3. Tampering with a single byte of the local adapter directory fails artifact verification
    (adapter_dir / "adapters.safetensors").write_bytes(b"TAMPERED-WEIGHTS")
    v_dir = verify_signed_release_bundle(b, artifact_dir=adapter_dir)
    assert v_dir.valid is False
    assert "local_artifact_dir_sha256_mismatch" in v_dir.errors

    # 4. Valid signature with fabrication_count > 0 MUST retain baseline (cannot bypass Truth gate)
    kp_ver2 = Ed25519KeyPair(key_id="verifier-honest")
    b_fab = create_signed_proposal_bundle(
        release_id="rel-fab-1",
        baseline_version="base-v0",
        proposer_keypair=kp_prop,
        summary="Fabricated cite candidate",
        predicted_benefit="+10%",
    )
    b_fab = attach_signed_test_contract(b_fab, test_author_keypair=kp_ver2, contract=contract)
    b_fab = attach_signed_candidate(b_fab, implementer_keypair=kp_prop, candidate=cand)
    b_fab = attach_signed_evaluation(
        b_fab,
        verifier_keypair=kp_ver2,
        report=good_ev.model_copy(
            update={"reporter_id": kp_ver2.key_id, "fabrication_count": 1}
        ),
    )
    ctrl = ReleaseController(f"sqlite:///{tmp_path / 'fab.db'}")
    res_fab = import_verified_bundle_into_controller(ctrl, b_fab, auto_evolve=True)
    assert res_fab.final_state == "RetainedBaseline"
    assert res_fab.auto_evolved is False
    assert res_fab.accepted_baseline_version == "base-v0"
