"""Helpers for turning reviewed Truth/Evidence benchmarks into executable Pool work units."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from siri.eval.dataset import BenchmarkDataset, load_benchmark
from siri.pool.schema import UnitSpec
from siri.specialization.leakage import check_dataset_leakage, load_prompts_from_jsonl


class PilotDatasetAudit(BaseModel):
    """Integrity and leakage audit report for a dev/held_out evidentiary pilot suite."""

    suite: str
    dev_count: int
    held_out_count: int
    dev_sha256: str
    held_out_sha256: str
    overlapping_origins: list[str] = Field(default_factory=list)
    dev_held_out_leakage_passed: bool
    all_items_have_evidence: bool
    passed: bool


def benchmark_to_pool_units(
    dataset: BenchmarkDataset,
    *,
    job_prefix: str = "",
    required_memory_gb: float = 2.0,
    splittable: bool = False,
    priority: int = 0,
) -> list[UnitSpec]:
    """Convert every BenchmarkItem in a dataset into an independently verifiable Pool UnitSpec."""
    prefix = f"{job_prefix}-" if job_prefix else ""
    units: list[UnitSpec] = []
    for item in dataset.items:
        units.append(
            UnitSpec(
                unit_id=f"{prefix}{item.id}",
                payload={
                    "dataset": dataset.name,
                    "dataset_version": dataset.version,
                    "dataset_split": dataset.split,
                    "dataset_sha256": dataset.sha256,
                    "item_id": item.id,
                    "domain": item.domain,
                    "prompt": item.prompt,
                    "evidence_records": [r.model_dump() for r in item.evidence_records],
                },
                required_memory_gb=required_memory_gb,
                splittable=splittable,
                priority=priority,
            )
        )
    return units


def load_pilot_100_units(
    benchmarks_dir: Path = Path("benchmarks"),
    *,
    suite: str = "truth_evidence_pilot_100",
    split: str = "held_out",
    job_prefix: str = "",
    required_memory_gb: float = 2.0,
) -> tuple[BenchmarkDataset, list[UnitSpec]]:
    """Load the reviewed 100-claim pilot suite and materialize Pool UnitSpecs."""
    dataset = load_benchmark(benchmarks_dir, suite=suite, split=split)
    units = benchmark_to_pool_units(
        dataset,
        job_prefix=job_prefix,
        required_memory_gb=required_memory_gb,
    )
    return dataset, units


def audit_pilot_dataset(
    benchmarks_dir: Path = Path("benchmarks"),
    *,
    suite: str = "truth_evidence_pilot_100",
) -> PilotDatasetAudit:
    """Verify source-family disjointness, evidence completeness, and zero dev/held-out leakage."""
    dev_ds = load_benchmark(benchmarks_dir, suite=suite, split="dev")
    ho_ds = load_benchmark(benchmarks_dir, suite=suite, split="held_out")

    dev_origins = {
        rec.origin_source_id
        for item in dev_ds.items
        for rec in item.evidence_records
    }
    ho_origins = {
        rec.origin_source_id
        for item in ho_ds.items
        for rec in item.evidence_records
    }
    overlap = sorted(dev_origins & ho_origins)

    all_have_ev = all(len(item.evidence_records) > 0 for item in [*dev_ds.items, *ho_ds.items])
    leak = check_dataset_leakage(
        load_prompts_from_jsonl(Path(dev_ds.source_path)),
        [Path(ho_ds.source_path)],
    )
    passed = (not overlap) and leak.passed and all_have_ev

    return PilotDatasetAudit(
        suite=suite,
        dev_count=len(dev_ds.items),
        held_out_count=len(ho_ds.items),
        dev_sha256=dev_ds.sha256,
        held_out_sha256=ho_ds.sha256,
        overlapping_origins=overlap,
        dev_held_out_leakage_passed=leak.passed,
        all_items_have_evidence=all_have_ev,
        passed=passed,
    )
