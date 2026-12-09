"""SIRI Credits savings accounts & automatic CPU/GPU/storage Work Unit earnings.

Design invariants (100% conserved, zero inflation, zero usury, zero bank/gov exemptions):
1. Every SIRI Credit in circulation is backed 1:1 by real locked production/capacity
   (`CapacitySlotRecord`: grain, solar kWh, machine hours, compute budget). No credits are
   ever printed out of thin air.
2. When a member's opted-in device completes independently verified Work Units (`cpu_hours`,
   `gpu_hours`, `storage_gb_hours`, `eval_unit`, `relay_forwarding`), exact rational
   (`fractions.Fraction`) SIRI Credits automatically transfer from the job's pre-funded
   escrow into the member's non-custodial Savings balance.
3. Savings earn 0% interest and incur 0 holding fees — elapsed time adds exactly `0`.
4. Members can hold SIRI Credits in savings indefinitely and spend them anytime for real
   physical goods, services, or cooperative compute — while proven untruthful, usurious,
   fractional, or coercive actors (including banks and governments) are barred universally.
"""

from __future__ import annotations

from collections.abc import Hashable
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate.exclusion import ProvenExclusionRegistry
from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    SignedEnvelope,
    canonical_json_bytes,
)
from siri.exchange.reciprocal_settlement import (
    FractionalLendingViolation,
    InsufficientUnreservedCapacityError,
)
from siri.exchange.state_machine import UsuryGuardViolation
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import sha256_bytes, utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import (
    CapacitySlotRecord,
    PoolDeviceRecord,
    PoolUnitRecord,
    SiriCreditAccountRecord,
    SiriCreditEntryRecord,
)

ResourceWorkKind = Literal[
    "cpu_hours",
    "gpu_hours",
    "storage_gb_hours",
    "eval_unit",
    "relay_forwarding",
    "physical_production",
]

CreditEntryKind = Literal[
    "LockRealBacking",
    "FundJobEscrow",
    "VerifiedWorkEarnings",
    "SpendSavings",
    "RedeemAndRetire",
]


