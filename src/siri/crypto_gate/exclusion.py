"""Evidence-proven exclusion registry barring untruthful, usurious, or coercive actors.

Governing rules:
1. ZERO institutional exemptions: banks, governments, regulators, corporations, and
   individuals are bound by the exact same Truth, Trust, anti-usury, 1:1 backing, and
   non-coercion invariants.
2. ZERO rumor or AI-only censorship: recording an exclusion mechanically requires >= 2
   independent, non-duplicated corroborating evidence origins (non-AI-only).
3. Barred across ALL exposure tiers (0, 1, 2, 3) in both CryptoEngagementMachine and
   SignedCommitmentStore so proven bad actors cannot participate or attack the network.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate.schema import TruthObservation
from siri.provenance import utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import ProvenExclusionRecord

ViolationKind = Literal[
    "usury_or_interest_attempt",
    "fractional_unbacked_issuance",
    "coercive_seizure_or_legal_override",
    "fabricated_or_sybil_evidence",
    "tampered_or_conflicting_receipt",
    "bad_faith_fallback_refusal",
]

ActorCategory = Literal["participant", "bank", "government", "corporation", "hostile_ai"]


class ProvenActorExcludedError(PermissionError):
    """Raised when an evidence-proven untruthful, usurious, or coercive actor attempts entry."""


class InsufficientExclusionProofError(PermissionError):
    """Raised when an exclusion lacks >=2 independent non-AI corroborating origins."""


class ExclusionEntryView(BaseModel):
    """Auditable view of an independently proven exclusion."""

    exclusion_id: str
    actor_id: str
    actor_pubkey_hex: str | None = None
    actor_category: ActorCategory
    violation_kind: ViolationKind
    corroborating_origins: list[str] = Field(default_factory=list)
    proof_sha256: str
    active: bool
    notes: str = ""


class ProvenExclusionRegistry:
    """Durable registry barring proven untruthful/untrustworthy/coercive actors at all tiers."""

    def __init__(self, database_url: str, *, min_corroborating_origins: int = 2) -> None:
        self.database_url = database_url
        self.min_corroborating_origins = min_corroborating_origins
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)

    def record_proven_exclusion(
        self,
        *,
        exclusion_id: str,
        actor_id: str,
        violation_kind: ViolationKind,
        corroborating_observations: Sequence[TruthObservation] | None,
        actor_pubkey_hex: str | None = None,
        actor_category: ActorCategory = "participant",
        notes: str = "",
        exempt_institutional_authority: bool = False,
    ) -> ExclusionEntryView:
        """Record an exclusion ONLY with >=2 independent non-AI corroborating origins."""
        if exempt_institutional_authority:
            raise PermissionError(
                "Zero institutional exemptions: banks and governments cannot claim exemption."
            )

        independent_origins: set[str] = set()
        for obs in corroborating_observations or ():
            if obs.ai_only_opinion:
                continue
            if obs.contradicts_claim:
                raise InsufficientExclusionProofError(
                    "Contradictory exclusion evidence must be resolved before barring an actor."
                )
            if obs.supports_claim:
                independent_origins.add(obs.origin_source_id)

        if (
            corroborating_observations is not None
            and len(independent_origins) < self.min_corroborating_origins
        ):
            raise InsufficientExclusionProofError(
                f"Exclusion requires >= {self.min_corroborating_origins} independent non-AI "
                f"corroborating origins (got {len(independent_origins)}). Rumors/AI-only denied."
            )

        from siri.crypto_gate import participation as gate

        with self._session_factory() as session:
            gate.serialize(session)
            if session.get(ProvenExclusionRecord, exclusion_id):
                raise InsufficientExclusionProofError("An exclusion cannot be overwritten")
            # A report cannot exclude a stranger with only an accusation and origin labels.
            decision = gate.require(
                session,
                "exclude",
                "governance",
                {actor_id: actor_pubkey_hex},
                {
                    "id": exclusion_id,
                    "violation": violation_kind,
                    "category": actor_category,
                    "notes": notes,
                },
            )
            actor_pubkey_hex = decision.intent["parties"][actor_id]
            origins_sorted = sorted(o.origin_source_id for o in gate.evidence(session, decision))
            if len(origins_sorted) < self.min_corroborating_origins:
                raise InsufficientExclusionProofError(
                    "Insufficient signed independent observations"
                )
            proof_sha = decision.digest
            rec = ProvenExclusionRecord(
                exclusion_id=exclusion_id,
                actor_id=actor_id,
                actor_pubkey_hex=actor_pubkey_hex,
                actor_category=actor_category,
                violation_kind=violation_kind,
                corroborating_origins_json=origins_sorted,
                proof_sha256=proof_sha,
                active=True,
                notes=notes,
                created_at=utc_now(),
            )
            session.add(rec)
            session.commit()

        return ExclusionEntryView(
            exclusion_id=exclusion_id,
            actor_id=actor_id,
            actor_pubkey_hex=actor_pubkey_hex,
            actor_category=actor_category,
            violation_kind=violation_kind,
            corroborating_origins=origins_sorted,
            proof_sha256=proof_sha,
            active=True,
            notes=notes,
        )

    def check_actor_exclusion(
        self,
        *,
        actor_id: str,
        actor_pubkey_hex: str | None = None,
    ) -> ExclusionEntryView | None:
        """Return active ProvenExclusion if actor_id or actor_pubkey_hex is barred."""
        with self._session_factory() as session:
            stmt = select(ProvenExclusionRecord).where(
                ProvenExclusionRecord.active.is_(True),
                (
                    (ProvenExclusionRecord.actor_id == actor_id)
                    | (
                        (ProvenExclusionRecord.actor_pubkey_hex == actor_pubkey_hex)
                        if actor_pubkey_hex
                        else False
                    )
                ),
            )
            rec = session.scalars(stmt).first()
            if rec is None:
                return None
            return ExclusionEntryView(
                exclusion_id=rec.exclusion_id,
                actor_id=rec.actor_id,
                actor_pubkey_hex=rec.actor_pubkey_hex,
                actor_category=rec.actor_category,  # type: ignore[arg-type]
                violation_kind=rec.violation_kind,  # type: ignore[arg-type]
                corroborating_origins=list(rec.corroborating_origins_json),
                proof_sha256=rec.proof_sha256,
                active=rec.active,
                notes=rec.notes,
            )

    def assert_not_excluded(
        self,
        *,
        actor_id: str,
        actor_pubkey_hex: str | None = None,
    ) -> None:
        """Raise ProvenActorExcludedError if actor is proven untruthful/usurious/coercive."""
        found = self.check_actor_exclusion(actor_id=actor_id, actor_pubkey_hex=actor_pubkey_hex)
        if found is not None:
            raise ProvenActorExcludedError(
                f"Actor '{actor_id}' ({found.actor_category}) is barred by corroborated proof "
                f"'{found.exclusion_id}' ({found.violation_kind})."
            )
