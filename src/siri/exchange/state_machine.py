"""Executable Production-Backed Transaction State Machine with anti-usury & replay checks."""

from __future__ import annotations

import json
import uuid
from collections.abc import Hashable
from fractions import Fraction
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate import participation as gate
from siri.exchange.schema import (
    CapacityReservation,
    MemberCommitmentRecord,
    ReceiptConfirmation,
    SettlementReproduction,
    SupplementalClaim,
    TransactionValuation,
    WorkEvidence,
)
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import sha256_bytes, utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import (
    ExchangeEventRecord,
    ExchangeEvidenceUseRecord,
    ExchangeTransactionRecord,
)

_ALLOWED_SUPPLEMENTAL_KINDS = {
    "storage_provided",
    "capacity_reserved",
    "maintenance_performed",
    "additional_delivery",
}


class UsuryGuardViolation(PermissionError):
    """Raised when an outstanding claim attempts to grow solely from elapsed time."""


class EvidenceReuseError(ValueError):
    """Raised when fulfillment evidence is reused across transactions (double-counting guard)."""


def _compute_settlement_values(
    *,
    tx_id: str,
    committed_qty: float,
    delivered_qty: float,
    base_value: float,
    supplemental_claims: list[dict[str, Any]],
) -> tuple[float, str]:
    """Deterministic settlement formula reproducible by any independent verifier."""
    if committed_qty <= 0.0:
        raise ValueError("committed_qty must be positive.")
    delivery_ratio = min(1.0, max(0.0, delivered_qty / committed_qty))
    substantiated_extra = sum(
        float(c["additional_value_units"])
        for c in supplemental_claims
        if c.get("contribution_kind") in _ALLOWED_SUPPLEMENTAL_KINDS
    )
    settled = round(base_value * delivery_ratio + substantiated_extra, 4)
    canonical = json.dumps(
        {
            "tx_id": tx_id,
            "committed_qty": committed_qty,
            "delivered_qty": delivered_qty,
            "base_value": base_value,
            "supplemental_claims": supplemental_claims,
            "settled_value_units": settled,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return settled, sha256_bytes(canonical)


class TransactionEngine:
    """Durable, anti-usury, anti-double-counting community trade & settlement state machine."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)

    def _log(
        self,
        session: Session,
        *,
        tx_id: str,
        actor_id: str,
        event_type: str,
        from_state: str | None,
        to_state: str | None,
        reason: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        session.add(
            ExchangeEventRecord(
                event_id=f"xev-{uuid.uuid4().hex[:12]}",
                tx_id=tx_id,
                actor_id=actor_id,
                event_type=event_type,
                from_state=from_state,
                to_state=to_state,
                reason=reason,
                details_json=details or {},
                created_at=utc_now(),
            )
        )

    def _claim_evidence_uniquely(
        self,
        session: Session,
        *,
        evidence_id: str,
        tx_id: str,
        kind: str,
    ) -> None:
        """Bind each evidence_id globally to one transaction to prevent double counting."""
        existing = session.get(ExchangeEvidenceUseRecord, evidence_id)
        if existing is not None:
            raise EvidenceReuseError(
                f"Evidence '{evidence_id}' was already used by transaction '{existing.tx_id}'; "
                "double counting across transactions is forbidden."
            )
        session.add(
            ExchangeEvidenceUseRecord(
                evidence_id=evidence_id,
                tx_id=tx_id,
                kind=kind,
                recorded_at=utc_now(),
            )
        )

    def propose_transaction(
        self,
        *,
        tx_id: str,
        provider_id: str,
        recipient_id: str,
        activity_context: str,
        committed_quantity: float,
        unit: str,
        valuation: TransactionValuation,
    ) -> ExchangeTransactionRecord:
        """Create a voluntary production-backed trade proposal grounded in explicit valuation."""
        if provider_id == recipient_id:
            raise ValueError("Provider and recipient must be distinct consenting participants.")
        if committed_quantity <= 0.0:
            raise ValueError("committed_quantity must be positive.")
        if valuation.claimed_value_units > valuation.recipient_marginal_benefit_units:
            raise ValueError(
                "Claimed value exceeds recipient's declared marginal benefit; "
                "re-price or decline trade."
            )

        with self._session_factory() as session:
            rec = ExchangeTransactionRecord(
                tx_id=tx_id,
                provider_id=provider_id,
                recipient_id=recipient_id,
                activity_context=activity_context,
                state="Proposed",
                committed_quantity=committed_quantity,
                unit=unit,
                base_agreed_value_units=valuation.claimed_value_units,
                valuation_json=valuation.model_dump(),
            )
            session.add(rec)
            self._log(
                session,
                tx_id=tx_id,
                actor_id=provider_id,
                event_type="transaction_proposed",
                from_state=None,
                to_state="Proposed",
                reason=f"Committed {committed_quantity} {unit} in '{activity_context}'.",
            )
            session.commit()
            session.refresh(rec)
            return rec

    def authorize(self, *, tx_id: str, party_id: str) -> ExchangeTransactionRecord:
        """Record voluntary consent from provider or recipient; both required before reserving."""
        with self._session_factory() as session:
            gate.serialize(session)
            rec = session.get(ExchangeTransactionRecord, tx_id)
            if rec is None:
                raise ValueError(f"Transaction '{tx_id}' not found.")
            if rec.state not in {"Proposed", "Authorized"}:
                raise ValueError(f"Cannot authorize transaction in state '{rec.state}'.")

            if party_id == rec.provider_id:
                rec.provider_authorized = True
            elif party_id == rec.recipient_id:
                rec.recipient_authorized = True
            else:
                raise PermissionError(
                    f"Actor '{party_id}' is neither provider nor recipient of '{tx_id}'."
                )

            old_state = rec.state
            if rec.provider_authorized and rec.recipient_authorized:
                rec.state = "Authorized"
            rec.updated_at = utc_now()
            self._log(
                session,
                tx_id=tx_id,
                actor_id=party_id,
                event_type="party_authorized",
                from_state=old_state,
                to_state=rec.state,
            )
            gate.require(
                session,
                "consent",
                "trade/" + rec.activity_context,
                {rec.provider_id: None, rec.recipient_id: None},
                {
                    "tx": tx_id,
                    "quantity": rec.committed_quantity,
                    "unit": rec.unit,
                    "valuation": rec.valuation_json,
                    "claims": rec.supplemental_claims_json,
                    "actor": party_id,
                },
                exposure=Fraction(str(rec.base_agreed_value_units)),
            )
            session.commit()
            session.refresh(rec)
            return rec

    def reserve_capacity(
        self,
        *,
        tx_id: str,
        reservation: CapacityReservation,
    ) -> ExchangeTransactionRecord:
        """Record actual capacity reserved under owner authorization."""
        with self._session_factory() as session:
            gate.serialize(session)
            rec = session.get(ExchangeTransactionRecord, tx_id)
            if rec is None:
                raise ValueError(f"Transaction '{tx_id}' not found.")
            if rec.state != "Authorized":
                raise PermissionError(
                    "Mutual authorization required before reserving capacity "
                    f"(state='{rec.state}')."
                )
            self._claim_evidence_uniquely(
                session,
                evidence_id=reservation.reservation_id,
                tx_id=tx_id,
                kind="capacity_reservation",
            )
            rec.reservation_json = reservation.model_dump()
            rec.state = "CapacityReserved"
            rec.updated_at = utc_now()
            self._log(
                session,
                tx_id=tx_id,
                actor_id=reservation.owner_authorized_by,
                event_type="capacity_reserved",
                from_state="Authorized",
                to_state="CapacityReserved",
                details=reservation.model_dump(),
            )
            gate.require(
                session,
                "reserve",
                "trade/" + rec.activity_context,
                {rec.provider_id: None, rec.recipient_id: None},
                {
                    "tx": tx_id,
                    "quantity": rec.committed_quantity,
                    "unit": rec.unit,
                    "valuation": rec.valuation_json,
                    "claims": rec.supplemental_claims_json,
                    "reserve": reservation.model_dump(),
                },
                exposure=Fraction(str(rec.base_agreed_value_units)),
            )
            session.commit()
            session.refresh(rec)
            return rec

    def record_work_evidence(
        self,
        *,
        tx_id: str,
        evidence: WorkEvidence,
    ) -> ExchangeTransactionRecord:
        """Attach transaction-specific evidence of work performed (blocks evidence reuse)."""
        if evidence.tx_id != tx_id:
            raise ValueError("Work evidence tx_id must match target transaction.")
        with self._session_factory() as session:
            gate.serialize(session)
            rec = session.get(ExchangeTransactionRecord, tx_id)
            if rec is None:
                raise ValueError(f"Transaction '{tx_id}' not found.")
            if rec.state not in {"CapacityReserved", "WorkSubmitted", "PartiallyFulfilled"}:
                raise ValueError(f"Cannot submit work evidence from state '{rec.state}'.")

            self._claim_evidence_uniquely(
                session,
                evidence_id=evidence.evidence_id,
                tx_id=tx_id,
                kind="work_evidence",
            )
            old_state = rec.state
            items = list(rec.work_evidence_json)
            items.append(evidence.model_dump())
            rec.work_evidence_json = items
            rec.state = "WorkSubmitted"
            rec.updated_at = utc_now()
            self._log(
                session,
                tx_id=tx_id,
                actor_id=evidence.observer_id,
                event_type="work_evidence_recorded",
                from_state=old_state,
                to_state="WorkSubmitted",
                details=evidence.model_dump(),
            )
            gate.require(
                session,
                "work_evidence",
                "trade/" + rec.activity_context,
                {rec.provider_id: None, rec.recipient_id: None, evidence.observer_id: None},
                {
                    "tx": tx_id,
                    "quantity": rec.committed_quantity,
                    "unit": rec.unit,
                    "evidence": evidence.model_dump(),
                    "reservations": rec.reservation_json,
                },
            )
            session.commit()
            session.refresh(rec)
            return rec

    def add_supplemental_claim(
        self,
        *,
        tx_id: str,
        claim: SupplementalClaim,
        actor_id: str,
    ) -> ExchangeTransactionRecord:
        """Anti-usury guard: block time-only claim growth; require substantiated contribution."""
        if claim.contribution_kind not in _ALLOWED_SUPPLEMENTAL_KINDS:
            raise UsuryGuardViolation(
                f"Anti-usury guard rejected '{claim.contribution_kind}': an outstanding claim "
                "cannot grow solely because time passes. Identify and substantiate actual ongoing "
                "storage, reserved capacity, maintenance, or additional delivery."
            )
        if not claim.evidence_id.strip():
            raise UsuryGuardViolation(
                "Anti-usury guard rejected unsubstantiated supplemental claim: "
                "evidence_id required."
            )
        if claim.opportunity_cost_basis_units <= 0.0:
            raise UsuryGuardViolation(
                "Supplemental contribution must substantiate positive opportunity-cost basis."
            )

        with self._session_factory() as session:
            gate.serialize(session)
            rec = session.get(ExchangeTransactionRecord, tx_id)
            if rec is None:
                raise ValueError(f"Transaction '{tx_id}' not found.")
            if rec.state in {"Settled", "Cancelled"}:
                raise ValueError(f"Cannot add supplemental claim in terminal state '{rec.state}'.")

            self._claim_evidence_uniquely(
                session,
                evidence_id=claim.evidence_id,
                tx_id=tx_id,
                kind=f"supplemental:{claim.contribution_kind}",
            )
            claims = list(rec.supplemental_claims_json)
            claims.append(claim.model_dump())
            rec.supplemental_claims_json = claims
            rec.supplemental_substantiated_value_units = round(
                rec.supplemental_substantiated_value_units + claim.additional_value_units, 4
            )
            rec.updated_at = utc_now()
            self._log(
                session,
                tx_id=tx_id,
                actor_id=actor_id,
                event_type="supplemental_contribution_substantiated",
                from_state=rec.state,
                to_state=rec.state,
                reason=claim.description,
                details=claim.model_dump(),
            )
            gate.require(
                session,
                "supplement",
                "trade/" + rec.activity_context,
                {rec.provider_id: None, rec.recipient_id: None},
                {
                    "tx": tx_id,
                    "quantity": rec.committed_quantity,
                    "unit": rec.unit,
                    "valuation": rec.valuation_json,
                    "claims": rec.supplemental_claims_json,
                    "actor": actor_id,
                    "claim": claim.model_dump(),
                },
                exposure=Fraction(str(rec.base_agreed_value_units)),
            )
            session.commit()
            session.refresh(rec)
            return rec

    def record_receipt_and_settle(
        self,
        *,
        tx_id: str,
        receipt: ReceiptConfirmation,
        idempotency_key: str,
        voluntary_disclosure: bool = False,
    ) -> ExchangeTransactionRecord:
        """Record recipient outcome idempotently -> Settled, PartiallyFulfilled, or Disputed."""
        with self._session_factory() as session:
            gate.serialize(session)
            rec = session.get(ExchangeTransactionRecord, tx_id)
            if rec is None:
                raise ValueError(f"Transaction '{tx_id}' not found.")
            if receipt.confirmed_by != rec.recipient_id:
                raise PermissionError("Receipt confirmation must come from the recipient.")

            # Idempotent retry guard: prevent double counting on repeated delivery
            if idempotency_key in rec.idempotency_keys_json:
                return rec

            if rec.state == "Settled":
                raise ValueError("Transaction is already Settled; cannot double-settle.")
            if rec.state not in {"WorkSubmitted", "PartiallyFulfilled"}:
                raise ValueError(
                    f"Work evidence must be submitted before settlement (state='{rec.state}')."
                )

            old_state = rec.state
            keys = list(rec.idempotency_keys_json)
            keys.append(idempotency_key)
            rec.idempotency_keys_json = keys
            rec.receipt_json = receipt.model_dump()
            if voluntary_disclosure:
                rec.failure_disclosed_voluntarily = True

            if not receipt.accepted:
                disputes = list(rec.disputes_json)
                disputes.append(receipt.model_dump())
                rec.disputes_json = disputes
                rec.state = "Disputed"
                self._log(
                    session,
                    tx_id=tx_id,
                    actor_id=receipt.confirmed_by,
                    event_type="transaction_disputed",
                    from_state=old_state,
                    to_state="Disputed",
                    reason=receipt.notes or "Recipient disputed fulfillment.",
                )
            else:
                new_delivered = round(rec.delivered_quantity + receipt.received_quantity, 6)
                rec.delivered_quantity = min(rec.committed_quantity, new_delivered)
                settled_val, sha = _compute_settlement_values(
                    tx_id=tx_id,
                    committed_qty=rec.committed_quantity,
                    delivered_qty=rec.delivered_quantity,
                    base_value=rec.base_agreed_value_units,
                    supplemental_claims=list(rec.supplemental_claims_json),
                )
                rec.settled_value_units = settled_val
                rec.settlement_sha256 = sha

                if rec.delivered_quantity + 1e-9 >= rec.committed_quantity:
                    if old_state == "PartiallyFulfilled":
                        rec.failure_remedied = True
                    rec.state = "Settled"
                    ev_type = "transaction_settled"
                else:
                    rec.state = "PartiallyFulfilled"
                    ev_type = "transaction_partially_fulfilled"

                self._log(
                    session,
                    tx_id=tx_id,
                    actor_id=receipt.confirmed_by,
                    event_type=ev_type,
                    from_state=old_state,
                    to_state=rec.state,
                    details={
                        "delivered_quantity": rec.delivered_quantity,
                        "settled_value_units": settled_val,
                        "settlement_sha256": sha,
                    },
                )

            rec.updated_at = utc_now()
            gate.require(
                session,
                "receipt",
                "trade/" + rec.activity_context,
                {rec.provider_id: None, rec.recipient_id: None},
                {
                    "tx": tx_id,
                    "quantity": rec.committed_quantity,
                    "unit": rec.unit,
                    "valuation": rec.valuation_json,
                    "claims": rec.supplemental_claims_json,
                    "receipt": receipt.model_dump(),
                    "disclosed": voluntary_disclosure,
                    "work": rec.work_evidence_json,
                    "reservations": rec.reservation_json,
                    "settled": rec.settlement_sha256,
                    "risk_units": str(rec.base_agreed_value_units),
                },
                delivered=(rec.recipient_id, Fraction(str(rec.base_agreed_value_units))),
                completion=(rec.provider_id, gate.digest({"tx": tx_id}))
                if rec.state == "Settled"
                else None,
                dispute=(rec.provider_id, gate.digest({"tx": tx_id}))
                if rec.state == "Disputed"
                else None,
            )
            session.commit()
            session.refresh(rec)
            return rec

    def reproduce_settlement(
        self,
        *,
        tx_id: str,
        verifier_id: str,
    ) -> SettlementReproduction:
        """Independently reproduce a settlement from stored rules, evidence & receipts."""
        with self._session_factory() as session:
            rec = session.get(ExchangeTransactionRecord, tx_id)
            if rec is None:
                raise ValueError(f"Transaction '{tx_id}' not found.")
            if verifier_id in {rec.provider_id, rec.recipient_id}:
                raise PermissionError(
                    "Independent verifier must be distinct from both provider and recipient."
                )

            reproduced_val, reproduced_sha = _compute_settlement_values(
                tx_id=rec.tx_id,
                committed_qty=rec.committed_quantity,
                delivered_qty=rec.delivered_quantity,
                base_value=rec.base_agreed_value_units,
                supplemental_claims=list(rec.supplemental_claims_json),
            )
            matches = (
                abs(reproduced_val - rec.settled_value_units) < 1e-6
                and reproduced_sha == rec.settlement_sha256
            )
            return SettlementReproduction(
                tx_id=rec.tx_id,
                verifier_id=verifier_id,
                stored_settled_value_units=rec.settled_value_units,
                reproduced_settled_value_units=reproduced_val,
                stored_settlement_sha256=rec.settlement_sha256,
                reproduced_settlement_sha256=reproduced_sha,
                matches=matches,
                notes=(
                    "Independent reproduction matched ledger settlement hash."
                    if matches
                    else "MISMATCH between reproduced settlement and stored ledger record."
                ),
            )

    def get_member_commitment_record(
        self,
        *,
        member_id: str,
        activity_context: str,
    ) -> MemberCommitmentRecord:
        """Summarize context-scoped commitment reliability to inform confidence in new promises."""
        with self._session_factory() as session:
            stmt = select(ExchangeTransactionRecord).where(
                ExchangeTransactionRecord.provider_id == member_id,
                ExchangeTransactionRecord.activity_context == activity_context,
                ExchangeTransactionRecord.state.in_(["Settled", "PartiallyFulfilled", "Disputed"]),
            )
            rows = list(session.scalars(stmt).all())
            total = len(rows)
            fulfilled = sum(1 for r in rows if r.state == "Settled")
            partial = sum(1 for r in rows if r.state == "PartiallyFulfilled")
            disputed = sum(1 for r in rows if r.state == "Disputed")
            disclosed = sum(1 for r in rows if r.failure_disclosed_voluntarily)
            remedied = sum(1 for r in rows if r.failure_remedied)
            return MemberCommitmentRecord(
                member_id=member_id,
                activity_context=activity_context,
                commitments_total=total,
                fulfilled_count=fulfilled,
                partially_fulfilled_count=partial,
                disputed_count=disputed,
                voluntary_disclosures=disclosed,
                remedied_failures=remedied,
                fulfillment_rate=round(fulfilled / total, 4) if total > 0 else None,
            )


def check_transaction_state_machine_spec() -> FormalCheckReport:
    """Bounded model check proving anti-usury, mutual-consent, and single-settlement invariants.

    State tuple: (tx_state, both_authorized, time_only_claim_accepted, settled_count)
    """
    initial = ("Proposed", False, False, 0)
    events = [
        "authorize_both",
        "reserve_capacity",
        "submit_work",
        "claim_time_only_interest",
        "claim_verified_storage",
        "settle_full",
        "settle_partial",
        "dispute",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        tx_s, auth, usury_acc, settled_n = state

        if event == "claim_time_only_interest":
            # Mechanically disallowed in EVERY state (anti-usury invariant)
            return None
        if tx_s in {"Settled", "Disputed"}:
            return None
        if event == "authorize_both" and tx_s == "Proposed":
            return ("Authorized", True, usury_acc, settled_n)
        if event == "reserve_capacity" and tx_s == "Authorized" and auth:
            return ("CapacityReserved", auth, usury_acc, settled_n)
        if event == "submit_work" and tx_s in {"CapacityReserved", "PartiallyFulfilled"}:
            return ("WorkSubmitted", auth, usury_acc, settled_n)
        if event == "claim_verified_storage" and tx_s in {
            "CapacityReserved",
            "WorkSubmitted",
            "PartiallyFulfilled",
        }:
            return (tx_s, auth, usury_acc, settled_n)
        if event == "settle_full" and tx_s == "WorkSubmitted":
            return ("Settled", auth, usury_acc, settled_n + 1)
        if event == "settle_partial" and tx_s == "WorkSubmitted":
            return ("PartiallyFulfilled", auth, usury_acc, settled_n)
        if event == "dispute" and tx_s == "WorkSubmitted":
            return ("Disputed", auth, usury_acc, settled_n)
        return None

    return check_bounded_fsm(
        spec_name="siri_production_exchange_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "zero_time_only_usury": lambda s: isinstance(s, tuple) and not bool(s[2]),
            "at_most_one_final_settlement": lambda s: isinstance(s, tuple) and int(s[3]) <= 1,
            "reserved_requires_mutual_auth": lambda s: (
                isinstance(s, tuple)
                and (s[0] == "Proposed" or bool(s[1]))
            ),
        },
        terminal_states={
            ("Settled", True, False, 1),
            ("Disputed", True, False, 0),
        },
        max_depth=10,
        assumptions=[
            "Both counterparties consent voluntarily prior to reservation.",
            "Time-only claim growth is rejected by the transition guard in all states.",
        ],
    )
