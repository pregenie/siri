"""Local protocol fixtures. All identities and trial data here are synthetic."""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.inference.mock import MockBackend
from siri.node.rehearsal import paired_client
from siri.node.server import create_node_app
from siri.pool.wan_pilot import run_remote_wan_pilot
from siri.release.bundle import (
    BundleIntegrityViolation,
    attach_signed_candidate,
    attach_signed_evaluation,
    attach_signed_test_contract,
    compute_artifact_tree_sha256,
    create_signed_proposal_bundle,
    load_release_bundle,
    verify_signed_release_bundle,
)
from siri.release.cross_suite import (
    LEGACY_PANEL,
    evaluate_panel,
    freeze,
    validate_panel,
    validate_report,
)
from siri.release.reproduce import reproduce_and_cosign_bundle
from siri.release.schema import FrozenCandidate
from siri.release.state_machine import ReleaseController
from siri.specialization.protocols import load_protocol

BENCH = Path("benchmarks")


@pytest.mark.usefixtures("signed_scenario")
def test_v3_panel_signed_local_peer_replay_and_rollback(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "adapter.json").write_text('{"purpose":"fixture"}')
    artifact = compute_artifact_tree_sha256(tree)
    contract = freeze(BENCH, "fixture-control")
    from siri.observations.streams import canonical_digest
    from siri.release.cross_suite import archived_manifest

    assert canonical_digest(archived_manifest(BENCH)) == LEGACY_PANEL
    assert contract.protected_dataset_sha256 != LEGACY_PANEL
    candidate = FrozenCandidate(
        candidate_version="fixture-candidate",
        artifact_sha256=artifact.tree_sha256,
        runtime_spec="mock",
    )
    bundle = create_signed_proposal_bundle(
        release_id="test-panel",
        baseline_version="fixture-control",
        proposer_keypair=Ed25519KeyPair(key_id="proposer"),
        summary="fixture",
        predicted_benefit="gain",
    )
    bundle = attach_signed_test_contract(
        bundle, test_author_keypair=Ed25519KeyPair(key_id="author"), contract=contract
    )
    bundle = attach_signed_candidate(
        bundle,
        implementer_keypair=Ed25519KeyPair(key_id="impl"),
        candidate=candidate,
        artifact_manifest=artifact,
    )
    ev, comparison = evaluate_panel(
        contract=contract,
        candidate=candidate,
        benchmarks=BENCH,
        control=MockBackend(profile="control"),
        baseline=contract.baseline_version,
        adapter=MockBackend(profile="specialized"),
        adapter_ref="fixture-candidate",
        reporter="evaluator",
        role="verifier",
    )
    assert ev.passed_all_criteria and comparison.total_held_out_items == 156
    assert validate_report(contract, ev)
    assert not validate_report(contract, ev.model_copy(update={"brier_delta": -0.278}))
    assert not validate_report(
        contract, ev.model_copy(update={"suite_results": ev.suite_results[:3]})
    )
    bundle = attach_signed_evaluation(
        bundle, verifier_keypair=Ed25519KeyPair(key_id="evaluator"), report=ev
    )
    ctrl = ReleaseController(f"sqlite:///{tmp_path / 'repro.db'}")
    node = create_node_app(database_url=f"sqlite:///{tmp_path / 'node.db'}", artifact_roots=[tree])
    out = tmp_path / "completed.json"
    with paired_client(node) as client:
        result = reproduce_and_cosign_bundle(
            bundle=bundle,
            reproducer_keypair=Ed25519KeyPair(key_id="reproducer"),
            benchmarks_dir=BENCH,
            suite="claim_verification_v1",
            control_protocol=load_protocol(Path("configs/protocols/claim_control.yaml")),
            base_backend=MockBackend(profile="control"),
            base_model_ref=contract.baseline_version,
            adapter_backend_factory=lambda p: (
                MockBackend(profile="specialized"),
                "fixture-candidate",
            ),
            out_bundle_path=out,
            peer_urls=["http://testserver"],
            peer_client_factory=lambda url: client,
            controller=ctrl,
            auto_evolve=True,
        )
    assert result.import_result and result.import_result.auto_evolved
    assert result.import_result.accepted_baseline_version == "fixture-candidate"
    assert result.import_result.replay.consistent
    assert verify_signed_release_bundle(load_release_bundle(out)).valid
    assert ctrl.rollback(reviewer_id="test", rationale="drill").current_version == "fixture-control"


