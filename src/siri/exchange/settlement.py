"""Write-side rules shared by the local node and the pool verifier."""

from __future__ import annotations

import time
from datetime import UTC
from fractions import Fraction
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from siri.crypto_gate import participation as gate
from siri.crypto_gate.exclusion import ProvenActorExcludedError
from siri.crypto_gate.participation import serialize as serialize
from siri.crypto_gate.primitives import SignedEnvelope, verify_signed_envelope
from siri.exchange.value import (
    PROFILES,
    RATES,
    Acceptance,
    Attestation,
    Fund,
    Order,
    Quote,
    Supply,
    digest,
    price,
    unit_rate,
)
from siri.provenance import utc_now
from siri.storage.models import (
    CapacitySlotRecord,
    CreditIdentityRecord,
    CreditOfferRecord,
    CreditOrderRecord,
    CreditProofRecord,
    PoolUnitRecord,
    ProvenExclusionRecord,
    SiriCreditAccountRecord,
    SiriCreditEntryRecord,
)


class CreditIntegrityViolation(PermissionError):
    """A credit operation lacks authorization, evidence, or sufficient backing."""


def verify_action(
    session: Session,
    action: str,
    context: str,
    members: set[str],
    terms: dict[str, Any],
    *,
    completion: tuple[str, str] | None = None,
    delivered: tuple[str, Fraction] | None = None,
    exposure: Fraction = Fraction(),
) -> None:
    keys = {m: identity(session, m).public_key_hex for m in members}
    gate.require(
        session, action, context, keys, terms, exposure, completion=completion, delivered=delivered
    )


def identity(session: Session, member: str) -> CreditIdentityRecord:
    rec = session.get(CreditIdentityRecord, member)
    if rec is None:
        raise CreditIntegrityViolation(f"No trusted public key for {member}")
    excluded = session.scalar(
        select(ProvenExclusionRecord).where(
            ProvenExclusionRecord.active.is_(True),
            or_(
                ProvenExclusionRecord.actor_id == member,
                ProvenExclusionRecord.actor_pubkey_hex == rec.public_key_hex,
            ),
        )
    )
    if excluded:
        raise ProvenActorExcludedError("Excluded identity")
    return rec


def authorize(
    session: Session, payload: dict[str, Any], approvals: list[SignedEnvelope], members: set[str]
) -> None:
    if len(approvals) != len(members) or {e.signer_id for e in approvals} != members:
        raise CreditIntegrityViolation("Missing or unexpected participant signature")
    for env in approvals:
        key = identity(session, env.signer_id).public_key_hex
        if env.payload_sha256 != digest(payload) or not verify_signed_envelope(env, key):
            raise CreditIntegrityViolation("Invalid signature or changed terms")


def review_role(session: Session, member: str, *, health: bool = False) -> None:
    role = identity(session, member).role
    if role != "health_reviewer" and (health or role != "reviewer"):
        raise CreditIntegrityViolation("A qualified independent reviewer is required")


def reserve_proof(session: Session, proof: str, entry: str) -> None:
    if session.get(CreditProofRecord, proof):
        raise CreditIntegrityViolation("Evidence or output already compensated")
    session.add(CreditProofRecord(digest=proof, entry_id=entry))
    session.flush()


def account(session: Session, member: str) -> SiriCreditAccountRecord:
    kind = "job_escrow" if member.startswith("escrow:") else "member_savings"
    row = session.get(SiriCreditAccountRecord, member)
    if not row:
        row = SiriCreditAccountRecord(account_id=member, account_kind=kind)
        session.add(row)
        session.flush()
    if row.account_kind != kind:
        raise CreditIntegrityViolation("Account kind mismatch")
    return row


def post(session: Session, **kwargs: Any) -> SiriCreditEntryRecord:
    """Only savings transfers can be posted outside the internal settlement functions."""
    if kwargs.get("kind") != "SpendSavings" or kwargs.get("resource") not in {
        "market",
        "transfer",
        "compute",
        "storage",
        "remedy",
    }:
        raise CreditIntegrityViolation("Invalid external posting")
    return _post(session, **kwargs)


