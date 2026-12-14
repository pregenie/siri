"""Exact, versioned local exchange policy. All prices are in SIRI Credits."""

from __future__ import annotations

import time
from fractions import Fraction
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from siri.crypto_gate.primitives import SignedEnvelope, canonical_json_bytes
from siri.provenance import sha256_bytes

VERSION: Literal["community-v1"] = "community-v1"
# Credits per physical unit. Changing an input's scale never changes its value.
UNITS = {
    "electricity": {"Wh": "1/1000", "kWh": "1", "MWh": "1000", "J": "1/3600000"},
    "storage": {"GBh": "1/1000", "MBh": "1/1000000", "TBh": "1"},
    "transfer": {"GB": "1", "MB": "1/1000", "B": "1/1000000000"},
    "memory": {"GBh": "1/100", "MBh": "1/100000"},
    "compute": {"reference_block": "1/1000"},
    "machine": {"hour": "1", "minute": "1/60", "second": "1/3600"},
}
# Work is valued per accepted task of a specified profile, never per cycle burned.
PROFILES = {"evaluation": 1, "inference": 10, "training": 100}
# The sponsor buys one demonstrated improvement per agreement. Target counts are gates.
OUTCOMES = {
    "knowledge": "people_passing_new_skill_check",
    "health": "people_gaining_access_to_care",
    "sovereignty": "people_gaining_independent_capability",
    "food": "households_gaining_food_access",
    "water": "households_gaining_water_access",
    "housing": "households_gaining_shelter",
    "energy": "households_gaining_energy_access",
    "livelihood": "people_gaining_productive_capacity",
}
RATES = {
    **{name: next(iter(units.values())) for name, units in UNITS.items() if name != "compute"},
    **{name: str(Fraction(n, 1000)) for name, n in PROFILES.items()},
    "community": "12",
}
REVIEW_SHARE = Fraction(1, 20)
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Member = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")]
Count = Annotated[int, Field(strict=True, gt=0, le=10**15)]
# Decimal shares down to one billionth keep exact balances bounded across orders.
Amount = Count | Annotated[str, Field(pattern=r"^(?:0|[1-9][0-9]{0,11})[.][0-9]{1,9}$")]
Role = Literal["member", "reviewer", "health_reviewer", "meter"]


def digest(data: dict[str, Any]) -> str:
    return sha256_bytes(canonical_json_bytes(data))


def reference() -> dict[str, Any]:
    return {
        "policy": VERSION,
        "backing_rates": UNITS,
        "basket": {"Wh": 250, "reference_block": 250, "GBh_storage": 250, "MB": 250},
        "base_credits": RATES,
        "compute_blocks": PROFILES,
        "outcome_metrics": OUTCOMES,
        "review_fraction_extra": str(REVIEW_SHARE),
        "price_rule": "base × clamp((1 + pending orders) / (1 + available offers), 1/2, 2)",
    }


def unit_rate(kind: str, unit: str) -> Fraction:
    if kind not in UNITS or unit not in UNITS[kind]:
        raise ValueError(f"Unsupported backing kind or unit: {kind}/{unit}")
    return Fraction(UNITS[kind][unit])


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Backing(Strict):
    action: Literal["lock", "retire"]
    policy: Literal["community-v1"] = VERSION
    entry_id: Member
    member_id: Member
    asset_id: Member
    asset_kind: str
    unit: str
    quantity: str = Field(min_length=1, max_length=32, pattern=r"^[0-9]+([./][0-9]+)?$")
    evidence_sha256: Digest
    reviewer: Member

    @model_validator(mode="after")
    def check(self) -> Self:
        unit_rate(self.asset_kind, self.unit)
        if self.member_id == self.reviewer or self.quantity.endswith("/0"):
            raise ValueError("Independent review and positive quantity required")
        try:
            if Fraction(self.quantity) <= 0:
                raise ValueError("Quantity must be positive")
        except ZeroDivisionError as exc:
            raise ValueError("Invalid quantity") from exc
        return self


