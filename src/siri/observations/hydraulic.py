"""Context-aligned processing of every recorded UCI 447 sensor channel."""

from __future__ import annotations

import numpy as np

from siri.observations.episodes import EpisodeBatch, FloatArray

RATES = {
    "PS1": 100,
    "PS2": 100,
    "PS3": 100,
    "PS4": 100,
    "PS5": 100,
    "PS6": 100,
    "EPS1": 100,
    "FS1": 10,
    "FS2": 10,
    "TS1": 1,
    "TS2": 1,
    "TS3": 1,
    "TS4": 1,
    "VS1": 1,
    "CE": 1,
    "CP": 1,
    "SE": 1,
}
CHANNELS = tuple(RATES)
RATIO_LIMIT = 0.95


def summarize_cycle(
    x: FloatArray, channels: tuple[str, ...], *, margin: int = 2
) -> tuple[EpisodeBatch, FloatArray]:
    """Use one common temporal weighting for all 17 channels. Never change the source.

    x contains one-second means from the intact archive. The qualifying phases
    derive only from PS1. Save the weights separately to make the result auditable.
    """
    if channels != CHANNELS or x.ndim != 3 or x.shape[1:] != (60, len(CHANNELS)):
        raise ValueError("Complete ordered 17-channel measurement panel required.")
    if not np.isfinite(x).all() or not 0 <= margin <= 4:
        raise ValueError("Expected finite readings and a supported temporal margin.")
    # Six ten-second stages. Zero-based [2,9) is the primary scoring interval.
    a = x.reshape(len(x), 6, 10, len(CHANNELS))[:, :, margin : 11 - margin].mean(axis=2)
    reference = a[:, 0:1, 0]
    if np.any(reference <= 0):
        raise ValueError("Invalid reference pressure.")
    mask = (a[:, :, 0] > 0) & (a[:, :, 0] < RATIO_LIMIT * reference)
    counts = mask.sum(axis=1, keepdims=True)
    if np.any(counts == 0):
        raise ValueError("No comparable stage. Withhold the estimate and review the episode.")
    weights = mask.astype(np.float64) / counts
    values = (a * weights[:, :, None]).sum(axis=1, keepdims=True)
    return EpisodeBatch(values, np.ones((len(x), 1), dtype=np.bool_), CHANNELS), weights
