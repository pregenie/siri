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

from siri.crypto_gate import constitution as law
from siri.crypto_gate import graduation, witnesses
from siri.crypto_gate.constitution import POLICY as POLICY
from siri.crypto_gate.constitution import Held as Held
from siri.crypto_gate.primitives import SignedEnvelope, canonical_json_bytes, verify_signed_envelope
from siri.crypto_gate.schema import AdaptiveDefensePolicy, TrustProfile, TruthObservation
from siri.provenance import sha256_bytes, utc_now
from siri.storage.models import CreditIdentityRecord, ProvenExclusionRecord
from siri.storage.participation import (
    Admission,
    DecisionIndex,
    Directive,
    Domain,
    Observation,
    ObservationTime,
    Outcome,
    OutcomeSource,
    PrincipalPin,
)

Data = dict[str, Any]
Verdict = Literal["fulfilled", "disputed", "failed", "remedied"]
HEX = r"^[0-9a-f]{64}$"


class Attestation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    purpose: Literal["siri.observation.v1"]
    witness: str
    claim: str = Field(pattern=HEX)
    statement: str | None = Field(default=None, pattern=HEX)
    source_sha256: str = Field(pattern=HEX)
    lineage: list[str] = Field(default_factory=list, max_length=24)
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
    law.device(db, a.witness, "witness")
    import re

    if any(not re.fullmatch(HEX, root) for root in a.lineage):
        raise Held("Invalid upstream lineage")
    if a.observed > law.now():
        raise Held("Future observation")
    if not a.statement:
        raise Held("Observation must identify the statement")
    if not db.get(Observation, envelope.payload_sha256):
        db.add(
            ObservationTime(
                digest=envelope.payload_sha256,
                received=law.now(),
                objection=a.statement if a.verdict == "contradicts" else None,
            )
        )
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
    policy = law.current(db)
    critical = (
        exposure > 10
        or action in {"import_release", "adopt_release", "raise_exposure"}
        or (
            action
            in {
                "deliver",
                "DeliveryReceipt",
                "MultilateralOffset",
                "settle",
                "receipt",
                "lock",
                "retire",
                "fund",
                "refund",
            }
            and Fraction(str(terms.get("risk_units", 0))) > 100
        )
    )
    intent = _intent(domain, action, context, people, terms, exposure)
    intent.update(
        protocol=law.PROTOCOL,
        manifest=policy.digest,
        critical=critical,
        subjects={p.actor: law.enrolled(db, p.actor).subject for p in people},
    )
    if action != "exclude":
        intent["devices"] = {
            p.actor: law.device(db, p.actor, action, strong=critical).digest for p in people
        }
    intent["panel"] = witnesses.panel(db, intent, people)
    intent["reviewer_devices"] = {
        name: law.device(db, name, "witness", strong=critical or action == "exclude").digest
        for name in intent["panel"]
    }
    return intent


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


def statement(intent: Data) -> str:
    """Retain fresh dissent for the same facts across reviewer or device changes."""
    return digest(
        {k: intent[k] for k in ("domain", "action", "context", "subjects", "terms_sha256")}
    )


def _reviewer_at_decision(db: Session, intent: Data, name: str) -> PrincipalPin | None:
    """Recover the witness key and scope as they stood at settlement."""
    ref = intent.get("reviewer_devices", {}).get(name)
    device = db.get(Directive, ref) if ref else None
    if not device or law.digest(device.body) != ref or device.body.get("kind") != "device":
        return None
    credential = db.get(Directive, device.body["enrollment"])
    if not credential or law.digest(credential.body) != credential.digest:
        return None
    who = law.Enrollment.model_validate(credential.body)
    if who.actor != name or who.public != device.body["public"]:
        return None
    return PrincipalPin(
        actor=name,
        public=who.public,
        controller=who.controller,
        origin=who.origin,
        witness_scope=who.scope,
        active=True,
    )


