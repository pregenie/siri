"""Published Productive-Equivalence Catalog & Guided Offer -> Counter-Offer -> Accept FSM.

Protects labor value and makes everyday trade crystal clear for non-technical participants:
1. Every catalog offer declares an explicit physical unit (`1 kg Grade-A wheat`, `1 hour shop
   welding`, `1 kWh solar power`) and its exact rational SIRI Credits equivalence (`Fraction`),
   so members always see what real goods and services their saved credits can redeem today.
2. Guided Negotiation State Machine (`Proposed -> Countered -> Accepted -> Settled | Declined`)
   enforces mutual consent (no actor can accept their own offer/counter-offer), 0% interest,
   plain-English terms summaries, and universal Proven Exclusion checks (zero bank/gov exemptions).
3. Accepting settles directly from conserved SIRI Credits savings or via a mutually signed
   DirectCommitment with zero inflation and zero double-spending.
"""

from __future__ import annotations

from collections.abc import Hashable
from fractions import Fraction
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate import participation as gate
from siri.crypto_gate.exclusion import ProvenExclusionRegistry
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.exchange.signed_commitments import SignedCommitmentStore
from siri.exchange.siri_credits import SiriCreditsLedger
from siri.exchange.state_machine import UsuryGuardViolation
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import (
    CatalogOfferRecord,
    NegotiationSessionRecord,
    SiriCreditEntryRecord,
)

OfferCategory = Literal["repair", "food", "energy", "compute", "equipment", "service"]
NegotiationState = Literal["Proposed", "Countered", "Accepted", "Settled", "Declined"]
SettlementMode = Literal["spend_credits", "direct_commitment"]


class NegotiationRuleError(PermissionError):
    """Raised on invalid negotiation state transition or unilateral self-acceptance."""


def _to_frac(val: Fraction | int | str) -> Fraction:
    return val if isinstance(val, Fraction) else Fraction(val)


def _frac_str(val: Fraction) -> str:
    return f"{val.numerator}/{val.denominator}" if val.denominator != 1 else str(val.numerator)


def _human_num(val: Fraction) -> str:
    if val.denominator == 1:
        return str(val.numerator)
    dec = float(val)
    return f"{dec:.2f}".rstrip("0").rstrip(".")


class CatalogOfferView(BaseModel):
    """Human-readable real-world offer with exact physical unit & SIRI Credits equivalence."""

    offer_id: str
    provider_id: str
    title: str
    category: OfferCategory
    physical_unit_label: str
    credits_per_unit_exact: str
    credits_per_unit_display: str
    available_units_exact: str
    available_units_display: str
    fallback_terms: str
    can_afford_now: bool = False
    max_affordable_units_display: str = "0"
    plain_english_rate: str


class NegotiationRound(BaseModel):
    """Single Offer or Counter-Offer turn in a negotiation."""

    round_number: int
    actor_id: str
    action: Literal["proposed", "countered", "accepted", "declined"]
    physical_units_exact: str
    credits_total_exact: str
    fallback_terms: str
    message: str


class NegotiationView(BaseModel):
    """Plain-language summary of an active or completed negotiation."""

    negotiation_id: str
    offer_id: str | None = None
    buyer_id: str
    provider_id: str
    last_actor_id: str
    awaiting_actor_id: str | None = None
    state: NegotiationState
    physical_unit_label: str
    physical_units_exact: str
    credits_total_exact: str
    fallback_terms: str
    plain_english_summary: str
    rounds: list[NegotiationRound] = Field(default_factory=list)
    settlement_ref: str | None = None


class ActivityTimelineItem(BaseModel):
    """Plain-English history entry showing value created or spent."""

    entry_id: str
    direction: Literal["earned", "spent", "locked", "escrow"]
    credits_display: str
    headline: str
    resource_kind: str
    created_at: str


class MemberValueDashboard(BaseModel):
    """Complete plain-language overview of what a member created and what it buys right now."""

    member_id: str
    savings_balance_exact: str
    savings_balance_display: str
    earned_compute_display: str
    earned_storage_display: str
    earned_physical_display: str
    headline: str
    affordable_offers: list[CatalogOfferView] = Field(default_factory=list)
    all_offers: list[CatalogOfferView] = Field(default_factory=list)
    recent_activity: list[ActivityTimelineItem] = Field(default_factory=list)
    active_negotiations: list[NegotiationView] = Field(default_factory=list)


