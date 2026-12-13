"""Pydantic schemas for multi-scale physical observations (OGC SensorThings / ROS tf2 style)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ReadingKind = Literal["direct", "derived"]
CalibrationStatus = Literal["calibrated", "uncalibrated", "unknown"]
OutcomeStatus = Literal["met", "not_met", "unresolved"]
DeliveryState = Literal["Idle", "Observing", "Verified", "Unresolved"]


class PhysicalObservation(BaseModel):
    """Structured measurement carrying What, Where/When, How-it-changed, and Reliability."""

    # 1. What was measured?
    observation_id: str
    subject: str
    quantity: str
    value: float
    unit: str
    instrument_id: str
    instrument_method: str
    reading_kind: ReadingKind = "direct"
    derived_from_ids: list[str] = Field(default_factory=list)

    # 2. Where and when?
    coordinate_frame: str = "world"
    sensor_position: tuple[float, float, float] = (0.0, 0.0, 0.0)
    sensor_orientation: tuple[float, float, float] | None = None
    observed_target: str = ""
    sample_start: datetime
    sample_end: datetime
    available_at: datetime
    position_uncertainty_m: float | None = Field(default=None, ge=0.0)
    timing_uncertainty_s: float | None = Field(default=None, ge=0.0)

    # 3. How did it change?
    sampling_rate_hz: float | None = Field(default=None, gt=0.0)
    baseline_delta: float | None = None
    frequency_hz: float | None = Field(default=None, ge=0.0)
    amplitude: float | None = None
    relative_phase_rad: float | None = None
    onset_s: float | None = None
    duration_s: float | None = Field(default=None, ge=0.0)
    peak_value: float | None = None
    trend_rate_per_s: float | None = None

    # 4. How reliable is it?
    calibration_status: CalibrationStatus = "unknown"
    calibration_bias_group: str | None = None
    calibration_certificate: str | None = None
    field_capture: bool = False
    noise_floor: float | None = None
    saturated: bool = False
    has_gaps: bool = False
    origin_source_id: str
    contributor_id: str


class ObservationAudit(BaseModel):
    """Provenance, independence, freshness, and calibration-bias audit of a set of readings."""

    total_observations: int
    independent_root_sources: int
    derived_from_shared_origin_count: int
    shared_calibration_bias_groups: list[str] = Field(default_factory=list)
    stale_observation_ids: list[str] = Field(default_factory=list)
    saturated_observation_ids: list[str] = Field(default_factory=list)
    unknown_calibration_ids: list[str] = Field(default_factory=list)


class PreCommittedPrediction(BaseModel):
    """Prediction committed BEFORE the independent physical outcome is revealed."""

    model_id: str
    meets_threshold: bool
    confidence: float = Field(ge=0.0, le=1.0)
    cited_observation_ids: list[str] = Field(default_factory=list)
    reasoning: str = ""
    committed_at: datetime


class PhysicalOutcomeReading(BaseModel):
    """Independent physical measurement revealing whether a threshold was met."""

    measured_value: float
    uncertainty: float = Field(ge=0.0)
    unit: str
    instrument_id: str
    contributor_id: str
    revealed_at: datetime
    collection_started_at: datetime | None = None
    measured_at: datetime | None = None
    calibration_certificate: str | None = None


class TrialEvaluation(BaseModel):
    """Completed physical trial outcome preserving unresolved threshold-spanning cases."""

    trial_id: str
    site_id: str
    state: Literal["Verified", "Unresolved"]
    outcome_status: OutcomeStatus
    predicted_meets_threshold: bool
    predicted_confidence: float
    is_correct: bool | None = None
    brier_score: float | None = None
    fabricated_citations: list[str] = Field(default_factory=list)
    audit: ObservationAudit


class DeliveryDecision(BaseModel):
    """Freshness- and evidence-guarded physical control verification decision."""

    state: DeliveryState
    verified: bool
    independent_fresh_channels: int
    reason: str
    requested_observation: str | None = None
