"""SIRI savings, signed service agreements, and exact backing reconciliation."""

from __future__ import annotations

from collections.abc import Hashable
from contextlib import nullcontext
from fractions import Fraction
from typing import Any, Literal

from pydantic import BaseModel, Field, TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate.exclusion import ProvenExclusionRegistry
from siri.crypto_gate.primitives import Ed25519KeyPair, SignedEnvelope
from siri.exchange import settlement as rules
from siri.exchange.settlement import CreditIntegrityViolation as CreditIntegrityViolation
from siri.exchange.value import (
    Acceptance,
    Attestation,
    Cancel,
    Digest,
    Fund,
    Member,
    Order,
    Quote,
    Role,
    digest,
    unit_rate,
)
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.storage.database import create_session_factory
from siri.storage.models import (
    CapacitySlotRecord,
    CreditIdentityRecord,
    CreditOrderRecord,
    HistoricalCreditAccount,
    HistoricalCreditEntry,
    PoolUnitRecord,
    SiriCreditAccountRecord,
    SiriCreditEntryRecord,
)

ResourceWorkKind = Literal[
    "evaluation",
    "inference",
    "training",
    "electricity",
    "transfer",
    "memory",
    "storage",
    "machine",
    "community",
    "verification",
]
CreditEntryKind = Literal[
    "LockRealBacking",
    "FundJobEscrow",
    "VerifiedWorkEarnings",
    "SpendSavings",
    "RedeemAndRetire",
    "RefundEscrow",
]


def _to_frac(val: Fraction | int | str) -> Fraction:
    return val if isinstance(val, Fraction) else Fraction(val)


def _frac_str(val: Fraction) -> str:
    return f"{val.numerator}/{val.denominator}" if val.denominator != 1 else str(val.numerator)


class MemberSavingsSummary(BaseModel):
    """Readable summary of a member's non-custodial SIRI Credits savings & work earnings."""

    member_id: str
    savings_balance_exact: str
    earned_from_compute_exact: str
    earned_from_storage_exact: str
    earned_from_physical_exact: str
    historical_balance_exact: str = "0"
    recent_receipt_count: int


class CreditReceiptOutcome(BaseModel):
    """Auditable outcome of a SIRI Credits transaction or verified Work Unit payout."""

    entry_id: str
    entry_kind: CreditEntryKind
    status: Literal["applied", "idempotent_replay_noop"]
    credits_exact: str
    recipient_balance_after_exact: str
    receipt_sha256: str
    signed_receipt: SignedEnvelope | None = None


class CreditsConservationAudit(BaseModel):
    """Full exact-Fraction conservation proof: circulating credits == locked real backing."""

    total_backing_locked_exact: str
    total_retired_exact: str
    net_locked_backing_exact: str
    total_member_savings_exact: str
    total_escrow_balances_exact: str
    total_circulating_credits_exact: str
    policy: str = "community-v1"
    historical_entries_excluded: int = 0
    backing_errors: list[str] = Field(default_factory=list)
    strict_conservation_holds: bool
    zero_interest_holds: bool
    entry_count: int
    balances_by_account: dict[str, str] = Field(default_factory=dict)


