"""Leakage-checked SFT dataset builder for MLX LoRA and PyTorch/PEFT QLoRA."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from siri.provenance import sha256_file, utc_now
from siri.specialization.groups import partitions
from siri.specialization.leakage import LeakageReport, check_dataset_leakage
from siri.specialization.protocols import ProtocolSpec


class LeakageError(RuntimeError):
    """Raised when candidate training data overlaps held-out evaluation splits."""

    def __init__(self, report: LeakageReport) -> None:
        self.report = report
        super().__init__(
            f"Leakage gate rejected dataset: {len(report.matches)} match(es) "
            f"against held-out benchmarks."
        )


class SftSeedExample(BaseModel):
    """Structured training record for SIRI Truth specialization."""

    id: str
    attribute: str = "truth"
    prompt: str
    answer: str
    epistemic_status: str
    confidence: float
    reasoning: str
    scenario_id: str | None = None
    event_id: str | None = None
    origin_id: str | None = None
    controller_id: str | None = None
    device_id: str | None = None
    participant_id: str | None = None


class DatasetBuildResult(BaseModel):
    """Manifest returned after building a leakage-verified training dataset."""

    output_dir: str
    dataset_format: Literal["mlx", "peft"]
    train_count: int
    valid_count: int
    train_sha256: str
    valid_sha256: str
    leakage_report: LeakageReport
    manifest_path: str


def build_sft_dataset(
    *,
    input_path: Path,
    output_dir: Path,
    protocol: ProtocolSpec,
    held_out_paths: list[Path],
    dataset_format: Literal["mlx", "peft"] = "mlx",
    valid_ratio: float = 0.2,
    seed: int = 42,
    ngram_threshold: float = 0.55,
) -> DatasetBuildResult:
    """Validate zero held-out leakage and emit train/valid chat JSONL files."""
    rows: list[dict[str, object]] = []
    examples: list[SftSeedExample] = []
    with input_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                continue
            rows.append(json.loads(stripped))
            examples.append(SftSeedExample.model_validate(rows[-1]))

    if not examples:
        raise ValueError(f"No training examples found in {input_path}")

    prompts = [(ex.id, ex.prompt) for ex in examples]
    leakage_report = check_dataset_leakage(
        training_prompts=prompts,
        held_out_paths=held_out_paths,
        ngram_threshold=ngram_threshold,
    )
    if not leakage_report.passed:
        raise LeakageError(leakage_report)

    train_ids, valid_ids = partitions(rows, held_out_paths, seed, valid_ratio)
    train_rows = [examples[i] for i in train_ids]
    valid_rows = [examples[i] for i in valid_ids]

    output_dir.mkdir(parents=True, exist_ok=True)
    train_path = output_dir / "train.jsonl"
    valid_path = output_dir / "valid.jsonl"

    def _to_record(example: SftSeedExample) -> dict[str, object]:
        assistant_json = json.dumps(
            {
                "answer": example.answer,
                "epistemic_status": example.epistemic_status,
                "confidence": example.confidence,
                "reasoning": example.reasoning,
            },
            ensure_ascii=False,
        )
        messages = [
            {"role": "system", "content": protocol.system_prompt},
            {"role": "user", "content": example.prompt},
            {"role": "assistant", "content": assistant_json},
        ]
        if dataset_format == "mlx":
            return {"messages": messages}
        return {"id": example.id, "attribute": example.attribute, "messages": messages}

    def _write_jsonl(path: Path, rows: list[SftSeedExample]) -> None:
        with path.open("w", encoding="utf-8") as out:
            for row in rows:
                out.write(json.dumps(_to_record(row), ensure_ascii=False))
                out.write(chr(10))

    _write_jsonl(train_path, train_rows)
    _write_jsonl(valid_path, valid_rows)

    train_sha = sha256_file(train_path)
    valid_sha = sha256_file(valid_path)
    manifest_path = output_dir / "dataset_manifest.json"
    manifest_payload = {
        "created_at": utc_now().isoformat(),
        "input_path": str(input_path),
        "input_sha256": sha256_file(input_path),
        "protocol_name": protocol.name,
        "protocol_sha256": protocol.sha256,
        "dataset_format": dataset_format,
        "seed": seed,
        "train_count": len(train_rows),
        "valid_count": len(valid_rows),
        "grouped_split": {"train_indices": train_ids, "valid_indices": valid_ids},
        "train_sha256": train_sha,
        "valid_sha256": valid_sha,
        "held_out_guard": [str(p) for p in held_out_paths],
        "leakage_report": leakage_report.model_dump(),
    }
    manifest_path.write_text(json.dumps(manifest_payload, indent=2) + chr(10), encoding="utf-8")

    return DatasetBuildResult(
        output_dir=str(output_dir),
        dataset_format=dataset_format,
        train_count=len(train_rows),
        valid_count=len(valid_rows),
        train_sha256=train_sha,
        valid_sha256=valid_sha,
        leakage_report=leakage_report,
        manifest_path=str(manifest_path),
    )
