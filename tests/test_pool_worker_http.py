"""End-to-end conformance tests for live PoolWorker and the two-owner /api/pool/* HTTP protocol."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from siri.node.rehearsal import paired_client, witness_pairing
from siri.node.schema import DeviceConditionSnapshot
from siri.node.server import create_node_app
from siri.pool.schema import StandingPolicy, UnitSpec, VerificationDecision
from siri.pool.state_machine import PoolScheduler
from siri.pool.worker import (
    PoolClientError,
    PoolCoordinatorClient,
    PoolWorker,
    UnitExecutionContext,
    UnitMemoryExhausted,
    WorkerConfig,
)


def _healthy_conditions(ram_gb: float = 16.0) -> DeviceConditionSnapshot:
    return DeviceConditionSnapshot(
        is_idle=True,
        is_plugged_in=True,
        is_on_wifi=True,
        available_ram_gb=ram_gb,
    )


def _make_client(app: Any, auth_token: str | None = None) -> PoolCoordinatorClient:
    http_client = paired_client(app)
    return PoolCoordinatorClient(
        coordinator_url="http://testserver",
        auth_token=auth_token,
        client=http_client,
    )


def test_two_owner_http_lifecycle_zero_capacity_to_verified_export(tmp_path: Path) -> None:
    """Phone submits with 0 workers -> evidence hold -> Owner A runs -> Owner B verifies."""
    db_url = f"sqlite:///{tmp_path / 'pool_http.db'}"
    app = create_node_app(database_url=db_url)
    phone_client = _make_client(app)

    # 1. Submit job from phone when ZERO compute workers exist and evidence is missing
    snap0 = phone_client.submit_job(
        job_id="job-two-owner",
        submitter_id="alice-phone",
        origin_device_id="iphone-alice",
        workload_class="public_truth_eval",
        workload_version="truth@2.0",
        goal="Verify 2 public claims cooperatively",
        unit_specs=[
            UnitSpec(unit_id="u-1", payload={"claim": "c1"}, required_memory_gb=2.0),
            UnitSpec(unit_id="u-2", payload={"claim": "c2"}, required_memory_gb=2.0),
        ],
        required_independent_evidence=1,
    )
    assert snap0.state == "HeldForEvidence"
    assert snap0.per_job_human_approvals == 0

    # 2. Independent workload evidence -> transitions to WaitingForCapacity (never terminal)
    phone_client.add_evidence(
        evidence_id="ev-indep-1",
        workload_version="truth@2.0",
        origin_source_id="auditor-origin-1",
        reporter_id="auditor-1",
        verdict="approved",
    )
    snap1 = phone_client.get_job_status("job-two-owner")
    assert snap1.state == "WaitingForCapacity"
    assert snap1.ready_units == 2

    # 3. Owner A enrolls once under standing policy (zero per-job approvals) and executes both units
    def exec_claim(unit: Any, ctx: UnitExecutionContext) -> dict[str, Any]:
        ctx.heartbeat()
        return {"claim": unit.payload["claim"], "verdict": "supported", "worker": "owner-a"}

    def verify_claim(unit: Any) -> VerificationDecision:
        ok = (
            unit.submitted_result is not None
            and unit.submitted_result.get("verdict") == "supported"
        )
        return VerificationDecision(
            accepted=ok,
            observed_payload=unit.submitted_result,
            notes="independent_recheck_passed",
        )

    worker_a = PoolWorker(
        config=WorkerConfig(
            device_id="mac-owner-a",
            owner_id="owner-a",
            hardware_class="laptop",
            offered_memory_gb=8.0,
            max_concurrent_units=2,
            can_verify=True,
            policy=StandingPolicy(min_independent_evidence=1, max_memory_gb=8.0),
        ),
        client=_make_client(app),
        unit_executor=exec_claim,
        unit_verifier=verify_claim,
        condition_probe=lambda: _healthy_conditions(16.0),
    )
    enrolled_a = worker_a.enroll()
    assert enrolled_a.status == "enrolled"

    tick_a = worker_a.run_once()
    assert tick_a.units_executed == 2
    assert tick_a.units_verified == 0  # Owner A MUST NOT self-verify its own results
    assert tick_a.bytes_sent > 0
    assert tick_a.bytes_received > 0

    # Even if Owner A tries to verify its own unit directly via HTTP, coordinator rejects with 403
    with pytest.raises(PoolClientError) as exc_info:
        worker_a.client.verify_unit(
            unit_id="u-1",
            verifier_device_id="mac-owner-a",
            accepted=True,
        )
    assert exc_info.value.status_code == 403

    snap_wait_verify = phone_client.get_job_status("job-two-owner")
    assert snap_wait_verify.state == "WaitingForCapacity"
    assert snap_wait_verify.unmet_requirement == "independent_verifier_unavailable"
    assert snap_wait_verify.submitted_units == 2

    # 4. Independent Owner B enrolls and verifies Owner A's submitted units
    worker_b = PoolWorker(
        config=WorkerConfig(
            device_id="pc-owner-b",
            owner_id="owner-b",
            hardware_class="old_pc",
            offered_memory_gb=4.0,
            max_concurrent_units=0,
            can_verify=True,
            policy=StandingPolicy(min_independent_evidence=1, max_memory_gb=4.0),
        ),
        client=_make_client(app),
        unit_verifier=verify_claim,
        condition_probe=lambda: _healthy_conditions(8.0),
    )
    worker_b.enroll()
    tick_b = worker_b.run_once()
    assert tick_b.units_executed == 0
    assert tick_b.units_verified == 2

    snap_done = phone_client.get_job_status("job-two-owner")
    assert snap_done.state == "Completed"
    assert snap_done.verified_units == 2
    assert snap_done.per_job_human_approvals == 0

    # 5. Export complete deterministic replay bundle & verify SHA-256 stability
    export1 = phone_client.export_job("job-two-owner")
    export2 = phone_client.export_job("job-two-owner")
    assert export1.export_sha256 == export2.export_sha256
    assert len(export1.units) == 2
    assert all(u.verified_by_owner_id == "owner-b" for u in export1.units)
    assert any(e.event_type == "lease_renewed" for e in export1.events)
    assert len(phone_client.list_jobs()) == 1
    assert len(phone_client.list_devices()) == 2


def test_mid_unit_withdrawal_stop_delay_and_checkpoint_handoff_over_http(tmp_path: Path) -> None:
    """Owner A checkpoints and withdraws mid-unit; Owner B resumes from checkpoint over HTTP."""
    db_url = f"sqlite:///{tmp_path / 'pool_turnover.db'}"
    app = create_node_app(database_url=db_url)
    admin = _make_client(app)

    admin.submit_job(
        job_id="job-turnover",
        submitter_id="phone-1",
        workload_class="public_truth_eval",
        workload_version="truth@1.0",
        unit_specs=[
            UnitSpec(
                unit_id="chunk-1",
                payload={"total_items": 100},
                required_memory_gb=2.0,
            )
        ],
        required_independent_evidence=0,
    )

    checkpoint_saved = threading.Event()

    def slow_exec_a(unit: Any, ctx: UnitExecutionContext) -> dict[str, Any]:
        ctx.save_checkpoint({"processed": 40, "partial_score": 0.8})
        checkpoint_saved.set()
        for _ in range(200):
            ctx.check_cancelled()
            time.sleep(0.01)
        return {"processed": 100}

    worker_a = PoolWorker(
        config=WorkerConfig(
            device_id="laptop-a",
            owner_id="owner-a",
            policy=StandingPolicy(require_verified_evidence=False, max_stop_delay_ms=2000.0),
            offered_memory_gb=4.0,
            max_concurrent_units=1,
            can_verify=True,
        ),
        client=_make_client(app),
        unit_executor=slow_exec_a,
        condition_probe=lambda: _healthy_conditions(8.0),
    )
    worker_a.enroll()

    tick_result: list[Any] = []
    run_thread = threading.Thread(target=lambda: tick_result.append(worker_a.run_once()))
    run_thread.start()

    assert checkpoint_saved.wait(timeout=3.0), "Worker A did not reach checkpoint in time"
    report = worker_a.withdraw(reason="owner_closed_laptop")
    run_thread.join(timeout=3.0)

    assert report.within_policy_bound is True
    assert report.stop_delay_ms < 2000.0
    assert "chunk-1" in report.requeued_units
    assert worker_a.is_withdrawn is True
    assert tick_result[0].units_interrupted == 1
    assert tick_result[0].units_executed == 0

    # Job persisted in WaitingForCapacity (never terminal) and recorded stop_delay_ms
    assert admin.get_job_status("job-turnover").state == "WaitingForCapacity"
    devices = {d.device_id: d for d in admin.list_devices()}
    assert devices["laptop-a"].status == "withdrawn"
    assert devices["laptop-a"].stop_delay_ms is not None

    # Owner B joins, sees checkpoint from Owner A, finishes unit
    observed_checkpoint: dict[str, Any] = {}

    def resume_exec_b(unit: Any, ctx: UnitExecutionContext) -> dict[str, Any]:
        assert unit.checkpoint is not None
        observed_checkpoint.update(unit.checkpoint)
        return {"processed": 100, "resumed_from": unit.checkpoint["processed"]}

    worker_b = PoolWorker(
        config=WorkerConfig(
            device_id="desktop-b",
            owner_id="owner-b",
            policy=StandingPolicy(require_verified_evidence=False),
            offered_memory_gb=8.0,
            max_concurrent_units=1,
            can_verify=False,
        ),
        client=_make_client(app),
        unit_executor=resume_exec_b,
        condition_probe=lambda: _healthy_conditions(16.0),
    )
    worker_b.enroll()
    tick_b = worker_b.run_once()
    assert tick_b.units_executed == 1
    assert observed_checkpoint["processed"] == 40

    # Owner C verifies Owner B's resumed result -> Completed
    worker_c = PoolWorker(
        config=WorkerConfig(
            device_id="node-c",
            owner_id="owner-c",
            policy=StandingPolicy(require_verified_evidence=False),
            offered_memory_gb=4.0,
            max_concurrent_units=0,
            can_verify=True,
        ),
        client=_make_client(app),
        unit_verifier=lambda u: VerificationDecision(
            accepted=(u.submitted_result or {}).get("resumed_from") == 40,
            observed_payload=u.submitted_result,
        ),
        condition_probe=lambda: _healthy_conditions(8.0),
    )
    worker_c.enroll()
    assert worker_c.run_once().units_verified == 1
    assert admin.get_job_status("job-turnover").state == "Completed"


def test_local_conditions_gating_and_oom_split_over_http(tmp_path: Path) -> None:
    """Worker pauses automatically on battery, resumes on AC, and splits splittable unit on OOM."""
    db_url = f"sqlite:///{tmp_path / 'pool_cond_oom.db'}"
    app = create_node_app(database_url=db_url)
    admin = _make_client(app)

    admin.submit_job(
        job_id="job-oom",
        submitter_id="alice",
        unit_specs=[
            UnitSpec(
                unit_id="big-unit",
                payload={"items": [1, 2, 3, 4]},
                required_memory_gb=2.0,
                splittable=True,
            )
        ],
        required_independent_evidence=0,
    )

    plugged = {"ac": False}

    def probe() -> DeviceConditionSnapshot:
        return DeviceConditionSnapshot(
            is_idle=True,
            is_plugged_in=plugged["ac"],
            is_on_wifi=True,
            available_ram_gb=4.0,
        )

    def oom_then_run(unit: Any, ctx: UnitExecutionContext) -> dict[str, Any]:
        items = unit.payload.get("items", [])
        if len(items) > 2:
            mid = len(items) // 2
            raise UnitMemoryExhausted(
                observed_required_memory_gb=8.0,
                split_payloads=[{"items": items[:mid]}, {"items": items[mid:]}],
            )
        return {"sum": sum(items)}

    worker = PoolWorker(
        config=WorkerConfig(
            device_id="laptop-small",
            owner_id="owner-a",
            policy=StandingPolicy(require_verified_evidence=False, max_memory_gb=4.0),
            offered_memory_gb=4.0,
            max_concurrent_units=2,
            can_verify=False,
            require_plugged_in=True,
        ),
        client=_make_client(app),
        unit_executor=oom_then_run,
        condition_probe=probe,
    )
    worker.enroll()

    # On battery -> must not execute any units
    t1 = worker.run_once()
    assert t1.conditions_satisfied is False
    assert t1.available is False
    assert t1.units_executed == 0

    # Plugged in -> hits OOM on 4-item unit and splits into 2 child units
    plugged["ac"] = True
    t2 = worker.run_once()
    assert t2.conditions_satisfied is True
    assert t2.units_oom == 1

    # Next poll automatically runs both split child units
    t3 = worker.run_once()
    assert t3.units_executed == 2
    units = admin.list_units("job-oom")
    assert sum(1 for u in units if u.state == "Split") == 1
    assert sum(1 for u in units if u.state == "Submitted") == 2


def test_lease_renewal_and_cancellation_and_remote_pairing_auth(tmp_path: Path) -> None:
    """Verify renew_lease invariants, requester-only cancellation, and paired remote HTTP auth."""
    db_url = f"sqlite:///{tmp_path / 'pool_auth.db'}"
    sched = PoolScheduler(db_url, lease_ttl_seconds=60)
    t0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    sched.enroll_device(
        device_id="dev-1",
        owner_id="owner-1",
        hardware_class="laptop",
        policy=StandingPolicy(require_verified_evidence=False),
        available=True,
        offered_memory_gb=8.0,
        now=t0,
    )
    sched.submit_job(
        job_id="job-lease",
        requester_id="req-1",
        origin_device_id="phone-1",
        workload_class="public_truth_eval",
        workload_version="v1",
        goal="Lease test",
        completion_condition="done",
        units=[UnitSpec(unit_id="lu-1", required_memory_gb=2.0)],
        required_independent_evidence=0,
        now=t0,
    )
    unit = sched.list_units("job-lease")[0]
    assert unit.lease_expires_at is not None
    orig_expiry = unit.lease_expires_at

    # Renewing at t0 + 30s extends lease to t0 + 90s
    renewed = sched.renew_lease(
        unit_id="lu-1",
        device_id="dev-1",
        lease_generation=unit.lease_generation,
        now=t0 + timedelta(seconds=30),
    )
    assert renewed.lease_expires_at is not None
    assert renewed.lease_expires_at > orig_expiry

    # Renewing past expiry fails cleanly
    with pytest.raises(ValueError, match="expired"):
        sched.renew_lease(
            unit_id="lu-1",
            device_id="dev-1",
            lease_generation=unit.lease_generation,
            now=t0 + timedelta(seconds=120),
        )

    # HTTP cancellation & remote pairing enforcement
    app = create_node_app(database_url=db_url, require_pairing_for_remote=True)
    tc = paired_client(app)

    # Non-requester cancel rejected with 403 on loopback
    resp_bad = tc.post(
        "/api/pool/jobs/job-lease/cancel",
        json={"requester_id": "intruder", "reason": "nope"},
    )
    assert resp_bad.status_code == 403

    # Remote request without token rejected with 401
    resp_unauth = TestClient(app).post(
        "/api/pool/jobs/job-lease/cancel",
        json={"requester_id": "req-1", "reason": "done"},
        headers={"X-SIRI-Remote-Client": "1"},
    )
    assert resp_unauth.status_code == 401

    # Pair a phone and cancel using scoped token
    pair_create = tc.post("/api/pair/create").json()
    pair_claim = tc.post(
        "/api/pair/claim",
        json={
            "challenge_code": pair_create["challenge_code"],
            "phone_device_id": "phone-remote-1",
            "phone_label": "Owner Phone",
        },
    ).json()
    witness_pairing(app, pair_claim)
    token = pair_claim["token"]

    remote_client = TestClient(
        app,
        base_url="https://testserver",
        headers={"X-SIRI-Remote-Client": "1", "X-SIRI-Phone-Token": token},
    )
    pool_remote = PoolCoordinatorClient(
        coordinator_url="http://testserver",
        auth_token=token,
        client=remote_client,
    )
    cancelled = pool_remote.cancel_job(
        job_id="job-lease",
        requester_id="req-1",
        reason="user_cancelled_from_phone",
    )
    assert cancelled.state == "Cancelled"
