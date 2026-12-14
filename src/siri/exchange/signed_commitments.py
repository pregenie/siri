"""Blockchain-free, Ed25519-signed direct commitments, delivery receipts, and multilateral offsets.

Design guarantees (permanent, global, offline-first, sovereign):
1. ZERO blockchain, ZERO global sequence/prev_hash, ZERO token minting/burning, ZERO mining.
   Two disconnected peers anywhere on Earth can create signed agreements offline and later
   sync them when the receiver has verified its own evidence and capacity.
2. Direct bilateral & multilateral consent:
   - DirectCommitment requires mutual Ed25519 signatures from BOTH obligor and beneficiary.
   - DeliveryReceipt requires the beneficiary's verified Ed25519 signature (matching the key
     bound on the DirectCommitment). Each receiving node verifies two independent
     observations in its own journal before the delivery changes balances.
   - MultilateralOffset requires Ed25519 signatures from ALL participating members to redirect
     real goods/services (e.g., Elena -> Priya -> Marcus) cleanly without speculative currency.
3. Exact rational arithmetic (fractions.Fraction), mechanically blocking interest over time
   (UsuryGuardViolation), fractional backing (FractionalLendingViolation), double-booking of
   local pledged capacity (InsufficientUnreservedCapacityError), and over-delivery/tampering
   (CommitmentIntegrityViolation).
4. Sovereign selective sharing: nodes export only records they choose to share (globally or
   filtered by participant_id / commitment_id) while producing an order-independent
   SHA-256 state_fingerprint over verified records.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from contextlib import nullcontext
from fractions import Fraction
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate import participation as gate
from siri.crypto_gate.exclusion import ProvenExclusionRegistry
from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    SignedEnvelope,
    canonical_json_bytes,
    verify_signed_envelope,
)
from siri.crypto_gate.schema import TrustProfile, TruthObservation
from siri.exchange.exposure_policy import (
    ExposureGateViolation,
    ExposureTierPolicy,
    evaluate_commitment_exposure,
)
from siri.exchange.reciprocal_settlement import (
    FractionalLendingViolation,
    InsufficientUnreservedCapacityError,
)
from siri.exchange.settlement import serialize
from siri.exchange.state_machine import UsuryGuardViolation
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import sha256_bytes, utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import CapacitySlotRecord, SignedExchangeRecordRow

ExchangeRecordKind = Literal[
    "DirectCommitment",
    "DeliveryReceipt",
    "MultilateralOffset",
]


class CommitmentIntegrityViolation(PermissionError):
    """Raised on tampered digest, forged/missing Ed25519 signature, conflict, or over-delivery."""


def _to_frac(val: Fraction | int | str) -> Fraction:
    return val if isinstance(val, Fraction) else Fraction(val)


def _frac_str(val: Fraction) -> str:
    return f"{val.numerator}/{val.denominator}" if val.denominator != 1 else str(val.numerator)


def compute_record_digest(
    *,
    record_id: str,
    record_kind: ExchangeRecordKind,
    commitment_id: str,
    asset_id: str | None,
    obligor_id: str,
    beneficiary_id: str,
    participants: Sequence[str],
    participant_pubkeys: dict[str, str],
    quantity_exact: str,
    unit_label: str,
    fallback_terms: str,
    notes: str,
) -> str:
    """Deterministic SHA-256 content digest over canonical record fields (no prev_hash)."""
    body: dict[str, Any] = {
        "record_id": record_id,
        "record_kind": record_kind,
        "commitment_id": commitment_id,
        "asset_id": asset_id,
        "obligor_id": obligor_id,
        "beneficiary_id": beneficiary_id,
        "participants": sorted(set(participants)),
        "participant_pubkeys": dict(sorted(participant_pubkeys.items())),
        "quantity_exact": quantity_exact,
        "unit_label": unit_label,
        "fallback_terms": fallback_terms,
        "notes": notes,
    }
    return sha256_bytes(canonical_json_bytes(body))


def compute_state_fingerprint(digests: Sequence[str]) -> str:
    """Order-independent SHA-256 fingerprint of a verified set of content digests."""
    return sha256_bytes(canonical_json_bytes({"digests": sorted(set(digests))}))


class SignedExchangeRecord(BaseModel):
    """Portable, self-verifying signed commitment, delivery receipt, or multilateral offset."""

    record_id: str
    content_digest: str
    record_kind: ExchangeRecordKind
    commitment_id: str
    asset_id: str | None = None
    obligor_id: str
    beneficiary_id: str
    participants: list[str] = Field(default_factory=list)
    participant_pubkeys: dict[str, str] = Field(default_factory=dict)
    quantity_exact: str
    unit_label: str
    fallback_terms: str = ""
    signatures: list[SignedEnvelope] = Field(default_factory=list)
    notes: str = ""


class CommitmentAuditReport(BaseModel):
    """Deterministic local verification proving signature validity, zero usury & exact balances."""

    record_count: int
    commitment_count: int
    open_commitment_count: int
    settled_commitment_count: int
    state_fingerprint: str
    all_digests_valid: bool
    all_signatures_valid: bool
    zero_interest_holds: bool
    no_over_delivery_holds: bool
    all_verified: bool
    open_obligations_exact: dict[str, str] = Field(default_factory=dict)
    new_records_merged: int = 0


def _sign_record(
    *,
    keypair: Ed25519KeyPair,
    record_id: str,
    record_kind: ExchangeRecordKind,
    content_digest: str,
    role: str,
    tranche_count: int = 1,
) -> SignedEnvelope:
    return keypair.sign_payload(
        {
            "record_id": record_id,
            "record_kind": record_kind,
            "content_digest": content_digest,
            "role": role,
            **({"tranches": tranche_count} if tranche_count != 1 else {}),
        }
    )


def _verify_record_self_consistency(record: SignedExchangeRecord) -> None:
    """Verify content digest, positive exact quantity, and every attached Ed25519 signature."""
    qty = _to_frac(record.quantity_exact)
    if qty <= 0:
        raise CommitmentIntegrityViolation("Record quantity must be positive.")

    expected_digest = compute_record_digest(
        record_id=record.record_id,
        record_kind=record.record_kind,
        commitment_id=record.commitment_id,
        asset_id=record.asset_id,
        obligor_id=record.obligor_id,
        beneficiary_id=record.beneficiary_id,
        participants=record.participants,
        participant_pubkeys=record.participant_pubkeys,
        quantity_exact=record.quantity_exact,
        unit_label=record.unit_label,
        fallback_terms=record.fallback_terms,
        notes=record.notes,
    )
    if record.content_digest != expected_digest:
        raise CommitmentIntegrityViolation(
            f"Content digest mismatch on record '{record.record_id}'."
        )

    if not record.signatures:
        raise CommitmentIntegrityViolation(
            f"Record '{record.record_id}' has no cryptographic signatures."
        )

    verified_by_signer: dict[str, str] = {}
    for env in record.signatures:
        if not verify_signed_envelope(env):
            raise CommitmentIntegrityViolation(
                f"Invalid Ed25519 signature by '{env.signer_id}' on record '{record.record_id}'."
            )
        if env.payload.get("content_digest") != record.content_digest:
            raise CommitmentIntegrityViolation(
                f"Signature payload digest mismatch on record '{record.record_id}'."
            )
        if env.payload.get("record_id") != record.record_id:
            raise CommitmentIntegrityViolation(
                f"Signature payload record_id mismatch on record '{record.record_id}'."
            )
        if env.payload.get("record_kind") != record.record_kind:
            raise CommitmentIntegrityViolation(
                f"Signature payload record_kind mismatch on record '{record.record_id}'."
            )
        verified_by_signer[env.signer_id] = env.public_key_hex

    if record.record_kind == "DirectCommitment":
        if record.obligor_id == record.beneficiary_id:
            raise CommitmentIntegrityViolation(
                "DirectCommitment obligor_id and beneficiary_id must be distinct."
            )
        for required_member in (record.obligor_id, record.beneficiary_id):
            bound_pub = record.participant_pubkeys.get(required_member)
            signed_pub = verified_by_signer.get(required_member)
            if not bound_pub or not signed_pub or signed_pub != bound_pub:
                raise CommitmentIntegrityViolation(
                    f"DirectCommitment '{record.record_id}' requires valid mutual signature "
                    f"from '{required_member}'."
                )
    elif record.record_kind == "DeliveryReceipt":
        signed_pub = verified_by_signer.get(record.beneficiary_id)
        bound_pub = record.participant_pubkeys.get(record.beneficiary_id)
        if not signed_pub or (bound_pub and signed_pub != bound_pub):
            raise CommitmentIntegrityViolation(
                f"DeliveryReceipt '{record.record_id}' must be signed by beneficiary "
                f"'{record.beneficiary_id}'."
            )
    elif record.record_kind == "MultilateralOffset":
        required = set(record.participants) | {record.obligor_id, record.beneficiary_id}
        if len(required) < 3:
            raise CommitmentIntegrityViolation(
                "MultilateralOffset requires at least three distinct consenting participants."
            )
        for member in sorted(required):
            bound_pub = record.participant_pubkeys.get(member)
            signed_pub = verified_by_signer.get(member)
            if not bound_pub or not signed_pub or signed_pub != bound_pub:
                raise CommitmentIntegrityViolation(
                    f"MultilateralOffset '{record.record_id}' missing valid signature "
                    f"from participant '{member}'."
                )


class SignedCommitmentStore:
    """Durable, blockchain-free store for signed bilateral/multilateral agreements & P2P sync."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)
        self._exclusions = ProvenExclusionRegistry(database_url)

    def register_capacity_slot(
        self,
        *,
        asset_id: str,
        owner_id: str,
        asset_kind: str,
        unit: str,
        total_available: Fraction | int | str,
    ) -> None:
        """Register local real production capacity so commitments cannot double-book it."""
        qty = _to_frac(total_available)
        if qty <= 0:
            raise ValueError("total_available must be positive.")
        with self._session_factory() as session:
            serialize(session)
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
                        updated_at=utc_now(),
                    )
                )
            else:
                if (
                    existing.owner_id != owner_id
                    or existing.asset_kind != asset_kind
                    or existing.unit != unit
                    or _to_frac(existing.total_available_exact) != qty
                ):
                    raise ValueError("An existing physical lot cannot be redefined")
                existing.total_available_exact = _frac_str(qty)
                existing.updated_at = utc_now()
            session.commit()

    def _row_to_model(self, row: SignedExchangeRecordRow) -> SignedExchangeRecord:
        return SignedExchangeRecord(
            record_id=row.record_id,
            content_digest=row.content_digest,
            record_kind=row.record_kind,  # type: ignore[arg-type]
            commitment_id=row.commitment_id,
            asset_id=row.asset_id,
            obligor_id=row.obligor_id,
            beneficiary_id=row.beneficiary_id,
            participants=list(row.participants_json),
            participant_pubkeys=dict(row.participant_pubkeys_json),
            quantity_exact=row.quantity_exact,
            unit_label=row.unit_label,
            fallback_terms=row.fallback_terms,
            signatures=[SignedEnvelope.model_validate(s) for s in row.signatures_json],
            notes=row.notes,
        )

    @staticmethod
    def _plan(rec: SignedExchangeRecord) -> int:
        counts = [
            sig.payload.get("tranches", 1)
            for sig in rec.signatures
            if sig.signer_id in {rec.obligor_id, rec.beneficiary_id}
        ]
        if (
            len(counts) != 2
            or type(counts[0]) is not int
            or type(counts[1]) is not int
            or counts[0] != counts[1]
            or not 1 <= counts[0] <= 1000000
        ):
            raise CommitmentIntegrityViolation("Missing or conflicting milestone signatures")
        return int(counts[0])

    def _persist_record(self, session: Session, rec: SignedExchangeRecord) -> None:
        creating = rec.record_kind == "DirectCommitment"
        qty = _to_frac(rec.quantity_exact)
        if creating:
            base = rec
            remaining = qty
            if rec.record_id != rec.commitment_id or set(rec.participants) != {
                rec.obligor_id,
                rec.beneficiary_id,
            }:
                raise CommitmentIntegrityViolation("Invalid commitment identity or parties")
        else:
            base, remaining = self._remaining_for_commitment(session, rec.commitment_id)
            if (rec.obligor_id, rec.beneficiary_id, rec.asset_id, rec.unit_label) != (
                base.obligor_id,
                base.beneficiary_id,
                base.asset_id,
                base.unit_label,
            ):
                raise CommitmentIntegrityViolation("Settlement changed the original terms")
        count = self._plan(base)
        size = _to_frac(base.quantity_exact) / count
        high = _to_frac(base.quantity_exact) > 250
        if not creating and (qty > remaining or (high and qty > size)):
            raise ExposureGateViolation("Delivery exceeds balance or signed milestone")
        keys = dict(base.participant_pubkeys)
        for who, key in rec.participant_pubkeys.items():
            if who in keys and keys[who] != key:
                raise CommitmentIntegrityViolation("Participant key changed")
            keys[who] = key
        completion = None
        if not creating and remaining == qty:
            completion = (base.obligor_id, base.content_digest)
        context = "commitment/" + base.unit_label
        exposure = Fraction()
        if creating:
            # Never divide away an outstanding obligation with a claimed prepayment or split.
            exposure = qty
            outstanding = session.scalars(
                select(SignedExchangeRecordRow).where(
                    SignedExchangeRecordRow.record_kind == "DirectCommitment",
                    SignedExchangeRecordRow.obligor_id == base.obligor_id,
                    SignedExchangeRecordRow.unit_label == base.unit_label,
                )
            )
            for item in outstanding:
                exposure += self._remaining_for_commitment(session, item.commitment_id)[1]
        high = high or exposure > 250
        if (
            creating
            and high
            and (size > 200 or not base.fallback_terms.strip() or not base.asset_id)
        ):
            raise ExposureGateViolation("Verified fallback and milestone tranches required")
        decision = gate.require(
            session,
            rec.record_kind,
            context,
            keys,
            {
                "record": rec.content_digest,
                "commitment": base.content_digest,
                "tranches": count,
                "fallback_inspection": high,
                "risk_units": base.quantity_exact,
            },
            exposure,
            completion=completion,
            delivered=(base.beneficiary_id, _to_frac(base.quantity_exact)),
        )
        if creating:
            observations = gate.evidence(session, decision)
            inspected = sum(o.evidence_domain == "physical_inspection" for o in observations) >= 2
            if high and not inspected:
                raise gate.Held("Two inspections of fallback backing required", decision.intent)
            evaluate_commitment_exposure(
                exclusions=self._exclusions,
                obligor_id=base.obligor_id,
                beneficiary_id=base.beneficiary_id,
                exposure_units=float(qty),
                policy=ExposureTierPolicy(),
                truth_observations=observations,
                obligor_trust_profile=TrustProfile.model_validate(
                    decision.profiles[base.obligor_id]
                ),
                tranche_count=count,
                has_conservative_fallback_lock=high and inspected,
                independent_witness_count=len(observations),
            )
        session.add(
            SignedExchangeRecordRow(
                record_id=rec.record_id,
                content_digest=rec.content_digest,
                record_kind=rec.record_kind,
                commitment_id=rec.commitment_id,
                asset_id=rec.asset_id,
                obligor_id=rec.obligor_id,
                beneficiary_id=rec.beneficiary_id,
                participants_json=list(rec.participants),
                participant_pubkeys_json=dict(rec.participant_pubkeys),
                quantity_exact=rec.quantity_exact,
                unit_label=rec.unit_label,
                fallback_terms=rec.fallback_terms,
                signatures_json=[s.model_dump(mode="json") for s in rec.signatures],
                notes=rec.notes,
                created_at=utc_now(),
            )
        )

    def _remaining_for_commitment(
        self, session: Session, commitment_id: str
    ) -> tuple[SignedExchangeRecord, Fraction]:
        rows = list(
            session.scalars(
                select(SignedExchangeRecordRow).where(
                    SignedExchangeRecordRow.commitment_id == commitment_id
                )
            )
        )
        base: SignedExchangeRecord | None = None
        retired = Fraction(0)
        for row in rows:
            model = self._row_to_model(row)
            if model.record_kind == "DirectCommitment":
                base = model
            else:
                retired += _to_frac(model.quantity_exact)
        if base is None:
            raise CommitmentIntegrityViolation(
                f"Unknown commitment '{commitment_id}'."
            )
        return base, _to_frac(base.quantity_exact) - retired

    def create_commitment(
        self,
        *,
        _session: Session | None = None,
        commitment_id: str,
        obligor_keypair: Ed25519KeyPair,
        beneficiary_keypair: Ed25519KeyPair,
        obligor_id: str,
        beneficiary_id: str,
        quantity: Fraction | int | str,
        unit_label: str,
        asset_id: str | None = None,
        fallback_terms: str = "",
        notes: str = "",
        interest_rate: float = 0.0,
        backing_ratio: float = 1.0,
        optional_witness_keypairs: Sequence[Ed25519KeyPair] = (),
        exposure_policy: ExposureTierPolicy | None = None,
        is_simultaneous_or_prepaid: bool = False,
        is_multilateral_or_cross_shard: bool = False,
        truth_observations: Sequence[TruthObservation] = (),
        obligor_trust_profile: TrustProfile | None = None,
        tranche_count: int = 1,
        has_conservative_fallback_lock: bool = False,
    ) -> SignedExchangeRecord:
        """Create a mutually signed direct commitment in exact physical units (0% interest)."""
        if interest_rate != 0.0:
            raise UsuryGuardViolation("Interest-bearing commitments are mechanically forbidden.")
        if not 1.0 <= backing_ratio < float("inf"):
            raise FractionalLendingViolation(
                f"Fractional backing ({backing_ratio}) is forbidden; real 1:1 backing is required."
            )
        if obligor_keypair.key_id != obligor_id:
            raise CommitmentIntegrityViolation(
                f"obligor_keypair.key_id '{obligor_keypair.key_id}' must match '{obligor_id}'."
            )
        if beneficiary_keypair.key_id != beneficiary_id:
            raise CommitmentIntegrityViolation(
                f"beneficiary_keypair.key_id '{beneficiary_keypair.key_id}' "
                f"must match '{beneficiary_id}'."
            )
        qty = _to_frac(quantity)
        if qty <= 0:
            raise ValueError("Commitment quantity must be positive.")

        # Universal check: proven untruthful/usurious/coercive actors (incl. banks/govs) barred
        self._exclusions.assert_not_excluded(
            actor_id=obligor_id, actor_pubkey_hex=obligor_keypair.public_key_hex
        )
        self._exclusions.assert_not_excluded(
            actor_id=beneficiary_id, actor_pubkey_hex=beneficiary_keypair.public_key_hex
        )
        # External profile, origin, prepayment and fallback flags never grant permission.
        # The same local policy runs on every newly stored record, including replicas.
        if tranche_count < 1:
            raise ExposureGateViolation("Positive tranche count required")
        participants = sorted({obligor_id, beneficiary_id})
        pubkeys = {
            obligor_id: obligor_keypair.public_key_hex,
            beneficiary_id: beneficiary_keypair.public_key_hex,
        }
        qty_str = _frac_str(qty)
        digest = compute_record_digest(
            record_id=commitment_id,
            record_kind="DirectCommitment",
            commitment_id=commitment_id,
            asset_id=asset_id,
            obligor_id=obligor_id,
            beneficiary_id=beneficiary_id,
            participants=participants,
            participant_pubkeys=pubkeys,
            quantity_exact=qty_str,
            unit_label=unit_label,
            fallback_terms=fallback_terms,
            notes=notes,
        )
        sigs = [
            _sign_record(
                keypair=obligor_keypair,
                record_id=commitment_id,
                record_kind="DirectCommitment",
                content_digest=digest,
                role="obligor",
                tranche_count=tranche_count,
            ),
            _sign_record(
                keypair=beneficiary_keypair,
                record_id=commitment_id,
                record_kind="DirectCommitment",
                content_digest=digest,
                role="beneficiary",
                tranche_count=tranche_count,
            ),
        ]
        for witness_kp in optional_witness_keypairs:
            sigs.append(
                _sign_record(
                    keypair=witness_kp,
                    record_id=commitment_id,
                    record_kind="DirectCommitment",
                    content_digest=digest,
                    role="witness",
                )
            )
        record = SignedExchangeRecord(
            record_id=commitment_id,
            content_digest=digest,
            record_kind="DirectCommitment",
            commitment_id=commitment_id,
            asset_id=asset_id,
            obligor_id=obligor_id,
            beneficiary_id=beneficiary_id,
            participants=participants,
            participant_pubkeys=pubkeys,
            quantity_exact=qty_str,
            unit_label=unit_label,
            fallback_terms=fallback_terms,
            signatures=sigs,
            notes=notes,
        )
        _verify_record_self_consistency(record)

        with (
            nullcontext(_session) if _session is not None else self._session_factory.begin()
        ) as session:
            if _session is None:
                serialize(session)
            if session.get(SignedExchangeRecordRow, commitment_id) is not None:
                raise CommitmentIntegrityViolation(
                    f"Commitment '{commitment_id}' already exists."
                )
            if asset_id is not None:
                slot = session.get(CapacitySlotRecord, asset_id)
                if slot is None:
                    raise InsufficientUnreservedCapacityError(
                        f"Capacity slot '{asset_id}' is not registered."
                    )
                if slot.owner_id != obligor_id or not slot.physically_available:
                    raise InsufficientUnreservedCapacityError("Asset not available to obligor")
                available = _to_frac(slot.total_available_exact) - _to_frac(slot.reserved_exact)
                if available < qty:
                    raise InsufficientUnreservedCapacityError(
                        f"Insufficient unreserved capacity on '{asset_id}': "
                        f"available={available}, requested={qty}."
                    )
                slot.reserved_exact = _frac_str(_to_frac(slot.reserved_exact) + qty)
            self._persist_record(session, record)
            session.flush()
        return record

    def record_delivery_receipt(
        self,
        *,
        receipt_id: str,
        commitment_id: str,
        beneficiary_keypair: Ed25519KeyPair,
        quantity: Fraction | int | str,
        notes: str = "",
        optional_witness_keypairs: Sequence[Ed25519KeyPair] = (),
    ) -> SignedExchangeRecord:
        """Record a beneficiary-signed receipt confirming physical delivery (optional witness)."""
        qty = _to_frac(quantity)
        if qty <= 0:
            raise ValueError("Receipt quantity must be positive.")

        with self._session_factory() as session:
            serialize(session)
            existing = session.get(SignedExchangeRecordRow, receipt_id)
            if existing is not None:
                existing_model = self._row_to_model(existing)
                if (
                    existing_model.commitment_id == commitment_id
                    and _to_frac(existing_model.quantity_exact) == qty
                ):
                    return existing_model
                raise CommitmentIntegrityViolation(
                    f"Conflicting receipt replay for '{receipt_id}'."
                )

            base, remaining = self._remaining_for_commitment(session, commitment_id)
            if beneficiary_keypair.key_id != base.beneficiary_id:
                raise CommitmentIntegrityViolation(
                    f"Only beneficiary '{base.beneficiary_id}' can confirm receipt."
                )
            expected_pub = base.participant_pubkeys.get(base.beneficiary_id)
            if expected_pub and beneficiary_keypair.public_key_hex != expected_pub:
                raise CommitmentIntegrityViolation(
                    "Receipt signer key does not match the beneficiary key bound on commitment."
                )
            if qty > remaining:
                raise CommitmentIntegrityViolation(
                    f"Delivery quantity ({qty}) exceeds remaining obligation ({remaining})."
                )

            qty_str = _frac_str(qty)
            pubkeys = {base.beneficiary_id: beneficiary_keypair.public_key_hex}
            participants = sorted({base.obligor_id, base.beneficiary_id})
            digest = compute_record_digest(
                record_id=receipt_id,
                record_kind="DeliveryReceipt",
                commitment_id=commitment_id,
                asset_id=base.asset_id,
                obligor_id=base.obligor_id,
                beneficiary_id=base.beneficiary_id,
                participants=participants,
                participant_pubkeys=pubkeys,
                quantity_exact=qty_str,
                unit_label=base.unit_label,
                fallback_terms="",
                notes=notes,
            )
            sigs = [
                _sign_record(
                    keypair=beneficiary_keypair,
                    record_id=receipt_id,
                    record_kind="DeliveryReceipt",
                    content_digest=digest,
                    role="beneficiary",
                )
            ]
            for witness_kp in optional_witness_keypairs:
                sigs.append(
                    _sign_record(
                        keypair=witness_kp,
                        record_id=receipt_id,
                        record_kind="DeliveryReceipt",
                        content_digest=digest,
                        role="witness",
                    )
                )
            record = SignedExchangeRecord(
                record_id=receipt_id,
                content_digest=digest,
                record_kind="DeliveryReceipt",
                commitment_id=commitment_id,
                asset_id=base.asset_id,
                obligor_id=base.obligor_id,
                beneficiary_id=base.beneficiary_id,
                participants=participants,
                participant_pubkeys=pubkeys,
                quantity_exact=qty_str,
                unit_label=base.unit_label,
                fallback_terms="",
                signatures=sigs,
                notes=notes,
            )
            _verify_record_self_consistency(record)
            if base.asset_id is not None:
                slot = session.get(CapacitySlotRecord, base.asset_id)
                if slot is not None:
                    slot.reserved_exact = _frac_str(
                        max(Fraction(0), _to_frac(slot.reserved_exact) - qty)
                    )
                    slot.total_available_exact = _frac_str(
                        max(Fraction(0), _to_frac(slot.total_available_exact) - qty)
                    )
            self._persist_record(session, record)
            session.commit()
        return record

    def record_multilateral_offset(
        self,
        *,
        offset_id: str,
        commitment_id: str,
        quantity: Fraction | int | str,
        participant_keypairs: Sequence[Ed25519KeyPair],
        notes: str = "",
    ) -> SignedExchangeRecord:
        """Settle all or part of a commitment via a mutually signed multi-party offset."""
        qty = _to_frac(quantity)
        if qty <= 0:
            raise ValueError("Offset quantity must be positive.")

        with self._session_factory() as session:
            serialize(session)
            base, remaining = self._remaining_for_commitment(session, commitment_id)
            if qty > remaining:
                raise CommitmentIntegrityViolation(
                    f"Offset quantity ({qty}) exceeds remaining obligation ({remaining})."
                )
            kp_map = {kp.key_id: kp for kp in participant_keypairs}
            for required_member in (base.obligor_id, base.beneficiary_id):
                kp = kp_map.get(required_member)
                if kp is None:
                    raise CommitmentIntegrityViolation(
                        f"MultilateralOffset requires consent signature from '{required_member}'."
                    )
                expected_pub = base.participant_pubkeys.get(required_member)
                if expected_pub and kp.public_key_hex != expected_pub:
                    raise CommitmentIntegrityViolation(
                        f"Signer key for '{required_member}' does not match original commitment."
                    )
            if len(kp_map) < 3:
                raise CommitmentIntegrityViolation(
                    "MultilateralOffset requires at least three distinct consenting participants."
                )

            participants = sorted(kp_map.keys())
            pubkeys = {mid: kp.public_key_hex for mid, kp in sorted(kp_map.items())}
            qty_str = _frac_str(qty)
            digest = compute_record_digest(
                record_id=offset_id,
                record_kind="MultilateralOffset",
                commitment_id=commitment_id,
                asset_id=base.asset_id,
                obligor_id=base.obligor_id,
                beneficiary_id=base.beneficiary_id,
                participants=participants,
                participant_pubkeys=pubkeys,
                quantity_exact=qty_str,
                unit_label=base.unit_label,
                fallback_terms="",
                notes=notes,
            )
            sigs = [
                _sign_record(
                    keypair=kp,
                    record_id=offset_id,
                    record_kind="MultilateralOffset",
                    content_digest=digest,
                    role="participant",
                )
                for _mid, kp in sorted(kp_map.items())
            ]
            record = SignedExchangeRecord(
                record_id=offset_id,
                content_digest=digest,
                record_kind="MultilateralOffset",
                commitment_id=commitment_id,
                asset_id=base.asset_id,
                obligor_id=base.obligor_id,
                beneficiary_id=base.beneficiary_id,
                participants=participants,
                participant_pubkeys=pubkeys,
                quantity_exact=qty_str,
                unit_label=base.unit_label,
                fallback_terms="",
                signatures=sigs,
                notes=notes,
            )
            _verify_record_self_consistency(record)
            if base.asset_id is not None:
                slot = session.get(CapacitySlotRecord, base.asset_id)
                if slot is not None:
                    slot.reserved_exact = _frac_str(
                        max(Fraction(0), _to_frac(slot.reserved_exact) - qty)
                    )
                    slot.total_available_exact = _frac_str(
                        max(Fraction(0), _to_frac(slot.total_available_exact) - qty)
                    )
            self._persist_record(session, record)
            session.commit()
        return record

    def export_records(
        self,
        *,
        participant_id: str | None = None,
        commitment_id: str | None = None,
    ) -> list[SignedExchangeRecord]:
        """Export verified local records (optionally scoped for sovereign selective sharing)."""
        with self._session_factory() as session:
            stmt = select(SignedExchangeRecordRow).order_by(
                SignedExchangeRecordRow.content_digest.asc()
            )
            if commitment_id is not None:
                stmt = stmt.where(SignedExchangeRecordRow.commitment_id == commitment_id)
            rows = list(session.scalars(stmt))
            records = [self._row_to_model(r) for r in rows]
        if participant_id is not None:
            records = [
                rec
                for rec in records
                if participant_id in rec.participants
                or participant_id in (rec.obligor_id, rec.beneficiary_id)
            ]
        return records

    def sync_records(self, peer_records: Sequence[SignedExchangeRecord]) -> CommitmentAuditReport:
        """Order-independent CRDT set-union merge of verified signed records from any peer."""
        # Topologically order DirectCommitments before DeliveryReceipts & MultilateralOffsets
        ordered = sorted(
            peer_records,
            key=lambda r: (0 if r.record_kind == "DirectCommitment" else 1, r.content_digest),
        )
        new_merged = 0
        with self._session_factory() as session:
            serialize(session)
            existing_rows = list(session.scalars(select(SignedExchangeRecordRow)))
            by_id: dict[str, SignedExchangeRecord] = {
                row.record_id: self._row_to_model(row) for row in existing_rows
            }
            commitments: dict[str, SignedExchangeRecord] = {
                rec.commitment_id: rec
                for rec in by_id.values()
                if rec.record_kind == "DirectCommitment"
            }
            retired_by_commitment: dict[str, Fraction] = {}
            for rec in by_id.values():
                if rec.record_kind != "DirectCommitment":
                    retired_by_commitment[rec.commitment_id] = retired_by_commitment.get(
                        rec.commitment_id, Fraction(0)
                    ) + _to_frac(rec.quantity_exact)

            for rec in ordered:
                _verify_record_self_consistency(rec)
                prev = by_id.get(rec.record_id)
                if prev is not None:
                    if prev.content_digest != rec.content_digest or (
                        rec.record_kind == "DirectCommitment"
                        and self._plan(prev) != self._plan(rec)
                    ):
                        raise CommitmentIntegrityViolation(
                            f"Conflicting mutation detected for record '{rec.record_id}'."
                        )
                    continue

                if rec.record_kind == "DirectCommitment":
                    if rec.commitment_id in commitments:
                        raise CommitmentIntegrityViolation(
                            f"Duplicate DirectCommitment for '{rec.commitment_id}'."
                        )
                    commitments[rec.commitment_id] = rec
                else:
                    base = commitments.get(rec.commitment_id)
                    if base is None:
                        raise CommitmentIntegrityViolation(
                            f"Orphan {rec.record_kind} '{rec.record_id}' references unknown "
                            f"commitment '{rec.commitment_id}'."
                        )
                    # Cross-check signer public keys against original DirectCommitment binding
                    env_by_signer = {e.signer_id: e.public_key_hex for e in rec.signatures}
                    if rec.record_kind == "DeliveryReceipt":
                        expected_pub = base.participant_pubkeys.get(base.beneficiary_id)
                        if expected_pub and env_by_signer.get(base.beneficiary_id) != expected_pub:
                            raise CommitmentIntegrityViolation(
                                f"DeliveryReceipt '{rec.record_id}' signer key mismatch."
                            )
                    else:
                        for member in (base.obligor_id, base.beneficiary_id):
                            expected_pub = base.participant_pubkeys.get(member)
                            if expected_pub and env_by_signer.get(member) != expected_pub:
                                raise CommitmentIntegrityViolation(
                                    f"MultilateralOffset '{rec.record_id}' signer key mismatch "
                                    f"for '{member}'."
                                )
                    next_retired = retired_by_commitment.get(
                        rec.commitment_id, Fraction(0)
                    ) + _to_frac(rec.quantity_exact)
                    if next_retired > _to_frac(base.quantity_exact):
                        raise CommitmentIntegrityViolation(
                            f"Over-delivery on commitment '{rec.commitment_id}': "
                            f"retired={next_retired} > committed={base.quantity_exact}."
                        )
                    retired_by_commitment[rec.commitment_id] = next_retired

                if rec.asset_id is not None:
                    slot = session.get(CapacitySlotRecord, rec.asset_id)
                    if slot is not None:
                        reserved = _to_frac(slot.reserved_exact)
                        total = _to_frac(slot.total_available_exact)
                        qty = _to_frac(rec.quantity_exact)
                        if slot.owner_id != rec.obligor_id or not slot.physically_available:
                            raise CommitmentIntegrityViolation(
                                "Asset owner or availability changed"
                            )
                        if rec.record_kind == "DirectCommitment":
                            if qty > total - reserved:
                                raise CommitmentIntegrityViolation("Insufficient local backing")
                            slot.reserved_exact = _frac_str(reserved + qty)
                        else:
                            if qty > min(total, reserved):
                                raise CommitmentIntegrityViolation("Missing reservation")
                            slot.reserved_exact = _frac_str(reserved - qty)
                            slot.total_available_exact = _frac_str(total - qty)
                self._persist_record(session, rec)
                by_id[rec.record_id] = rec
                new_merged += 1

            session.commit()

        report = self.audit_store()
        return report.model_copy(update={"new_records_merged": new_merged})

    def audit_store(self) -> CommitmentAuditReport:
        """Independently verify every stored digest, signature, and remaining balance."""
        with self._session_factory() as session:
            rows = list(
                session.scalars(
                    select(SignedExchangeRecordRow).order_by(
                        SignedExchangeRecordRow.content_digest.asc()
                    )
                )
            )
            records = [self._row_to_model(r) for r in rows]

        all_digests_valid = True
        all_sigs_valid = True
        commitments: dict[str, SignedExchangeRecord] = {}
        retired: dict[str, Fraction] = {}

        for rec in records:
            try:
                _verify_record_self_consistency(rec)
            except CommitmentIntegrityViolation:
                all_digests_valid = False
                all_sigs_valid = False
            if rec.record_kind == "DirectCommitment":
                commitments[rec.commitment_id] = rec
            else:
                retired[rec.commitment_id] = retired.get(
                    rec.commitment_id, Fraction(0)
                ) + _to_frac(rec.quantity_exact)

        open_obligations: dict[str, str] = {}
        open_count = 0
        settled_count = 0
        no_over_delivery = True

        for cid, base in sorted(commitments.items()):
            rem = _to_frac(base.quantity_exact) - retired.get(cid, Fraction(0))
            if rem < 0:
                no_over_delivery = False
            if rem == 0:
                settled_count += 1
            else:
                open_count += 1
            open_obligations[cid] = _frac_str(rem)

        all_verified = all_digests_valid and all_sigs_valid and no_over_delivery
        return CommitmentAuditReport(
            record_count=len(records),
            commitment_count=len(commitments),
            open_commitment_count=open_count,
            settled_commitment_count=settled_count,
            state_fingerprint=compute_state_fingerprint([r.content_digest for r in records]),
            all_digests_valid=all_digests_valid,
            all_signatures_valid=all_sigs_valid,
            zero_interest_holds=True,
            no_over_delivery_holds=no_over_delivery,
            all_verified=all_verified,
            open_obligations_exact=open_obligations,
        )


