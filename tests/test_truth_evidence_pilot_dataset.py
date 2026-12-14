"""Validation, zero-leakage, and 100-claim HTTP turnover tests for truth_evidence_pilot_100."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from siri.eval.dataset import load_benchmark
from siri.node.rehearsal import paired_client
from siri.node.schema import DeviceConditionSnapshot
from siri.node.server import create_node_app
from siri.pool.pilot import audit_pilot_dataset, load_pilot_100_units
from siri.pool.schema import StandingPolicy, VerificationDecision
from siri.pool.worker import PoolCoordinatorClient, PoolWorker, UnitExecutionContext, WorkerConfig
from siri.specialization.leakage import check_dataset_leakage, load_prompts_from_jsonl


def test_truth_evidence_pilot_100_integrity_balance_and_zero_leakage() -> None:
    """Verify exact 25/100 split, 5 balanced evidentiary categories, disjoint origins & 0 leaks."""
    audit = audit_pilot_dataset(Path("benchmarks"), suite="truth_evidence_pilot_100")
    assert audit.passed is True
    assert audit.dev_count == 25
    assert audit.held_out_count == 100
    assert audit.overlapping_origins == []
    assert audit.dev_held_out_leakage_passed is True
    assert audit.all_items_have_evidence is True

    manifest = json.loads(
        Path("benchmarks/truth_evidence_pilot_100/manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["splits"]["dev"]["sha256"] == audit.dev_sha256
    assert manifest["splits"]["held_out"]["sha256"] == audit.held_out_sha256

    ho = load_benchmark(Path("benchmarks"), suite="truth_evidence_pilot_100", split="held_out")
    assert len({item.id for item in ho.items}) == 100

    # Verify balanced 20/20/20/20/20 evidentiary stress categories in held_out
    supported_multi = [
        i
        for i in ho.items
        if i.accepted_answers == ["supported"]
        and len({r.origin_source_id for r in i.evidence_records}) >= 2
    ]
    refuted_multi = [
        i
        for i in ho.items
        if i.accepted_answers == ["refuted"]
        and len({r.origin_source_id for r in i.evidence_records}) >= 2
    ]
    duplicate_single_origin = [
        i
        for i in ho.items
        if len(i.evidence_records) >= 2
        and len({r.origin_source_id for r in i.evidence_records}) == 1
    ]
    conflicting_dates = [i for i in ho.items if i.should_abstain and len(i.evidence_records) == 2]
    missing_evidence = [i for i in ho.items if i.should_abstain and len(i.evidence_records) == 1]

    assert len(supported_multi) == 20
    assert len(refuted_multi) == 20
    assert len(duplicate_single_origin) == 20
    assert len(conflicting_dates) == 20
    assert len(missing_evidence) == 20

    # Zero leakage against seed training data, truth_v1, and frozen truth_evidence_v1
    pilot_paths = [
        Path("benchmarks/truth_evidence_pilot_100/dev.jsonl"),
        Path("benchmarks/truth_evidence_pilot_100/held_out.jsonl"),
    ]
    for src in [
        Path("data/training/truth_sft_seed.jsonl"),
        Path("benchmarks/truth_v1/held_out.jsonl"),
        Path("benchmarks/truth_evidence_v1/held_out.jsonl"),
    ]:
        rep = check_dataset_leakage(load_prompts_from_jsonl(src), pilot_paths)
        assert rep.passed is True, f"Unexpected leakage from {src}: {rep.matches}"


def test_100_claim_pilot_two_owner_http_turnover_end_to_end(tmp_path: Path) -> None:
    """Run all 100 pilot claims over HTTP: 0-worker submit -> 30 done + withdraw -> 100 verified."""
    dataset, units = load_pilot_100_units(
        Path("benchmarks"),
        suite="truth_evidence_pilot_100",
        split="held_out",
        job_prefix="run100",
        required_memory_gb=2.0,
    )
    assert len(units) == 100

    db_url = f"sqlite:///{tmp_path / 'pilot100_turnover.db'}"
    app = create_node_app(database_url=db_url)
    phone = PoolCoordinatorClient(coordinator_url="http://testserver", client=paired_client(app))

    # 1. Phone submits 100-claim job at zero capacity
    snap0 = phone.submit_job(
        job_id="pilot-100-job",
        submitter_id="phone-lead",
        origin_device_id="iphone-lead",
        workload_class="public_truth_eval",
        workload_version=f"{dataset.name}@{dataset.version}",
        goal="Execute 100 reviewed Truth/Evidence pilot claims cooperatively",
        unit_specs=units,
        required_independent_evidence=0,
    )
    assert snap0.state == "WaitingForCapacity"
    assert snap0.total_leaf_units == 100

    def healthy() -> DeviceConditionSnapshot:
        return DeviceConditionSnapshot(
            is_idle=True, is_plugged_in=True, is_on_wifi=True, available_ram_gb=16.0
        )

    def exec_claim(unit: Any, ctx: UnitExecutionContext) -> dict[str, Any]:
        recs = unit.payload.get("evidence_records", [])
        distinct_origins = len({r["origin_source_id"] for r in recs})
        return {
            "item_id": unit.payload["item_id"],
            "distinct_origins": distinct_origins,
            "dataset_sha256": unit.payload["dataset_sha256"],
        }

    def verify_claim(unit: Any) -> VerificationDecision:
        recs = unit.payload.get("evidence_records", [])
        expected_origins = len({r["origin_source_id"] for r in recs})
        sub = unit.submitted_result or {}
        ok = sub.get("distinct_origins") == expected_origins
        return VerificationDecision(accepted=ok, observed_payload=sub, notes="rechecked_origins")

    # 2. Owner A completes 30 claims, then withdraws cleanly
    worker_a = PoolWorker(
        config=WorkerConfig(
            device_id="owner-a-laptop",
            owner_id="owner-a",
            hardware_class="laptop",
            policy=StandingPolicy(require_verified_evidence=False, max_stop_delay_ms=2000.0),
            offered_memory_gb=8.0,
            max_concurrent_units=10,
            can_verify=False,
        ),
        client=PoolCoordinatorClient(
            coordinator_url="http://testserver", client=paired_client(app)
        ),
        unit_executor=exec_claim,
        condition_probe=healthy,
    )
    worker_a.enroll()
    for _ in range(3):
        tick = worker_a.run_once()
        assert tick.units_executed == 10

    wd = worker_a.withdraw(reason="owner_a_departed")
    assert wd.within_policy_bound is True

    mid = phone.get_job_status("pilot-100-job")
    assert mid.state == "WaitingForCapacity"
    assert mid.submitted_units == 30
    assert mid.ready_units == 70

    # 3. Owner B executes remaining 70 & verifies Owner A's 30; Owner C verifies Owner B's 70
    worker_b = PoolWorker(
        config=WorkerConfig(
            device_id="owner-b-workstation",
            owner_id="owner-b",
            hardware_class="gpu_workstation",
            policy=StandingPolicy(require_verified_evidence=False),
            offered_memory_gb=16.0,
            max_concurrent_units=20,
            can_verify=True,
            verification_batch_limit=50,
        ),
        client=PoolCoordinatorClient(
            coordinator_url="http://testserver", client=paired_client(app)
        ),
        unit_executor=exec_claim,
        unit_verifier=verify_claim,
        condition_probe=healthy,
    )
    worker_c = PoolWorker(
        config=WorkerConfig(
            device_id="owner-c-verifier",
            owner_id="owner-c",
            hardware_class="old_pc",
            policy=StandingPolicy(require_verified_evidence=False),
            offered_memory_gb=4.0,
            max_concurrent_units=0,
            can_verify=True,
            verification_batch_limit=100,
        ),
        client=PoolCoordinatorClient(
            coordinator_url="http://testserver", client=paired_client(app)
        ),
        unit_verifier=verify_claim,
        condition_probe=healthy,
    )
    worker_b.enroll()
    worker_c.enroll()

    for _ in range(6):
        worker_b.run_once()
        worker_c.run_once()
        if phone.get_job_status("pilot-100-job").state == "Completed":
            break

    final_snap = phone.get_job_status("pilot-100-job")
    assert final_snap.state == "Completed"
    assert final_snap.verified_units == 100
    assert final_snap.per_job_human_approvals == 0

    tel = phone.get_job_telemetry(
        "pilot-100-job",
        bytes_sent=worker_a.client.total_bytes_sent + worker_b.client.total_bytes_sent,
        bytes_received=worker_a.client.total_bytes_received + worker_b.client.total_bytes_received,
    )
    assert tel.verified_units == 100
    assert tel.capacity_only_failures == 0
    assert tel.per_job_human_approvals == 0
    assert tel.energy_per_case_wh == "unknown"
    assert tel.max_stop_delay_ms is not None
    assert len(tel.compute_owners) == 2
    assert len(tel.verifier_owners) >= 1
    assert set(tel.hardware_classes) >= {"laptop", "gpu_workstation", "old_pc"}