class Supply(Strict):
    action: Literal["offer"]
    member: Member
    service: str
    valid_until: Count


class Order(Strict):
    order_id: Member
    sponsor: Member
    provider: Member
    beneficiary: Member
    reviewer: Member
    purpose: str
    service: str
    need_sha256: Digest
    acceptance_sha256: Digest
    # Resource quantity in the canonical units of the published price sheet.
    quantity: Amount = 1
    target: Count = 1
    job_id: Member | None = None
    unit_id: Member | None = None
    task_sha256: Digest | None = None

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.service not in RATES or self.purpose not in OUTCOMES:
            raise ValueError("Only supported services for eligible community purposes qualify")
        if self.provider in {self.sponsor, self.beneficiary} or self.reviewer in {
            self.provider,
            self.sponsor,
            self.beneficiary,
        }:
            raise ValueError("A third-party beneficiary and independent reviewer are required")
        if Fraction(self.quantity) <= 0:
            raise ValueError("Quantity must be positive")
        if self.need_sha256 == self.acceptance_sha256:
            raise ValueError("The acceptance test must be separate from the need")
        pool_fields = (self.job_id, self.unit_id, self.task_sha256)
        if self.service in PROFILES:
            if not all(pool_fields) or self.quantity != 1:
                raise ValueError("Each accepted compute case needs its own bound pool task")
        elif any(pool_fields):
            raise ValueError("Pool identity only applies to compute cases")
        if self.service == "community":
            if self.quantity != 1:
                raise ValueError("One independently demonstrated outcome per need")
        elif self.target != 1:
            raise ValueError("Outcome targets only apply to community orders")
        return self


class Quote(Strict):
    action: Literal["fund"] = "fund"
    policy: Literal["community-v1"] = VERSION
    order: Order
    metric: str
    pending: int
    available: int
    base: str
    multiplier: str
    reward: str
    review: str
    total: str


def price(order: Order, pending: int, available: int) -> Quote:
    ratio = max(Fraction(1, 2), min(Fraction(2), Fraction(1 + pending, 1 + available)))
    base = RATES[order.service]
    reward = Fraction(base) * Fraction(order.quantity) * ratio
    fee = reward * REVIEW_SHARE
    metric = (
        OUTCOMES[order.purpose]
        if order.service == "community"
        else "accepted_case"
        if order.service in PROFILES
        else next(iter(UNITS[order.service]))
    )
    return Quote(
        order=order,
        metric=metric,
        pending=pending,
        available=available,
        base=base,
        multiplier=str(ratio),
        reward=str(reward),
        review=str(fee),
        total=str(reward + fee),
    )


class Usage(Strict):
    """Canonical raw counters. Storage/memory use bytes held through the full window."""

    started_ms: Count
    ended_ms: Count
    bytes_served: Count | None = None
    delivered_mwh: Count | None = None

    def units(self, service: str) -> Fraction:
        elapsed = self.ended_ms - self.started_ms
        if elapsed <= 0 or self.ended_ms > time.time() * 1000:
            raise ValueError("Invalid measurement period")
        if (self.bytes_served is not None) != (service in {"storage", "memory", "transfer"}):
            raise ValueError("Provide verified byte counts for data services only")
        if (self.delivered_mwh is not None) != (service == "electricity"):
            raise ValueError("Energy delivery must be measured separately")
        if self.bytes_served is not None:
            gb = Fraction(self.bytes_served, 10**9)
            return gb if service == "transfer" else gb * Fraction(elapsed, 3600000)
        if self.delivered_mwh is not None:
            return Fraction(self.delivered_mwh, 1000)
        return Fraction(elapsed, 3600000)


