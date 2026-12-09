"""Tests for the 8-role state-machine agent lifecycle, inventory exercise, and new CLIs."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.dev_agents.inventory_exercise import (
    InventoryReceipt,
    InventoryStateMachine,
    verify_inventory_implementation,
)
from siri.dev_agents.lifecycle import DevLifecycleController
from siri.dev_agents.schema import AgentAssignment, AgentResult


class _NonIdempotentBuggyInventory(InventoryStateMachine):
    """Deliberately buggy implementation that ignores request_id retries."""

    def issue(self, request_id: str, quantity: int) -> InventoryReceipt:
        self._receipts.clear()
        return super().issue(request_id, quantity)


def test_inventory_verifier_passes_reference_and_catches_buggy_retry() -> None:
    good = verify_inventory_implementation(InventoryStateMachine)
    assert good.passed is True
    assert good.checks_run == 4
    assert good.final_balance == 0
    assert good.movement_count == 2

    buggy = verify_inventory_implementation(_NonIdempotentBuggyInventory)
    assert buggy.passed is False
    assert any("Step 2 (idempotent retry)" in f for f in buggy.failures)


def test_dev_lifecycle_role_separation_rework_loop_and_metrics(tmp_path: Path) -> None:
    ctrl = DevLifecycleController(f"sqlite:///{tmp_path / 'dev.db'}")
    fid = "inv-feature-1"

    ctrl.start_feature(
        feature_id=fid,
        project_name="inventory",
        requirement_summary="Idempotent stock issuance",
        assignment=AgentAssignment(
            assignment_id="a1",
            agent_id="interviewer-1",
            role="Interviewer",
            requirement_ids=["R1"],
            current_state="Interviewing",
            spec_version="1.0",
        ),
        result=AgentResult(assignment_id="a1", agent_id="interviewer-1", role="Interviewer"),
    )
    ctrl.model_states(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a2",
            agent_id="modeler-1",
            role="StateModeler",
            requirement_ids=["R1"],
            current_state="SpecApproved",
            spec_version="1.0",
        ),
        result=AgentResult(assignment_id="a2", agent_id="modeler-1", role="StateModeler"),
    )
    ctrl.freeze_independent_tests(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a3",
            agent_id="tester-indep",
            role="TestDesigner",
            requirement_ids=["R1"],
            current_state="Modeled",
            spec_version="1.0",
        ),
        result=AgentResult(assignment_id="a3", agent_id="tester-indep", role="TestDesigner"),
    )

    # Access rule: TestDesigner cannot also be Implementer
    with pytest.raises(PermissionError, match="Implementer cannot be the same agent"):
        ctrl.submit_implementation(
            feature_id=fid,
            assignment=AgentAssignment(
                assignment_id="a4-bad",
                agent_id="tester-indep",
                role="Implementer",
                requirement_ids=["R1"],
                current_state="TestsFrozen",
                spec_version="1.0",
            ),
            result=AgentResult(assignment_id="a4-bad", agent_id="tester-indep", role="Implementer"),
        )

    # First attempt fails independent verifier -> ReworkRequested (rework_cycles = 1)
    ctrl.submit_implementation(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a4",
            agent_id="coder-1",
            role="Implementer",
            requirement_ids=["R1"],
            current_state="TestsFrozen",
            spec_version="1.0",
        ),
        result=AgentResult(
            assignment_id="a4",
            agent_id="coder-1",
            role="Implementer",
            tokens_consumed=300,
            energy_wh=0.04,
        ),
    )

    # Implementer cannot self-verify
    with pytest.raises(PermissionError, match="separately controlled"):
        ctrl.verify_build(
            feature_id=fid,
            assignment=AgentAssignment(
                assignment_id="a5-bad",
                agent_id="coder-1",
                role="Verifier",
                requirement_ids=["R1"],
                current_state="Implemented",
                spec_version="1.0",
            ),
            result=AgentResult(assignment_id="a5-bad", agent_id="coder-1", role="Verifier"),
            passed=True,
        )

    rework_rec = ctrl.verify_build(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a5-fail",
            agent_id="verifier-indep",
            role="Verifier",
            requirement_ids=["R1"],
            current_state="Implemented",
            spec_version="1.0",
        ),
        result=AgentResult(
            assignment_id="a5-fail",
            agent_id="verifier-indep",
            role="Verifier",
            unresolved_issues=["idempotent retry duplicated movement"],
        ),
        passed=False,
    )
    assert rework_rec.state == "ReworkRequested"
    assert rework_rec.rework_cycles == 1

    # Second attempt passes independent verifier -> Verified -> Human Accepted
    ctrl.submit_implementation(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a6",
            agent_id="coder-1",
            role="Implementer",
            requirement_ids=["R1"],
            current_state="ReworkRequested",
            spec_version="1.0",
        ),
        result=AgentResult(
            assignment_id="a6",
            agent_id="coder-1",
            role="Implementer",
            tokens_consumed=250,
            energy_wh=0.03,
        ),
    )
    ctrl.verify_build(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a7",
            agent_id="verifier-indep",
            role="Verifier",
            requirement_ids=["R1"],
            current_state="Implemented",
            spec_version="1.0",
        ),
        result=AgentResult(assignment_id="a7", agent_id="verifier-indep", role="Verifier"),
        passed=True,
    )

    # Implementer cannot grant itself acceptance authority
    with pytest.raises(PermissionError, match="cannot grant itself acceptance"):
        ctrl.human_accept(
            feature_id=fid,
            assignment=AgentAssignment(
                assignment_id="a8-bad",
                agent_id="coder-1",
                role="Reviewer",
                requirement_ids=["R1"],
                current_state="Verified",
                spec_version="1.0",
            ),
            result=AgentResult(assignment_id="a8-bad", agent_id="coder-1", role="Reviewer"),
        )

    accepted = ctrl.human_accept(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a8",
            agent_id="human-owner",
            role="Reviewer",
            requirement_ids=["R1"],
            current_state="Verified",
            spec_version="1.0",
        ),
        result=AgentResult(assignment_id="a8", agent_id="human-owner", role="Reviewer"),
    )
    assert accepted.state == "Accepted"

    metrics = ctrl.compute_metrics()
    assert metrics.accepted_count == 1
    assert metrics.mean_rework_cycles == 1.0
    assert metrics.first_pass_acceptance_rate == 0.0
    assert metrics.total_tokens_consumed == 550


def test_cli_observe_and_dev_and_pool_turnover(tmp_path: Path) -> None:
    runner = CliRunner()
    env = {
        "SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_extra.db'}",
        "COLUMNS": "160",
    }

    pump_res = runner.invoke(
        app,
        ["observe", "simulate-pump", "--measured-litres", "1.18", "--uncertainty-litres", "0.03"],
        env=env,
    )
    assert pump_res.exit_code == 0, pump_res.stdout
    assert "Outcome: met" in pump_res.stdout
    assert "verified=True" in pump_res.stdout

    dev_res = runner.invoke(app, ["dev", "run-inventory-exercise"], env=env)
    assert dev_res.exit_code == 0, dev_res.stdout
    assert "Inventory exercise accepted" in dev_res.stdout
    assert "passed=True" in dev_res.stdout

    pool_res = runner.invoke(app, ["pool", "simulate-turnover", "--claims", "20"], env=env)
    assert pool_res.exit_code == 0, pool_res.stdout
    assert "state=Completed" in pool_res.stdout
    assert "per_job_human_approvals=0" in pool_res.stdout
