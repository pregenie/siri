"""Tests for Cycle 2: 60-item pool, joint M2 researcher distillation & auto-research daemon."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from siri.cli import app
from siri.eval.dataset import load_benchmark
from siri.inference.mock import MockBackend
from siri.node.server import create_node_app
from siri.pool.schema import UnitSpec
from siri.pool.state_machine import PoolScheduler
from siri.release.schema import FrozenCandidate, FrozenTestContract, ReleaseVerificationReport
from siri.release.state_machine import ReleaseController
from siri.research.daemon import AutonomousResearchDaemon
from siri.research.researcher_distill import run_joint_m2_researcher_distillation
from siri.research.schema import SubgroupOutcome
from siri.specialization.protocols import load_protocol
from siri.specialization.trainer import load_training_config


def test_joint_m2_researcher_distillation_zero_leakage_and_configs(tmp_path: Path) -> None:
    bdir = Path("benchmarks")
    train_ds = load_benchmark(bdir, suite="claim_verification_v1", split="train_pool")
    assert len(train_ds.items) == 60
    ho_paths = [
        bdir / "claim_verification_v1" / "held_out.jsonl",
        bdir / "claim_verification_v1" / "meta_held_out.jsonl",
    ]
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))

    res = run_joint_m2_researcher_distillation(
        claim_train_dataset=train_ds,
        backend=MockBackend(profile="control"),
        model_ref="mlx-community/Qwen2.5-1.5B-Instruct-4bit",
        control_protocol=proto,
        held_out_paths=ho_paths,
        output_dir=tmp_path / "m2_joint",
        attempts_per_item=1,
    )
    assert res.end_user_examples == 60
    assert res.researcher_rejection_sampled + res.researcher_self_distilled == 24
    assert res.leakage_passed is True
    assert res.total_train_messages + res.total_valid_messages == 84

    # Verify both training configs & railway.toml exist and validate cleanly
    cfg_m2 = load_training_config(Path("configs/training/mlx_lora_m2_researcher.yaml"))
    cfg_3b = load_training_config(Path("configs/training/mlx_lora_qwen25_3b_claim.yaml"))
    assert cfg_m2.hyperparameters["mask_prompt"] is True
    assert cfg_3b.base_model_ref == "mlx-community/Qwen2.5-3B-Instruct-4bit"
    assert Path("railway.toml").exists()

    # Check saved train.jsonl contains both researcher and end-user examples with no feedback text
    train_lines = (Path(res.dataset_dir) / "train.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(train_lines) == res.total_train_messages
    joined = chr(10).join(train_lines)
    assert "RESEARCHER VERIFIER FEEDBACK" not in joined
    assert "TRAINING VERIFIER FEEDBACK" not in joined
    assert any("GEPA Round" in ln for ln in train_lines)


def test_autonomous_research_daemon_idle_gating_halfway_stop_and_auto_rollback(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'auto_research.db'}"
    pool = PoolScheduler(database_url=db_url)
    rel = ReleaseController(database_url=db_url)

    # Promote model-v1 so we can verify automatic post-release rollback
    rel.propose_change(
        release_id="rel-auto-1",
        baseline_version="model-v0",
        proposer_id="prop-a",
        summary="v1",
        predicted_benefit="gain",
    )
    c = FrozenTestContract(
        contract_version="c1",
        protected_dataset_sha256="sha-1",
        scoring_version="s1",
        baseline_version="model-v0",
    )
    rel.freeze_tests(release_id="rel-auto-1", test_author_id="ta-b", contract=c)
    rel.freeze_candidate(
        release_id="rel-auto-1",
        implementer_id="imp-a",
        candidate=FrozenCandidate(
            candidate_version="model-v1", artifact_sha256="a1", runtime_spec="mlx"
        ),
    )
    rep = ReleaseVerificationReport(
        reporter_id="ver-b",
        role="verifier",
        candidate_version="model-v1",
        candidate_artifact_sha256="a1",
        baseline_version="model-v0",
        protected_dataset_sha256="sha-1",
        scoring_version="s1",
        accuracy_delta=0.1,
        brier_delta=-0.02,
        max_observed_domain_regression=0.0,
        median_latency_ms=100.0,
    )
    rel.submit_evaluation(release_id="rel-auto-1", report=rep)
    rel.submit_reproduction(
        release_id="rel-auto-1",
        report=rep.model_copy(update={"role": "reproducer", "reporter_id": "rep-c"}),
    )
    rel.auto_evolve_on_proof(release_id="rel-auto-1", proof_sha256="proof-1")

    # 1. Empty pool without enrolled devices leaves research pending (no fake spend/gain!)
    empty_daemon = AutonomousResearchDaemon(
        database_url=db_url,
        pool_scheduler=pool,
        release_controller=rel,
    )
    t0 = empty_daemon.run_tick()
    assert t0.pending_no_capacity is True
    assert t0.decisions_allocated == 0

    # Enroll an active available device so idle pool allocation uses real capacity
    from siri.pool.schema import StandingPolicy

    pool.enroll_device(
        device_id="dev-auto-1",
        owner_id="owner-a",
        hardware_class="laptop",
        available=True,
        offered_memory_gb=8.0,
        policy=StandingPolicy(
            policy_version="p1", allowed_workload_classes=["public_truth_eval"]
        ),
    )

    # 1b. Idle pool tick with real runner allocates & stops early on decisive negative
    daemon = AutonomousResearchDaemon(
        database_url=db_url,
        pool_scheduler=pool,
        release_controller=rel,
        experiment_runner=lambda dec: (
            dec.resource_ceilings.max_device_hours * 0.5,
            -0.02,
            True,
        ),
    )
    t1 = daemon.run_tick()
    assert t1.skipped_busy_pool is False
    assert t1.decisions_allocated >= 1
    assert t1.unused_hours_returned > 0.0

    # 2. Submit an active user job -> daemon defers research cleanly, yet still monitors rollback!
    pool.submit_job(
        job_id="user-job-active",
        requester_id="owner-a",
        origin_device_id="phone-a",
        workload_class="public_truth_eval",
        workload_version="v1",
        goal="User priority job",
        completion_condition="All units independently verified",
        units=[UnitSpec(unit_id="u1", payload={"x": 1}, required_memory_gb=2.0)],
    )
    daemon_reg = AutonomousResearchDaemon(
        database_url=db_url,
        pool_scheduler=pool,
        release_controller=rel,
        subgroup_monitor=lambda: [
            SubgroupOutcome(
                domain="claim_verification",
                hardware_class="phone",
                locality="remote",
                connection_quality="constrained_relay",
                total_attempted=20,
                completed_and_verified=15,
                verified_successes=10,
                timed_out_count=5,
                within_one_minute_sla_count=15,
                baseline_success_rate=0.75,
            )
        ],
    )
    t2 = daemon_reg.run_tick()
    assert t2.skipped_busy_pool is True
    assert t2.rollback_triggered is True
    rolled = rel.get_accepted_baseline()
    assert rolled is not None and rolled.current_version == "model-v0"

    # 3. Live FastAPI /api/research/* endpoints inside create_node_app
    node_app = create_node_app(
        database_url=f"sqlite:///{tmp_path / 'node_auto.db'}",
        host_node_id="auto-node",
        enable_auto_research=True,
        research_poll_interval_s=60.0,
    )
    with TestClient(node_app) as client:
        st = client.get("/api/research/status").json()
        assert st["running"] is True
        tick = client.post("/api/research/tick").json()
        assert tick["pending_no_capacity"] is True
        assert tick["decisions_allocated"] == 0
        decs = client.get("/api/research/decisions").json()
        assert decs["decision_count"] == 0
        assert json.dumps(decs)


def test_cli_research_distill_m2_planned(tmp_path: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "research",
            "distill-m2",
            "--backend",
            "mock",
            "--attempts",
            "1",
            "--output-dir",
            str(tmp_path / "m2_cli"),
            "--train-config",
            "configs/training/mlx_lora_m2_researcher.yaml",
        ],
        env={"COLUMNS": "160"},
    )
    assert res.exit_code == 0, res.stdout
    assert "Joint M2 self-distillation complete" in res.stdout
    assert "M2 LoRA training (planned)" in res.stdout
