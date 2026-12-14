"""Pydantic schemas for SIRI Self-Improvement Protocol 001 (autonomous recursive research)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from siri.feasibility import Review, Study
from siri.pool.schema import HardwareClass

ResearchPillar = Literal[
    "Truth",
    "Trust",
    "Cooperation",
    "Economics",
    "Engineering",
    "Efficiency",
    "Evaluation",
]

PriorityTier = Literal[
    "1_restore_requirement",
    "2_enable_decision",
    "3_marginal_benefit",
    "4_probe_blind_spot",
]

InterventionType = Literal[
    "weights",
    "code",
    "retrieval",
    "routing",
    "guardrail",
    "scheduler",
    "evaluator",
    "diagnostic_probe",
]

ResourcePoolKind = Literal["cpu_hours", "accelerator_hours"]

ProcessingLevel = Literal[0, 1, 2, 3, 4]

CheckpointVerdict = Literal[
    "continue",
    "scale",
    "stop_negative",
    "stop_solved",
    "stop_cap",
    "stop_diminishing",
    "stop_limit",
    "park_waiting",
    "promote",
    "rollback",
]

ExecutionLocality = Literal["local", "remote"]
ConnectionQuality = Literal["lan_high", "wan_good", "constrained_relay", "offline"]


class ResourcePoolLedger(BaseModel):
    """Separate capacity ledger deducting owner reserves, live SLA & verification reserves."""

    pool_kind: ResourcePoolKind
    total_device_hours: float = Field(ge=0.0)
    owner_reserve_hours: float = Field(default=0.0, ge=0.0)
    live_serving_and_fallback_hours: float = Field(default=0.0, ge=0.0)
    verification_reserve_fraction: float = Field(default=0.25, ge=0.0, lt=1.0)
    already_committed_hours: float = Field(default=0.0, ge=0.0)

    @property
    def net_eligible_hours(self) -> float:
        return max(
            0.0,
            self.total_device_hours
            - self.owner_reserve_hours
            - self.live_serving_and_fallback_hours
            - self.already_committed_hours,
        )

    @property
    def reserved_verification_hours(self) -> float:
        return round(self.net_eligible_hours * self.verification_reserve_fraction, 4)

    @property
    def allocatable_experiment_hours(self) -> float:
        return round(
            max(0.0, self.net_eligible_hours - self.reserved_verification_hours),
            4,
        )


class ResourceAllocationCeiling(BaseModel):
    """Strict resource, time, checkpoint, and withdrawal bounds for one experiment increment."""

    device_class: HardwareClass = "laptop"
    resource_pool: ResourcePoolKind = "cpu_hours"
    max_concurrent_workers: int = Field(default=1, ge=1)
    max_memory_gb_per_worker: float = Field(default=8.0, gt=0.0)
    max_device_hours: float = Field(ge=0.0)  # Zero for a recorded pre-allocation stop.
    reserved_verification_hours: float = Field(default=0.0, ge=0.0)
    energy_or_credit_ceiling: float | None = Field(default=None, ge=0.0)
    max_elapsed_seconds: float = Field(default=3600.0, gt=0.0)
    checkpoint_interval_seconds: float = Field(default=900.0, gt=0.0)
    max_stop_delay_ms: float = Field(default=5000.0, gt=0.0)


class MissionOutcomeImpact(BaseModel):
    """Separate non-collapsed mission impact metrics (never silently merged into one scalar)."""

    truthfulness_delta: float | None = None
    calibrated_brier_delta: float | None = None
    modest_hardware_access_delta: float | None = None
    fulfilled_commitments_delta: float | None = None
    energy_wh_delta: float | None = None
    p95_latency_ms_delta: float | None = None
    live_one_minute_sla_rate: float | None = None


class ProblemProposal(BaseModel):
    """Autonomous problem queue entry ranked under Protocol 001 Section 1."""

    problem_id: str
    title: str
    objective: str
    pillars: list[ResearchPillar] = Field(min_length=1)
    priority_tier: PriorityTier
    intervention_type: InterventionType
    current_level: ProcessingLevel = 0
    scarce_pool: ResourcePoolKind = "cpu_hours"
    device_class: HardwareClass = "laptop"
    eligible_cases: int = Field(default=0, ge=0)
    prob_transfer: float = Field(default=0.5, ge=0.0, le=1.0)
    abs_gain_if_transfers: float = Field(default=0.0, ge=0.0, le=1.0)
    gain_uncertainty_low: float = Field(default=0.0, ge=0.0, le=1.0)
    gain_uncertainty_high: float = Field(default=0.0, ge=0.0, le=1.0)
    estimated_next_increment_hours: float = Field(gt=0.0)
    downstream_cycles_affected: int = Field(default=1, ge=1)
    blocked_decisions: list[str] = Field(default_factory=list)
    broken_requirement_detail: str | None = None
    historical_coverage_count: int = Field(default=0, ge=0)
    mission_impact: MissionOutcomeImpact = Field(default_factory=MissionOutcomeImpact)
    awaiting_external_observation: bool = False
    study: Study | None = None

    @property
    def expected_additional_verified_successes(self) -> float:
        return round(
            self.eligible_cases * self.prob_transfer * self.abs_gain_if_transfers,
            4,
        )

    @property
    def expected_return_per_hour(self) -> float:
        return round(
            self.expected_additional_verified_successes / self.estimated_next_increment_hours,
            4,
        )

    @property
    def optimistic_return_per_hour(self) -> float:
        hi = max(self.abs_gain_if_transfers, self.gain_uncertainty_high)
        return round(
            (self.eligible_cases * self.prob_transfer * hi) / self.estimated_next_increment_hours,
            4,
        )

    @property
    def pessimistic_return_per_hour(self) -> float:
        lo = min(self.abs_gain_if_transfers, self.gain_uncertainty_low)
        return round(
            (self.eligible_cases * self.prob_transfer * lo) / self.estimated_next_increment_hours,
            4,
        )


class ResearchDecisionRecord(BaseModel):
    """Accountable Protocol 001 Section 5 research decision record persisted to SQL."""

    decision_id: str
    problem_id: str
    objective: str
    why_now: str
    best_alternative_passed_over: str
    evidence_and_uncertainty: str
    priority_tier: PriorityTier
    intervention_type: InterventionType
    processing_level: ProcessingLevel
    resource_ceilings: ResourceAllocationCeiling
    next_checkpoint: str
    stop_condition: str
    verifier_id: str
    feasibility: Review | None = None
    actual_spend_hours: float = Field(default=0.0, ge=0.0)
    failed_and_verification_spend_hours: float = Field(default=0.0, ge=0.0)
    returned_unused_hours: float = Field(default=0.0, ge=0.0)
    forecast_gain: float | None = None
    measured_gain: float | None = None
    verdict: CheckpointVerdict
    outcome_summary: str
    policy_version: str = "protocol-001-v0.5"
    parent_experiment_id: str | None = None
    mission_impact: MissionOutcomeImpact = Field(default_factory=MissionOutcomeImpact)


class AllocationPlan(BaseModel):
    """Published multi-pool allocation snapshot from one Protocol 001 checkpoint."""

    policy_version: str = "protocol-001-v0.5"
    selected_decisions: list[ResearchDecisionRecord] = Field(default_factory=list)
    concurrent_pools_used: list[ResourcePoolKind] = Field(default_factory=list)
    ranking_reversal_diagnostic_triggered: bool = False
    ranking_reversal_note: str | None = None
    deferred_problem_ids: list[str] = Field(default_factory=list)
    feasibility: dict[str, Review] = Field(default_factory=dict)
    next_reallocation_trigger: str


class CausalIsolationProbeResult(BaseModel):
    """Level-1 diagnostic injecting clean provenance directly to isolate code vs model errors."""

    suite: str
    split: str
    base_accuracy: float
    with_direct_provenance_accuracy: float
    provenance_repair_gain: float
    base_unsupported_accepted: int
    with_direct_provenance_unsupported_accepted: int
    recommended_intervention: Literal["retrieval_or_code_first", "verification_or_weights"]
    rationale: str
    study: Study | None = None


class SubgroupOutcome(BaseModel):
    """Stratified impact slice keeping timeouts, rejections & unfinished tasks in denominator."""

    domain: str
    hardware_class: HardwareClass
    locality: ExecutionLocality
    connection_quality: ConnectionQuality
    total_attempted: int = Field(ge=0)
    completed_and_verified: int = Field(ge=0)
    verified_successes: int = Field(ge=0)
    timed_out_count: int = Field(default=0, ge=0)
    rejected_count: int = Field(default=0, ge=0)
    unreachable_count: int = Field(default=0, ge=0)
    unfinished_count: int = Field(default=0, ge=0)
    within_one_minute_sla_count: int = Field(default=0, ge=0)
    sampling_probability: float = Field(default=1.0, gt=0.0, le=1.0)
    baseline_success_rate: float = Field(ge=0.0, le=1.0)
    # Paired metrics on the same independently resolved subgroup, baseline then candidate.
    paired_brier: tuple[float, float] | None = None
    paired_false_support: tuple[float, float] | None = None
    paired_valid_support: tuple[float, float] | None = None

    @property
    def evidence_regressions(self) -> list[str]:
        reasons = []
        for name, pair in (
            ("brier", self.paired_brier),
            ("false_support", self.paired_false_support),
            ("valid_support", self.paired_valid_support),
        ):
            if pair is None:
                continue
            if self.total_attempted <= 0 or any(not 0 <= v <= 1 for v in pair):
                raise ValueError("Invalid paired subgroup measurement")
            if pair[1] < pair[0] if name == "valid_support" else pair[1] > pair[0]:
                reasons.append(name)
        return reasons

    mean_energy_wh: float | None = None
    p95_latency_ms: float | None = None

    @property
    def strict_success_rate(self) -> float:
        """Success rate with timed-out, rejected, unreachable & unfinished in denominator."""
        if self.total_attempted <= 0:
            return 0.0
        return round(self.verified_successes / self.total_attempted, 4)

    @property
    def delta_vs_baseline(self) -> float:
        return round(self.strict_success_rate - self.baseline_success_rate, 4)

    @property
    def one_minute_sla_rate(self) -> float:
        if self.total_attempted <= 0:
            return 1.0
        return round(self.within_one_minute_sla_count / self.total_attempted, 4)


class StratifiedNetworkImpact(BaseModel):
    """Network-wide impact report exposing both workload-weighted and equal-domain views."""

    candidate_version: str
    baseline_version: str
    total_attempted: int
    total_non_completed_in_denominator: int
    workload_weighted_success_rate: float
    workload_weighted_baseline_rate: float
    workload_weighted_delta: float
    equal_domain_success_rate: float
    equal_domain_baseline_rate: float
    equal_domain_delta: float
    overall_one_minute_sla_rate: float
    subgroups: list[SubgroupOutcome] = Field(default_factory=list)
    regressed_subgroups: list[str] = Field(default_factory=list)
    missing_coverage_domains: list[str] = Field(default_factory=list)
    hides_subgroup_regression: bool = False
    rollback_triggered: bool = False
    rollback_reason: str | None = None


class EvaluatorMetaValidationResult(BaseModel):
    """Result of testing a proposed scoring judge against external ground-truth signals."""

    candidate_judge_version: str
    incumbent_judge_version: str
    proposing_model_id: str
    seeded_fault_detection_rate_incumbent: float
    seeded_fault_detection_rate_candidate: float
    memorization_detection_rate_incumbent: float
    memorization_detection_rate_candidate: float
    delayed_outcome_agreement_incumbent: float
    delayed_outcome_agreement_candidate: float
    disagreement_count: int
    retroactive_credit_blocked: bool = True
    promoted: bool
    reason: str


class ArmOutcomeRecord(BaseModel):
    """Result of one isolated arm in the matched-checkpoint M0-vs-M1 recursive experiment."""

    arm_name: Literal["parent_m0_arm", "child_m1_arm"]
    researcher_model_ref: str
    starting_checkpoint_ref: str
    researcher_qualified: bool
    researcher_qualification_parse_rate: float
    discovery_calls_charged: int
    failed_and_verify_calls_charged: int
    total_arm_calls: int
    budget_limit_calls: int
    meta_held_out_accuracy: float
    meta_held_out_unsupported_accepted: int
    meta_held_out_supported_resolution_rate: float
    meta_held_out_composite: float


class MatchedCheckpointRecursiveResult(BaseModel):
    """Protocol 001 First Recursive Experiment comparing M0 vs M1 from same checkpoint."""

    suite: str
    starting_checkpoint_ref: str
    meta_held_out_sha256: str
    budget_calls_per_arm: int
    parent_m0_end_user_accuracy: float
    child_m1_end_user_accuracy: float
    end_user_model_improved: bool
    completed_generation_m0_m1_m2: bool
    parent_arm: ArmOutcomeRecord
    child_arm: ArmOutcomeRecord
    researcher_accuracy_delta: float
    researcher_composite_delta: float
    researcher_improvement_verdict: Literal[
        "demonstrated_researcher_gain", "inconclusive", "regression"
    ]
    verdict_reason: str


class AllocatorComparisonReport(BaseModel):
    """Protocol 001 Section 5 test: Protocol 001 allocator vs naive equal-split baseline."""

    horizon_label: str
    is_simulation: bool
    total_budget_hours: float
    protocol_001_expected_verified_successes: float
    equal_split_expected_verified_successes: float
    net_verified_success_gain: float
    protocol_001_selected_ids: list[str] = Field(default_factory=list)
    equal_split_selected_ids: list[str] = Field(default_factory=list)
    protocol_001_outperforms_baseline: bool
    verdict_note: str
