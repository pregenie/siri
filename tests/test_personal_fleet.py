"""One owner can schedule every eligible machine without gaining extra votes."""

from pathlib import Path

import pytest

from siri.pool.schema import HardwareClass, UnitSpec
from siri.pool.state_machine import PoolScheduler


def test_same_owner_fleet_and_withdrawal(tmp_path: Path) -> None:
    scheduler = PoolScheduler(f"sqlite:///{tmp_path / 'four.db'}")
    devices: dict[str, HardwareClass] = {
        "travel": "laptop",
        "desk": "laptop",
        "host": "server",
        "handheld": "phone",
    }
    for device, kind in devices.items():
        scheduler.enroll_device(
            device_id=device,
            owner_id="alex",
            hardware_class=kind,
            available=True,
            offered_memory_gb=4,
            max_concurrent_units=1,
        )
    with pytest.raises(ValueError, match="another owner"):
        scheduler.enroll_device(device_id="host", owner_id="bob", hardware_class="server")
    scheduler.add_evidence(
        evidence_id="audit",
        workload_version="test@1",
        origin_source_id="source",
        reporter_id="auditor",
        verdict="approved",
    )
    scheduler.submit_job(
        job_id="batch",
        requester_id="alex",
        origin_device_id="desk",
        workload_class="public_truth_eval",
        workload_version="test@1",
        goal="Evaluate four cases",
        completion_condition="Four verified results",
        units=[UnitSpec(unit_id=f"case-{j}", required_memory_gb=1) for j in range(4)],
    )
    scheduler.tick()
    units = scheduler.list_units("batch")
    assert {u.leased_device_id for u in units} == set(devices)
    assert all(u.leased_owner_id == "alex" for u in units)
    assert len(scheduler.withdraw_device(device_id="travel")) == 1
    assert {u.leased_device_id for u in scheduler.list_units("batch") if u.leased_device_id} == set(
        devices
    ) - {"travel"}
    case = next(u for u in units if u.leased_device_id == "host")
    scheduler.start_unit(
        unit_id=case.unit_id, device_id="host", lease_generation=case.lease_generation
    )
    scheduler.submit_result(
        unit_id=case.unit_id,
        device_id="host",
        lease_generation=case.lease_generation,
        result_payload={"claim": "test", "verdict": "supported"},
    )
    with pytest.raises(PermissionError, match="Independent"):
        scheduler.verify_unit(unit_id=case.unit_id, verifier_device_id="desk", accepted=True)