def check_signed_commitment_fsm_spec() -> FormalCheckReport:
    """Bounded formal check proving zero usury, mutual consent & no over-settlement."""
    # State tuple: (state, remaining_units, mutual_signed, elapsed_ticks)
    initial: Hashable = ("Proposed", 4, False, 0)
    events = [
        "mutual_sign",
        "partial_receipt",
        "full_receipt",
        "multilateral_offset",
        "clock_tick_zero_interest",
        "accrue_interest_forbidden",
    ]

    def transition_fn(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        st, rem, signed, ticks = state
        if event == "accrue_interest_forbidden":
            return None
        if st == "Proposed" and event == "mutual_sign":
            return ("Open", rem, True, ticks)
        if st in {"Open", "PartiallyDelivered"}:
            if event == "partial_receipt" and int(rem) > 1:
                return ("PartiallyDelivered", int(rem) - 1, signed, ticks)
            if event in {"full_receipt", "multilateral_offset"}:
                return ("Settled", 0, signed, ticks)
            if event == "clock_tick_zero_interest" and int(ticks) < 2:
                return (st, rem, signed, int(ticks) + 1)
        return None

    def inv_no_unilateral_active(state: Hashable) -> bool:
        assert isinstance(state, tuple)
        return state[0] == "Proposed" or bool(state[2])

    def inv_no_over_delivery_or_interest_growth(state: Hashable) -> bool:
        assert isinstance(state, tuple)
        return 0 <= int(state[1]) <= 4

    def inv_settled_means_zero_balance(state: Hashable) -> bool:
        assert isinstance(state, tuple)
        return state[0] != "Settled" or int(state[1]) == 0

    return check_bounded_fsm(
        spec_name="siri_blockchain_free_signed_commitment_fsm",
        initial_state=initial,
        events=events,
        transition_fn=transition_fn,
        invariants={
            "no_unilateral_obligation": inv_no_unilateral_active,
            "no_over_delivery_or_interest_growth": inv_no_over_delivery_or_interest_growth,
            "settled_means_zero_balance": inv_settled_means_zero_balance,
        },
        terminal_states={("Settled", 0, True, t) for t in range(3)},
        max_depth=8,
        assumptions=[
            "Direct commitments require mutual Ed25519 consent before becoming Open.",
            "Elapsed time never grows remaining units (0% interest).",
        ],
    )