def _format_plain_summary(
    *,
    buyer_id: str,
    provider_id: str,
    physical_units: Fraction,
    unit_label: str,
    credits_total: Fraction,
    fallback_terms: str,
) -> str:
    fb = fallback_terms.strip() or "Pre-authorized local capacity fallback only (zero seizure)."
    return (
        f"{buyer_id} receives {_human_num(physical_units)} x {unit_label} from {provider_id} "
        f"for {_human_num(credits_total)} SIRI Credits. 0% interest, 0 fees, zero courts. "
        f"Fallback boundary: {fb}"
    )


class CommunityCatalogAndNegotiation:
    """Published local catalog & guided Offer -> Counter-Offer -> Accept state machine."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)
        self._exclusions = ProvenExclusionRegistry(database_url)
        self._credits = SiriCreditsLedger(database_url)
        self._commitments = SignedCommitmentStore(database_url)

    def publish_offer(
        self,
        *,
        offer_id: str,
        provider_id: str,
        title: str,
        category: OfferCategory,
        physical_unit_label: str,
        credits_per_unit: Fraction | int | str,
        available_units: Fraction | int | str,
        fallback_terms: str = "",
    ) -> CatalogOfferView:
        """Publish a verified physical good or service with explicit SIRI Credits equivalence."""
        self._exclusions.assert_not_excluded(actor_id=provider_id)
        rate = _to_frac(credits_per_unit)
        avail = _to_frac(available_units)
        if rate <= 0 or avail <= 0:
            raise ValueError("credits_per_unit and available_units must be positive.")

        with self._session_factory() as session:
            rec = CatalogOfferRecord(
                offer_id=offer_id,
                provider_id=provider_id,
                title=title.strip(),
                category=category,
                physical_unit_label=physical_unit_label.strip(),
                credits_per_unit_exact=_frac_str(rate),
                available_units_exact=_frac_str(avail),
                fallback_terms=fallback_terms.strip(),
                active=True,
                updated_at=utc_now(),
            )
            session.merge(rec)
            session.commit()
        return self._offer_to_view(rec, member_balance=Fraction(0))

    def _offer_to_view(
        self, rec: CatalogOfferRecord, *, member_balance: Fraction
    ) -> CatalogOfferView:
        rate = _to_frac(rec.credits_per_unit_exact)
        avail = _to_frac(rec.available_units_exact)
        max_buy = min(avail, member_balance / rate) if rate > 0 else Fraction(0)
        can_afford = avail > 0 and member_balance >= rate
        return CatalogOfferView(
            offer_id=rec.offer_id,
            provider_id=rec.provider_id,
            title=rec.title,
            category=rec.category,  # type: ignore[arg-type]
            physical_unit_label=rec.physical_unit_label,
            credits_per_unit_exact=rec.credits_per_unit_exact,
            credits_per_unit_display=_human_num(rate),
            available_units_exact=rec.available_units_exact,
            available_units_display=_human_num(avail),
            fallback_terms=rec.fallback_terms,
            can_afford_now=can_afford,
            max_affordable_units_display=_human_num(max_buy),
            plain_english_rate=(
                f"{_human_num(rate)} SIRI Credits per {rec.physical_unit_label} "
                f"({_human_num(avail)} available)"
            ),
        )

    def list_catalog(self, *, member_id: str | None = None) -> list[CatalogOfferView]:
        """List active local offers annotated with what member_id can afford right now."""
        bal = (
            _to_frac(self._credits.get_savings(member_id).savings_balance_exact)
            if member_id
            else Fraction(0)
        )
        with self._session_factory() as session:
            rows = list(
                session.scalars(
                    select(CatalogOfferRecord)
                    .where(CatalogOfferRecord.active.is_(True))
                    .order_by(CatalogOfferRecord.title.asc())
                ).all()
            )
            return [
                self._offer_to_view(r, member_balance=bal)
                for r in rows
                if _to_frac(r.available_units_exact) > 0
            ]

    def _neg_to_view(self, rec: NegotiationSessionRecord) -> NegotiationView:
        awaiting: str | None = None
        if rec.state in {"Proposed", "Countered"}:
            awaiting = rec.provider_id if rec.last_actor_id == rec.buyer_id else rec.buyer_id
        return NegotiationView(
            negotiation_id=rec.negotiation_id,
            offer_id=rec.offer_id,
            buyer_id=rec.buyer_id,
            provider_id=rec.provider_id,
            last_actor_id=rec.last_actor_id,
            awaiting_actor_id=awaiting,
            state=rec.state,  # type: ignore[arg-type]
            physical_unit_label=rec.physical_unit_label,
            physical_units_exact=rec.physical_units_exact,
            credits_total_exact=rec.credits_total_exact,
            fallback_terms=rec.fallback_terms,
            plain_english_summary=rec.plain_english_summary,
            rounds=[NegotiationRound.model_validate(r) for r in rec.rounds_json],
            settlement_ref=rec.settlement_ref,
        )

    def start_negotiation(
        self,
        *,
        negotiation_id: str,
        buyer_id: str,
        provider_id: str,
        physical_unit_label: str,
        physical_units: Fraction | int | str,
        credits_total: Fraction | int | str,
        offer_id: str | None = None,
        fallback_terms: str = "",
        message: str = "",
        interest_rate: float = 0.0,
    ) -> NegotiationView:
        """Start a guided 0%-interest negotiation between buyer and provider."""
        if interest_rate != 0.0:
            raise UsuryGuardViolation("Interest-bearing negotiations are mechanically forbidden.")
        if buyer_id == provider_id:
            raise ValueError("Buyer and provider must be distinct.")
        self._exclusions.assert_not_excluded(actor_id=buyer_id)
        self._exclusions.assert_not_excluded(actor_id=provider_id)

        qty = _to_frac(physical_units)
        tot = _to_frac(credits_total)
        if qty <= 0 or tot <= 0:
            raise ValueError("physical_units and credits_total must be positive.")

        summary = _format_plain_summary(
            buyer_id=buyer_id,
            provider_id=provider_id,
            physical_units=qty,
            unit_label=physical_unit_label,
            credits_total=tot,
            fallback_terms=fallback_terms,
        )
        r1 = NegotiationRound(
            round_number=1,
            actor_id=buyer_id,
            action="proposed",
            physical_units_exact=_frac_str(qty),
            credits_total_exact=_frac_str(tot),
            fallback_terms=fallback_terms.strip(),
            message=message.strip() or "Initial fair-value offer.",
        )
        with self._session_factory() as session:
            rec = NegotiationSessionRecord(
                negotiation_id=negotiation_id,
                offer_id=offer_id,
                buyer_id=buyer_id,
                provider_id=provider_id,
                last_actor_id=buyer_id,
                state="Proposed",
                physical_unit_label=physical_unit_label.strip(),
                physical_units_exact=_frac_str(qty),
                credits_total_exact=_frac_str(tot),
                fallback_terms=fallback_terms.strip(),
                plain_english_summary=summary,
                rounds_json=[r1.model_dump()],
            )
            session.add(rec)
            session.commit()
            session.refresh(rec)
            return self._neg_to_view(rec)

    def counter_offer(
        self,
        *,
        negotiation_id: str,
        actor_id: str,
        physical_units: Fraction | int | str,
        credits_total: Fraction | int | str,
        fallback_terms: str | None = None,
        message: str = "",
        interest_rate: float = 0.0,
    ) -> NegotiationView:
        """Submit a transparent counter-offer adjusting quantity, credits, or fallback terms."""
        if interest_rate != 0.0:
            raise UsuryGuardViolation("Interest-bearing counter-offers are forbidden.")
        self._exclusions.assert_not_excluded(actor_id=actor_id)
        qty = _to_frac(physical_units)
        tot = _to_frac(credits_total)
        if qty <= 0 or tot <= 0:
            raise ValueError("physical_units and credits_total must be positive.")

        with self._session_factory() as session:
            rec = session.get(NegotiationSessionRecord, negotiation_id)
            if rec is None:
                raise ValueError(f"Negotiation '{negotiation_id}' not found.")
            if rec.state not in {"Proposed", "Countered"}:
                raise NegotiationRuleError(
                    f"Cannot counter-offer negotiation in state '{rec.state}'."
                )
            if actor_id not in {rec.buyer_id, rec.provider_id}:
                raise NegotiationRuleError("Only participating parties may counter-offer.")

            fb = rec.fallback_terms if fallback_terms is None else fallback_terms.strip()
            rounds = list(rec.rounds_json)
            rounds.append(
                NegotiationRound(
                    round_number=len(rounds) + 1,
                    actor_id=actor_id,
                    action="countered",
                    physical_units_exact=_frac_str(qty),
                    credits_total_exact=_frac_str(tot),
                    fallback_terms=fb,
                    message=message.strip() or "Counter-offer terms proposed.",
                ).model_dump()
            )
            rec.last_actor_id = actor_id
            rec.state = "Countered"
            rec.physical_units_exact = _frac_str(qty)
            rec.credits_total_exact = _frac_str(tot)
            rec.fallback_terms = fb
            rec.plain_english_summary = _format_plain_summary(
                buyer_id=rec.buyer_id,
                provider_id=rec.provider_id,
                physical_units=qty,
                unit_label=rec.physical_unit_label,
                credits_total=tot,
                fallback_terms=fb,
            )
            rec.rounds_json = rounds
            rec.updated_at = utc_now()
            session.commit()
            session.refresh(rec)
            return self._neg_to_view(rec)

    def accept_and_settle(
        self,
        *,
        negotiation_id: str,
        accepting_actor_id: str,
        settlement_mode: SettlementMode = "spend_credits",
        buyer_keypair: Ed25519KeyPair | None = None,
        provider_keypair: Ed25519KeyPair | None = None,
    ) -> NegotiationView:
        """Accept the other party's terms and atomically settle via SIRI Credits or commitment."""
        self._exclusions.assert_not_excluded(actor_id=accepting_actor_id)
        with self._session_factory() as session:
            gate.serialize(session)
            rec = session.get(NegotiationSessionRecord, negotiation_id)
            if rec is None:
                raise ValueError(f"Negotiation '{negotiation_id}' not found.")
            if rec.state not in {"Proposed", "Countered"}:
                raise NegotiationRuleError(f"Cannot accept negotiation in state '{rec.state}'.")
            if accepting_actor_id not in {rec.buyer_id, rec.provider_id}:
                raise NegotiationRuleError("Only participating parties may accept.")
            if accepting_actor_id == rec.last_actor_id:
                raise NegotiationRuleError(
                    "Mutual consent required: you cannot accept your own last offer/counter-offer."
                )
            self._exclusions.assert_not_excluded(actor_id=rec.buyer_id)
            self._exclusions.assert_not_excluded(actor_id=rec.provider_id)

            buyer_id = rec.buyer_id
            provider_id = rec.provider_id
            qty = _to_frac(rec.physical_units_exact)
            credits_tot = _to_frac(rec.credits_total_exact)
            unit_label = rec.physical_unit_label
            fb = rec.fallback_terms
            offer_id = rec.offer_id

            if (
                not buyer_keypair
                or not provider_keypair
                or (
                    buyer_keypair.key_id != buyer_id
                    or provider_keypair.key_id != provider_id
                    or buyer_id == provider_id
                )
            ):
                raise NegotiationRuleError("Both parties must authorize the negotiated terms")
            if settlement_mode not in {"spend_credits", "direct_commitment"}:
                raise NegotiationRuleError("Unsupported settlement method")
            if offer_id:
                offer = session.get(CatalogOfferRecord, offer_id)
                if (
                    not offer
                    or not offer.active
                    or offer.provider_id != provider_id
                    or offer.physical_unit_label != unit_label
                    or _to_frac(offer.available_units_exact) < qty
                ):
                    raise NegotiationRuleError("Unavailable or mismatched offer")
                rem = _to_frac(offer.available_units_exact) - qty
                offer.available_units_exact = _frac_str(rem)
                offer.active = rem > 0
                offer.updated_at = utc_now()

            settlement_ref = f"settle-{negotiation_id}"
            terms = {
                "negotiation": negotiation_id,
                "offer": offer_id,
                "mode": settlement_mode,
                "buyer": buyer_id,
                "provider": provider_id,
                "accepted_by": accepting_actor_id,
                "units": str(qty),
                "unit": unit_label,
                "credits": str(credits_tot),
                "fallback": fb,
                "rounds": rec.rounds_json,
            }
            if settlement_mode == "spend_credits":
                # Bind the seller's authorization to the exact terms signed by the buyer.
                approval = provider_keypair.sign_payload(terms)
                self._credits.spend_savings(
                    _session=session,
                    entry_id=settlement_ref,
                    from_member_id=buyer_id,
                    to_member_id=provider_id,
                    credits=credits_tot,
                    sender_keypair=buyer_keypair,
                    notes=f"Negotiation {negotiation_id} / {approval.payload_sha256}",
                )
                gate.principal(session, provider_id, approval.public_key_hex)
                from siri.storage.participation import Agreement

                session.add(
                    Agreement(
                        digest=approval.payload_sha256, envelope=approval.model_dump(mode="json")
                    )
                )
            else:
                self._commitments.create_commitment(
                    _session=session,
                    commitment_id=settlement_ref,
                    obligor_keypair=provider_keypair,
                    beneficiary_keypair=buyer_keypair,
                    obligor_id=provider_id,
                    beneficiary_id=buyer_id,
                    quantity=qty,
                    unit_label=unit_label,
                    fallback_terms=fb,
                    notes=f"Negotiation {negotiation_id} / {gate.digest(terms)}",
                )

            rounds = list(rec.rounds_json)
            rounds.append(
                NegotiationRound(
                    round_number=len(rounds) + 1,
                    actor_id=accepting_actor_id,
                    action="accepted",
                    physical_units_exact=rec.physical_units_exact,
                    credits_total_exact=rec.credits_total_exact,
                    fallback_terms=rec.fallback_terms,
                    message=f"Accepted and settled via {settlement_mode} ({settlement_ref}).",
                ).model_dump()
            )
            rec.state = "Settled"
            rec.settlement_ref = settlement_ref
            rec.rounds_json = rounds
            rec.updated_at = utc_now()
            session.commit()
            session.refresh(rec)
            return self._neg_to_view(rec)

    def decline(
        self,
        *,
        negotiation_id: str,
        actor_id: str,
        reason: str = "Declined cleanly.",
    ) -> NegotiationView:
        """Decline a negotiation with zero obligation and zero fee."""
        with self._session_factory() as session:
            rec = session.get(NegotiationSessionRecord, negotiation_id)
            if rec is None:
                raise ValueError(f"Negotiation '{negotiation_id}' not found.")
            if rec.state not in {"Proposed", "Countered"}:
                raise NegotiationRuleError(f"Cannot decline negotiation in state '{rec.state}'.")
            if actor_id not in {rec.buyer_id, rec.provider_id}:
                raise NegotiationRuleError("Only participating parties may decline.")

            rounds = list(rec.rounds_json)
            rounds.append(
                NegotiationRound(
                    round_number=len(rounds) + 1,
                    actor_id=actor_id,
                    action="declined",
                    physical_units_exact=rec.physical_units_exact,
                    credits_total_exact=rec.credits_total_exact,
                    fallback_terms=rec.fallback_terms,
                    message=reason,
                ).model_dump()
            )
            rec.state = "Declined"
            rec.rounds_json = rounds
            rec.updated_at = utc_now()
            session.commit()
            session.refresh(rec)
            return self._neg_to_view(rec)

    def get_member_value_dashboard(self, member_id: str) -> MemberValueDashboard:
        """Build a plain-language overview of value created, affordable offers & negotiations."""
        sav = self._credits.get_savings(member_id)
        bal = _to_frac(sav.savings_balance_exact)
        comp = _to_frac(sav.earned_from_compute_exact)
        sto = _to_frac(sav.earned_from_storage_exact)
        phys = _to_frac(sav.earned_from_physical_exact)

        all_offers = self.list_catalog(member_id=member_id)
        affordable = [o for o in all_offers if o.can_afford_now]

        with self._session_factory() as session:
            entries = list(
                session.scalars(
                    select(SiriCreditEntryRecord)
                    .where(
                        (SiriCreditEntryRecord.to_account_id == member_id)
                        | (SiriCreditEntryRecord.from_account_id == member_id)
                    )
                    .order_by(SiriCreditEntryRecord.created_at.desc())
                    .limit(20)
                ).all()
            )
            neg_rows = list(
                session.scalars(
                    select(NegotiationSessionRecord)
                    .where(
                        (NegotiationSessionRecord.buyer_id == member_id)
                        | (NegotiationSessionRecord.provider_id == member_id)
                    )
                    .order_by(NegotiationSessionRecord.updated_at.desc())
                ).all()
            )

        timeline: list[ActivityTimelineItem] = []
        for e in entries:
            amt_h = _human_num(_to_frac(e.credits_exact))
            direction: Literal["earned", "spent", "locked", "escrow"]
            if e.entry_kind == "VerifiedWorkEarnings" and e.to_account_id == member_id:
                direction = "earned"
                head = f"+{amt_h} SIRI Credits earned from verified {e.resource_kind}"
            elif e.entry_kind == "LockRealBacking":
                direction = "locked"
                head = f"+{amt_h} credits issued against {e.asset_id}"
            elif e.entry_kind == "FundJobEscrow":
                direction = "escrow"
                head = f"-{amt_h} SIRI Credits reserved in job escrow {e.job_id}"
            elif e.to_account_id == member_id:
                direction = "earned"
                head = f"+{amt_h} SIRI Credits received from {e.from_account_id}"
            else:
                direction = "spent"
                head = f"-{amt_h} SIRI Credits paid to {e.to_account_id}"
            if e.notes:
                head = f"{head} ({e.notes})"
            timeline.append(
                ActivityTimelineItem(
                    entry_id=e.entry_id,
                    direction=direction,
                    credits_display=amt_h,
                    headline=head,
                    resource_kind=e.resource_kind,
                    created_at=e.created_at.isoformat(),
                )
            )

        bal_h = _human_num(bal)
        headline = (
            f"You have {bal_h} SIRI Credits saved. "
            f"Redeemable right now across {len(affordable)} local offer(s)."
        )
        return MemberValueDashboard(
            member_id=member_id,
            savings_balance_exact=sav.savings_balance_exact,
            savings_balance_display=bal_h,
            earned_compute_display=_human_num(comp),
            earned_storage_display=_human_num(sto),
            earned_physical_display=_human_num(phys),
            headline=headline,
            affordable_offers=affordable,
            all_offers=all_offers,
            recent_activity=timeline,
            active_negotiations=[self._neg_to_view(n) for n in neg_rows],
        )

    def seed_town_demo(self) -> dict[str, Any]:
        """Populate the 5-neighbor town example so users can explore live immediately."""
        self.publish_offer(
            offer_id="offer-marcus-weld",
            provider_id="marcus",
            title="Workshop Welding & Bike/Tractor Repair",
            category="repair",
            physical_unit_label="repair job",
            credits_per_unit=15,
            available_units=5,
            fallback_terms="Pre-authorized CNC shop hours at 1:1 rate.",
        )
        self.publish_offer(
            offer_id="offer-elena-wheat",
            provider_id="elena",
            title="Grade-A Wheat (Sealed Bin)",
            category="food",
            physical_unit_label="kg Grade-A wheat",
            credits_per_unit=1,
            available_units=300,
            fallback_terms="Pre-authorized grain sorter at 160 kg/hr conservative rate.",
        )
        self.publish_offer(
            offer_id="offer-priya-solar",
            provider_id="priya",
            title="Community Solar Electricity",
            category="energy",
            physical_unit_label="kWh solar power",
            credits_per_unit=Fraction(1, 2),
            available_units=400,
            fallback_terms="Next daylight solar battery window.",
        )
        return {"seeded_offers": 3}


