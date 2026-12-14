"""Authorized, read-only aggregates for the workspace. No free-text tool calls."""

from __future__ import annotations

from fractions import Fraction

from sqlalchemy import select
from sqlalchemy.orm import Session

from siri.exchange.statements import snapshot
from siri.identity.contributions import resources
from siri.identity.records import Data, fields, require
from siri.identity.service import Principal
from siri.provenance import utc_now
from siri.storage.models import PoolDeviceRecord, PoolJobRecord, PoolUnitRecord


def status(db: Session, p: Principal, args: Data) -> Data:
    fields(args, "view")
    view = args["view"]
    require(view in ("statement", "resources", "jobs"), "Unknown view")
    now = utc_now()
    if view == "statement":
        facts = snapshot(db, p, p.member(db))
        month = now.strftime("%Y-%m")
        earned = sum(
            (
                Fraction(line["delta"])
                for line in facts["lines"]
                if line["kind"] == "VerifiedWorkEarnings" and line["at"].startswith(month)
            ),
            Fraction(),
        )
        return dict(
            month=month,
            monthly=str(earned),
            available=facts["available"],
            earned=facts["earned"],
            cost=facts["activity"].get("operating_cost"),
            net=facts["activity"].get("net_benefit"),
            at=now.isoformat(),
        )
    if view == "jobs":
        p.scope("jobs.read")
    devices = resources(db, p, "resources", {})["devices"]
    offered = [d for d in devices if d["available"] and d["status"] != "withdrawn"]
    result: Data = {
        "at": now.isoformat(),
        "enrolled": sum(d["status"] != "withdrawn" for d in devices),
        "offering": len(offered),
        "memory": str(sum((Fraction(d["memory"]) for d in offered), Fraction())),
        "slots": sum(d["concurrency"] for d in offered),
    }
    if view == "jobs":
        u = PoolUnitRecord
        live = db.execute(
            select(PoolJobRecord.workload_class, u.state)
            .join(u, PoolJobRecord.job_id == u.job_id)
            .join(PoolDeviceRecord, PoolDeviceRecord.device_id == u.leased_device_id)
            .where(
                PoolDeviceRecord.owner_id == p.owner,
                u.leased_owner_id == p.owner,
                u.lease_expires_at > now,
                u.state.in_(["Leased", "Running"]),
            )
        )
        counts: dict[str, int] = {}
        for category, state in live:
            label = f"{category} ({state})"
            counts[label] = counts.get(label, 0) + 1
        result["workloads"] = counts
    return result
