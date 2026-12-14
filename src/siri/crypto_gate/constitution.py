"""Receiver-controlled policy, credentials and review. No remote trust on first use."""

from __future__ import annotations

import hashlib
import secrets
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from siri.crypto_gate.primitives import SignedEnvelope, canonical_json_bytes, verify_signed_envelope
from siri.provenance import utc_now
from siri.storage.models import CreditIdentityRecord, ProvenExclusionRecord
from siri.storage.participation import (
    AuthorityHead,
    DeviceRisk,
    Directive,
    Domain,
    LocalSecret,
    PrincipalPin,
    Reservation,
)

Data = dict[str, Any]
FOUNDATION = (
    "SIRI exists to advance human sovereignty through continuously improving, open and "
    "independently operable artificial intelligence. Participation is voluntary. Each person "
    "retains control of their information, property, devices and choice to leave.\n\n"
    "Before accepting a consequential action, each receiving node must verify the claim, the "
    "authority of the people and systems involved, and their demonstrated reliability for "
    "that particular activity. Require independently selected evidence, account for shared "
    "control and sources, and preserve uncertainty and dissent. Limit new authority by time, "
    "diversity, scale and outcomes. Carry accountability across changes of identity and "
    "device while minimizing personal information.\n\n"
    "Apply the same limits to SIRI, its operators and its governing bodies. Require fresh "
    "device assurance, independent confirmation of consequential delegations, separation of "
    "powers, recorded reasons, a right of appeal and a path to recovery. Admit protected "
    "operations only under a current, independently approved policy. Nobody may compel "
    "installation on another person's equipment or use a policy update to remove these "
    "protections."
)
CONSTITUTION = hashlib.sha256(FOUNDATION.encode()).hexdigest()
PROTOCOL = 2
POLICY = "participation-v2"
DAY = 86400
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Label = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^\S(.*\S)?$")]
Role = Literal[
    "release",
    "registrar",
    "investigation",
    "appeal",
    "attestor",
    "test",
    "implementation",
    "evaluation",
    "reproduction",
    "proposal",
]


def digest(data: Data) -> str:
    return hashlib.sha256(canonical_json_bytes(data)).hexdigest()


def now() -> int:
    return int(utc_now().timestamp())


class Held(PermissionError):
    def __init__(self, reason: str, intent: Data | None = None):
        self.intent, self.reason = intent, reason
        super().__init__(
            f"HeldForEvidence: {reason}"
            + (f" {canonical_json_bytes(intent).decode()}" if intent else "")
        )


def check(condition: object, reason: str) -> None:
    if not condition:
        raise Held(reason)