def _sources(
    db: Session,
    intent: Data,
    *,
    historical: Admission | None = None,
    required: list[str] | None = None,
) -> list[tuple[Attestation, PrincipalPin, str]]:
    """Recheck signatures, lineage and control. One source cannot corroborate itself."""
    claim = digest(intent)
    if not historical:
        if (
            intent.get("policy") != POLICY
            or intent.get("manifest") != law.current(db).digest
            or intent.get("protocol") != law.PROTOCOL
        ):
            raise Held("Requalification required")
        for actor, ref in intent.get("devices", {}).items():
            if law.device(db, actor, intent["action"], strong=intent["critical"]).digest != ref:
                raise Held("Device authorization changed")
    people = [principal(db, a, None if historical else k) for a, k in intent["parties"].items()]
    controllers = {p.controller for p in people}
    origins = {p.origin for p in people}
    roots: set[str] = set()
    accepted = []
    panel = set(intent["panel"])
    methods = set()
    latest = 0
    now = law.now()
    subject = statement(intent)
    objections = select(ObservationTime.digest).where(
        ObservationTime.objection == subject, ObservationTime.received >= now - law.DAY
    )
    rows = db.scalars(
        select(Observation)
        .where(or_(Observation.claim == claim, Observation.digest.in_(objections)))
        .order_by(Observation.digest)
    )
    for row in rows:
        env = SignedEnvelope.model_validate(row.envelope)
        try:
            if historical and row.digest in historical.observations:
                a = Attestation.model_validate(env.payload)
                principal(db, a.witness)
                snapshot = _reviewer_at_decision(db, intent, a.witness)
                if (
                    not snapshot
                    or env.signer_id != snapshot.actor
                    or not verify_signed_envelope(env, snapshot.public, require_multihash=True)
                ):
                    raise Held("Invalid archived witness")
                p = snapshot
            else:
                a, p = _verify(db, env)
                active = law.device(db, p.actor, "witness")
                if (
                    a.verdict == "supports"
                    and intent["reviewer_devices"].get(p.actor) != active.digest
                ):
                    continue
        except Held:
            continue
        if (
            a.statement != subject
            or (a.claim != claim and a.verdict != "contradicts")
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
        # Rechecking an existing decision must retain the precise supporting receipts.
        # New objections above still apply even if they arrived after authorization.
        if required is not None and row.digest not in required:
            continue
        if historical and row.digest not in historical.observations:
            continue
        ancestry = {a.source_sha256, *a.lineage}
        if (
            p.actor not in panel
            or p.controller in controllers
            or p.origin in origins
            or roots.intersection(ancestry)
        ):
            continue
        controllers.add(p.controller)
        origins.add(p.origin)
        roots.update(ancestry)
        methods.add(a.method)
        stamp = db.get(ObservationTime, row.digest)
        if not stamp:
            raise Held("Missing local receipt time")
        latest = max(latest, stamp.received)
        accepted.append((a, p, row.digest))
    if len(panel) < 2 or len(accepted) != len(panel):
        raise Held("Two fresh independent observations and all selected reviewers required", intent)
    if len(panel) >= 3 and ("reproduction" not in methods or len(methods) < 2):
        raise Held("Audit requires reproduction and a distinct method", intent)
    if (
        not historical
        and intent["critical"]
        and intent["action"]
        in {
            "SpendSavings",
            "settle",
            "receipt",
            "DeliveryReceipt",
            "MultilateralOffset",
            "deliver",
            "lock",
            "retire",
            "fund",
            "refund",
        }
        and law.now() - latest < 30
    ):
        raise Held("Independent review period open", intent)
    return accepted


def history(db: Session, actor: str, context: str) -> TrustProfile:
    principal(db, actor)
    profile = TrustProfile(peer_id=actor, activity_context=context)
    origins: set[str] = set()
    samples = []
    for item in graduation.opening(db, actor, context):
        profile.total_commitments += 1
        profile.fulfilled_commitments += int(item.outcome == "fulfilled")
        profile.remedied_failures += int(item.outcome == "remedied")
        profile.unresolved_disputes += int(item.outcome == "disputed")
        if item.outcome == "fulfilled":
            samples.append((item.at, item.counterparty, float(item.amount)))
        origins.update(("independent-evaluation", "independent-reproduction"))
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
            or actor not in admission.intent["parties"]
        ):
            raise Held("Invalid outcome lineage")
        if admission.intent.get("policy") != POLICY:
            if event.digest not in replaced and event.state in {"failed", "disputed"}:
                profile.total_commitments += 1
                profile.unresolved_disputes += int(event.state == "disputed")
            continue
        if admission.intent["subjects"].get(actor) != law.enrolled(db, actor).subject:
            raise Held("History linked to a different subject")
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
        if (
            event.state == "fulfilled"
            and admission.intent.get("delivered")
            and len(admission.intent["parties"]) > 1
        ):
            samples.append(
                (
                    admission.assessed,
                    admission.intent["counterparty"],
                    float(Fraction(admission.intent["delivered"])),
                )
            )
        profile.total_commitments += 1
        profile.fulfilled_commitments += int(event.state == "fulfilled")
        profile.remedied_failures += int(event.state == "remedied")
        profile.unresolved_disputes += int(event.state == "disputed")
    profile.independent_witness_origins = sorted(origins)
    graduation.metrics(profile, samples)
    profile.is_newcomer = profile.total_commitments == 0
    return profile


