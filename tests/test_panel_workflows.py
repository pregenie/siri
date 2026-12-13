"""Single-host regression coverage for the field qualification paths."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.eval.chronology import Window, replay, splits
from siri.eval.episode_csv import run_episode_csv
from siri.observations.calibration import CalibrationEvidence, ReferencePair, fit_calibration
from siri.observations.claims import ReferenceVersion, Target
from siri.observations.panel import (
    Channel,
    EpisodeManifest,
    SensorManifest,
    SensorTrial,
    freeze_panel,
)
from siri.observations.streams import SignalBlock
from siri.release.temporal import MANDATORY_TEMPORAL_CASE_IDS, TemporalCandidateReport, assess
from siri.research.matched_search import compare_search

T = datetime(2026, 1, 1, tzinfo=UTC)
HEADER = "episode_id,group_id,segment_id,label,supported,flow\n"


def at(seconds: int) -> datetime:
    return T + timedelta(seconds=seconds)


def source(tmp_path: Path) -> tuple[Path, Path, Path]:
    train = tmp_path / "train.csv"
    train.write_text(
        HEADER + "".join(f"e{i},g{i // 2},s,{i % 2},1,{10 * (i % 2)}\n" for i in range(8))
    )
    hold = tmp_path / "test.csv"
    hold.write_text(HEADER + "x,rig1,s,0,1,1\ny,rig2,s,1,1,9\n")
    manifest = tmp_path / "channels.json"
    manifest.write_text('["flow"]')
    return train, hold, manifest


def example(key: str = "x") -> EpisodeManifest:
    b = SignalBlock(
        record_id=key,
        stream_id="flow",
        sequence=1,
        emitter_id="FS1",
        owner_id="lab",
        sample_start=at(100),
        sample_end=at(101),
        available_at=at(102),
        sample_rate_hz=1,
        unit="L/min",
        origin_root_ids=["root1"],
        values=[[10.0]],
    )
    return EpisodeManifest(
        target=Target(
            target_id=key,
            subject="pump",
            quantity="volume",
            target_start=at(100),
            target_end=at(101),
            canonical_unit="L",
            site_id="lab1",
            threshold_value=1.0,
        ),
        session="h1",
        start=at(100),
        end=at(101),
        cutoff=at(103),
        blocks=(b,),
        incumbent_probability=0.5,
    )


def plan() -> SensorManifest:
    c = Channel(
        name="flow", unit="L/min", owner="lab", instrument="FS1", hz=1, max_clock_error_s=0.01
    )
    return SensorManifest(
        system="pump",
        instance="pump",
        site="lab1",
        authorization="local",
        channels=(c,),
        groups={"x": "rig1", "y": "rig2", "z": "rig3"},
        missing="quarantine",
    )


def test_cli_journal_correction_restart_and_quarantine(tmp_path: Path) -> None:
    runner = CliRunner()
    train, _, _ = source(tmp_path)
    journal = tmp_path / "records.jsonl"
    doc = tmp_path / "input.json"
    doc.write_text(plan().model_dump_json())

    def run(*args: str) -> str:
        result = runner.invoke(app, ["observe", *args])
        assert result.exit_code == 0, (result.output, result.exception)
        return result.stdout

    run("panel-freeze", str(train), str(doc), str(journal))
    doc.write_text(example().model_dump_json())
    first = run("panel-commit", str(journal), str(doc))
    assert json.loads(first)["probability"] > 0.75
    assert run("panel-commit", str(journal), str(doc)) == first
    trial = SensorTrial(journal)
    trial.commit(example("y").model_copy(update={"blocks": ()}))
    assert trial.report().quarantined == 1
    r = ReferenceVersion(
        reference_version_id="ref1",
        target_id="x",
        instrument_id="scale",
        contributor_id="other",
        origin_root_id="ref",
        measured_at=at(101),
        revealed_at=datetime.now(UTC),
        measured_value=0.0,
        uncertainty=0.02,
        unit="L",
    )
    with pytest.raises(ValueError):
        trial.reveal(r.model_copy(update={"origin_root_id": "root1"}))
    with pytest.raises(ValueError):
        trial.reveal(r.model_copy(update={"measured_at": at(102)}))
    doc.write_text(r.model_dump_json())
    a = json.loads(run("panel-reveal", str(journal), str(doc)))
    assert a["failures"] == a["false_alarms"] == 1 and a["enrolled"] == 3
    assert a["assessment"]["decision"] != "promote"
    corrected = r.model_copy(
        update={
            "reference_version_id": "ref2",
            "supersedes_reference_id": "ref1",
            "correction_reason": "corrected readout",
            "revealed_at": datetime.now(UTC),
            "measured_value": 2.0,
        }
    )
    assert trial.reveal(corrected).failures == 0
    b = json.loads(run("panel-report", str(journal)))
    assert b["failures"] == 0 and b["resolved"] == 1 and b["paired"] == 1
    with pytest.raises(ValueError):
        SensorTrial(journal).commit(example().model_copy(update={"session": "conflict"}))
    with pytest.raises(ValueError):
        freeze_panel(train, plan().model_copy(update={"threshold": 0.9}), journal)


def test_independent_gain_and_clock_preserve_raw(tmp_path: Path) -> None:
    e = CalibrationEvidence(
        channel="flow",
        unit="L/min",
        instrument="FS1",
        source_root="root1",
        reference_root="ref",
        reference_instrument="cal",
        reference_certificate="cert",
        known_state="bench",
        verified_healthy=True,
        verified_by="other",
        issued_at=at(50),
        expires_at=at(200),
        time_tolerance_s=0.001,
        value_tolerance=0.001,
        pairs=tuple(
            ReferencePair(
                observed_at=at(i), reference_at=at(i + 1), reading=0.99 * i + 0.1, reference=i
            )
            for i in (0, 10, 20)
        ),
    )
    v = fit_calibration(e)
    raw = (
        example()
        .blocks[0]
        .model_copy(update={"sample_start": at(99), "sample_end": at(100), "values": [[5.05]]})
    )
    corrected = v.apply(raw, state="bench", known_fault_free_reference=True)
    assert corrected.sample_start == at(100) and corrected.values[0][0] == pytest.approx(5)
    assert raw.values == [[5.05]] and raw.sample_start == at(99)
    assert v.gain == pytest.approx(0.99)
    with pytest.raises(ValueError):
        v.apply(raw, state="bench", known_fault_free_reference=False)
    with pytest.raises(ValueError):
        fit_calibration(e.model_copy(update={"reference_root": "root1"}))
    with pytest.raises(ValueError):
        fit_calibration(e.model_copy(update={"verified_healthy": False}))
    config = plan()
    c = config.channels[0].model_copy(update={"calibration": v})
    journal = tmp_path / "ledger"
    freeze_panel(source(tmp_path)[0], config.model_copy(update={"channels": (c,)}), journal)
    d = SensorTrial(journal).commit(
        example().model_copy(
            update={
                "operating_state": "bench",
                "verified_calibration_context": True,
                "blocks": (raw,),
            }
        )
    )
    assert d.probability == pytest.approx(0.5)
    assert d.episode.blocks[0] == raw


def test_support_is_distinct_from_final_evaluation() -> None:
    r = TemporalCandidateReport(
        candidate_id="test",
        incumbent_id="control",
        passed_case_ids=list(MANDATORY_TEMPORAL_CASE_IDS),
        dev_gain=0.1,
        prospective_gain=0.1,
        gain_lower_bound=0.01,
        independent_group_count=3,
        candidate_coverage_rate=1,
        independent_reproducer_id="other",
        reproduction_matched=True,
        training_groups=2,
    )
    assert assess(r).decision == "inconclusive"
    rr = r.model_copy(
        update={
            "training_groups": 3,
            "training_group_ids": ("a", "b", "c"),
            "evaluation_group_ids": ("d", "e", "f"),
            "evaluation_cohort_sha256": "new",
            "all_sensor": True,
        }
    )
    assert assess(rr).decision == "promote"
    assert assess(rr.model_copy(update={"observation_only": True})).decision != "promote"
    assert (
        assess(rr.model_copy(update={"evaluation_group_ids": ("a", "e", "f")})).decision
        != "promote"
    )


def test_quarantine_keeps_denominator_and_rejects_schema_changes(tmp_path: Path) -> None:
    train, hold, m = source(tmp_path)
    hold.write_text(hold.read_text() + "z,rig3,s,0,1,\n")
    with pytest.raises(ValueError):
        run_episode_csv(train, hold, tmp_path / "strict", m)
    result = run_episode_csv(train, hold, tmp_path / "quarantined", m, quarantine=True)
    assert result["coverage"] == pytest.approx(2 / 3)
    assert result["quarantined"] == ["z"] and result["evaluation_episodes"] == 3
    hold.write_text(hold.read_text().replace("flow", "renamed"))
    with pytest.raises(ValueError):
        run_episode_csv(train, hold, tmp_path / "invalid", m, quarantine=True)


def test_forward_gap_and_label_availability(tmp_path: Path) -> None:
    train, _, m = source(tmp_path)
    windows = [
        Window(
            episode_id=f"e{i}",
            group_id=f"g{i // 2}",
            start=at(i * 10),
            cutoff=at(i * 10 + 1),
            target_end=at(i * 10 + 2),
            label_available=at(i * 10 + 4),
        )
        for i in range(8)
    ]
    windows[3] = windows[3].model_copy(update={"label_available": at(59)})
    f = splits(windows, mode="forecast", gap=timedelta(seconds=1))
    assert f[-1] == ([0, 1, 4, 5], [6, 7])
    assert len(splits(windows, mode="exchangeable")) == 4
    w = tmp_path / "windows.json"
    w.write_text(json.dumps([a.model_dump(mode="json") for a in reversed(windows)]))
    assert replay(train, w, m, timedelta(seconds=1))["scored"] == 6


def test_matched_budget_with_failed_search_and_spent_guard(tmp_path: Path) -> None:
    train, hold, m = source(tmp_path)
    # Only one group has positives, so its inner fold must fail on both arms.
    train.write_text(HEADER + "e1,a,s,0,1,0\ne2,b,s,0,1,0\ne3,c,s,1,1,10\n")
    archive = tmp_path / "trials"
    compare_search(train, hold, m, archive, budget=3)
    result = json.loads(next(archive.glob("*/report.json")).read_text())
    for arm in result["arms"].values():
        assert arm["used_baseline"] and arm["search_fit_credits"] == 9
        assert len(arm["attempts"]) == 3 and arm["verification_credits"] == 1
        assert all("failure" in a for a in arm["attempts"])
    with pytest.raises(FileExistsError):
        compare_search(train, hold, m, archive, budget=4)
