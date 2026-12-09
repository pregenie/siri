"""4-Tier Graduated Exposure Policy & Milestone Tranching (AI-evolvable fairness + safety).

Allows honest, imperfect humans to participate and excel smoothly across all scales while
mechanically barring proven untruthful, untrustworthy, usurious, fractional, or coercive
actors (including banks and governments) at every tier:
- Tier 0 (Simultaneous / Prepaid): Zero deferred risk; proven bad actors still barred.
- Tier 1 (Small Local Neighbor): Mutual Ed25519 + 1:1 local capacity lock (witnesses optional).
- Tier 2 (Community / Multilateral Offset): Calibrated Truth + Trust dual-gate.
- Tier 3 (High-Exposure / Regional / Cross-Shard): Full Truth + Trust + 100% conservative
  fallback/co-commitment + milestone tranching + independent threshold witnesses.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from siri.crypto_gate.exclusion import ProvenExclusionRegistry
from siri.crypto_gate.schema import AdaptiveDefensePolicy, TrustProfile, TruthObservation
from siri.crypto_gate.state_machine import evaluate_trust_gate, evaluate_truth_gate
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import utc_now

ExposureTier = Literal[
    "tier0_simultaneous",
    "tier1_local_neighbor",
    "tier2_community_offset",
    "tier3_high_exposure",
]


class ExposureGateViolation(PermissionError):
    """Raised when a Tier 2 or Tier 3 commitment fails Truth, Trust, fallback, or tranching."""


class ExposureTierPolicy(BaseModel):
    """Evolvable graduated exposure thresholds so AI self-improvement tunes fairness + safety."""

    policy_version: str = "exposure-v1.0"
    tier1_max_exposure: float = Field(default=50.0, gt=0.0)
    tier2_max_exposure: float = Field(default=250.0, gt=0.0)
    tier3_max_live_tranche_exposure: float = Field(default=200.0, gt=0.0)
    tier3_min_independent_witnesses: int = Field(default=2, ge=1)
    defense_policy: AdaptiveDefensePolicy = Field(
        default_factory=lambda: AdaptiveDefensePolicy(policy_version="defense-fair-v1.0")
    )


class ExposureGateDecision(BaseModel):
    """Auditable decision classifying a commitment's exposure tier and gate outcome."""

    tier: ExposureTier
    allowed: bool
    reason: str
    exposure_units: float
    tranche_size_units: float
    policy_version: str


def classify_exposure_tier(
    *,
    exposure_units: float,
    is_simultaneous_or_prepaid: bool,
    is_multilateral_or_cross_shard: bool,
    policy: ExposureTierPolicy,
) -> ExposureTier:
    """Assign commitment to Tier 0, 1, 2, or 3 based on actual deferred blast radius."""
    if is_simultaneous_or_prepaid or exposure_units <= 0.0:
        return "tier0_simultaneous"
    if exposure_units > policy.tier2_max_exposure:
        return "tier3_high_exposure"
    if is_multilateral_or_cross_shard or exposure_units > policy.tier1_max_exposure:
        return "tier2_community_offset"
    return "tier1_local_neighbor"


