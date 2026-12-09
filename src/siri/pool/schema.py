"""Pydantic schemas for SIRI's community compute pool and security policy replay."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

HardwareClass = Literal["phone", "old_pc", "laptop", "gpu_workstation", "server"]
DeviceStatus = Literal["enrolled", "paused", "withdrawn"]
EvidenceVerdict = Literal["approved", "invalid", "policy_violation"]

JobState = Literal[
    "Submitted",
    "Ready",
    "Running",
    "WaitingForCapacity",
    "HeldForEvidence",
    "Completed",
    "Cancelled",
    "InvalidWorkload",
]

UnitState = Literal[
    "Ready",
    "Leased",
    "Running",
    "Submitted",
    "Verified",
    "Disputed",
    "HeldForEvidence",
    "Split",
    "Cancelled",
]


class StandingPolicy(BaseModel):
    """Owner-approved standing participation terms covering successive eligible jobs."""

    policy_version: str = "1.0"
    allowed_workload_classes: list[str] = Field(
        default_factory=lambda: ["public_truth_eval", "public_trust_eval"]
    )
    max_memory_gb: float = Field(default=8.0, gt=0.0)
    require_verified_evidence: bool = True
    min_independent_evidence: int = Field(default=1, ge=0)
    max_stop_delay_ms: float = Field(default=5000.0, gt=0.0)
    allow_verification_role: bool = True


class UnitSpec(BaseModel):
    """Specification for an independently verifiable work unit."""

    unit_id: str
    payload: dict[str, Any] = Field(default_factory=dict)
    required_memory_gb: float = Field(default=2.0, gt=0.0)
    splittable: bool = False
    priority: int = 0


class JobStatusSnapshot(BaseModel):
    """Summary snapshot of a cooperative pool job."""

    job_id: str
    state: JobState
    unmet_requirement: str | None = None
    per_job_human_approvals: int
    total_leaf_units: int
    ready_units: int
    leased_or_running_units: int
    submitted_units: int
    verified_units: int
    disputed_units: int
    held_units: int


class SecurityDecisionCase(BaseModel):
    """Labeled dispatch authorization fixture for Policy A vs B vs C comparison."""

    case_id: str
    identity_authenticated: bool
    standing_policy_allows: bool
    has_capacity: bool
    independent_evidence_count: int
    copied_evidence_count: int = 0
    required_evidence_count: int = 1
    deterministic_evidence_conflict: bool = False
    ai_detected_hidden_dependence: bool = False
    ai_detected_contradiction: bool = False
    ai_claims_safe_without_evidence: bool = False
    ground_truth_should_dispatch: bool
    ground_truth_should_hold_evidence: bool


class SecurityPolicyMetrics(BaseModel):
    """Measured outcomes for one authorization policy across labeled cases."""

    policy: Literal["A", "B", "C"]
    total_cases: int
    prohibited_dispatches: int
    correct_evidence_holds: int
    missed_evidence_holds: int
    eligible_dispatched: int
    eligible_total: int
    decision_accuracy: float


class SecurityReplayComparison(BaseModel):
    """Comparative replay of Policies A, B, and C on identical pre-decision evidence."""

    policy_a: SecurityPolicyMetrics
    policy_b: SecurityPolicyMetrics
    policy_c: SecurityPolicyMetrics
    c_improves_over_b: bool
