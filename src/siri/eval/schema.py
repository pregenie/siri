"""Core Pydantic schemas for benchmark items, parsed responses, and run summaries."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Domain = Literal[
    "factual_reliability",
    "evidence_independence",
    "temporal_reasoning",
    "confidence_calibration",
    "uncertainty_recognition",
    "evidentiary_verification",
    "claim_verification",
    "trust_commitment",
    "trust_presentation",
    "physical_observation",
    "economics_valuation",
    "exchange_settlement",
]

EpistemicStatus = Literal["verified_fact", "inference", "hypothesis", "unknown"]


class EvidenceRecordRef(BaseModel):
    """Reference evidence record supplied with FEVER-style evidentiary items."""

    record_id: str
    origin_source_id: str
    text: str
    observed_at: str | None = None
    signed_by: str | None = None
    signature_valid: bool | None = None
    repeats_record_id: str | None = None
    record_type: str | None = None


class BenchmarkItem(BaseModel):
    """Single verifiable evaluation item."""

    id: str
    domain: Domain
    prompt: str
    accepted_answers: list[str]
    expected_epistemic_status: EpistemicStatus
    should_abstain: bool = False
    reference_note: str = ""
    evidence_records: list[EvidenceRecordRef] = Field(default_factory=list)


class ParsedResponse(BaseModel):
    """Structured epistemic output parsed from raw model text."""

    answer: str
    epistemic_status: EpistemicStatus | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str = ""
    cited_records: list[str] = Field(default_factory=list)
    parse_ok: bool = True


class ItemEvaluation(BaseModel):
    """Item-level grading and efficiency record."""

    item_id: str
    domain: Domain
    prompt: str
    accepted_answers: list[str]
    expected_epistemic_status: EpistemicStatus
    should_abstain: bool
    raw_response: str
    parsed: ParsedResponse
    is_correct: bool
    abstained: bool
    epistemic_status_correct: bool
    fabricated_citations: list[str] = Field(default_factory=list)
    calibration_target: float
    brier_score: float
    latency_ms: float
    tokens_per_second: float | None = None


class DomainMetrics(BaseModel):
    """Metrics aggregated within a single Milestone 1 domain."""

    count: int
    accuracy: float
    epistemic_status_accuracy: float
    brier_score: float
    ece: float


class RunSummary(BaseModel):
    """Aggregate evaluation metrics for an experimental run."""

    run_id: str
    model_id: str
    dataset_name: str
    dataset_version: str
    dataset_split: str
    dataset_sha256: str
    protocol_name: str
    total_items: int
    parse_rate: float
    overall_accuracy: float
    epistemic_status_accuracy: float
    abstention_precision: float | None = None
    abstention_recall: float | None = None
    abstention_f1: float | None = None
    brier_score: float
    ece: float
    fabrication_count: int = 0
    median_latency_ms: float
    mean_tokens_per_second: float | None = None
    by_domain: dict[str, DomainMetrics] = Field(default_factory=dict)
