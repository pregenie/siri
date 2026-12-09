"""SIRI Truth-and-Trust Dual-Gated Cryptographic Engagement & Self-Evolving Defense."""

from siri.crypto_gate.evolution import (
    AdversarialScenario,
    DefensePolicyEvalReport,
    DoubleCheckedEvolutionResult,
    build_sealed_adversarial_suite,
    evaluate_defense_policy_independently,
    run_double_checked_defense_evolution,
)
from siri.crypto_gate.exclusion import (
    ActorCategory,
    ExclusionEntryView,
    InsufficientExclusionProofError,
    ProvenActorExcludedError,
    ProvenExclusionRegistry,
    ViolationKind,
)
from siri.crypto_gate.primitives import (
    DualGateCoexistenceViolation,
    Ed25519KeyPair,
    SignedEnvelope,
    WitnessShare,
    reconstruct_dual_gate_secret,
    split_dual_gate_secret,
    verify_signed_envelope,
)
from siri.crypto_gate.schema import (
    AdaptiveDefensePolicy,
    EngagementDecision,
    EngagementState,
    LiveSessionTelemetry,
    RevocationCheckOutcome,
    TrustProfile,
    TruthObservation,
)
from siri.crypto_gate.state_machine import (
    CryptoEngagementMachine,
    check_crypto_engagement_fsm_spec,
    compute_adaptive_duration,
    evaluate_trust_gate,
    evaluate_truth_gate,
)

__all__ = [
    "ActorCategory",
    "AdaptiveDefensePolicy",
    "AdversarialScenario",
    "CryptoEngagementMachine",
    "DefensePolicyEvalReport",
    "DoubleCheckedEvolutionResult",
    "DualGateCoexistenceViolation",
    "Ed25519KeyPair",
    "EngagementDecision",
    "EngagementState",
    "ExclusionEntryView",
    "InsufficientExclusionProofError",
    "LiveSessionTelemetry",
    "ProvenActorExcludedError",
    "ProvenExclusionRegistry",
    "RevocationCheckOutcome",
    "SignedEnvelope",
    "TrustProfile",
    "TruthObservation",
    "ViolationKind",
    "WitnessShare",
    "build_sealed_adversarial_suite",
    "check_crypto_engagement_fsm_spec",
    "compute_adaptive_duration",
    "evaluate_defense_policy_independently",
    "evaluate_trust_gate",
    "evaluate_truth_gate",
    "reconstruct_dual_gate_secret",
    "run_double_checked_defense_evolution",
    "split_dual_gate_secret",
    "verify_signed_envelope",
]
