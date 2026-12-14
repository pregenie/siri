"""Independent failures injected through the public generation and release paths."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from siri.eval import challenges as ch
from siri.inference.base import GenerationRequest
from siri.inference.mock import MockBackend
from siri.release.cross_suite import evaluate_panel, freeze, validate_report
from siri.release.schema import FrozenCandidate
from siri.research.daemon import AutonomousResearchDaemon
from siri.research.network_impact import compute_stratified_network_impact
from siri.research.schema import SubgroupOutcome
from siri.research.specialists import (
    Commitment,
    forecast_comparison,
    magnitude,
    reliability_comparison,
    sensor_comparison,
)
from siri.self_improve.lessons import diagnose, lessons
from siri.self_improve.loop import SelfImprovementEngine
from siri.specialization.groups import partitions
from siri.specialization.protocols import load_protocol
from siri.storage.repository import SiriRepository


def test_position_bias_and_blanket_rejection_are_different_failures() -> None:
    positional = ch.run_panel(MockBackend(responder=lambda req: "C"), "biased", "dev", 123)
    blind = positional.scores()["short_history"]
    assert (blind.insensitive, blind.order_changes, blind.complete) == (6, 3, 0)
    assert "false_support" in diagnose(positional)["sensor_rotation"]

    def abstain(req: GenerationRequest) -> str:
        return next(s[0] for s in req.user_prompt.splitlines() if s.endswith(". unresolved"))

    refusal = ch.run_panel(MockBackend(responder=abstain), "refuse", "dev", 123)
    s = refusal.scores()["short_history"]
    assert (s.false_support, s.valid_support, s.withheld_correctly) == (0, 0, 6)
    assert ch.issues(positional, refusal)
    with pytest.raises(ValueError):
        ch.score(["unresolved"] * 17)
    assert ch.score(["invalid"] * 18).withheld_correctly == 0


def test_challenge_isolation_and_freshness() -> None:
    for seed in (0, 1, 12345678):
        probe = ch.run_panel(MockBackend(), "fixture", "qualification", seed)
        assert not ch.issues(probe, probe)
        with pytest.raises(ValueError, match="development"):
            diagnose(probe)
        with pytest.raises(ValueError, match="Unpaired"):
            ch.issues(probe, ch.run_panel(MockBackend(), "other", "confirmation", seed))
        training = list(lessons(set(ch.TOPICS), seed))
        assert len(training) == 72
        assert len({e.scenario_id for e in training}) == 24
        assert not any(
            t.claim in ex.prompt for t in ch.generate("qualification", seed) for ex in training
        )
        probe.votes.pop("device_freshness")
        with pytest.raises(ValueError):
            probe.scores()


def test_cross_suite_recomputes_every_gate() -> None:
    bench = Path("benchmarks")
    contract = freeze(bench, "control")
    assert contract.protected_dataset_sha256 != freeze(bench, "control").protected_dataset_sha256
    report, _ = evaluate_panel(
        contract=contract,
        candidate=FrozenCandidate(
            candidate_version="candidate", artifact_sha256="a" * 64, runtime_spec="mock"
        ),
        benchmarks=bench,
        control=MockBackend(),
        baseline="control",
        adapter=MockBackend(profile="specialized"),
        adapter_ref="candidate",
        reporter="test",
        role="verifier",
    )
    assert validate_report(contract, report)
    assert not validate_report(contract, report.model_copy(update={"evidence_trials": []}))
    for change in ("order", "missing", "second", "probability"):
        bad = report.model_copy(deep=True)
        if change == "probability":
            # Keep mean Brier fixed by lowering another suite. All accuracy numbers are identical.
            for i, delta in ((2, 0.001), (0, -0.001)):
                row = bad.suite_results[i]
                arm = row["candidate"]
                assert isinstance(arm, dict)
                arm["brier_score"] = round(arm["brier_score"] + delta, 4)
                row["brier_delta"] = round(float(str(row["brier_delta"])) + delta, 4)
        else:
            candidate = bad.evidence_trials[1]["candidate"]
            assert isinstance(candidate, dict)
            if change == "order":
                candidate["votes"]["missing_units"][0] = "unresolved"
            if change == "missing":
                candidate["votes"].pop("sensor_rotation")
            if change == "second":
                bad.evidence_trials[1] = bad.evidence_trials[0]
        assert not validate_report(contract, bad)


def test_transitive_group_isolation_and_source_separation(tmp_path: Path) -> None:
    rows: list[dict[str, object]] = [
        {"prompt": "ONE", "event_id": "event"},
        {"prompt": "other", "event_id": "event", "metadata": {"controller_id": "key"}},
        {"prompt": "related", "controller_id": "key"},
        {"prompt": "one!"},
        {"prompt": "separate"},
    ]
    train, valid = partitions(rows, [], 42, 0.2)
    assert {frozenset(train), frozenset(valid)} == {frozenset(range(4)), frozenset({4})}
    protected = tmp_path / "sealed.jsonl"
    protected.write_text('{"controller_id":"key","prompt":"never copied"}\n')
    with pytest.raises(ValueError, match="provenance"):
        partitions(rows, [protected], 42, 0.2)


def test_development_drives_training_and_idle_queue(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'test.db'}"
    repo = SiriRepository(url)
    repo.seed_models_from_yaml(Path("configs/models.yaml"))
    engine = SelfImprovementEngine(
        repository=repo, benchmarks_dir=Path("benchmarks"), artifacts_dir=tmp_path
    )
    normal = MockBackend()

    def fault(req: GenerationRequest) -> str:
        if req.user_prompt.startswith("Evidence rule:"):
            return "C"
        return normal.generate(req).raw_text

    result = engine.run_cycle(
        parent_model_id="gemma4-e2b-control",
        eval_backend=MockBackend(responder=fault),
        eval_model_ref="local",
        researcher_backend=MockBackend(),
        researcher_model_ref="test",
        base_protocol=load_protocol(Path("configs/protocols/control.yaml")),
        strategy="sft_data",
    )
    assert set(result.diagnosis.challenge_failures) == set(ch.TOPICS)
    assert result.evaluated_change == "none" and result.comparison is None
    assert result.promotion_status == "inconclusive_no_promotion"
    assert (Path(result.artifact_dir) / "development_regressions.jsonl").is_file()
    assert result.dataset_dir
    dataset = Path(result.dataset_dir)
    manifest = json.loads((dataset / "dataset_manifest.json").read_text())
    assert manifest["train_count"] + manifest["valid_count"] >= 72
    for file in ("train.jsonl", "valid.jsonl"):
        assert "Evidence rule: " not in (dataset / file).read_text()
    daemon = AutonomousResearchDaemon(database_url=url)
    assert daemon.status_dict()["pending_discoveries"] == 1
    assert daemon.run_tick().pending_no_capacity
    from siri.research.evidence_worker import EvidenceWorker
    from siri.research.schema import ResourcePoolLedger

    worker = EvidenceWorker(
        MockBackend(), "base", MockBackend(responder=fault), "candidate", tmp_path / "receipts"
    )
    ready = AutonomousResearchDaemon(
        database_url=url,
        experiment_runner=worker,
        ledger_provider=lambda: [ResourcePoolLedger(pool_kind="cpu_hours", total_device_hours=1)],
    )
    assert ready.run_tick().decisions_completed_or_stopped == 1
    assert ready.allocator.list_decisions(limit=1)[0].verdict == "stop_negative"
    assert ready.status_dict()["pending_discoveries"] == 0
    assert len(list((tmp_path / "receipts").glob("*.json"))) == 1
    with pytest.raises(ValueError, match="passing paired"):
        repo.record_approval(
            model_id=result.candidate_model_id,
            control_run_id=result.dev_run_id,
            candidate_run_id=result.dev_run_id,
            decision="approved",
            reviewer="fixture",
            rationale="attempt",
            comparison_summary={},
        )


def test_rotation_gaps_and_forward_only_forecast() -> None:
    rng = np.random.default_rng(77)
    x = rng.normal(size=(60, 48, 3))
    x[::2, :, 0] += 4
    y = (np.arange(60) % 2).astype(np.int64)
    result = sensor_comparison(x[:40], y[:40], x[40:], y[40:], vectors=True)
    assert result["axis"]["changed"] > 0
    assert result["magnitude"]["changed"] == 0
    x[0, 0, 1] = np.nan
    with pytest.raises(ValueError):
        magnitude(x)
    history = np.arange(6, dtype=float)[:, None]
    future = np.array([[6.0], [7.0]])
    scores = forecast_comparison(
        history, future, {"trend": lambda a, h: a[-1] + np.arange(1, h + 1)[:, None]}
    )
    assert scores["trend"] == 0 < scores["persistence"]


def test_reliability_cannot_double_count_or_learn_from_late_outcomes() -> None:
    event = Commitment("A", "c1", "p1", 1, 2, True, True, True)
    new = Commitment("B", "c2", "p2", 15, 18, True, True, True)
    short = Commitment("C", "c1", "p3", 17, 19, False, True, True)
    events = [
        event,
        new,
        short,
        event,
        replace(event, event="late", resolved=16),
        replace(event, event="denied", permitted=False),
        replace(event, event="pending", fulfilled=None),
        replace(event, event="shared", counterparty="p3"),
    ]
    groups = reliability_comparison(events, 10)
    assert groups["all"]["n"] == 2
    assert groups["new"]["beta_binomial_mean"] == 0.5
    assert groups["short"]["beta_binomial_mean"] == pytest.approx(2 / 3)
    assert groups["established"] == {"n": 0}
    with pytest.raises(ValueError, match="disputed"):
        reliability_comparison([*events, replace(event, fulfilled=False)], 10)


def test_subgroup_loss_can_hide_under_accuracy() -> None:
    s = SubgroupOutcome(
        domain="newcomer",
        hardware_class="laptop",
        locality="local",
        connection_quality="lan_high",
        total_attempted=100,
        completed_and_verified=100,
        verified_successes=94,
        within_one_minute_sla_count=100,
        baseline_success_rate=0.90,
        paired_brier=(0.0984, 0.1116),
        paired_false_support=(0.02, 0.05),
        paired_valid_support=(0.9, 0.8),
    )
    r = compute_stratified_network_impact(
        candidate_version="next", baseline_version="base", subgroups=[s]
    )
    assert r.hides_subgroup_regression and r.rollback_triggered
    assert len(r.regressed_subgroups) == 3


def test_readers_require_independence_and_do_not_hide_dissent() -> None:
    from siri.research.specialists import Passage, evidence_comparison

    good = Passage("open", "A", True, True)
    independent = replace(good, origin="B")
    conflict = Passage("closed", "C", True, True)

    def ranked(*docs: Passage) -> object:
        return evidence_comparison(
            "open",
            docs,
            k=2,
            embed=lambda texts: np.ones((len(texts), 3)),
            classify=lambda s, _: "supported" if s == "open" else "refuted",
        )["dense"]

    assert ranked(good, good) == "unresolved"
    assert ranked(good, independent) == "supported"
    assert ranked(good, independent, conflict) == "unresolved"
    assert ranked(good, replace(independent, current=False)) == "unresolved"


def test_archive_review_recalculates_old_pass_flags(tmp_path: Path) -> None:
    from siri.eval.multi_suite import aggregate_cross_model_reports, run_cross_suite_benchmark

    original = run_cross_suite_benchmark(
        model_family="fixture",
        control_backend=MockBackend(),
        control_ref="base",
        candidate_backend=MockBackend(profile="specialized"),
        candidate_ref="candidate",
    )
    assert not original.regressed_suites
    trust = next(r for r in original.comparisons if r.suite == "trust_v1")
    trust.control.brier_score = 0.0313
    trust.candidate.brier_score = 0.1653
    file = tmp_path / "cross_suite_report.json"
    file.write_text(original.model_dump_json())
    report = aggregate_cross_model_reports(cross_suite_dir=tmp_path)
    assert report.entries[0].regressed_suites == ["trust_v1"]
    assert not report.entries[0].zero_regressions_passed
    assert file.read_text() == original.model_dump_json()


def test_forecast_adapter_contracts_and_graph_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext
    from types import SimpleNamespace
    from typing import Any

    from siri.research import specialists as sp

    class Tensor:
        def __init__(self, value: object) -> None:
            self.value = np.asarray(value)

        def cpu(self) -> Tensor:
            return self

        def detach(self) -> Tensor:
            return self

        def float(self) -> Tensor:
            return self

        def numpy(self) -> object:
            return self.value

    class Pipeline:
        def predict_quantiles(self, **kw: Any) -> tuple[None, list[Tensor]]:
            assert kw["inputs"][0].shape == (2, 5) and kw["prediction_length"] == 3
            return None, [Tensor(np.zeros((2, 3)))]

    class Model:
        def parameters(self) -> Any:
            return iter([SimpleNamespace(device="cpu", dtype=float)])

        def eval(self) -> Model:
            return self

        def __call__(self, *args: Any, **kw: Any) -> Any:
            if args:
                assert len(args) == 3
                return args[0]
            assert kw["past_values"].shape == (1, 5, 2)
            return SimpleNamespace(prediction_outputs=MockResult())

        def discriminate(self, z: object, edges: np.ndarray[Any, Any]) -> Tensor:
            return Tensor(np.ones((edges.shape[1], 3)))

    class MockResult:
        def __getitem__(self, key: object) -> Tensor:
            return Tensor(np.ones((3, 2)))

    fake = SimpleNamespace(as_tensor=lambda x, **kw: x, long=int, inference_mode=nullcontext)
    monkeypatch.setattr(sp, "importlib", SimpleNamespace(import_module=lambda k: fake))
    result = sp.forecast_comparison(
        np.ones((5, 2)),
        np.zeros((3, 2)),
        {"chronos": sp.chronos_forecaster(Pipeline()), "ttm": sp.ttm_forecaster(Model())},
    )
    assert result == {"persistence": 1.0, "chronos": 0.0, "ttm": 1.0}
    pos = np.array([[0], [1]])
    neg = np.array([[1], [2]])
    held = np.array([[0], [2]])
    assert sp.signed_link_review(Model(), np.eye(3), pos, neg, held).shape == (1, 3)
    with pytest.raises(ValueError, match="leaked"):
        sp.signed_link_review(Model(), np.eye(3), pos, neg, neg)


def test_governing_directive_is_bound_to_evidence_freeze() -> None:
    import hashlib

    from siri.release.cross_suite import IMPROVEMENT_PRINCIPLE

    charter = (Path(__file__).parents[1] / "CHARTER.md").read_text()
    text = (
        charter.split("## P0 · Governing Principle for Self-Improvement")[1].strip().splitlines()[0]
    )
    assert text == IMPROVEMENT_PRINCIPLE
    spec = (freeze(Path("benchmarks"), "control").panel_manifest or {})["evidence"]
    assert isinstance(spec, dict)
    assert spec["principle_sha256"] == hashlib.sha256(text.encode()).hexdigest()