def test_protocol_and_content_hashes_checked_before_scoring(tmp_path: Path) -> None:
    contract = freeze(BENCH, "control")
    protocols = tmp_path / "protocols"
    shutil.copytree("configs/protocols", protocols)
    with pytest.raises(BundleIntegrityViolation):
        validate_panel(contract, BENCH, "other", 42, protocols)
    with pytest.raises(BundleIntegrityViolation):
        validate_panel(contract, BENCH, "control", 43, protocols)
    with (protocols / "control.yaml").open("a") as fh:
        fh.write("\n# changed\n")
    with pytest.raises(BundleIntegrityViolation):
        validate_panel(contract, BENCH, "control", 42, protocols)
    for suite in contract.mandatory_test_ids:
        dest = tmp_path / suite
        dest.mkdir()
        for name in ("manifest.json", "held_out.jsonl"):
            shutil.copyfile(BENCH / suite / name, dest / name)
    with (tmp_path / "trust_v1/held_out.jsonl").open("a") as fh:
        fh.write("\n")
    with pytest.raises(BundleIntegrityViolation):
        validate_panel(contract, tmp_path, "control", 42)


def test_no_apportioned_energy() -> None:
    with pytest.raises(ValueError, match="aggregate"):
        run_remote_wan_pilot(
            coordinator_url="http://localhost", stage_labels=["a", "b"], energy_wh_override=10.0
        )
    with pytest.raises(ValueError, match="one finite"):
        run_remote_wan_pilot(
            coordinator_url="http://localhost", stage_labels=["a", "b"], stage_energy_wh={"a": 2.0}
        )


def test_pump_timestamps_and_calibration_are_observed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "trial.db"
    env = {"SIRI_DATABASE_URL": f"sqlite:///{db}"}
    cli = CliRunner()
    args = [
        "observe",
        "commit-pump-prediction",
        "--trial-id",
        "dry",
        "--meets-threshold",
        "--sensor-db",
        "69",
        "--sensor-kpa",
        "42",
        "--confidence",
        ".8",
    ]
    assert cli.invoke(app, [*args, "--field"], env=env).exit_code != 0
    before = datetime.now(UTC)
    assert cli.invoke(app, args, env=env).exit_code == 0
    after = datetime.now(UTC)
    with sqlite3.connect(db) as conn:
        ts, obs = conn.execute(
            "select committed_at,observations_json from physical_trials"
        ).fetchone()
        assert before <= datetime.fromisoformat(ts).replace(tzinfo=UTC) <= after
        assert all(o["calibration_status"] == "unknown" for o in json.loads(obs))
    args[3] = "field"
    earlier = before - timedelta(seconds=1)
    assert (
        cli.invoke(
            app,
            [
                *args,
                "--field",
                "--sampled-at",
                earlier.isoformat(),
                "--available-at",
                earlier.isoformat(),
                "--sensor-contributor",
                "lab",
                "--mic-certificate",
                "mic",
                "--gauge-certificate",
                "gauge",
            ],
            env=env,
        ).exit_code
        == 0
    )
    reveal = [
        "observe",
        "reveal-pump-outcome",
        "--trial-id",
        "field",
        "--measured-litres",
        "1.15",
        "--measurer-id",
        "other",
        "--uncertainty-litres",
        "0.02",
        "--reference-certificate",
        "ref",
    ]
    assert cli.invoke(app, reveal, env=env).exit_code != 0
    assert (
        cli.invoke(
            app,
            [
                *reveal,
                "--collection-started-at",
                before.isoformat(),
                "--measured-at",
                (before + timedelta(seconds=30)).isoformat(),
            ],
            env=env,
        ).exit_code
        != 0
    )

    # A controlled clock exercises the success path without recording real observations.
    from unittest.mock import Mock

    clock = Mock(wraps=datetime)
    start = datetime.now(UTC)
    clock.now.return_value = start + timedelta(seconds=35)
    monkeypatch.setattr("siri.cli.datetime", clock)
    res = cli.invoke(
        app,
        [
            *reveal,
            "--collection-started-at",
            start.isoformat(),
            "--measured-at",
            (start + timedelta(seconds=30)).isoformat(),
        ],
        env=env,
    )
    assert res.exit_code == 0, (res.output, res.exception)
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "select audit_json from physical_trials where trial_id='field'"
        ).fetchone()
    saved = json.loads(row[0])
    assert saved["field_capture"] and saved["outcome"]["calibration_certificate"] == "ref"
