"""Acceptance tests for signed, useful production payments and unit-invariant backing."""

import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import pytest
from credit_cases import Town
from pydantic import ValidationError

from siri.exchange.benchmark import run_reference
from siri.exchange.siri_credits import CreditIntegrityViolation
from siri.exchange.value import (
    Cancel,
    MeterWindow,
    Order,
    Supply,
    Usage,
    digest,
    price,
    unit_rate,
)
from siri.storage.database import create_session_factory
from siri.storage.models import CapacitySlotRecord


@pytest.fixture
def town(tmp_path: Path) -> Town:
    t = Town(f"sqlite:///{tmp_path}/town.db")
    t.start()
    return t


@pytest.mark.parametrize(
    ("unit", "amount"), [("kWh", "1"), ("Wh", "1000"), ("J", "3600000"), ("MWh", "1/1000")]
)
def test_unit_issuance_and_exact_retirement(tmp_path: Path, unit: str, amount: str) -> None:
    t = Town(f"sqlite:///{tmp_path}/backing.db")
    t.start(unit, amount)
    ledger = t.ledger
    assert ledger.get_savings("marcus").savings_balance_exact == "1"
    assert ledger.get_savings("marcus").earned_from_physical_exact == "0"
    assert ledger.apply_backing(t.backing(unit, amount)).status == "idempotent_replay_noop"
    b = t.backing(unit, amount, "delivery").backing.model_copy(update={"action": "retire"})
    assert ledger.apply_backing(t.sign_backing(b)).credits_exact == "1"
    assert ledger.audit_conservation().strict_conservation_holds
    assert ledger.get_savings("marcus").savings_balance_exact == "0"


def test_reject_unknown_units_expired_reserves_and_duplicate_proof(town: Town) -> None:
    assert (
        250 * unit_rate("electricity", "Wh")
        + 250 * unit_rate("storage", "GBh")
        + 250 * unit_rate("transfer", "MB")
        + 250 * unit_rate("compute", "reference_block")
    ) == 1
    with pytest.raises(ValueError):
        unit_rate("electricity", "kg")
    ledger = town.ledger
    with pytest.raises(CreditIntegrityViolation):
        ledger.apply_backing(town.backing(entry="overdraw"))
    with pytest.raises(CreditIntegrityViolation):
        ledger.pin("alias", town.keys["sam"].public_key_hex)
    b = town.backing().backing.model_copy(update={"entry_id": "reused", "action": "retire"})
    with pytest.raises(CreditIntegrityViolation):
        ledger.apply_backing(town.sign_backing(b))
    with create_session_factory(ledger.database_url).begin() as s:
        slot = s.get(CapacitySlotRecord, "solar")
        assert slot
        slot.reserved_exact = "99"
    assert not ledger.audit_conservation().strict_conservation_holds


def test_outcomes_must_be_measurable_useful_and_for_others(town: Town) -> None:
    o = town.order()
    for bad in [
        {"purpose": "entertainment"},
        {"purpose": "engagement"},
        {"purpose": "views"},
        {"beneficiary": "devon"},
        {"reviewer": "devon"},
        {"quantity": 10},
        {"credits_per_work_unit": "100"},
        {"service": "gpu_hours"},
    ]:
        assert isinstance(bad, dict)
        with pytest.raises(ValidationError):
            Order.model_validate({**o.model_dump(), **bad})
    ledger = town.ledger
    q = ledger.quote(o)
    ledger.fund(town.terms(q))
    d = town.delivery(q)
    for changes in [
        {"before": 1},
        {"ai_assistance_sha256": None},
        {"quantity": 10},
        {"metric": "likes"},
        {"quote_sha256": "0" * 64},
    ]:
        assert isinstance(changes, dict)
        with pytest.raises(ValueError):
            ledger.accept("one", town.accept(q, d.model_copy(update=changes)))
    signed = town.accept(q, d)
    with pytest.raises(CreditIntegrityViolation):
        ledger.accept("one", signed.model_copy(update={"signatures": signed.signatures[:2]}))
    with pytest.raises(CreditIntegrityViolation):
        ledger.accept(
            "one", signed.model_copy(update={"delivery": d.model_copy(update={"after": 9})})
        )
    assert ledger.get_savings("devon").savings_balance_exact == "0"
    assert ledger.activity("marcus")["reserved"] == "63/5"
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda _: ledger.accept("one", signed), range(4))) == ["paid"] * 4
    assert ledger.activity("devon")["community"] == "12"
    assert ledger.activity("devon")["improvements"] == {"people_passing_new_skill_check": 1}
    assert ledger.activity("devon")["operating_cost"] is None
    assert ledger.activity("sam")["review"] == "3/5"
    assert ledger.activity("marcus")["spent"] == "63/5"
    assert ledger.audit_conservation().strict_conservation_holds
    fresh = town.order("two")
    for update in [{"need_sha256": o.need_sha256}]:
        with pytest.raises(CreditIntegrityViolation):
            ledger.fund(town.terms(ledger.quote(fresh.model_copy(update=update))))
    q2 = ledger.quote(fresh)
    ledger.fund(town.terms(q2))
    for field in ["output_sha256", "evidence_sha256"]:
        with pytest.raises(CreditIntegrityViolation):
            ledger.accept(
                "two",
                town.accept(q2, town.delivery(q2).model_copy(update={field: getattr(d, field)})),
            )
    assert ledger.get_savings("devon").savings_balance_exact == "12"


