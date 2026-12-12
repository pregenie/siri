"""Validated multichannel sensor streams, clock contracts, origin-root lineage & ring buffers.

Implements Section 3 & Section 8 (`observations/streams.py`) of SIRI Temporal Spec 1.0:
- Enforces t_start <= t_end <= t and t_end <= t_available <= cutoff <= committed_at.
- Preserves timezone-aware UTC timestamps and explicit clock error bounds (rejects ambiguous
  temporal order when uncertainty overlaps the cutoff).
- Quarantines duplicate `(stream_id, boot_id, sequence)` blocks with conflicting content digests.
- Traces shared `origin_root_ids` across distinct owners and transforms (10 copies = 1 root).
- Never substitutes zero for missing/gap samples; preserves explicit quality & validity masks.
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from siri.observations.units import resolve_unit
from siri.pool.evidence import as_utc
from siri.provenance import utc_now

PrivacyScope = Literal["private_local", "site_private", "public"]
IngestStatus = Literal["accepted", "duplicate_idempotent", "quarantined_conflict"]
QualityFlag = Literal[
    "ok", "gap", "clipped", "drifting", "frame_changed", "uncalibrated", "missing"
]


def canonical_digest(payload: object) -> str:
    """Deterministic SHA-256 over canonical JSON payload."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _default_quality_flags() -> list[QualityFlag]:
    return ["ok"]


class SignalBlock(BaseModel):
    """Append-only multichannel sensor block with explicit clock, quality, and lineage."""

    schema_version: int = 1
    record_id: str
    stream_id: str
    boot_id: str = "boot-0"
    sequence: int = Field(ge=0)
    emitter_id: str
    owner_id: str
    privacy_scope: PrivacyScope = "site_private"
    sample_start: datetime
    sample_end: datetime
    available_at: datetime
    arrival_at: datetime | None = None
    timing_error_s: float = Field(default=0.0, ge=0.0)
    sample_rate_hz: float = Field(gt=0.0)
    unit: str
    coordinate_frame: str = "world"
    calibration_id: str = "cal-default"
    calibration_group: str | None = None
    origin_root_ids: list[str] = Field(min_length=1)
    derived_from_block_ids: list[str] = Field(default_factory=list)
    # Multichannel values: shape [n_samples][n_channels], None denotes missing sample (never 0!)
    values: list[list[float | None]] = Field(default_factory=list)
    valid_mask: list[bool] = Field(default_factory=list)
    quality_flags: list[QualityFlag] = Field(default_factory=_default_quality_flags)
    content_digest: str = ""

    def compute_digest(self) -> str:
        body = self.model_dump(mode="json", exclude={"content_digest", "arrival_at"})
        return canonical_digest(body)


class IngestReceipt(BaseModel):
    """Receipt returned by StreamIngestionStore.ingest()."""

    block_id: str
    stream_id: str
    boot_id: str
    sequence: int
    status: IngestStatus
    content_digest: str
    received_at: datetime = Field(default_factory=utc_now)
    reason: str = ""


class EvidenceManifest(BaseModel):
    """Frozen, prefix-only evidence manifest bound to an exact event boundary and cutoff."""

    schema_version: int = 1
    manifest_id: str
    event_boundary: datetime
    information_cutoff: datetime
    committed_at: datetime
    block_ids: list[str]
    block_digests: list[str]
    unique_origin_roots: list[str]
    max_available_at: datetime | None = None
    has_quality_degradation: bool = False
    degradation_flags: list[str] = Field(default_factory=list)
    content_digest: str = ""


