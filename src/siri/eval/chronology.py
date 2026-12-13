"""Expanding-window splits based on actual sample and outcome availability."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict


class Window(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    episode_id: str
    group_id: str
    start: AwareDatetime
    cutoff: AwareDatetime
    target_end: AwareDatetime
    label_available: AwareDatetime


def splits(
    windows: list[Window],
    *,
    mode: Literal["forecast", "exchangeable"],
    gap: timedelta = timedelta(),
) -> list[tuple[list[int], list[int]]]:
    """Keep test groups intact. Purge overlaps, late labels and embargoed training rows."""
    if (
        gap < timedelta()
        or len({w.episode_id for w in windows}) != len(windows)
        or any(
            not w.episode_id
            or not w.group_id
            or not w.start <= w.cutoff <= w.target_end <= w.label_available
            for w in windows
        )
    ):
        raise ValueError("Invalid chronology, duplicate episode or missing group.")
    groups: dict[str, list[int]] = {}
    for i, w in enumerate(windows):
        groups.setdefault(w.group_id, []).append(i)
    folds = []
    for held in sorted(groups.values(), key=lambda ids: min(windows[j].start for j in ids)):
        boundary = min(windows[j].start for j in held) - gap
        train = [
            i
            for group, ids in groups.items()
            if group != windows[held[0]].group_id
            and (mode == "exchangeable" or max(windows[k].label_available for k in ids) < boundary)
            for i in ids
        ]
        if train:
            folds.append((train, held))
    if not folds:
        raise ValueError("No eligible training history after purging.")
    return folds


def replay(csv_file: Path, windows: Path, manifest: Path, gap: timedelta) -> dict[str, object]:
    """Chronological alternative to exchangeable group validation for episode CSVs."""
    import json

    import numpy as np
    from pydantic import TypeAdapter

    from siri.eval.episode_csv import _load_csv
    from siri.observations.episodes import EpisodeClassifier
    from siri.provenance import sha256_file

    group_index: dict[str, str] = {}
    batch, ids, _, y = _load_csv(csv_file, group_index=group_index)
    records = TypeAdapter(list[Window]).validate_json(windows.read_bytes())
    index = {w.episode_id: w for w in records}
    if (
        len(records) != len(index)
        or set(ids) != set(index)
        or any(index[k].group_id != group_index[k] for k in ids)
    ):
        raise ValueError("Each CSV episode requires its own matching time and group.")
    names = tuple(json.loads(manifest.read_text()))
    if names != batch.feature_names:
        raise ValueError("Incomplete feature manifest.")
    records = [index[k] for k in ids]
    results = []
    losses = []
    for tr, te in splits(records, mode="forecast", gap=gap):
        model = EpisodeClassifier.fit(batch.take(np.array(tr)), y[tr], required_features=names)
        scores = model.predict(batch.take(np.array(te)))
        losses.extend(((scores - y[te]) ** 2).tolist())
        results.append(
            {"train": [ids[i] for i in tr], "test": [ids[i] for i in te], "scores": scores.tolist()}
        )
    return {
        "status": "retrospective_research_only",
        "gap_seconds": gap.total_seconds(),
        "brier": float(np.mean(losses)),
        "scored": len(losses),
        "total": len(ids),
        "input_hashes": [sha256_file(p) for p in (csv_file, windows, manifest)],
        "folds": results,
    }
