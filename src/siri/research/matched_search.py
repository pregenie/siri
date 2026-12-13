"""Paired, fixed-fit-budget strategy comparison on previously unopened episode tasks."""

from __future__ import annotations

import json
from pathlib import Path
from time import perf_counter

import numpy as np
from numpy.typing import NDArray

from siri.eval.episode_csv import _load_csv
from siri.observations.episodes import EpisodeBatch, EpisodeClassifier
from siri.observations.streams import canonical_digest
from siri.provenance import sha256_file


def _search(
    batch: EpisodeBatch, y: NDArray[np.int64], groups: list[str], choices: list[float]
) -> tuple[EpisodeClassifier | None, dict[str, object]]:
    start = perf_counter()
    log: list[dict[str, object]] = []
    best: tuple[float, float] | None = None
    unique = sorted(set(groups))
    for penalty in choices:
        losses = []
        try:
            for held in unique:
                tr = np.flatnonzero(np.asarray(groups) != held)
                val = np.flatnonzero(np.asarray(groups) == held)
                model = EpisodeClassifier.fit(
                    batch.take(tr), y[tr], required_features=batch.feature_names, l2=penalty
                )
                losses.append(float(np.mean((model.predict(batch.take(val)) - y[val]) ** 2)))
        except (ValueError, np.linalg.LinAlgError) as exc:
            log.append(dict(l2=penalty, failure=str(exc), charged_fits=len(unique)))
            continue
        loss = float(np.mean(losses))
        log.append(dict(l2=penalty, brier=loss, charged_fits=len(unique)))
        best = min(best, (loss, penalty)) if best else (loss, penalty)
    winner = None
    outcome: dict[str, object] = {
        "attempts": log,
        "search_fit_credits": len(choices) * len(unique),
        "refit_credits": 1,
        "verification_credits": 1,
        "selected": best[1] if best else None,
    }
    if best:
        try:
            winner = EpisodeClassifier.fit(
                batch, y, required_features=batch.feature_names, l2=best[1]
            )
        except (ValueError, np.linalg.LinAlgError) as exc:
            outcome["refit_failure"] = str(exc)
    outcome["search_and_refit_seconds"] = perf_counter() - start
    return winner, outcome


def compare_search(
    train: Path, test: Path, manifest: Path, archive: Path, *, budget: int = 5, seed: int = 42
) -> dict[str, object]:
    """Grid vs seeded sampling on the same L2 grid. Reserve verification even after failure."""
    if not 2 <= budget <= 32:
        raise ValueError("Budget must be between 2 and 32 candidate attempts.")
    mapping: dict[str, str] = {}
    batch, ids, groups, y = _load_csv(train, group_index=mapping)
    if len(groups) < 3 or tuple(json.loads(manifest.read_text())) != batch.feature_names:
        raise ValueError("Require three independent development groups and the frozen panel.")
    pool = np.geomspace(0.01, 100, 65)
    choices = {
        "grid": pool[np.linspace(0, len(pool) - 1, budget, dtype=int)].tolist(),
        "seeded": np.random.default_rng(seed).choice(pool, size=budget, replace=False).tolist(),
    }
    # Only the digests are available here. Neither search can access the final examples.
    frozen = {
        "train": sha256_file(train),
        "test": sha256_file(test),
        "manifest": sha256_file(manifest),
        "seed": seed,
        "candidates": choices,
        "objective": "mean_group_brier",
        "budget": budget,
        "folds": sorted(groups),
        "baseline_l2": 1.0,
    }
    baseline = EpisodeClassifier.fit(batch, y, required_features=batch.feature_names)
    arms = {
        arm: _search(batch, y, [mapping[k] for k in ids], options)
        for arm, options in choices.items()
    }
    # An exclusive reservation survives interruption and prevents repeat confirmation.
    archive.mkdir(parents=True, exist_ok=True)
    task = archive / str(frozen["test"])
    task.mkdir(exist_ok=False)
    (task / "frozen.json").write_text(json.dumps(frozen, indent=2))
    test_map: dict[str, str] = {}
    held, held_ids, held_groups, labels = _load_csv(test, group_index=test_map)
    if (
        sha256_file(test) != frozen["test"]
        or sha256_file(train) != frozen["train"]
        or set(ids).intersection(held_ids)
        or groups.intersection(held_groups)
        or held.feature_names != batch.feature_names
    ):
        raise ValueError("Overlapping, changed or mismatched final task.")
    # Disallow reopened cohorts even when the rows are shuffled or labels revised.
    cohorts = archive / "enrolled"
    cohorts.mkdir(exist_ok=True)
    for key in held_ids:
        with (cohorts / canonical_digest(key)).open("x") as f:
            f.write(task.name)
    groups_arr = np.asarray([test_map[k] for k in held_ids])

    def score(model: EpisodeClassifier) -> dict[str, float]:
        loss = (model.predict(held) - labels) ** 2
        return {g: float(np.mean(loss[groups_arr == g])) for g in sorted(held_groups)}

    control = score(baseline)
    results: dict[str, object] = {}
    for name, (winner, record) in arms.items():
        start = perf_counter()
        # An unsuccessful search falls back to the common baseline and still pays full cost.
        scores = score(winner or baseline)
        record.update(
            verification_seconds=perf_counter() - start,
            used_baseline=winner is None,
            final_brier=scores,
            mean_brier=float(np.mean(list(scores.values()))),
            gain=float(np.mean([control[k] - scores[k] for k in control])),
        )
        results[name] = record
    report = {
        "status": "research_only",
        "contract": frozen,
        "test_groups": sorted(held_groups),
        "test_episodes": len(held_ids),
        "baseline_brier": control,
        "arms": results,
    }
    (task / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    return report
