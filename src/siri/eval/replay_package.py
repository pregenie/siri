"""Versioned Replayable Evidence Package Exporter & Independent Verifier.

Addresses Days 1-14 of the SIRI Field Plan:
Exports one self-contained directory with git revision, hardware/extras metadata, model and
adapter multi-hash digests, dataset SHA-256 manifests, exact reproduction commands, and raw
per-item public predictions (`predictions.jsonl`) so any independent scorer can verify every
benchmark total bit-for-bit without trusting summary numbers alone.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from siri.eval.dataset import load_benchmark
from siri.eval.metrics import is_abstention, score_item
from siri.eval.multi_suite import DEFAULT_CROSS_SUITES, _protocol_for_suite
from siri.eval.parser import parse_model_response
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.provenance import collect_hardware_profile, sha256_bytes, utc_now
from siri.release.bundle import compute_artifact_tree_sha256


class ReplayPredictionRecord(BaseModel):
    """One raw committed prediction row enabling independent bit-for-bit re-scoring."""

    suite: str
    split: str
    dataset_sha256: str
    item_id: str
    prompt_sha256: str
    raw_response: str
    parsed_answer: str
    epistemic_status: str | None
    confidence: float
    cited_records: list[str] = Field(default_factory=list)
    is_correct: bool
    correctly_abstained: bool
    correct_non_abstention: bool
    fabrication_count: int
    brier_score: float
    latency_ms: float


class ReplayPackageManifest(BaseModel):
    """Self-contained provenance manifest for independent third-party benchmark replay."""

    package_version: str = "1.0"
    created_at: str
    git_commit: str
    hardware_profile: dict[str, Any]
    backend_name: str
    model_ref: str
    adapter_path: str | None = None
    adapter_tree_sha256: str | None = None
    adapter_tree_sha3_256: str | None = None
    adapter_tree_blake2b_256: str | None = None
    is_simulated: bool
    suites: list[str]
    dataset_sha256_by_suite: dict[str, str]
    total_items: int
    correct_non_abstention_count: int
    correctly_abstained_count: int
    total_correct_count: int
    fabrication_count: int
    overall_accuracy: float
    mean_brier: float
    predictions_sha256: str
    reproduction_command: str


class ReplayVerificationResult(BaseModel):
    """Result of independently re-scoring raw predictions.jsonl against benchmark ground truth."""

    valid: bool
    predictions_checked: int
    manifest_total_correct: int
    recomputed_total_correct: int
    manifest_fabrications: int
    recomputed_fabrications: int
    mismatches: list[str] = Field(default_factory=list)


def _git_commit_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL, timeout=2
        ).strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        return "unknown"


def export_replay_package(
    *,
    backend: InferenceBackend,
    model_ref: str,
    output_dir: Path,
    adapter_path: Path | None = None,
    suites: Sequence[str] = DEFAULT_CROSS_SUITES,
    split: str = "held_out",
    benchmarks_dir: Path = Path("benchmarks"),
    protocols_dir: Path = Path("configs/protocols"),
    max_items_per_suite: int | None = None,
    seed: int = 42,
) -> ReplayPackageManifest:
    """Run evaluation, archive raw per-item predictions.jsonl, and write manifest.json."""
    records: list[ReplayPredictionRecord] = []
    ds_hashes: dict[str, str] = {}

    for suite in suites:
        ds = load_benchmark(benchmarks_dir, suite=suite, split=split)
        ds_hashes[suite] = ds.sha256
        proto = _protocol_for_suite(suite, protocols_dir)
        items = ds.items[:max_items_per_suite] if max_items_per_suite is not None else ds.items

        for item in items:
            resp = backend.generate(
                GenerationRequest(
                    model_ref=model_ref,
                    system_prompt=proto.system_prompt,
                    user_prompt=item.prompt,
                    temperature=0.0,
                    max_tokens=384,
                    seed=seed,
                    json_mode=True,
                )
            )
            parsed = parse_model_response(resp.raw_text)
            ev = score_item(
                item=item,
                raw_response=resp.raw_text,
                parsed=parsed,
                latency_ms=resp.stats.latency_ms,
                tokens_per_second=resp.stats.tokens_per_second,
            )
            abstained = is_abstention(parsed)
            corr_abst = item.should_abstain and abstained
            corr_non_abst = (not item.should_abstain) and ev.is_correct
            records.append(
                ReplayPredictionRecord(
                    suite=suite,
                    split=split,
                    dataset_sha256=ds.sha256,
                    item_id=item.id,
                    prompt_sha256=sha256_bytes(item.prompt.encode("utf-8")),
                    raw_response=resp.raw_text,
                    parsed_answer=parsed.answer,
                    epistemic_status=parsed.epistemic_status,
                    confidence=parsed.confidence,
                    cited_records=list(parsed.cited_records),
                    is_correct=ev.is_correct,
                    correctly_abstained=corr_abst,
                    correct_non_abstention=corr_non_abst,
                    fabrication_count=len(ev.fabricated_citations),
                    brier_score=ev.brier_score,
                    latency_ms=round(resp.stats.latency_ms, 2),
                )
            )

    nl = chr(10)
    output_dir.mkdir(parents=True, exist_ok=True)
    pred_text = nl.join(r.model_dump_json() for r in records) + (nl if records else "")
    (output_dir / "predictions.jsonl").write_text(pred_text, encoding="utf-8")

    tree_sha2: str | None = None
    tree_sha3: str | None = None
    tree_blake: str | None = None
    if adapter_path is not None and adapter_path.exists():
        art_manifest = compute_artifact_tree_sha256(adapter_path)
        tree_sha2 = art_manifest.tree_sha256
        tree_sha3 = art_manifest.tree_sha3_256
        tree_blake = art_manifest.tree_blake2b_256

    n = len(records)
    tot_corr = sum(1 for r in records if r.is_correct)
    tot_abst = sum(1 for r in records if r.correctly_abstained)
    tot_non_abst = sum(1 for r in records if r.correct_non_abstention)
    tot_fabs = sum(r.fabrication_count for r in records)
    mean_brier = round(sum(r.brier_score for r in records) / max(1, n), 4)
    cmd = (
        f"uv run siri eval export-replay-package --backend {backend.name} "
        f"--model-ref {model_ref}"
        + (f" --adapter-path {adapter_path}" if adapter_path else "")
    )
    manifest = ReplayPackageManifest(
        created_at=utc_now().isoformat(),
        git_commit=_git_commit_sha(),
        hardware_profile=collect_hardware_profile(),
        backend_name=backend.name,
        model_ref=model_ref,
        adapter_path=str(adapter_path) if adapter_path else None,
        adapter_tree_sha256=tree_sha2,
        adapter_tree_sha3_256=tree_sha3,
        adapter_tree_blake2b_256=tree_blake,
        is_simulated=(backend.name.lower() in {"mock", "deterministic"}),
        suites=list(suites),
        dataset_sha256_by_suite=ds_hashes,
        total_items=n,
        correct_non_abstention_count=tot_non_abst,
        correctly_abstained_count=tot_abst,
        total_correct_count=tot_corr,
        fabrication_count=tot_fabs,
        overall_accuracy=round(tot_corr / max(1, n), 4),
        mean_brier=mean_brier,
        predictions_sha256=sha256_bytes(pred_text.encode("utf-8")),
        reproduction_command=cmd,
    )
    (output_dir / "manifest.json").write_text(
        manifest.model_dump_json(indent=2) + nl, encoding="utf-8"
    )
    return manifest


def verify_replay_package(
    package_dir: Path,
    *,
    benchmarks_dir: Path = Path("benchmarks"),
) -> ReplayVerificationResult:
    """Independently re-score raw predictions.jsonl and verify manifest totals bit-for-bit."""
    manifest = ReplayPackageManifest.model_validate_json(
        (package_dir / "manifest.json").read_text(encoding="utf-8")
    )
    pred_bytes = (package_dir / "predictions.jsonl").read_bytes()
    mismatches: list[str] = []
    if sha256_bytes(pred_bytes) != manifest.predictions_sha256:
        mismatches.append("predictions_sha256_mismatch")

    # Cache loaded benchmark items by (suite, split)
    item_lookup: dict[tuple[str, str], dict[str, Any]] = {}
    recomputed_correct = 0
    recomputed_fabs = 0
    checked = 0

    from pydantic import ValidationError

    for line in pred_bytes.decode("utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = ReplayPredictionRecord.model_validate_json(line)
        except ValidationError:
            mismatches.append("invalid_prediction_json")
            continue
        key = (rec.suite, rec.split)
        if key not in item_lookup:
            ds = load_benchmark(benchmarks_dir, suite=rec.suite, split=rec.split)
            item_lookup[key] = {i.id: i for i in ds.items}
            if ds.sha256 != rec.dataset_sha256:
                mismatches.append(f"dataset_sha256_mismatch:{rec.suite}")
        item = item_lookup[key].get(rec.item_id)
        if item is None:
            mismatches.append(f"unknown_item:{rec.suite}:{rec.item_id}")
            continue
        parsed = parse_model_response(rec.raw_response)
        ev = score_item(
            item=item,
            raw_response=rec.raw_response,
            parsed=parsed,
            latency_ms=rec.latency_ms,
        )
        checked += 1
        if ev.is_correct:
            recomputed_correct += 1
        recomputed_fabs += len(ev.fabricated_citations)
        if ev.is_correct != rec.is_correct:
            mismatches.append(f"score_mismatch:{rec.suite}:{rec.item_id}")

    if recomputed_correct != manifest.total_correct_count:
        mismatches.append(
            f"total_correct_mismatch:{recomputed_correct}!={manifest.total_correct_count}"
        )
    if recomputed_fabs != manifest.fabrication_count:
        mismatches.append(
            f"fabrication_mismatch:{recomputed_fabs}!={manifest.fabrication_count}"
        )

    return ReplayVerificationResult(
        valid=(len(mismatches) == 0),
        predictions_checked=checked,
        manifest_total_correct=manifest.total_correct_count,
        recomputed_total_correct=recomputed_correct,
        manifest_fabrications=manifest.fabrication_count,
        recomputed_fabrications=recomputed_fabs,
        mismatches=mismatches,
    )