class MeterWindow(Strict):
    """Independent calibrated counter compared with a device over the same interval."""

    operator: Member
    instrument: Member
    device: Member
    calibration_sha256: Digest
    calibration_expires_ms: Annotated[int, Field(strict=True, gt=0)]
    start_ms: Annotated[int, Field(strict=True, gt=0)]
    end_ms: Annotated[int, Field(strict=True, gt=0)]
    start_mwh: Annotated[int, Field(strict=True, ge=0)]
    end_mwh: Count
    device_mwh: Count

    def validate_measurement(self) -> int:
        net = self.end_mwh - self.start_mwh
        if (
            self.instrument == self.device
            or not self.start_ms < self.end_ms <= time.time() * 1000
            or self.calibration_expires_ms < self.end_ms
            or net <= 0
        ):
            raise ValueError("Invalid device, meter interval, calibration or counter delta")
        if abs(net - self.device_mwh) * 20 > net:
            raise ValueError("Device disagrees with independent energy by more than 5 percent")
        return net


class Delivery(Strict):
    action: Literal["accept"]
    quote_sha256: Digest
    output_sha256: Digest
    evidence_sha256: Digest
    quantity: Amount
    metric: str
    # Independent evidence is private. Only signed, non-identifying aggregates are stored.
    before: Annotated[int, Field(strict=True, ge=0)] | None = None
    after: Count | None = None
    ai_assistance_sha256: Digest | None = None
    usage: Usage | None = None
    meter: MeterWindow | None = None
    # Measured overhead only affects net benefit, never the reward.
    energy_mwh: Annotated[int, Field(strict=True, ge=0, le=10**12)] | None = None
    energy_source: Literal["unknown", "host", "external"] = "unknown"
    other_cost_millicredits: Annotated[int, Field(strict=True, ge=0, le=10**12)] | None = None
    lease_generation: Count | None = None

    def check_for(self, q: Quote) -> None:
        order = q.order
        if self.quote_sha256 != digest(q.model_dump()) or self.metric != q.metric:
            raise ValueError("Receipt does not match the funded terms")
        if self.quantity != order.quantity:
            raise ValueError("Consumption must match the agreed useful quantity")
        if order.service in UNITS:
            if self.usage is None or self.usage.units(order.service) != Fraction(self.quantity):
                raise ValueError("Measured usage differs from contracted quantity")
        elif self.usage is not None:
            raise ValueError("Compute and outcomes cannot bill embedded resources twice")
        if self.energy_source == "external":
            if not self.meter or self.meter.validate_measurement() != self.energy_mwh:
                raise ValueError("External energy requires matching calibrated counters")
        elif self.meter is not None:
            raise ValueError("Unexpected external meter")
        proofs = [
            self.output_sha256,
            self.evidence_sha256,
            order.need_sha256,
            order.acceptance_sha256,
        ]
        if self.ai_assistance_sha256:
            proofs.append(self.ai_assistance_sha256)
        if len(set(proofs)) != len(proofs):
            raise ValueError("Need, test, AI provenance, output and evidence must be distinct")
        if (self.energy_source == "unknown") != (self.energy_mwh is None):
            raise ValueError("Specify the measurement source or leave energy unknown")
        if (self.lease_generation is not None) != (order.service in PROFILES):
            raise ValueError("Only pool receipts must bind a lease")
        if order.service == "community":
            if (
                self.before is None
                or self.after is None
                or self.after - self.before < order.target
                or not self.ai_assistance_sha256
            ):
                raise ValueError(
                    "AI provenance and a demonstrated gain meeting the target required"
                )
        elif any(x is not None for x in (self.before, self.after, self.ai_assistance_sha256)):
            raise ValueError("A resource receipt cannot also claim an outcome")


class Approved(Strict):
    signatures: list[SignedEnvelope] = Field(min_length=1, max_length=5)


class Fund(Approved):
    quote: Quote


class Attestation(Approved):
    backing: Backing


class Acceptance(Approved):
    delivery: Delivery


class Cancel(Strict):
    action: Literal["cancel"]
    quote_sha256: Digest
