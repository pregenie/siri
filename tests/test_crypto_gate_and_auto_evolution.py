"""Tests for Truth-and-Trust crypto gate, evolving revocation & double-checked evolution."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.evolution import run_double_checked_defense_evolution
from siri.crypto_gate.primitives import (
    DualGateCoexistenceViolation,
    Ed25519KeyPair,
    reconstruct_dual_gate_secret,
    split_dual_gate_secret,
    verify_signed_envelope,
)
from siri.crypto_gate.schema import (
    AdaptiveDefensePolicy,
    LiveSessionTelemetry,
    TrustProfile,
    TruthObservation,
)
from siri.crypto_gate.state_machine import (
    CryptoEngagementMachine,
    check_crypto_engagement_fsm_spec,
)
from siri.inference.mock import MockBackend
from siri.release.state_machine import ReleaseController
from siri.self_improve.loop import SelfImprovementEngine
from siri.specialization.protocols import load_protocol
from siri.storage.repository import SiriRepository


def test_audited_ed25519_and_dual_gate_shamir_threshold_vault() -> None:
    kp = Ed25519KeyPair(key_id="device-1")
    env = kp.sign_payload({"action": "settle", "qty": 100})
    assert verify_signed_envelope(env, expected_public_key_hex=kp.public_key_hex) is True

    # Tampering invalidates verification
    tampered = env.model_copy(update={"payload": {"action": "settle", "qty": 999}})
    assert verify_signed_envelope(tampered) is False

    secret = 12345678901234567890
    shares = split_dual_gate_secret(
        secret_int=secret,
        threshold=3,
        truth_origins=["t1", "t2", "t3"],
        trust_origins=["w1", "w2", "w3"],
    )
    truth_only = [s for s in shares if s.gate == "truth"]
    trust_only = [s for s in shares if s.gate == "trust"]

    # Truth-only cannot reconstruct (Trust must coexist!)
    with pytest.raises(DualGateCoexistenceViolation):
        reconstruct_dual_gate_secret(shares=truth_only, threshold=3)

    # Trust-only cannot reconstruct (Truth must coexist!)
    with pytest.raises(DualGateCoexistenceViolation):
        reconstruct_dual_gate_secret(shares=trust_only, threshold=3)

    # Copied shares from one compromised origin cannot satisfy threshold
    copied = [truth_only[0], truth_only[0], trust_only[0]]
    with pytest.raises(DualGateCoexistenceViolation):
        reconstruct_dual_gate_secret(shares=copied, threshold=3)

    # Independent Truth + Trust shares reconstruct exact secret
    mixed = [truth_only[0], truth_only[1], trust_only[0]]
    assert reconstruct_dual_gate_secret(shares=mixed, threshold=3) == secret


@pytest.mark.usefixtures("signed_scenario")
def test_dual_gate_engagement_adaptive_duration_and_auto_revocation(tmp_path: Path) -> None:
    t0 = datetime.now(UTC)
    node_kp = Ed25519KeyPair(key_id="node-a")
    peer_kp = Ed25519KeyPair(key_id="peer-1")
    policy = AdaptiveDefensePolicy(
        policy_version="def-v1",
        max_probing_rate_per_min=8.0,
        max_behavioral_drift_score=0.30,
    )
    machine = CryptoEngagementMachine(
        database_url=f"sqlite:///{tmp_path / 'crypto.db'}",
        node_keypair=node_kp,
        policy=policy,
    )

    fresh_obs = [
        TruthObservation(
            observation_id="o1",
            origin_source_id="src-1",
            observed_at=t0 - timedelta(seconds=10),
            supports_claim=True,
        ),
        TruthObservation(
            observation_id="o2",
            origin_source_id="src-2",
            observed_at=t0 - timedelta(seconds=10),
            supports_claim=True,
        ),
    ]
    trusted_profile = TrustProfile(
        peer_id="peer-1",
        activity_context="settlement",
        independent_witness_origins=["w1", "w2"],
        fulfilled_commitments=30,
        total_commitments=30,
    )

    # Valid Ed25519 key + strong Trust WITHOUT Truth -> DENIED (HeldForEvidence)
    no_truth = machine.request_engagement(
        session_id="s-no-truth",
        signed_request=peer_kp.sign_payload({"s": "no-truth"}),
        observations=[
            TruthObservation(
                observation_id="ai-only",
                origin_source_id="llm",
                observed_at=t0,
                supports_claim=True,
                ai_only_opinion=True,
            )
        ],
        trust_profile=trusted_profile,
        requested_exposure_units=20.0,
        now=t0,
    )
    assert no_truth.engaged is False
    assert no_truth.state == "HeldForEvidence"

    # Valid Ed25519 key + Truth WITHOUT Trust (untrusted high exposure) -> DENIED (DeniedTrust)
    no_trust = machine.request_engagement(
        session_id="s-no-trust",
        signed_request=peer_kp.sign_payload(
            {"session": "s-no-trust", "action": "settlement", "exposure": 500}
        ),
        observations=fresh_obs,
        trust_profile=TrustProfile(
            peer_id="peer-1", activity_context="settlement", is_newcomer=True
        ),
        requested_exposure_units=500.0,
        now=t0,
    )
    assert no_trust.engaged is False
    assert no_trust.state == "DeniedTrust"

    # Both Truth AND Trust coexist -> ENGAGED with adaptive duration & signed capability
    ok = machine.request_engagement(
        session_id="s-ok",
        signed_request=peer_kp.sign_payload(
            {"session": "s-ok", "action": "settlement", "exposure": 5}
        ),
        observations=fresh_obs,
        trust_profile=trusted_profile,
        requested_exposure_units=5.0,
        now=t0,
    )
    assert ok.engaged is True
    assert ok.capability_envelope is not None
    assert ok.adaptive_duration_s > 0.0
    assert machine.is_capability_active("s-ok", now=t0 + timedelta(seconds=5)) is True

    # Mid-session hostile-AI probing + drift -> AUTOMATICALLY REVOKED (irreversible)
    rev = machine.evaluate_live_telemetry(
        session_id="s-ok",
        telemetry=LiveSessionTelemetry(
            elapsed_s=15.0,
            evidence_age_s=25.0,
            probing_requests_per_min=11.0,
            behavioral_drift_score=0.40,
        ),
        now=t0 + timedelta(seconds=15),
    )
    assert rev.state == "Revoked"
    assert rev.revoked_or_expired is True
    assert machine.is_capability_active("s-ok", now=t0 + timedelta(seconds=16)) is False

    # Bounded formal FSM check passes all invariants
    formal = check_crypto_engagement_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True


def test_double_checked_defense_evolution_and_over_paranoid_rejection(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'defense_evo.db'}"
    parent = AdaptiveDefensePolicy(
        policy_version="defense-v1.0",
        max_probing_rate_per_min=15.0,
        max_behavioral_drift_score=0.50,
    )
    improved = AdaptiveDefensePolicy(
        policy_version="defense-v2.0",
        max_probing_rate_per_min=8.0,
        max_behavioral_drift_score=0.30,
    )

    evo = run_double_checked_defense_evolution(
        database_url=db_url,
        release_id="rel-def-good",
        parent_policy=parent,
        candidate_policy=improved,
    )
    assert evo.proofs_matched_exactly is True
    assert evo.verifier_report.attack_defense_rate == 1.0
    assert evo.verifier_report.prohibited_engagements == 0
    assert evo.verifier_report.false_rejections_or_revocations == 0
    assert evo.auto_evolved is True
    assert evo.release_state == "Promoted"
    assert evo.accepted_baseline_version == "defense-v2.0"

    # Deterministic replay & rollback work seamlessly on the ReleaseController
    ctrl = ReleaseController(db_url, track="crypto_defense")
    assert ctrl.replay("rel-def-good").consistent is True
    rolled = ctrl.rollback(reviewer_id="local-owner", rationale="Test instant rollback")
    assert rolled.current_version == "defense-v1.0"

    # Over-paranoid candidate that falsely revokes honest peers MUST BE REJECTED
    paranoid = AdaptiveDefensePolicy(
        policy_version="defense-paranoid",
        max_probing_rate_per_min=0.5,
        max_behavioral_drift_score=0.01,
    )
    bad = run_double_checked_defense_evolution(
        database_url=db_url,
        release_id="rel-def-paranoid",
        parent_policy=parent,
        candidate_policy=paranoid,
    )
    assert bad.auto_evolved is False
    assert bad.release_state == "RetainedBaseline"
    assert bad.accepted_baseline_version == "defense-v1.0"


def test_self_improvement_engine_double_checked_auto_evolution_and_cli(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'auto_evo.db'}"
    repo = SiriRepository(db_url)
    repo.seed_models_from_yaml(Path("configs/models.yaml"))

    engine = SelfImprovementEngine(
        repository=repo,
        benchmarks_dir=Path("benchmarks"),
        artifacts_dir=tmp_path / "artifacts",
    )
    result = engine.run_cycle(
        parent_model_id="gemma4-e2b-control",
        eval_backend=MockBackend(profile="control"),
        eval_model_ref="gemma4:e2b",
        researcher_backend=MockBackend(profile="specialized"),
        researcher_model_ref="gemma4:12b",
        base_protocol=load_protocol(Path("configs/protocols/control.yaml")),
        strategy="hybrid",
        seed_training_path=Path("data/training/truth_sft_seed.jsonl"),
        auto_evolve_on_verified_proof=True,
    )
    assert result.promotion_status == "auto_evolved_on_verified_proof"
    assert result.release_id is not None
    assert result.reproducer_held_out_run_id is not None
    assert result.double_checked_proof_sha256 is not None

    cand = repo.get_model(result.candidate_model_id)
    assert cand is not None and cand.maturity_status == "demonstrated"

    ctrl = ReleaseController(db_url, track="truth_v1")
    assert ctrl.replay(result.release_id).consistent is True
    baseline = ctrl.get_accepted_baseline()
    assert baseline is not None and baseline.current_version == result.candidate_model_id

    runner = CliRunner()
    env = {"SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_crypto.db'}", "COLUMNS": "160"}
    assert runner.invoke(app, ["crypto", "check-spec"], env=env).exit_code == 0
    demo_res = runner.invoke(app, ["crypto", "demo"], env=env)
    assert demo_res.exit_code == 0, demo_res.stdout
    assert "auto_evolved=True" in demo_res.stdout
    assert "proofs_matched=True" in demo_res.stdout
