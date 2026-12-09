"""Independent evidence deduplication and conflict evaluation for pool workloads."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import BaseModel

from siri.storage.models import PoolEvidenceRecord


def as_utc(dt: datetime) -> datetime:
    """Normalize SQLite naive datetimes to timezone-aware UTC."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


class EvidenceSummary(BaseModel):
    """Deduplicated independent observation counts for a workload version."""

    workload_version: str
    total_records: int
    independent_approved_sources: int
    independent_conflict_sources: int
    copied_duplicate_records: int
    has_conflict: bool


def evaluate_workload_evidence(
    records: Sequence[PoolEvidenceRecord],
    workload_version: str,
    now: datetime,
) -> EvidenceSummary:
    """Deduplicate observations by origin_source_id; 10 copies of 1 receipt = 1 observation."""
    approved_sources: set[str] = set()
    conflict_sources: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    active_count = 0
    duplicates = 0

    now_utc = as_utc(now)
    for rec in records:
        if rec.workload_version != workload_version or rec.revoked:
            continue
        if rec.expires_at is not None and as_utc(rec.expires_at) <= now_utc:
            continue

        active_count += 1
        key = (rec.origin_source_id, rec.verdict)
        if key in seen_pairs:
            duplicates += 1
        else:
            seen_pairs.add(key)

        if rec.verdict == "approved":
            approved_sources.add(rec.origin_source_id)
        elif rec.verdict in {"invalid", "policy_violation"}:
            conflict_sources.add(rec.origin_source_id)

    return EvidenceSummary(
        workload_version=workload_version,
        total_records=active_count,
        independent_approved_sources=len(approved_sources),
        independent_conflict_sources=len(conflict_sources),
        copied_duplicate_records=duplicates,
        has_conflict=len(conflict_sources) > 0,
    )
