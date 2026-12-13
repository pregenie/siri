"""Full-panel UCI 447 research replay. All candidates use the same 17 input channels."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from numpy.typing import NDArray

from siri.observations.episodes import EpisodeClassifier, FloatArray
from siri.observations.hydraulic import CHANNELS, RATES, summarize_cycle

ARCHIVE = "24128aad2ee45eea7e6b63ebbd9992cdf25d0483a2cebefbfc13bc69079af1f2"
BLOCKS = {"C": (1464, 2205), "A": (0, 732), "B": (732, 1464)}
IntArray = NDArray[np.int64]


def read_panel(source: Path) -> tuple[FloatArray, IntArray]:
    """Pin the immutable source, validate every raw channel, then align to one second."""
    with source.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != ARCHIVE:
            raise ValueError("Expected the original UCI 447 archive. Digest mismatch.")
        with ZipFile(f) as z:
            x = np.empty((2205, 60, len(CHANNELS)))
            for j, name in enumerate(CHANNELS):
                with z.open(name + ".txt") as data:
                    raw = np.loadtxt(data)
                hz = RATES[name]
                if raw.shape != (2205, 60 * hz) or not np.isfinite(raw).all():
                    raise ValueError(f"Invalid channel {name}.")
                x[:, :, j] = raw.reshape(2205, 60, hz).mean(axis=2)
            with z.open("profile.txt") as f0:
                labels = np.loadtxt(f0, dtype=np.int64)
    if labels.shape != (2205, 5) or not np.isin(labels[:, 2], [0, 1, 2]).all():
        raise ValueError("Invalid profile.")
    x.setflags(write=False)
    return x, labels


def metrics(y: IntArray, p: FloatArray) -> dict[str, int | float]:
    if p.shape != y.shape or not np.all((p >= 0) & (p <= 1)):
        raise ValueError("Incomplete or invalid score vector.")
    alarm = p >= 0.5
    return {
        "cycles": len(y),
        "false_alarms": int((alarm & (y == 0)).sum()),
        "missed_weak": int((~alarm & (y == 1)).sum()),
        "missed_severe": int((~alarm & (y == 2)).sum()),
        "errors": int((alarm != (y > 0)).sum()),
        "brier": float(np.mean((p - (y > 0)) ** 2)),
    }


def run_hydraulic_replay(source: Path, out: Path, shuffles: int = 100) -> dict[str, object]:
    """One assessment per cycle with a different cooler condition held out in each fold."""
    if not 1 <= shuffles <= 1000:
        raise ValueError("shuffles must be in [1,1000].")
    raw, profile = read_panel(source)
    codes = profile[:, 2]
    batch, weights = summarize_cycle(raw, CHANNELS)
    ids = np.arange(len(codes), dtype=np.int64)
    scores = np.full(len(ids), np.nan)
    variants = {
        key: scores.copy()
        for key in (
            "permuted_train_labels",
            "temperature_minus_1C",
            "temperature_plus_1C",
            "flow_minus_1s",
            "flow_plus_1s",
            "flow_minus_1pct",
            "flow_plus_1pct",
        )
    }
    details: dict[str, object] = {}
    groups = [""] * len(ids)
    for block, (start, end) in BLOCKS.items():
        test = ids[start:end]
        train = ids[(ids < start) | (ids >= end)]
        if np.intersect1d(profile[train, 0], profile[test, 0]).size:
            raise ValueError("Cooler condition overlap.")
        target = (codes[train] > 0).astype(np.int64)
        model = EpisodeClassifier.fit(batch.take(train), target, required_features=CHANNELS)
        baseline = model.predict(batch.take(test))
        if np.isfinite(scores[test]).any():
            raise RuntimeError("Overlapping evaluation blocks.")
        scores[test] = baseline
        groups[start:end] = [block] * len(test)
        for seed in range(2026, 2026 + shuffles):
            order = np.random.default_rng(seed).permutation(len(test))
            # Shuffle whole aligned cycles before extracting phase features.
            rows, _ = summarize_cycle(raw[test[order]], CHANNELS)
            if not np.array_equal(model.predict(rows)[np.argsort(order)], baseline):
                raise RuntimeError(f"Scores changed under shuffle {seed}.")
        negative = EpisodeClassifier.fit(
            batch.take(train),
            np.random.default_rng(2026).permutation(target),
            required_features=CHANNELS,
        )
        variants["permuted_train_labels"][test] = negative.predict(batch.take(test))
        for sign, name in ((-1, "minus"), (1, "plus")):
            for parameter, suffix in (("temperature", "1C"), ("flow", "1s"), ("flow", "1pct")):
                copy = raw[test].copy()
                col = CHANNELS.index("TS1" if parameter == "temperature" else "FS1")
                if suffix == "1C":
                    copy[:, :, col] += sign
                elif suffix == "1pct":
                    copy[:, :, col] *= 1 + sign * 0.01
                else:
                    copy[:, :, col] = copy[:, np.clip(np.arange(60) - sign, 0, 59), col]
                variants[f"{parameter}_{name}_{suffix}"][test] = model.predict(
                    summarize_cycle(copy, CHANNELS)[0]
                )
        details[block] = {
            "train_cycles": len(train),
            "first_cycle": start + 1,
            "last_cycle": end,
            "baseline": metrics(codes[test], baseline),
            "controls": {k: metrics(codes[test], v[test]) for k, v in variants.items()},
            "center": model.center.tolist(),
            "scale": model.scale.tolist(),
            "intercept_then_weights": model.weights.tolist(),
        }
    summary: dict[str, object] = {
        "archive_sha256": ARCHIVE,
        "status": "retrospective_research_only",
        "channels_hz": RATES,
        "virtual_channels": ["CE", "CP", "SE"],
        "target": "any internal pump leakage, current completed cycle",
        "blocks": details,
        "pooled": metrics(codes, scores),
        "identical_aligned_shuffles_per_block": shuffles,
        "controls": {k: metrics(codes, v) for k, v in variants.items()},
    }
    out.mkdir(exist_ok=True, parents=True)
    with (out / "cycles.csv").open("w", newline="", encoding="utf-8") as fp:
        writer = csv.writer(fp)
        writer.writerow(["cycle", "block", "leakage", "score", "alarm", *variants])
        for i in range(len(ids)):
            writer.writerow(
                [
                    i + 1,
                    groups[i],
                    codes[i],
                    scores[i],
                    int(scores[i] >= 0.5),
                    *[v[i] for v in variants.values()],
                ]
            )
    with (out / "features.csv").open("w", newline="", encoding="utf-8") as fp:
        writer = csv.writer(fp)
        writer.writerow(["cycle", *[f"stage_{s}_weight" for s in range(6)], *CHANNELS])
        for i in range(len(ids)):
            writer.writerow([i + 1, *weights[i], *batch.values[i, 0]])
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return summary
