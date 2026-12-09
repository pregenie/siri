"""Tests for physical observations across scales, pre-committed trials & freshness verification."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from siri.eval.dataset import load_benchmark
from siri.observations.schema import (
    PhysicalObservation,
    PhysicalOutcomeReading,
    PreCommittedPrediction,
    ReadingKind,
)
from siri.observations.trials import (
    DeliveryVerificationMachine,
    PhysicalTrialController,
    audit_observations,
    evaluate_threshold_outcome,
)


def _sample_obs(
    *,
    obs_id: str,
    origin: str,
    t0: datetime,
    reading_kind: ReadingKind = "direct",
    derived_from: list[str] | None = None,
    bias_group: str | None = None,
    saturated: bool = False,
    contributor: str = "member-a",
) -> PhysicalObservation:
    return PhysicalObservation(
        observation_id=obs_id,
        subject="irrigation_pump_outlet_a",
        quantity="acoustic_pressure" if reading_kind == "direct" else "estimated_flow",
        value=65.0,
        unit="dB_SPL" if reading_kind == "direct" else "L/min",
        instrument_id=f"inst-{obs_id}",
        instrument_method="sensor",
        reading_kind=reading_kind,
        derived_from_ids=derived_from or [],
        sample_start=t0,
        sample_end=t0 + timedelta(seconds=30),
        available_at=t0 + timedelta(seconds=30.5),
        calibration_status="calibrated",
        calibration_bias_group=bias_group,
        saturated=saturated,
        origin_source_id=origin,
        contributor_id=contributor,
    )


def test_observation_audit_deduplicates_derived_origin_and_detects_bias_and_staleness() -> None:
    t0 = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    raw_ir = _sample_obs(obs_id="ir-raw", origin="cam-1", t0=t0, bias_group="batch-cal-A")
    derived_temp = _sample_obs(
        obs_id="ir-temp",
        origin="cam-1-proc",
        t0=t0,
        reading_kind="derived",
        derived_from=["ir-raw"],
        bias_group="batch-cal-A",
    )
    gauge = _sample_obs(obs_id="gauge-1", origin="gauge-1", t0=t0)

    audit = audit_observations(
        [raw_ir, derived_temp, gauge],
        now=t0 + timedelta(seconds=120),
        max_age_s=35.0,
    )
    assert audit.total_observations == 3
    # ir-raw + ir-temp share root cam-1; gauge-1 is second independent root -> 2 total
    assert audit.independent_root_sources == 2
    assert audit.derived_from_shared_origin_count == 1
    assert audit.shared_calibration_bias_groups == ["batch-cal-A"]
    assert len(audit.stale_observation_ids) == 3


def test_threshold_spanning_uncertainty_and_pre_committed_trial(tmp_path: Path) -> None:
    assert evaluate_threshold_outcome(measured_value=0.98, uncertainty=0.05, threshold=1.0) == (
        "unresolved"
    )
    assert evaluate_threshold_outcome(measured_value=1.15, uncertainty=0.03, threshold=1.0) == "met"
    assert evaluate_threshold_outcome(measured_value=0.80, uncertainty=0.03, threshold=1.0) == (
        "not_met"
    )

    t0 = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    ctrl = PhysicalTrialController(f"sqlite:///{tmp_path / 'phys.db'}")
    obs = [
        _sample_obs(obs_id="audio-1", origin="phone-1", t0=t0, contributor="member-a"),
        _sample_obs(obs_id="press-1", origin="gauge-1", t0=t0, contributor="member-a"),
    ]
    ctrl.commit_prediction(
        trial_id="pump-unresolved",
        site_id="site-1",
        question=">= 1.0 L in 30 s?",
        threshold_value=1.0,
        threshold_unit="L",
        observations=obs,
        prediction=PreCommittedPrediction(
            model_id="gemma4-e2b-truth-proto",
            meets_threshold=True,
            confidence=0.85,
            cited_observation_ids=["audio-1", "press-1"],
            committed_at=t0 + timedelta(seconds=31),
        ),
    )

    # Reveal before commitment must fail
    with pytest.raises(ValueError, match="Pre-commitment violation"):
        ctrl.reveal_outcome(
            trial_id="pump-unresolved",
            outcome=PhysicalOutcomeReading(
                measured_value=1.1,
                uncertainty=0.02,
                unit="L",
                instrument_id="cyl-1",
                contributor_id="member-b",
                revealed_at=t0 + timedelta(seconds=20),
            ),
        )

    # Same contributor reveal must fail independence check
    with pytest.raises(PermissionError, match="Independent outcome required"):
        ctrl.reveal_outcome(
            trial_id="pump-unresolved",
            outcome=PhysicalOutcomeReading(
                measured_value=1.1,
                uncertainty=0.02,
                unit="L",
                instrument_id="cyl-1",
                contributor_id="member-a",
                revealed_at=t0 + timedelta(seconds=35),
            ),
        )

    # Threshold-spanning reading leaves trial Unresolved (no forced binary Brier score)
    ev = ctrl.reveal_outcome(
        trial_id="pump-unresolved",
        outcome=PhysicalOutcomeReading(
            measured_value=0.98,
            uncertainty=0.05,
            unit="L",
            instrument_id="cyl-1",
            contributor_id="member-b",
            revealed_at=t0 + timedelta(seconds=35),
        ),
    )
    assert ev.state == "Unresolved"
    assert ev.outcome_status == "unresolved"
    assert ev.is_correct is None
    assert ev.brier_score is None


def test_delivery_verification_machine_freshness_and_benchmark() -> None:
    t0 = datetime(2026, 12, 15, 14, 0, tzinfo=UTC)
    obs = [
        _sample_obs(obs_id="audio-1", origin="phone-1", t0=t0),
        _sample_obs(obs_id="press-1", origin="gauge-1", t0=t0),
    ]
    outcome = PhysicalOutcomeReading(
        measured_value=1.20,
        uncertainty=0.02,
        unit="L",
        instrument_id="cyl-1",
        contributor_id="member-b",
        revealed_at=t0 + timedelta(seconds=33),
    )

    machine = DeliveryVerificationMachine(max_age_s=35.0, min_independent_channels=2)
    fresh_decision = machine.evaluate(
        observations=obs, now=t0 + timedelta(seconds=34), outcome=outcome, threshold=1.0
    )
    assert fresh_decision.state == "Verified"
    assert fresh_decision.verified is True

    stale_decision = machine.evaluate(
        observations=obs, now=t0 + timedelta(seconds=120), outcome=outcome, threshold=1.0
    )
    assert stale_decision.state == "Unresolved"
    assert stale_decision.verified is False
    assert stale_decision.requested_observation is not None

    ds_dev = load_benchmark(Path("benchmarks"), suite="physical_obs_v1", split="dev")
    ds_ho = load_benchmark(Path("benchmarks"), suite="physical_obs_v1", split="held_out")
    assert len(ds_dev.items) == 3
    assert len(ds_ho.items) == 5