def _bind_sources(
    db: Session, intent: Data, sources: list[tuple[Attestation, PrincipalPin, str]]
) -> None:
    event = intent["outcome"]
    for source in {ref for a, _, _ in sources for ref in (a.source_sha256, *a.lineage)}:
        key = digest({"actor": event["actor"], "context": intent["context"], "source": source})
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
    delivered: tuple[str, Fraction] | None = None,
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
    if delivered and completion:
        other, amount = delivered
        if other == completion[0] or other not in parties or amount <= 0:
            raise Held("Missing counterparty or amount")
        intent.update(delivered=str(amount), counterparty=intent["subjects"][other])
    sources = _sources(db, intent)
    profiles = {}
    for who in parties:
        profile = history(db, who, context)
        ok, _, why = evaluate_trust_gate(
            profile=profile,
            requested_exposure_units=float(exposure),
            policy=AdaptiveDefensePolicy(policy_version=POLICY),
        )
        if not ok and action != "exclude":
            raise Held(f"DeniedTrust for {who}: {why}", intent)
        profiles[who] = profile.model_dump()
    try:
        law.authorize(db, intent)
    except Held as exc:
        raise Held(exc.reason, intent) from exc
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
        witnesses.record(db, intent)
        if context == "mesh/" + action:
            db.merge(
                DecisionIndex(
                    terms=mesh_index(action, next(iter(parties)), terms), admission=decision.digest
                )
            )
        if action == "SpendSavings":
            idx = digest({"terms": intent["terms_sha256"], "context": context})
            db.add(DecisionIndex(terms=idx, admission=decision.digest))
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
        for a, p, ref in _sources(db, decision.intent, required=decision.observations)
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
    witnesses.record(db, intent)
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


def mesh_index(action: str, actor: str, terms: Data) -> str:
    return digest({"mesh": action, "actor": actor, "payload": terms})


def revalidate(db: Session, decision: Admission) -> None:
    from siri.crypto_gate.state_machine import evaluate_trust_gate

    intent = decision.intent
    if decision.digest != digest(intent):
        raise Held("Decision changed")
    current = {ref for _, _, ref in _sources(db, intent, required=decision.observations)}
    law.authorize(db, intent)
    if current != set(decision.observations):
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
    idx = db.get(DecisionIndex, digest({"terms": expected["terms_sha256"], "context": context}))
    if not idx:
        expected["policy"] = "participation-v1"

    decision = db.get(Admission, idx.admission if idx else digest(expected))
    if (
        not decision
        or digest(decision.intent) != decision.digest
        or any(decision.intent.get(k) != v for k, v in expected.items())
    ):
        return False
    owners = {p.controller for p in actors}
    origins = {p.origin for p in actors}
    reviewers: set[str] = set()
    methods: set[str] = set()
    sources: set[str] = set()
    for ref in decision.observations:
        row = db.get(Observation, ref)
        if not row:
            return False
        env = SignedEnvelope.model_validate(row.envelope)
        a = Attestation.model_validate(env.payload)
        p = (
            _reviewer_at_decision(db, decision.intent, a.witness)
            if idx
            else db.get(PrincipalPin, a.witness)
        )
        if (
            not p
            or env.signer_id != p.actor
            or env.payload_sha256 != ref
            or a.claim != decision.digest
            or (idx and a.statement != statement(decision.intent))
            or a.verdict != "supports"
            or p.witness_scope not in {"*", context}
            or not 0
            <= decision.assessed - a.observed
            <= (86400 if a.method == "inspection" else 300)
            or p.controller in owners
            or p.origin in origins
            or sources.intersection({a.source_sha256, *a.lineage})
            or not verify_signed_envelope(env, p.public, require_multihash=True)
        ):
            return False
        owners.add(p.controller)
        origins.add(p.origin)
        sources.update({a.source_sha256, *a.lineage})
        reviewers.add(p.actor)
        methods.add(a.method)
    if idx and (
        reviewers != set(decision.intent["panel"])
        or (len(reviewers) >= 3 and ("reproduction" not in methods or len(methods) < 2))
    ):
        return False
    return len(reviewers) >= 2