def evaluate_commitment_exposure(
    *,
    exclusions: ProvenExclusionRegistry,
    obligor_id: str,
    beneficiary_id: str,
    obligor_pubkey_hex: str | None = None,
    beneficiary_pubkey_hex: str | None = None,
    exposure_units: float,
    policy: ExposureTierPolicy,
    is_simultaneous_or_prepaid: bool = False,
    is_multilateral_or_cross_shard: bool = False,
    truth_observations: Sequence[TruthObservation] = (),
    obligor_trust_profile: TrustProfile | None = None,
    tranche_count: int = 1,
    has_conservative_fallback_lock: bool = False,
    independent_witness_count: int = 0,
    now: datetime | None = None,
) -> ExposureGateDecision:
    """Evaluate 4-tier graduated exposure rules + universal Proven Exclusion bar."""
    ts = now or utc_now()
    tranches = max(1, tranche_count)
    tranche_size = round(exposure_units / tranches, 4)
    tier = classify_exposure_tier(
        exposure_units=exposure_units,
        is_simultaneous_or_prepaid=is_simultaneous_or_prepaid,
        is_multilateral_or_cross_shard=is_multilateral_or_cross_shard,
        policy=policy,
    )

    # UNIVERSAL BAR (Tiers 0-3): Proven untruthful/usurious/coercive actors (incl. banks/govs)
    exclusions.assert_not_excluded(actor_id=obligor_id, actor_pubkey_hex=obligor_pubkey_hex)
    exclusions.assert_not_excluded(
        actor_id=beneficiary_id, actor_pubkey_hex=beneficiary_pubkey_hex
    )

    if tier in {"tier0_simultaneous", "tier1_local_neighbor"}:
        return ExposureGateDecision(
            tier=tier,
            allowed=True,
            reason=f"{tier}_approved_mutual_consent_and_clean_record",
            exposure_units=exposure_units,
            tranche_size_units=tranche_size,
            policy_version=policy.policy_version,
        )

    # Tier 2 & Tier 3 require calibrated Truth + Trust dual-gating
    truth_ok, _, truth_reason = evaluate_truth_gate(
        observations=truth_observations,
        policy=policy.defense_policy,
        now=ts,
    )
    if not truth_ok:
        raise ExposureGateViolation(f"{tier} Truth gate failed: {truth_reason}")

    if obligor_trust_profile is None:
        raise ExposureGateViolation(f"{tier} requires obligor_trust_profile for Trust gate.")

    # For Tier 3, evaluate Trust against per-tranche live exposure (tranching lowers live risk!)
    effective_exposure = tranche_size if tier == "tier3_high_exposure" else exposure_units
    trust_ok, _, trust_reason = evaluate_trust_gate(
        profile=obligor_trust_profile,
        requested_exposure_units=effective_exposure,
        policy=policy.defense_policy,
    )
    if not trust_ok:
        raise ExposureGateViolation(f"{tier} Trust gate failed: {trust_reason}")

    if tier == "tier3_high_exposure":
        if not has_conservative_fallback_lock:
            raise ExposureGateViolation(
                "Tier 3 high-exposure commitments require 100% upfront conservative fallback "
                "lock or consenting peer co-commitment."
            )
        if tranche_size > policy.tier3_max_live_tranche_exposure:
            raise ExposureGateViolation(
                f"Tier 3 live tranche exposure ({tranche_size}) exceeds bound "
                f"({policy.tier3_max_live_tranche_exposure}); split into milestone tranches."
            )
        if independent_witness_count < policy.tier3_min_independent_witnesses:
            raise ExposureGateViolation(
                f"Tier 3 requires >= {policy.tier3_min_independent_witnesses} independent "
                f"witnesses (got {independent_witness_count})."
            )

    return ExposureGateDecision(
        tier=tier,
        allowed=True,
        reason=f"{tier}_approved_truth_trust_and_risk_bounds",
        exposure_units=exposure_units,
        tranche_size_units=tranche_size,
        policy_version=policy.policy_version,
    )


def check_graduated_exposure_fsm_spec() -> FormalCheckReport:
    """Bounded formal proof: excluded actors barred at all tiers; Tier 3 enforces tranching.

    State tuple: (decision, actor_excluded, tier, tier3_controls_ok)
    """
    initial: Hashable = ("Evaluating", False, 0, False)
    events = [
        "mark_actor_proven_excluded",
        "select_tier1_neighbor",
        "select_tier3_high_exposure",
        "attach_tranching_fallback_witnesses",
        "admit",
        "deny",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        dec, excl, tier, t3_ok = state
        if dec != "Evaluating":
            return None
        if event == "mark_actor_proven_excluded" and not excl:
            return ("Evaluating", True, tier, t3_ok)
        if event == "select_tier1_neighbor" and tier == 0:
            return ("Evaluating", excl, 1, t3_ok)
        if event == "select_tier3_high_exposure" and tier == 0:
            return ("Evaluating", excl, 3, t3_ok)
        if event == "attach_tranching_fallback_witnesses" and tier == 3 and not t3_ok:
            return ("Evaluating", excl, 3, True)
        if event == "admit":
            if excl:
                return None
            if tier == 3 and not t3_ok:
                return None
            return ("Admitted", excl, tier, t3_ok)
        if event == "deny":
            return ("Denied", excl, tier, t3_ok)
        return None

    return check_bounded_fsm(
        spec_name="siri_graduated_4tier_exposure_and_exclusion_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "excluded_actor_never_admitted_any_tier": lambda s: (
                isinstance(s, tuple) and (s[0] != "Admitted" or not bool(s[1]))
            ),
            "tier3_requires_tranching_fallback_and_witnesses": lambda s: (
                isinstance(s, tuple) and (s[0] != "Admitted" or s[2] != 3 or bool(s[3]))
            ),
        },
        terminal_states={
            ("Admitted", False, 0, False),
            ("Admitted", False, 1, False),
            ("Admitted", False, 3, True),
            ("Denied", False, 0, False),
            ("Denied", True, 0, False),
            ("Denied", True, 1, False),
            ("Denied", True, 3, False),
            ("Denied", True, 3, True),
            ("Denied", False, 1, False),
            ("Denied", False, 3, False),
            ("Denied", False, 3, True),
        },
        max_depth=6,
        assumptions=[
            "Proven exclusions require >=2 independent non-AI corroborating origins.",
            "Zero bank or government exemptions exist at any tier (0-3).",
        ],
    )