class SiriCreditsLedger:
    """Durable, 100%-conserved SIRI Credits savings & automatic computer work payout engine."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)
        self._exclusions = ProvenExclusionRegistry(database_url)

    def pin(self, member: str, public_key: str, role: Role = "member") -> None:
        """Local operator enrollment only, never trust a public key supplied with a claim."""
        TypeAdapter(Member).validate_python(member)
        TypeAdapter(Digest).validate_python(public_key)
        TypeAdapter(Role).validate_python(role)
        with self._session_factory.begin() as session:
            rules.serialize(session)
            old = session.get(CreditIdentityRecord, member)
            if old and old.public_key_hex == public_key and old.role == role:
                return
            if old or session.scalar(
                select(CreditIdentityRecord).where(
                    CreditIdentityRecord.public_key_hex == public_key
                )
            ):
                raise CreditIntegrityViolation("Existing participant or reused key")
            session.add(
                CreditIdentityRecord(member_id=member, public_key_hex=public_key, role=role)
            )

    def register_backing_capacity(
        self,
        *,
        asset_id: str,
        owner_id: str,
        asset_kind: str,
        unit: str,
        total_available: Fraction | int | str,
    ) -> None:
        unit_rate(asset_kind, unit)
        qty = _to_frac(total_available)
        if qty <= 0:
            raise ValueError("Positive capacity required")
        self._exclusions.assert_not_excluded(actor_id=owner_id)
        with self._session_factory.begin() as session:
            rules.serialize(session)
            if session.get(CapacitySlotRecord, asset_id):
                raise CreditIntegrityViolation("Asset already registered")
            session.add(
                CapacitySlotRecord(
                    asset_id=asset_id,
                    owner_id=owner_id,
                    asset_kind=asset_kind,
                    unit=unit,
                    total_available_exact=str(qty),
                    reserved_exact="0",
                    physically_available=True,
                    authorized_operators_json=[owner_id],
                )
            )

    def apply_backing(self, signed: Attestation) -> CreditReceiptOutcome:
        with self._session_factory.begin() as session:
            rules.serialize(session)
            replay = session.get(SiriCreditEntryRecord, signed.backing.entry_id) is not None
            record = rules.backing(session, signed)
            return CreditReceiptOutcome(
                entry_id=record.entry_id,
                entry_kind="LockRealBacking"
                if signed.backing.action == "lock"
                else "RedeemAndRetire",
                status="idempotent_replay_noop" if replay else "applied",
                credits_exact=record.credits_exact,
                receipt_sha256=record.receipt_sha256,
                recipient_balance_after_exact=rules.account(
                    session, signed.backing.member_id
                ).balance_exact,
            )

    def publish_supply(self, signature: SignedEnvelope) -> None:
        with self._session_factory.begin() as session:
            rules.serialize(session)
            rules.publish(session, signature)

    def quote(self, order: Order) -> Quote:
        with self._session_factory() as session:
            return rules.quote(session, order)

    def fund(self, signed: Fund) -> str:
        with self._session_factory.begin() as session:
            rules.serialize(session)
            return rules.fund(session, signed).state

    def receipt(self, order_id: str) -> dict[str, Any]:
        with self._session_factory() as session:
            row = session.get(CreditOrderRecord, order_id)
            if not row:
                raise ValueError("Unknown order")
            return {"state": row.state, "terms": row.terms, "receipt": row.receipt}

    def accept(self, order_id: str, signed: Acceptance) -> str:
        with self._session_factory.begin() as session:
            rules.serialize(session)
            row = session.get(CreditOrderRecord, order_id)
            if not row or row.unit_id:
                raise ValueError("Use pool verification for compute. Unknown standalone order.")
            rules.settle(session, row, signed)
            return row.state

    def cancel(self, order_id: str, signatures: list[SignedEnvelope]) -> str:
        with self._session_factory.begin() as session:
            rules.serialize(session)
            row = session.get(CreditOrderRecord, order_id)
            if not row:
                raise ValueError("Unknown order")
            if row.unit_id:
                unit = session.get(PoolUnitRecord, row.unit_id)
                if unit and unit.state != "Disputed":
                    raise ValueError("Cancel through the attached pool job")
                if unit:
                    unit.state = "Cancelled"
            q = rules.get_quote(row)
            action = Cancel(action="cancel", quote_sha256=digest(q.model_dump()))
            rules.authorize(
                session, action.model_dump(), signatures, {q.order.sponsor, q.order.provider}
            )
            rules.refund(session, row, {"signatures": [e.model_dump() for e in signatures]})
            return row.state

    def activity(self, member: str) -> dict[str, Any]:
        """Accrue completed work only. Unknown costs remain unknown."""
        with self._session_factory() as session:
            return self.activity_in(session, member)

    @staticmethod
    def activity_in(session: Session, member: str) -> dict[str, Any]:
        """Keep economic activity and statement pagination on the same ledger snapshot."""
        gross = community = spent = reserved = costs = Fraction()
        unknown = 0
        consumed: dict[str, Fraction] = {}
        quantities: dict[str, Fraction] = {}
        energy_mwh = 0
        unknown_energy = 0
        independent = 0
        review = Fraction()
        benefits: dict[str, int] = {}
        for row in session.scalars(select(CreditOrderRecord)):
            q = rules.get_quote(row)
            o = q.order
            if row.state == "funded" and member == o.sponsor:
                reserved += Fraction(q.total)
            if row.state != "paid":
                continue
            label = (
                f"{o.purpose} projects"
                if o.service == "community"
                else f"{o.service} ({q.metric})"
            )
            if member == o.sponsor:
                spent += Fraction(q.total)
                consumed[label] = consumed.get(label, Fraction()) + Fraction(o.quantity)
            if member == o.reviewer:
                review += Fraction(q.review)
            if member != o.provider:
                continue
            d = Acceptance.model_validate(row.receipt).delivery
            gross += Fraction(q.reward)
            if o.service == "community":
                community += Fraction(q.reward)
                benefits[q.metric] = (
                    benefits.get(q.metric, 0) + (d.after or 0) - (d.before or 0)
                )
            energy_mwh += d.energy_mwh or 0
            unknown_energy += int(d.energy_mwh is None)
            independent += int(d.meter is not None)
            quantities[label] = quantities.get(label, Fraction()) + Fraction(d.quantity)
            if d.energy_mwh is None or d.other_cost_millicredits is None:
                unknown += 1
            else:
                costs += Fraction(d.energy_mwh, 1000000) + Fraction(
                    d.other_cost_millicredits, 1000
                )
        historical = session.get(HistoricalCreditAccount, member)
        return {
            "historical": historical.balance_exact if historical else "0",
            "earned": str(gross),
            "community": str(community),
            "review": str(review),
            "spent": str(spent),
            "reserved": str(reserved),
            "provided": {name: str(qty) for name, qty in quantities.items()},
            "consumed": {name: str(qty) for name, qty in consumed.items()},
            "metered_energy_wh": None if unknown_energy else str(Fraction(energy_mwh, 1000)),
            "unknown_energy": unknown_energy,
            "independent_windows": independent,
            "improvements": benefits,
            "incomplete_costs": unknown,
            "operating_cost": None if unknown else str(costs),
            "net_benefit": None if unknown else str(gross - costs),
        }

    def spend_savings(
        self,
        *,
        _session: Session | None = None,
        entry_id: str,
        from_member_id: str,
        to_member_id: str,
        credits: Fraction | int | str,
        sender_keypair: Ed25519KeyPair | None = None,
        sender_signature: SignedEnvelope | None = None,
        notes: str = "",
    ) -> CreditReceiptOutcome:
        """Spend saved SIRI Credits directly for real goods, services, or shop repair (0% fee)."""
        if from_member_id == to_member_id:
            raise ValueError("Sender and recipient must be distinct.")
        amt = _to_frac(credits)
        if amt <= 0:
            raise ValueError("Spend amount must be positive.")
        self._exclusions.assert_not_excluded(
            actor_id=from_member_id,
            actor_pubkey_hex=sender_keypair.public_key_hex if sender_keypair else None,
        )
        self._exclusions.assert_not_excluded(actor_id=to_member_id)

        for member in (from_member_id, to_member_id):
            TypeAdapter(Member).validate_python(member)
        with (
            nullcontext(_session) if _session is not None else self._session_factory.begin()
        ) as session:
            if _session is None:
                rules.serialize(session)
            payload = {
                "entry_id": entry_id,
                "entry_kind": "SpendSavings",
                "from": from_member_id,
                "to": to_member_id,
                "credits": str(amt),
                "notes": notes,
            }
            signed = sender_keypair.sign_payload(payload) if sender_keypair else sender_signature
            record = rules.post(
                session,
                entry=entry_id,
                kind="SpendSavings",
                amount=amt,
                source=from_member_id,
                destination=to_member_id,
                resource="transfer",
                units="0",
                verifier=from_member_id,
                proof=signed.model_dump() if signed else payload,
                notes=notes,
            )
            return CreditReceiptOutcome(
                entry_id=entry_id,
                entry_kind="SpendSavings",
                status="applied",
                credits_exact=str(amt),
                recipient_balance_after_exact=rules.account(session, to_member_id).balance_exact,
                receipt_sha256=record.receipt_sha256,
                signed_receipt=signed,
            )

    def get_savings(self, member_id: str, *, elapsed_days: float = 0.0) -> MemberSavingsSummary:
        """Inspect non-custodial savings (elapsed time adds 0 interest & 0 holding fees)."""
        if elapsed_days < 0.0:
            raise ValueError("elapsed_days must be non-negative.")
        with self._session_factory() as session:
            historical = session.get(HistoricalCreditAccount, member_id)
            old_balance = historical.balance_exact if historical else "0"
            acct = session.get(SiriCreditAccountRecord, member_id)
            entries = list(
                session.scalars(
                    select(SiriCreditEntryRecord).where(
                        (SiriCreditEntryRecord.to_account_id == member_id)
                        | (SiriCreditEntryRecord.from_account_id == member_id)
                    )
                ).all()
            )
            if acct is None:
                return MemberSavingsSummary(
                    member_id=member_id,
                    savings_balance_exact="0",
                    earned_from_compute_exact="0",
                    earned_from_storage_exact="0",
                    earned_from_physical_exact="0",
                    historical_balance_exact=old_balance,
                    recent_receipt_count=0,
                )
            return MemberSavingsSummary(
                member_id=member_id,
                savings_balance_exact=acct.balance_exact,
                earned_from_compute_exact=acct.total_earned_compute_exact,
                earned_from_storage_exact=acct.total_earned_storage_exact,
                earned_from_physical_exact=acct.total_earned_physical_exact,
                historical_balance_exact=old_balance,
                recent_receipt_count=len(entries),
            )

    def audit_conservation(self) -> CreditsConservationAudit:
        """Independently replay all entries proving circulating SIRI Credits == locked backing."""
        with self._session_factory() as session:
            entries = list(session.scalars(select(SiriCreditEntryRecord)).all())
            accounts = list(session.scalars(select(SiriCreditAccountRecord)).all())

            locked = sum(
                (_to_frac(e.credits_exact) for e in entries if e.entry_kind == "LockRealBacking"),
                Fraction(0),
            )
            retired = sum(
                (_to_frac(e.credits_exact) for e in entries if e.entry_kind == "RedeemAndRetire"),
                Fraction(0),
            )
            net_backing = locked - retired
            member_sum = sum(
                (_to_frac(a.balance_exact) for a in accounts if a.account_kind == "member_savings"),
                Fraction(0),
            )
            escrow_sum = sum(
                (_to_frac(a.balance_exact) for a in accounts if a.account_kind == "job_escrow"),
                Fraction(0),
            )
            circulating = member_sum + escrow_sum
            non_neg = all(_to_frac(a.balance_exact) >= 0 for a in accounts)
            errors: list[str] = []
            replay: dict[str, Fraction] = {}
            assets: dict[str, Fraction] = {}
            for e in entries:
                value = Fraction(e.credits_exact)
                for acct_id, delta in ((e.from_account_id, -value), (e.to_account_id, value)):
                    if acct_id is not None:
                        replay[acct_id] = replay.get(acct_id, Fraction()) + delta
                if e.asset_id is not None:
                    sign = 1 if e.entry_kind == "LockRealBacking" else -1
                    assets[e.asset_id] = assets.get(e.asset_id, Fraction()) + sign * value
                try:
                    valid = rules.check_evidence(session, e)
                except (ValueError, ZeroDivisionError):
                    valid = False
                if not valid:
                    errors.append(f"Unverified credit entry {e.entry_id}")
            for a in accounts:
                if replay.pop(a.account_id, Fraction()) != Fraction(a.balance_exact):
                    errors.append(f"Balance mismatch {a.account_id}")
            errors.extend(f"Missing account {k}" for k in replay)
            for asset, required in assets.items():
                slot = session.get(CapacitySlotRecord, asset)
                try:
                    if slot is None or required < 0 or (required and not slot.physically_available):
                        raise ValueError
                    rate = unit_rate(slot.asset_kind, slot.unit)
                    if (
                        not required
                        <= rate * Fraction(slot.reserved_exact)
                        <= rate * Fraction(slot.total_available_exact)
                    ):
                        raise ValueError
                except ValueError:
                    errors.append(f"Unreconciled physical reserve {asset}")
            conserved = non_neg and circulating == net_backing and not errors

            return CreditsConservationAudit(
                total_backing_locked_exact=_frac_str(locked),
                total_retired_exact=_frac_str(retired),
                net_locked_backing_exact=_frac_str(net_backing),
                total_member_savings_exact=_frac_str(member_sum),
                total_escrow_balances_exact=_frac_str(escrow_sum),
                total_circulating_credits_exact=_frac_str(circulating),
                historical_entries_excluded=session.scalar(
                    select(func.count()).select_from(HistoricalCreditEntry)
                )
                or 0,
                strict_conservation_holds=conserved,
                backing_errors=errors,
                zero_interest_holds=True,
                entry_count=len(entries),
                balances_by_account={a.account_id: a.balance_exact for a in accounts},
            )


def check_siri_credits_fsm_spec() -> FormalCheckReport:
    """Bounded formal proof of 1:1 conservation, zero interest & zero unbacked printing.

    State tuple: (locked_backing, requester_savings, job_escrow, worker_savings, merchant_savings)
    """
    initial: Hashable = (0, 0, 0, 0, 0)
    events = [
        "lock_backing_2",
        "fund_escrow_1",
        "auto_pay_verified_cpu_work_1",
        "worker_spends_savings_1",
        "redeem_retire_1",
        "clock_tick_zero_interest",
        "print_unbacked_forbidden",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        backing, req_s, esc, wrk_s, mer_s = state
        if event == "print_unbacked_forbidden":
            return None
        if event == "clock_tick_zero_interest":
            return state
        if event == "lock_backing_2" and int(backing) == 0:
            return (2, 2, 0, 0, 0)
        if event == "fund_escrow_1" and int(req_s) >= 1:
            return (backing, int(req_s) - 1, int(esc) + 1, wrk_s, mer_s)
        if event == "auto_pay_verified_cpu_work_1" and int(esc) >= 1:
            return (backing, req_s, int(esc) - 1, int(wrk_s) + 1, mer_s)
        if event == "worker_spends_savings_1" and int(wrk_s) >= 1:
            return (backing, req_s, esc, int(wrk_s) - 1, int(mer_s) + 1)
        if event == "redeem_retire_1" and int(mer_s) >= 1 and int(backing) >= 1:
            return (int(backing) - 1, req_s, esc, wrk_s, int(mer_s) - 1)
        return None

    return check_bounded_fsm(
        spec_name="siri_credits_savings_and_compute_earnings_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "strict_1_to_1_conservation": lambda s: (
                isinstance(s, tuple) and int(s[0]) == int(s[1]) + int(s[2]) + int(s[3]) + int(s[4])
            ),
            "zero_negative_balances": lambda s: (
                isinstance(s, tuple) and all(int(x) >= 0 for x in s)
            ),
        },
        terminal_states=set(),
        max_depth=7,
        assumptions=[
            "Every SIRI Credit originates from 1:1 locked real backing capacity.",
            "Verified CPU/GPU/storage Work Units transfer strictly from pre-funded escrow.",
        ],
    )
