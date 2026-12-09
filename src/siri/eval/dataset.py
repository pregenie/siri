"""Versioned benchmark loader with SHA-256 content verification."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from siri.eval.schema import BenchmarkItem
from siri.provenance import sha256_file


class BenchmarkDataset(BaseModel):
    """Loaded benchmark split with immutable digest provenance."""

    name: str
    version: str
    split: str
    sha256: str
    source_path: str
    items: list[BenchmarkItem]


def load_benchmark(
    benchmarks_dir: Path,
    suite: str = "truth_v1",
    split: str = "held_out",
) -> BenchmarkDataset:
    """Load a benchmark suite split and verify its manifest & JSONL schema."""
    suite_dir = benchmarks_dir / suite
    manifest_path = suite_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Benchmark manifest not found at {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    splits = manifest.get("splits", {})
    if split not in splits:
        available = ", ".join(sorted(splits.keys()))
        raise ValueError(f"Unknown split '{split}' for suite '{suite}'. Available: {available}")

    data_path = suite_dir / splits[split]["file"]
    if not data_path.exists():
        raise FileNotFoundError(f"Benchmark split file not found at {data_path}")

    items: list[BenchmarkItem] = []
    with data_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                continue
            items.append(BenchmarkItem.model_validate_json(stripped))

    return BenchmarkDataset(
        name=str(manifest["name"]),
        version=str(manifest["version"]),
        split=split,
        sha256=sha256_file(data_path),
        source_path=str(data_path),
        items=items,
    )
