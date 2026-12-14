"""Require the enrolled owner fingerprint and a separate contribution grant."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from siri.identity.records import Data, fields, require, sha
from siri.identity.service import Principal, put
from siri.pool.evidence import as_utc
from siri.pool.schema import StandingPolicy
from siri.pool.state_machine import PoolScheduler
from siri.provenance import utc_now
from siri.storage.models import PoolDeviceRecord


def view(device: PoolDeviceRecord) -> Data:
    policy = StandingPolicy.model_validate(device.policy_json)
    summary = {
        "id": device.device_id,
        "hardware": device.hardware_class,
        "status": device.status,
        "available": device.available,
        "memory": str(device.offered_memory_gb),
        "maximum": str(policy.max_memory_gb),
        "concurrency": device.max_concurrent_units,
        "verification": device.can_verify,
        "workloads": policy.allowed_workload_classes,
        "data": policy.allowed_data_classes,
        "last_seen": as_utc(device.updated_at).isoformat(),
    }
    return {**summary, "revision": sha(summary)}


def resources(db: Session, p: Principal, op: str, args: Data) -> Data:
    p.scope("resources.offer")
    if op == "resources":
        fields(args)
        return {
            "devices": [
                view(d)
                for d in db.scalars(
                    select(PoolDeviceRecord).where(PoolDeviceRecord.owner_id == p.owner)
                )
            ]
        }
    if op == "limits":
        fields(args, "id", "revision", "available", "memory", "concurrency", "verification")
    else:
        fields(args, "id", "revision")
    device = db.scalar(
        select(PoolDeviceRecord)
        .where(PoolDeviceRecord.owner_id == p.owner, PoolDeviceRecord.device_id == args["id"])
        .with_for_update()
    )
    require(device, "No enrolled device for this owner")
    assert device
    require(
        view(device)["revision"] == args["revision"] and device.status != "withdrawn",
        "Refresh the current device policy",
        "stale",
    )
    if op == "limits":
        policy = StandingPolicy.model_validate(device.policy_json)
        require(
            isinstance(args["memory"], str)
            and len(args["memory"]) <= 16
            and 0 < float(args["memory"]) <= policy.max_memory_gb
            and type(args["concurrency"]) is int
            and 0 <= args["concurrency"] <= 1024
            and type(args["available"]) is bool
            and type(args["verification"]) is bool
            and (not args["verification"] or policy.allow_verification_role)
            and (
                not args["available"]
                or (args["concurrency"] > 0 and policy.require_verified_evidence)
            ),
            "Limit outside the standing policy",
            "invalid",
        )
        PoolScheduler.offer_in(
            db,
            device.device_id,
            args["available"],
            float(args["memory"]),
            args["concurrency"],
            args["verification"],
            utc_now(),
        )
    else:
        PoolScheduler.withdraw_in(db, device.device_id, "owner_withdrew", None, utc_now())
    put(db, "resource-change", [p.owner, p.proof["body"]["nonce"]], p.owner, p.proof)
    return view(device)
