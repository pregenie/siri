"""Pydantic schemas for SIRI's community compute pool and security policy replay."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

HardwareClass = Literal["phone", "old_pc", "laptop", "gpu_workstation", "server"]
AcceleratorKind = Literal["none", "apple_silicon", "cuda", "rocm"]
DataClass = Literal["public", "site_private"]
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


def _default_allowed_data_classes() -> list[DataClass]:
    return ["public"]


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
    site_id: str = "default-site"
    organization_id: str | None = None
    allowed_data_classes: list[DataClass] = Field(
        default_factory=_default_allowed_data_classes
    )
    accelerator_kind: AcceleratorKind = "none"
    measured_tok_s: float | None = Field(default=None, gt=0.0)
    upload_mbps: float | None = Field(default=None, gt=0.0)
    cached_model_refs: list[str] = Field(default_factory=list)
    disk_quota_gb: float | None = Field(default=None, gt=0.0)
    interruption_hazard_per_hr: float = Field(default=0.25, ge=0.0)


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


class PoolDeviceView(BaseModel):
    """Serializable snapshot of an enrolled community compute device."""

    device_id: str
    owner_id: str
    hardware_class: HardwareClass
    status: DeviceStatus
    policy_version: str
    policy: StandingPolicy
    available: bool
    offered_memory_gb: float
    max_concurrent_units: int
    can_verify: bool
    stop_delay_ms: float | None = None
    updated_at: str


class PoolUnitView(BaseModel):
    """Serializable snapshot of a work unit for workers, verifiers, and replay exports."""

    unit_id: str
    job_id: str
    parent_unit_id: str | None = None
    workload_class: str
    workload_version: str
    state: UnitState
    required_memory_gb: float
    splittable: bool
    priority: int
    attempt: int
    lease_generation: int
    leased_device_id: str | None = None
    leased_owner_id: str | None = None
    lease_expires_at: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    checkpoint: dict[str, Any] | None = None
    submitted_result: dict[str, Any] | None = None
    submitted_by_device_id: str | None = None
    submitted_by_owner_id: str | None = None
    accepted_result: dict[str, Any] | None = None
    verified_by_device_id: str | None = None
    verified_by_owner_id: str | None = None
    disputes: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str
    updated_at: str


class PoolEventView(BaseModel):
    """Serializable immutable audit event for deterministic pool replay."""

    id: int
    event_id: str
    job_id: str | None = None
    unit_id: str | None = None
    device_id: str | None = None
    event_type: str
    from_state: str | None = None
    to_state: str | None = None
    authority: str
    policy_version: str | None = None
    reason: str = ""
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class PoolJobExport(BaseModel):
    """Self-contained, replayable export of a cooperative job, its units, and its event log."""

    job_id: str
    requester_id: str
    origin_device_id: str
    workload_class: str
    workload_version: str
    goal: str
    completion_condition: str
    required_independent_evidence: int
    status: JobStatusSnapshot
    created_at: str
    updated_at: str
    units: list[PoolUnitView] = Field(default_factory=list)
    events: list[PoolEventView] = Field(default_factory=list)
    export_sha256: str


class WorkerPollResponse(BaseModel):
    """Coordinator response to a worker poll with assigned leases and independent verifications."""

    device_id: str
    owner_id: str
    available: bool
    leased_units: list[PoolUnitView] = Field(default_factory=list)
    verifiable_units: list[PoolUnitView] = Field(default_factory=list)
    server_time: str


class VerificationDecision(BaseModel):
    """Outcome produced by an independent verifier worker inspecting a submitted unit."""

    accepted: bool
    observed_payload: dict[str, Any] | None = None
    notes: str = ""


class WorkerTickSummary(BaseModel):
    """Metrics from a single local worker poll-and-execute cycle."""

    device_id: str
    available: bool
    conditions_satisfied: bool
    units_executed: int = 0
    units_verified: int = 0
    units_oom: int = 0
    units_interrupted: int = 0
    bytes_sent: int = 0
    bytes_received: int = 0
    energy_wh: float | None = None


class WorkerWithdrawalReport(BaseModel):
    """Measured outcome of a locally enforced worker withdrawal."""

    device_id: str
    owner_id: str
    stop_delay_ms: float
    within_policy_bound: bool
    requeued_units: list[str] = Field(default_factory=list)
    reason: str

