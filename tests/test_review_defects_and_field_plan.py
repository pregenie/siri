"""Regression tests for all 5 reproduced engineering-review defects & Priorities 1-4."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from siri.eval.dataset import load_benchmark
from siri.eval.multi_suite import build_multi_suite_joint_sft_dataset
from siri.eval.replay_package import export_replay_package, verify_replay_package
from siri.inference.mock import MockBackend
from siri.node.daemon import probe_live_host_conditions
from siri.node.mesh import (
    admit_worker_for_sla,
    ask_surviving_peers,
    min_required_tokens_per_second,
    summarize_service_sla,
)
from siri.node.server import create_node_app
from siri.pool.llm_executor import score_committed_pool_predictions
from siri.pool.schema import StandingPolicy
from siri.pool.state_machine import PoolScheduler
from siri.provenance import collect_hardware_profile
from siri.research.allocator import rank_problem_queue
from siri.research.daemon import AutonomousResearchDaemon, ExperimentEvidenceReceipt
from siri.research.recursive_m0_m1 import run_matched_adapter_recursive_experiment
from siri.research.schema import ProblemProposal
from siri.specialization.hard_negatives import build_eight_suite_hard_negative_dataset
from siri.specialization.protocols import load_protocol


def test_defect1_empty_pool_stays_pending_and_receipts_deduplicate(tmp_path: Path) -> None:
    """Fresh node with empty device list records 0 spend, 0 gain, and 0 decisions."""
    db_url = f"sqlite:///{tmp_path / 'empty_node.db'}"
    node_app = create_node_app(database_url=db_url, host_node_id="empty-review-node")
    with TestClient(node_app) as client:
        tick = client.post("/api/research/tick").json()
        assert tick["pending_no_capacity"] is True
        assert tick["decisions_allocated"] == 0
        assert tick["decisions_completed_or_stopped"] == 0
        decs = client.get("/api/research/decisions").json()
        assert decs["decision_count"] == 0

    # Even WITH an enrolled device, missing live runner refuses to fabricate forecast gain
    pool = PoolScheduler(database_url=db_url)
    pool.enroll_device(
        device_id="dev-1",
        owner_id="owner-a",
        hardware_class="laptop",
        available=True,
        offered_memory_gb=8.0,
        policy=StandingPolicy(
            policy_version="p1", allowed_workload_classes=["public_truth_eval"]
        ),
    )
    no_runner = AutonomousResearchDaemon(database_url=db_url, pool_scheduler=pool)
    t_nr = no_runner.run_tick()
    assert t_nr.pending_no_runner is True
    assert t_nr.decisions_allocated == 0

    # Receipt deduplication: replaying the same worker_receipt_id counts it ONCE!
    receipt = ExperimentEvidenceReceipt(
        experiment_id="exp-1",
        decision_id="dec-1",
        input_sha256="a" * 64,
        worker_receipt_id="rcpt-unique-001",
        spent_hours=0.25,
        baseline_version="m0",
        candidate_version="m1",
        baseline_accuracy=0.50,
        candidate_accuracy=0.75,
        per_case_outcomes=[{"item_id": "i1", "correct": True}],
        independently_reproduced=False,
    )
    with_runner = AutonomousResearchDaemon(
        database_url=db_url,
        pool_scheduler=pool,
        experiment_runner=lambda dec: receipt.model_copy(update={"decision_id": dec.decision_id}),
    )
    t_real = with_runner.run_tick()
    assert t_real.decisions_allocated == 1
    assert t_real.decisions_completed_or_stopped == 1
    # Replay same receipt -> must NOT double-count
    dec_obj = with_runner.allocator.list_decisions(limit=1)[0]
    accepted_again, _ = with_runner.record_experiment_receipt(dec_obj, receipt)
    assert accepted_again is False


def test_defect2_blind_spot_ranking_puts_least_observed_first() -> None:
    """Three identical blind-spot proposals with coverage 100, 10, 0 MUST rank [0, 10, 100]."""
    props = [
        ProblemProposal(
            problem_id=f"blind-{cov}",
            title=f"Blind spot {cov}",
            objective="Explore blind spot",
            pillars=["Truth"],
            priority_tier="4_probe_blind_spot",
            intervention_type="diagnostic_probe",
            current_level=1,
            scarce_pool="cpu_hours",
            device_class="laptop",
            eligible_cases=100,
            prob_transfer=0.5,
            abs_gain_if_transfers=0.05,
            estimated_next_increment_hours=1.0,
            historical_coverage_count=cov,
        )
        for cov in (100, 10, 0)
    ]
    ranked = rank_problem_queue(props)
    assert [p.historical_coverage_count for p in ranked] == [0, 10, 100]


def test_defect3_pool_accuracy_breakdown_separates_completed_repro_correct_and_abstained() -> None:
    """Mock abstaining on all 100 pilot cases must report 0 non-abstention correct & simulated."""
    ds = load_benchmark(Path("benchmarks"), suite="truth_evidence_pilot_100", split="held_out")
    abst_raw = json.dumps(
        {
            "answer": "insufficient_evidence",
            "epistemic_status": "unknown",
            "confidence": 0.2,
            "cited_records": [],
            "reasoning": "Abstaining.",
        }
    )
    committed = {item.id: {"raw_text": abst_raw} for item in ds.items}
    bd = score_committed_pool_predictions(
        items=ds.items,
        committed_payloads=committed,
        reproduced_item_ids={item.id for item in ds.items},
        backend_name="mock",
        model_ref="mock-specialized",
    )
    assert bd.completed_count == 100
    assert bd.independently_reproduced_count == 100
    assert bd.correct_non_abstention_count == 0
    assert bd.correctly_abstained_count == 40
    assert bd.total_correct_count == 40
    assert bd.unresolved_count == 60
    assert bd.is_simulated is True


def test_defect4_train_and_valid_splits_have_zero_prompt_overlap(tmp_path: Path) -> None:
    """Seed 42 multi-suite and 8-suite builders MUST have 0 validation rows duplicated in train."""
    ms = build_multi_suite_joint_sft_dataset(output_dir=tmp_path / "ms", seed=42)
    hn = build_eight_suite_hard_negative_dataset(output_dir=tmp_path / "hn", seed=42)

    for sft_dir in (Path(ms.dataset_dir), Path(hn.sft_dir)):
        tr_prompts = {
            json.loads(ln)["messages"][1]["content"]
            for ln in (sft_dir / "train.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        }
        va_prompts = {
            json.loads(ln)["messages"][1]["content"]
            for ln in (sft_dir / "valid.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        }
        assert len(va_prompts) > 0
        assert tr_prompts.isdisjoint(va_prompts), f"Overlap found in {sft_dir}!"


def test_priority2_real_available_ram_and_failsafe_probe(monkeypatch: Any) -> None:
    hw = collect_hardware_profile()
    assert "available_memory_gb" in hw
    assert "memory_gb" in hw

    # When OS probes return None (unreadable), fail-safe marks idle/AC/Wi-Fi as False!
    monkeypatch.setattr("siri.node.daemon._probe_user_idle_seconds", lambda: None)
    monkeypatch.setattr("siri.node.daemon._probe_ac_power", lambda: None)
    monkeypatch.setattr("siri.node.daemon._probe_network_up", lambda: None)
    snap = probe_live_host_conditions()
    assert snap.is_idle is False
    assert snap.is_plugged_in is False
    assert snap.is_on_wifi is False


def test_priority3_shared_60s_deadline_admission_and_no_silent_mock_fallback(
    tmp_path: Path,
) -> None:
    assert min_required_tokens_per_second(
        output_budget_tokens=384, non_generation_overhead_s=12.0, deadline_seconds=60.0
    ) == 8.0
    ok_fast, est_fast = admit_worker_for_sla(measured_slow_tok_s=10.0)
    ok_slow, est_slow = admit_worker_for_sla(measured_slow_tok_s=5.0)
    assert ok_fast is True and est_fast <= 60.0
    assert ok_slow is False and est_slow > 60.0

    sla = summarize_service_sla(
        latencies_ms=[800.0, 1200.0, 1500.0, 62000.0],
        admitted_requests=4,
        total_requests=5,
        deadline_seconds=60.0,
    )
    assert sla.admission_rate == 0.8
    assert sla.deadline_misses == 2
    assert sla.p95_ms >= sla.p50_ms

    # Explicit live_model_unavailable returns HTTP 503 instead of fake mock answer!
    node_app = create_node_app(
        database_url=f"sqlite:///{tmp_path / 'no_model.db'}",
        host_node_id="no-model-node",
        active_backend_name="unavailable",
        live_model_unavailable=True,
    )
    with TestClient(node_app) as client:
        r = client.post("/api/p2p/ask", json={"question": "real question"})
        assert r.status_code == 503

    # Shared deadline aborts remaining attempts once exhausted
    class _SlowClient:
        def post(self, _path: str, json: dict[str, Any]) -> Any:
            time.sleep(0.08)
            raise RuntimeError("timeout")

        def get(self, _path: str) -> Any:
            raise RuntimeError("unused")

        def close(self) -> None:
            return None

    try:
        ask_surviving_peers(
            question="deadline test",
            candidate_endpoints=["http://10.0.0.1:8420", "http://10.0.0.2:8420"],
            sla_seconds=0.06,
            client_factory=lambda _u: _SlowClient(),
        )
        raise AssertionError("Expected deadline exhaustion")
    except RuntimeError as exc:
        assert "shared_end_to_end_deadline_exhausted" in str(exc)


def test_priority4_matched_adapter_recursion_and_replay_package_verification(
    tmp_path: Path,
) -> None:
    bdir = Path("benchmarks")
    train_pool = load_benchmark(bdir, suite="claim_verification_v1", split="train_pool")
    held_out = load_benchmark(bdir, suite="claim_verification_v1", split="held_out")
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))

    def _builder(
        arm_name: str, _ids: list[str], _seed: int
    ) -> tuple[str, str, MockBackend, str, int]:
        if arm_name == "parent_adapter_arm":
            return ("adapter-parent", "sha-p", MockBackend(profile="control"), "mock-p", 20)
        return ("adapter-challenger", "sha-c", MockBackend(profile="specialized"), "mock-c", 20)

    res = run_matched_adapter_recursive_experiment(
        parent_researcher_ref="m0",
        challenger_researcher_ref="m2",
        target_checkpoint_backend=MockBackend(profile="control"),
        target_checkpoint_ref="m0-base",
        permitted_train_pool=train_pool,
        hidden_held_out=held_out,
        control_protocol=proto,
        adapter_builder=_builder,
    )
    assert res.verdict == "challenger_advanced"
    assert res.challenger_accuracy_delta > 0.0
    assert res.challenger_adapter_arm.passed_regression_gate is True

    # Days 1-14 Versioned Replay Package export & independent bit-for-bit verification
    pkg_dir = tmp_path / "replay_pkg"
    manifest = export_replay_package(
        backend=MockBackend(profile="specialized"),
        model_ref="mock-specialized",
        output_dir=pkg_dir,
        max_items_per_suite=4,
    )
    ver = verify_replay_package(pkg_dir)
    assert ver.valid is True
    assert ver.predictions_checked == manifest.total_items
    assert ver.recomputed_total_correct == manifest.total_correct_count

    # Tampering with predictions.jsonl is detected immediately
    (pkg_dir / "predictions.jsonl").write_text("tampered" + chr(10), encoding="utf-8")
    ver_bad = verify_replay_package(pkg_dir)
    assert ver_bad.valid is False
    assert "predictions_sha256_mismatch" in ver_bad.mismatches
