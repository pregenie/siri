"""Executable Development Lifecycle State Machine enforcing agent role separation."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from siri.dev_agents.schema import (
    AgentAssignment,
    AgentEvaluationMetrics,
    AgentResult,
    DevState,
)
from siri.provenance import utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import DevLifecycleRecord, DevTransitionRecord


class DevLifecycleController:
    """Enforces Interviewing -> SpecApproved -> Modeled -> TestsFrozen -> Implemented ->
    Verified -> Accepted (with ReworkRequested feedback loops and strict role separation)."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)

    def _record_transition(
        self,
        session: Session,
        rec: DevLifecycleRecord,
        *,
        to_state: DevState,
        assignment: AgentAssignment,
        result: AgentResult,
    ) -> None:
        prev = rec.state
        rec.state = to_state
        rec.tokens_consumed += result.tokens_consumed
        rec.energy_wh = round(rec.energy_wh + result.energy_wh, 6)
        rec.updated_at = utc_now()

        artifacts = dict(rec.artifacts_json)
        artifacts[f"{assignment.role}:{to_state}"] = result.deliverables
        rec.artifacts_json = artifacts

        session.add(
            DevTransitionRecord(
                feature_id=rec.feature_id,
                agent_id=assignment.agent_id,
                agent_role=assignment.role,
                from_state=prev,
                to_state=to_state,
                assignment_json=assignment.model_dump(),
                result_json=result.model_dump(),
            )
        )

    def start_feature(
        self,
        *,
        feature_id: str,
        project_name: str,
        requirement_summary: str,
        assignment: AgentAssignment,
        result: AgentResult,
    ) -> DevLifecycleRecord:
        if assignment.role != "Interviewer":
            raise ValueError("start_feature requires an Interviewer assignment.")
        with self._session_factory() as session:
            rec = DevLifecycleRecord(
                feature_id=feature_id,
                project_name=project_name,
                requirement_summary=requirement_summary,
                state="Interviewing",
                spec_version=assignment.spec_version,
            )
            session.add(rec)
            session.flush()
            self._record_transition(
                session, rec, to_state="SpecApproved", assignment=assignment, result=result
            )
            rec.human_interventions += 1
            session.commit()
            session.refresh(rec)
            return rec

    def model_states(
        self,
        *,
        feature_id: str,
        assignment: AgentAssignment,
        result: AgentResult,
    ) -> DevLifecycleRecord:
        if assignment.role not in {"Architect", "StateModeler"}:
            raise ValueError("model_states requires Architect or StateModeler role.")
        with self._session_factory() as session:
            rec = session.get(DevLifecycleRecord, feature_id)
            if rec is None or rec.state != "SpecApproved":
                raise ValueError("Feature must be in 'SpecApproved' state before state modeling.")
            self._record_transition(
                session, rec, to_state="Modeled", assignment=assignment, result=result
            )
            session.commit()
            session.refresh(rec)
            return rec

    def freeze_independent_tests(
        self,
        *,
        feature_id: str,
        assignment: AgentAssignment,
        result: AgentResult,
    ) -> DevLifecycleRecord:
        if assignment.role != "TestDesigner":
            raise ValueError("freeze_independent_tests requires TestDesigner role.")
        with self._session_factory() as session:
            rec = session.get(DevLifecycleRecord, feature_id)
            if rec is None or rec.state != "Modeled":
                raise ValueError("Feature must be in 'Modeled' state before freezing tests.")
            rec.test_designer_id = assignment.agent_id
            self._record_transition(
                session, rec, to_state="TestsFrozen", assignment=assignment, result=result
            )
            session.commit()
            session.refresh(rec)
            return rec

    def submit_implementation(
        self,
        *,
        feature_id: str,
        assignment: AgentAssignment,
        result: AgentResult,
    ) -> DevLifecycleRecord:
        if assignment.role != "Implementer":
            raise ValueError("submit_implementation requires Implementer role.")
        with self._session_factory() as session:
            rec = session.get(DevLifecycleRecord, feature_id)
            if rec is None or rec.state not in {"TestsFrozen", "ReworkRequested"}:
                raise ValueError(
                    "Implementation requires 'TestsFrozen' or 'ReworkRequested' state."
                )
            if assignment.agent_id == rec.test_designer_id:
                raise PermissionError(
                    "Access rule violation: Implementer cannot be the same agent as TestDesigner."
                )
            rec.implementer_id = assignment.agent_id
            self._record_transition(
                session, rec, to_state="Implemented", assignment=assignment, result=result
            )
            session.commit()
            session.refresh(rec)
            return rec

    def verify_build(
        self,
        *,
        feature_id: str,
        assignment: AgentAssignment,
        result: AgentResult,
        passed: bool,
    ) -> DevLifecycleRecord:
        if assignment.role != "Verifier":
            raise ValueError("verify_build requires Verifier role.")
        with self._session_factory() as session:
            rec = session.get(DevLifecycleRecord, feature_id)
            if rec is None or rec.state != "Implemented":
                raise ValueError("Verification requires 'Implemented' state.")
            if assignment.agent_id == rec.implementer_id:
                raise PermissionError(
                    "Independence violation: Verifier must be separately controlled from "
                    "Implementer."
                )
            rec.verifier_id = assignment.agent_id
            if passed:
                next_state: DevState = "Verified"
            else:
                next_state = "ReworkRequested"
                rec.rework_cycles += 1
            self._record_transition(
                session, rec, to_state=next_state, assignment=assignment, result=result
            )
            session.commit()
            session.refresh(rec)
            return rec

    def human_accept(
        self,
        *,
        feature_id: str,
        assignment: AgentAssignment,
        result: AgentResult,
    ) -> DevLifecycleRecord:
        if assignment.role != "Reviewer":
            raise ValueError("human_accept requires Reviewer role.")
        with self._session_factory() as session:
            rec = session.get(DevLifecycleRecord, feature_id)
            if rec is None or rec.state != "Verified":
                raise PermissionError(
                    "Acceptance blocked: feature must pass independent verification ('Verified')."
                )
            if assignment.agent_id == rec.implementer_id:
                raise PermissionError(
                    "Governance violation: Implementer cannot grant itself acceptance authority."
                )
            rec.reviewer_id = assignment.agent_id
            rec.human_interventions += 1
            self._record_transition(
                session, rec, to_state="Accepted", assignment=assignment, result=result
            )
            session.commit()
            session.refresh(rec)
            return rec

    def compute_metrics(self) -> AgentEvaluationMetrics:
        with self._session_factory() as session:
            rows = list(session.scalars(select(DevLifecycleRecord)).all())
            if not rows:
                return AgentEvaluationMetrics(
                    features_evaluated=0,
                    accepted_count=0,
                    first_pass_acceptance_rate=0.0,
                    mean_rework_cycles=0.0,
                    total_tokens_consumed=0,
                    total_energy_wh=0.0,
                    total_human_interventions=0,
                )
            accepted = [r for r in rows if r.state == "Accepted"]
            first_pass = [r for r in accepted if r.rework_cycles == 0]
            return AgentEvaluationMetrics(
                features_evaluated=len(rows),
                accepted_count=len(accepted),
                first_pass_acceptance_rate=round(len(first_pass) / len(rows), 4),
                mean_rework_cycles=round(sum(r.rework_cycles for r in rows) / len(rows), 4),
                total_tokens_consumed=sum(r.tokens_consumed for r in rows),
                total_energy_wh=round(sum(r.energy_wh for r in rows), 6),
                total_human_interventions=sum(r.human_interventions for r in rows),
            )
