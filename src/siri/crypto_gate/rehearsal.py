"""Signed synthetic inputs for demos only. Each instance owns a new throwaway ledger."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from siri.crypto_gate import constitution as law
from siri.crypto_gate import participation as gate
from siri.crypto_gate.primitives import Ed25519KeyPair, SignedEnvelope
from siri.storage.database import create_session_factory

T = TypeVar("T")


class Simulation:
    """Ephemeral, synthetic officers. Only for disposable ledgers with their own trust root."""

    def __init__(self) -> None:
        self.officers = {
            f"demo-{role}-{n}": Ed25519KeyPair(f"demo-{role}-{n}")
            for role, count in law.REQUIRED.items()
            for n in range(count)
        }
        self.network = secrets.token_hex(32)
        self.recovery: dict[str, Ed25519KeyPair] = {}
        self.inspectors = {
            f"example-inspector-{i}": Ed25519KeyPair(f"example-inspector-{i}") for i in range(5)
        }

    def policy(self, db: Session) -> law.Data:
        issued = law.now()
        return dict(
            kind="policy",
            network=self.network,
            revision=1,
            previous=law.stream("policy"),
            issued=issued,
            expires=issued + 7 * law.DAY,
            protocol=law.PROTOCOL,
            rules=law.POLICY,
            constitution=law.CONSTITUTION,
            build=law.build_digest(),
            test_contract="b" * 64,
            evaluation="d" * 64,
            reproduction="e" * 64,
            revoked=[],
            suspensions={},
            reinstatements={},
            officers={
                name: dict(
                    public=kp.public_key_hex, role=name.split("-")[1], controller=name, origin=name
                )
                for name, kp in self.officers.items()
            },
        )

    def signatures(self, data: law.Data, *roles: str) -> list[SignedEnvelope]:
        return [
            kp.sign_payload(data)
            for name, kp in self.officers.items()
            if name.split("-")[1] in roles
        ]

    def bootstrap(self, db: Session, *, witnesses: bool = True) -> None:
        if not law.head(db, "policy"):
            body = self.policy(db)
            law.install(db, body, self.signatures(body, *law.RELEASE), anchor=law.digest(body))
        if witnesses:
            for name, kp in self.inspectors.items():
                if not law.head(db, "enrollment", name):
                    self.join(db, name, kp, scope="*")

    def command(self, db: Session, kind: str, actor: str, **args: Any) -> law.Data:
        policy = law.current(db)
        issued = law.now()
        lifetime = {"device": 3600, "enrollment": law.DAY}.get(kind, 90)
        body = dict(
            kind=kind,
            actor=actor,
            network=self.network,
            policy=policy.digest,
            previous="0" * 64,
            issued=issued,
            expires=min(issued + lifetime, policy.body["expires"]),
            **args,
        )
        body["previous"] = law.previous(db, *law.target(law.ORDER.validate_python(body)))
        return body

    def join(
        self,
        db: Session,
        actor: str,
        kp: Ed25519KeyPair,
        scope: str = "",
        *,
        context: str = "",
        affiliations: list[str] | None = None,
        assurance: str = "hardware",
    ) -> None:
        recovery = self.recovery.setdefault(actor, Ed25519KeyPair("recovery-" + actor))
        body = self.command(
            db,
            "enrollment",
            actor,
            public=kp.public_key_hex,
            recovery=recovery.public_key_hex,
            controller=actor,
            origin=actor,
            scope=scope,
            proof="a" * 64,
            affiliations=affiliations or [],
            qualification=sorted(
                {
                    "release/default",
                    "trade/grain_drying",
                    "reciprocal/accepted_kg",
                    "commitment/kg_grade_a_wheat",
                    "commitment/cnc_hr",
                    "commitment/kwh",
                    "pool_dispatch",
                    "credits/transfer",
                    "credits/transfer/knowledge",
                    "backing/electricity",
                    "credits/market",
                    "credits/compute",
                    "credits/storage",
                    "credits/community/knowledge",
                    context or "example",
                }
            ),
            subject=gate.digest({"subject": actor}),
        )
        law.apply(
            db,
            body,
            [
                kp.sign_payload(body),
                recovery.sign_payload(body),
                *self.signatures(body, "registrar", "evaluation", "reproduction"),
            ],
        )
        self.verify_device(db, actor, kp, assurance)

    def verify_device(
        self, db: Session, actor: str, kp: Ed25519KeyPair, assurance: str = "hardware"
    ) -> None:
        body = self.command(
            db,
            "device",
            actor,
            enrollment=law.previous(db, "enrollment", actor),
            public=kp.public_key_hex,
            protocol=law.PROTOCOL,
            build=law.build_digest(),
            challenge=secrets.token_hex(32),
            measurement="a" * 64,
            assurance=assurance,
            operations=["*"],
        )
        law.apply(db, body, [kp.sign_payload(body), *self.signatures(body, "attestor")])

    def history(self, db: Session, actor: str, ctx: str) -> None:
        if law.head(db, "history", law.digest({"actor": actor, "context": ctx})):
            return
        records = [
            dict(
                reference=gate.digest({"job": i, "actor": actor, "activity": ctx}),
                at=law.now() - 2 * i * law.DAY,
                amount=1000,
                outcome="fulfilled",
                counterparty=gate.digest({"town": i % 20}),
            )
            for i in range(200)
        ]
        body = self.command(
            db,
            "history",
            actor,
            context=ctx,
            subject=gate.digest({"subject": actor}),
            records=records,
        )
        law.apply(db, body, self.signatures(body, "registrar", "evaluation", "reproduction"))

    def approvals(self, db: Session, intent: law.Data) -> None:
        claim = gate.digest(intent)
        if intent["action"] == "exclude" and not law.head(db, "case", claim):
            case = self.command(
                db,
                "investigate",
                next(iter(intent["parties"])),
                target=claim,
                reason="independent review",
                evidence=intent["terms_sha256"],
            )
            law.apply(db, case, self.signatures(case, "investigation"))
        if intent["critical"]:
            for actor, ref in intent["devices"].items():
                if not law.head(db, "confirm", gate.digest({"actor": actor, "claim": claim})):
                    confirm = self.command(db, "confirm", actor, claim=claim, device=ref)
                    law.apply(db, confirm, [self.recovery[actor].sign_payload(confirm)])

    def supply(self, db: Session, intent: law.Data) -> None:
        self.approvals(db, intent)
        for i, name in enumerate(intent["panel"]):
            witness = self.inspectors[name]
            gate.observe(
                db,
                witness.sign_payload(
                    {
                        "purpose": "siri.observation.v1",
                        "witness": name,
                        "claim": gate.digest(intent),
                        "statement": gate.statement(intent),
                        "observed": law.now(),
                        "method": "reproduction" if i == 2 else "inspection",
                        "verdict": "supports",
                        "source_sha256": gate.digest({"example": intent, "by": name}),
                    }
                ),
            )


class Rehearsal:
    def __init__(self) -> None:
        self._folder = TemporaryDirectory(prefix="siri-rehearsal-")
        self.url = f"sqlite:///{Path(self._folder.name) / 'scenario.db'}"
        self._factory = create_session_factory(self.url)
        self.sim = Simulation()
        with self._factory.begin() as db:
            self.sim.bootstrap(db)

    def enroll(self, *actors: str | Ed25519KeyPair) -> None:
        with self._factory.begin() as db:
            for actor in actors:
                kp = Ed25519KeyPair(actor) if isinstance(actor, str) else actor
                self.sim.join(db, kp.key_id, kp)

    def _supply(self, intent: gate.Data) -> None:
        with self._factory.begin() as db:
            self.sim.supply(db, intent)
            if intent["critical"]:
                from siri.storage.participation import ObservationTime

                for stamp in db.query(ObservationTime):
                    stamp.received = min(stamp.received, law.now() - 31)

    def prepare(
        self, action: str, context: str, kp: Ed25519KeyPair, payload: gate.Data, amount: int
    ) -> None:
        from fractions import Fraction

        with self._factory.begin() as db:
            intent = gate.intent_for(
                db, action, context, {kp.key_id: kp.public_key_hex}, payload, Fraction(amount)
            )
        self._supply(intent)

    def mesh(self, action: str, actor: str, env: SignedEnvelope, kp: Ed25519KeyPair) -> None:
        with self._factory.begin() as db:
            if not law.head(db, "enrollment", actor):
                self.sim.join(db, actor, kp)
            intent = gate.intent_for(
                db, action, "mesh/" + action, {actor: env.public_key_hex}, env.payload
            )
        self._supply(intent)

    def prior(self, actor: str, context: str) -> None:
        with self._factory.begin() as db:
            self.sim.history(db, actor, context)

    def run(self, operation: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        seen = set()
        while True:
            try:
                return operation(*args, **kwargs)
            except gate.Held as exc:
                if (
                    not exc.intent
                    or not exc.reason.startswith("Two fresh")
                    or gate.digest(exc.intent) in seen
                ):
                    raise
                seen.add(gate.digest(exc.intent))
                self._supply(exc.intent)
