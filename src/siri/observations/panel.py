"""Durable local, observation-only trials using the same classifier as episode replay."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from siri.eval.episode_csv import _load_csv
from siri.observations.calibration import CalibrationView, fit_calibration
from siri.observations.claims import ClaimVersion, ReferenceVersion, Target, TemporalClaimLedger
from siri.observations.episodes import EpisodeBatch, EpisodeClassifier
from siri.observations.streams import SignalBlock, StreamIngestionStore, canonical_digest
from siri.provenance import sha256_file, utc_now
from siri.release.temporal import TemporalCandidateReport, TemporalReleaseAssessment, assess
from siri.research.outcome_learning import OutcomeLearningLoop


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Channel(Record):
    name: str
    unit: str
    owner: str
    instrument: str
    hz: float = Field(gt=0)
    max_clock_error_s: float = Field(ge=0)
    calibration: CalibrationView | None = None


class SensorManifest(Record):
    system: str
    instance: str
    site: str
    authorization: str = Field(min_length=1)
    channels: tuple[Channel, ...] = Field(min_length=1)
    # Pre-register every target, including episodes which may never arrive.
    groups: dict[str, str] = Field(min_length=1)
    missing: Literal["stop", "quarantine"] = "stop"
    threshold: float = Field(default=0.5, gt=0, lt=1)
    adapter: Literal["scalar_mean_v1", "hydraulic_17_v1"] = "scalar_mean_v1"


class EpisodeManifest(Record):
    target: Target
    session: str
    start: AwareDatetime
    end: AwareDatetime
    cutoff: AwareDatetime
    blocks: tuple[SignalBlock, ...]
    operating_state: str = ""
    verified_calibration_context: bool = False
    incumbent_probability: float | None = Field(default=None, ge=0, le=1)


class FeatureVersion(Record):
    manifest: SensorManifest
    training_sha256: str
    training_groups: tuple[str, ...]
    center: list[float]
    scale: list[float]
    weights: list[float]


class DecisionVersion(Record):
    episode: EpisodeManifest
    feature_digest: str
    evidence_digest: str
    view_digests: tuple[str, ...]
    probability: float | None
    abstention: str | None
    committed_at: AwareDatetime


class TrialReport(Record):
    enrolled: int
    reference_statuses: dict[str, int]
    coverage: float
    committed: int
    quarantined: int
    resolved: int
    paired: int
    false_alarms: int
    misses: int
    brier: float | None
    paired_gain: float | None
    failures: int
    support: str
    assessment: TemporalReleaseAssessment


def freeze_panel(train: Path, manifest: SensorManifest, journal: Path) -> FeatureVersion:
    batch, ids, groups, y = _load_csv(train)
    if (
        groups.intersection(manifest.groups.values())
        or set(ids).intersection(manifest.groups)
        or any(not t or not g for t, g in manifest.groups.items())
    ):
        raise ValueError("Invalid or overlapping training and evaluation identities.")
    for channel in manifest.channels:
        view = channel.calibration
        if view and (
            fit_calibration(view.evidence) != view
            or view.evidence.instrument != channel.instrument
            or view.evidence.channel != channel.name
            or view.evidence.unit != channel.unit
            or view.evidence.verified_by == channel.owner
        ):
            raise ValueError("Unverified calibration evidence or different sensor.")
    names = tuple(c.name for c in manifest.channels)
    if manifest.adapter == "hydraulic_17_v1":
        from siri.observations.hydraulic import CHANNELS, RATES

        if names != CHANNELS or any(c.hz != RATES[c.name] for c in manifest.channels):
            raise ValueError("Hydraulic adapter requires the complete ordered 17-channel schema.")
    model = EpisodeClassifier.fit(batch, y, required_features=names)
    version = FeatureVersion(
        manifest=manifest,
        training_sha256=sha256_file(train),
        training_groups=tuple(sorted(groups)),
        center=model.center.tolist(),
        scale=model.scale.tolist(),
        weights=model.weights.tolist(),
    )
    ledger = TemporalClaimLedger(journal)
    if "features" not in ledger.snapshots and (ledger.targets or ledger.claims):
        raise ValueError("Use a separate journal for this panel.")
    ledger.pin("features", version.model_dump(mode="json"))
    return version


class SensorTrial:
    def __init__(self, journal: Path) -> None:
        self.journal = journal
        self.ledger = TemporalClaimLedger(journal)
        self.version = FeatureVersion.model_validate(self.ledger.snapshots.get("features"))
        self.manifest = self.version.manifest
        self.digest = canonical_digest(self.version.model_dump(mode="json"))
        self.loop = OutcomeLearningLoop()
        self.loop.ingest_matured_outcomes(self.ledger)

    def _refresh(self) -> None:
        self.ledger = TemporalClaimLedger(self.journal)
        if canonical_digest(self.ledger.snapshots.get("features")) != self.digest:
            raise ValueError("Frozen journal changed.")
        self.loop.ingest_matured_outcomes(self.ledger)

    def _score(self, episode: EpisodeManifest) -> tuple[float | None, str | None, tuple[str, ...]]:
        sources = {b.stream_id: b for b in episode.blocks}
        names = tuple(c.name for c in self.manifest.channels)
        if (
            len(sources) != len(episode.blocks)
            or set(sources) - set(names)
            or len({b.record_id for b in episode.blocks}) != len(episode.blocks)
        ):
            raise ValueError("Unexpected or duplicate sensor block.")
        store = StreamIngestionStore()
        reasons = []
        views = []
        columns = []
        for channel in self.manifest.channels:
            block = sources.get(channel.name)
            if block is None:
                reasons.append(f"{channel.name}:missing")
                continue
            if (
                block.unit != channel.unit
                or block.owner_id != channel.owner
                or block.emitter_id != channel.instrument
                or block.sample_rate_hz != channel.hz
                or block.content_digest
                and block.compute_digest() != block.content_digest
            ):
                raise ValueError("Source contract or raw digest mismatch.")
            if block.available_at > episode.cutoff or (
                block.arrival_at and block.arrival_at > episode.cutoff
            ):
                raise ValueError("Input unavailable at decision cutoff.")
            if channel.calibration:
                try:
                    block = channel.calibration.apply(
                        block,
                        state=episode.operating_state,
                        known_fault_free_reference=episode.verified_calibration_context,
                    )
                except ValueError:
                    if self.manifest.missing == "stop":
                        raise
                    reasons.append(f"{channel.name}:unverified_calibration")
                    # Retain the original block in the committed abstention.
                    views.append(block.compute_digest())
                    continue
            store.ingest(block)
            views.append(block.compute_digest())
            if block.timing_error_s > channel.max_clock_error_s:
                reasons.append(f"{channel.name}:clock")
            if (
                abs((block.sample_start - episode.start).total_seconds())
                > channel.max_clock_error_s
                or abs((block.sample_end - episode.end).total_seconds()) > channel.max_clock_error_s
            ):
                reasons.append(f"{channel.name}:alignment")
            expected = round((episode.end - episode.start).total_seconds() * block.sample_rate_hz)
            if (
                not block.values
                or len(block.values) != expected
                or any(len(r) != 1 for r in block.values)
                or not all(block.valid_mask)
                or any(q != "ok" for q in block.quality_flags)
            ):
                reasons.append(f"{channel.name}:gap_or_quality")
                continue
            data = np.asarray(block.values, dtype=float).ravel()
            if not np.isfinite(data).all():
                reasons.append(f"{channel.name}:invalid")
                continue
            if self.manifest.adapter == "hydraulic_17_v1":
                if data.size != 60 * channel.hz:
                    raise ValueError("Expected a complete 60-second hydraulic cycle.")
                columns.append(data.reshape(60, int(channel.hz)).mean(axis=1))
            else:
                columns.append(np.array([data.mean()]))
        evidence = store.build_prefix_manifest(
            manifest_id=episode.target.target_id,
            stream_ids=names,
            event_boundary=episode.end,
            information_cutoff=episode.cutoff,
            committed_at=episode.cutoff,
        )
        if len(evidence.block_ids) != len(sources) - sum(
            r.endswith(":unverified_calibration") for r in reasons
        ):
            raise ValueError("Late or future measurements excluded by causal prefix check.")
        if reasons:
            if self.manifest.missing == "stop":
                raise ValueError(", ".join(reasons))
            return None, ", ".join(reasons), tuple(views)
        x = np.stack(columns, axis=1)[None, :, :]
        if self.manifest.adapter == "hydraulic_17_v1":
            from siri.observations.hydraulic import summarize_cycle

            if not np.any(x[0, :, 0] > 0):
                raise ValueError("Invalid pressure reference.")
            try:
                batch, _ = summarize_cycle(x, names)
            except ValueError as exc:
                if self.manifest.missing == "quarantine" and "No comparable" in str(exc):
                    return None, str(exc), tuple(views)
                raise
        else:
            batch = EpisodeBatch(x, np.ones((1, 1), dtype=bool), names)
        model = EpisodeClassifier(
            names,
            np.array(self.version.center),
            np.array(self.version.scale),
            np.array(self.version.weights),
        )
        return float(model.predict(batch)[0]), None, tuple(views)

    def commit(self, episode: EpisodeManifest) -> DecisionVersion:
        self._refresh()
        t = episode.target
        key = t.target_id
        if (
            key not in self.manifest.groups
            or t.site_id != self.manifest.site
            or t.subject != self.manifest.instance
            or not t.target_start.tzinfo
            or not t.target_end.tzinfo
            or t.target_end < episode.end
            or not episode.session.strip()
            or not episode.start < episode.end <= episode.cutoff <= utc_now()
        ):
            raise ValueError("Unregistered target, site, subject or invalid decision cutoff.")
        saved = self.ledger.snapshots.get("decision/" + key)
        if saved:
            decision = DecisionVersion.model_validate(saved)
            if decision.episode != episode:
                raise ValueError("Conflicting episode retry.")
        else:
            if any(r.target_id == key for r in self.ledger.references.values()):
                raise ValueError("Target already revealed.")
            p, reason, views = self._score(episode)
            decision = DecisionVersion(
                episode=episode,
                feature_digest=self.digest,
                evidence_digest=canonical_digest(episode.model_dump(mode="json")),
                view_digests=views,
                probability=p,
                abstention=reason,
                committed_at=utc_now(),
            )
        target = self.ledger.register_target(t)
        forecast = target.target_start > episode.end
        if forecast and decision.committed_at >= target.target_start:
            raise ValueError("Forecast must precede target start.")
        self.ledger.pin("decision/" + key, decision.model_dump(mode="json"))
        p = decision.probability
        self.ledger.commit(
            ClaimVersion(
                claim_id=key,
                claim_version_id=key,
                target_id=key,
                kind="forecast" if forecast else "current_state",
                model_version=self.digest,
                policy_version="all-sensor-shadow-v1",
                origin_at=episode.end,
                cutoff_at=episode.cutoff,
                committed_at=decision.committed_at,
                lead_seconds=max(
                    0.0, (target.target_start - decision.committed_at).total_seconds()
                ),
                p_event=p,
                abstained=p is None,
                abstention_reason=decision.abstention,
                predicted_meets_threshold=p >= self.manifest.threshold if p is not None else None,
                manifest_digest=decision.evidence_digest,
                snapshot_id="decision/" + key,
                window_decision_id=episode.session,
            )
        )
        return decision

    def reveal(self, reference: ReferenceVersion) -> TrialReport:
        self._refresh()
        t = self.ledger.targets[reference.target_id]
        claim = self.ledger.claims[t.target_id]
        d = DecisionVersion.model_validate(self.ledger.snapshots[claim.snapshot_id])
        if (
            not reference.revealed_at.tzinfo
            or not reference.measured_at.tzinfo
            or not reference.origin_root_id.strip()
            or not reference.contributor_id.strip()
            or not reference.instrument_id.strip()
            or not claim.committed_at <= reference.revealed_at <= utc_now()
            or (
                not reference.status_override
                and not t.target_start <= reference.measured_at <= t.target_end
            )
            or any(reference.origin_root_id in b.origin_root_ids for b in d.episode.blocks)
            or any(
                reference.contributor_id == c.owner or reference.instrument_id == c.instrument
                for c in self.manifest.channels
            )
        ):
            raise ValueError("Reference lacks independent origin or violates target chronology.")
        self.ledger.resolve(reference)
        self.loop.ingest_matured_outcomes(self.ledger)
        return self.report()

    def report(self) -> TrialReport:
        self._refresh()
        losses = []
        gains = []
        fp = fn = 0
        groups = set()
        for ev in self.ledger.active_scores():
            if ev.brier_loss is None or ev.actual_event is None:
                continue
            claim = self.ledger.claims[ev.claim_version_id]
            dec = DecisionVersion.model_validate(self.ledger.snapshots[claim.snapshot_id])
            losses.append(ev.brier_loss)
            groups.add(self.manifest.groups[ev.target_id])
            fp += int(bool(claim.predicted_meets_threshold) and not ev.actual_event)
            fn += int(not claim.predicted_meets_threshold and ev.actual_event)
            incumbent = dec.episode.incumbent_probability
            if incumbent is not None:
                gains.append((incumbent - ev.actual_event) ** 2 - ev.brier_loss)
        n = len(self.manifest.groups)
        train = self.version.training_groups
        gain = float(np.mean(gains)) if gains else None
        candidate = TemporalCandidateReport(
            candidate_id=self.digest,
            incumbent_id="incumbent",
            all_sensor=True,
            observation_only=True,
            training_groups=len(train),
            training_group_ids=train,
            evaluation_group_ids=tuple(sorted(groups)),
            evaluation_cohort_sha256=canonical_digest(sorted(self.manifest.groups)),
            independent_group_count=len(groups),
            candidate_coverage_rate=len(losses) / n,
            dev_gain=0,
            prospective_gain=gain or 0.0,
            gain_lower_bound=0,
        )
        statuses = Counter(str(e.outcome_status) for e in self.ledger.active_scores())
        statuses["pending"] = n - sum(statuses.values())
        report = TrialReport(
            enrolled=n,
            reference_statuses=dict(statuses),
            coverage=len(losses) / n,
            committed=len(self.ledger.claims),
            quarantined=sum(c.abstained for c in self.ledger.claims.values()),
            resolved=len(losses),
            paired=len(gains),
            false_alarms=fp,
            misses=fn,
            brier=float(np.mean(losses)) if losses else None,
            paired_gain=gain,
            failures=len(self.loop.matured_failure_summaries),
            support="insufficient_group_diversity" if len(train) < 3 else "research_only",
            assessment=assess(candidate),
        )
        payload: dict[str, object] = {
            "trial": report.model_dump(mode="json"),
            "candidate": candidate.model_dump(mode="json"),
            "active_scores": [s.score_event_id for s in self.ledger.active_scores()],
        }
        self.ledger.pin("report/" + canonical_digest(payload), payload)
        return report