def _post(
    session: Session,
    *,
    entry: str,
    kind: str,
    amount: Fraction,
    source: str | None,
    destination: str | None,
    resource: str,
    units: str,
    verifier: str,
    proof: dict[str, Any],
    asset: str | None = None,
    order: str | None = None,
    notes: str = "",
) -> SiriCreditEntryRecord:
    if (
        amount <= 0
        or source == destination
        or session.get(SiriCreditEntryRecord, entry) is not None
    ):
        raise CreditIntegrityViolation("Invalid transfer or conflicting receipt ID")
    if kind == "SpendSavings":
        if not source or not destination:
            raise CreditIntegrityViolation("Both transfer parties required")
        if resource not in {"market", "remedy"}:
            terms: dict[str, Any] = {
                "entry_id": entry,
                "entry_kind": kind,
                "from": source,
                "to": destination,
                "credits": str(amount),
                "notes": notes,
            }
            if resource != "transfer":
                terms.update(resource=resource, units=units)
            if "signature_hex" not in proof:
                raise CreditIntegrityViolation("Sender signature required")
            authorize(session, terms, [SignedEnvelope.model_validate(proof)], {source})
        else:
            if not order or ("debit" if resource == "market" else "authorization") not in proof:
                raise CreditIntegrityViolation("Signed marketplace authorization required")
            terms = {
                "entry": entry,
                "from": source,
                "to": destination,
                "amount": str(amount),
                "order": order,
                "units": units,
                "resource": resource,
                "proof": proof,
            }
        verify_action(
            session,
            kind,
            f"credits/{resource}",
            {source, destination},
            terms,
            exposure=amount if resource != "remedy" else Fraction(),
        )
    if source:
        sender = account(session, source)
        remaining = Fraction(sender.balance_exact) - amount
        if remaining < 0:
            raise CreditIntegrityViolation("Insufficient savings or escrow")
        sender.balance_exact = str(remaining)
    if destination:
        receiver = account(session, destination)
        receiver.balance_exact = str(Fraction(receiver.balance_exact) + amount)
        if kind == "VerifiedWorkEarnings":
            if resource == "storage":
                receiver.total_earned_storage_exact = str(
                    Fraction(receiver.total_earned_storage_exact) + amount
                )
            elif resource in PROFILES:
                receiver.total_earned_compute_exact = str(
                    Fraction(receiver.total_earned_compute_exact) + amount
                )
            elif resource in {"machine", "electricity"}:
                receiver.total_earned_physical_exact = str(
                    Fraction(receiver.total_earned_physical_exact) + amount
                )
    record = SiriCreditEntryRecord(
        entry_id=entry,
        entry_kind=kind,
        from_account_id=source,
        to_account_id=destination,
        credits_exact=str(amount),
        resource_kind=resource,
        work_units_exact=units,
        asset_id=asset,
        job_id=order,
        verifier_id=verifier,
        receipt_sha256=digest(proof),
        signed_receipt_json=proof,
        notes=notes,
    )
    session.add(record)
    session.flush()
    return record


def backing_balance(session: Session, asset: str) -> Fraction:
    rows = session.scalars(
        select(SiriCreditEntryRecord).where(SiriCreditEntryRecord.asset_id == asset)
    )
    return sum(
        (
            Fraction(r.credits_exact) * (1 if r.entry_kind == "LockRealBacking" else -1)
            for r in rows
        ),
        Fraction(),
    )


