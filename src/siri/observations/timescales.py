"""Adaptive physical timescale estimator (`observations/timescales.py`).

Implements Section 3 & Appendix B of SIRI Temporal Spec 1.0:
- Estimates oscillation frequency f_low and exponential envelope decay tau from positive peaks
  or detrended AR(1) persistence (-dt / log(phi) for 0 < phi < 1 ONLY).
- Proposes separate cycle-resolution window W_cycles = K / f_low and response-memory window
  W_memory = -tau * log(r) (default 3*tau ~ 95% excursion retention).
- Cleanly abstains (returns None frequency/decay and uncertainty_status='unsupported') on flat,
  non-decaying, or insufficiently long prefixes (T05).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from statistics import median
from typing import Literal

from pydantic import BaseModel, Field


class TimescaleDescriptor(BaseModel):
    """Measured physical timescales and candidate window proposals from permitted prefix."""

    sample_rate_hz: float
    sample_count: int
    frequency_hz: float | None = None
    decay_time_s: float | None = None
    cycle_window_s: float | None = None
    memory_window_s: float | None = None
    ar1_persistence_s: float | None = None
    candidate_windows_s: list[float] = Field(default_factory=list)
    uncertainty_status: Literal["estimated", "insufficient_history", "unsupported_signal"]
    reason: str = ""


def describe(
    prefix: Sequence[float],
    *,
    sample_rate_hz: float,
    cycles_k: int = 8,
    residual_fraction_r: float = math.exp(-3.0),
    min_peaks: int = 6,
    peak_floor: float = 1e-4,
) -> TimescaleDescriptor:
    """Estimate oscillation frequency, decay time tau, and candidate windows from prefix only."""
    n = len(prefix)
    if sample_rate_hz <= 0.0:
        raise ValueError("sample_rate_hz must be > 0.")
    if n < 8:
        return TimescaleDescriptor(
            sample_rate_hz=sample_rate_hz,
            sample_count=n,
            uncertainty_status="insufficient_history",
            reason="Fewer than 8 samples in prefix.",
        )

    # Check flat/constant input cleanly (T05)
    lo = min(prefix)
    hi = max(prefix)
    if (hi - lo) <= peak_floor:
        return TimescaleDescriptor(
            sample_rate_hz=sample_rate_hz,
            sample_count=n,
            uncertainty_status="unsupported_signal",
            reason="Constant or near-flat signal; frequency-derived window is inapplicable.",
        )

    # Positive local peaks for damped oscillation check (exact Appendix B estimator)
    peaks: list[tuple[float, float]] = [
        (i / sample_rate_hz, float(prefix[i]))
        for i in range(1, n - 1)
        if prefix[i - 1] < prefix[i] >= prefix[i + 1] and prefix[i] > peak_floor
    ]

    freq_hz: float | None = None
    tau_s: float | None = None
    w_cycles: float | None = None
    w_mem: float | None = None
    candidates: set[float] = set()

    if len(peaks) >= min_peaks:
        periods = [b[0] - a[0] for a, b in zip(peaks, peaks[1:], strict=False)]
        drops = [
            math.log(a[1] / b[1])
            for a, b in zip(peaks, peaks[1:], strict=False)
            if b[1] > 0 and a[1] > 0
        ]
        if periods and len(drops) == len(periods):
            period = median(periods)
            if period > 0:
                freq_hz = 1.0 / period
                w_cycles = cycles_k * period
                for mult in (0.5, 1.0, 2.0):
                    candidates.add(round(w_cycles * mult, 6))
                if min(drops) > 0:
                    tau_s = period / median(drops)
                    w_mem = -tau_s * math.log(max(1e-6, min(0.999, residual_fraction_r)))
                    for mult in (0.5, 1.0, 2.0):
                        candidates.add(round(w_mem * mult, 6))

    # Optional positive AR(1) persistence timescale (-dt / log(phi) for 0 < phi < 1)
    ar1_tau: float | None = None
    if freq_hz is None:
        mean_x = sum(prefix) / n
        centered = [v - mean_x for v in prefix]
        denom = sum(v * v for v in centered[:-1])
        if denom > 1e-12:
            phi = sum(a * b for a, b in zip(centered[:-1], centered[1:], strict=False)) / denom
            if 0.05 < phi < 0.9999:
                dt = 1.0 / sample_rate_hz
                ar1_tau = -dt / math.log(phi)
                w_mem = -ar1_tau * math.log(max(1e-6, min(0.999, residual_fraction_r)))
                for mult in (0.5, 1.0, 2.0):
                    candidates.add(round(w_mem * mult, 6))

    if freq_hz is None and ar1_tau is None:
        return TimescaleDescriptor(
            sample_rate_hz=sample_rate_hz,
            sample_count=n,
            uncertainty_status="unsupported_signal",
            reason="No reliable periodicity or positive exponential persistence identified.",
        )

    return TimescaleDescriptor(
        sample_rate_hz=sample_rate_hz,
        sample_count=n,
        frequency_hz=round(freq_hz, 8) if freq_hz is not None else None,
        decay_time_s=round(tau_s, 8) if tau_s is not None else None,
        cycle_window_s=round(w_cycles, 8) if w_cycles is not None else None,
        memory_window_s=round(w_mem, 8) if w_mem is not None else None,
        ar1_persistence_s=round(ar1_tau, 8) if ar1_tau is not None else None,
        candidate_windows_s=sorted(candidates),
        uncertainty_status="estimated",
        reason=(
            f"Estimated dynamics: f={freq_hz:.3f} Hz, tau={tau_s:.3f} s."
            if (freq_hz is not None and tau_s is not None)
            else "Estimated single-timescale dynamics from prefix."
        ),
    )