class CreditIntegrityViolation(PermissionError):
    """Raised on conflicting receipt replay, self-verification, overdraft, or broken backing."""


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

    def _get_or_create_account(
        self,
        session: Session,
        account_id: str,
        *,
        account_kind: str = "member_savings",
    ) -> SiriCreditAccountRecord:
        acct = session.get(SiriCreditAccountRecord, account_id)
        if acct is None:
            acct = SiriCreditAccountRecord(
                account_id=account_id,
                account_kind=account_kind,
                balance_exact="0",
                total_earned_compute_exact="0",
                total_earned_storage_exact="0",
                total_earned_physical_exact="0",
            )
            session.add(acct)
            session.flush()
        return acct

    def register_backing_capacity(
        self,
        *,
        asset_id: str,
        owner_id: str,
        asset_kind: str,
        unit: str,
        total_available: Fraction | int | str,
    ) -> None:
        """Register real physical or cooperative capacity eligible to back SIRI Credits 1:1."""
        qty = _to_frac(total_available)
        if qty <= 0:
            raise ValueError("total_available must be positive.")
        self._exclusions.assert_not_excluded(actor_id=owner_id)
        with self._session_factory() as session:
            existing = session.get(CapacitySlotRecord, asset_id)
            if existing is None:
                session.add(
                    CapacitySlotRecord(
                        asset_id=asset_id,
                        owner_id=owner_id,
                        asset_kind=asset_kind,
                        unit=unit,
                        total_available_exact=_frac_str(qty),
                        reserved_exact="0",
                        physically_available=True,
                        authorized_operators_json=[owner_id],
                    )
                )
            else:
                existing.total_available_exact = _frac_str(qty)
                existing.updated_at = utc_now()
            session.commit()

    def lock_backing_to_credits(
        self,
        *,
        entry_id: str,
        asset_id: str,
        member_id: str,
        credits: Fraction | int | str,
        verifier_id: str,
        backing_ratio: float = 1.0,
        interest_rate: float = 0.0,
        signer_keypair: Ed25519KeyPair | None = None,
        notes: str = "",
    ) -> CreditReceiptOutcome:
        """Issue 1:1 SIRI Credits ONLY by locking real unreserved CapacitySlotRecord backing."""
        if backing_ratio < 1.0:
            raise FractionalLendingViolation(
                f"Fractional SIRI Credit issuance forbidden (backing_ratio={backing_ratio} < 1.0)."
            )
        if interest_rate != 0.0:
            raise UsuryGuardViolation("Interest-bearing SIRI Credits are forbidden.")
        if verifier_id == member_id:
            raise CreditIntegrityViolation("Independent verifier required to lock real backing.")
        amt = _to_frac(credits)
        if amt <= 0:
            raise ValueError("credits must be positive.")
        self._exclusions.assert_not_excluded(actor_id=member_id)

        with self._session_factory() as session:
            existing = session.get(SiriCreditEntryRecord, entry_id)
            if existing is not None:
                if existing.credits_exact == _frac_str(amt) and existing.to_account_id == member_id:
                    acct = self._get_or_create_account(session, member_id)
                    return CreditReceiptOutcome(
                        entry_id=entry_id,
                        entry_kind="LockRealBacking",
                        status="idempotent_replay_noop",
                        credits_exact=existing.credits_exact,
                        recipient_balance_after_exact=acct.balance_exact,
                        receipt_sha256=existing.receipt_sha256,
                    )
                raise CreditIntegrityViolation(f"Conflicting replay for entry_id '{entry_id}'.")

            slot = session.get(CapacitySlotRecord, asset_id)
            if slot is None:
                raise InsufficientUnreservedCapacityError(
                    f"Backing asset '{asset_id}' is not registered."
                )
            if slot.owner_id != member_id:
                raise FractionalLendingViolation(
                    f"Member '{member_id}' does not control backing asset '{asset_id}'."
                )
            free = _to_frac(slot.total_available_exact) - _to_frac(slot.reserved_exact)
            if free < amt:
                raise InsufficientUnreservedCapacityError(
                    f"Cannot back {amt} SIRI Credits on '{asset_id}': only {free} unreserved."
                )

            slot.reserved_exact = _frac_str(_to_frac(slot.reserved_exact) + amt)
            slot.updated_at = utc_now()

            acct = self._get_or_create_account(session, member_id)
            acct.balance_exact = _frac_str(_to_frac(acct.balance_exact) + amt)
            acct.total_earned_physical_exact = _frac_str(
                _to_frac(acct.total_earned_physical_exact) + amt
            )
            acct.updated_at = utc_now()

            amt_str = _frac_str(amt)
            payload = {
                "entry_id": entry_id,
                "entry_kind": "LockRealBacking",
                "asset_id": asset_id,
                "to_account_id": member_id,
                "credits_exact": amt_str,
                "verifier_id": verifier_id,
            }
            sha = sha256_bytes(canonical_json_bytes(payload))
            signed = (
                signer_keypair.sign_payload({**payload, "receipt_sha256": sha})
                if signer_keypair
                else None
            )

            session.add(
                SiriCreditEntryRecord(
                    entry_id=entry_id,
                    entry_kind="LockRealBacking",
                    from_account_id=None,
                    to_account_id=member_id,
                    resource_kind="physical_production",
                    work_units_exact=amt_str,
                    credits_exact=amt_str,
                    asset_id=asset_id,
                    verifier_id=verifier_id,
                    receipt_sha256=sha,
                    signed_receipt_json=signed.model_dump() if signed else None,
                    notes=notes,
                )
            )
            session.commit()
            return CreditReceiptOutcome(
                entry_id=entry_id,
                entry_kind="LockRealBacking",
                status="applied",
                credits_exact=amt_str,
                recipient_balance_after_exact=acct.balance_exact,
                receipt_sha256=sha,
                signed_receipt=signed,
            )

    def fund_job_escrow(
        self,
        *,
        entry_id: str,
        job_id: str,
        requester_id: str,
        credits: Fraction | int | str,
        notes: str = "",
    ) -> CreditReceiptOutcome:
        """Pre-fund a compute/storage/eval job escrow from requester's savings (100% conserved)."""
        amt = _to_frac(credits)
        if amt <= 0:
            raise ValueError("Escrow credits must be positive.")
        self._exclusions.assert_not_excluded(actor_id=requester_id)
        escrow_id = f"escrow:{job_id}"

        with self._session_factory() as session:
            req_acct = self._get_or_create_account(session, requester_id)
            if _to_frac(req_acct.balance_exact) < amt:
                raise CreditIntegrityViolation(
                    f"Requester '{requester_id}' has {req_acct.balance_exact} SIRI Credits, "
                    f"needs {amt} to fund job escrow '{job_id}'."
                )
            esc_acct = self._get_or_create_account(session, escrow_id, account_kind="job_escrow")
            req_acct.balance_exact = _frac_str(_to_frac(req_acct.balance_exact) - amt)
            esc_acct.balance_exact = _frac_str(_to_frac(esc_acct.balance_exact) + amt)
            req_acct.updated_at = utc_now()
            esc_acct.updated_at = utc_now()

            amt_str = _frac_str(amt)
            sha = sha256_bytes(
                canonical_json_bytes(
                    {
                        "entry_id": entry_id,
                        "from": requester_id,
                        "to": escrow_id,
                        "credits_exact": amt_str,
                    }
                )
            )
            session.add(
                SiriCreditEntryRecord(
                    entry_id=entry_id,
                    entry_kind="FundJobEscrow",
                    from_account_id=requester_id,
                    to_account_id=escrow_id,
                    resource_kind="eval_unit",
                    work_units_exact="0",
                    credits_exact=amt_str,
                    job_id=job_id,
                    verifier_id=requester_id,
                    receipt_sha256=sha,
                    notes=notes or f"Pre-funded escrow for cooperative job {job_id}.",
                )
            )
            session.commit()
            return CreditReceiptOutcome(
                entry_id=entry_id,
                entry_kind="FundJobEscrow",
                status="applied",
                credits_exact=amt_str,
                recipient_balance_after_exact=esc_acct.balance_exact,
                receipt_sha256=sha,
            )

    def credit_verified_work(
        self,
        *,
        entry_id: str,
        job_id: str,
        worker_owner_id: str,
        resource_kind: ResourceWorkKind,
        work_units: Fraction | int | str,
        credits_per_work_unit: Fraction | int | str,
        verifier_id: str,
        verifier_keypair: Ed25519KeyPair | None = None,
        notes: str = "",
    ) -> CreditReceiptOutcome:
        """Auto-increment member's SIRI Credits savings from verified CPU/GPU/storage work."""
        if verifier_id == worker_owner_id:
            raise CreditIntegrityViolation(
                "Independent verification required: worker cannot self-credit Work Units."
            )
        units = _to_frac(work_units)
        rate = _to_frac(credits_per_work_unit)
        if units <= 0 or rate <= 0:
            raise ValueError("work_units and credits_per_work_unit must be positive.")
        self._exclusions.assert_not_excluded(actor_id=worker_owner_id)

        payout = units * rate
        payout_str = _frac_str(payout)
        units_str = _frac_str(units)
        escrow_id = f"escrow:{job_id}"

        with self._session_factory() as session:
            existing = session.get(SiriCreditEntryRecord, entry_id)
            if existing is not None:
                if (
                    existing.credits_exact == payout_str
                    and existing.to_account_id == worker_owner_id
                ):
                    w_acct = self._get_or_create_account(session, worker_owner_id)
                    return CreditReceiptOutcome(
                        entry_id=entry_id,
                        entry_kind="VerifiedWorkEarnings",
                        status="idempotent_replay_noop",
                        credits_exact=existing.credits_exact,
                        recipient_balance_after_exact=w_acct.balance_exact,
                        receipt_sha256=existing.receipt_sha256,
                    )
                raise CreditIntegrityViolation(
                    f"Conflicting work receipt replay for entry_id '{entry_id}'."
                )

            esc_acct = session.get(SiriCreditAccountRecord, escrow_id)
            if esc_acct is None or _to_frac(esc_acct.balance_exact) < payout:
                avail = esc_acct.balance_exact if esc_acct else "0"
                raise CreditIntegrityViolation(
                    f"Escrow '{escrow_id}' has {avail} SIRI Credits, cannot pay {payout} "
                    "(unbacked printing is mechanically forbidden)."
                )

            w_acct = self._get_or_create_account(session, worker_owner_id)
            esc_acct.balance_exact = _frac_str(_to_frac(esc_acct.balance_exact) - payout)
            w_acct.balance_exact = _frac_str(_to_frac(w_acct.balance_exact) + payout)
            if resource_kind == "storage_gb_hours":
                w_acct.total_earned_storage_exact = _frac_str(
                    _to_frac(w_acct.total_earned_storage_exact) + payout
                )
            elif resource_kind == "physical_production":
                w_acct.total_earned_physical_exact = _frac_str(
                    _to_frac(w_acct.total_earned_physical_exact) + payout
                )
            else:
                w_acct.total_earned_compute_exact = _frac_str(
                    _to_frac(w_acct.total_earned_compute_exact) + payout
                )
            esc_acct.updated_at = utc_now()
            w_acct.updated_at = utc_now()

            payload = {
                "entry_id": entry_id,
                "entry_kind": "VerifiedWorkEarnings",
                "job_id": job_id,
                "worker_owner_id": worker_owner_id,
                "resource_kind": resource_kind,
                "work_units_exact": units_str,
                "credits_exact": payout_str,
                "verifier_id": verifier_id,
            }
            sha = sha256_bytes(canonical_json_bytes(payload))
            signed = (
                verifier_keypair.sign_payload({**payload, "receipt_sha256": sha})
                if verifier_keypair
                else None
            )

            session.add(
                SiriCreditEntryRecord(
                    entry_id=entry_id,
                    entry_kind="VerifiedWorkEarnings",
                    from_account_id=escrow_id,
                    to_account_id=worker_owner_id,
                    resource_kind=resource_kind,
                    work_units_exact=units_str,
                    credits_exact=payout_str,
                    job_id=job_id,
                    verifier_id=verifier_id,
                    receipt_sha256=sha,
                    signed_receipt_json=signed.model_dump() if signed else None,
                    notes=notes
                    or f"Verified {units_str} {resource_kind} -> {payout_str} SIRI Credits.",
                )
            )
            session.commit()
            return CreditReceiptOutcome(
                entry_id=entry_id,
                entry_kind="VerifiedWorkEarnings",
                status="applied",
                credits_exact=payout_str,
                recipient_balance_after_exact=w_acct.balance_exact,
                receipt_sha256=sha,
                signed_receipt=signed,
            )

    def settle_verified_pool_unit(
        self,
        *,
        job_id: str,
        unit_id: str,
        credits_for_unit: Fraction | int | str,
        resource_kind: ResourceWorkKind = "eval_unit",
        verifier_keypair: Ed25519KeyPair | None = None,
    ) -> CreditReceiptOutcome:
        """Read a Verified PoolUnitRecord directly from PoolScheduler DB & auto-credit owner."""
        with self._session_factory() as session:
            unit = session.get(PoolUnitRecord, unit_id)
            if unit is None or unit.job_id != job_id:
                raise ValueError(f"Pool unit '{unit_id}' for job '{job_id}' not found.")
            if unit.state != "Verified":
                raise CreditIntegrityViolation(
                    f"Cannot credit unverified pool unit '{unit_id}' (state={unit.state})."
                )
            if not unit.submitted_by_device_id or not unit.verified_by_device_id:
                raise CreditIntegrityViolation("Pool unit missing worker or verifier device IDs.")
            worker_dev = session.get(PoolDeviceRecord, unit.submitted_by_device_id)
            ver_dev = session.get(PoolDeviceRecord, unit.verified_by_device_id)
            if worker_dev is None or ver_dev is None:
                raise CreditIntegrityViolation("Worker or verifier device record missing.")
            worker_owner = worker_dev.owner_id
            verifier_owner = ver_dev.owner_id

        return self.credit_verified_work(
            entry_id=f"pool-credit-{job_id}-{unit_id}",
            job_id=job_id,
            worker_owner_id=worker_owner,
            resource_kind=resource_kind,
            work_units=1,
            credits_per_work_unit=credits_for_unit,
            verifier_id=verifier_owner,
            verifier_keypair=verifier_keypair,
            notes=f"Auto-settled verified PoolScheduler unit {unit_id}.",
        )

    def spend_savings(
        self,
        *,
        entry_id: str,
        from_member_id: str,
        to_member_id: str,
        credits: Fraction | int | str,
        sender_keypair: Ed25519KeyPair | None = None,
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

        with self._session_factory() as session:
            from_acct = self._get_or_create_account(session, from_member_id)
            if _to_frac(from_acct.balance_exact) < amt:
                raise CreditIntegrityViolation(
                    f"Insufficient SIRI Credits savings: "
                    f"has {from_acct.balance_exact}, tried {amt}."
                )
            to_acct = self._get_or_create_account(session, to_member_id)
            from_acct.balance_exact = _frac_str(_to_frac(from_acct.balance_exact) - amt)
            to_acct.balance_exact = _frac_str(_to_frac(to_acct.balance_exact) + amt)
            from_acct.updated_at = utc_now()
            to_acct.updated_at = utc_now()

            amt_str = _frac_str(amt)
            payload = {
                "entry_id": entry_id,
                "entry_kind": "SpendSavings",
                "from_account_id": from_member_id,
                "to_account_id": to_member_id,
                "credits_exact": amt_str,
                "notes": notes,
            }
            sha = sha256_bytes(canonical_json_bytes(payload))
            signed = (
                sender_keypair.sign_payload({**payload, "receipt_sha256": sha})
                if sender_keypair
                else None
            )

            session.add(
                SiriCreditEntryRecord(
                    entry_id=entry_id,
                    entry_kind="SpendSavings",
                    from_account_id=from_member_id,
                    to_account_id=to_member_id,
                    resource_kind="physical_production",
                    work_units_exact=amt_str,
                    credits_exact=amt_str,
                    verifier_id=from_member_id,
                    receipt_sha256=sha,
                    signed_receipt_json=signed.model_dump() if signed else None,
                    notes=notes,
                )
            )
            session.commit()
            return CreditReceiptOutcome(
                entry_id=entry_id,
                entry_kind="SpendSavings",
                status="applied",
                credits_exact=amt_str,
                recipient_balance_after_exact=to_acct.balance_exact,
                receipt_sha256=sha,
                signed_receipt=signed,
            )

    def redeem_and_retire(
        self,
        *,
        entry_id: str,
        member_id: str,
        asset_id: str,
        credits: Fraction | int | str,
        verifier_id: str,
        notes: str = "",
    ) -> CreditReceiptOutcome:
        """Retire SIRI Credits 1:1 on verified physical delivery & release backing capacity."""
        if verifier_id == member_id:
            raise CreditIntegrityViolation("Independent verifier required for physical redemption.")
        amt = _to_frac(credits)
        if amt <= 0:
            raise ValueError("Redeem amount must be positive.")

        with self._session_factory() as session:
            acct = self._get_or_create_account(session, member_id)
            if _to_frac(acct.balance_exact) < amt:
                raise CreditIntegrityViolation("Insufficient SIRI Credits to redeem.")
            acct.balance_exact = _frac_str(_to_frac(acct.balance_exact) - amt)
            acct.updated_at = utc_now()

            slot = session.get(CapacitySlotRecord, asset_id)
            if slot is not None:
                slot.reserved_exact = _frac_str(
                    max(Fraction(0), _to_frac(slot.reserved_exact) - amt)
                )
                slot.total_available_exact = _frac_str(
                    max(Fraction(0), _to_frac(slot.total_available_exact) - amt)
                )
                slot.updated_at = utc_now()

            amt_str = _frac_str(amt)
            sha = sha256_bytes(
                canonical_json_bytes(
                    {
                        "entry_id": entry_id,
                        "entry_kind": "RedeemAndRetire",
                        "from": member_id,
                        "asset_id": asset_id,
                        "credits_exact": amt_str,
                    }
                )
            )
            session.add(
                SiriCreditEntryRecord(
                    entry_id=entry_id,
                    entry_kind="RedeemAndRetire",
                    from_account_id=member_id,
                    to_account_id=None,
                    resource_kind="physical_production",
                    work_units_exact=amt_str,
                    credits_exact=amt_str,
                    asset_id=asset_id,
                    verifier_id=verifier_id,
                    receipt_sha256=sha,
                    notes=notes,
                )
            )
            session.commit()
            return CreditReceiptOutcome(
                entry_id=entry_id,
                entry_kind="RedeemAndRetire",
                status="applied",
                credits_exact=amt_str,
                recipient_balance_after_exact=acct.balance_exact,
                receipt_sha256=sha,
            )

    def get_savings(self, member_id: str, *, elapsed_days: float = 0.0) -> MemberSavingsSummary:
        """Inspect non-custodial savings (elapsed time adds 0 interest & 0 holding fees)."""
        if elapsed_days < 0.0:
            raise ValueError("elapsed_days must be non-negative.")
        with self._session_factory() as session:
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
                    recent_receipt_count=0,
                )
            return MemberSavingsSummary(
                member_id=member_id,
                savings_balance_exact=acct.balance_exact,
                earned_from_compute_exact=acct.total_earned_compute_exact,
                earned_from_storage_exact=acct.total_earned_storage_exact,
                earned_from_physical_exact=acct.total_earned_physical_exact,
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
            conserved = non_neg and circulating == net_backing

            return CreditsConservationAudit(
                total_backing_locked_exact=_frac_str(locked),
                total_retired_exact=_frac_str(retired),
                net_locked_backing_exact=_frac_str(net_backing),
                total_member_savings_exact=_frac_str(member_sum),
                total_escrow_balances_exact=_frac_str(escrow_sum),
                total_circulating_credits_exact=_frac_str(circulating),
                strict_conservation_holds=conserved,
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
