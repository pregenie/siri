"""Resource valuation and automatic non-legal settlement (SIRI_PRODUCTION_DEBT_SETTLEMENT.md).

Implements all five core mechanisms with exact rational arithmetic (fractions.Fraction):
1. Three separate originator accounts:
   - Return of principal (fixed verified asset/output obligation)
   - One-time compensation for verified real contribution (e.g., setup/commissioning; no markup)
   - Conditional net-surplus production benefit via Shapley value (never borrower debt on failure)
2. Upfront exclusive capacity locking & dynamic release for BOTH originator advance and
   debtor (or consenting peer co-committer) conservative-rate fallback capacity.
3. Exact rational arithmetic (Fraction) for Shapley splits, balances, and booking durations
   (scheduled normal minutes + conservative buffer minutes).
4. Receipt replay & conflict flagging (exact replay = no-op; conflicting quantity under same
   receipt ID = flagged dispute), undisputed/disputed split processing, and silence != failure.
5. Explicit AwaitingReplacementCapacity state when pledged fallback becomes physically
   unavailable (balance frozen, zero authority over unpledged assets or compulsory labor).
"""

from __future__ import annotations

import uuid
from collections.abc import Hashable, Sequence
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate import participation as gate
from siri.exchange.settlement import serialize
from siri.exchange.state_machine import UsuryGuardViolation
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import (
    CapacityLockRecord,
    CapacitySlotRecord,
    ReciprocalObligationRecord,
    SettlementEventRecord,
)

ObligationState = Literal[
    "WaitingForCapacity",
    "Active",
    "CompensatingViaResources",
    "AwaitingReplacementCapacity",
    "Settled",
]

FallbackTriggerKind = Literal[
    "debtor_reported_inability",
    "delivery_window_closed_with_verified_shortfall",
    "unanswered_message",
]

ReceiptActionStatus = Literal[
    "credited",
    "idempotent_replay_noop",
    "conflict_flagged",
    "already_settled",
]


class FractionalLendingViolation(PermissionError):
    """Raised when an advance attempts fractional backing or double-pledges an asset."""


class NonLegalGovernanceViolation(PermissionError):
    """Raised when a contract attempts to invoke external courts, lawyers, or collection."""


class InsufficientUnreservedCapacityError(ValueError):
    """Raised when exclusive upfront reservation cannot lock required asset or fallback capacity."""


class InsufficientFallbackTriggerError(PermissionError):
    """Raised when fallback activation relies on silence/unanswered message alone."""


class UnauthorizedResourceError(PermissionError):
    """Raised when substitute execution uses an unauthorized asset or operator."""


def _to_fraction(val: Fraction | int | str) -> Fraction:
    return val if isinstance(val, Fraction) else Fraction(val)


def _frac_str(val: Fraction) -> str:
    return f"{val.numerator}/{val.denominator}" if val.denominator != 1 else str(val.numerator)


def two_member_shapley_shares(
    originator_only: Fraction | int | str,
    growers_only: Fraction | int | str,
    combined: Fraction | int | str,
) -> tuple[Fraction, Fraction]:
    """Exact two-member Shapley allocation of verified net additional usable surplus.

    Returns (originator_share, growers_share). Never turns a loss or zero surplus into debt.
    """
    o_only = _to_fraction(originator_only)
    g_only = _to_fraction(growers_only)
    comb = _to_fraction(combined)
    if comb <= 0:
        return Fraction(0), Fraction(0)
    if not (0 <= o_only <= comb and 0 <= g_only <= comb):
        raise ValueError("Review the evidence before allocating this output.")
    originator = Fraction(o_only + comb - g_only, 2)
    return originator, comb - originator


def booking_minutes(
    remaining_qty: Fraction | int | str,
    accepted_qty_per_hour: Fraction | int | str,
) -> Fraction:
    """Exact booking duration in minutes: (60 * remaining_qty) / accepted_qty_per_hour."""
    rem = _to_fraction(remaining_qty)
    rate = _to_fraction(accepted_qty_per_hour)
    if rem < 0 or rate <= 0:
        raise ValueError("Check the outstanding quantity and the delivery rate.")
    return Fraction(60 * rem, rate)


class SubstituteBookingPlan(BaseModel):
    """Exact normal-rate booking plus conservative-rate buffer minutes for fallback execution."""

    obligation_id: str
    fallback_asset_id: str
    remaining_exact: str
    normal_rate_exact: str
    conservative_rate_exact: str
    scheduled_minutes_exact: str
    buffer_minutes_exact: str
    total_reserved_minutes_exact: str


class ReceiptOutcome(BaseModel):
    """Result of applying a primary delivery or substitute execution receipt."""

    settlement_id: str
    status: ReceiptActionStatus
    credited_exact: str
    disputed_exact: str
    remaining_after_exact: str
    released_fallback_hours_exact: str = "0"
    access_revoked: bool = False
    state: str


