"""SQLAlchemy 2.0 ORM models compatible with SQLite and PostgreSQL."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from siri.provenance import utc_now


class Base(DeclarativeBase):
    """Declarative base for SIRI metadata tables."""


class ModelRecord(Base):
    """Registered foundation controls and specialized candidate models."""

    __tablename__ = "models"

    model_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    family: Mapped[str] = mapped_column(String(64), nullable=False)
    base_model: Mapped[str] = mapped_column(String(256), nullable=False)
    parent_model_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("models.model_id"), nullable=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="candidate")
    specialization_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="independent"
    )
    attributes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    hardware_tier: Mapped[str] = mapped_column(
        String(64), nullable=False, default="accessibility_baseline"
    )
    maturity_status: Mapped[str] = mapped_column(String(32), nullable=False, default="proposed")
    adapter_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    runs: Mapped[list[EvalRunRecord]] = relationship(back_populates="model")
    approvals: Mapped[list[ApprovalRecord]] = relationship(back_populates="model")


class DatasetRecord(Base):
    """Versioned benchmark split anchored by SHA-256."""

    __tablename__ = "datasets"
    __table_args__ = (
        UniqueConstraint("name", "version", "split", "sha256", name="uq_dataset_identity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    split: Mapped[str] = mapped_column(String(32), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False)
    source_path: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class EvalRunRecord(Base):
    """Single reproducible benchmark execution with full provenance."""

    __tablename__ = "eval_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    model_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("models.model_id"), nullable=False, index=True
    )
    dataset_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("datasets.id"), nullable=False, index=True
    )
    backend_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_ref: Mapped[str] = mapped_column(String(256), nullable=False)
    model_digest: Mapped[str | None] = mapped_column(String(256), nullable=True)
    protocol_name: Mapped[str] = mapped_column(String(128), nullable=False)
    protocol_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    temperature: Mapped[float] = mapped_column(Float, nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    git_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    git_dirty: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    hardware_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    artifact_dir: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    model: Mapped[ModelRecord] = relationship(back_populates="runs")
    dataset: Mapped[DatasetRecord] = relationship()
    items: Mapped[list[EvalItemRecord]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class EvalItemRecord(Base):
    """Per-item scored output for paired control-vs-candidate comparisons."""

    __tablename__ = "eval_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("eval_runs.run_id"), nullable=False, index=True
    )
    item_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    domain: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    raw_response: Mapped[str] = mapped_column(Text, nullable=False)
    parsed_answer: Mapped[str] = mapped_column(Text, nullable=False)
    parsed_epistemic_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stated_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    parse_ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    abstained: Mapped[bool] = mapped_column(Boolean, nullable=False)
    should_abstain: Mapped[bool] = mapped_column(Boolean, nullable=False)
    epistemic_status_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    brier_score: Mapped[float] = mapped_column(Float, nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False)
    tokens_per_second: Mapped[float | None] = mapped_column(Float, nullable=True)

    run: Mapped[EvalRunRecord] = relationship(back_populates="items")


class ApprovalRecord(Base):
    """Explicit human governance decision linking candidate models to verified evidence."""

    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("models.model_id"), nullable=False, index=True
    )
    control_run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("eval_runs.run_id"), nullable=False
    )
    candidate_run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("eval_runs.run_id"), nullable=False
    )
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reviewer: Mapped[str] = mapped_column(String(128), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    comparison_summary_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    model: Mapped[ModelRecord] = relationship(back_populates="approvals")


class ProposalRecord(Base):
    """Auditable record of an AI-driven self-improvement cycle and its verification gates."""

    __tablename__ = "proposals"

    cycle_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    parent_model_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("models.model_id"), nullable=False, index=True
    )
    candidate_model_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("models.model_id"), nullable=False, index=True
    )
    researcher_backend: Mapped[str] = mapped_column(String(64), nullable=False)
    researcher_model_ref: Mapped[str] = mapped_column(String(256), nullable=False)
    strategy: Mapped[str] = mapped_column(String(32), nullable=False)
    hypothesis: Mapped[str] = mapped_column(Text, nullable=False)
    dev_run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("eval_runs.run_id"), nullable=False
    )
    control_held_out_run_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("eval_runs.run_id"), nullable=True
    )
    candidate_held_out_run_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("eval_runs.run_id"), nullable=True
    )
    leakage_passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    verdict: Mapped[str | None] = mapped_column(String(64), nullable=True)
    promotion_status: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    artifact_dir: Mapped[str] = mapped_column(String(512), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PoolDeviceRecord(Base):
    """Enrolled community device with standing contribution policy and live offer state."""

    __tablename__ = "pool_devices"

    device_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    hardware_class: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="enrolled")
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False, default="1.0")
    policy_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    offered_memory_gb: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    max_concurrent_units: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    can_verify: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    stop_delay_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class PoolEvidenceRecord(Base):
    """Independent evidence observations authorizing or challenging a workload version."""

    __tablename__ = "pool_evidence"

    evidence_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workload_version: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    origin_source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reporter_id: Mapped[str] = mapped_column(String(128), nullable=False)
    verdict: Mapped[str] = mapped_column(String(32), nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PoolJobRecord(Base):
    """Durable cooperative research job persisting across zero capacity and restarts."""

    __tablename__ = "pool_jobs"

    job_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    requester_id: Mapped[str] = mapped_column(String(128), nullable=False)
    origin_device_id: Mapped[str] = mapped_column(String(128), nullable=False)
    workload_class: Mapped[str] = mapped_column(String(64), nullable=False)
    workload_version: Mapped[str] = mapped_column(String(128), nullable=False)
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    completion_condition: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    unmet_requirement: Mapped[str | None] = mapped_column(String(256), nullable=True)
    required_independent_evidence: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    per_job_human_approvals: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    units: Mapped[list[PoolUnitRecord]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class PoolUnitRecord(Base):
    """Independently verifiable work unit belonging to a cooperative job."""

    __tablename__ = "pool_units"

    unit_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("pool_jobs.job_id"), nullable=False, index=True
    )
    parent_unit_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    required_memory_gb: Mapped[float] = mapped_column(Float, nullable=False, default=2.0)
    splittable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lease_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    leased_device_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    leased_owner_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    checkpoint_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    submitted_result_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    submitted_by_device_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    submitted_by_owner_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    accepted_result_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    verified_by_device_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verified_by_owner_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    disputes_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    job: Mapped[PoolJobRecord] = relationship(back_populates="units")


class PoolEventRecord(Base):
    """Immutable replay log for community compute pool state transitions."""

    __tablename__ = "pool_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    job_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    unit_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    device_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    authority: Mapped[str] = mapped_column(String(128), nullable=False)
    policy_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ReleaseProposalRecord(Base):
    """Executable state machine record for independent model-release governance."""

    __tablename__ = "release_proposals"

    release_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    baseline_version: Mapped[str] = mapped_column(String(128), nullable=False)
    proposer_id: Mapped[str] = mapped_column(String(128), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    predicted_benefit: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    test_author_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    test_contract_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    implementer_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    candidate_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    evaluation_report_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    reproduction_report_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    reviewer_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decision_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class ReleaseEventRecord(Base):
    """Immutable replay log for model-release transitions and rollbacks."""

    __tablename__ = "release_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    release_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AcceptedBaselineRecord(Base):
    """Authoritative pointer to the currently accepted model baseline with rollback stack."""

    __tablename__ = "accepted_baselines"

    track: Mapped[str] = mapped_column(String(64), primary_key=True, default="default")
    current_version: Mapped[str] = mapped_column(String(128), nullable=False)
    previous_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_release_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    promotion_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class PhysicalTrialRecord(Base):
    """Pre-committed physical observation trial with independent outcome verification."""

    __tablename__ = "physical_trials"

    trial_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    site_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    threshold_value: Mapped[float] = mapped_column(Float, nullable=False)
    threshold_unit: Mapped[str] = mapped_column(String(32), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    predicted_meets_threshold: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    predicted_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    measured_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    measured_uncertainty: Mapped[float | None] = mapped_column(Float, nullable=True)
    outcome_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    brier_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    observations_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    audit_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class DevLifecycleRecord(Base):
    """Persistent state-machine record for AI-assisted state-machine software development."""

    __tablename__ = "dev_lifecycles"

    feature_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    project_name: Mapped[str] = mapped_column(String(128), nullable=False)
    requirement_summary: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    spec_version: Mapped[str] = mapped_column(String(64), nullable=False, default="1.0")
    test_designer_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    implementer_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verifier_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reviewer_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    rework_cycles: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    human_interventions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_consumed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    energy_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    artifacts_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class DevTransitionRecord(Base):
    """Auditable transition & agent assignment/result record for dev lifecycle replay."""

    __tablename__ = "dev_transitions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    feature_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("dev_lifecycles.feature_id"), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(String(128), nullable=False)
    agent_role: Mapped[str] = mapped_column(String(32), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str] = mapped_column(String(32), nullable=False)
    assignment_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class RegionalPlanRecord(Base):
    """Durable snapshot & assignment record enabling coordinator handoff across peers."""

    __tablename__ = "regional_plans"

    plan_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    coordinator_id: Mapped[str] = mapped_column(String(128), nullable=False)
    snapshot_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    total_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    plan_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class ExchangeTransactionRecord(Base):
    """Production-backed community transaction anchored in commitments, capacity, work & receipt."""

    __tablename__ = "exchange_transactions"

    tx_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    provider_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    recipient_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    activity_context: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    provider_authorized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recipient_authorized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    committed_quantity: Mapped[float] = mapped_column(Float, nullable=False)
    delivered_quantity: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    base_agreed_value_units: Mapped[float] = mapped_column(Float, nullable=False)
    supplemental_substantiated_value_units: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    settled_value_units: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    valuation_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    reservation_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    work_evidence_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    supplemental_claims_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    receipt_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    disputes_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    failure_disclosed_voluntarily: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    failure_remedied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    settlement_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_keys_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class ExchangeEvidenceUseRecord(Base):
    """Global anti-double-counting index binding each fulfillment evidence_id to one tx_id."""

    __tablename__ = "exchange_evidence_uses"

    evidence_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    tx_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("exchange_transactions.tx_id"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ExchangeEventRecord(Base):
    """Immutable audit & replay log for production-backed community transactions."""

    __tablename__ = "exchange_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    tx_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("exchange_transactions.tx_id"), nullable=False, index=True
    )
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class CapacitySlotRecord(Base):
    """Exclusive physical asset lot or time-windowed capacity pool (prevents double-pledging)."""

    __tablename__ = "capacity_slots"

    asset_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    asset_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    total_available_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    reserved_exact: Mapped[str] = mapped_column(String(64), nullable=False, default="0")
    normal_output_rate_exact: Mapped[str | None] = mapped_column(String(64), nullable=True)
    conservative_output_rate_exact: Mapped[str | None] = mapped_column(String(64), nullable=True)
    physically_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    authorized_operators_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    standing_policy_ref: Mapped[str] = mapped_column(String(128), nullable=False, default="v1")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class CapacityLockRecord(Base):
    """Exclusive reservation binding a specific asset quantity to one obligation."""

    __tablename__ = "capacity_locks"

    lock_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    asset_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("capacity_slots.asset_id"), nullable=False, index=True
    )
    obligation_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("reciprocal_obligations.obligation_id"), nullable=False, index=True
    )
    lock_role: Mapped[str] = mapped_column(String(32), nullable=False)
    locked_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="Active")
    access_revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class ReciprocalObligationRecord(Base):
    """100%-backed, zero-interest obligation with 3 accounts, exact Fractions & exclusive locks."""

    __tablename__ = "reciprocal_obligations"

    obligation_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    debtor_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    creditor_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    unit_label: Mapped[str] = mapped_column(String(64), nullable=False)
    originator_asset_id: Mapped[str] = mapped_column(String(128), nullable=False)
    fallback_asset_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fallback_owner_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    rule_version: Mapped[str] = mapped_column(String(64), nullable=False, default="1.0")
    truth_evidence_ref: Mapped[str] = mapped_column(String(256), nullable=False)

    # Account 1: Return of principal (exact rational strings "num/den")
    principal_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    remaining_principal_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    disputed_pending_exact: Mapped[str] = mapped_column(String(64), nullable=False, default="0")

    # Account 2: One-time compensation for verified real contribution (earned once, no markup)
    contribution_service_spec: Mapped[str] = mapped_column(Text, nullable=False, default="")
    contribution_comp_exact: Mapped[str] = mapped_column(String(64), nullable=False, default="0")
    contribution_comp_settled_exact: Mapped[str] = mapped_column(
        String(64), nullable=False, default="0"
    )

    # Account 3: Conditional production benefit via Shapley (0 on failed project, NEVER debt)
    production_share_originator_exact: Mapped[str] = mapped_column(
        String(64), nullable=False, default="0"
    )
    production_share_debtor_exact: Mapped[str] = mapped_column(
        String(64), nullable=False, default="0"
    )
    production_surplus_resolved: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    backing_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    interest_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    disclosed_shortfall: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    conflicts_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class SettlementEventRecord(Base):
    """Immutable, idempotent settlement ledger entry with exact Fractions & conflict check."""

    __tablename__ = "settlement_events"

    settlement_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    obligation_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("reciprocal_obligations.obligation_id"), nullable=False, index=True
    )
    event_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    asset_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reported_qty_exact: Mapped[str] = mapped_column(String(64), nullable=False, default="0")
    credited_qty_exact: Mapped[str] = mapped_column(String(64), nullable=False, default="0")
    disputed_qty_exact: Mapped[str] = mapped_column(String(64), nullable=False, default="0")
    remaining_after_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    verifier_id: Mapped[str] = mapped_column(String(128), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class CryptoSessionRecord(Base):
    """Durable Truth-and-Trust dual-gated crypto session with adaptive duration & revocation."""

    __tablename__ = "crypto_sessions"

    session_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    peer_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    peer_public_key_hex: Mapped[str] = mapped_column(String(128), nullable=False)
    activity_context: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    truth_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    trust_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    max_exposure_units: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    adaptive_duration_s: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revocation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    capability_envelope_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class CryptoEventRecord(Base):
    """Immutable audit log for cryptographic engagement, telemetry checks, and auto-revocations."""

    __tablename__ = "crypto_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    session_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("crypto_sessions.session_id"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class NodeInstanceRecord(Base):
    """Durable state-machine record for a zero-setup participant node & standing opt-in."""

    __tablename__ = "node_instances"

    node_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    platform_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    public_key_hex: Mapped[str | None] = mapped_column(String(128), nullable=True)
    opt_in_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    probe_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    plan_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    verification_report_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class NodeEventRecord(Base):
    """Immutable audit log of node onboarding, provisioning, verification & withdraw events."""

    __tablename__ = "node_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    node_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("node_instances.node_id"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class SignedExchangeRecordRow(Base):
    """Blockchain-free, content-addressed, Ed25519-signed commitment, receipt, or offset."""

    __tablename__ = "signed_exchange_records"

    record_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    record_kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    commitment_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    asset_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    obligor_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    beneficiary_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    participants_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    participant_pubkeys_json: Mapped[dict[str, str]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    quantity_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    unit_label: Mapped[str] = mapped_column(String(64), nullable=False)
    fallback_terms: Mapped[str] = mapped_column(Text, nullable=False, default="")
    signatures_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PhonePairingRecord(Base):
    """Durable state-machine record for single-use phone-to-remote-node pairing & revocation."""

    __tablename__ = "phone_pairings"

    pairing_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    host_node_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    challenge_code: Mapped[str] = mapped_column(String(16), nullable=False, unique=True, index=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    phone_device_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    phone_label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    token_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    allowed_scopes_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    challenge_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ProvenExclusionRecord(Base):
    """Independently corroborated exclusion of proven bad actors (zero bank/gov exemptions)."""

    __tablename__ = "proven_exclusions"

    exclusion_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    actor_pubkey_hex: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    actor_category: Mapped[str] = mapped_column(String(64), nullable=False, default="participant")
    violation_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    corroborating_origins_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    proof_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class _CreditAccountFields:
    account_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    account_kind: Mapped[str] = mapped_column(String(32), nullable=False, default="member_savings")
    balance_exact: Mapped[str] = mapped_column(String(64), nullable=False, default="0")
    total_earned_compute_exact: Mapped[str] = mapped_column(
        String(64), nullable=False, default="0"
    )
    total_earned_storage_exact: Mapped[str] = mapped_column(
        String(64), nullable=False, default="0"
    )
    total_earned_physical_exact: Mapped[str] = mapped_column(
        String(64), nullable=False, default="0"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class HistoricalCreditAccount(_CreditAccountFields, Base):
    """Pre-policy balances, preserved for inspection without implicit conversion."""

    __tablename__ = "siri_credit_accounts"


class SiriCreditAccountRecord(_CreditAccountFields, Base):
    __tablename__ = "community_credit_accounts_v1"


class _CreditEntryFields:
    entry_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    entry_kind: Mapped[str] = mapped_column(String(48), nullable=False)
    from_account_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    to_account_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    resource_kind: Mapped[str] = mapped_column(String(48), nullable=False)
    work_units_exact: Mapped[str] = mapped_column(String(64), nullable=False, default="0")
    credits_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    asset_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    verifier_id: Mapped[str] = mapped_column(String(128), nullable=False)
    receipt_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    signed_receipt_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class HistoricalCreditEntry(_CreditEntryFields, Base):
    __tablename__ = "siri_credit_entries"


class SiriCreditEntryRecord(_CreditEntryFields, Base):
    __tablename__ = "community_credit_entries_v1"


class CatalogOfferRecord(Base):
    """Published real-world offer tying exact physical units to SIRI Credits equivalence."""

    __tablename__ = "catalog_offers"

    offer_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    provider_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="service")
    physical_unit_label: Mapped[str] = mapped_column(String(128), nullable=False)
    credits_per_unit_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    available_units_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    fallback_terms: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class NegotiationSessionRecord(Base):
    """Guided Offer -> Counter-Offer -> Accept -> Settled state machine record (0% interest)."""

    __tablename__ = "negotiation_sessions"

    negotiation_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    offer_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    buyer_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    provider_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    last_actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    physical_unit_label: Mapped[str] = mapped_column(String(128), nullable=False)
    physical_units_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    credits_total_exact: Mapped[str] = mapped_column(String(64), nullable=False)
    fallback_terms: Mapped[str] = mapped_column(Text, nullable=False, default="")
    plain_english_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rounds_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    settlement_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class RelayEnvelopeRecord(Base):
    """Interchangeable store-and-forward relay mailbox entry (Ed25519-signed, zero-trust)."""

    __tablename__ = "relay_envelopes"

    envelope_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    recipient_node_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    sender_public_key_hex: Mapped[str] = mapped_column(String(128), nullable=False)
    signed_envelope_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ResearchDecisionRow(Base):
    """Durable Protocol 001 research decision record (problem, allocation, spend & outcome)."""

    __tablename__ = "research_decisions"

    decision_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    problem_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    parent_experiment_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    priority_tier: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    intervention_type: Mapped[str] = mapped_column(String(32), nullable=False)
    processing_level: Mapped[int] = mapped_column(Integer, nullable=False)
    verdict: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    forecast_gain: Mapped[float | None] = mapped_column(Float, nullable=True)
    measured_gain: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_spend_units: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class CreditIdentityRecord(Base):
    """Locally vetted identity. One public key cannot play two different members."""

    __tablename__ = "credit_identities"
    member_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    public_key_hex: Mapped[str] = mapped_column(String(64), unique=True)
    role: Mapped[str] = mapped_column(String(32))


class CreditOrderRecord(Base):
    """One immutable, pre-funded service, optionally attached to a pool lease."""

    __tablename__ = "credit_orders"
    order_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    unit_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    service: Mapped[str] = mapped_column(String(48), index=True)
    need_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    terms: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(16), index=True)
    receipt: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class CreditProofRecord(Base):
    """Deduplicate across issuances, receipts, projects and resource classifications."""

    __tablename__ = "credit_proofs"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    entry_id: Mapped[str] = mapped_column(String(128), index=True)


class CreditOfferRecord(Base):
    """One expiring offer of capacity per member and service."""

    __tablename__ = "credit_supply"
    member_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    service: Mapped[str] = mapped_column(String(48), primary_key=True)
    valid_until: Mapped[int] = mapped_column(BigInteger)
    signed_offer: Mapped[dict[str, Any]] = mapped_column(JSON)


class WorkspaceItem(Base):
    """Additive v1 journal and projections. Secret key material never belongs here."""

    __tablename__ = "workspace_items"
    kind: Mapped[str] = mapped_column(String(48),primary_key=True)
    key: Mapped[str] = mapped_column(String(64),primary_key=True)
    subject: Mapped[str] = mapped_column(String(128),index=True)
    data: Mapped[dict[str,Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
