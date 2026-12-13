"""Independent paired-reference calibration. Raw signal blocks are never edited."""

from __future__ import annotations

from datetime import timedelta

import numpy as np
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from siri.observations.streams import SignalBlock, canonical_digest


class ReferencePair(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False, extra="forbid")
    observed_at: AwareDatetime
    reference_at: AwareDatetime
    reading: float
    reference: float


class CalibrationEvidence(BaseModel):
    """Paired synchronisation events from a known state, independent of test outcomes."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False, extra="forbid")
    channel: str
    unit: str
    instrument: str
    source_root: str
    reference_root: str
    reference_instrument: str
    reference_certificate: str = Field(min_length=1)
    known_state: str = Field(min_length=1)
    verified_healthy: bool
    verified_by: str = Field(min_length=1)
    issued_at: AwareDatetime
    expires_at: AwareDatetime
    time_tolerance_s: float = Field(gt=0)
    value_tolerance: float = Field(gt=0)
    pairs: tuple[ReferencePair, ...] = Field(min_length=3)


class CalibrationView(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)
    version: str
    anchor: AwareDatetime
    clock_offset_s: float
    clock_rate: float
    gain: float
    offset: float
    evidence: CalibrationEvidence

    def apply(
        self, block: SignalBlock, *, state: str, known_fault_free_reference: bool
    ) -> SignalBlock:
        e = self.evidence
        if (
            not known_fault_free_reference
            or state != e.known_state
            or not e.verified_healthy
            or block.emitter_id != e.instrument
            or block.stream_id != e.channel
            or block.unit != e.unit
            or e.reference_root in block.origin_root_ids
            or e.source_root not in block.origin_root_ids
            or e.verified_by == block.owner_id
            or block.sample_start < e.issued_at
            or block.available_at > e.expires_at
            or any(flag != "ok" for flag in block.quality_flags)
            or self != fit_calibration(e)
        ):
            raise ValueError(
                "Unverified calibration context. Preserve raw and withhold correction."
            )

        minimum = min(pair.reference for pair in e.pairs) - e.value_tolerance
        maximum = max(pair.reference for pair in e.pairs) + e.value_tolerance
        if any(
            x is not None and not minimum <= (x - self.offset) / self.gain <= maximum
            for row in block.values
            for x in row
        ):
            raise ValueError("Outside independent calibration range. Withhold correction.")

        def correct(t: AwareDatetime) -> AwareDatetime:
            return self.anchor + timedelta(
                seconds=self.clock_offset_s + (t - self.anchor).total_seconds() * self.clock_rate
            )

        return block.model_copy(
            update={
                "record_id": canonical_digest([block.compute_digest(), self.version]),
                "derived_from_block_ids": [block.record_id],
                "sample_start": correct(block.sample_start),
                "sample_end": correct(block.sample_end),
                "sample_rate_hz": block.sample_rate_hz / self.clock_rate,
                "timing_error_s": block.timing_error_s + e.time_tolerance_s,
                "values": [
                    [None if x is None else (x - self.offset) / self.gain for x in row]
                    for row in block.values
                ],
                "calibration_id": self.version,
                "content_digest": "",
            }
        )


def fit_calibration(e: CalibrationEvidence) -> CalibrationView:
    if (
        not e.verified_healthy
        or not e.source_root
        or not e.reference_root
        or e.reference_root == e.source_root
        or e.instrument == e.reference_instrument
        or e.expires_at <= e.issued_at
        or any(max(p.observed_at, p.reference_at) > e.issued_at for p in e.pairs)
    ):
        raise ValueError("Calibration requires earlier, verified independent reference events.")
    anchor = e.pairs[0].observed_at
    local = np.array([(p.observed_at - anchor).total_seconds() for p in e.pairs])
    trusted = np.array([(p.reference_at - anchor).total_seconds() for p in e.pairs])
    raw = np.array([p.reading for p in e.pairs])
    ref = np.array([p.reference for p in e.pairs])
    if (
        np.any(np.diff(local) <= 0)
        or np.any(np.diff(trusted) <= 0)
        or np.ptp(ref) <= 2 * e.value_tolerance
    ):
        raise ValueError("Require distinct ordered clock anchors and identifiable reference range.")
    rate, dt = np.polyfit(local, trusted, 1)
    gain, bias = np.polyfit(ref, raw, 1)
    if (
        gain <= 0
        or rate <= 0
        or np.max(np.abs(local * rate + dt - trusted)) > e.time_tolerance_s
        or np.max(np.abs((raw - bias) / gain - ref)) > e.value_tolerance
    ):
        raise ValueError("Calibration residual exceeds reference tolerance.")
    return CalibrationView(
        version=canonical_digest(["paired-affine-v1", e.model_dump(mode="json")]),
        evidence=e,
        anchor=anchor,
        clock_offset_s=float(dt),
        clock_rate=float(rate),
        gain=float(gain),
        offset=float(bias),
    )
