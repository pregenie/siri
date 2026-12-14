"""Append-only, explicitly submitted scalar capture. No training or publication side effects."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from siri.identity.records import Data, fields, require, sha
from siri.observations.panel import Channel, SensorManifest
from siri.observations.system_model import (
    BoundMeasurementRecord,
    MeasurementBindingTarget,
    check_measurement_binding,
)
from siri.observations.units import resolve_unit

if TYPE_CHECKING:
    from siri.identity.service import Principal


def register(db: Session, p: Principal, op: str, args: Data) -> Data:
    from siri.identity.service import items, put, row

    p.scope("inputs.send")
    if op == "inputs":
        fields(args)
        return {"bindings": [r.data for r in items(db, "binding", p.owner)]}
    if op == "coverage":
        fields(args, "panel", "episode", "sequences", "cutoff")
        panel = row(db, "panel", p.owner, args["panel"])
        require(panel, "Unknown frozen panel")
        assert panel
        manifest = SensorManifest.model_validate(panel.data["manifest"])
        roster = [ch.name for ch in manifest.channels]
        seq = args["sequences"]
        cutoff = args["cutoff"]
        require(
            isinstance(seq, dict)
            and set(seq) <= set(roster)
            and type(cutoff) is int
            and 0 < cutoff <= time.time() * 1000
            and isinstance(args["episode"], str)
            and 0 < len(args["episode"]) <= 96,
            "Invalid interval or roster",
            "invalid",
        )
        key = [p.owner, args["panel"], args["episode"]]
        prior = row(db, "coverage", *key)
        if prior:
            require(prior.data["request"] == sha(args), "Episode already frozen", "conflict")
            return dict(prior.data["result"])
        records: Data = {}
        missing: Data = {}
        for channel in manifest.channels:
            name = channel.name
            binding = row(db, "binding", p.owner, name)
            require(binding, "Missing original binding", "conflict")
            assert binding
            b = binding.data
            index = seq.get(name)
            if index is None:
                missing[name] = "missing"
                continue
            require(type(index) is int and index >= 0, "Invalid sequence")
            sample = row(db, "sample", p.owner, name, b["session"], str(index))
            closed = row(db, "closed", p.owner, name)
            if not sample or sample.data["arrival"] > cutoff:
                missing[name] = "unavailable at cutoff"
            elif closed and closed.data["at"] <= cutoff:
                missing[name] = "retired binding"
            elif sample.data["check"]["status"] != "matched":
                missing[name] = sample.data["check"]["status"]
            elif b["end"] <= cutoff or b["calibration"] == "Expired":
                missing[name] = "expired"
            else:
                records[name] = sample.data["raw"]
        end = max((x["time"] for x in records.values()), default=0)
        for channel in manifest.channels:
            if (
                channel.name in records
                and end - records[channel.name]["time"] > channel.max_clock_error_s * 1000
            ):
                missing[channel.name] = "outside alignment window"
        result = {
            "roster": roster,
            "missing": missing,
            "usable": len(roster) - len(missing),
            "total": len(roster),
            "policy": manifest.missing,
            "cutoff": cutoff,
            "status": manifest.missing if missing else "complete",
            "evidence": {k: sha(v) for k, v in records.items()},
            "clock_verified": False,
        }
        put(db, "coverage", key, p.owner, {"result": result, "request": sha(args)})
        return result
    if op == "panel":
        fields(args, "bindings", "missing", "group")
        ids = args["bindings"]
        require(isinstance(ids, list) and 0 < len(ids) == len(set(ids)) <= 64, "Invalid roster")
        channels = []
        for ref in ids:
            entry = row(db, "binding", p.owner, ref)
            require(entry, "Unknown binding")
            assert entry
            b = entry.data
            channels.append(
                Channel(
                    name=ref,
                    owner=p.owner,
                    instrument=b["instrument"],
                    unit=b["unit"],
                    hz=float(b["rate"]),
                    max_clock_error_s=b["tolerance"] / 1000,
                )
            )
        manifest = SensorManifest(
            system="workspace",
            instance=p.owner,
            site="multiple",
            authorization=sha(p.proof),
            channels=tuple(channels),
            groups={args["group"]: args["group"]},
            missing=args["missing"],
        )
        digest = sha(args)
        if row(db, "panel", p.owner, digest):
            return {"id": digest, "channels": ids}
        put(
            db,
            "panel",
            [p.owner, digest],
            p.owner,
            {"manifest": manifest.model_dump(), "digest": digest},
        )
        return {"id": digest, "channels": ids}
    fields(args, "binding", "samples")
    b = args["binding"]
    fields(
        b,
        "id",
        "session",
        "instance_id",
        "quantity",
        "site",
        "method",
        "unit",
        "instrument",
        "rate",
        "tolerance",
        "start",
        "end",
        "replacement",
        "calibration",
        "reference",
        "origin",
    )
    require(
        all(
            isinstance(x, str) and 0 < len(x) <= 160
            for k, x in b.items()
            if k not in {"tolerance", "start", "end", "reference", "replacement"}
        )
        and all(type(b[k]) is int for k in ("tolerance", "start", "end"))
        and 0 < float(b["rate"]) <= 100000
        and b["start"] < b["end"]
        and b["tolerance"] >= 0
        and b["origin"] in {"Reported", "Measured"}
        and isinstance(b["reference"], str)
        and isinstance(b["replacement"], str),
        "Invalid binding",
    )
    resolve_unit(b["unit"])
    ident = b["id"]
    prior = row(db, "binding", p.owner, ident)
    if not prior:
        if b["replacement"]:
            old = row(db, "binding", p.owner, b["replacement"])
            require(old and old.data["session"] != b["session"], "Invalid replacement")
            put(db, "closed", [p.owner, b["replacement"]], p.owner, {"at": b["start"]})
        put(db, "binding", [p.owner, ident], p.owner, b)
    else:
        require(prior.data == b, "Binding changed", "conflict")
    require(not row(db, "closed", p.owner, ident), "Retired installation", "stale")
    target = MeasurementBindingTarget(**{k: b[k] for k in MeasurementBindingTarget.model_fields})
    samples = args["samples"]
    require(isinstance(samples, list) and len(samples) <= 600, "Report limit")
    accepted = 0
    reasons = []
    for x in samples:
        fields(x, "session", "sequence", "time", "value", "root")
        require(
            x["session"] == b["session"]
            and type(x["sequence"]) is int
            and x["sequence"] >= 0
            and type(x["time"]) is int
            and isinstance(x["value"], str)
            and math.isfinite(float(x["value"]))
            and isinstance(x["root"], str)
            and 0 < len(x["root"]) <= 128,
            "Invalid packet",
        )
        key = [p.owner, ident, b["session"], str(x["sequence"])]
        duplicate = row(db, "sample", *key)
        if duplicate:
            require(duplicate.data["raw"] == x, "Conflicting packet", "conflict")
            continue
        root = x["root"]
        stamp = int(time.time() * 1000)
        record = BoundMeasurementRecord(
            **target.model_dump(),
            record_id=sha(x),
            time=x["time"],
            available=stamp,
            value=float(x["value"]),
            valid_from=b["start"],
            valid_until=b["end"],
            roots=[root],
        )
        seen = row(db, "lineage", p.owner, root)
        check = check_measurement_binding(
            record=record, expected=target, cutoff=stamp, used_roots={root} if seen else set()
        )
        if check.status == "matched":
            put(db, "lineage", [p.owner, root], p.owner, {"sample": record.record_id})
            accepted += 1
        else:
            reasons.append(check.reason)
        put(db, "sample", key, p.owner, {"raw": x, "check": check.model_dump(), "arrival": stamp})
    return {"binding": ident, "accepted": accepted, "quarantined": reasons}
