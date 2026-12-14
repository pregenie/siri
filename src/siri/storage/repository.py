"""Repository API for models, datasets, evaluation runs, and human approvals."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, joinedload, sessionmaker

from siri.storage.database import create_session_factory
from siri.storage.models import (
    ApprovalRecord,
    DatasetRecord,
    EvalItemRecord,
    EvalRunRecord,
    ModelRecord,
    ProposalRecord,
)


class SiriRepository:
    """High-level persistence facade over SQLite or PostgreSQL."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)

    def seed_models_from_yaml(self, config_path: Path) -> int:
        """Upsert model registry entries from configs/models.yaml. Returns inserted count."""
        payload = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        entries = payload.get("models", [])
        inserted = 0
        with self._session_factory() as session:
            for entry in entries:
                existing = session.get(ModelRecord, entry["model_id"])
                if existing is None:
                    session.add(
                        ModelRecord(
                            model_id=entry["model_id"],
                            family=entry["family"],
                            base_model=entry["base_model"],
                            parent_model_id=entry.get("parent_model_id"),
                            role=entry.get("role", "candidate"),
                            specialization_mode=entry.get("specialization_mode", "independent"),
                            attributes=list(entry.get("attributes", [])),
                            hardware_tier=entry.get("hardware_tier", "accessibility_baseline"),
                            maturity_status=entry.get("maturity_status", "proposed"),
                            adapter_path=entry.get("adapter_path"),
                            description=entry.get("description", ""),
                        )
                    )
                    inserted += 1
            session.commit()
        return inserted

    def register_model(
        self,
        *,
        model_id: str,
        family: str,
        base_model: str,
        role: str = "candidate",
        specialization_mode: str = "independent",
        attributes: list[str] | None = None,
        parent_model_id: str | None = None,
        hardware_tier: str = "accessibility_baseline",
        adapter_path: str | None = None,
        description: str = "",
    ) -> ModelRecord:
        """Create or update a registered control or candidate model."""
        with self._session_factory() as session:
            existing = session.get(ModelRecord, model_id)
            if existing is not None:
                existing.family = family
                existing.base_model = base_model
                existing.parent_model_id = parent_model_id
                existing.role = role
                existing.specialization_mode = specialization_mode
                existing.attributes = list(attributes or [])
                existing.hardware_tier = hardware_tier
                existing.adapter_path = adapter_path
                existing.description = description
                session.commit()
                session.refresh(existing)
                return existing

            record = ModelRecord(
                model_id=model_id,
                family=family,
                base_model=base_model,
                parent_model_id=parent_model_id,
                role=role,
                specialization_mode=specialization_mode,
                attributes=list(attributes or []),
                hardware_tier=hardware_tier,
                maturity_status="control" if role == "control" else "proposed",
                adapter_path=adapter_path,
                description=description,
            )
            session.add(record)
            session.commit()
            session.refresh(record)
            return record

    def get_model(self, model_id: str) -> ModelRecord | None:
        with self._session_factory() as session:
            return session.get(ModelRecord, model_id)

    def list_models(self) -> list[ModelRecord]:
        with self._session_factory() as session:
            stmt = select(ModelRecord).order_by(ModelRecord.role.desc(), ModelRecord.model_id.asc())
            return list(session.scalars(stmt).all())

    def get_or_create_dataset(
        self,
        *,
        name: str,
        version: str,
        split: str,
        sha256: str,
        item_count: int,
        source_path: str,
    ) -> DatasetRecord:
        with self._session_factory() as session:
            stmt = select(DatasetRecord).where(
                DatasetRecord.name == name,
                DatasetRecord.version == version,
                DatasetRecord.split == split,
                DatasetRecord.sha256 == sha256,
            )
            existing = session.scalar(stmt)
            if existing is not None:
                return existing

            record = DatasetRecord(
                name=name,
                version=version,
                split=split,
                sha256=sha256,
                item_count=item_count,
                source_path=source_path,
            )
            session.add(record)
            session.commit()
            session.refresh(record)
            return record

    def save_eval_run(
        self,
        *,
        run: EvalRunRecord,
        items: Sequence[EvalItemRecord],
    ) -> EvalRunRecord:
        with self._session_factory() as session:
            session.add(run)
            session.flush()
            for item in items:
                item.run_id = run.run_id
                session.add(item)

            model = session.get(ModelRecord, run.model_id)
            if (
                model is not None
                and model.role != "control"
                and model.maturity_status == "proposed"
            ):
                model.maturity_status = "evaluated"

            session.commit()
            session.refresh(run)
            return run

    def get_run(self, run_id: str) -> EvalRunRecord | None:
        with self._session_factory() as session:
            stmt = (
                select(EvalRunRecord)
                .options(
                    joinedload(EvalRunRecord.items),
                    joinedload(EvalRunRecord.dataset),
                    joinedload(EvalRunRecord.model),
                )
                .where(EvalRunRecord.run_id == run_id)
            )
            return session.scalars(stmt).unique().first()

    def list_runs(self, limit: int = 25) -> list[EvalRunRecord]:
        with self._session_factory() as session:
            stmt = (
                select(EvalRunRecord)
                .options(joinedload(EvalRunRecord.dataset), joinedload(EvalRunRecord.model))
                .order_by(desc(EvalRunRecord.created_at))
                .limit(limit)
            )
            return list(session.scalars(stmt).unique().all())

    def record_approval(
        self,
        *,
        model_id: str,
        control_run_id: str,
        candidate_run_id: str,
        decision: str,
        reviewer: str,
        rationale: str,
        comparison_summary: dict[str, Any],
    ) -> ApprovalRecord:
        if decision not in {"approved", "rejected"}:
            raise ValueError("Decision must be 'approved' or 'rejected'")

        with self._session_factory() as session:
            model = session.get(ModelRecord, model_id)
            if model is None:
                raise ValueError(f"Unknown model_id '{model_id}'")

            if decision == "approved":
                proposal = session.scalar(
                    select(ProposalRecord).where(ProposalRecord.candidate_model_id == model_id)
                )
                if proposal and (
                    proposal.promotion_status != "queued_for_human_approval"
                    or proposal.control_held_out_run_id != control_run_id
                    or proposal.candidate_held_out_run_id != candidate_run_id
                    or proposal.payload_json.get("challenge_failures")
                    or not proposal.payload_json.get("challenge_sha256")
                ):
                    raise ValueError(
                        "Approval requires the passing paired challenge and matching runs."
                    )

            record = ApprovalRecord(
                model_id=model_id,
                control_run_id=control_run_id,
                candidate_run_id=candidate_run_id,
                decision=decision,
                reviewer=reviewer,
                rationale=rationale,
                comparison_summary_json=comparison_summary,
            )
            session.add(record)

            if model.role != "control":
                model.maturity_status = "demonstrated" if decision == "approved" else "rejected"

            session.commit()
            session.refresh(record)
            return record

    def list_approvals(self, model_id: str | None = None) -> list[ApprovalRecord]:
        with self._session_factory() as session:
            stmt = select(ApprovalRecord).order_by(desc(ApprovalRecord.created_at))
            if model_id is not None:
                stmt = stmt.where(ApprovalRecord.model_id == model_id)
            return list(session.scalars(stmt).all())

    def save_proposal(self, record: ProposalRecord) -> ProposalRecord:
        with self._session_factory() as session:
            session.add(record)
            candidate = session.get(ModelRecord, record.candidate_model_id)
            if candidate is not None and candidate.role != "control":
                if record.promotion_status in {"rejected_leakage", "rejected_regression"}:
                    candidate.maturity_status = "rejected"
                elif record.promotion_status == "auto_evolved_on_verified_proof":
                    candidate.maturity_status = "demonstrated"
            session.commit()
            session.refresh(record)
            return record

    def get_proposal(self, cycle_id: str) -> ProposalRecord | None:
        with self._session_factory() as session:
            return session.get(ProposalRecord, cycle_id)

    def list_proposals(self, limit: int = 25) -> list[ProposalRecord]:
        with self._session_factory() as session:
            stmt = select(ProposalRecord).order_by(desc(ProposalRecord.created_at)).limit(limit)
            return list(session.scalars(stmt).all())
