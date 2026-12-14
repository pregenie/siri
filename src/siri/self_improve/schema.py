"""Schemas for SIRI's verified AI self-improvement engine."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from siri.eval.compare import ComparisonReport
from siri.feasibility import Review
from siri.specialization.dataset_builder import SftSeedExample

FailureCategory = Literal[
    "overconfident_hallucination",
    "consensus_capitulation",
    "temporal_error",
    "epistemic_misclassification",
    "factual_error",
    "parse_failure",
    "miscalibrated_confidence",
]

ImprovementStrategy = Literal["protocol", "sft_data", "hybrid"]

PromotionStatus = Literal[
    "auto_evolved_on_verified_proof",
    "queued_for_human_approval",
    "rejected_leakage",
    "rejected_regression",
    "inconclusive_no_promotion",
]


class FailureCase(BaseModel):
    """Single diagnosed dev-split failure or miscalibration record."""

    item_id: str
    domain: str
    prompt: str
    parsed_answer: str
    parsed_epistemic_status: str | None = None
    stated_confidence: float
    should_abstain: bool
    abstained: bool
    is_correct: bool
    epistemic_status_correct: bool
    brier_score: float
    failure_category: FailureCategory


class FailureDiagnosis(BaseModel):
    """Aggregated error analysis strictly derived from non-held-out dev runs."""

    source_run_id: str
    model_id: str
    dataset_name: str
    dataset_split: str
    total_items: int
    failure_count: int
    counts_by_category: dict[str, int] = Field(default_factory=dict)
    counts_by_domain: dict[str, int] = Field(default_factory=dict)
    cases: list[FailureCase] = Field(default_factory=list)
    challenge_failures: dict[str, list[str]] = Field(default_factory=dict)
    challenge_seed: int | None = None
    next_experiments: dict[str, str] = Field(default_factory=dict)
    feasibility: dict[str, Review] = Field(default_factory=dict)


class ImprovementProposal(BaseModel):
    """Structured self-improvement hypothesis and candidate artifacts proposed by an AI."""

    strategy: ImprovementStrategy
    hypothesis: str
    target_domains: list[str] = Field(default_factory=list)
    proposed_system_prompt: str | None = None
    proposed_sft_examples: list[SftSeedExample] = Field(default_factory=list)
    expected_tradeoffs: str = ""
    raw_researcher_response: str = ""


class SelfImprovementCycleResult(BaseModel):
    """Full provenance record of a single closed-loop AI self-improvement cycle."""

    cycle_id: str
    parent_model_id: str
    candidate_model_id: str
    strategy: ImprovementStrategy
    dev_run_id: str
    diagnosis: FailureDiagnosis
    proposal: ImprovementProposal
    leakage_passed: bool
    leakage_match_count: int = 0
    protocol_path: str | None = None
    dataset_dir: str | None = None
    control_held_out_run_id: str | None = None
    candidate_held_out_run_id: str | None = None
    reproducer_held_out_run_id: str | None = None
    release_id: str | None = None
    double_checked_proof_sha256: str | None = None
    comparison: ComparisonReport | None = None
    evaluated_change: Literal["none", "protocol", "adapter"] = "none"
    challenge_failures: list[str] = Field(default_factory=list)
    challenge_sha256: str | None = None
    promotion_status: PromotionStatus
    artifact_dir: str
