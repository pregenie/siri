"""One local decision for a particular action. No requester-supplied reputation.

Enroll identities and independently accountable sources on the receiving node.
Submit signed measurements before execution. The caller must hold the same
write transaction as the operation it is authorizing.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from datetime import UTC, datetime
from fractions import Fraction
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from siri.crypto_gate.primitives import SignedEnvelope, canonical_json_bytes, verify_signed_envelope
from siri.crypto_gate.schema import AdaptiveDefensePolicy, TrustProfile, TruthObservation
from siri.provenance import sha256_bytes, utc_now
from siri.storage.models import CreditIdentityRecord, ProvenExclusionRecord
from siri.storage.participation import (
    Admission,
    Domain,
    Observation,
    Outcome,
    OutcomeSource,
    PrincipalPin,
)

Data = dict[str, Any]
POLICY = "participation-v1"
Verdict = Literal["fulfilled", "disputed", "failed", "remedied"]
HEX = r"^[0-9a-f]{64}$"


class Held(PermissionError):
    def __init__(self, reason: str, intent: Data | None = None):
        self.intent = intent
        self.reason = reason
        super().__init__(
            f"HeldForEvidence: {reason}"
            + (f" {canonical_json_bytes(intent).decode()}" if intent else "")
        )


class Attestation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    purpose: Literal["siri.observation.v1"]
    witness: str
    claim: str = Field(pattern=HEX)
    source_sha256: str = Field(pattern=HEX)
    observed: int = Field(ge=1, le=253402300799)
    method: Literal["measurement", "inspection", "reproduction", "receipt"]
    verdict: Literal["supports", "contradicts"]


def digest(data: Data) -> str:
    return sha256_bytes(canonical_json_bytes(data))


def serialize(db: Session) -> None:
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    else:
        db.execute(text("SELECT pg_advisory_xact_lock(74517429)"))


def pin(
    db: Session, actor: str, public: str, controller: str, origin: str, witness_scope: str = ""
) -> None:
    """Local operator only. Key IDs, ultimate control and physical lineage are separate."""
    if (
        not all(x.strip() and x == x.strip() and len(x) <= 160 for x in (actor, controller, origin))
        or len(witness_scope) > 160
    ):
        raise ValueError("Missing or malformed identity, control, origin or scope")
    if len(public) != 64 or bytes.fromhex(public).hex() != public:
        raise ValueError("Canonical public key required")
    if not db.get(Domain, 1):
        db.add(Domain(slot=1, name=secrets.token_hex(32)))
    credit = db.get(CreditIdentityRecord, actor)
    if credit and credit.public_key_hex != public:
        raise Held("Conflicting ledger identity")
    old = db.get(PrincipalPin, actor)
    if old:
        if (old.public, old.controller, old.origin, old.witness_scope, old.active) != (
            public,
            controller,
            origin,
            witness_scope,
            True,
        ):
            raise Held("Pinned identity changed or revoked")
        return
    if db.scalar(select(PrincipalPin).where(PrincipalPin.public == public)):
        raise Held("Reused key")
    db.add(
        PrincipalPin(
            actor=actor,
            public=public,
            controller=controller,
            origin=origin,
            witness_scope=witness_scope,
        )
    )
    db.flush()


def principal(db: Session, actor: str, public: str | None = None) -> PrincipalPin:
    p = db.get(PrincipalPin, actor)
    if not p or not p.active or (public is not None and public != p.public):
        raise Held(f"Missing, revoked or mismatched pin for {actor}")
    if db.scalar(
        select(ProvenExclusionRecord).where(
            ProvenExclusionRecord.active.is_(True),
            or_(
                ProvenExclusionRecord.actor_id == actor,
                ProvenExclusionRecord.actor_pubkey_hex == p.public,
            ),
        )
    ):
        raise Held("Excluded identity")
    return p


def _verify(db: Session, env: SignedEnvelope) -> tuple[Attestation, PrincipalPin]:
    a = Attestation.model_validate(env.payload)
    p = principal(db, a.witness, env.public_key_hex)
    if (
        not p.witness_scope
        or env.signer_id != p.actor
        or not verify_signed_envelope(env, p.public, require_multihash=True)
    ):
        raise Held("Invalid observation signature or witness")
    return a, p


def observe(db: Session, envelope: SignedEnvelope) -> None:
    a, _ = _verify(db, envelope)
    if a.observed > int(utc_now().timestamp()):
        raise Held("Future observation")
    if not db.get(Observation, envelope.payload_sha256):
        db.add(
            Observation(
                digest=envelope.payload_sha256,
                claim=a.claim,
                envelope=envelope.model_dump(mode="json"),
            )
        )
        db.flush()


def intent_for(
    db: Session,
    action: str,
    context: str,
    parties: Mapping[str, str | None],
    terms: Data,
    exposure: Fraction = Fraction(),
) -> Data:
    domain = db.get(Domain, 1)
    if not domain or not parties or not context.strip() or len(context) > 160 or exposure < 0:
        raise Held("Missing local enrollment, context or parties, or invalid exposure")
    people = [principal(db, who, key) for who, key in sorted(parties.items())]
    if len({p.controller for p in people}) != len(people):
        raise Held("Participants share control")
    return _intent(domain, action, context, people, terms, exposure)


def _intent(
    domain: Domain,
    action: str,
    context: str,
    people: list[PrincipalPin],
    terms: Data,
    exposure: Fraction,
) -> Data:
    return {
        "policy": POLICY,
        "domain": domain.name,
        "action": action,
        "context": context,
        "parties": {p.actor: p.public for p in people},
        "terms_sha256": digest(terms),
        "exposure": str(exposure),
    }


def _sources(
    db: Session, intent: Data, *, historical: Admission | None = None
) -> list[tuple[Attestation, PrincipalPin, str]]:
    """Recheck signatures, lineage and control. One source cannot corroborate itself."""
    claim = digest(intent)
    people = [principal(db, a, k) for a, k in intent["parties"].items()]
    controllers = {p.controller for p in people}
    origins = {p.origin for p in people}
    roots: set[str] = set()
    accepted = []
    now = int(utc_now().timestamp())
    rows = db.scalars(
        select(Observation).where(Observation.claim == claim).order_by(Observation.digest)
    )
    for row in rows:
        env = SignedEnvelope.model_validate(row.envelope)
        try:
            a, p = _verify(db, env)
        except Held:
            continue
        if (
            a.claim != claim
            or env.payload_sha256 != row.digest
            or p.witness_scope not in {"*", intent["context"]}
        ):
            continue
        maximum = 86400 if a.method == "inspection" else 300
        if historical and row.digest in historical.observations:
            age = historical.assessed - a.observed
        else:
            age = now - a.observed
        if not 0 <= age <= maximum:
            continue
        if a.verdict == "contradicts":
            raise Held("Contradictory evidence", intent)
        if historical and row.digest not in historical.observations:
            continue
        if p.controller in controllers or p.origin in origins or a.source_sha256 in roots:
            continue
        controllers.add(p.controller)
        origins.add(p.origin)
        roots.add(a.source_sha256)
        accepted.append((a, p, row.digest))
    if len(accepted) < 2:
        raise Held("Two fresh independently controlled observations required", intent)
    return accepted


def history(db: Session, actor: str, context: str) -> TrustProfile:
    person = principal(db, actor)
    profile = TrustProfile(peer_id=actor, activity_context=context)
    origins: set[str] = set()
    events = list(
        db.scalars(select(Outcome).where(Outcome.actor == actor, Outcome.context == context))
    )
    replaced = {e.previous for e in events}
    for event in events:
        admission = db.get(Admission, event.digest)
        terms = {
            "actor": actor,
            "reference": event.reference,
            "state": event.state,
            "previous": event.previous,
        }
        if (
            not admission
            or digest(admission.intent) != event.digest
            or admission.intent.get("outcome") != terms
            or admission.intent["context"] != context
            or admission.intent["parties"].get(actor) != person.public
        ):
            raise Held("Invalid outcome lineage")
        sources = _sources(db, admission.intent, historical=admission)
        root = digest({"actor": actor, "context": context, "reference": event.reference})
        previous = db.get(Outcome, event.previous)
        if event.previous != root and (
            not previous
            or previous.actor != actor
            or previous.context != context
            or previous.reference != event.reference
        ):
            raise Held("Unlinked outcome")
        if event.digest in replaced:
            continue
        origins.update(p.controller for _, p, _ in sources)
        profile.total_commitments += 1
        profile.fulfilled_commitments += int(event.state == "fulfilled")
        profile.remedied_failures += int(event.state == "remedied")
        profile.unresolved_disputes += int(event.state == "disputed")
    profile.independent_witness_origins = sorted(origins)
    profile.is_newcomer = profile.total_commitments == 0
    return profile


def _bind_sources(
    db: Session, intent: Data, sources: list[tuple[Attestation, PrincipalPin, str]]
) -> None:
    event = intent["outcome"]
    for a, _, _ in sources:
        key = digest(
            {"actor": event["actor"], "context": intent["context"], "source": a.source_sha256}
        )
        prior = db.get(OutcomeSource, key)
        if prior and prior.reference != event["reference"]:
            raise Held("Source already credited to another outcome", intent)
        if not prior:
            db.add(OutcomeSource(key=key, reference=event["reference"]))


def require(
    db: Session,
    action: str,
    context: str,
    parties: Mapping[str, str | None],
    terms: Data,
    exposure: Fraction = Fraction(),
    *,
    record: bool = True,
    completion: tuple[str, str] | None = None,
    dispute: tuple[str, str] | None = None,
) -> Admission:
    """Run in the same transaction as the write. Only successful executions leave a receipt."""
    from siri.crypto_gate.state_machine import evaluate_trust_gate

    intent = intent_for(db, action, context, parties, terms, exposure)
    if completion and dispute:
        raise Held("Conflicting outcomes")
    result = completion or dispute
    if result:
        actor, reference = result
        if actor not in parties or not reference or not record:
            raise Held("Unbound outcome")
        intent["outcome"] = {
            "actor": actor,
            "reference": reference,
            "state": "disputed" if dispute else "fulfilled",
            "previous": digest({"actor": actor, "context": context, "reference": reference}),
        }
    sources = _sources(db, intent)
    profiles = {}
    for who in parties:
        profile = history(db, who, context)
        ok, _, why = evaluate_trust_gate(
            profile=profile,
            requested_exposure_units=float(exposure),
            policy=AdaptiveDefensePolicy(policy_version=POLICY),
        )
        if not ok:
            raise Held(f"DeniedTrust for {who}: {why}", intent)
        profiles[who] = profile.model_dump()
    decision = Admission(
        digest=digest(intent),
        intent=intent,
        profiles=profiles,
        observations=[ref for _, _, ref in sources],
        assessed=int(utc_now().timestamp()),
    )
    if record and not db.get(Admission, decision.digest):
        if result:
            if db.scalar(select(Outcome).where(Outcome.previous == intent["outcome"]["previous"])):
                raise Held("Outcome already recorded for reference", intent)
            _bind_sources(db, intent, sources)
        db.add(decision)
        if result:
            db.add(Outcome(digest=decision.digest, context=context, **intent["outcome"]))
        db.flush()
    return decision


def evidence(db: Session, decision: Admission) -> list[TruthObservation]:
    return [
        TruthObservation(
            observation_id=ref,
            origin_source_id=p.origin,
            observed_at=datetime.fromtimestamp(a.observed, UTC),
            supports_claim=True,
            evidence_domain="physical_inspection"
            if a.method == "inspection"
            else "digital_telemetry",
        )
        for a, p, ref in _sources(db, decision.intent)
    ]


def outcome(db: Session, actor: str, context: str, reference: str, state: Verdict) -> None:
    """Only independently verified, reference-bound events may change reliability."""
    if (
        not reference.strip()
        or len(reference) > 64
        or state not in {"fulfilled", "disputed", "failed", "remedied"}
    ):
        raise ValueError("Unknown outcome")
    key = digest({"actor": actor, "context": context, "reference": reference})
    prior = db.scalar(select(Outcome).where(Outcome.previous == key))
    while prior:
        if prior.state == state:
            return
        if (prior.state, state) not in {
            ("disputed", "failed"),
            ("disputed", "remedied"),
            ("failed", "remedied"),
            ("disputed", "fulfilled"),
        }:
            raise Held("Conflicting or terminal outcome")
        key = prior.digest
        prior = db.scalar(select(Outcome).where(Outcome.previous == key))
    if state == "remedied" and not db.get(Outcome, key):
        raise Held("Remediation needs a previous failure or dispute")
    terms = {"actor": actor, "reference": reference, "state": state, "previous": key}
    intent = intent_for(db, "outcome", context, {actor: None}, terms)
    intent["outcome"] = terms
    sources = _sources(db, intent)
    did = digest(intent)
    _bind_sources(db, intent, sources)
    db.add(
        Admission(
            digest=did,
            intent=intent,
            profiles={},
            observations=[ref for _, _, ref in sources],
            assessed=int(utc_now().timestamp()),
        )
    )
    db.add(
        Outcome(
            digest=did, actor=actor, context=context, reference=reference, previous=key, state=state
        )
    )
    db.flush()


def revalidate(db: Session, decision: Admission) -> None:
    from siri.crypto_gate.state_machine import evaluate_trust_gate

    intent = decision.intent
    if decision.digest != digest(intent):
        raise Held("Decision changed")
    current = {ref for _, _, ref in _sources(db, intent)}
    if len(current.intersection(decision.observations)) < 2:
        raise Held("Original independent sources no longer valid")
    for who in intent["parties"]:
        profile = history(db, who, intent["context"])
        ok, _, why = evaluate_trust_gate(
            profile=profile,
            requested_exposure_units=float(Fraction(intent["exposure"])),
            policy=AdaptiveDefensePolicy(policy_version=POLICY),
        )
        if not ok:
            raise Held(why)


def audited(
    db: Session, action: str, context: str, parties: set[str], terms: Data, exposure: Fraction
) -> bool:
    """Verify a completed posting at its decision time, independent of later revocations.

    This is strictly for accounting. Never use historical proof to authorize a new write.
    """
    domain = db.get(Domain, 1)
    if domain is None:
        return False
    actors = []
    for actor in sorted(parties):
        pinned = db.get(PrincipalPin, actor)
        if not pinned:
            return False
        actors.append(pinned)
    expected = _intent(domain, action, context, actors, terms, exposure)
    decision = db.get(Admission, digest(expected))
    if not decision or decision.intent != expected:
        return False
    owners = {p.controller for p in actors}
    origins = {p.origin for p in actors}
    sources: set[str] = set()
    for ref in decision.observations:
        row = db.get(Observation, ref)
        if not row:
            return False
        env = SignedEnvelope.model_validate(row.envelope)
        a = Attestation.model_validate(env.payload)
        p = db.get(PrincipalPin, a.witness)
        if (
            not p
            or env.signer_id != p.actor
            or env.payload_sha256 != ref
            or a.claim != decision.digest
            or a.verdict != "supports"
            or p.witness_scope not in {"*", context}
            or not 0
            <= decision.assessed - a.observed
            <= (86400 if a.method == "inspection" else 300)
            or p.controller in owners
            or p.origin in origins
            or a.source_sha256 in sources
            or not verify_signed_envelope(env, p.public, require_multihash=True)
        ):
            return False
        owners.add(p.controller)
        origins.add(p.origin)
        sources.add(a.source_sha256)
    return len(sources) >= 2