@lru_cache(maxsize=1)
def build_digest() -> str:
    """Portable digest of installed enforcement sources, excluding caches and runtime data."""
    root = Path(__file__).resolve().parents[1]
    return digest(
        {
            p.relative_to(root).as_posix(): hashlib.sha256(
                p.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            for p in root.rglob("*.py")
        }
    )


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Officer(Strict):
    public: Hash
    controller: Label
    origin: Label
    role: Role


class Policy(Strict):
    kind: Literal["policy"]
    network: Hash
    revision: int = Field(ge=1)
    previous: Hash
    issued: int
    expires: int
    protocol: int = Field(ge=2)
    rules: Literal["participation-v2"]
    constitution: Hash
    build: Hash
    test_contract: Hash
    evaluation: Hash
    reproduction: Hash
    officers: dict[Label, Officer] = Field(max_length=100)
    revoked: list[Hash]
    suspensions: dict[Hash, Hash]
    reinstatements: dict[Hash, Hash]

    @model_validator(mode="after")
    def valid(self) -> Policy:
        officers = list(self.officers.values())
        for field in ("controller", "public", "origin"):
            if len({getattr(o, field) for o in officers}) != len(officers):
                raise ValueError("Policy officers must be independently controlled")
        counts: Counter[str] = Counter(o.role for o in officers)
        if any(counts[role] < n for role, n in REQUIRED.items()):
            raise ValueError("Insufficient independent roles")
        if not 0 < self.expires - self.issued <= 30 * DAY:
            raise ValueError("Policy lifetime exceeds 30 days")
        if len({self.test_contract, self.evaluation, self.reproduction}) != 3:
            raise ValueError("Independent release evidence must be distinct")
        if len(set(self.suspensions.values())) != len(self.suspensions):
            raise ValueError("Each suspension requires its own case")
        if any(o.public in self.revoked for o in officers):
            raise ValueError("Revoked officer")
        return self


REQUIRED = {
    "release": 3,
    "registrar": 2,
    "investigation": 2,
    "appeal": 2,
    "attestor": 1,
    "test": 1,
    "implementation": 1,
    "evaluation": 1,
    "reproduction": 1,
    "proposal": 1,
}
RELEASE = {
    "release": 2,
    "test": 1,
    "implementation": 1,
    "evaluation": 1,
    "reproduction": 1,
    "proposal": 1,
}


class Order(Strict):
    network: Hash
    policy: Hash
    previous: Hash
    issued: int
    expires: int
    actor: Label


class Enrollment(Order):
    kind: Literal["enrollment"]
    subject: Hash
    public: Hash
    recovery: Hash
    controller: Label
    origin: Label
    scope: str = Field(max_length=160)
    affiliations: list[Hash] = Field(default_factory=list, max_length=32)
    qualification: list[Label] = Field(default_factory=list, max_length=32)
    proof: Hash


class Device(Order):
    kind: Literal["device"]
    enrollment: Hash
    public: Hash
    protocol: int
    build: Hash
    challenge: Hash
    measurement: Hash
    assurance: Literal["software", "hardware", "quarantine"]
    operations: list[Label] = Field(min_length=1, max_length=64)


class Case(Order):
    kind: Literal["investigate", "appeal", "restore", "uphold", "recover", "clear"]
    target: Hash
    reason: Label
    evidence: Hash


class Confirmation(Order):
    kind: Literal["confirm"]
    claim: Hash
    device: Hash


class Prior(Strict):
    reference: Hash
    counterparty: Hash
    at: int
    amount: int = Field(ge=1, le=10**12)
    outcome: Literal["fulfilled", "failed", "remedied", "disputed"]


class History(Order):
    """Independently audited opening history. No self-declared summary scores."""

    kind: Literal["history"]
    context: Label
    subject: Hash
    records: list[Prior] = Field(min_length=1, max_length=1000)


Action = Enrollment | Device | Case | Confirmation | History
ORDER = TypeAdapter(Action)


def stream(kind: str, key: str = "") -> str:
    return digest({"kind": kind, "key": key})


def head(db: Session, kind: str, key: str = "") -> Directive | None:
    ref = db.get(AuthorityHead, stream(kind, key))
    if ref is None:
        return None
    event = db.get(Directive, ref.digest)
    if not event or event.stream != ref.stream or digest(event.body) != ref.digest:
        raise Held("Invalid signed history")
    return event


def previous(db: Session, kind: str, key: str = "") -> str:
    row = head(db, kind, key)
    return row.digest if row else stream(kind, key)


def target(cmd: Action) -> tuple[str, str]:
    if isinstance(cmd, Confirmation):
        return cmd.kind, digest({"actor": cmd.actor, "claim": cmd.claim})
    if isinstance(cmd, History):
        return cmd.kind, digest({"actor": cmd.actor, "context": cmd.context})
    if isinstance(cmd, Case):
        return "case", cmd.target
    return cmd.kind, cmd.actor


def _append(
    db: Session, kind: str, key: str, body: Data, signatures: list[SignedEnvelope]
) -> Directive:
    check(body["previous"] == previous(db, kind, key), "Stale or conflicting signed history")
    address = stream(kind, key)
    event = Directive(
        digest=digest(body),
        stream=address,
        previous=body["previous"],
        body=body,
        signatures=[e.model_dump(mode="json") for e in signatures],
        recorded=now(),
    )
    db.add(event)
    db.merge(AuthorityHead(stream=address, digest=event.digest))
    db.flush()
    return event


def _signers(body: Data, signatures: list[SignedEnvelope]) -> set[str]:
    keys: set[str] = set()
    for env in signatures:
        check(
            env.public_key_hex not in keys
            and env.payload_sha256 == digest(body)
            and verify_signed_envelope(env, require_multihash=True),
            "Invalid or duplicate authorization",
        )
        keys.add(env.public_key_hex)
    return keys


def quorum(
    policy: Policy, keys: set[str], expected: dict[str, int], party: Enrollment | None = None
) -> None:
    counts: Counter[str] = Counter(
        o.role
        for o in policy.officers.values()
        if o.public in keys
        and (
            not party
            or (
                o.controller != party.controller
                and o.origin != party.origin
                and o.public not in (party.public, party.recovery)
            )
        )
    )
    check(all(counts[k] >= n for k, n in expected.items()), "Missing independent authorizations")


def current(db: Session) -> Directive:
    row = head(db, "policy")
    if not row:
        raise Held("No locally approved protocol and release policy")
    check(
        row.body["issued"] <= now() < row.body["expires"]
        and row.body["protocol"] == PROTOCOL
        and row.body["constitution"] == CONSTITUTION
        and row.body["rules"] == POLICY
        and row.body["build"] == build_digest(),
        "Expired or incompatible participation policy",
    )
    return row


def status(db: Session) -> Data:
    public: Data = dict(
        protocol=PROTOCOL, rules=POLICY, build=build_digest(), constitution=CONSTITUTION
    )
    try:
        active = current(db)
    except Held as exc:
        return dict(**public, ready=False, reason=exc.reason)
    return dict(
        **public,
        ready=True,
        policy=active.digest,
        revision=active.body["revision"],
        expires=active.body["expires"],
    )


def install(db: Session, body: Data, signatures: list[SignedEnvelope], *, anchor: str = "") -> str:
    """Explicit genesis approval, then forward-only updates signed under both rosters."""
    return _install(db, body, signatures, anchor, True)


def synchronize(db: Session, chain: list[list[SignedEnvelope]], *, anchor: str = "") -> str:
    """Replay a contiguous signed policy chain atomically. Only the tip can become active."""
    check(chain and all(chain), "Missing policy signatures")
    with db.begin_nested():
        for i, signatures in enumerate(chain):
            result = _install(db, signatures[0].payload, signatures, anchor, i == len(chain) - 1)
        return result


def _install(
    db: Session, body: Data, signatures: list[SignedEnvelope], anchor: str, tip: bool
) -> str:
    policy = Policy.model_validate(body)
    old = head(db, "policy")
    check(
        policy.issued <= now()
        and (not tip or now() < policy.expires)
        and policy.protocol == PROTOCOL,
        "Cannot activate an expired or unsupported policy",
    )
    check(policy.constitution == CONSTITUTION, "Protected principles differ")
    check(
        not tip or policy.build == build_digest(),
        "Installed code differs from the approved release",
    )
    keys = _signers(body, signatures)
    quorum(policy, keys, RELEASE)
    if old:
        prior = Policy.model_validate(old.body)
        removed = prior.suspensions.keys() - policy.suspensions.keys()
        added = policy.suspensions.keys() - prior.suspensions.keys()
        check(
            removed == policy.reinstatements.keys()
            and all(
                policy.suspensions[k] == prior.suspensions[k]
                for k in prior.suspensions.keys() & policy.suspensions.keys()
            ),
            "An open case cannot be changed or removed without a ruling",
        )
        if removed:
            quorum(prior, keys, {"appeal": 2})
            quorum(policy, keys, {"appeal": 2})
        if added:
            quorum(prior, keys, {"investigation": 2})
            quorum(policy, keys, {"investigation": 2})
        check(
            policy.network == prior.network
            and policy.revision == prior.revision + 1
            and policy.issued >= prior.issued
            and policy.constitution == prior.constitution
            and set(prior.revoked) <= set(policy.revoked),
            "Rollback or change to protected principles",
        )
        quorum(prior, keys, RELEASE)
        for controller in ("controller", "origin", "public"):
            roles = {getattr(o, controller): o.role for o in prior.officers.values()}
            check(
                all(
                    roles.get(getattr(o, controller), o.role) == o.role
                    for o in policy.officers.values()
                ),
                "Officer role conflict across policy revisions",
            )
    else:
        check(not policy.reinstatements, "No previous cases at genesis")
        if policy.suspensions:
            quorum(policy, keys, {"investigation": 2})
        check(
            anchor == digest(body) and policy.revision == 1,
            "Verify and pin the genesis digest offline",
        )
    if not db.get(Domain, 1):
        db.add(Domain(slot=1, name=secrets.token_hex(32)))
    if not db.get(LocalSecret, 1):
        db.add(LocalSecret(slot=1, seed=secrets.token_hex(32)))
    return _append(db, "policy", "", body, signatures).digest


def _reserve(db: Session, kind: str, value: str, actor: str) -> None:
    tag = stream(kind, value)
    known = db.get(Reservation, tag)
    check(not known or known.actor == actor, "Identifier already belongs to a different identity")
    if not known:
        db.add(Reservation(tag=tag, actor=actor))


def enrolled(db: Session, actor: str, *, active: bool = True) -> Enrollment:
    event = head(db, "enrollment", actor)
    if not event:
        raise Held("Independent enrollment required")
    person = Enrollment.model_validate(event.body)
    if active:
        policy = current(db)
        check(
            person.policy == policy.digest
            and person.expires > now()
            and person.subject not in policy.body["suspensions"]
            and not {person.public, person.recovery}.intersection(policy.body["revoked"]),
            "Expired or revoked eligibility",
        )
        pin = db.get(PrincipalPin, actor)
        check(
            pin
            and pin.active
            and (pin.public, pin.controller, pin.origin, pin.witness_scope)
            == (person.public, person.controller, person.origin, person.scope),
            "Enrollment mismatch",
        )
    return person


def device(db: Session, actor: str, operation: str, *, strong: bool = False) -> Directive:
    person = enrolled(db, actor)
    event = head(db, "device", actor)
    risk = db.get(DeviceRisk, person.public)
    check(not risk or not risk.suspended, "Quarantined device")
    if not event:
        raise Held("Device verification required")
    body = Device.model_validate(event.body)
    policy = current(db)
    check(
        body.enrollment == previous(db, "enrollment", person.actor)
        and body.policy == policy.digest
        and body.expires > now()
        and body.public == person.public
        and body.assurance != "quarantine"
        and (operation in body.operations or "*" in body.operations)
        and (not strong or body.assurance == "hardware"),
        "Device assurance, freshness or scope insufficient",
    )
    return event


def _enroll(db: Session, policy: Policy, cmd: Enrollment, keys: set[str]) -> None:
    quorum(policy, keys, {"registrar": 2}, cmd)
    if cmd.qualification:
        quorum(policy, keys, {"evaluation": 1, "reproduction": 1}, cmd)
    check(cmd.scope == cmd.scope.strip(), "Noncanonical witness scope")
    check(
        cmd.public != cmd.recovery and cmd.public in keys and cmd.recovery in keys,
        "Prove control of both the participant and independent recovery key",
    )
    check(
        all(
            o.public not in {cmd.public, cmd.recovery}
            and o.controller != cmd.controller
            and o.origin != cmd.origin
            for o in policy.officers.values()
        ),
        "Officer conflict",
    )
    old = head(db, "enrollment", cmd.actor)
    pin = db.get(PrincipalPin, cmd.actor)
    if old:
        prior = Enrollment.model_validate(old.body)
        check(
            (prior.subject, prior.controller, prior.origin)
            == (cmd.subject, cmd.controller, cmd.origin)
            and set(prior.affiliations) <= set(cmd.affiliations),
            "Identity or control changed",
        )
        check(prior.recovery in keys, "Existing recovery authority required")
        if (
            prior.public != cmd.public
            or prior.recovery != cmd.recovery
            or not pin
            or not pin.active
        ):
            quorum(policy, keys, {"appeal": 2}, cmd)
            check(
                not db.scalar(
                    select(ProvenExclusionRecord).where(
                        ProvenExclusionRecord.actor_id == cmd.actor,
                        ProvenExclusionRecord.active.is_(True),
                    )
                ),
                "Resolve exclusion before rotation",
            )
            check(
                (
                    not db.get(Reservation, stream("key", cmd.recovery))
                    or prior.recovery == cmd.recovery
                )
                and (
                    not db.get(Reservation, stream("key", cmd.public)) or prior.public == cmd.public
                ),
                "Retired key cannot return",
            )
            credit = db.get(CreditIdentityRecord, cmd.actor)
            if credit and credit.public_key_hex != cmd.public:
                raise Held("Ledger key migration needs independent reconciliation")
    check(
        cmd.subject not in policy.suspensions
        and not {cmd.public, cmd.recovery}.intersection(policy.revoked),
        "Revoked enrollment",
    )
    credit = db.get(CreditIdentityRecord, cmd.actor)
    check(not credit or credit.public_key_hex == cmd.public, "Conflicting ledger identity")
    check(
        not db.scalar(
            select(PrincipalPin).where(
                PrincipalPin.public == cmd.public, PrincipalPin.actor != cmd.actor
            )
        ),
        "Reused key",
    )
    check(
        not db.scalar(
            select(ProvenExclusionRecord).where(
                ProvenExclusionRecord.active.is_(True),
                (ProvenExclusionRecord.actor_id == cmd.actor)
                | (ProvenExclusionRecord.actor_pubkey_hex.in_([cmd.public, cmd.recovery])),
            )
        ),
        "Resolve exclusion before enrolling",
    )
    if pin and not old:
        check(
            pin.active
            and pin.public == cmd.public
            and pin.controller == cmd.controller
            and pin.origin == cmd.origin
            and pin.witness_scope == cmd.scope,
            "Conflicting local pin",
        )
    for field, value in [
        ("key", cmd.public),
        ("key", cmd.recovery),
        ("subject", cmd.subject),
        ("controller", cmd.controller),
    ]:
        _reserve(db, field, value, cmd.actor)
    db.merge(
        PrincipalPin(
            actor=cmd.actor,
            public=cmd.public,
            controller=cmd.controller,
            origin=cmd.origin,
            witness_scope=cmd.scope,
            active=True,
        )
    )


def quarantine(db: Session, public: str, reason: str) -> None:
    db.merge(DeviceRisk(public=public, window=now(), commands=0, suspended=True, reason=reason))


def _case(db: Session, policy: Policy, cmd: Case, keys: set[str], who: Enrollment) -> None:
    prior = head(db, "case", cmd.target)
    if cmd.kind in {"recover", "clear"}:
        check(cmd.target == who.public and who.recovery in keys, "Independent recovery required")
        risk = db.get(DeviceRisk, who.public)
        if cmd.kind == "recover":
            db.merge(
                DeviceRisk(
                    public=who.public, window=now(), commands=0, suspended=True, reason=cmd.reason
                )
            )
        else:
            quorum(policy, keys, {"appeal": 2}, who)
            check(risk and risk.suspended, "No quarantine to lift")
            assert risk
            fresh = head(db, "device", who.actor)
            check(
                fresh
                and fresh.body["issued"] > risk.window
                and fresh.body["expires"] > now()
                and fresh.body["policy"] == current(db).digest
                and fresh.body["assurance"] == "hardware"
                and fresh.digest == cmd.evidence,
                "Fresh independent device verification required",
            )
            db.delete(risk)
        return
    if cmd.kind == "investigate":
        quorum(policy, keys, {"investigation": 2}, who)
        check(
            not prior or prior.body["kind"] == "investigate" and prior.body["expires"] <= now(),
            "Case already opened",
        )
        return
    if not prior and policy.suspensions.get(who.subject) == cmd.target:
        check(cmd.kind == "appeal" and who.recovery in keys, "Appeal must come from the subject")
        return
    check(prior and prior.body["actor"] == cmd.actor, "Unknown case")
    assert prior
    rec = db.scalar(
        select(ProvenExclusionRecord).where(
            ProvenExclusionRecord.actor_id == cmd.actor,
            ProvenExclusionRecord.proof_sha256 == cmd.target,
            ProvenExclusionRecord.active.is_(True),
        )
    )
    network_case = policy.suspensions.get(who.subject) == cmd.target
    check(rec or network_case, "No active exclusion for appeal")
    if cmd.kind == "appeal":
        check(
            prior.body["kind"] in {"investigate", "uphold"} and who.recovery in keys,
            "Appeal must come from the subject",
        )
    else:
        check(prior.body["kind"] == "appeal", "An appeal is required")
        quorum(policy, keys, {"appeal": 2}, who)
        original = db.get(Directive, prior.previous)
        while original and original.body["kind"] != "investigate":
            original = db.get(Directive, original.previous)
        if not original and network_case and not rec:
            return
        check(original, "Unknown investigation")
        assert original
        old_keys = {e["public_key_hex"] for e in original.signatures}
        check(not old_keys.intersection(keys), "Investigators cannot decide an appeal")
        if cmd.kind == "restore" and rec:
            rec.active = False


def apply(db: Session, body: Data, signatures: list[SignedEnvelope]) -> str:
    cmd = ORDER.validate_python(body)
    active = current(db)
    policy = Policy.model_validate(active.body)
    check(
        cmd.policy == active.digest
        and cmd.network == policy.network
        and policy.issued <= cmd.issued <= now() < cmd.expires <= policy.expires,
        "Stale authorization or wrong network",
    )
    keys = _signers(body, signatures)
    kind, key = target(cmd)
    check(previous(db, kind, key) == cmd.previous, "Stale or conflicting signed history")
    if isinstance(cmd, Enrollment):
        _enroll(db, policy, cmd, keys)
    else:
        person = enrolled(db, cmd.actor, active=not isinstance(cmd, Case))
        if isinstance(cmd, Device):
            quorum(policy, keys, {"attestor": 1}, person)
            check(
                cmd.public == person.public
                and cmd.enrollment == previous(db, "enrollment", person.actor)
                and cmd.build == policy.build
                and cmd.protocol == PROTOCOL
                and cmd.expires - cmd.issued <= 3600,
                "Device qualification mismatch",
            )
            _reserve(db, "challenge", cmd.challenge, digest(body))
            if cmd.assurance == "quarantine":
                quarantine(db, cmd.public, "Independent device quarantine")
            else:
                check(cmd.public in keys, "Device possession required")
        elif isinstance(cmd, Confirmation):
            check(
                person.recovery in keys
                and cmd.expires - cmd.issued <= 120
                and cmd.device == device(db, cmd.actor, "confirm", strong=True).digest,
                "Invalid secondary approval",
            )
        elif isinstance(cmd, History):
            quorum(policy, keys, {"registrar": 2, "evaluation": 1, "reproduction": 1}, person)
            from siri.storage.participation import Outcome

            check(
                cmd.subject == person.subject
                and not head(db, kind, key)
                and not db.scalar(
                    select(Outcome).where(
                        Outcome.actor == cmd.actor, Outcome.context == cmd.context
                    )
                ),
                "Opening evidence already supplied or activity started",
            )
            check(
                len({e.reference for e in cmd.records}) == len(cmd.records)
                and all(
                    e.at > 0 and e.at <= cmd.issued and e.counterparty != person.subject
                    for e in cmd.records
                ),
                "Invalid historical evidence",
            )
            for receipt in cmd.records:
                _reserve(db, "history/" + cmd.actor, receipt.reference, digest(body))
        else:
            _case(db, policy, cmd, keys, person)
    return _append(db, kind, key, body, signatures).digest


def authorize(db: Session, intent: Data) -> None:
    """Extra authority for high-risk actions. Ordinary proofs remain mandatory."""
    claim = digest(intent)
    if intent["action"] == "exclude":
        ruling = head(db, "case", claim)
        check(
            ruling
            and ruling.body["kind"] == "investigate"
            and ruling.body["expires"] > now()
            and ruling.body["policy"] == current(db).digest
            and ruling.body["actor"] in intent["parties"],
            "Independent investigation required",
        )
        return
    if not intent["critical"]:
        return
    for actor in intent["parties"]:
        who = enrolled(db, actor)
        check(
            intent["context"] in who.qualification,
            "Independent qualification for activity required",
        )
        approval = head(db, "confirm", digest({"actor": actor, "claim": claim}))
        check(
            approval
            and approval.body["expires"] > now()
            and approval.body["policy"] == current(db).digest
            and approval.body["device"] == device(db, actor, "confirm", strong=True).digest,
            "Fresh owner confirmation required",
        )
