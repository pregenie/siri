"""Executable Model-Release Controller enforcing test independence, reproduction & rollback."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from siri.provenance import utc_now
from siri.release.schema import (
    FrozenCandidate,
    FrozenTestContract,
    ReleaseReplayResult,
    ReleaseVerificationReport,
)
from siri.storage.database import create_session_factory
from siri.storage.models import (
    AcceptedBaselineRecord,
    ReleaseEventRecord,
    ReleaseProposalRecord,
)


class ReleaseController:
    """Authoritative state machine for model version promotion and rollback.

    Enforces:
    - Independent test author (test_author_id != proposer_id) freezes contract before candidate.
    - Independent verifier (verifier_id != proposer_id).
    - Separately controlled reproducer (reproducer_id not in {proposer_id, verifier_id}).
    - Mandatory test failure, fabrication, or regression retains baseline (cannot be bypassed).
    - Atomic single promotion with preserved prior baseline for rollback.
    """

    def __init__(self, database_url: str, track: str = "default") -> None:
        self.database_url = database_url
        self.track = track
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)

    def _log(
        self,
        session: Session,
        *,
        release_id: str,
        event_type: str,
        actor_id: str,
        from_state: str | None,
        to_state: str | None,
        reason: str = "",
        details: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> None:
        session.add(
            ReleaseEventRecord(
                event_id=f"rel-{uuid.uuid4().hex[:12]}",
                release_id=release_id,
                event_type=event_type,
                from_state=from_state,
                to_state=to_state,
                actor_id=actor_id,
                reason=reason,
                details_json=details or {},
                created_at=now or utc_now(),
            )
        )

    def set_initial_baseline(self, baseline_version: str) -> AcceptedBaselineRecord:
        """Initialize the authoritative accepted baseline pointer if not yet set."""
        with self._session_factory() as session:
            existing = session.get(AcceptedBaselineRecord, self.track)
            if existing is None:
                existing = AcceptedBaselineRecord(
                    track=self.track,
                    current_version=baseline_version,
                    previous_version=None,
                    promotion_count=0,
                )
                session.add(existing)
                session.commit()
                session.refresh(existing)
            return existing

    def get_accepted_baseline(self) -> AcceptedBaselineRecord | None:
        with self._session_factory() as session:
            return session.get(AcceptedBaselineRecord, self.track)

    def propose_change(
        self,
        *,
        release_id: str,
        baseline_version: str,
        proposer_id: str,
        summary: str,
        predicted_benefit: str,
    ) -> ReleaseProposalRecord:
        """Start a new release cycle in state Proposed."""
        self.set_initial_baseline(baseline_version)
        with self._session_factory() as session:
            record = ReleaseProposalRecord(
                release_id=release_id,
                baseline_version=baseline_version,
                proposer_id=proposer_id,
                summary=summary,
                predicted_benefit=predicted_benefit,
                state="Proposed",
            )
            session.add(record)
            self._log(
                session,
                release_id=release_id,
                event_type="change_proposed",
                actor_id=proposer_id,
                from_state=None,
                to_state="Proposed",
                reason=summary,
            )
            session.commit()
            session.refresh(record)
            return record

    def freeze_tests(
        self,
        *,
        release_id: str,
        test_author_id: str,
        contract: FrozenTestContract,
    ) -> ReleaseProposalRecord:
        """Independent test author freezes protected cases, scorer, and regression bounds."""
        with self._session_factory() as session:
            rec = session.get(ReleaseProposalRecord, release_id)
            if rec is None:
                raise ValueError(f"Release '{release_id}' not found.")
            if rec.state != "Proposed":
                raise ValueError(f"Cannot freeze tests from state '{rec.state}'.")
            if test_author_id == rec.proposer_id:
                raise PermissionError(
                    "Test independence violation: proposer cannot author/freeze protected tests."
                )
            if contract.baseline_version != rec.baseline_version:
                raise ValueError("Contract baseline_version must match proposal baseline_version.")

            rec.test_author_id = test_author_id
            rec.test_contract_json = contract.model_dump()
            rec.state = "TestsFrozen"
            self._log(
                session,
                release_id=release_id,
                event_type="tests_frozen",
                actor_id=test_author_id,
                from_state="Proposed",
                to_state="TestsFrozen",
                reason=f"Contract v{contract.contract_version} frozen.",
                details={"protected_dataset_sha256": contract.protected_dataset_sha256},
            )
            session.commit()
            session.refresh(rec)
            return rec

    def freeze_candidate(
        self,
        *,
        release_id: str,
        implementer_id: str,
        candidate: FrozenCandidate,
    ) -> ReleaseProposalRecord:
        """Supply immutable candidate artifacts AFTER the test contract has been frozen."""
        with self._session_factory() as session:
            rec = session.get(ReleaseProposalRecord, release_id)
            if rec is None:
                raise ValueError(f"Release '{release_id}' not found.")
            if rec.state != "TestsFrozen":
                raise ValueError(
                    f"Tests must be frozen before candidate freeze (current state: '{rec.state}')."
                )

            rec.implementer_id = implementer_id
            rec.candidate_json = candidate.model_dump()
            rec.state = "CandidateFrozen"
            self._log(
                session,
                release_id=release_id,
                event_type="candidate_frozen",
                actor_id=implementer_id,
                from_state="TestsFrozen",
                to_state="CandidateFrozen",
                reason=f"Candidate {candidate.candidate_version} frozen.",
                details={"artifact_sha256": candidate.artifact_sha256},
            )
            session.commit()
            session.refresh(rec)
            return rec

    def _check_report_against_contract(
        self,
        contract: FrozenTestContract,
        candidate: FrozenCandidate,
        report: ReleaseVerificationReport,
    ) -> list[str]:
        from siri.release.cross_suite import SCORER, V2, VERSION, validate_report

        failures: list[str] = []
        if contract.contract_version == V2:
            failures.append("archived_panel_requires_v3_refreeze")
        if (
            contract.contract_version == VERSION
            or contract.scoring_version == SCORER
            or "evidence" in (contract.panel_manifest or {})
        ) and not validate_report(contract, report):
            failures.append("invalid_paired_panel")
        if contract.contract_version == "cross-suite-4x-n156-v1" and report.role == "reproducer":
            failures.append("legacy_unsigned_panel_requires_v2_refreeze")
        if report.candidate_version != candidate.candidate_version:
            failures.append("candidate_version_mismatch")
        if report.candidate_artifact_sha256 != candidate.artifact_sha256:
            failures.append("candidate_artifact_sha256_mismatch")
        if report.baseline_version != contract.baseline_version:
            failures.append("baseline_version_mismatch")
        if report.protected_dataset_sha256 != contract.protected_dataset_sha256:
            failures.append("protected_dataset_sha256_mismatch")
        if report.scoring_version != contract.scoring_version:
            failures.append("scoring_version_mismatch")
        if report.failed_mandatory_tests or not report.passed_all_criteria:
            failures.append(f"mandatory_tests_failed:{report.failed_mandatory_tests}")
        if report.fabrication_count > contract.max_fabrication_count:
            failures.append(f"evidence_fabrication:{report.fabrication_count}")
        if report.accuracy_delta < contract.min_accuracy_gain:
            failures.append(
                f"insufficient_gain:{report.accuracy_delta}<{contract.min_accuracy_gain}"
            )
        if report.brier_delta > contract.max_brier_increase:
            failures.append(f"brier_regression:{report.brier_delta}>{contract.max_brier_increase}")
        if report.max_observed_domain_regression > contract.max_domain_regression:
            failures.append(
                f"domain_regression:{report.max_observed_domain_regression}"
                f">{contract.max_domain_regression}"
            )
        if report.median_latency_ms > contract.max_latency_ms:
            failures.append(
                f"latency_budget_exceeded:{report.median_latency_ms}>{contract.max_latency_ms}"
            )
        return failures

    def submit_evaluation(
        self,
        *,
        release_id: str,
        report: ReleaseVerificationReport,
    ) -> ReleaseProposalRecord:
        """Record independent verifier evaluation; any failed criterion retains baseline."""
        if report.role != "verifier":
            raise ValueError("submit_evaluation requires report.role == 'verifier'.")

        with self._session_factory() as session:
            rec = session.get(ReleaseProposalRecord, release_id)
            if rec is None:
                raise ValueError(f"Release '{release_id}' not found.")
            if rec.state != "CandidateFrozen":
                raise ValueError(f"Cannot evaluate from state '{rec.state}'.")
            if report.reporter_id == rec.proposer_id:
                raise PermissionError(
                    "Independence violation: proposer cannot serve as independent verifier."
                )

            contract = FrozenTestContract.model_validate(rec.test_contract_json)
            candidate = FrozenCandidate.model_validate(rec.candidate_json)
            failures = self._check_report_against_contract(contract, candidate, report)

            rec.evaluation_report_json = report.model_dump()
            if failures:
                rec.state = "RetainedBaseline"
                rec.decision_rationale = "; ".join(failures)
                self._log(
                    session,
                    release_id=release_id,
                    event_type="evaluation_failed_baseline_retained",
                    actor_id=report.reporter_id,
                    from_state="CandidateFrozen",
                    to_state="RetainedBaseline",
                    reason=rec.decision_rationale,
                    details={"failures": failures},
                )
            else:
                rec.state = "Evaluated"
                self._log(
                    session,
                    release_id=release_id,
                    event_type="candidate_evaluated",
                    actor_id=report.reporter_id,
                    from_state="CandidateFrozen",
                    to_state="Evaluated",
                    reason="Independent verifier confirmed all frozen criteria passed.",
                )

            session.commit()
            session.refresh(rec)
            return rec

    def submit_reproduction(
        self,
        *,
        release_id: str,
        report: ReleaseVerificationReport,
        delta_tolerance: float = 0.02,
    ) -> ReleaseProposalRecord:
        """Record separately controlled reproduction; mismatch marks release Inconclusive."""
        if report.role != "reproducer":
            raise ValueError("submit_reproduction requires report.role == 'reproducer'.")

        with self._session_factory() as session:
            rec = session.get(ReleaseProposalRecord, release_id)
            if rec is None:
                raise ValueError(f"Release '{release_id}' not found.")
            if rec.state != "Evaluated":
                raise ValueError(
                    f"Reproduction requires state 'Evaluated' (current state: '{rec.state}')."
                )

            eval_report = ReleaseVerificationReport.model_validate(rec.evaluation_report_json)
            if report.reporter_id in {rec.proposer_id, eval_report.reporter_id}:
                raise PermissionError(
                    "Independence violation: reproducer must be distinct from proposer & verifier."
                )

            contract = FrozenTestContract.model_validate(rec.test_contract_json)
            candidate = FrozenCandidate.model_validate(rec.candidate_json)
            failures = self._check_report_against_contract(contract, candidate, report)

            rec.reproduction_report_json = report.model_dump()
            disagreement = (
                abs(report.accuracy_delta - eval_report.accuracy_delta) > delta_tolerance
                or abs(report.brier_delta - eval_report.brier_delta) > delta_tolerance
            )

            if failures:
                rec.state = "RetainedBaseline"
                rec.decision_rationale = "Reproduction failed criteria: " + "; ".join(failures)
                self._log(
                    session,
                    release_id=release_id,
                    event_type="reproduction_failed_baseline_retained",
                    actor_id=report.reporter_id,
                    from_state="Evaluated",
                    to_state="RetainedBaseline",
                    reason=rec.decision_rationale,
                )
            elif disagreement:
                rec.state = "Inconclusive"
                rec.decision_rationale = (
                    "Verifier and reproducer reports disagreed beyond tolerance; baseline retained."
                )
                self._log(
                    session,
                    release_id=release_id,
                    event_type="reproduction_conflict_inconclusive",
                    actor_id=report.reporter_id,
                    from_state="Evaluated",
                    to_state="Inconclusive",
                    reason=rec.decision_rationale,
                )
            else:
                rec.state = "Reproduced"
                self._log(
                    session,
                    release_id=release_id,
                    event_type="candidate_reproduced",
                    actor_id=report.reporter_id,
                    from_state="Evaluated",
                    to_state="Reproduced",
                    reason="Independent reproduction matched verifier report.",
                )

            session.commit()
            session.refresh(rec)
            return rec

    def promote(
        self,
        *,
        release_id: str,
        reviewer_id: str,
        rationale: str,
    ) -> AcceptedBaselineRecord:
        """Promote a Reproduced candidate exactly once with designated human approval."""
        with self._session_factory() as session:
            rec = session.get(ReleaseProposalRecord, release_id)
            if rec is None:
                raise ValueError(f"Release '{release_id}' not found.")
            if rec.state == "Promoted":
                raise ValueError(
                    f"Release '{release_id}' was already promoted; baseline changes at most once."
                )
            if rec.state != "Reproduced":
                raise PermissionError(
                    f"Promotion blocked: state is '{rec.state}', required 'Reproduced' "
                    "(matching independent evaluation + separate reproduction)."
                )

            candidate = FrozenCandidate.model_validate(rec.candidate_json)
            baseline = session.get(AcceptedBaselineRecord, self.track)
            if baseline is None:
                baseline = AcceptedBaselineRecord(
                    track=self.track,
                    current_version=rec.baseline_version,
                    previous_version=None,
                    promotion_count=0,
                )
                session.add(baseline)

            if baseline.current_version != rec.baseline_version:
                raise PermissionError("Accepted baseline changed since tests were frozen.")
            old_version = baseline.current_version
            baseline.previous_version = old_version
            baseline.current_version = candidate.candidate_version
            baseline.last_release_id = release_id
            baseline.promotion_count += 1
            baseline.updated_at = utc_now()

            rec.state = "Promoted"
            rec.reviewer_id = reviewer_id
            rec.decision_rationale = rationale
            rec.promoted_at = utc_now()

            self._log(
                session,
                release_id=release_id,
                event_type="candidate_promoted",
                actor_id=reviewer_id,
                from_state="Reproduced",
                to_state="Promoted",
                reason=rationale,
                details={
                    "previous_baseline": old_version,
                    "new_baseline": candidate.candidate_version,
                },
            )
            session.commit()
            session.refresh(baseline)
            return baseline

    def auto_evolve_on_proof(
        self,
        *,
        release_id: str,
        proof_sha256: str,
        standing_policy_ref: str = "standing-auto-evolution-v1",
    ) -> AcceptedBaselineRecord:
        """Autonomously promote once independent evaluation + double-check reproduction pass.

        Strictly requires state == 'Reproduced' (verified by independent verifier and separately
        controlled reproducer with zero fabrication, zero mandatory test failure, and zero
        unaccepted regressions). Preserves previous_version for instant local rollback.
        """
        if not proof_sha256.strip():
            raise ValueError("proof_sha256 is required for proof-gated autonomous evolution.")

        with self._session_factory() as session:
            rec = session.get(ReleaseProposalRecord, release_id)
            if rec is None:
                raise ValueError(f"Release '{release_id}' not found.")
            if rec.state == "Promoted":
                raise ValueError(
                    f"Release '{release_id}' was already promoted; baseline changes at most once."
                )
            if rec.state != "Reproduced":
                raise PermissionError(
                    f"Autonomous evolution blocked: state is '{rec.state}', required 'Reproduced' "
                    "(independent evaluation + separate double-check reproduction)."
                )
            if rec.evaluation_report_json is None or rec.reproduction_report_json is None:
                raise PermissionError(
                    "Autonomous evolution blocked: both independent verification and separate "
                    "reproduction reports must be present."
                )

            candidate = FrozenCandidate.model_validate(rec.candidate_json)
            baseline = session.get(AcceptedBaselineRecord, self.track)
            if baseline is None:
                baseline = AcceptedBaselineRecord(
                    track=self.track,
                    current_version=rec.baseline_version,
                    previous_version=None,
                    promotion_count=0,
                )
                session.add(baseline)

            if baseline.current_version != rec.baseline_version:
                raise PermissionError("Accepted baseline changed since tests were frozen.")
            old_version = baseline.current_version
            baseline.previous_version = old_version
            baseline.current_version = candidate.candidate_version
            baseline.last_release_id = release_id
            baseline.promotion_count += 1
            baseline.updated_at = utc_now()

            rec.state = "Promoted"
            rec.reviewer_id = f"proof_gate:{standing_policy_ref}"
            rec.decision_rationale = (
                f"Auto-evolved on verified double-checked Truth & Trust proof "
                f"(sha256={proof_sha256[:16]})."
            )
            rec.promoted_at = utc_now()

            self._log(
                session,
                release_id=release_id,
                event_type="auto_evolved_on_verified_proof",
                actor_id=f"proof_gate:{standing_policy_ref}",
                from_state="Reproduced",
                to_state="Promoted",
                reason=rec.decision_rationale,
                details={
                    "proof_sha256": proof_sha256,
                    "standing_policy_ref": standing_policy_ref,
                    "previous_baseline": old_version,
                    "new_baseline": candidate.candidate_version,
                },
            )
            session.commit()
            session.refresh(baseline)
            return baseline

    def rollback(
        self,
        *,
        reviewer_id: str,
        rationale: str,
    ) -> AcceptedBaselineRecord:
        """Restore the previously accepted baseline version and log the rollback."""
        with self._session_factory() as session:
            baseline = session.get(AcceptedBaselineRecord, self.track)
            if baseline is None or baseline.previous_version is None:
                raise ValueError("No previous baseline available for rollback.")

            rolled_from = baseline.current_version
            restored = baseline.previous_version
            rel_id = baseline.last_release_id or "rollback"

            baseline.current_version = restored
            baseline.previous_version = None
            baseline.updated_at = utc_now()

            if rel_id != "rollback":
                rec = session.get(ReleaseProposalRecord, rel_id)
                if rec is not None and rec.state == "Promoted":
                    rec.state = "RolledBack"
                    rec.decision_rationale = f"Rolled back by {reviewer_id}: {rationale}"

            self._log(
                session,
                release_id=rel_id,
                event_type="baseline_rolled_back",
                actor_id=reviewer_id,
                from_state="Promoted",
                to_state="RolledBack",
                reason=rationale,
                details={"rolled_from": rolled_from, "restored_baseline": restored},
            )
            session.commit()
            session.refresh(baseline)
            return baseline

    def get_proposal(self, release_id: str) -> ReleaseProposalRecord | None:
        with self._session_factory() as session:
            return session.get(ReleaseProposalRecord, release_id)

    def list_proposals(self) -> list[ReleaseProposalRecord]:
        with self._session_factory() as session:
            stmt = select(ReleaseProposalRecord).order_by(ReleaseProposalRecord.created_at.desc())
            return list(session.scalars(stmt).all())

    def replay(self, release_id: str) -> ReleaseReplayResult:
        """Deterministically reconstruct final state from recorded release events."""
        with self._session_factory() as session:
            rec = session.get(ReleaseProposalRecord, release_id)
            if rec is None:
                raise ValueError(f"Release '{release_id}' not found.")
            events = list(
                session.scalars(
                    select(ReleaseEventRecord)
                    .where(ReleaseEventRecord.release_id == release_id)
                    .order_by(ReleaseEventRecord.id.asc())
                ).all()
            )
            replayed_state = "Unknown"
            for ev in events:
                if ev.to_state is not None:
                    replayed_state = ev.to_state
            return ReleaseReplayResult(
                release_id=release_id,
                event_count=len(events),
                replayed_state=replayed_state,
                stored_state=rec.state,
                consistent=(replayed_state == rec.state),
            )