class StreamIngestionStore:
    """Bounded timestamp-ordered ring store enforcing clock, lineage, and digest invariants."""

    def __init__(self, *, max_blocks_per_stream: int = 4096) -> None:
        self.max_blocks_per_stream = max_blocks_per_stream
        self._by_key: dict[tuple[str, str, int], SignalBlock] = {}
        self._by_id: dict[str, SignalBlock] = {}
        self._rings: dict[str, deque[str]] = {}
        self.quarantined_conflicts: list[tuple[SignalBlock, str]] = []

    def ingest(self, block: SignalBlock, *, receipt_time: datetime | None = None) -> IngestReceipt:
        """Validate chronology, unit, quality mask, and unique (stream, boot, sequence)."""
        resolve_unit(block.unit)
        start_u = as_utc(block.sample_start)
        end_u = as_utc(block.sample_end)
        avail_u = as_utc(block.available_at)
        err = timedelta(seconds=block.timing_error_s)
        if start_u > end_u:
            raise ValueError("Invalid SignalBlock chronology: sample_start > sample_end.")
        if end_u > avail_u + err:
            raise ValueError("Invalid SignalBlock chronology: sample_end > available_at.")

        # Validate mask length against values without fabricating zeros
        if block.valid_mask and len(block.valid_mask) != len(block.values):
            raise ValueError("valid_mask length must match values length.")
        if not block.valid_mask and block.values:
            mask = [all(v is not None for v in row) for row in block.values]
        else:
            mask = list(block.valid_mask)

        # Normalize digest
        norm_block = block.model_copy(
            update={
                "sample_start": start_u,
                "sample_end": end_u,
                "available_at": avail_u,
                "arrival_at": as_utc(receipt_time) if receipt_time else utc_now(),
                "valid_mask": mask,
            }
        )
        digest = norm_block.content_digest or norm_block.compute_digest()
        norm_block = norm_block.model_copy(update={"content_digest": digest})

        key = (norm_block.stream_id, norm_block.boot_id, norm_block.sequence)
        existing = self._by_key.get(key)
        if existing is not None:
            if existing.content_digest == digest:
                return IngestReceipt(
                    block_id=existing.record_id,
                    stream_id=existing.stream_id,
                    boot_id=existing.boot_id,
                    sequence=existing.sequence,
                    status="duplicate_idempotent",
                    content_digest=digest,
                    reason="Identical (stream, boot, sequence) digest already stored.",
                )
            self.quarantined_conflicts.append((norm_block, existing.content_digest))
            return IngestReceipt(
                block_id=norm_block.record_id,
                stream_id=norm_block.stream_id,
                boot_id=norm_block.boot_id,
                sequence=norm_block.sequence,
                status="quarantined_conflict",
                content_digest=digest,
                reason=(
                    f"Conflicting digest for {key}: existing={existing.content_digest[:12]} "
                    f"vs incoming={digest[:12]}."
                ),
            )

        self._by_key[key] = norm_block
        self._by_id[norm_block.record_id] = norm_block
        ring = self._rings.setdefault(
            norm_block.stream_id, deque(maxlen=self.max_blocks_per_stream)
        )
        ring.append(norm_block.record_id)
        return IngestReceipt(
            block_id=norm_block.record_id,
            stream_id=norm_block.stream_id,
            boot_id=norm_block.boot_id,
            sequence=norm_block.sequence,
            status="accepted",
            content_digest=digest,
        )

    def build_prefix_manifest(
        self,
        *,
        manifest_id: str,
        stream_ids: Sequence[str],
        event_boundary: datetime,
        information_cutoff: datetime,
        committed_at: datetime,
        strict_reject_future_ids: Sequence[str] = (),
    ) -> EvidenceManifest:
        """Freeze a strictly causal prefix manifest obeying Section 3 clock inequalities.

        Requires for every included block:
          sample_start <= sample_end <= event_boundary
          sample_end <= available_at + timing_error_s <= information_cutoff <= committed_at
        """
        eb = as_utc(event_boundary)
        cutoff = as_utc(information_cutoff)
        comm = as_utc(committed_at)
        if cutoff > comm:
            raise ValueError("Clock contract violation: information_cutoff > committed_at.")

        for req_id in strict_reject_future_ids:
            blk = self._by_id.get(req_id)
            if blk is None:
                raise ValueError(f"Unknown required block '{req_id}'.")
            err = timedelta(seconds=blk.timing_error_s)
            if blk.sample_end > eb:
                raise ValueError(f"Future sample rejected: '{req_id}' sample_end > event_boundary.")
            if blk.available_at + err > cutoff:
                raise ValueError(
                    f"Future/ambiguous availability rejected: '{req_id}' "
                    "available_at + timing_error_s > information_cutoff."
                )

        included: list[SignalBlock] = []
        for sid in stream_ids:
            for bid in self._rings.get(sid, ()):
                blk = self._by_id[bid]
                err = timedelta(seconds=blk.timing_error_s)
                if blk.sample_end <= eb and (blk.available_at + err) <= cutoff:
                    included.append(blk)

        included.sort(key=lambda b: (b.sample_end, b.stream_id, b.sequence))
        roots: set[str] = set()
        degrad: list[str] = []
        for blk in included:
            roots.update(blk.origin_root_ids)
            for fl in blk.quality_flags:
                if fl != "ok":
                    degrad.append(f"{blk.record_id}:{fl}")
            if blk.valid_mask and not all(blk.valid_mask):
                degrad.append(f"{blk.record_id}:masked_gap")

        max_avail = max((b.available_at for b in included), default=None)
        manifest = EvidenceManifest(
            manifest_id=manifest_id,
            event_boundary=eb,
            information_cutoff=cutoff,
            committed_at=comm,
            block_ids=[b.record_id for b in included],
            block_digests=[b.content_digest for b in included],
            unique_origin_roots=sorted(roots),
            max_available_at=max_avail,
            has_quality_degradation=bool(degrad),
            degradation_flags=sorted(set(degrad)),
        )
        return manifest.model_copy(
            update={"content_digest": canonical_digest(manifest.model_dump(mode="json"))}
        )

    def get_blocks(self, block_ids: Sequence[str]) -> list[SignalBlock]:
        return [self._by_id[bid] for bid in block_ids if bid in self._by_id]

    def trace_unique_roots(self, block_ids: Sequence[str]) -> set[str]:
        """Resolve all transitive origin_root_ids across owners and derived transforms (T14)."""
        visited: set[str] = set()
        roots: set[str] = set()

        def _walk(bid: str) -> None:
            if bid in visited:
                return
            visited.add(bid)
            blk = self._by_id.get(bid)
            if blk is None:
                return
            roots.update(blk.origin_root_ids)
            for parent in blk.derived_from_block_ids:
                _walk(parent)

        for bid in block_ids:
            _walk(bid)
        return roots
