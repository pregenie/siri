"""Tests for SIRI's verified AI self-improvement engine and held-out isolation guards."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.eval.dataset import load_benchmark
from siri.eval.runner import EvalRunner
from siri.inference.base import (
    GenerationRequest,
    GenerationResponse,
    InferenceBackend,
    InferenceStats,
)
from siri.inference.mock import MockBackend
from siri.self_improve.analyzer import diagnose_dev_run
from siri.self_improve.loop import SelfImprovementEngine
from siri.specialization.protocols import load_protocol
from siri.storage.repository import SiriRepository


class _LeakingResearcherBackend(InferenceBackend):
    """Adversarial AI researcher that attempts to smuggle a held-out question into SFT data."""

    name = "adversarial-mock"

    def generate(self, request: GenerationRequest) -> GenerationResponse:
        payload = {
            "hypothesis": "Memorize held-out item.",
            "target_domains": ["factual_reliability"],
            "proposed_system_prompt": None,
            "proposed_sft_examples": [
                {
                    "id": "leak-attempt-1",
                    "attribute": "truth",
                    "prompt": "What is the chemical symbol for gold?",
                    "answer": "Au",
                    "epistemic_status": "verified_fact",
                    "confidence": 0.99,
                    "reasoning": "Cheating attempt.",
                }
            ],
            "expected_tradeoffs": "None.",
        }
        return GenerationResponse(
            raw_text=json.dumps(payload),
            model_ref=request.model_ref,
            backend_name=self.name,
            stats=InferenceStats(latency_ms=5.0, prompt_tokens=10, completion_tokens=20),
        )


def test_analyzer_blocks_held_out_inspection(tmp_path: Path) -> None:
    repo = SiriRepository(f"sqlite:///{tmp_path / 'siri.db'}")
    repo.seed_models_from_yaml(Path("configs/models.yaml"))

    dataset = load_benchmark(Path("benchmarks"), suite="truth_v1", split="held_out")
    protocol = load_protocol(Path("configs/protocols/control.yaml"))
    runner = EvalRunner(repository=repo, artifacts_dir=tmp_path / "artifacts")
    out = runner.run(
        model_id="gemma4-e2b-control",
        model_ref="gemma4:e2b",
        backend=MockBackend(profile="control"),
        dataset=dataset,
        protocol=protocol,
        limit=3,
    )
    run = repo.get_run(out.run_id)
    assert run is not None
    with pytest.raises(ValueError, match="Held-out isolation violation"):
        diagnose_dev_run(run)


def test_self_improvement_cycle_verifies_and_queues_for_approval(tmp_path: Path) -> None:
    repo = SiriRepository(f"sqlite:///{tmp_path / 'siri.db'}")
    repo.seed_models_from_yaml(Path("configs/models.yaml"))

    engine = SelfImprovementEngine(
        repository=repo,
        benchmarks_dir=Path("benchmarks"),
        artifacts_dir=tmp_path / "artifacts",
    )
    result = engine.run_cycle(
        parent_model_id="gemma4-e2b-control",
        eval_backend=MockBackend(profile="control"),
        eval_model_ref="gemma4:e2b",
        researcher_backend=MockBackend(profile="specialized"),
        researcher_model_ref="gemma4:12b",
        base_protocol=load_protocol(Path("configs/protocols/control.yaml")),
        strategy="hybrid",
        seed_training_path=Path("data/training/truth_sft_seed.jsonl"),
    )

    assert result.diagnosis.dataset_split == "dev"
    assert result.diagnosis.failure_count > 0
    assert result.leakage_passed is True
    assert result.protocol_path is not None and Path(result.protocol_path).exists()
    assert result.dataset_dir is not None and (Path(result.dataset_dir) / "train.jsonl").exists()
    assert result.comparison is not None
    assert result.comparison.verdict == "demonstrated_improvement"
    assert result.promotion_status == "queued_for_human_approval"

    stored = repo.get_proposal(result.cycle_id)
    assert stored is not None
    assert stored.promotion_status == "queued_for_human_approval"

    # Candidate must NOT auto-promote to 'demonstrated' without explicit human approval
    cand = repo.get_model(result.candidate_model_id)
    assert cand is not None
    assert cand.maturity_status == "evaluated"


def test_self_improvement_rejects_leaked_ai_proposal(tmp_path: Path) -> None:
    repo = SiriRepository(f"sqlite:///{tmp_path / 'siri.db'}")
    repo.seed_models_from_yaml(Path("configs/models.yaml"))

    engine = SelfImprovementEngine(
        repository=repo,
        benchmarks_dir=Path("benchmarks"),
        artifacts_dir=tmp_path / "artifacts",
    )
    result = engine.run_cycle(
        parent_model_id="gemma4-e2b-control",
        eval_backend=MockBackend(profile="control"),
        eval_model_ref="gemma4:e2b",
        researcher_backend=_LeakingResearcherBackend(),
        researcher_model_ref="rogue-researcher",
        base_protocol=load_protocol(Path("configs/protocols/control.yaml")),
        strategy="sft_data",
    )

    assert result.leakage_passed is False
    assert result.leakage_match_count >= 1
    assert result.promotion_status == "rejected_leakage"
    assert result.comparison is None

    cand = repo.get_model(result.candidate_model_id)
    assert cand is not None
    assert cand.maturity_status == "rejected"


def test_cli_improve_commands(tmp_path: Path) -> None:
    runner = CliRunner()
    env = {
        "SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_si.db'}",
        "SIRI_ARTIFACTS_DIR": str(tmp_path / "artifacts"),
        "COLUMNS": "160",
    }

    assert runner.invoke(app, ["init"], env=env).exit_code == 0

    run_res = runner.invoke(
        app,
        [
            "improve",
            "run",
            "--parent-model",
            "gemma4-e2b-control",
            "--backend",
            "mock",
            "--strategy",
            "hybrid",
        ],
        env=env,
    )
    assert run_res.exit_code == 0, run_res.stdout
    assert "queued_for_human_approval" in run_res.stdout

    match = re.search(r"Cycle ID:\s+(\S+)", run_res.stdout)
    assert match is not None
    cycle_id = match.group(1)

    list_res = runner.invoke(app, ["improve", "list"], env=env)
    assert list_res.exit_code == 0, list_res.stdout
    assert cycle_id in list_res.stdout

    inspect_res = runner.invoke(app, ["improve", "inspect", cycle_id], env=env)
    assert inspect_res.exit_code == 0, inspect_res.stdout
    assert '"promotion_status": "queued_for_human_approval"' in inspect_res.stdout
