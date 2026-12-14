"""Transfer the episode classifier to all nine UCI HAR channels.

The official train/test partition separates people. The two binary tasks are movement
versus stationary and sitting versus standing. Adjacent windows overlap.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from numpy.typing import NDArray

from siri.observations.episodes import EpisodeBatch, EpisodeClassifier
from siri.research.specialists import sensor_comparison

ARCHIVE = "c00b803081a5c797cd5e4b83700a9810b38d53d9d84e01917e090e1fdbc81031"
FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
CHANNELS = tuple(
    f"{sig}_{axis}" for sig in ("total_acc", "body_acc", "body_gyro") for axis in "xyz"
)
FEATURES = tuple(
    f"{name}_{stat}_{'rad_s' if name.startswith('body_gyro') else 'g'}"
    for name in CHANNELS
    for stat in ("mean", "std", "diff_rms")
)


def _load(z: ZipFile, split: str) -> tuple[FloatArray, IntArray, IntArray]:
    def read(stem: str) -> FloatArray:
        with z.open(f"UCI HAR Dataset/{split}/{stem}_{split}.txt") as f:
            return np.asarray(np.loadtxt(f), dtype=np.float64)

    xyz = np.stack([read(f"Inertial Signals/{name}") for name in CHANNELS], axis=-1)
    labels = read("y").astype(np.int64)
    subjects = read("subject").astype(np.int64)
    if (
        xyz.shape != (len(labels), 128, len(CHANNELS))
        or labels.shape != subjects.shape
        or not np.isfinite(xyz).all()
        or not np.isin(labels, np.arange(1, 7)).all()
    ):
        raise ValueError("Invalid inertial windows or activity labels.")
    return xyz, labels, subjects


def activity_episodes(xyz: FloatArray) -> EpisodeBatch:
    """Use every axis independently in four contiguous 32-sample segments."""
    if xyz.shape[1:] != (128, len(CHANNELS)) or not np.isfinite(xyz).all():
        raise ValueError("Expected complete finite windows from all nine inertial channels.")
    a = xyz.reshape(len(xyz), 4, 32, len(CHANNELS))
    rms = np.sqrt(np.mean(np.diff(a, axis=2) ** 2, axis=2))
    values = np.stack((a.mean(axis=2), a.std(axis=2), rms), axis=3)
    return EpisodeBatch(
        values.reshape(len(xyz), 4, len(FEATURES)), np.ones((len(xyz), 4), dtype=np.bool_), FEATURES
    )


def _metrics(labels: IntArray, p: FloatArray) -> dict[str, float | int]:
    if p.shape != labels.shape or not np.all((p >= 0) & (p <= 1)):
        raise ValueError("Incomplete or invalid prediction vector.")
    y, pred = labels > 0, p >= 0.5
    return {
        "cycles": len(y),
        "positive": int(y.sum()),
        "negative": int((~y).sum()),
        "tp": int((y & pred).sum()),
        "tn": int((~y & ~pred).sum()),
        "fp": int((~y & pred).sum()),
        "fn": int((y & ~pred).sum()),
        "errors": int((y != pred).sum()),
        "accuracy": float((y == pred).mean()),
        "brier": float(np.mean((y - p) ** 2)),
    }


def run_activity_replay(source: Path, out: Path, shuffles: int = 100) -> dict[str, object]:
    """Fit on the official training participants, then test shuffled raw windows."""
    if not 1 <= shuffles <= 1000:
        raise ValueError("shuffles must be in [1,1000].")
    with source.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != ARCHIVE:
            raise ValueError("Expected the original UCI HAR archive. Digest mismatch.")
        with ZipFile(f) as outer, ZipFile(io.BytesIO(outer.read("UCI HAR Dataset.zip"))) as z:
            train, labels, train_people = _load(z, "train")
            test, ref, test_people = _load(z, "test")
    if np.intersect1d(train_people, test_people).size:
        raise ValueError("Train and test subjects must be disjoint.")
    training = activity_episodes(train)
    posture_idx = np.flatnonzero(np.isin(labels, [4, 5]))
    posture_test = np.isin(ref, [4, 5])
    movement = EpisodeClassifier.fit(
        training, (labels <= 3).astype(np.int64), required_features=FEATURES
    )
    posture = EpisodeClassifier.fit(
        training.take(posture_idx),
        (labels[posture_idx] == 4).astype(np.int64),
        required_features=FEATURES,
    )

    # Compute scores before applying the ground-truth restriction for the binary posture task.
    def score(raw: FloatArray) -> FloatArray:
        episodes = activity_episodes(raw)
        return np.column_stack((movement.predict(episodes), posture.predict(episodes)))

    all_scores = score(test)
    for seed in range(2026, 2026 + shuffles):
        order = np.random.default_rng(seed).permutation(len(test))
        restored = score(test[order])[np.argsort(order)]
        if not np.array_equal(all_scores, restored):
            raise RuntimeError(f"Scores changed under shuffle {seed}.")
    p, s = all_scores.T
    summary: dict[str, object] = {
        "archive_sha256": ARCHIVE,
        "status": "retrospective_research_only",
        "channels": CHANNELS,
        "features": FEATURES,
        "fits": {
            name: {
                "center": m.center.tolist(),
                "scale": m.scale.tolist(),
                "intercept_then_weights": m.weights.tolist(),
            }
            for name, m in (("movement", movement), ("posture", posture))
        },
        "train_subjects": np.unique(train_people).tolist(),
        "evaluation_subjects": np.unique(test_people).tolist(),
        "train_cycles": len(labels),
        "evaluation_cycles": len(ref),
        "identical_raw_shuffles": shuffles,
        "target": "walking or stairs versus sitting, standing or lying",
        "pooled": _metrics((ref <= 3).astype(np.int64), p),
        "movement_challenges": sensor_comparison(
            train, (labels <= 3).astype(np.int64), test, (ref <= 3).astype(np.int64), vectors=True
        ),
        "sitting_vs_standing": {
            "target": "sitting (positive) versus standing (negative), activities 4 and 5 only",
            "train_cycles": len(posture_idx),
            "evaluation_cycles": int(posture_test.sum()),
            "pooled": _metrics((ref[posture_test] == 4).astype(np.int64), s[posture_test]),
        },
    }
    out.mkdir(exist_ok=True, parents=True)
    with (out / "cycles.csv").open("w", encoding="utf-8", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(
            [
                "window",
                "subject",
                "activity_code",
                "moving",
                "score",
                "predicted_moving",
                "sitting",
                "sitting_score",
                "predicted_sitting",
            ]
        )
        for i in range(len(ref)):
            extra = [int(ref[i] == 4), s[i], int(s[i] >= 0.5)] if posture_test[i] else ["", "", ""]
            writer.writerow(
                [i + 1, test_people[i], ref[i], int(ref[i] <= 3), p[i], int(p[i] >= 0.5), *extra]
            )
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--shuffles", type=int, default=100)
    args = parser.parse_args()
    print(json.dumps(run_activity_replay(args.source, args.out, args.shuffles), indent=2))