def check_negotiation_fsm_spec() -> FormalCheckReport:
    """Bounded formal proof: mutual consent, 0% interest, no excluded actors & terminal Decline.

    State tuple: (state, last_actor_is_buyer, excluded_actor_present)
    """
    initial: Hashable = ("Proposed", True, False)
    events = [
        "provider_counters",
        "buyer_counters",
        "other_party_accepts",
        "same_party_self_accept_forbidden",
        "add_interest_forbidden",
        "decline",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        st, last_buyer, excl = state
        if event in {"same_party_self_accept_forbidden", "add_interest_forbidden"}:
            return None
        if st in {"Settled", "Declined"}:
            return None
        if event == "provider_counters" and last_buyer:
            return ("Countered", False, excl)
        if event == "buyer_counters" and not last_buyer:
            return ("Countered", True, excl)
        if event == "other_party_accepts" and not excl:
            return ("Settled", not last_buyer, excl)
        if event == "decline":
            return ("Declined", last_buyer, excl)
        return None

    return check_bounded_fsm(
        spec_name="siri_guided_negotiation_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "no_excluded_actor_settled": lambda s: (
                isinstance(s, tuple) and (s[0] != "Settled" or not bool(s[2]))
            ),
            "valid_states_only": lambda s: (
                isinstance(s, tuple) and s[0] in {"Proposed", "Countered", "Settled", "Declined"}
            ),
        },
        terminal_states={
            ("Settled", False, False),
            ("Settled", True, False),
            ("Declined", True, False),
            ("Declined", False, False),
        },
        max_depth=6,
        assumptions=[
            "Mutual consent: accepting party must differ from last offer/counter-offer author.",
            "0% interest and Proven Exclusion checks hold on every transition.",
        ],
    )
