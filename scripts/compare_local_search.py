"""Collect fresh, single-machine workload timing tasks for a bounded search experiment.

These are controlled local workloads, with wall and process clocks as correlated
measurements. They are not independent field sites or hydraulic observations.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import time
from pathlib import Path
from statistics import fmean

from siri.research.matched_search import compare_search


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root: Path = args.output
    root.mkdir(parents=True, exist_ok=False)
    workloads = [
        (2048, 2112),
        (4096, 4352),
        (8192, 8448),
        (16384, 17408),
        (32768, 33792),
        (65536, 67584),
    ]
    plan = {
        "source": "single_machine_controlled_sha256_timing",
        "byte_counts": workloads,
        "train_groups": 5,
        "final_groups": 3,
        "per_group": 24,
        "calls_per_sample": 12,
        "seed": 20261213,
        "attempts": 5,
        "metric": "mean_group_brier",
    }
    (root / "plan.json").write_text(json.dumps(plan, indent=2))
    channels = ["wall_ns", "cpu_ns"]
    manifest = root / "channels.json"
    manifest.write_text(json.dumps(channels))
    rng = random.Random(20261213)
    results = []
    for task, (low, high) in enumerate(workloads):
        inputs = [bytes(low), bytes(high)]
        for split, count in [("train", 5), ("test", 3)]:
            path = root / f"{task}-{split}.csv"
            with path.open("x", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(
                    ["episode_id", "group_id", "segment_id", "label", "supported", *channels]
                )
                for group in range(count):
                    key = f"{task}-{split}-{group}"
                    labels = [0, 1] * 12
                    rng.shuffle(labels)
                    for i, label in enumerate(labels):
                        data = inputs[label]
                        t0 = time.perf_counter_ns()
                        c0 = time.process_time_ns()
                        for _ in range(12):
                            hashlib.sha256(data).digest()
                        cpu = time.process_time_ns() - c0
                        wall = time.perf_counter_ns() - t0
                        writer.writerow([f"{key}-{i}", key, 0, label, 1, wall, cpu])
        result = compare_search(
            root / f"{task}-train.csv",
            root / f"{task}-test.csv",
            manifest,
            root / "archive",
            budget=5,
            seed=20261213,
        )
        arms=result["arms"]
        assert isinstance(arms,dict)
        results.append(arms)
    scores = {
        name: fmean(task[name]["mean_brier"] for task in results) for name in ("grid", "seeded")
    }
    summary = {
        "status": "single_machine_research_only",
        "tasks": len(results),
        "test_episodes": len(results) * 3 * 24,
        "mean_brier": scores,
        "per_arm_search_fits": len(results) * 5 * 5,
        "per_arm_refits": len(results),
        "per_arm_verifications": len(results),
    }
    (root / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
