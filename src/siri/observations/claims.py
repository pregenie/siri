"""Append-only Target, ClaimVersion, ReferenceVersion & ScoreEvent verification ledger.

Implements Section 6 & Section 8 (`observations/claims.py`) of SIRI Temporal Spec 1.0:
- Preserves EVERY issued forecast revision (`ClaimVersion`) separately without overwriting.
- Supports `pending`, `resolved`, `unresolved`, `missing`, `censored`, `scenario_changed`,
  and `invalid` reference/outcome statuses.
- Supports corrected reference versions (`supersedes_reference_id`), automatically marking prior
  `ScoreEvent` rows superseded so each claim contributes AT MOST ONCE to active aggregates (T12).
- Supports durable JSONL persistence & crash/restart recovery without duplicate scoring (T20).
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from siri.observations.streams import canonical_digest
from siri.observations.units import evaluate_conservative_threshold, resolve_unit
from siri.pool.evidence import as_utc
from siri.provenance import utc_now

ClaimKind = Literal["current_state", "forecast"]
ReferenceStatus = Literal[
    "pending",
    "resolved",
    "unresolved",
    "missing",
    "censored",
    "scenario_changed",
    "invalid",
]


class Target(BaseModel):
    """Registered physical or operational target shared across all revisions and competitors."""

    schema_version: int = 1
    target_id: str
    subject: str
    quantity: str
    site_id: str
    target_start: datetime
    target_end: datetime
    canonical_unit: str
    threshold_value: float
    scenario: str = "unchanged-operation"
    scoring_contract_version: str = "v1_strict_bound"


class ClaimVersion(BaseModel):
    """Immutable issued estimate or forecast version bound to its cutoff and commitment."""

    schema_version: int = 1
    claim_version_id: str
    claim_id: str
    target_id: str
    predecessor_version_id: str | None = None
    kind: ClaimKind
    model_version: str
    policy_version: str
    origin_at: datetime
    cutoff_at: datetime
    committed_at: datetime
    lead_seconds: float
    p_event: float | None = Field(default=None, ge=0.0, le=1.0)
    predicted_meets_threshold: bool | None = None
    abstained: bool = False
    abstention_reason: str | None = None
    manifest_digest: str
    snapshot_id: str
    window_decision_id: str
    content_digest: str = ""


class ReferenceVersion(BaseModel):
    """Independent reference measurement (or explicit non-resolution/correction record)."""

    schema_version: int = 1
    reference_version_id: str
    target_id: str
    instrument_id: str
    contributor_id: str
    origin_root_id: str
    measured_at: datetime
    revealed_at: datetime
    status_override: Literal["missing", "censored", "scenario_changed", "invalid"] | None = None
    measured_value: float | None = None
    uncertainty: float | None = Field(default=None, ge=0.0)
    unit: str | None = None
    supersedes_reference_id: str | None = None
    correction_reason: str | None = None


class ScoreEvent(BaseModel):
    """Immutable score record linking one ClaimVersion, one ReferenceVersion, and one contract."""

    schema_version: int = 1
    score_event_id: str
    claim_version_id: str
    target_id: str
    reference_version_id: str
    scoring_contract_version: str
    outcome_status: ReferenceStatus
    actual_event: int | None = None
    brier_loss: float | None = None
    lead_seconds: float
    model_version: str
    superseded: bool = False
    scored_at: datetime = Field(default_factory=utc_now)
    reason: str = ""


class TemporalClaimLedger:
    """Append-only claim & reference ledger with durable JSONL journal recovery (T12, T13, T20)."""

    def __init__(self, journal_path: Path | None = None) -> None:
        self.journal_path = journal_path
        self.snapshots: dict[str, dict[str, object]] = {}
        self.targets: dict[str, Target] = {}
        self.claims: dict[str, ClaimVersion] = {}
        self.references: dict[str, ReferenceVersion] = {}
        self.scores: dict[tuple[str, str, str], ScoreEvent] = {}
        if journal_path is not None and journal_path.exists():
            self._replay_journal(journal_path)

    def pin(self, key: str, payload: dict[str, object]) -> None:
        """Persist a versioned manifest or decision in the same append-only journal."""
        if key in self.snapshots:
            if self.snapshots[key] != payload:
                raise ValueError("Conflicting frozen snapshot.")
            return
        self._append_journal(
            "snapshot", {"id": key, "body": payload, "sha256": canonical_digest(payload)}
        )
        self.snapshots[key] = payload

    def _append_journal(self, kind: str, payload: dict[str, object]) -> None:
        if self.journal_path is None:
            return
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        with self.journal_path.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps({"kind": kind, "payload": payload}, default=str) + chr(10))

    def _replay_journal(self, path: Path) -> None:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            k = row["kind"]
            p = row["payload"]
            if k == "snapshot":
                if canonical_digest(p["body"]) != p["sha256"] or p["id"] in self.snapshots:
                    raise ValueError("Invalid or duplicate snapshot.")
                self.snapshots[p["id"]] = p["body"]
            elif k == "target":
                t = Target.model_validate(p)
                self.targets[t.target_id] = t
            elif k == "claim":
                c = ClaimVersion.model_validate(p)
                self.claims[c.claim_version_id] = c
            elif k == "reference":
                r = ReferenceVersion.model_validate(p)
                self.references[r.reference_version_id] = r
            elif k == "score":
                s = ScoreEvent.model_validate(p)
                self.scores[
                    (s.claim_version_id, s.reference_version_id, s.scoring_contract_version)
                ] = s
            elif k == "supersede_score":
                key = (
                    p["claim_version_id"],
                    p["reference_version_id"],
                    p["scoring_contract_version"],
                )
                if key in self.scores:
                    self.scores[key] = self.scores[key].model_copy(update={"superseded": True})

    def register_target(self, target: Target) -> Target:
        resolve_unit(target.canonical_unit)
        norm = target.model_copy(
            update={
                "target_start": as_utc(target.target_start),
                "target_end": as_utc(target.target_end),
            }
        )
        if norm.target_start > norm.target_end:
            raise ValueError("Inverted target interval.")
        if norm.target_id in self.targets:
            if self.targets[norm.target_id] != norm:
                raise ValueError("Conflicting target identity.")
            return self.targets[norm.target_id]
        self.targets[norm.target_id] = norm
        self._append_journal("target", norm.model_dump(mode="json"))
        return norm

    def commit(self, claim: ClaimVersion) -> ClaimVersion:
        """Append an immutable ClaimVersion; never overwrite an existing version."""
        if claim.target_id not in self.targets:
            raise ValueError(f"Target '{claim.target_id}' is not registered.")
        if claim.claim_version_id in self.claims:
            existing = self.claims[claim.claim_version_id]
            if existing.model_copy(update={"content_digest": ""}) == claim.model_copy(
                update={"content_digest": ""}
            ):
                return existing
            raise ValueError(
                f"Immutable claim violation: '{claim.claim_version_id}' already committed."
            )

        origin_u = as_utc(claim.origin_at)
        cutoff_u = as_utc(claim.cutoff_at)
        commit_u = as_utc(claim.committed_at)
        if cutoff_u > commit_u:
            raise ValueError("Clock violation: cutoff_at > committed_at.")
        if claim.p_event is not None:
            if not math.isfinite(claim.p_event) or not (0.0 <= claim.p_event <= 1.0):
                raise ValueError(f"Invalid p_event {claim.p_event!r}.")
        elif not claim.abstained:
            raise ValueError("Non-abstained ClaimVersion must provide finite p_event in [0, 1].")

        norm = claim.model_copy(
            update={
                "origin_at": origin_u,
                "cutoff_at": cutoff_u,
                "committed_at": commit_u,
            }
        )
        digest = norm.content_digest or canonical_digest(
            norm.model_dump(mode="json", exclude={"content_digest"})
        )
        norm = norm.model_copy(update={"content_digest": digest})
        self.claims[norm.claim_version_id] = norm
        self._append_journal("claim", norm.model_dump(mode="json"))
        return norm

    def resolve(
        self,
        reference: ReferenceVersion,
        *,
        disallowed_contributors: set[str] | None = None,
    ) -> list[ScoreEvent]:
        """Register an independent reference (or correction) and score all eligible claims once."""
        if reference.target_id not in self.targets:
            raise ValueError(f"Target '{reference.target_id}' is not registered.")
        target = self.targets[reference.target_id]
        rev_u = as_utc(reference.revealed_at)
        meas_u = as_utc(reference.measured_at)
        norm_ref = reference.model_copy(update={"measured_at": meas_u, "revealed_at": rev_u})

        prior = self.references.get(norm_ref.reference_version_id)
        if prior is not None and prior != norm_ref:
            raise ValueError("Conflicting immutable reference identity.")
        if prior is not None and all(
            (c.claim_version_id, prior.reference_version_id, target.scoring_contract_version)
            in self.scores
            for c in self.claims.values()
            if c.target_id == target.target_id
        ):
            return []
        if meas_u > rev_u:
            raise ValueError("Reference measurement occurs after reveal.")
        if norm_ref.supersedes_reference_id:
            previous = self.references.get(norm_ref.supersedes_reference_id)
            if (
                not previous
                or previous.target_id != target.target_id
                or previous.revealed_at > rev_u
                or not norm_ref.correction_reason
                or previous.reference_version_id == norm_ref.reference_version_id
                or any(
                    r.supersedes_reference_id == previous.reference_version_id and r != norm_ref
                    for r in self.references.values()
                )
            ):
                raise ValueError("Invalid reference correction chain.")
        elif prior is None and any(
            r.target_id == target.target_id for r in self.references.values()
        ):
            raise ValueError("Use an explicit correction for an already revealed target.")

        # If superseding an older reference, mark old ScoreEvents superseded (never lose history!)
        if norm_ref.supersedes_reference_id is not None:
            for key, ev in list(self.scores.items()):
                if (
                    ev.reference_version_id == norm_ref.supersedes_reference_id
                    and not ev.superseded
                ):
                    self.scores[key] = ev.model_copy(update={"superseded": True})
                    self._append_journal(
                        "supersede_score",
                        {
                            "claim_version_id": key[0],
                            "reference_version_id": key[1],
                            "scoring_contract_version": key[2],
                        },
                    )

        self.references[norm_ref.reference_version_id] = norm_ref
        self._append_journal("reference", norm_ref.model_dump(mode="json"))

        created: list[ScoreEvent] = []
        for claim in self.claims.values():
            if claim.target_id != target.target_id:
                continue
            triple = (
                claim.claim_version_id,
                norm_ref.reference_version_id,
                target.scoring_contract_version,
            )
            if triple in self.scores:
                continue

            outcome_status: ReferenceStatus
            actual_event: int | None = None
            brier: float | None = None
            reason = ""

            if disallowed_contributors and norm_ref.contributor_id in disallowed_contributors:
                outcome_status = "invalid"
                reason = "Reference contributor is not independent of sensor/model contributor."
            elif norm_ref.status_override is not None:
                outcome_status = norm_ref.status_override
                reason = f"Explicit reference status: {norm_ref.status_override}."
            elif rev_u < claim.committed_at:
                outcome_status = "invalid"
                reason = "Pre-reveal violation: reference revealed_at precedes claim committed_at."
            elif (
                norm_ref.measured_value is None
                or norm_ref.uncertainty is None
                or norm_ref.unit is None
            ):
                outcome_status = "invalid"
                reason = "Missing measured_value, uncertainty, or unit."
            else:
                try:
                    st, _, _ = evaluate_conservative_threshold(
                        measured_value=norm_ref.measured_value,
                        uncertainty=norm_ref.uncertainty,
                        measured_unit=norm_ref.unit,
                        threshold_value=target.threshold_value,
                        threshold_unit=target.canonical_unit,
                    )
                except ValueError as exc:
                    outcome_status = "invalid"
                    reason = str(exc)
                else:
                    if st == "unresolved":
                        outcome_status = "unresolved"
                        reason = "Measurement uncertainty interval straddles/touches threshold."
                    else:
                        outcome_status = "resolved"
                        actual_event = 1 if st == "met" else 0
                        if claim.p_event is not None:
                            brier = round((claim.p_event - float(actual_event)) ** 2, 6)
                        reason = f"Threshold resolved as {st}."

            ev = ScoreEvent(
                score_event_id=f"sc-{claim.claim_version_id}-{norm_ref.reference_version_id}",
                claim_version_id=claim.claim_version_id,
                target_id=target.target_id,
                reference_version_id=norm_ref.reference_version_id,
                scoring_contract_version=target.scoring_contract_version,
                outcome_status=outcome_status,
                actual_event=actual_event,
                brier_loss=brier,
                lead_seconds=claim.lead_seconds,
                model_version=claim.model_version,
                reason=reason,
            )
            self.scores[triple] = ev
            self._append_journal("score", ev.model_dump(mode="json"))
            created.append(ev)

        return created

    def active_scores(self, *, target_id: str | None = None) -> list[ScoreEvent]:
        """Return only non-superseded ScoreEvents so corrections never double-count."""
        return [
            ev
            for ev in self.scores.values()
            if not ev.superseded and (target_id is None or ev.target_id == target_id)
        ]

    def target_history(self, target_id: str) -> list[ClaimVersion]:
        """Return all preserved ClaimVersions issued for one target in chronological order."""
        return sorted(
            (c for c in self.claims.values() if c.target_id == target_id),
            key=lambda c: (c.committed_at, c.claim_version_id),
        )
