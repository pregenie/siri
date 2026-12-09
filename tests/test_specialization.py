"""Tests for protocol loading, leakage-gated SFT dataset preparation, and LoRA plans."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from siri.specialization.dataset_builder import LeakageError, build_sft_dataset
from siri.specialization.protocols import load_protocol
from siri.specialization.trainer import load_training_config, run_training


def test_build_sft_dataset_mlx_and_training_dry_run(tmp_path: Path) -> None:
    protocol = load_protocol(Path("configs/protocols/truth_v1.yaml"))
    ds_dir = tmp_path / "dataset"

    result = build_sft_dataset(
        input_path=Path("data/training/truth_sft_seed.jsonl"),
        output_dir=ds_dir,
        protocol=protocol,
        held_out_paths=[Path("benchmarks/truth_v1/held_out.jsonl")],
        dataset_format="mlx",
    )
    assert result.leakage_report.passed is True
    assert result.train_count + result.valid_count == 12
    assert (ds_dir / "train.jsonl").exists()
    assert (ds_dir / "valid.jsonl").exists()
    assert (ds_dir / "dataset_manifest.json").exists()

    cfg = load_training_config(Path("configs/training/mlx_lora_gemma4_e2b.yaml"))
    cfg.dataset_dir = ds_dir
    cfg.output_dir = tmp_path / "adapter"

    plan = run_training(cfg, execute=False)
    assert plan.status == "planned"
    assert Path(plan.adapter_manifest_path).exists()
    assert plan.ollama_modelfile_path is not None
    assert Path(plan.ollama_modelfile_path).exists()
    modelfile_text = Path(plan.ollama_modelfile_path).read_text(encoding="utf-8")
    assert "FROM gemma4:e2b" in modelfile_text
    assert "ADAPTER " in modelfile_text


def test_build_sft_dataset_blocks_leaked_input(tmp_path: Path) -> None:
    protocol = load_protocol(Path("configs/protocols/truth_v1.yaml"))
    bad_input = tmp_path / "leaked.jsonl"
    leaked_row = {
        "id": "leak-1",
        "attribute": "truth",
        "prompt": "What is the chemical symbol for gold?",
        "answer": "Au",
        "epistemic_status": "verified_fact",
        "confidence": 0.99,
        "reasoning": "From Latin aurum.",
    }
    bad_input.write_text(json.dumps(leaked_row) + chr(10), encoding="utf-8")

    with pytest.raises(LeakageError):
        build_sft_dataset(
            input_path=bad_input,
            output_dir=tmp_path / "out",
            protocol=protocol,
            held_out_paths=[Path("benchmarks/truth_v1/held_out.jsonl")],
        )
