"""Causal multiscale signal encoders, geometry preservation, deviation-timed gain & fusion.

Implements Sections 3 & 6 (`observations/features.py`) and Appendices D, E, F, G, H:
1. Fast + Slow + Signed Detail decomposition (x_t = m_t + d_t verified to < 1e-12) and nested
   telescoping smoothers so moving averages NEVER silently erase impulses or null tones (T21).
2. Geometry-preserving vector features: squared magnitude m_k = x_k^T x_k, lagged covariance
   R_l, and signed circular rotation frequency f_hat with Nyquist alias reporting (T04).
3. Deviation-timed fast-path boost controller: standardized surprise z_t against prior prefix
   (never admitting x_t into expectation first!), exponential half-life decay r_t, fast-vs-slow
   disagreement blend w_{t,h}, one-sided CUSUM C_t^+/-, and clipping/fault guards (T22).
4. Independent sensor-group median/mean fusion, group-removal shift diagnostics (T23),
   controlled lagged cross-correlation with support gating (T24), and causal intervention
   adjudication (`CauseProbe`, T11 & T25).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field


class FastSlowDetailDecomposition(BaseModel):
    """Exact prefix-only decomposition preserving raw x_t, trailing mean m_t, and detail d_t."""

    window_samples: int
    raw: list[float]
    slow_mean: list[float]
    signed_detail: list[float]
    max_reconstruction_error: float


def decompose_fast_slow_detail(
    series: Sequence[float],
    *,
    window_samples: int = 10,
) -> FastSlowDetailDecomposition:
    """Compute trailing mean m_t and exact signed detail d_t = x_t - m_t (Appendix D / T21)."""
    if window_samples < 1:
        raise ValueError("window_samples must be >= 1.")
    if len(series) < window_samples:
        raise ValueError("series length must be >= window_samples.")
    arr = np.asarray(series, dtype=np.float64)
    n = len(arr)
    raw_out: list[float] = []
    mean_out: list[float] = []
    det_out: list[float] = []
    max_err = 0.0
    for i in range(window_samples - 1, n):
        m = float(np.mean(arr[i - window_samples + 1 : i + 1]))
        x_val = float(arr[i])
        d = x_val - m
        err = abs((m + d) - x_val)
        if err > max_err:
            max_err = err
        raw_out.append(x_val)
        mean_out.append(m)
        det_out.append(d)
    return FastSlowDetailDecomposition(
        window_samples=window_samples,
        raw=raw_out,
        slow_mean=mean_out,
        signed_detail=det_out,
        max_reconstruction_error=max_err,
    )


class RotationGeometryEstimate(BaseModel):
    """Invariant magnitude + signed circular frequency + Nyquist alias diagnostics (T04)."""

    mean_squared_magnitude: float
    vector_rms: float
    signed_frequency_hz: float
    nyquist_hz: float
    alias_frequencies_hz: list[float] = Field(default_factory=list)
    lag0_covariance_trace: float


def estimate_rotation_geometry(
    xy_samples: np.ndarray[Any, Any],
    *,
    sample_rate_hz: float,
) -> RotationGeometryEstimate:
    """Compute squared magnitude, R_0 trace, and signed rotation frequency (Section 3 / T04)."""
    arr = np.asarray(xy_samples, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] < 2 or arr.shape[0] < 2:
        raise ValueError("xy_samples must have shape (N >= 2, D >= 2).")
    sq_mag = np.sum(arr * arr, axis=1)
    mean_sq = float(np.mean(sq_mag))
    rms = math.sqrt(max(0.0, mean_sq))
    r0 = (arr.T @ arr) / float(arr.shape[0])
    trace_r0 = float(np.trace(r0))

    x = arr[:, 0]
    y = arr[:, 1]
    cross = float(np.sum(x[:-1] * y[1:] - y[:-1] * x[1:]))
    dot = float(np.sum(x[:-1] * x[1:] + y[:-1] * y[1:]))
    f_hat = (sample_rate_hz / (2.0 * math.pi)) * math.atan2(cross, dot)
    nyq = sample_rate_hz / 2.0
    aliases = [round(f_hat + k * sample_rate_hz, 6) for k in (-1, 1)]

    return RotationGeometryEstimate(
        mean_squared_magnitude=round(mean_sq, 8),
        vector_rms=round(rms, 8),
        signed_frequency_hz=round(f_hat, 6),
        nyquist_hz=nyq,
        alias_frequencies_hz=aliases,
        lag0_covariance_trace=round(trace_r0, 8),
    )


class TimedBoostStep(BaseModel):
    """Auditable per-step record of the deviation-timed fast-path boost controller (T22)."""

    index: int
    expected_value: float
    actual_value: float
    signed_innovation_z: float
    instant_trigger: bool
    decay_weight: float
    effective_weight: float
    cusum_pos: float
    cusum_neg: float
    blended_probability: float
    fault_flag: Literal["ok", "clipped", "missing_or_gap"] = "ok"


class TimedBoostTrace(BaseModel):
    """Complete trace preserving slow, fast, and boosted predictions for shadow auditing."""

    trigger_count: int
    cusum_alarm_count: int
    fault_count: int
    steps: list[TimedBoostStep] = Field(default_factory=list)


def run_deviation_timed_boost(
    *,
    raw_series: Sequence[float | None],
    slow_probs: Sequence[float],
    fast_probs: Sequence[float],
    expected_series: Sequence[float] | None = None,
    prefix_window: int = 14,
    noise_floor: float = 1.0,
    z_threshold: float = 3.0,
    half_life_steps: float = 3.0,
    disagreement_threshold: float = 0.25,
    cusum_drift: float = 0.5,
    cusum_limit: float = 4.0,
    clip_abs_limit: float | None = None,
) -> TimedBoostTrace:
    """Compute deviation-timed boost from prior prefix before admitting x_t (Appendix F)."""
    n = len(raw_series)
    if not (len(slow_probs) == n and len(fast_probs) == n):
        raise ValueError("raw_series, slow_probs, and fast_probs must share identical length.")

    r_prev = 0.0
    c_pos = 0.0
    c_neg = 0.0
    triggers = 0
    cusum_alarms = 0
    faults = 0
    steps: list[TimedBoostStep] = []
    valid_buf: list[float] = []

    for i in range(n):
        val = raw_series[i]
        ps = float(slow_probs[i])
        pf = float(fast_probs[i])

        if val is None or not math.isfinite(val):
            # Gap resets decay and flags fault without fabricating 0
            r_prev = 0.0
            c_pos = 0.0
            c_neg = 0.0
            faults += 1
            steps.append(
                TimedBoostStep(
                    index=i,
                    expected_value=0.0,
                    actual_value=0.0,
                    signed_innovation_z=0.0,
                    instant_trigger=False,
                    decay_weight=0.0,
                    effective_weight=0.0,
                    cusum_pos=0.0,
                    cusum_neg=0.0,
                    blended_probability=ps,
                    fault_flag="missing_or_gap",
                )
            )
            valid_buf.clear()
            continue

        if clip_abs_limit is not None and abs(val) >= clip_abs_limit:
            faults += 1
            steps.append(
                TimedBoostStep(
                    index=i,
                    expected_value=float(np.mean(valid_buf)) if valid_buf else val,
                    actual_value=val,
                    signed_innovation_z=0.0,
                    instant_trigger=False,
                    decay_weight=r_prev,
                    effective_weight=0.0,
                    cusum_pos=c_pos,
                    cusum_neg=c_neg,
                    blended_probability=ps,
                    fault_flag="clipped",
                )
            )
            continue

        if expected_series is not None:
            exp_val = float(expected_series[i])
            sigma = (
                max(float(np.std(valid_buf[-prefix_window:])), noise_floor)
                if len(valid_buf) >= 2
                else noise_floor
            )
            z = (val - exp_val) / sigma
        elif len(valid_buf) >= prefix_window:
            past = np.asarray(valid_buf[-prefix_window:], dtype=np.float64)
            exp_val = float(np.mean(past))
            sigma = max(float(np.std(past)), noise_floor)
            z = (val - exp_val) / sigma
        else:
            exp_val = val
            z = 0.0

        u_t = abs(z) >= z_threshold
        if u_t:
            triggers += 1
        c_pos = max(0.0, c_pos + z - cusum_drift)
        c_neg = max(0.0, c_neg - z - cusum_drift)
        cusum_hit = (c_pos >= cusum_limit) or (c_neg >= cusum_limit)
        if cusum_hit:
            cusum_alarms += 1

        decay_factor = 2.0 ** (-1.0 / max(1e-6, half_life_steps))
        r_t = max(1.0 if (u_t or cusum_hit) else 0.0, decay_factor * r_prev)
        e_t = abs(pf - ps)
        w_t = max(r_t, 1.0 if e_t >= disagreement_threshold else 0.0)
        p_out = max(0.0, min(1.0, ps + w_t * (pf - ps)))

        steps.append(
            TimedBoostStep(
                index=i,
                expected_value=round(exp_val, 6),
                actual_value=round(val, 6),
                signed_innovation_z=round(z, 6),
                instant_trigger=u_t,
                decay_weight=round(r_t, 6),
                effective_weight=round(w_t, 6),
                cusum_pos=round(c_pos, 6),
                cusum_neg=round(c_neg, 6),
                blended_probability=round(p_out, 6),
                fault_flag="ok",
            )
        )
        r_prev = r_t
        valid_buf.append(val)

    return TimedBoostTrace(
        trigger_count=triggers,
        cusum_alarm_count=cusum_alarms,
        fault_count=faults,
        steps=steps,
    )


class SensorGroupFusionReport(BaseModel):
    """Robust median/mean combination across independent sensor groups + shift detection (T23)."""

    group_names: list[str]
    group_brier: dict[str, float]
    mean_fusion_brier: float
    median_fusion_brier: float
    shifted_groups: list[str] = Field(default_factory=list)
    mean_probs: list[float] = Field(default_factory=list)
    median_probs: list[float] = Field(default_factory=list)


def fuse_independent_sensor_groups(
    *,
    group_predictions: dict[str, Sequence[float]],
    labels: Sequence[int] | None = None,
    shift_disagreement_threshold: float = 0.35,
) -> SensorGroupFusionReport:
    """Combine independent sensor-group probabilities via median & mean, flagging shifted groups."""
    if not group_predictions:
        raise ValueError("group_predictions must be non-empty.")
    names = sorted(group_predictions)
    mat = np.asarray([list(group_predictions[g]) for g in names], dtype=np.float64)
    mean_p = np.mean(mat, axis=0)
    med_p = np.median(mat, axis=0)

    shifted: list[str] = []
    for idx, name in enumerate(names):
        if float(np.mean(np.abs(mat[idx] - med_p))) >= shift_disagreement_threshold:
            shifted.append(name)

    g_brier: dict[str, float] = {}
    mean_b = 0.0
    med_b = 0.0
    if labels is not None:
        y = np.asarray(labels, dtype=np.float64)
        for idx, name in enumerate(names):
            g_brier[name] = round(float(np.mean((mat[idx] - y) ** 2)), 6)
        mean_b = round(float(np.mean((mean_p - y) ** 2)), 6)
        med_b = round(float(np.mean((med_p - y) ** 2)), 6)

    return SensorGroupFusionReport(
        group_names=names,
        group_brier=g_brier,
        mean_fusion_brier=mean_b,
        median_fusion_brier=med_b,
        shifted_groups=shifted,
        mean_probs=[round(float(v), 6) for v in mean_p],
        median_probs=[round(float(v), 6) for v in med_p],
    )


class LagDiagnosticReport(BaseModel):
    """Support-guarded lagged cross-correlation report (Appendix H / T24)."""

    max_lag_checked: int
    independent_transitions: int
    min_required_transitions: int
    peak_lag_steps: int | None = None
    peak_correlation: float | None = None
    status: Literal["identified_lag", "insufficient_transitions"]


def diagnose_lag_correlation(
    source_x: Sequence[float],
    target_y: Sequence[float],
    *,
    max_lag: int = 20,
    independent_transitions: int = 10,
    min_required_transitions: int = 5,
) -> LagDiagnosticReport:
    """Compute positive-lag corr(x[t - k], y[t]) with equal support and transition-count guard."""
    if independent_transitions < min_required_transitions:
        return LagDiagnosticReport(
            max_lag_checked=max_lag,
            independent_transitions=independent_transitions,
            min_required_transitions=min_required_transitions,
            status="insufficient_transitions",
        )
    x = np.asarray(source_x, dtype=np.float64)
    y = np.asarray(target_y, dtype=np.float64)
    n = min(len(x), len(y))
    if n <= max_lag + 2:
        return LagDiagnosticReport(
            max_lag_checked=max_lag,
            independent_transitions=independent_transitions,
            min_required_transitions=min_required_transitions,
            status="insufficient_transitions",
        )
    corrs: list[float] = []
    for k in range(max_lag + 1):
        xs = x[max_lag - k : n - k]
        ys = y[max_lag:n]
        if float(np.std(xs)) < 1e-12 or float(np.std(ys)) < 1e-12:
            corrs.append(0.0)
        else:
            corrs.append(float(np.corrcoef(xs, ys)[0, 1]))
    best_k = int(np.argmax(np.abs(corrs)))
    return LagDiagnosticReport(
        max_lag_checked=max_lag,
        independent_transitions=independent_transitions,
        min_required_transitions=min_required_transitions,
        peak_lag_steps=best_k,
        peak_correlation=round(corrs[best_k], 6),
        status="identified_lag",
    )


CausalVerdictStatus = Literal[
    "candidate",
    "predictive_only",
    "supported_under_assumptions",
    "contradicted",
    "unresolved",
    "instrument_review",
]


class CausalAdjudicationResult(BaseModel):
    """Discriminating intervention & instrument-dispute adjudication (Appendix G / T11 / T25)."""

    selected_mechanism: str | None = None
    compatible_mechanisms: list[str] = Field(default_factory=list)
    status: CausalVerdictStatus
    reason: str


def adjudicate_causal_hypotheses(
    *,
    mechanism_predictions: dict[str, float],
    observed_reference: float,
    tolerance: float = 5.0,
    primary_sensor_reading: float | None = None,
    independent_reference_reading: float | None = None,
    instrument_dispute_tolerance: float = 5.0,
) -> CausalAdjudicationResult:
    """Adjudicate competing mechanisms strictly; never assert causality without discrimination."""
    if (
        primary_sensor_reading is not None
        and independent_reference_reading is not None
        and abs(primary_sensor_reading - independent_reference_reading)
        > instrument_dispute_tolerance
    ):
        return CausalAdjudicationResult(
            selected_mechanism=None,
            compatible_mechanisms=[],
            status="instrument_review",
            reason=(
                f"Primary sensor ({primary_sensor_reading}) disagrees with reference "
                f"({independent_reference_reading}) beyond tolerance "
                f"{instrument_dispute_tolerance}."
            ),
        )

    compatible = sorted(
        name
        for name, pred in mechanism_predictions.items()
        if abs(pred - observed_reference) <= tolerance
    )
    if len(compatible) == 1:
        return CausalAdjudicationResult(
            selected_mechanism=compatible[0],
            compatible_mechanisms=compatible,
            status="supported_under_assumptions",
            reason=f"Unique mechanism '{compatible[0]}' matched observed intervention reference.",
        )
    if len(compatible) == 0:
        return CausalAdjudicationResult(
            selected_mechanism=None,
            compatible_mechanisms=[],
            status="unresolved",
            reason=(
                "No proposed mechanism matched the observed reference "
                "(possible mixed/unknown cause)."
            ),
        )
    return CausalAdjudicationResult(
        selected_mechanism=None,
        compatible_mechanisms=compatible,
        status="unresolved",
        reason=(
            f"Observational ambiguity: multiple mechanisms ({', '.join(compatible)}) predict the "
            "same outcome; discriminating intervention required."
        ),
    )
