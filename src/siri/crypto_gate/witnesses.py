"""The receiver selects independent reviewers before observations are submitted."""

import hashlib
import hmac
from collections import Counter
from itertools import combinations

from sqlalchemy import select
from sqlalchemy.orm import Session

from siri.crypto_gate import constitution as law
from siri.storage.models import ProvenExclusionRecord
from siri.storage.participation import LocalSecret, PrincipalPin, WitnessUse


def panel(db: Session, intent: law.Data, people: list[PrincipalPin]) -> list[str]:
    secret = db.get(LocalSecret, 1)
    if not secret:
        raise law.Held("Missing local witness selection seed")
    # Private assignment stays fixed for a party and day, independent of request IDs.
    seed = {
        "context": intent["context"],
        "parties": sorted(intent["parties"]),
        "epoch": law.now() // law.DAY,
    }

    def rank(who: str) -> bytes:
        return hmac.digest(
            bytes.fromhex(secret.seed),
            law.digest({**seed, "candidate": who}).encode(),
            hashlib.sha256,
        )

    actors = set(intent["parties"])
    controllers = {p.controller for p in people}
    origins = {p.origin for p in people}
    links: set[str] = set()
    for party in people:
        roots = set(law.enrolled(db, party.actor).affiliations)
        law.check(not links.intersection(roots), "Parties share an affiliation")
        links.update(roots)
    # Reciprocal endorsement and frequent reliance on the same reviewer are risk
    # signals, never grounds for permanent exclusion.
    rows = list(
        db.scalars(
            select(WitnessUse).where(
                WitnessUse.recorded >= law.now() - 30 * law.DAY,
                (WitnessUse.party.in_(actors)) | (WitnessUse.witness.in_(actors)),
            )
        )
    )
    reciprocal = {r.party for r in rows if r.witness in actors}
    frequency = Counter(r.witness for r in rows if r.party in actors)
    pool = db.scalars(
        select(PrincipalPin).where(
            PrincipalPin.active.is_(True), PrincipalPin.witness_scope.in_(["*", intent["context"]])
        )
    )
    excluded = set(
        db.scalars(
            select(ProvenExclusionRecord.actor_id).where(ProvenExclusionRecord.active.is_(True))
        )
    )
    eligible = []
    for p in pool:
        if (
            p.actor in excluded
            or p.controller in controllers
            or p.origin in origins
            or p.actor in reciprocal
        ):
            continue
        try:
            law.device(
                db, p.actor, "witness", strong=intent["critical"] or intent["action"] == "exclude"
            )
            person = law.enrolled(db, p.actor)
        except law.Held:
            continue
        if not links.intersection(person.affiliations):
            eligible.append(person)
    eligible.sort(key=lambda p: (frequency[p.actor] // 3, rank(p.actor)))
    audit = (
        intent["critical"]
        or intent["action"] == "exclude"
        or any(v >= 3 for v in frequency.values())
        or rank("audit")[0] < 26
    )
    count = 3 if audit else 2
    for group in combinations(eligible[:64], count):
        if len({g.origin for g in group}) != count or len({g.controller for g in group}) != count:
            continue
        affiliations = [x for g in group for x in g.affiliations]
        if len(affiliations) != len(set(affiliations)):
            continue
        return [g.actor for g in group]
    raise law.Held("Insufficient independent reviewers for receiver-selected panel")


def record(db: Session, intent: law.Data) -> None:
    for party in intent["parties"]:
        for witness in intent["panel"]:
            key = law.digest({"intent": intent, "actor": party, "witness": witness})
            db.add(WitnessUse(key=key, party=party, witness=witness, recorded=law.now()))
