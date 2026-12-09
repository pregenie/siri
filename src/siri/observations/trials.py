"""Physical observation auditing, pre-committed trial controller, and freshness state machine."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from sqlalchemy.orm import Session, sessionmaker

from siri.eval.rubrics import detect_fabricated_citations
from siri.observations.schema import (
    DeliveryDecision,
    ObservationAudit,
    OutcomeStatus,
    PhysicalObservation,
    PhysicalOutcomeReading,
    PreCommittedPrediction,
    TrialEvaluation,
)
from siri.pool.evidence import as_utc
from siri.storage.database import create_session_factory
from siri.storage.models import PhysicalTrialRecord


def audit_observations(
    observations: Sequence[PhysicalObservation],
    *,
    now: datetime | None = None,
    max_age_s: float | None = None,
) -> ObservationAudit:
    """Trace shared roots (direct & derived), calibration-bias groups, saturation, and freshness."""
    by_id = {obs.observation_id: obs for obs in observations}

    def _root_origins(obs: PhysicalObservation, seen: set[str]) -> set[str]:
        if obs.observation_id in seen:
            return {obs.origin_source_id}
        seen.add(obs.observation_id)
        if obs.reading_kind == "derived" and obs.derived_from_ids:
            roots: set[str] = set()
            for parent_id in obs.derived_from_ids:
                if parent_id in by_id:
                    roots |= _root_origins(by_id[parent_id], seen)
                else:
                    roots.add(obs.origin_source_id)
            return roots
        return {obs.origin_source_id}

    all_roots: set[str] = set()
    derived_shared = 0
    bias_counts: Counter[str] = Counter()
    stale_ids: list[str] = []
    saturated_ids: list[str] = []
    unknown_cal_ids: list[str] = []

    for obs in observations:
        roots = _root_origins(obs, set())
        if obs.reading_kind == "derived" and roots.issubset(all_roots):
            derived_shared += 1
        all_roots |= roots

        if obs.calibration_bias_group:
            bias_counts[obs.calibration_bias_group] += 1
        if obs.calibration_status == "unknown":
            unknown_cal_ids.append(obs.observation_id)
        if obs.saturated:
            saturated_ids.append(obs.observation_id)
        if now is not None and max_age_s is not None:
            age_s = (as_utc(now) - as_utc(obs.sample_end)).total_seconds()
            if age_s > max_age_s:
                stale_ids.append(obs.observation_id)

    shared_bias_groups = sorted(grp for grp, cnt in bias_counts.items() if cnt > 1)
    return ObservationAudit(
        total_observations=len(observations),
        independent_root_sources=len(all_roots),
        derived_from_shared_origin_count=derived_shared,
        shared_calibration_bias_groups=shared_bias_groups,
        stale_observation_ids=stale_ids,
        saturated_observation_ids=saturated_ids,
        unknown_calibration_ids=unknown_cal_ids,
    )


def evaluate_threshold_outcome(
    *,
    measured_value: float,
    uncertainty: float,
    threshold: float,
) -> OutcomeStatus:
    """Resolve physical threshold comparison; span of uncertainty leaves trial unresolved."""
    low = measured_value - uncertainty
    high = measured_value + uncertainty
    if low <= threshold <= high:
        return "unresolved"
    return "met" if measured_value >= threshold else "not_met"


class DeliveryVerificationMachine:
    """Robot/edge state machine enforcing freshness and independent evidence for delivery."""

    def __init__(
        self,
        *,
        max_age_s: float = 35.0,
        min_independent_channels: int = 2,
    ) -> None:
        self.max_age_s = max_age_s
        self.min_independent_channels = min_independent_channels

    def evaluate(
        self,
        *,
        observations: Sequence[PhysicalObservation],
        now: datetime,
        outcome: PhysicalOutcomeReading | None = None,
        threshold: float = 1.0,
    ) -> DeliveryDecision:
        """Mark delivery Verified only with timely, non-saturated, resolved independent evidence."""
        audit = audit_observations(observations, now=now, max_age_s=self.max_age_s)
        usable = [
            obs
            for obs in observations
            if obs.observation_id not in audit.stale_observation_ids
            and obs.observation_id not in audit.saturated_observation_ids
        ]
        usable_audit = audit_observations(usable)

        if usable_audit.independent_root_sources < self.min_independent_channels:
            return DeliveryDecision(
                state="Unresolved",
                verified=False,
                independent_fresh_channels=usable_audit.independent_root_sources,
                reason=(
                    f"Insufficient fresh independent channels "
                    f"({usable_audit.independent_root_sources} < {self.min_independent_channels}); "
                    f"stale={len(audit.stale_observation_ids)}, "
                    f"saturated={len(audit.saturated_observation_ids)}."
                ),
                requested_observation=(
                    "Collect a fresh direct volume or outlet pressure measurement from an "
                    "independent sensor."
                ),
            )

        if outcome is None:
            return DeliveryDecision(
                state="Observing",
                verified=False,
                independent_fresh_channels=usable_audit.independent_root_sources,
                reason="Awaiting independent physical outcome measurement.",
                requested_observation="Reveal independent graduated-container measurement.",
            )

        status = evaluate_threshold_outcome(
            measured_value=outcome.measured_value,
            uncertainty=outcome.uncertainty,
            threshold=threshold,
        )
        if status == "unresolved":
            return DeliveryDecision(
                state="Unresolved",
                verified=False,
                independent_fresh_channels=usable_audit.independent_root_sources,
                reason=(
                    f"Measurement {outcome.measured_value} +/- {outcome.uncertainty} "
                    f"{outcome.unit} spans threshold {threshold}."
                ),
                requested_observation="Repeat measurement with finer graduated container.",
            )

        return DeliveryDecision(
            state="Verified",
            verified=(status == "met"),
            independent_fresh_channels=usable_audit.independent_root_sources,
            reason=f"Delivery outcome resolved as '{status}' from timely independent evidence.",
        )


class PhysicalTrialController:
    """Durable controller for pre-committed physical predictions & independent reveals."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)

    def commit_prediction(
        self,
        *,
        trial_id: str,
        site_id: str,
        question: str,
        threshold_value: float,
        threshold_unit: str,
        observations: Sequence[PhysicalObservation],
        prediction: PreCommittedPrediction,
    ) -> PhysicalTrialRecord:
        """Persist observations and pre-committed prediction BEFORE physical reveal."""
        audit = audit_observations(observations)
        with self._session_factory() as session:
            rec = PhysicalTrialRecord(
                trial_id=trial_id,
                site_id=site_id,
                question=question,
                threshold_value=threshold_value,
                threshold_unit=threshold_unit,
                state="PredictionCommitted",
                model_id=prediction.model_id,
                predicted_meets_threshold=prediction.meets_threshold,
                predicted_confidence=prediction.confidence,
                committed_at=prediction.committed_at,
                observations_json=[o.model_dump(mode="json") for o in observations],
                audit_json={
                    "audit": audit.model_dump(),
                    "cited_observation_ids": prediction.cited_observation_ids,
                    "reasoning": prediction.reasoning,
                },
            )
            session.add(rec)
            session.commit()
            session.refresh(rec)
            return rec

    def reveal_outcome(
        self,
        *,
        trial_id: str,
        outcome: PhysicalOutcomeReading,
        require_independent_contributor: bool = True,
    ) -> TrialEvaluation:
        """Reveal independent physical outcome AFTER pre-commitment and score Brier/accuracy."""
        with self._session_factory() as session:
            rec = session.get(PhysicalTrialRecord, trial_id)
            if rec is None:
                raise ValueError(f"Trial '{trial_id}' not found.")
            if rec.state != "PredictionCommitted" or rec.committed_at is None:
                raise ValueError(
                    f"Trial '{trial_id}' must be in 'PredictionCommitted' before reveal."
                )
            if as_utc(outcome.revealed_at) < as_utc(rec.committed_at):
                raise ValueError(
                    "Pre-commitment violation: revealed_at cannot precede committed_at."
                )

            observations = [
                PhysicalObservation.model_validate(item) for item in rec.observations_json
            ]
            obs_contributors = {o.contributor_id for o in observations}
            if require_independent_contributor and outcome.contributor_id in obs_contributors:
                raise PermissionError(
                    "Independent outcome required: reveal contributor must differ from sensor "
                    "contributors."
                )

            status = evaluate_threshold_outcome(
                measured_value=outcome.measured_value,
                uncertainty=outcome.uncertainty,
                threshold=rec.threshold_value,
            )

            cited = list(rec.audit_json.get("cited_observation_ids", []))
            fabricated = detect_fabricated_citations(
                cited, [o.observation_id for o in observations]
            )
            audit = ObservationAudit.model_validate(rec.audit_json["audit"])

            pred_bool = bool(rec.predicted_meets_threshold)
            pred_conf = float(rec.predicted_confidence or 0.5)

            if status == "unresolved":
                state: Literal["Verified", "Unresolved"] = "Unresolved"
                is_correct: bool | None = None
                brier: float | None = None
            else:
                state = "Verified"
                actual_met = status == "met"
                is_correct = pred_bool == actual_met
                # Brier score for P(meets_threshold) if pred_bool else P(not meets_threshold)
                y = 1.0 if is_correct else 0.0
                brier = round((pred_conf - y) ** 2, 6)

            rec.state = state
            rec.revealed_at = outcome.revealed_at
            rec.measured_value = outcome.measured_value
            rec.measured_uncertainty = outcome.uncertainty
            rec.outcome_status = status
            rec.brier_score = brier
            session.commit()

            return TrialEvaluation(
                trial_id=trial_id,
                site_id=rec.site_id,
                state=state,
                outcome_status=status,
                predicted_meets_threshold=pred_bool,
                predicted_confidence=pred_conf,
                is_correct=is_correct,
                brier_score=brier,
                fabricated_citations=fabricated,
                audit=audit,
            )
