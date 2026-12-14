"""Keep related observations together, including transitive links across several keys."""

from __future__ import annotations

import json
import random
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from siri.specialization.leakage import normalize_for_leakage

GROUPS = ("scenario_id", "event_id", "origin_id", "controller_id", "device_id", "participant_id")


def identities(row: Mapping[str, object]) -> set[tuple[str, str]]:
    keys = set()
    for fields in (row, row.get("metadata")):
        if isinstance(fields, dict):
            for name in GROUPS:
                value = fields.get(name)
                if value is not None and str(value).strip():
                    keys.add((name, str(value).strip()))
    return keys


def partitions(
    rows: Sequence[dict[str, object]], protected: Iterable[Path], seed: int, valid_ratio: float
) -> tuple[list[int], list[int]]:
    if not 0 <= valid_ratio < 1:
        raise ValueError("Invalid validation fraction")
    blocked = set()
    for file in protected:
        for line in file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                blocked.update(identities(json.loads(line)))
    parent = list(range(len(rows)))

    def root(i: int) -> int:
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner: dict[tuple[str, str], int] = {}
    for i, row in enumerate(rows):
        keys = identities(row)
        if keys & blocked:
            raise ValueError("Protected and development records share a provenance group")
        keys.add(("prompt", normalize_for_leakage(str(row["prompt"]))))
        for k in keys:
            original = owner.setdefault(k, i)
            parent[root(original)] = root(i)
    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(rows)):
        groups[root(i)].append(i)
    batches = list(groups.values())
    random.Random(seed).shuffle(batches)
    target = max(1, round(len(rows) * valid_ratio)) if valid_ratio else 0
    if len(rows) > 1 and target and len(batches) < 2:
        raise ValueError("Only one independent group. Cannot create a clean validation split.")
    valid: list[int] = []
    train: list[int] = []
    for i, batch in enumerate(batches):
        if len(valid) < target and i < len(batches) - 1:
            valid.extend(batch)
        else:
            train.extend(batch)
    return train, valid
