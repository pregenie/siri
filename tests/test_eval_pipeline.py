"""End-to-end evaluation, paired comparison, and human approval workflow tests."""

from __future__ import annotations

import json
from pathlib import Path

from siri.eval.compare import compare_runs
from siri.eval.dataset import load_benchmark
from siri.eval.runner import EvalRunner
from siri.inference.mock import MockBackend
from siri.specialization.protocols import load_protocol
from siri.storage.repository import SiriRepository


def test_end_to_end_control_vs_specialized_pipeline(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'siri.db'}"
    artifacts_dir = tmp_path / "artifacts"
    repo = SiriRepository(db_url)
    repo.seed_models_from_yaml(Path("configs/models.yaml"))

    dataset = load_benchmark(Path("benchmarks"), suite="truth_v1", split="held_out")
    assert len(dataset.items) == 30

    control_protocol = load_protocol(Path("configs/protocols/control.yaml"))
    truth_protocol = load_protocol(Path("configs/protocols/truth_v1.yaml"))

    runner = EvalRunner(repository=repo, artifacts_dir=artifacts_dir)

    ctrl_out = runner.run(
        model_id="gemma4-e2b-control",
        model_ref="gemma4:e2b",
        backend=MockBackend(profile="control"),
        dataset=dataset,
        protocol=control_protocol,
    )
    cand_out = runner.run(
        model_id="gemma4-e2b-truth-proto",
        model_ref="gemma4:e2b",
        backend=MockBackend(profile="specialized"),
        dataset=dataset,
        protocol=truth_protocol,
    )

    assert Path(ctrl_out.manifest_path).exists()
    assert Path(cand_out.results_path).exists()
    manifest = json.loads(Path(ctrl_out.manifest_path).read_text(encoding="utf-8"))
    assert manifest["dataset"]["sha256"] == dataset.sha256

    ctrl_run = repo.get_run(ctrl_out.run_id)
    cand_run = repo.get_run(cand_out.run_id)
    assert ctrl_run is not None
    assert cand_run is not None

    comparison = compare_runs(ctrl_run, cand_run)
    assert comparison.verdict == "demonstrated_improvement"
    assert comparison.accuracy_delta > 0.0
    assert comparison.brier_delta < 0.0
    assert comparison.regressed_domains == []
    assert comparison.improved_items > 0
    assert comparison.regressed_items == 0

    # Candidate starts evaluated; human approval promotes it to demonstrated
    cand_model = repo.get_model("gemma4-e2b-truth-proto")
    assert cand_model is not None
    assert cand_model.maturity_status == "evaluated"

    repo.record_approval(
        model_id="gemma4-e2b-truth-proto",
        control_run_id=ctrl_out.run_id,
        candidate_run_id=cand_out.run_id,
        decision="approved",
        reviewer="test-reviewer",
        rationale="Verified gains across domains with zero regressions.",
        comparison_summary=comparison.model_dump(),
    )
    promoted = repo.get_model("gemma4-e2b-truth-proto")
    assert promoted is not None
    assert promoted.maturity_status == "demonstrated"
