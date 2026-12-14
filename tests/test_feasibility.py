"""Exercise the pre-spend decision at the CLI, scheduler, experiment and trainer boundaries."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from siri.cli import app
from siri.eval import challenges
from siri.eval.limits import panel_study, verdict
from siri.feasibility import Outcome, Review, Study, assess
from siri.inference.base import GenerationRequest
from siri.inference.mock import MockBackend
from siri.research.daemon import AutonomousResearchDaemon
from siri.research.schema import ProblemProposal, ResourcePoolLedger
from siri.self_improve import experiment
from siri.specialization import trainer
from siri.specialization.rlvr_dpo import DpoTrainConfig, run_mlx_dpo_lora

EXAMPLE = Path("configs/research/limits_example.json")


def pilot() -> Study:
    return Study(
        task="summary",
        baseline="base",
        mode="finite",
        conditions="Specified facts and audience",
        minimum_gain=0.5,
        hypothesis="Supervision improves completeness",
        diagnostic="Confirmed the missing fact was retrieved",
        alternative_method="Direct document delivery",
        reopen_when="New independent cases",
        cases=(
            Outcome(
                case_id="1",
                observation="x",
                acceptable=("short", "long"),
                produced="short",
                alternative="short",
                group="news",
            ),
            Outcome(
                case_id="2",
                observation="y",
                acceptable=("accurate",),
                produced="misleading",
                alternative="incomplete",
                cause="production",
                group="news",
            ),
        ),
    )


def test_joint_limit_and_cli() -> None:
    r = CliRunner().invoke(app, ["research", "limits", "--study", str(EXAMPLE)])
    assert r.exit_code == 0, r.output
    report = Review.model_validate_json(r.stdout)
    assert report.action == "close_route"
    assert report.proven_minimum == report.failure_rate == 0.5
    assert report.maximum_gain == 0
    assert report.cause_counts == {"expectation": 1, "observation": 1}
    assert "on-time table" not in r.stdout
    sample = Study.model_validate_json(EXAMPLE.read_bytes()).model_copy(update={"mode": "sample"})
    assert assess(sample).proven_minimum is None
    assert assess(sample).action == "change_conditions"


def test_binary_estimates_never_become_hard_limits() -> None:
    s = Study(
        task="delivery",
        baseline="predict yes",
        conditions="fixed iid sample",
        mode="iid_binary",
        minimum_gain=0.03,
        reopen_when="Next independent cohort",
        cases=tuple(
            Outcome(
                case_id=str(i),
                observation="x",
                produced="yes",
                acceptable=("yes" if i < 80 else "no",),
            )
            for i in range(100)
        ),
    )
    review = assess(s)
    assert review.proven_minimum is None and review.action == "suspend"
    assert review.estimated_minimum_95 is not None
    a, b = review.estimated_minimum_95
    assert 0 < a < 0.20 < b < 0.5
    assert review.estimated_gain_95 == (0, 0)
    with pytest.raises(ValidationError, match="IID"):
        Study.model_validate({**pilot().model_dump(), "mode": "iid_binary"})


def test_incompatible_and_repeated_observations() -> None:
    s = pilot()
    a, b = s.cases
    for invalid in [(a, a), (a, b.model_copy(update={"observation": "x"}))]:
        with pytest.raises(ValidationError):
            Study.model_validate({**s.model_dump(), "cases": invalid})
    assert (
        assess(s).evidence_sha256 == assess(s.model_copy(update={"cases": (b, a)})).evidence_sha256
    )
    with pytest.raises(ValidationError):
        Study.model_validate({**s.model_dump(), "proven_minimum": 0.9})


def test_protected_results_count_once_and_preserve_denominator() -> None:
    s = pilot()
    first, second = s.cases
    failed = second.model_copy(
        update={"produced": None, "protected_breaches": ("fabrication", "late")}
    )
    report = assess(s.model_copy(update={"cases": (first, failed)}))
    assert report.failures == report.protected_failures == report.missing == 1
    assert report.group_failures == {"news": 1}
    pending = first.model_copy(update={"acceptable": None})
    report = assess(s.model_copy(update={"cases": (pending, failed)}))
    assert report.pending == 1 and report.total == 2 and report.action == "suspend"
    assert report.maximum_gain is None and report.proven_minimum is None


def test_alternative_and_regression() -> None:
    s = pilot()
    first, second = s.cases
    assert assess(s).action == "pilot"
    assert assess(s.model_copy(update={"diagnostic": None})).action == "diagnose"
    alt = s.model_copy(
        update={
            "alternative_method": "renderer",
            "cases": (
                first.model_copy(update={"alternative": "long"}),
                second.model_copy(update={"alternative": "accurate"}),
            ),
        }
    )
    report = assess(alt)
    assert report.action == "verify_alternative" and report.demonstrated_gain == 0.5
    other = alt.cases[1].model_copy(update={"alternative_breaches": ("fabricated",)})
    blocked = assess(alt.model_copy(update={"cases": (alt.cases[0], other)}))
    assert blocked.action == "diagnose" and blocked.alternative_regressions == 1


def test_research_gate_restart_and_reopening(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/allocator.db"
    proposal = ProblemProposal(
        problem_id="writing",
        title="Reports",
        objective="Write a report",
        pillars=["Truth"],
        priority_tier="3_marginal_benefit",
        intervention_type="weights",
        estimated_next_increment_hours=1,
        abs_gain_if_transfers=1,
        current_level=2,
        study=Study.model_validate_json(EXAMPLE.read_bytes()),
    )
    runner = Mock(return_value=(0.5, -0.01, True))

    def create() -> AutonomousResearchDaemon:
        return AutonomousResearchDaemon(
            database_url=url,
            proposal_provider=lambda: [proposal],
            ledger_provider=lambda: [
                ResourcePoolLedger(pool_kind="cpu_hours", total_device_hours=3)
            ],
            experiment_runner=runner,
        )

    daemon = create()
    assert daemon.run_tick().decisions_allocated == 0
    assert create().run_tick().decisions_allocated == 0
    runner.assert_not_called()
    stored = daemon.allocator.list_decisions()
    assert len(stored) == 1 and stored[0].verdict == "stop_limit"
    assert stored[0].actual_spend_hours == stored[0].resource_ceilings.max_device_hours == 0
    proposal.study = pilot()
    assert create().run_tick().decisions_allocated == 1
    decision = runner.call_args.args[0]
    assert decision.intervention_type == "weights"
    assert decision.forecast_gain == 0.5
    assert create().run_tick().decisions_allocated == 0
    assert runner.call_count == 1
    proposal.study = None
    assert create().run_tick().decisions_allocated == 1
    diagnostic = runner.call_args.args[0]
    assert diagnostic.intervention_type == "diagnostic_probe"
    assert diagnostic.resource_ceilings.max_device_hours <= 0.1
    assert create().run_tick().decisions_allocated == 0


def test_evidence_diagnostic_does_not_train_or_open_qualification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "model"
    base.mkdir()
    (base / "config.json").write_text("{}")
    (base / "model.safetensors").write_bytes(b"fixture")
    backend = MockBackend(responder=lambda req: "C")
    monkeypatch.setattr(experiment, "MLXBackend", lambda: backend)
    train = Mock()
    monkeypatch.setattr(experiment, "run_training", train)
    result = experiment.experiment(base, tmp_path / "trial", 4, 42, Path("benchmarks"))
    assert result["status"] == "verify_alternative"
    report = Review.model_validate(result["feasibility"])
    assert report.total == 24 and report.alternative_failures == 0 and report.failures == 24
    train.assert_not_called()
    assert not (tmp_path / "trial" / "data").exists()
    with pytest.raises(ValueError, match="development"):
        panel_study(challenges.run_panel(backend, "base", "qualification", 42), "base")


def test_model_only_format_probe() -> None:
    def answer(req: GenerationRequest) -> str:
        _, claim, record = req.user_prompt.splitlines()
        return json.dumps({"answer": verdict(claim, record)})

    panel = challenges.run_panel(MockBackend(responder=lambda req: "C"), "base", "dev", 4)
    report = assess(panel_study(panel, "base", model_only=MockBackend(responder=answer)))
    assert report.action == "verify_alternative" and report.demonstrated_gain == 1


@pytest.mark.parametrize("backend", ["mlx_lora", "peft_qlora"])
def test_training_requires_matched_evidence(
    backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    train = tmp_path / "train.jsonl"
    train.write_text('{"prompt":"example"}\n')
    cfg = trainer.TrainingConfig.model_validate(
        dict(
            name="summary",
            trainer=backend,
            base_model_id="b",
            target_model_id="m",
            base_model_ref="base",
            dataset_dir=tmp_path,
            output_dir=tmp_path / "out",
        )
    )
    digest = trainer.run_training(cfg).recipe_sha256
    monkeypatch.setattr(trainer, "_missing_modules", lambda mods: [])
    monkeypatch.setattr(trainer, "get_git_provenance", lambda: {})
    monkeypatch.setattr(trainer, "collect_hardware_profile", lambda: {})
    launch = Mock()
    monkeypatch.setattr("siri.specialization.trainer.subprocess.run", launch)
    with pytest.raises(RuntimeError, match="development"):
        trainer.run_training(cfg, execute=True)
    s = pilot().model_copy(update={"recipe_sha256": digest})
    with pytest.raises(RuntimeError, match="diagnose"):
        trainer.run_training(cfg, execute=True, study=s.model_copy(update={"diagnostic": None}))
    train.write_text('{"prompt":"changed"}\n')
    with pytest.raises(RuntimeError, match="recipe"):
        trainer.run_training(cfg, execute=True, study=s)
    launch.assert_not_called()
    train.write_text('{"prompt":"example"}\n')
    result = trainer.run_training(cfg, execute=True, study=s)
    launch.assert_called_once()
    assert (
        json.loads(Path(result.adapter_manifest_path).read_text())["feasibility"]["action"]
        == "pilot"
    )


def test_preference_training_checked_before_mlx(tmp_path: Path) -> None:
    path = tmp_path / "pairs.jsonl"
    path.write_text(
        json.dumps(
            dict(
                pair_id="a",
                item_id="i",
                suite="s",
                system_prompt="p",
                user_prompt="u",
                chosen="yes",
                rejected="no",
                chosen_reward=1,
                rejected_reward=0,
                reward_margin=1,
            )
        )
    )
    cfg = DpoTrainConfig(base_model_ref="base", pairs_path=path, output_dir=tmp_path / "out")
    digest = run_mlx_dpo_lora(cfg).recipe_sha256
    with pytest.raises(RuntimeError, match="deferred"):
        run_mlx_dpo_lora(cfg, execute=True)
    with pytest.raises(RuntimeError, match="task"):
        run_mlx_dpo_lora(
            cfg, execute=True, study=pilot().model_copy(update={"recipe_sha256": digest})
        )


def test_limit_does_not_close_a_protected_failure() -> None:
    study = Study.model_validate_json(EXAMPLE.read_bytes())
    cases = list(study.cases)
    cases[1] = cases[1].model_copy(update={"protected_breaches": ("unsupported approval",)})
    review = assess(study.model_copy(update={"cases": tuple(cases)}))
    assert review.maximum_gain == 0
    assert review.action == "change_conditions"


def test_failed_json_diagnostic_cannot_justify_a_weight_change() -> None:
    bad = MockBackend(responder=lambda req: "A")
    panel = challenges.run_panel(bad, "base", "dev", 5)
    study = panel_study(panel, "base", model_only=bad)
    assert assess(study).action == "change_conditions"


def test_truth_progress_is_worth_verifying_even_below_the_goal(tmp_path: Path) -> None:
    s = Study.model_validate_json(Path("configs/research/truth_progress.json").read_bytes())
    report = assess(s)
    assert report.current_success_rate == 0.70
    assert report.target_success_rate == 0.95
    assert report.success_ceiling == report.best_demonstrated_success_rate == 0.85
    assert report.maximum_gain == report.demonstrated_gain == report.checkpoint_gain == 0.15
    assert report.remaining_target_gap == 0.10
    assert report.action == "verify_alternative"
    proposal = ProblemProposal(
        problem_id="truth-progress",
        title="Truth",
        objective="Reduce errors",
        pillars=["Truth"],
        priority_tier="3_marginal_benefit",
        intervention_type="weights",
        estimated_next_increment_hours=1,
        abs_gain_if_transfers=0.25,
        study=s,
    )
    runner = Mock(return_value=None)
    daemon = AutonomousResearchDaemon(
        database_url=f"sqlite:///{tmp_path}/progress.db",
        proposal_provider=lambda: [proposal],
        ledger_provider=lambda: [ResourcePoolLedger(pool_kind="cpu_hours", total_device_hours=4)],
        experiment_runner=runner,
    )
    assert daemon.run_tick().decisions_allocated == 1
    verification = runner.call_args.args[0]
    assert verification.intervention_type == "diagnostic_probe"
    assert verification.forecast_gain == 0.15

    # With no successful alternative yet, the same remaining opportunity merits a trial.
    uncorrected = tuple(c.model_copy(update={"alternative": c.produced}) for c in s.cases)
    proposal.study = s.model_copy(update={"cases": uncorrected})
    assert daemon.run_tick().decisions_allocated == 1
    pilot_decision = runner.call_args.args[0]
    assert pilot_decision.intervention_type == "weights"
    assert pilot_decision.feasibility.action == "pilot"
    assert pilot_decision.feasibility.minimum_gain == 0.25
    assert pilot_decision.feasibility.checkpoint_gain == pilot_decision.forecast_gain == 0.15
    assert pilot_decision.feasibility.best_demonstrated_success_rate == 0.70

    # At 85% there is no more room under these conditions. Keep the unmet goal.
    improved = tuple(c.model_copy(update={"produced": c.alternative}) for c in s.cases)
    r = assess(s.model_copy(update={"cases": improved}))
    assert r.action == "close_route" and r.maximum_gain == 0
    assert r.remaining_target_gap == 0.10 and r.target_success_rate == 0.95


def test_partial_progress_on_a_sample_never_claims_a_ceiling() -> None:
    s = Study.model_validate_json(Path("configs/research/truth_progress.json").read_bytes())
    r = assess(s.model_copy(update={"mode": "sample"}))
    assert r.action == "verify_alternative" and r.checkpoint_gain == 0.15
    assert r.success_ceiling is None and r.maximum_gain is None
    assert r.remaining_target_gap == 0.10
