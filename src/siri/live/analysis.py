"""Causal, bounded online views for live scalar sources. No model or network IO."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from siri.live.schema import Sensor

FRESH_SECONDS = 60
CHANGE_FRACTION = 0.20
QUIET_SECONDS = 30
Record = dict[str, Any]


def timestamp(record: Record) -> datetime:
    return datetime.fromisoformat(record["input"].get("at") or record["received_at"])


def fresh(record: Record, now: datetime) -> bool:
    return (now - timestamp(record)).total_seconds() <= FRESH_SECONDS


def compare_forecasts(
    view: Record,
    value: float,
    at: datetime,
    previous: Record,
    last_value: float,
    bounds: tuple[float, float] | None = None,
) -> None:
    """Compare two numeric next-sample estimates after continuity has been checked."""
    prior = previous["view"]
    trend = value + (value - last_value)
    if bounds is not None:
        trend = min(bounds[1], max(bounds[0], trend))
    view["trend"] = trend
    # Never score an outcome already sampled when the forecast was issued.
    for key in ("comparisons", "hold_error", "trend_error"):
        view[key] = prior[key]
    if at > datetime.fromisoformat(prior.get("issued_at", previous["received_at"])):
        view["absolute_error"] = abs(prior["forecast"] - value)
        if "trend" in prior:
            view["comparisons"] = prior["comparisons"] + 1
            view["hold_error"] = prior["hold_error"] + abs(last_value - value)
            view["trend_error"] = prior["trend_error"] + abs(prior["trend"] - value)
    if view["comparisons"] >= 3 and view["trend_error"] < view["hold_error"]:
        view.update(forecast=view["trend"], method="trend")


def describe(
    reading: Sensor, now: datetime, previous: Record | None, related: list[Record]
) -> Record:
    """Score a prior forecast, then issue the next one using past and current evidence."""
    value = reading.value
    at = reading.at or now
    view: Record = {"usable": False}
    if reading.quality != "ok" or value is None:
        return {**view, "summary": f"Signal {reading.quality}. Forecast paused."}
    if (now - at).total_seconds() > FRESH_SECONDS:
        return {**view, "summary": "Stale reading. Forecast paused."}
    view.update(
        usable=True,
        summary="Baseline established.",
        forecast=value,
        method="hold",
        comparisons=0,
        hold_error=0.0,
        trend_error=0.0,
    )
    if not previous:
        return view
    last = previous["input"]
    prior = previous["view"]
    if (
        last["session"] != reading.session
        or last["sequence"] + 1 != reading.sequence
        or not prior["usable"]
        or not fresh(previous, now)
    ):
        view["summary"] = "Continuity interrupted. New baseline."
        return view

    delta = value - last["value"]
    view.update(
        previous=previous["cursor"],
        delta=delta,
        summary=f"Change {delta:+.5g} {reading.unit}." if delta else "Steady.",
    )
    compare_forecasts(view, value, at, previous, last["value"])

    # Detect a gradual change as well as a single step, within a bounded history.
    reference = previous
    for r in related:
        if last["value"] and abs(delta) >= CHANGE_FRACTION * abs(last["value"]):
            break
        if (
            r["input"]["kind"] != "sensor"
            or r["input"]["source"] != reading.source
            or r["cursor"] != reference["view"].get("previous")
        ):
            continue
        if (at - timestamp(r)).total_seconds() <= QUIET_SECONDS:
            reference = r
    recent = prior.get("asked_at")
    if recent and (now - datetime.fromisoformat(recent)).total_seconds() < QUIET_SECONDS:
        view["asked_at"] = recent
        return view
    before = reference["input"]["value"]
    if before == 0 or abs(value - before) < CHANGE_FRACTION * abs(before):
        return view
    refs = [reference["cursor"]]

    def label(name: str) -> str:
        return name[:1].upper() + name[1:]

    parts = [f"{label(reading.source)} changed from {before:g} to {value:g} {reading.unit}."]
    seen = {reading.source}
    for r in related:
        data = r["input"]
        if data["kind"] != "sensor" or data["source"] in seen:
            continue
        seen.add(data["source"])
        if (
            r["view"].get("delta")
            and fresh(r, now)
            and 0 <= (at - timestamp(r)).total_seconds() <= QUIET_SECONDS
        ):
            parts.append(
                f"{label(data['source'])} also changed by {r['view']['delta']:+.5g} {data['unit']}."
            )
            refs.append(r["cursor"])
            break
    view.update(
        follow_up=" ".join([*parts, "Has anything changed?"]),
        asked_at=now.isoformat(),
        evidence=refs,
    )
    return view