def backing(session: Session, signed: Attestation) -> SiriCreditEntryRecord:
    b = signed.backing
    review_role(session, b.reviewer)
    authorize(session, b.model_dump(), signed.signatures, {b.member_id, b.reviewer})
    prior = session.get(SiriCreditEntryRecord, b.entry_id)
    if prior and prior.receipt_sha256 == digest(signed.model_dump()):
        return prior
    slot = session.get(CapacitySlotRecord, b.asset_id, with_for_update=True)
    if (
        not slot
        or not slot.physically_available
        or slot.unit != b.unit
        or slot.asset_kind != b.asset_kind
        or slot.owner_id == b.reviewer
    ):
        raise CreditIntegrityViolation("Missing, unavailable or mismatched backing asset")
    qty = Fraction(b.quantity)
    amount = qty * unit_rate(slot.asset_kind, slot.unit)
    locked, total = Fraction(slot.reserved_exact), Fraction(slot.total_available_exact)
    if b.action == "lock":
        if slot.owner_id != b.member_id or total - locked < qty:
            raise CreditIntegrityViolation("Insufficient unreserved owner capacity")
        slot.reserved_exact = str(locked + qty)
    else:
        if min(locked, total) < qty or backing_balance(session, b.asset_id) < amount:
            raise CreditIntegrityViolation("Redemption exceeds this asset's credit backing")
        slot.reserved_exact = str(locked - qty)
        slot.total_available_exact = str(total - qty)
    verify_action(
        session,
        b.action,
        f"backing/{b.asset_kind}",
        {b.member_id, b.reviewer, slot.owner_id},
        {**b.model_dump(), "risk_units": str(amount)},
    )
    reserve_proof(session, b.evidence_sha256, b.entry_id)
    return _post(
        session,
        entry=b.entry_id,
        kind="LockRealBacking" if b.action == "lock" else "RedeemAndRetire",
        amount=amount,
        source=None if b.action == "lock" else b.member_id,
        destination=b.member_id if b.action == "lock" else None,
        resource=b.asset_kind,
        units=str(qty),
        asset=b.asset_id,
        verifier=b.reviewer,
        proof=signed.model_dump(),
    )


def publish(session: Session, signature: SignedEnvelope) -> None:
    offer = Supply.model_validate(signature.payload)
    authorize(session, offer.model_dump(), [signature], {offer.member})
    now = int(time.time())
    if offer.service not in RATES or not now < offer.valid_until <= now + 86400:
        raise ValueError("Supply offers must be for a supported service within 24 hours")
    verify_action(session, "offer", f"credits/{offer.service}", {offer.member}, offer.model_dump())
    session.merge(
        CreditOfferRecord(
            member_id=offer.member,
            service=offer.service,
            valid_until=offer.valid_until,
            signed_offer=signature.model_dump(),
        )
    )


def quote(session: Session, order: Order) -> Quote:
    # One vetted owner contributes at most one active supply signal per class.
    pending = session.scalar(
        select(func.count())
        .select_from(CreditOrderRecord)
        .where(CreditOrderRecord.state == "funded", CreditOrderRecord.service == order.service)
    )
    offers = session.scalars(
        select(CreditOfferRecord).where(
            CreditOfferRecord.valid_until > int(time.time()),
            CreditOfferRecord.service == order.service,
        )
    )
    available = 0
    for offer in offers:
        try:
            identity(session, offer.member_id)
        except ProvenActorExcludedError:
            continue
        available += 1
    return price(order, pending or 0, available)


