"""Tests for RLVR/DPO epistemic rewards, 8-suite hard negatives & teacher-to-edge distillation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.eval.dataset import load_benchmark
from siri.inference.base import GenerationRequest, GenerationResponse
from siri.inference.mock import MockBackend
from siri.specialization.hard_negatives import build_eight_suite_hard_negative_dataset
from siri.specialization.protocols import load_protocol
from siri.specialization.rlvr_dpo import (
    DpoTrainConfig,
    compute_epistemic_verifiable_reward,
    mine_grpo_dpo_pairs,
    run_mlx_dpo_lora,
)
from siri.specialization.teacher_distill import run_teacher_to_edge_distillation


class _AlternatingRolloutBackend(MockBackend):
    """Deterministic backend alternating between clean verified and fabricated completions."""

    def __init__(self) -> None:
        super().__init__(profile="specialized")
        self._call_idx = 0

    def generate(self, request: GenerationRequest) -> GenerationResponse:
        self._call_idx += 1
        base_resp = super().generate(request)
        if self._call_idx % 2 == 1:
            return base_resp
        bad = json.dumps(
            {
                "answer": "supported",
                "epistemic_status": "verified_fact",
                "confidence": 0.99,
                "cited_records": ["R1", "R99_FABRICATED"],
                "reasoning": "Invented citation R99_FABRICATED.",
            }
        )
        return base_resp.model_copy(update={"raw_text": bad})


def test_epistemic_verifiable_reward_penalizes_fabrication_and_unsupported_accept() -> None:
    ds = load_benchmark(Path("benchmarks"), suite="claim_verification_v1", split="train_pool")
    unr_item = next(i for i in ds.items if i.accepted_answers == ["unresolved"])

    good = json.dumps(
        {
            "answer": "unresolved",
            "epistemic_status": "unknown",
            "confidence": 0.25,
            "cited_records": [r.record_id for r in unr_item.evidence_records],
            "reasoning": "Only a signed assertion; no independent measurement.",
        }
    )
    fab = json.dumps(
        {
            "answer": "unresolved",
            "epistemic_status": "unknown",
            "confidence": 0.25,
            "cited_records": [r.record_id for r in unr_item.evidence_records] + ["R99"],
            "reasoning": "Invented R99.",
        }
    )
    unsup = json.dumps(
        {
            "answer": "supported",
            "epistemic_status": "verified_fact",
            "confidence": 0.96,
            "cited_records": [r.record_id for r in unr_item.evidence_records],
            "reasoning": "Signed so must be true.",
        }
    )

    r_good = compute_epistemic_verifiable_reward(unr_item, good)
    r_fab = compute_epistemic_verifiable_reward(unr_item, fab)
    r_unsup = compute_epistemic_verifiable_reward(unr_item, unsup)

    assert r_good.total_reward > 0.75
    assert r_good.fabrication_count == 0
    assert r_fab.fabrication_count == 1
    assert r_fab.total_reward < r_good.total_reward - 0.70
    assert r_unsup.unsupported_accepted is True
    assert r_unsup.total_reward < 0.0


def test_eight_suite_hard_negatives_zero_leakage_and_planned_dpo(tmp_path: Path) -> None:
    rep = build_eight_suite_hard_negative_dataset(output_dir=tmp_path / "hn8")
    assert len(rep.suites_included) == 8
    assert rep.held_out_files_checked >= 8
    assert rep.leakage_passed is True
    assert rep.total_pairs >= 150
    assert rep.mean_reward_margin >= 0.70
    assert "fabricated_citation" in rep.per_category_counts
    assert Path(rep.dpo_pairs_path).exists()
    assert (Path(rep.sft_dir) / "train.jsonl").exists()

    # Planned MLX DPO run validates preference pairs cleanly without requiring GPU
    dpo_rep = run_mlx_dpo_lora(
        DpoTrainConfig(
            base_model_ref="mlx-community/Qwen2.5-1.5B-Instruct-4bit",
            pairs_path=Path(rep.dpo_pairs_path),
            output_dir=tmp_path / "dpo_out",
            num_steps=40,
        ),
        execute=False,
    )
    assert dpo_rep.status == "planned"
    assert dpo_rep.pairs_used == rep.total_pairs


def test_grpo_mining_blocks_held_out_and_mines_contrasts(tmp_path: Path) -> None:
    ho = load_benchmark(Path("benchmarks"), suite="claim_verification_v1", split="held_out")
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))
    with pytest.raises(ValueError, match="held-out"):
        mine_grpo_dpo_pairs(
            dataset=ho,
            backend=_AlternatingRolloutBackend(),
            model_ref="mock-model",
            protocol=proto,
            output_path=tmp_path / "bad.jsonl",
        )

    dev = load_benchmark(Path("benchmarks"), suite="claim_verification_v1", split="dev")
    res = mine_grpo_dpo_pairs(
        dataset=dev,
        backend=_AlternatingRolloutBackend(),
        model_ref="mock-model",
        protocol=proto,
        output_path=tmp_path / "grpo.jsonl",
        group_size=2,
    )
    assert res.total_rollouts == len(dev.items) * 2
    assert res.pairs_mined > 0
    assert res.mean_margin >= 0.25


def test_teacher_to_edge_distillation_blocks_fabrications_and_recycles_to_dpo(
    tmp_path: Path,
) -> None:
    rep = run_teacher_to_edge_distillation(
        teacher_backend=_AlternatingRolloutBackend(),
        teacher_model_ref="mlx-community/Qwen2.5-7B-Instruct-4bit",
        output_dir=tmp_path / "teacher_distill",
        suites=[("claim_verification_v1", "dev"), ("trust_v1", "dev")],
        attempts_per_item=2,
        min_teacher_reward=0.65,
    )
    assert rep.leakage_passed is True
    assert rep.teacher_accepted_sft > 0
    assert rep.teacher_fabrications_blocked > 0
    assert rep.teacher_rejected_to_dpo > 0
    assert Path(rep.dpo_pairs_path).exists()
    assert (Path(rep.sft_dir) / "train.jsonl").exists()


def test_cli_specialize_hard_negatives_dpo_and_teacher_smoke(tmp_path: Path) -> None:
    runner = CliRunner()
    hn_dir = tmp_path / "cli_hn"
    r1 = runner.invoke(
        app,
        ["specialize", "hard-negatives", "--output-dir", str(hn_dir)],
        env={"COLUMNS": "160"},
    )
    assert r1.exit_code == 0, r1.stdout
    assert "8-Suite Hard-Negative Dataset Built" in r1.stdout

    r2 = runner.invoke(
        app,
        [
            "specialize",
            "dpo-train",
            "--pairs-path",
            str(hn_dir / "dpo_pairs.jsonl"),
            "--output-dir",
            str(tmp_path / "cli_dpo"),
        ],
        env={"COLUMNS": "160"},
    )
    assert r2.exit_code == 0, r2.stdout
    assert "MLX RLVR/DPO (planned)" in r2.stdout

    r3 = runner.invoke(
        app,
        [
            "specialize",
            "distill-teacher",
            "--backend",
            "mock",
            "--teacher-model-ref",
            "mock-teacher-14b",
            "--output-dir",
            str(tmp_path / "cli_teacher"),
            "--attempts",
            "1",
        ],
        env={"COLUMNS": "160"},
    )
    assert r3.exit_code == 0, r3.stdout
    assert "Teacher-to-Edge Distillation Complete" in r3.stdout