def test_health_qualification_and_negative_net(town: Town) -> None:
    o = town.order(purpose="health")
    ledger = town.ledger
    with pytest.raises(CreditIntegrityViolation):
        ledger.fund(town.terms(ledger.quote(o)))
    q = ledger.quote(o.model_copy(update={"reviewer": "rosa"}))
    ledger.fund(town.terms(q))
    d = town.delivery(q).model_copy(
        update={"energy_mwh": 1000000, "other_cost_millicredits": 12000, "energy_source": "host"}
    )
    ledger.accept("one", town.accept(q, d))
    a = ledger.activity("devon")
    assert a["operating_cost"] == "13" and a["net_benefit"] == "-1"
    assert a["improvements"] == {"people_gaining_access_to_care": 1}


def test_live_supply_price_lock_cancel_and_overdraft(town: Town) -> None:
    ledger = town.ledger
    o = town.order()
    first = ledger.quote(o)
    now = int(time.time())
    offer = Supply(action="offer", member="devon", service="community", valid_until=now + 60)
    signed = town.keys["devon"].sign_payload(offer.model_dump())
    ledger.publish_supply(signed)
    ledger.publish_supply(signed)
    q = ledger.quote(o)
    assert q.available == 1 and q.multiplier == "1/2" and q.reward == "6"
    with pytest.raises(CreditIntegrityViolation):
        ledger.fund(town.terms(first))
    with pytest.raises(CreditIntegrityViolation):
        ledger.fund(town.terms(q.model_copy(update={"reward": "999"})))
    ledger.fund(town.terms(q))
    assert ledger.quote(town.order("two")).multiplier == "1"
    with patch("time.time", return_value=now + 70):
        assert ledger.quote(town.order("two")).multiplier == "2"
        assert ledger.receipt("one")["terms"]["quote"]["reward"] == "6"
    with pytest.raises(CreditIntegrityViolation):
        ledger.fund(town.terms(ledger.quote(town.order("over", "transfer", qty=101))))
    with pytest.raises(ValueError):
        ledger.spend_savings(
            entry_id="take", from_member_id="escrow:one", to_member_id="devon", credits=1
        )
    cancel = Cancel(action="cancel", quote_sha256=digest(q.model_dump()))
    approvals = [town.keys[m].sign_payload(cancel.model_dump()) for m in ("marcus", "devon")]
    assert ledger.cancel("one", approvals) == "cancelled"
    with pytest.raises(CreditIntegrityViolation):
        ledger.cancel("one", approvals)
    assert ledger.get_savings("marcus").savings_balance_exact == "100"
    assert ledger.audit_conservation().strict_conservation_holds
    assert price(o, 100, 0).multiplier == "2"


