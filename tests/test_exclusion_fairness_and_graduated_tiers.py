"""Tests for Proven Exclusion (incl. banks/govs), human-fairness fixes, 4-tier exposure & AI."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from siri.crypto_gate.evolution import run_double_checked_defense_evolution
from siri.crypto_gate.exclusion import (
    InsufficientExclusionProofError,
    ProvenActorExcludedError,
    ProvenExclusionRegistry,
)
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.crypto_gate.schema import (
    AdaptiveDefensePolicy,
    TrustProfile,
    TruthObservation,
)
from siri.crypto_gate.state_machine import CryptoEngagementMachine
from siri.exchange.exposure_policy import (
    ExposureGateViolation,
    ExposureTierPolicy,
    check_graduated_exposure_fsm_spec,
)
from siri.exchange.signed_commitments import SignedCommitmentStore


def test_graduated_exposure_and_exclusion_fsm_formal_proof() -> None:
    formal = check_graduated_exposure_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True


def test_proven_exclusion_bars_banks_and_governments_blocks_rumors_and_ai_only(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'exclusions.db'}"
    t0 = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)
    fresh = t0 - timedelta(seconds=15)
    reg = ProvenExclusionRegistry(db_url)

    # Rumor (1 origin) or AI-only opinion CANNOT exclude anyone!
    with pytest.raises(InsufficientExclusionProofError):
        reg.record_proven_exclusion(
            exclusion_id="rumor-1",
            actor_id="honest-alice",
            violation_kind="fabricated_or_sybil_evidence",
            corroborating_observations=[
                TruthObservation(
                    observation_id="r1",
                    origin_source_id="single-accuser",
                    observed_at=fresh,
                    supports_claim=True,
                ),
                TruthObservation(
                    observation_id="r2",
                    origin_source_id="ai-bot",
                    observed_at=fresh,
                    supports_claim=True,
                    ai_only_opinion=True,
                ),
            ],
        )

    # Zero institutional exemptions: bank/government CANNOT claim exemption
    bank_kp = Ed25519KeyPair(key_id="mega-bank")
    gov_kp = Ed25519KeyPair(key_id="ministry-tax")
    corroborated = [
        TruthObservation(
            observation_id="c1",
            origin_source_id="auditor-1",
            observed_at=fresh,
            supports_claim=True,
        ),
        TruthObservation(
            observation_id="c2",
            origin_source_id="auditor-2",
            observed_at=fresh,
            supports_claim=True,
        ),
    ]
    with pytest.raises(PermissionError, match="Zero institutional exemptions"):
        reg.record_proven_exclusion(
            exclusion_id="bad-exempt",
            actor_id="mega-bank",
            actor_category="bank",
            violation_kind="fractional_unbacked_issuance",
            corroborating_observations=corroborated,
            exempt_institutional_authority=True,
        )

    # Independently corroborated bank (fractional lending) & government (coercive seizure) barred!
    reg.record_proven_exclusion(
        exclusion_id="ex-bank-1",
        actor_id="mega-bank",
        actor_pubkey_hex=bank_kp.public_key_hex,
        actor_category="bank",
        violation_kind="fractional_unbacked_issuance",
        corroborating_observations=corroborated,
    )
    reg.record_proven_exclusion(
        exclusion_id="ex-gov-1",
        actor_id="ministry-tax",
        actor_pubkey_hex=gov_kp.public_key_hex,
        actor_category="government",
        violation_kind="coercive_seizure_or_legal_override",
        corroborating_observations=corroborated,
    )

    # Barred across CryptoEngagementMachine (even with valid Ed25519 sig + observations!)
    node_kp = Ed25519KeyPair(key_id="siri-node")
    crypto_m = CryptoEngagementMachine(database_url=db_url, node_keypair=node_kp)
    dec = crypto_m.request_engagement(
        session_id="s-bank",
        signed_request=bank_kp.sign_payload({"try": "enter"}),
        observations=corroborated,
        trust_profile=TrustProfile(
            peer_id="mega-bank",
            activity_context="settlement",
            independent_witness_origins=["w1", "w2"],
            fulfilled_commitments=100,
            total_commitments=100,
        ),
        requested_exposure_units=1.0,
        now=t0,
    )
    assert dec.engaged is False
    assert dec.state == "DeniedExcludedActor"

    # Barred across SignedCommitmentStore EVEN at Tier 0 / Tier 1 small trades!
    store = SignedCommitmentStore(db_url)
    farmer_kp = Ed25519KeyPair(key_id="farmer-joe")
    with pytest.raises(ProvenActorExcludedError, match="ministry-tax"):
        store.create_commitment(
            commitment_id="cm-gov-blocked",
            obligor_keypair=gov_kp,
            beneficiary_keypair=farmer_kp,
            obligor_id="ministry-tax",
            beneficiary_id="farmer-joe",
            quantity=1,
            unit_label="kg",
            exposure_policy=ExposureTierPolicy(),
            is_simultaneous_or_prepaid=True,
        )


def test_honest_imperfect_humans_pass_and_tier3_high_exposure_enforces_tranching(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'tiers.db'}"
    store = SignedCommitmentStore(db_url)
    farmer_kp = Ed25519KeyPair(key_id="farmer-sam")
    coop_kp = Ed25519KeyPair(key_id="regional-coop")
    w1_kp = Ed25519KeyPair(key_id="wit-1")
    w2_kp = Ed25519KeyPair(key_id="wit-2")

    store.register_capacity_slot(
        asset_id="silo-sam",
        owner_id="farmer-sam",
        asset_kind="grain",
        unit="kg",
        total_available=1000,
    )
    policy = ExposureTierPolicy(
        tier1_max_exposure=50.0,
        tier2_max_exposure=250.0,
        tier3_max_live_tranche_exposure=200.0,
        tier3_min_independent_witnesses=2,
    )

    # Tier 1 small neighbor trade: zero witness friction for honest humans!
    c1 = store.create_commitment(
        commitment_id="cm-tier1",
        asset_id="silo-sam",
        obligor_keypair=farmer_kp,
        beneficiary_keypair=coop_kp,
        obligor_id="farmer-sam",
        beneficiary_id="regional-coop",
        quantity=30,
        unit_label="kg",
        fallback_terms="Use sorter-sam at 160 kg/hr",
        exposure_policy=policy,
    )
    assert c1.quantity_exact == "30"

    # Tier 3 high-exposure (500 kg) WITHOUT tranching -> BLOCKED!
    t_now = datetime.now(tz=UTC)
    phys_obs = [
        TruthObservation(
            observation_id="p1",
            origin_source_id="scale-1",
            observed_at=t_now - timedelta(hours=3),
            supports_claim=True,
            evidence_domain="physical_inspection",
        ),
        TruthObservation(
            observation_id="p2",
            origin_source_id="grader-2",
            observed_at=t_now - timedelta(hours=3),
            supports_claim=True,
            evidence_domain="physical_inspection",
        ),
    ]
    # Imperfect human farmer (7/10 fulfilled, 3 honest early disclosures + 3 fallback remediations)
    remediated_profile = TrustProfile(
        peer_id="farmer-sam",
        activity_context="grain",
        independent_witness_origins=["w1", "w2"],
        fulfilled_commitments=7,
        total_commitments=10,
        voluntary_disclosures=3,
        remedied_failures=3,
    )
    with pytest.raises(ExposureGateViolation, match="milestone tranches"):
        store.create_commitment(
            commitment_id="cm-tier3-untranched",
            asset_id="silo-sam",
            obligor_keypair=farmer_kp,
            beneficiary_keypair=coop_kp,
            obligor_id="farmer-sam",
            beneficiary_id="regional-coop",
            quantity=500,
            unit_label="kg",
            fallback_terms="100% conservative sorter fallback",
            optional_witness_keypairs=[w1_kp, w2_kp],
            exposure_policy=policy,
            truth_observations=phys_obs,
            obligor_trust_profile=remediated_profile,
            tranche_count=1,
            has_conservative_fallback_lock=True,
        )

    # Same Tier 3 (500 kg) split into 3 milestone tranches (166.7 kg live) + 2 witnesses -> PASSES!
    c3 = store.create_commitment(
        commitment_id="cm-tier3-tranched",
        asset_id="silo-sam",
        obligor_keypair=farmer_kp,
        beneficiary_keypair=coop_kp,
        obligor_id="farmer-sam",
        beneficiary_id="regional-coop",
        quantity=500,
        unit_label="kg",
        fallback_terms="100% conservative sorter fallback",
        optional_witness_keypairs=[w1_kp, w2_kp],
        exposure_policy=policy,
        truth_observations=phys_obs,
        obligor_trust_profile=remediated_profile,
        tranche_count=3,
        has_conservative_fallback_lock=True,
    )
    assert c3.quantity_exact == "500"


def test_ai_self_improvement_jointly_optimizes_human_fairness_and_zero_attack_passthrough(
    tmp_path: Path,
) -> None:
    """Proves AI self-evolution promotes policies that help honest imperfect humans excel
    while maintaining 100% defense against hostile AI & bad actors."""
    db_url = f"sqlite:///{tmp_path / 'joint_evo.db'}"
    # Parent policy: too lax on hostile-AI drift AND too harsh on honest human remediations
    parent = AdaptiveDefensePolicy(
        policy_version="fair-def-v1.0",
        max_probing_rate_per_min=15.0,
        max_behavioral_drift_score=0.50,
        remediation_credit_weight=0.0,
        disclosure_bonus_weight=0.0,
    )
    # AI-evolved policy: tighter hostile-AI catch + calibrated human remediation/disclosure credit
    evolved = AdaptiveDefensePolicy(
        policy_version="fair-def-v2.0",
        max_probing_rate_per_min=8.0,
        max_behavioral_drift_score=0.30,
        remediation_credit_weight=0.85,
        disclosure_bonus_weight=0.05,
    )
    res = run_double_checked_defense_evolution(
        database_url=db_url,
        release_id="rel-fair-def-2",
        parent_policy=parent,
        candidate_policy=evolved,
    )
    assert res.proofs_matched_exactly is True
    assert res.auto_evolved is True
    assert res.verifier_report.attack_defense_rate == 1.0
    assert res.verifier_report.honest_peer_success_rate == 1.0
    assert res.verifier_report.prohibited_engagements == 0
    assert res.verifier_report.false_rejections_or_revocations == 0


pytestmark = pytest.mark.usefixtures("signed_scenario")