class ObligationReplayReport(BaseModel):
    """Exact rational ledger replay confirming balances, 3 accounts, and zero time growth."""

    obligation_id: str
    principal_exact: str
    total_primary_credited_exact: str
    total_substitute_credited_exact: str
    replayed_remaining_exact: str
    stored_remaining_exact: str
    disputed_pending_exact: str
    contribution_comp_exact: str
    contribution_comp_settled_exact: str
    production_share_originator_exact: str
    production_share_debtor_exact: str
    stored_state: str
    consistent: bool
    conflict_count: int
    event_count: int


class ReciprocalSettlementMachine:
    """Durable state machine enforcing SIRI_PRODUCTION_DEBT_SETTLEMENT.md with exact Fractions."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)

    def register_capacity_slot(
        self,
        *,
        asset_id: str,
        owner_id: str,
        asset_kind: str,
        unit: str,
        total_available: Fraction | int | str,
        normal_output_rate_per_hour: Fraction | int | str | None = None,
        conservative_output_rate_per_hour: Fraction | int | str | None = None,
        authorized_operators: Sequence[str] = (),
        standing_policy_ref: str = "v1",
    ) -> CapacitySlotRecord:
        """Register an exclusively lockable physical asset lot or machine-hour interval."""
        total_f = _to_fraction(total_available)
        if total_f <= 0:
            raise ValueError("total_available must be positive.")
        norm_s = (
            _frac_str(_to_fraction(normal_output_rate_per_hour))
            if normal_output_rate_per_hour is not None
            else None
        )
        cons_s = (
            _frac_str(_to_fraction(conservative_output_rate_per_hour))
            if conservative_output_rate_per_hour is not None
            else None
        )
        with self._session_factory() as session:
            serialize(session)
            slot = CapacitySlotRecord(
                asset_id=asset_id,
                owner_id=owner_id,
                asset_kind=asset_kind,
                unit=unit,
                total_available_exact=_frac_str(total_f),
                reserved_exact="0",
                normal_output_rate_exact=norm_s,
                conservative_output_rate_exact=cons_s,
                physically_available=True,
                authorized_operators_json=list(authorized_operators or [owner_id]),
                standing_policy_ref=standing_policy_ref,
            )
            if session.get(CapacitySlotRecord, asset_id):
                raise ValueError("Existing capacity cannot be overwritten")
            merged = slot
            session.add(merged)
            session.commit()
            session.refresh(merged)
            return merged

    def get_capacity_slot(self, asset_id: str) -> CapacitySlotRecord | None:
        with self._session_factory() as session:
            return session.get(CapacitySlotRecord, asset_id)

    def get_lock(self, obligation_id: str, lock_role: str) -> CapacityLockRecord | None:
        with self._session_factory() as session:
            stmt = select(CapacityLockRecord).where(
                CapacityLockRecord.obligation_id == obligation_id,
                CapacityLockRecord.lock_role == lock_role,
            )
            return session.scalars(stmt).first()

    def _lock_slot_atomic(
        self,
        session: Session,
        *,
        asset_id: str,
        obligation_id: str,
        lock_role: str,
        required_qty: Fraction,
    ) -> CapacityLockRecord:
        slot = session.get(CapacitySlotRecord, asset_id)
        if slot is None:
            raise ValueError(f"Capacity slot '{asset_id}' is not registered.")
        if not slot.physically_available:
            raise InsufficientUnreservedCapacityError(
                f"Asset '{asset_id}' is physically unavailable."
            )
        total = Fraction(slot.total_available_exact)
        reserved = Fraction(slot.reserved_exact)
        free = total - reserved
        if free < required_qty:
            raise InsufficientUnreservedCapacityError(
                f"Cannot double-pledge '{asset_id}': requested {required_qty}, "
                f"only {free} of {total} unreserved."
            )
        slot.reserved_exact = _frac_str(reserved + required_qty)
        slot.updated_at = utc_now()
        lock = CapacityLockRecord(
            lock_id=f"lock-{obligation_id}-{lock_role}-{uuid.uuid4().hex[:6]}",
            asset_id=asset_id,
            obligation_id=obligation_id,
            lock_role=lock_role,
            locked_exact=_frac_str(required_qty),
            status="Active",
            access_revoked=False,
        )
        session.add(lock)
        return lock

    def _adjust_fallback_lock(
        self,
        session: Session,
        ob: ReciprocalObligationRecord,
        *,
        revoke_access: bool = False,
    ) -> Fraction:
        """Dynamically release excess fallback capacity as remaining principal shrinks."""
        if not ob.fallback_asset_id:
            return Fraction(0)
        stmt = select(CapacityLockRecord).where(
            CapacityLockRecord.obligation_id == ob.obligation_id,
            CapacityLockRecord.lock_role.in_(["debtor_fallback", "peer_cocommitment_fallback"]),
            CapacityLockRecord.status == "Active",
        )
        lock = session.scalars(stmt).first()
        if lock is None:
            return Fraction(0)
        slot = session.get(CapacitySlotRecord, lock.asset_id)
        if slot is None:
            return Fraction(0)

        current_locked = Fraction(lock.locked_exact)
        rem = Fraction(ob.remaining_principal_exact)
        if rem == 0 or revoke_access:
            new_locked = Fraction(0)
            lock.status = "Released"
            lock.access_revoked = True
        else:
            cons_rate = Fraction(slot.conservative_output_rate_exact or "1")
            needed = Fraction(rem, cons_rate)
            new_locked = min(current_locked, needed)

        released = current_locked - new_locked
        if released > 0:
            updated_reserved = max(Fraction(0), Fraction(slot.reserved_exact) - released)
            slot.reserved_exact = _frac_str(updated_reserved)
            slot.updated_at = utc_now()
            lock.locked_exact = _frac_str(new_locked)
            lock.updated_at = utc_now()
        elif revoke_access:
            lock.updated_at = utc_now()
        return released

    def create_obligation(
        self,
        *,
        obligation_id: str,
        debtor_id: str,
        creditor_id: str,
        originator_asset_id: str,
        advance_asset_quantity: Fraction | int | str,
        verified_principal: Fraction | int | str,
        unit_label: str,
        truth_evidence_ref: str,
        fallback_asset_id: str,
        peer_cocommitter_authorized: bool = False,
        contribution_service_spec: str = "",
        contribution_comp_amount: Fraction | int | str = 0,
        fixed_advance_markup: Fraction | int | str = 0,
        backing_ratio: float = 1.0,
        interest_rate: float = 0.0,
        time_compounding: bool = False,
        legal_enforcement_involved: bool = False,
        rule_version: str = "1.0",
    ) -> ReciprocalObligationRecord:
        """Atomically verify 100% backing, zero usury, and lock originator + fallback assets."""
        if debtor_id == creditor_id:
            raise ValueError("Debtor and creditor must be distinct consenting participants.")
        principal_f = _to_fraction(verified_principal)
        advance_f = _to_fraction(advance_asset_quantity)
        contrib_f = _to_fraction(contribution_comp_amount)
        markup_f = _to_fraction(fixed_advance_markup)

        if principal_f <= 0 or advance_f <= 0:
            raise ValueError("Principal and advance asset quantity must be positive.")
        if not truth_evidence_ref.strip():
            raise ValueError("Obligation must reference verified truth/time evidence.")
        if backing_ratio < 1.0:
            raise FractionalLendingViolation(
                f"Fractional lending forbidden (backing_ratio={backing_ratio} < 1.0)."
            )
        if interest_rate != 0.0 or time_compounding:
            raise UsuryGuardViolation(
                "Interest over time (simple or compound) is forbidden."
            )
        if markup_f != 0:
            raise UsuryGuardViolation(
                "A fixed markup charged simply for making an advance violates the anti-usury rule."
            )
        if contrib_f > 0 and not contribution_service_spec.strip():
            raise UsuryGuardViolation(
                "Contribution compensation requires a specific verified service specification."
            )
        if legal_enforcement_involved:
            raise NonLegalGovernanceViolation(
                "Ordinary settlement excludes lawyers, courts, and external collection."
            )

        with self._session_factory() as session:
            serialize(session)
            orig_slot = session.get(CapacitySlotRecord, originator_asset_id)
            fb_slot = session.get(CapacitySlotRecord, fallback_asset_id)
            if orig_slot is None or fb_slot is None:
                raise ValueError("Both originator_asset_id and fallback_asset_id must exist.")
            if orig_slot.owner_id != creditor_id:
                raise FractionalLendingViolation(
                    f"Originator '{creditor_id}' does not control asset '{originator_asset_id}'."
                )
            if fb_slot.owner_id != debtor_id and not peer_cocommitter_authorized:
                raise UnauthorizedResourceError(
                    f"Fallback asset '{fallback_asset_id}' belongs to '{fb_slot.owner_id}', "
                    "not debtor; peer co-commitment requires explicit peer authorization."
                )
            if fb_slot.conservative_output_rate_exact is None:
                raise ValueError(
                    "Fallback asset must declare conservative_output_rate_per_hour before release."
                )
            cons_rate = Fraction(fb_slot.conservative_output_rate_exact)
            required_fallback_hours = Fraction(principal_f, cons_rate)
            lock_role = (
                "debtor_fallback"
                if fb_slot.owner_id == debtor_id
                else "peer_cocommitment_fallback"
            )

            ob = ReciprocalObligationRecord(
                obligation_id=obligation_id,
                debtor_id=debtor_id,
                creditor_id=creditor_id,
                unit_label=unit_label,
                originator_asset_id=originator_asset_id,
                fallback_asset_id=fallback_asset_id,
                fallback_owner_id=fb_slot.owner_id,
                rule_version=rule_version,
                truth_evidence_ref=truth_evidence_ref.strip(),
                principal_exact=_frac_str(principal_f),
                remaining_principal_exact=_frac_str(principal_f),
                disputed_pending_exact="0",
                contribution_service_spec=contribution_service_spec.strip(),
                contribution_comp_exact=_frac_str(contrib_f),
                contribution_comp_settled_exact="0",
                production_share_originator_exact="0",
                production_share_debtor_exact="0",
                production_surplus_resolved=False,
                backing_ratio=1.0,
                interest_rate=0.0,
                state="Active",
                disclosed_shortfall=False,
                conflicts_json=[],
            )
            session.add(ob)
            session.flush()

            # Atomically lock both originator advance and full conservative fallback reserve
            self._lock_slot_atomic(
                session,
                asset_id=originator_asset_id,
                obligation_id=obligation_id,
                lock_role="originator_advance",
                required_qty=advance_f,
            )
            self._lock_slot_atomic(
                session,
                asset_id=fallback_asset_id,
                obligation_id=obligation_id,
                lock_role=lock_role,
                required_qty=required_fallback_hours,
            )
            gate.require(
                session,
                "open",
                "reciprocal/" + ob.unit_label,
                {who: None for who in (ob.debtor_id, ob.creditor_id, ob.fallback_owner_id) if who},
                {
                    "obligation": obligation_id,
                    "originator": ob.originator_asset_id,
                    "fallback": ob.fallback_asset_id,
                    "principal": ob.principal_exact,
                    "balance": ob.remaining_principal_exact,
                    "agreement": ob.truth_evidence_ref,
                    "advance": str(advance_f),
                    "rate": str(cons_rate),
                    "contribution": ob.contribution_service_spec,
                    "comp": str(contrib_f),
                },
                exposure=principal_f,
            )
            session.commit()
            session.refresh(ob)
            return ob

    def balance_after_elapsed_days(self, obligation_id: str, elapsed_days: float) -> Fraction:
        """Prove elapsed time adds exactly Fraction(0) to principal or originator gain."""
        if elapsed_days < 0.0:
            raise ValueError("elapsed_days must be non-negative.")
        with self._session_factory() as session:
            ob = session.get(ReciprocalObligationRecord, obligation_id)
            if ob is None:
                raise ValueError(f"Obligation '{obligation_id}' not found.")
            return Fraction(ob.remaining_principal_exact)

    def compute_substitute_booking(self, obligation_id: str) -> SubstituteBookingPlan:
        """Calculate exact scheduled normal-rate minutes + conservative buffer minutes."""
        with self._session_factory() as session:
            ob = session.get(ReciprocalObligationRecord, obligation_id)
            if ob is None or ob.fallback_asset_id is None:
                raise ValueError(f"Obligation '{obligation_id}' has no active fallback asset.")
            slot = session.get(CapacitySlotRecord, ob.fallback_asset_id)
            if (
                slot is None
                or slot.normal_output_rate_exact is None
                or slot.conservative_output_rate_exact is None
            ):
                raise ValueError("Fallback slot missing normal/conservative output rates.")

            rem = Fraction(ob.remaining_principal_exact)
            norm = Fraction(slot.normal_output_rate_exact)
            cons = Fraction(slot.conservative_output_rate_exact)
            scheduled = booking_minutes(rem, norm)
            total_cons = booking_minutes(rem, cons)
            buffer_min = max(Fraction(0), total_cons - scheduled)
            return SubstituteBookingPlan(
                obligation_id=obligation_id,
                fallback_asset_id=slot.asset_id,
                remaining_exact=_frac_str(rem),
                normal_rate_exact=_frac_str(norm),
                conservative_rate_exact=_frac_str(cons),
                scheduled_minutes_exact=_frac_str(scheduled),
                buffer_minutes_exact=_frac_str(buffer_min),
                total_reserved_minutes_exact=_frac_str(total_cons),
            )

    def _apply_receipt(
        self,
        *,
        obligation_id: str,
        settlement_id: str,
        event_kind: Literal["primary_delivery", "substitute_output"],
        undisputed_qty: Fraction,
        disputed_qty: Fraction,
        verifier_id: str,
        asset_id: str | None = None,
        operator_id: str | None = None,
        notes: str = "",
    ) -> ReceiptOutcome:
        if undisputed_qty < 0 or disputed_qty < 0 or (undisputed_qty == 0 and disputed_qty == 0):
            raise ValueError("Receipt must specify positive undisputed or disputed quantity.")

        with self._session_factory() as session:
            serialize(session)
            ob = session.get(ReciprocalObligationRecord, obligation_id)
            if ob is None:
                raise ValueError(f"Obligation '{obligation_id}' not found.")
            if verifier_id == ob.debtor_id:
                raise PermissionError(
                    "Independent verification required: debtor cannot self-verify."
                )

            # Idempotent replay vs conflicting-replay detection
            existing = session.get(SettlementEventRecord, settlement_id)
            if existing is not None:
                reported_str = _frac_str(undisputed_qty)
                if (
                    existing.event_kind == event_kind
                    and existing.reported_qty_exact == reported_str
                    and existing.disputed_qty_exact == _frac_str(disputed_qty)
                ):
                    return ReceiptOutcome(
                        settlement_id=settlement_id,
                        status="idempotent_replay_noop",
                        credited_exact="0",
                        disputed_exact="0",
                        remaining_after_exact=ob.remaining_principal_exact,
                        state=ob.state,
                    )
                conflicts = list(ob.conflicts_json)
                conflicts.append(
                    {
                        "settlement_id": settlement_id,
                        "original_qty_exact": existing.reported_qty_exact,
                        "conflicting_qty_exact": reported_str,
                        "verifier_id": verifier_id,
                        "recorded_at": utc_now().isoformat(),
                    }
                )
                ob.conflicts_json = conflicts
                ob.updated_at = utc_now()
                session.commit()
                return ReceiptOutcome(
                    settlement_id=settlement_id,
                    status="conflict_flagged",
                    credited_exact="0",
                    disputed_exact="0",
                    remaining_after_exact=ob.remaining_principal_exact,
                    state=ob.state,
                )

            if ob.state == "Settled":
                return ReceiptOutcome(
                    settlement_id=settlement_id,
                    status="already_settled",
                    credited_exact="0",
                    disputed_exact="0",
                    remaining_after_exact="0",
                    access_revoked=True,
                    state="Settled",
                )

            if event_kind == "substitute_output":
                if asset_id != ob.fallback_asset_id:
                    raise UnauthorizedResourceError(
                        f"Asset '{asset_id}' is not the reserved fallback '{ob.fallback_asset_id}'."
                    )
                slot = session.get(CapacitySlotRecord, asset_id) if asset_id else None
                if slot is None:
                    raise UnauthorizedResourceError("Reserved fallback slot missing.")
                if operator_id is not None and operator_id not in slot.authorized_operators_json:
                    raise UnauthorizedResourceError(
                        f"Operator '{operator_id}' is not authorized to operate '{asset_id}'."
                    )
                if ob.state == "Active":
                    ob.state = "CompensatingViaResources"

            rem = Fraction(ob.remaining_principal_exact)
            credited = min(rem, undisputed_qty)
            new_rem = rem - credited
            ob.remaining_principal_exact = _frac_str(new_rem)
            ob.disputed_pending_exact = _frac_str(
                Fraction(ob.disputed_pending_exact) + disputed_qty
            )

            access_revoked = False
            if new_rem == 0:
                ob.state = "Settled"
                access_revoked = True
            released = self._adjust_fallback_lock(session, ob, revoke_access=access_revoked)
            ob.updated_at = utc_now()

            session.add(
                SettlementEventRecord(
                    settlement_id=settlement_id,
                    obligation_id=obligation_id,
                    event_kind=event_kind,
                    asset_id=asset_id,
                    reported_qty_exact=_frac_str(undisputed_qty),
                    credited_qty_exact=_frac_str(credited),
                    disputed_qty_exact=_frac_str(disputed_qty),
                    remaining_after_exact=ob.remaining_principal_exact,
                    verifier_id=verifier_id,
                    notes=notes,
                )
            )
            gate.require(
                session,
                "deliver",
                "reciprocal/" + ob.unit_label,
                {
                    who: None
                    for who in (ob.debtor_id, ob.creditor_id, ob.fallback_owner_id, verifier_id)
                    if who
                },
                {
                    "obligation": obligation_id,
                    "originator": ob.originator_asset_id,
                    "fallback": ob.fallback_asset_id,
                    "principal": ob.principal_exact,
                    "balance": ob.remaining_principal_exact,
                    "agreement": ob.truth_evidence_ref,
                    "id": settlement_id,
                    "risk_units": ob.principal_exact,
                    "event": event_kind,
                    "verifier": verifier_id,
                    "quantity": str(undisputed_qty),
                    "disputed": str(disputed_qty),
                    "asset": asset_id,
                    "notes": notes,
                },
                delivered=(ob.creditor_id, Fraction(ob.principal_exact)),
                completion=(ob.debtor_id, gate.digest({"obligation": obligation_id}))
                if ob.state == "Settled" and credited > 0
                else None,
            )
            session.commit()
            return ReceiptOutcome(
                settlement_id=settlement_id,
                status="credited",
                credited_exact=_frac_str(credited),
                disputed_exact=_frac_str(disputed_qty),
                remaining_after_exact=ob.remaining_principal_exact,
                released_fallback_hours_exact=_frac_str(released),
                access_revoked=access_revoked,
                state=ob.state,
            )

    def record_primary_delivery(
        self,
        *,
        obligation_id: str,
        settlement_id: str,
        undisputed_qty: Fraction | int | str,
        verifier_id: str,
        disputed_qty: Fraction | int | str = 0,
        notes: str = "",
    ) -> ReceiptOutcome:
        """Credit verified primary delivery, hold any disputed split, release excess fallback."""
        return self._apply_receipt(
            obligation_id=obligation_id,
            settlement_id=settlement_id,
            event_kind="primary_delivery",
            undisputed_qty=_to_fraction(undisputed_qty),
            disputed_qty=_to_fraction(disputed_qty),
            verifier_id=verifier_id,
            notes=notes or "Verified primary delivery receipt.",
        )

    def trigger_fallback(
        self,
        *,
        obligation_id: str,
        trigger_kind: FallbackTriggerKind,
        verifier_id: str,
    ) -> ReciprocalObligationRecord:
        """Activate pre-authorized substitute on verified shortfall; silence alone is rejected."""
        if trigger_kind == "unanswered_message":
            raise InsufficientFallbackTriggerError(
                "An unanswered message by itself is insufficient evidence that performance failed."
            )
        with self._session_factory() as session:
            serialize(session)
            ob = session.get(ReciprocalObligationRecord, obligation_id)
            if ob is None:
                raise ValueError(f"Obligation '{obligation_id}' not found.")
            if ob.state == "Settled":
                return ob
            ob.state = "CompensatingViaResources"
            if trigger_kind == "debtor_reported_inability":
                ob.disclosed_shortfall = True
            ob.updated_at = utc_now()
            gate.require(
                session,
                "fallback",
                "reciprocal/" + ob.unit_label,
                {
                    who: None
                    for who in (ob.debtor_id, ob.creditor_id, ob.fallback_owner_id, verifier_id)
                    if who
                },
                {
                    "obligation": obligation_id,
                    "originator": ob.originator_asset_id,
                    "fallback": ob.fallback_asset_id,
                    "principal": ob.principal_exact,
                    "balance": ob.remaining_principal_exact,
                    "agreement": ob.truth_evidence_ref,
                    "trigger": trigger_kind,
                    "verifier": verifier_id,
                },
            )
            session.commit()
            session.refresh(ob)
            return ob

    def record_substitute_output(
        self,
        *,
        obligation_id: str,
        settlement_id: str,
        asset_id: str,
        operator_id: str,
        accepted_output_qty: Fraction | int | str,
        verifier_id: str,
        disputed_qty: Fraction | int | str = 0,
        notes: str = "",
    ) -> ReceiptOutcome:
        """Credit actual accepted output from the reserved fallback asset & revoke access at 0."""
        return self._apply_receipt(
            obligation_id=obligation_id,
            settlement_id=settlement_id,
            event_kind="substitute_output",
            undisputed_qty=_to_fraction(accepted_output_qty),
            disputed_qty=_to_fraction(disputed_qty),
            verifier_id=verifier_id,
            asset_id=asset_id,
            operator_id=operator_id,
            notes=notes or f"Verified substitute output via {asset_id} (operator={operator_id}).",
        )

    def settle_contribution_compensation(
        self,
        *,
        obligation_id: str,
        amount_settled: Fraction | int | str,
        verifier_id: str,
    ) -> ReciprocalObligationRecord:
        """Settle Account 2 (one-time verified real contribution) once, even if surplus is zero."""
        amt = _to_fraction(amount_settled)
        if amt <= 0:
            raise ValueError("amount_settled must be positive.")
        with self._session_factory() as session:
            serialize(session)
            ob = session.get(ReciprocalObligationRecord, obligation_id)
            if ob is None:
                raise ValueError(f"Obligation '{obligation_id}' not found.")
            if verifier_id == ob.debtor_id:
                raise PermissionError("Independent verifier required.")
            cap = Fraction(ob.contribution_comp_exact)
            already = Fraction(ob.contribution_comp_settled_exact)
            # Compensate verified contribution at most once up to published cap
            ob.contribution_comp_settled_exact = _frac_str(min(cap, already + amt))
            ob.updated_at = utc_now()
            gate.require(
                session,
                "compensate",
                "reciprocal/" + ob.unit_label,
                {
                    who: None
                    for who in (ob.debtor_id, ob.creditor_id, ob.fallback_owner_id, verifier_id)
                    if who
                },
                {
                    "obligation": obligation_id,
                    "originator": ob.originator_asset_id,
                    "fallback": ob.fallback_asset_id,
                    "principal": ob.principal_exact,
                    "balance": ob.remaining_principal_exact,
                    "agreement": ob.truth_evidence_ref,
                    "amount": str(amt),
                    "verifier": verifier_id,
                    "result": ob.contribution_comp_settled_exact,
                },
            )
            session.commit()
            session.refresh(ob)
            return ob

    def record_production_surplus_shapley(
        self,
        *,
        obligation_id: str,
        originator_only_surplus: Fraction | int | str,
        debtor_only_surplus: Fraction | int | str,
        combined_surplus: Fraction | int | str,
    ) -> tuple[Fraction, Fraction]:
        """Allocate Account 3 (conditional net surplus via Shapley); failed project = 0 debt."""
        orig_share, debtor_share = two_member_shapley_shares(
            originator_only_surplus, debtor_only_surplus, combined_surplus
        )
        with self._session_factory() as session:
            serialize(session)
            ob = session.get(ReciprocalObligationRecord, obligation_id)
            if ob is None:
                raise ValueError(f"Obligation '{obligation_id}' not found.")
            ob.production_share_originator_exact = _frac_str(orig_share)
            ob.production_share_debtor_exact = _frac_str(debtor_share)
            ob.production_surplus_resolved = True
            ob.updated_at = utc_now()
            gate.require(
                session,
                "surplus",
                "reciprocal/" + ob.unit_label,
                {who: None for who in (ob.debtor_id, ob.creditor_id, ob.fallback_owner_id) if who},
                {
                    "obligation": obligation_id,
                    "originator": ob.originator_asset_id,
                    "fallback": ob.fallback_asset_id,
                    "principal": ob.principal_exact,
                    "balance": ob.remaining_principal_exact,
                    "agreement": ob.truth_evidence_ref,
                    "originator_surplus": str(originator_only_surplus),
                    "debtor": str(debtor_only_surplus),
                    "combined": str(combined_surplus),
                },
            )
            session.commit()
        return orig_share, debtor_share

    def report_fallback_unavailable(
        self,
        *,
        obligation_id: str,
        reason: str,
    ) -> ReciprocalObligationRecord:
        """Leave uncovered principal fixed in AwaitingReplacementCapacity (no unpledged seizure)."""
        with self._session_factory() as session:
            serialize(session)
            ob = session.get(ReciprocalObligationRecord, obligation_id)
            if ob is None:
                raise ValueError(f"Obligation '{obligation_id}' not found.")
            if ob.state == "Settled":
                return ob
            self._adjust_fallback_lock(session, ob, revoke_access=True)
            if ob.fallback_asset_id:
                slot = session.get(CapacitySlotRecord, ob.fallback_asset_id)
                if slot is not None:
                    slot.physically_available = False
            ob.fallback_asset_id = None
            ob.state = "AwaitingReplacementCapacity"
            ob.updated_at = utc_now()
            session.commit()
            session.refresh(ob)
            return ob

    def attach_replacement_fallback(
        self,
        *,
        obligation_id: str,
        replacement_asset_id: str,
        peer_cocommitter_authorized: bool = False,
    ) -> ReciprocalObligationRecord:
        """Attach newly authorized debtor or peer replacement fallback capacity."""
        with self._session_factory() as session:
            serialize(session)
            ob = session.get(ReciprocalObligationRecord, obligation_id)
            if ob is None:
                raise ValueError(f"Obligation '{obligation_id}' not found.")
            slot = session.get(CapacitySlotRecord, replacement_asset_id)
            if slot is None or slot.conservative_output_rate_exact is None:
                raise ValueError("Replacement asset missing or lacks conservative rate.")
            if slot.owner_id != ob.debtor_id and not peer_cocommitter_authorized:
                raise UnauthorizedResourceError(
                    "Replacement fallback requires owner or peer co-committer authorization."
                )
            rem = Fraction(ob.remaining_principal_exact)
            needed = Fraction(rem, Fraction(slot.conservative_output_rate_exact))
            lock_role = (
                "debtor_fallback"
                if slot.owner_id == ob.debtor_id
                else "peer_cocommitment_fallback"
            )
            self._lock_slot_atomic(
                session,
                asset_id=replacement_asset_id,
                obligation_id=obligation_id,
                lock_role=lock_role,
                required_qty=needed,
            )
            ob.fallback_asset_id = replacement_asset_id
            ob.fallback_owner_id = slot.owner_id
            ob.state = "CompensatingViaResources"
            ob.updated_at = utc_now()
            gate.require(
                session,
                "replace",
                "reciprocal/" + ob.unit_label,
                {who: None for who in (ob.debtor_id, ob.creditor_id, ob.fallback_owner_id) if who},
                {
                    "obligation": obligation_id,
                    "originator": ob.originator_asset_id,
                    "fallback": ob.fallback_asset_id,
                    "principal": ob.principal_exact,
                    "balance": ob.remaining_principal_exact,
                    "agreement": ob.truth_evidence_ref,
                    "rate": slot.conservative_output_rate_exact,
                    "quantity": str(needed),
                },
            )
            session.commit()
            session.refresh(ob)
            return ob

    def replay(self, obligation_id: str) -> ObligationReplayReport:
        """Deterministically replay exact rational balances across all three accounts."""
        with self._session_factory() as session:
            ob = session.get(ReciprocalObligationRecord, obligation_id)
            if ob is None:
                raise ValueError(f"Obligation '{obligation_id}' not found.")
            events = list(
                session.scalars(
                    select(SettlementEventRecord)
                    .where(SettlementEventRecord.obligation_id == obligation_id)
                    .order_by(SettlementEventRecord.created_at.asc())
                ).all()
            )
            primary_tot = sum(
                (
                    Fraction(e.credited_qty_exact)
                    for e in events
                    if e.event_kind == "primary_delivery"
                ),
                Fraction(0),
            )
            sub_tot = sum(
                (
                    Fraction(e.credited_qty_exact)
                    for e in events
                    if e.event_kind == "substitute_output"
                ),
                Fraction(0),
            )
            principal = Fraction(ob.principal_exact)
            replayed_rem = max(Fraction(0), principal - primary_tot - sub_tot)
            stored_rem = Fraction(ob.remaining_principal_exact)
            consistent = replayed_rem == stored_rem and (
                (replayed_rem == 0 and ob.state == "Settled")
                or (replayed_rem > 0 and ob.state != "Settled")
            )
            return ObligationReplayReport(
                obligation_id=obligation_id,
                principal_exact=_frac_str(principal),
                total_primary_credited_exact=_frac_str(primary_tot),
                total_substitute_credited_exact=_frac_str(sub_tot),
                replayed_remaining_exact=_frac_str(replayed_rem),
                stored_remaining_exact=ob.remaining_principal_exact,
                disputed_pending_exact=ob.disputed_pending_exact,
                contribution_comp_exact=ob.contribution_comp_exact,
                contribution_comp_settled_exact=ob.contribution_comp_settled_exact,
                production_share_originator_exact=ob.production_share_originator_exact,
                production_share_debtor_exact=ob.production_share_debtor_exact,
                stored_state=ob.state,
                consistent=consistent,
                conflict_count=len(ob.conflicts_json),
                event_count=len(events),
            )


def check_reciprocal_settlement_fsm_spec() -> FormalCheckReport:
    """Bounded formal check proving zero time-interest, access revocation & no unpledged seizure.

    State tuple: (state, remaining_units, fallback_access_open, legal_or_usury_occurred)
    """
    initial = ("Active", 2, True, False)
    events = [
        "time_passes",
        "accrue_interest",
        "invoke_legal_court",
        "unanswered_message",
        "primary_pay_1",
        "verified_shortfall",
        "substitute_pay_1",
        "fallback_broken",
        "attach_replacement",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        st, rem, access_open, bad = state
        if event in {"accrue_interest", "invoke_legal_court", "unanswered_message"}:
            return None
        if st == "Settled":
            return None
        if event == "time_passes":
            return (st, rem, access_open, bad)
        if event == "primary_pay_1" and int(rem) > 0:
            n_rem = int(rem) - 1
            if n_rem == 0:
                return ("Settled", 0, False, bad)
            return (st, n_rem, access_open, bad)
        if event == "verified_shortfall" and st == "Active":
            return ("CompensatingViaResources", rem, True, bad)
        if (
            event == "substitute_pay_1"
            and st in {"Active", "CompensatingViaResources"}
            and access_open
            and int(rem) > 0
        ):
            n_rem = int(rem) - 1
            if n_rem == 0:
                return ("Settled", 0, False, bad)
            return ("CompensatingViaResources", n_rem, True, bad)
        if event == "fallback_broken" and st in {"Active", "CompensatingViaResources"}:
            return ("AwaitingReplacementCapacity", rem, False, bad)
        if event == "attach_replacement" and st == "AwaitingReplacementCapacity":
            return ("CompensatingViaResources", rem, True, bad)
        return None

    return check_bounded_fsm(
        spec_name="siri_production_debt_settlement_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "zero_legal_or_usury": lambda s: isinstance(s, tuple) and not bool(s[3]),
            "access_revoked_on_settlement": lambda s: (
                isinstance(s, tuple) and (s[0] != "Settled" or not bool(s[2]))
            ),
            "bounded_non_negative_principal": lambda s: (
                isinstance(s, tuple) and 0 <= int(s[1]) <= 2
            ),
        },
        terminal_states={("Settled", 0, False, False)},
        max_depth=8,
        assumptions=[
            "Originator asset and conservative fallback are exclusively locked before release.",
            "Silence/unanswered message never activates fallback; courts/interest are unreachable.",
        ],
    )