def fund(session: Session, agreement: Fund) -> CreditOrderRecord:
    q = agreement.quote
    o = q.order
    review_role(session, o.reviewer, health=o.purpose == "health")
    authorize(session, q.model_dump(), agreement.signatures, {o.sponsor, o.provider, o.beneficiary})
    prior = session.get(CreditOrderRecord, o.order_id)
    if prior and prior.terms == agreement.model_dump():
        return prior
    if prior or session.scalar(
        select(CreditOrderRecord).where(CreditOrderRecord.need_sha256 == o.need_sha256)
    ):
        raise CreditIntegrityViolation("Need or order already registered")
    if o.unit_id and (
        session.get(PoolUnitRecord, o.unit_id)
        or session.scalar(select(CreditOrderRecord).where(CreditOrderRecord.unit_id == o.unit_id))
    ):
        raise CreditIntegrityViolation("Fund each pool unit once before dispatch")
    if o.task_sha256 and any(
        get_quote(other).order.task_sha256 == o.task_sha256
        for other in session.scalars(
            select(CreditOrderRecord).where(
                CreditOrderRecord.unit_id.is_not(None), CreditOrderRecord.state == "funded"
            )
        )
    ):
        raise CreditIntegrityViolation("Task already funded")
    if o.task_sha256 and session.get(CreditProofRecord, o.task_sha256):
        raise CreditIntegrityViolation("Task already compensated")
    if q != quote(session, o):
        raise CreditIntegrityViolation("Quote is stale or modified. Obtain fresh signatures")
    verify_action(
        session,
        "fund",
        f"credits/{o.service}/{o.purpose}",
        {o.provider, o.beneficiary, o.reviewer, o.sponsor},
        {**q.model_dump(), "risk_units": q.total},
    )
    _post(
        session,
        entry="fund:" + o.order_id,
        kind="FundJobEscrow",
        amount=Fraction(q.total),
        source=o.sponsor,
        destination="escrow:" + o.order_id,
        resource=o.service,
        units="0",
        verifier=o.sponsor,
        proof=agreement.model_dump(),
        order=o.order_id,
    )
    row = CreditOrderRecord(
        order_id=o.order_id,
        unit_id=o.unit_id,
        terms=agreement.model_dump(),
        service=o.service,
        state="funded",
        need_sha256=o.need_sha256,
        opened_at=utc_now(),
    )
    session.add(row)
    return row


def get_quote(row: CreditOrderRecord) -> Quote:
    return Fund.model_validate(row.terms).quote


