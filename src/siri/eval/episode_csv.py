"""Replay binary outcomes with one or more measured segments per named episode."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from siri.observations.episodes import EpisodeBatch, EpisodeClassifier

HEADER = ("episode_id", "group_id", "segment_id", "label", "supported")


def _load_csv(
    path: Path, *, quarantine: bool = False, group_index: dict[str, str] | None = None
) -> tuple[EpisodeBatch, list[str], set[str], NDArray[np.int64]]:
    segments: dict[str, dict[str, tuple[bool, list[float]]]] = {}
    meta: dict[str, tuple[str, int]] = {}
    with path.open(newline="", encoding="utf-8-sig") as fp:
        rows = csv.reader(fp)
        header = tuple(x.strip() for x in next(rows, []))
        if header[:5] != HEADER or len(header) < 6 or len(header) != len(set(header)):
            raise ValueError(f"Expected {HEADER} followed by distinct named numeric features.")
        for index, values in enumerate(rows, 2):
            if len(values) != len(header):
                raise ValueError(f"Invalid number of fields at row {index}.")
            episode, group, part, label, valid = (x.strip() for x in values[:5])
            if (
                not (episode and group and part)
                or label not in ("0", "1")
                or valid not in ("0", "1")
            ):
                raise ValueError(f"Missing identifier or invalid binary field at row {index}.")
            if meta.setdefault(episode, (group, int(label))) != (group, int(label)):
                raise ValueError(f"Conflicting group or label for episode {episode}.")
            bucket = segments.setdefault(episode, {})
            if part in bucket:
                raise ValueError(f"Duplicate segment {part} for episode {episode}.")
            if group_index is not None:
                group_index[episode] = group
            readings = [
                float(v) if v.strip() or not quarantine else float("nan") for v in values[5:]
            ]
            bucket[part] = (valid == "1", readings)
    if not segments:
        raise ValueError("Empty episode file.")
    ids = sorted(segments)
    count = max(len(v) for v in segments.values())
    x = np.zeros((len(ids), count, len(header) - 5))
    mask = np.zeros((len(ids), count), dtype=bool)
    for i, name in enumerate(ids):
        for j, k in enumerate(sorted(segments[name])):
            mask[i, j], x[i, j] = segments[name][k]
    labels = np.array([meta[k][1] for k in ids], dtype=np.int64)
    return EpisodeBatch(x, mask, header[5:]), ids, {g for g, _ in meta.values()}, labels


def run_episode_csv(
    train: Path, test: Path, out: Path, manifest: Path, *, quarantine: bool = False
) -> dict[str, object]:
    """The split must be disjoint at both the episode and the declared group level."""
    panel = json.loads(manifest.read_text(encoding="utf-8"))
    if (
        not isinstance(panel, list)
        or not panel
        or not all(isinstance(n, str) and n.strip() for n in panel)
    ):
        raise ValueError("A nonempty ordered JSON list of required input columns is required.")
    fit, fit_ids, fit_groups, y_fit = _load_csv(train)
    hold, ids, test_groups, y = _load_csv(test, quarantine=quarantine)
    if set(fit_ids).intersection(ids) or fit_groups.intersection(test_groups):
        raise ValueError("Training and evaluation cannot share episode or group IDs.")
    if fit.feature_names != tuple(panel) or hold.feature_names != tuple(panel):
        raise ValueError("Both CSV files must match the complete frozen feature manifest.")
    model = EpisodeClassifier.fit(fit, y_fit, required_features=tuple(panel))
    eligible = (
        np.flatnonzero(hold.supported.any(axis=1) & np.isfinite(hold.values).all(axis=(1, 2)))
        if quarantine
        else np.arange(len(ids))
    )
    p = model.predict(hold.take(eligible)) if len(eligible) else np.array([], dtype=float)
    scores = dict(zip(eligible, p, strict=True))
    original_y = y
    y = y[eligible]
    alarm = p >= 0.5
    summary: dict[str, object] = {
        "status": "retrospective_research_only",
        "training_episodes": len(fit_ids),
        "training_groups": len(fit_groups),
        "missing_policy": "quarantine" if quarantine else "stop",
        "coverage": len(eligible) / len(ids),
        "scored": len(eligible),
        "quarantined": [key for i, key in enumerate(ids) if i not in scores],
        "evaluation_episodes": len(ids),
        "features": list(model.feature_names),
        "center": model.center.tolist(),
        "scale": model.scale.tolist(),
        "intercept_then_weights": model.weights.tolist(),
        "sha256": {
            k: hashlib.sha256(path.read_bytes()).hexdigest()
            for k, path in (("train", train), ("test", test), ("manifest", manifest))
        },
        "errors": int((alarm != y).sum()),
        "false_alarms": int((alarm & (y == 0)).sum()),
        "missed": int((~alarm & (y == 1)).sum()),
        "brier": float(np.mean((p - y) ** 2)) if len(p) else None,
        "accuracy": float(np.mean(alarm == y)) if len(p) else None,
    }
    out.mkdir(parents=True, exist_ok=True)
    with (out / "episodes.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["episode_id", "label", "score", "prediction", "eligible_segments"])
        for i, key in enumerate(ids):
            value = scores.get(i)
            writer.writerow(
                [
                    key,
                    original_y[i],
                    value,
                    int(value >= 0.5) if value is not None else None,
                    int(hold.supported[i].sum()),
                ]
            )
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return summary