def test_measured_quantities_cannot_be_inflated(town: Town) -> None:
    ledger = town.ledger
    q = ledger.quote(town.order(service="transfer"))
    ledger.fund(town.terms(q))
    t = int(time.time() * 1000) + 2
    with patch("time.time", return_value=t / 1000 + 3601):
        counters = Usage(started_ms=t, ended_ms=t + 3600000, bytes_served=10**9)
        assert counters.units("memory") == 1
        assert counters.units("storage") == 1
        assert counters.model_copy(update={"bytes_served": None}).units("machine") == 1
        assert Usage(started_ms=t, ended_ms=t + 1, delivered_mwh=500).units(
            "electricity"
        ) == Fraction(1, 2)
        d = town.delivery(q)
        with pytest.raises(ValueError):
            ledger.accept("one", town.accept(q, d))
        with pytest.raises(ValueError):
            ledger.accept(
                "one",
                town.accept(
                    q,
                    d.model_copy(
                        update={"usage": counters.model_copy(update={"bytes_served": 100})}
                    ),
                ),
            )
        assert (
            ledger.accept("one", town.accept(q, d.model_copy(update={"usage": counters}))) == "paid"
        )


def test_meter_validation_gate_synthetic_only(town: Town) -> None:
    ledger = town.ledger
    q = ledger.quote(town.order())
    ledger.fund(town.terms(q))
    t = int(time.time() * 1000) + 1
    with patch("time.time", return_value=t / 1000 + 31):
        meter = MeterWindow(
            operator="meter",
            instrument="external",
            device="mac",
            calibration_sha256=digest({"demo": "calibration"}),
            calibration_expires_ms=t + 60000,
            start_ms=t,
            end_ms=t + 30000,
            start_mwh=9000,
            end_mwh=9100,
            device_mwh=102,
        )
        for bad in [
            {"instrument": "mac"},
            {"calibration_expires_ms": t},
            {"end_mwh": 1},
            {"device_mwh": 106},
            {"start_ms": t + 40000},
        ]:
            assert isinstance(bad, dict)
            with pytest.raises(ValueError):
                meter.model_copy(update=bad).validate_measurement()
        d = town.delivery(q).model_copy(
            update={
                "energy_source": "external",
                "energy_mwh": 100,
                "meter": meter,
                "other_cost_millicredits": 0,
            }
        )
        signed = town.accept(q, d)
        with pytest.raises(CreditIntegrityViolation):
            ledger.accept("one", signed.model_copy(update={"signatures": signed.signatures[:3]}))
        assert ledger.accept("one", signed) == "paid"
        assert ledger.activity("devon")["operating_cost"] == "1/10000"


def test_benchmark_cannot_mint() -> None:
    a, b = run_reference(1), run_reference(3)
    assert a["credits_earned"] == b["credits_earned"] == 0
    assert a["product_sha256"] == b["product_sha256"]
    assert a["blocks_per_second"] > 0 and not a["independent_meter"]


def test_old_balances_are_visible_without_becoming_new_backing(town: Town) -> None:
    from siri.storage.models import HistoricalCreditAccount

    ledger = town.ledger
    with create_session_factory(ledger.database_url).begin() as session:
        session.add(HistoricalCreditAccount(account_id="legacy", balance_exact="123"))
    assert ledger.get_savings("legacy").historical_balance_exact == "123"
    assert ledger.get_savings("legacy").savings_balance_exact == "0"
    with pytest.raises(CreditIntegrityViolation):
        ledger.spend_savings(
            entry_id="old", from_member_id="legacy", to_member_id="devon", credits=1
        )
    assert ledger.audit_conservation().strict_conservation_holds


def test_subunit_transfer_exact_and_forged_audit(town: Town) -> None:
    from siri.storage.models import SiriCreditEntryRecord

    ledger = town.ledger
    order = Order.model_validate(
        {**town.order(service="transfer").model_dump(), "quantity": "0.125"}
    )
    q = ledger.quote(order)
    assert q.reward == "1/8"
    ledger.fund(town.terms(q))
    t = int(time.time() * 1000) + 5
    with patch("time.time", return_value=t / 1000 + 2):
        usage = Usage(started_ms=t, ended_ms=t + 1000, bytes_served=125000000)
        ledger.accept("one", town.accept(q, town.delivery(q).model_copy(update={"usage": usage})))
        assert ledger.audit_conservation().strict_conservation_holds
        with create_session_factory(ledger.database_url).begin() as session:
            entry = session.get(SiriCreditEntryRecord, "pay:one")
            assert entry
            entry.work_units_exact = "9"
        assert not ledger.audit_conservation().strict_conservation_holds


pytestmark = pytest.mark.usefixtures("signed_scenario")
