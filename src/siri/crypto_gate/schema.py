"""Schemas for dual-gated Truth & Trust cryptographic engagement and evolving defense policies."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from siri.crypto_gate.primitives import SignedEnvelope

EngagementState = Literal[
    "Requested",
    "Engaged",
    "DeniedTruth",
    "DeniedTrust",
    "DeniedExcludedActor",
    "HeldForEvidence",
    "Revoked",
    "Expired",
]

EvidenceDomain = Literal["digital_telemetry", "physical_inspection"]


class TruthObservation(BaseModel):
    """Independent observation supporting or contradicting an engagement claim."""

    observation_id: str
    origin_source_id: str
    observed_at: datetime
    supports_claim: bool
    contradicts_claim: bool = False
    ai_only_opinion: bool = False
    evidence_domain: EvidenceDomain = "digital_telemetry"


class TrustProfile(BaseModel):
    """Context-scoped witnessed commitment reliability (never a global moral score)."""

    peer_id: str
    activity_context: str
    independent_witness_origins: list[str] = Field(default_factory=list)
    fulfilled_commitments: int = Field(default=0, ge=0)
    total_commitments: int = Field(default=0, ge=0)
    voluntary_disclosures: int = Field(default=0, ge=0)
    remedied_failures: int = Field(default=0, ge=0)
    unresolved_disputes: int = Field(default=0, ge=0)
    is_newcomer: bool = False
    counted_successes: int = Field(default=0, ge=0)
    history_days: int = Field(default=0, ge=0)
    active_days: int = Field(default=0, ge=0)
    counterparties: int = Field(default=0, ge=0)
    demonstrated_units: float = Field(default=0, ge=0, allow_inf_nan=False)


class AdaptiveDefensePolicy(BaseModel):
    """Evolvable participation, duration, and automatic revocation policy.

    Audited crypto primitives, zero institutional exemptions, and the Truth AND Trust
    coexistence invariant remain locked; these parameters continuously self-evolve so
    honest imperfect humans excel while proven untruthful/untrustworthy/coercive actors
    (including hostile AI, banks, and governments) are barred.
    """

    policy_version: str
    # Truth gate parameters (distinct freshness bounds for digital vs physical inspections)
    min_independent_truth_observations: int = Field(default=2, ge=1)
    max_evidence_age_s: float = Field(default=300.0, gt=0.0)
    max_physical_evidence_age_s: float = Field(default=86400.0, gt=0.0)
    # Trust gate & human-fairness parameters (evolvable!)
    min_independent_trust_witnesses: int = Field(default=2, ge=1)
    min_fulfillment_rate: float = Field(default=0.85, ge=0.0, le=1.0)
    remediation_credit_weight: float = Field(default=0.85, ge=0.0, le=1.0)
    disclosure_bonus_weight: float = Field(default=0.05, ge=0.0, le=0.25)
    max_unresolved_disputes: int = Field(default=0, ge=0)
    max_bounded_disputes: int = Field(default=1, ge=0)
    dispute_bounded_exposure_cap: float = Field(default=25.0, ge=0.0)
    newcomer_max_exposure_units: float = Field(default=10.0, ge=0.0)
    newcomer_step_bonus_units: float = Field(default=5.0, ge=0.0)
    # Adaptive duration parameters (computed dynamically per session, never hardcoded globally)
    base_duration_s: float = Field(default=120.0, gt=0.0)
    max_duration_s: float = Field(default=3600.0, gt=0.0)
    min_duration_s: float = Field(default=30.0, gt=0.0)
    trust_depth_bonus_s_per_commitment: float = Field(default=15.0, ge=0.0)
    exposure_shrink_factor: float = Field(default=0.02, ge=0.0)
    newcomer_duration_cap_s: float = Field(default=90.0, gt=0.0)
    # Automatic revocation thresholds
    max_probing_rate_per_min: float = Field(default=12.0, gt=0.0)
    max_behavioral_drift_score: float = Field(default=0.45, ge=0.0, le=1.0)
    revoke_on_receipt_mutation: bool = True
    revoke_on_new_contradiction: bool = True
    revoke_on_shared_origin_burst: bool = True


class LiveSessionTelemetry(BaseModel):
    """Runtime behavioral and evidentiary telemetry checked for automatic revocation."""

    elapsed_s: float = Field(ge=0.0)
    evidence_age_s: float = Field(ge=0.0)
    probing_requests_per_min: float = Field(default=0.0, ge=0.0)
    behavioral_drift_score: float = Field(default=0.0, ge=0.0, le=1.0)
    receipt_mutation_detected: bool = False
    new_contradiction_detected: bool = False
    shared_origin_burst_detected: bool = False


class EngagementDecision(BaseModel):
    """Auditable outcome of a dual-gated Truth & Trust cryptographic engagement request."""

    session_id: str
    state: EngagementState
    engaged: bool
    signature_valid: bool
    truth_passed: bool
    trust_passed: bool
    independent_truth_count: int
    independent_trust_witness_count: int
    adaptive_duration_s: float = 0.0
    policy_version: str
    reason: str
    capability_envelope: SignedEnvelope | None = None
    intent: dict[str, Any] | None = None


class RevocationCheckOutcome(BaseModel):
    """Outcome of automatic mid-session revocation evaluation."""

    session_id: str
    state: EngagementState
    revoked_or_expired: bool
    triggered_rules: list[str] = Field(default_factory=list)
    exposure_window_s: float
