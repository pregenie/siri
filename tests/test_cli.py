"""CLI end-to-end smoke tests using an isolated temporary SQLite database and artifacts dir."""

from __future__ import annotations

import re
from pathlib import Path

from typer.testing import CliRunner

from siri.cli import app

runner = CliRunner()


def test_cli_full_milestone1_workflow(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'cli_siri.db'}"
    artifacts = tmp_path / "artifacts"
    env = {
        "SIRI_DATABASE_URL": db_url,
        "SIRI_ARTIFACTS_DIR": str(artifacts),
        "COLUMNS": "160",
    }

    init_res = runner.invoke(app, ["init"], env=env)
    assert init_res.exit_code == 0, init_res.stdout

    models_res = runner.invoke(app, ["models", "list"], env=env)
    assert models_res.exit_code == 0
    assert "gemma4-e2b-control" in models_res.stdout

    ctrl_res = runner.invoke(
        app,
        [
            "eval",
            "run",
            "--model",
            "gemma4-e2b-control",
            "--backend",
            "mock",
            "--protocol",
            "configs/protocols/control.yaml",
            "--split",
            "held_out",
        ],
        env=env,
    )
    assert ctrl_res.exit_code == 0, ctrl_res.stdout
    ctrl_match = re.search(r"Run completed:\s+(\S+)", ctrl_res.stdout)
    assert ctrl_match is not None
    ctrl_run_id = ctrl_match.group(1)

    cand_res = runner.invoke(
        app,
        [
            "eval",
            "run",
            "--model",
            "gemma4-e2b-truth-proto",
            "--backend",
            "mock",
            "--protocol",
            "configs/protocols/truth_v1.yaml",
            "--split",
            "held_out",
            "--backend-option",
            "profile=specialized",
        ],
        env=env,
    )
    assert cand_res.exit_code == 0, cand_res.stdout
    cand_match = re.search(r"Run completed:\s+(\S+)", cand_res.stdout)
    assert cand_match is not None
    cand_run_id = cand_match.group(1)

    cmp_res = runner.invoke(app, ["eval", "compare", ctrl_run_id, cand_run_id], env=env)
    assert cmp_res.exit_code == 0, cmp_res.stdout
    assert "DEMONSTRATED_IMPROVEMENT" in cmp_res.stdout

    app_res = runner.invoke(
        app,
        [
            "approve",
            "--model",
            "gemma4-e2b-truth-proto",
            "--control-run",
            ctrl_run_id,
            "--candidate-run",
            cand_run_id,
            "--decision",
            "approved",
            "--reviewer",
            "research-lead",
            "--rationale",
            "Verified held-out gains without regressions.",
        ],
        env=env,
    )
    assert app_res.exit_code == 0, app_res.stdout
    assert "maturity_status=demonstrated" in app_res.stdout

    prep_dir = tmp_path / "prepared_ds"
    prep_res = runner.invoke(
        app,
        [
            "specialize",
            "prepare",
            "--input",
            "data/training/truth_sft_seed.jsonl",
            "--output-dir",
            str(prep_dir),
            "--format",
            "mlx",
        ],
        env=env,
    )
    assert prep_res.exit_code == 0, prep_res.stdout

    rep_path = tmp_path / "report.md"
    rep_res = runner.invoke(app, ["report", "--out", str(rep_path)], env=env)
    assert rep_res.exit_code == 0, rep_res.stdout
    report_text = rep_path.read_text(encoding="utf-8")
    assert "SIRI Experimental Status Report" in report_text
    assert "research-lead" in report_text