def settle(
    session: Session, row: CreditOrderRecord, signed: Acceptance, unit: PoolUnitRecord | None = None
) -> None:
    if row.state == "paid" and row.receipt == signed.model_dump():
        return
    if row.state != "funded":
        raise CreditIntegrityViolation("Order is closed")
    q = get_quote(row)
    o, d = q.order, signed.delivery
    d.check_for(q)
    start = int(row.opened_at.replace(tzinfo=UTC).timestamp() * 1000)
    if d.usage and d.usage.started_ms < start:
        raise CreditIntegrityViolation("Usage predates funding")
    if o.unit_id:
        if (
            not unit
            or unit.unit_id != o.unit_id
            or unit.job_id != o.job_id
            or unit.state != "Verified"
            or unit.verified_by_owner_id != o.reviewer
            or unit.submitted_by_owner_id != o.provider
            or not unit.accepted_result_json
            or d.lease_generation != unit.lease_generation
            or digest(unit.accepted_result_json) != d.output_sha256
        ):
            raise CreditIntegrityViolation("Verification must match lease, parties and result")
        energy = unit.accepted_result_json.get("energy_measurement")
        if isinstance(energy, dict) and energy.get("measured") is True:
            raw = energy.get("energy_wh")
            if not isinstance(raw, (int, float)) or round(raw * 1000) != (
                d.meter.device_mwh if d.meter else d.energy_mwh
            ):
                raise CreditIntegrityViolation("Receipt does not reconcile with worker energy")
    review_role(session, o.reviewer, health=o.purpose == "health")
    identity(session, o.sponsor)
    members = {o.reviewer, o.provider, o.beneficiary}
    if d.meter:
        if (
            d.meter.operator in members | {o.sponsor}
            or identity(session, d.meter.operator).role != "meter"
            or d.meter.start_ms < start
        ):
            raise CreditIntegrityViolation("Independent trusted meter required")
        if d.usage and (d.usage.started_ms, d.usage.ended_ms) != (d.meter.start_ms, d.meter.end_ms):
            raise CreditIntegrityViolation("Usage and meter windows must match")
        if unit and d.meter.device != unit.submitted_by_device_id:
            raise CreditIntegrityViolation("Meter must identify the executing device")
        for record in session.scalars(
            select(CreditOrderRecord).where(CreditOrderRecord.state == "paid")
        ):
            old = Acceptance.model_validate(record.receipt).delivery.meter
            if (
                old
                and old.instrument == d.meter.instrument
                and old.start_ms < d.meter.end_ms
                and d.meter.start_ms < old.end_ms
            ):
                raise CreditIntegrityViolation("Meter interval overlaps an existing receipt")
        members.add(d.meter.operator)
        reserve_proof(
            session,
            digest(
                {
                    "instrument": d.meter.instrument,
                    "start_ms": d.meter.start_ms,
                    "end_ms": d.meter.end_ms,
                }
            ),
            "pay:" + o.order_id,
        )
    authorize(session, d.model_dump(), signed.signatures, members)
    verify_action(
        session,
        "settle",
        f"credits/{o.service}/{o.purpose}",
        members | {o.sponsor},
        {**d.model_dump(), "risk_units": str(q.reward)},
        delivered=(o.beneficiary, Fraction(q.reward)),
        completion=(o.provider, digest({"order": o.order_id})),
    )
    key = "pay:" + o.order_id
    if d.usage:
        reserve_proof(session, digest({"provider": o.provider, "usage": d.usage.model_dump()}), key)
    # A repeated task cannot earn more by varying timing or energy metadata.
    if o.task_sha256:
        reserve_proof(session, o.task_sha256, key)
        reserve_proof(session, digest({"task": o.task_sha256, "result": d.output_sha256}), key)
    else:
        reserve_proof(session, d.output_sha256, key)
    reserve_proof(session, d.evidence_sha256, key)
    for member, amount, service, entry, qty in (
        (o.provider, q.reward, o.service, key, str(d.quantity)),
        (o.reviewer, q.review, "verification", "review:" + o.order_id, "1"),
    ):
        _post(
            session,
            entry=entry,
            kind="VerifiedWorkEarnings",
            amount=Fraction(amount),
            source="escrow:" + o.order_id,
            destination=member,
            resource=service,
            units=qty,
            verifier=o.reviewer,
            proof=signed.model_dump(),
            order=o.order_id,
        )
    row.state = "paid"
    row.receipt = signed.model_dump()


def refund(session: Session, row: CreditOrderRecord, proof: dict[str, Any]) -> None:
    q = get_quote(row)
    o = q.order
    if row.state != "funded":
        raise CreditIntegrityViolation("Order already closed")
    verify_action(
        session,
        "refund",
        f"credits/{o.service}/{o.purpose}",
        {o.sponsor, o.provider},
        {"quote": digest(q.model_dump()), "proof": proof, "risk_units": q.total},
    )
    _post(
        session,
        entry="refund:" + o.order_id,
        kind="RefundEscrow",
        amount=Fraction(q.total),
        source="escrow:" + o.order_id,
        destination=o.sponsor,
        resource=o.service,
        units="0",
        verifier=o.sponsor,
        proof=proof,
        order=o.order_id,
    )
    row.state = "cancelled"
    row.receipt = proof


