"""Schemas for SIRI's independent model-release state machine."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ReleaseState = Literal[
    "Proposed",
    "TestsFrozen",
    "CandidateFrozen",
    "Evaluated",
    "Reproduced",
    "Promoted",
    "RetainedBaseline",
    "Inconclusive",
    "RolledBack",
]


class FrozenTestContract(BaseModel):
    """Contract frozen by an independent test author BEFORE candidate implementation."""

    contract_version: str
    protected_dataset_sha256: str
    scoring_version: str
    baseline_version: str
    min_accuracy_gain: float = Field(default=0.02, ge=0.0)
    max_brier_increase: float = Field(default=0.0, ge=0.0)
    max_domain_regression: float = Field(default=0.01, ge=0.0)
    max_latency_ms: float = Field(default=5000.0, gt=0.0)
    max_fabrication_count: int = Field(default=0, ge=0)
    mandatory_test_ids: list[str] = Field(default_factory=list)
    panel_manifest: dict[str, object] | None = None


class FrozenCandidate(BaseModel):
    """Identified immutable candidate artifacts supplied after test freeze."""

    candidate_version: str
    artifact_sha256: str
    runtime_spec: str
    training_lineage_ref: str = ""


class ReleaseVerificationReport(BaseModel):
    """Independent evaluation or separate reproduction report on frozen artifacts."""

    reporter_id: str
    role: Literal["verifier", "reproducer"]
    candidate_version: str
    candidate_artifact_sha256: str
    baseline_version: str
    protected_dataset_sha256: str
    scoring_version: str
    accuracy_delta: float
    brier_delta: float
    max_observed_domain_regression: float
    median_latency_ms: float
    fabrication_count: int = 0
    failed_mandatory_tests: list[str] = Field(default_factory=list)
    passed_all_criteria: bool = True
    suite_results: list[dict[str, object]] = Field(default_factory=list)
    evidence_trials: list[dict[str, object]] = Field(default_factory=list)


class ReleaseReplayResult(BaseModel):
    """Deterministic replay audit of a release proposal's event stream."""

    release_id: str
    event_count: int
    replayed_state: str
    stored_state: str
    consistent: bool