def check_evidence(session: Session, e: SiriCreditEntryRecord) -> bool:
    """Replay historical terms against pinned keys, independent of later exclusions."""
    payload = e.signed_receipt_json
    if not payload or digest(payload) != e.receipt_sha256:
        return False

    def authentic(data: dict[str, Any], envelopes: list[SignedEnvelope], actors: set[str]) -> bool:
        if len(actors) != len(envelopes) or {sig.signer_id for sig in envelopes} != actors:
            return False
        for sig in envelopes:
            pinned = session.get(CreditIdentityRecord, sig.signer_id)
            if (
                not pinned
                or sig.payload_sha256 != digest(data)
                or not verify_signed_envelope(sig, pinned.public_key_hex)
            ):
                return False
        return True

    if e.asset_id is not None:
        att = Attestation.model_validate(payload)
        b = att.backing
        slot = session.get(CapacitySlotRecord, e.asset_id)
        if not slot or (slot.asset_kind, slot.unit) != (b.asset_kind, b.unit):
            return False
        locking = b.action == "lock"
        return (
            b.asset_id == e.asset_id
            and b.entry_id == e.entry_id
            and ("LockRealBacking" if locking else "RedeemAndRetire") == e.entry_kind
            and b.member_id == (e.to_account_id if locking else e.from_account_id)
            and (not locking or slot.owner_id == b.member_id)
            and b.reviewer == e.verifier_id
            and Fraction(b.quantity) * unit_rate(b.asset_kind, b.unit) == Fraction(e.credits_exact)
            and authentic(b.model_dump(), att.signatures, {b.reviewer, b.member_id})
        )
    if e.entry_kind in {"VerifiedWorkEarnings", "FundJobEscrow", "RefundEscrow"}:
        if not e.job_id:
            return False
        row = session.get(CreditOrderRecord, e.job_id)
        if not row:
            return False
        funded = Fund.model_validate(row.terms)
        q = funded.quote
        o = q.order
        if (
            q != price(o, q.pending, q.available)
            or o.order_id != e.job_id
            or not authentic(
                q.model_dump(), funded.signatures, {o.provider, o.beneficiary, o.sponsor}
            )
        ):
            return False
        escrow = "escrow:" + o.order_id
        if e.entry_kind == "FundJobEscrow":
            return (
                payload == row.terms
                and e.to_account_id == escrow
                and e.from_account_id == o.sponsor
                and e.credits_exact == q.total
            )
        if e.entry_kind == "RefundEscrow":
            return (
                row.state == "cancelled"
                and payload == row.receipt
                and e.from_account_id == escrow
                and e.to_account_id == o.sponsor
                and e.credits_exact == q.total
            )
        accepted = Acceptance.model_validate(payload)
        d = accepted.delivery
        d.check_for(q)
        actors = {o.provider, o.reviewer, o.beneficiary}
        if d.meter:
            actors.add(d.meter.operator)
        reviewer = e.resource_kind == "verification"
        return (
            row.state == "paid"
            and payload == row.receipt
            and e.from_account_id == escrow
            and e.verifier_id == o.reviewer
            and e.to_account_id == (o.reviewer if reviewer else o.provider)
            and e.credits_exact == (q.review if reviewer else q.reward)
            and e.work_units_exact == ("1" if reviewer else str(o.quantity))
            and e.resource_kind == ("verification" if reviewer else o.service)
            and authentic(d.model_dump(), accepted.signatures, actors)
        )
    if e.entry_kind != "SpendSavings" or not e.from_account_id or not e.to_account_id:
        return False
    if e.resource_kind not in {"market", "remedy"}:
        terms: dict[str, Any] = {
            "entry_id": e.entry_id,
            "entry_kind": e.entry_kind,
            "from": e.from_account_id,
            "to": e.to_account_id,
            "credits": e.credits_exact,
            "notes": e.notes,
        }
        if e.resource_kind != "transfer":
            terms.update(resource=e.resource_kind, units=e.work_units_exact)
        if not authentic(terms, [SignedEnvelope.model_validate(payload)], {e.from_account_id}):
            return False
    else:
        terms = {
            "entry": e.entry_id,
            "from": e.from_account_id,
            "to": e.to_account_id,
            "amount": e.credits_exact,
            "order": e.job_id,
            "units": e.work_units_exact,
            "resource": e.resource_kind,
            "proof": payload,
        }
    return gate.audited(
        session,
        e.entry_kind,
        f"credits/{e.resource_kind}",
        {e.from_account_id, e.to_account_id},
        terms,
        Fraction(e.credits_exact) if e.resource_kind != "remedy" else Fraction(),
    )
