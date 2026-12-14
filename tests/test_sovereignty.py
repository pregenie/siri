"""Independent temporary keys and local ledgers, with no automatic witness fixture."""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from siri.crypto_gate import constitution as law
from siri.crypto_gate import graduation
from siri.crypto_gate import participation as gate
from siri.crypto_gate.exclusion import ProvenExclusionRegistry
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.crypto_gate.rehearsal import Simulation
from siri.crypto_gate.schema import TrustProfile
from siri.node.mesh import create_signed_peer_record, verify_peer_record
from siri.node.rehearsal import paired_client
from siri.storage.database import create_session_factory
from siri.storage.participation import Admission, DeviceRisk, WitnessUse


class Network:
    def __init__(self, path: Path) -> None:
        self.url = f"sqlite:///{path}/v2.db"
        self.sessions = create_session_factory(self.url)
        self.sim = Simulation()
        self.key = Ed25519KeyPair("owner")
        with self.sessions.begin() as db:
            self.sim.bootstrap(db)
            self.sim.join(db, "owner", self.key, context="work", affiliations=["1" * 64])

    def request(self, db: Session, amount: int = 1) -> Admission:
        return gate.require(
            db,
            "SpendSavings",
            "work",
            {"owner": self.key.public_key_hex},
            {"amount": amount},
            Fraction(amount),
        )

    def challenge(self, db: Session, amount: int = 1) -> law.Data:
        with pytest.raises(law.Held) as caught:
            self.request(db, amount)
        assert caught.value.intent
        return caught.value.intent

    def submit(
        self,
        db: Session,
        intent: law.Data,
        *,
        lineage: list[str] | None = None,
        repeat: bool = False,
    ) -> None:
        for i, name in enumerate(intent["panel"]):
            env = self.sim.inspectors[name].sign_payload(
                dict(
                    purpose="siri.observation.v1",
                    witness=name,
                    claim=gate.digest(intent),
                    statement=gate.statement(intent),
                    observed=law.now(),
                    method="reproduction" if i == 2 and not repeat else "inspection",
                    verdict="supports",
                    source_sha256=gate.digest({"who": name, "intent": intent}),
                    lineage=lineage or [],
                )
            )
            gate.observe(db, env)


@pytest.fixture
def net(tmp_path: Path) -> Network:
    return Network(tmp_path)


def test_governing_principle_and_signed_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    charter = (Path(__file__).parents[1] / "CHARTER.md").read_text()
    assert (
        charter.split("## Revised Governing Principle")[1].split("## Purpose")[0].strip()
        == law.FOUNDATION
    )
    sessions = create_session_factory(f"sqlite:///{tmp_path}/chain.db")
    sim = Simulation()
    with sessions.begin() as db:
        genesis = sim.policy(db)
        anchor = law.digest(genesis)
        first = sim.signatures(genesis, *law.RELEASE)
        with pytest.raises(law.Held, match="genesis"):
            law.install(db, genesis, first)
        with pytest.raises(law.Held, match="authorizations"):
            law.install(db, genesis, sim.signatures(genesis, "release"), anchor=anchor)
        with pytest.raises(law.Held, match="duplicate"):
            law.install(db, genesis, first + [first[0]], anchor=anchor)
        with pytest.raises(ValidationError):
            officers = dict(genesis["officers"])
            officers["extra"] = next(iter(officers.values()))
            law.Policy.model_validate(dict(genesis, officers=officers))
        second = dict(genesis, revision=2, previous=anchor)
        bad = dict(second, constitution="f" * 64)
        with pytest.raises(law.Held, match="principles"):
            law.synchronize(db, [first, sim.signatures(bad, *law.RELEASE)], anchor=anchor)
        assert not law.head(db, "policy")
        second_ref = law.synchronize(
            db, [first, sim.signatures(second, *law.RELEASE)], anchor=anchor
        )
        assert law.status(db)["revision"] == 2
        with pytest.raises(law.Held, match="Rollback"):
            law.install(db, genesis, first)
        assert law.current(db).digest == second_ref
        monkeypatch.setattr(law, "now", lambda: genesis["expires"])
        assert not law.status(db)["ready"]


def test_approved_build_and_cached_decisions(net: Network) -> None:
    with net.sessions.begin() as db:
        intent = net.challenge(db)
        net.submit(db, intent)
        decision = net.request(db)
        gate.revalidate(db, decision)
        current = law.current(db)
        next_policy = dict(current.body, revision=2, previous=current.digest)
        bad = dict(next_policy, build="1" * 64)
        with pytest.raises(law.Held, match="code"):
            law.install(db, bad, net.sim.signatures(bad, *law.RELEASE))
        law.install(db, next_policy, net.sim.signatures(next_policy, *law.RELEASE))
        with pytest.raises(law.Held, match="Requalification"):
            gate.revalidate(db, decision)
        with pytest.raises(law.Held, match="eligibility"):
            net.request(db)
        assert db.get(Admission, decision.digest)


def test_alias_and_retired_key_cannot_restart(net: Network) -> None:
    with net.sessions.begin() as db:
        old = law.enrolled(db, "owner")
        alternate = Ed25519KeyPair("other")
        standby = Ed25519KeyPair("safe")
        for value in ({"subject": old.subject}, {"controller": old.controller}):
            data = dict(
                actor="other",
                public=alternate.public_key_hex,
                subject="a" * 64,
                controller="other",
                origin="other",
                scope="",
                recovery=standby.public_key_hex,
                proof="1" * 64,
            )
            data.update(value)
            body = net.sim.command(db, "enrollment", **data)
            with pytest.raises(law.Held, match="different identity"), db.begin_nested():
                law.apply(
                    db,
                    body,
                    [
                        alternate.sign_payload(body),
                        standby.sign_payload(body),
                        *net.sim.signatures(body, "registrar"),
                    ],
                )
        replacement = Ed25519KeyPair("owner")

        def rotate(key: Ed25519KeyPair, roles: list[str]) -> None:
            data = dict(
                old.model_dump(),
                previous=law.previous(db, "enrollment", "owner"),
                public=key.public_key_hex,
            )
            law.apply(
                db,
                data,
                [
                    key.sign_payload(data),
                    net.sim.recovery["owner"].sign_payload(data),
                    *net.sim.signatures(data, *roles),
                ],
            )

        with pytest.raises(law.Held, match="authorizations"):
            rotate(replacement, ["registrar", "evaluation", "reproduction"])
        approved = ["registrar", "evaluation", "reproduction", "appeal"]
        rotate(replacement, approved)
        with pytest.raises(law.Held, match="Retired"):
            rotate(net.key, approved)
        with pytest.raises(law.Held, match="mismatched"):
            net.request(db)
        assert law.enrolled(db, "owner").subject == old.subject


def test_linked_reviewers_and_shared_upstream_evidence(net: Network) -> None:
    with net.sessions.begin() as db:
        chosen = net.challenge(db)["panel"][0]
        net.sim.join(db, chosen, net.sim.inspectors[chosen], scope="*", affiliations=["1" * 64])
        current = net.challenge(db)
        assert chosen not in current["panel"]
        another = current["panel"][0]
        db.add(WitnessUse(key="d" * 64, witness="owner", party=another, recorded=law.now()))
        db.flush()
        current = net.challenge(db)
        assert another not in current["panel"]
        net.submit(db, current, lineage=["a" * 64])
        with pytest.raises(law.Held, match="independent observations"):
            net.request(db)


def test_audit_requires_reproduction_even_with_three_signatures(net: Network) -> None:
    with net.sessions.begin() as db:
        intent = net.challenge(db, 15)
        assert len(intent["panel"]) == 3
        net.submit(db, intent, repeat=True)
        with pytest.raises(law.Held, match="reproduction"):
            net.request(db, 15)


@pytest.mark.parametrize(
    "count,span,parties,amount,expected",
    [
        (1, 0, 1, 1000, 10),
        (100, 5, 20, 1000, 10),
        (200, 398, 1, 1000, 10),
        (200, 398, 20, 1, 10),
        (10, 36, 4, 40, 25),
        (50, 98, 5, 75, 100),
        (200, 199, 15, 200, 250),
        (200, 398, 20, 300, 600),
    ],
)
def test_promotion_requires_time_scale_diversity(
    count: int, span: int, parties: int, amount: int, expected: int
) -> None:
    profile = TrustProfile(
        peer_id="member",
        activity_context="work",
        total_commitments=count,
        fulfilled_commitments=count,
        independent_witness_origins=["a", "b"],
    )
    graduation.metrics(
        profile,
        [
            (law.now() - i * span // max(1, count - 1) * law.DAY, str(i % parties), float(amount))
            for i in range(count)
        ],
    )
    assert graduation.ceiling(profile)[1] == expected
    profile.unresolved_disputes = 1
    assert graduation.ceiling(profile)[1] == 10


def test_large_payment_hold_approval_and_expiry(
    net: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = law.now()
    with net.sessions.begin() as db:
        net.sim.history(db, "owner", "work")
        intent = net.challenge(db, 75)
        net.submit(db, intent)
        with pytest.raises(law.Held, match="period open"):
            net.request(db, 75)
        monkeypatch.setattr(law, "now", lambda: t + 32)
        with pytest.raises(law.Held, match="owner confirmation"):
            net.request(db, 75)
        net.sim.approvals(db, intent)
        decision = net.request(db, 75)
        assert decision.digest == gate.digest(intent)
        monkeypatch.setattr(law, "now", lambda: t + 128)
        with pytest.raises(law.Held, match="owner confirmation"):
            gate.revalidate(db, decision)
        assert graduation.ceiling(gate.history(db, "owner", "other")) == ("new", 10)


def test_device_quarantine_survives_restart_and_needs_fresh_proof(
    net: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = law.now()
    sim = net.sim
    monkeypatch.setattr(law, "now", lambda: t)
    with net.sessions.begin() as db:
        sim.verify_device(db, "owner", net.key, "software")
        with pytest.raises(law.Held, match="assurance"):
            net.request(db, 15)
        sim.verify_device(db, "owner", net.key, "quarantine")
        sim.verify_device(db, "owner", net.key)
    with create_session_factory(net.url).begin() as db:
        with pytest.raises(law.Held, match="Quarantined"):
            net.request(db)

        def clear() -> None:
            data = sim.command(
                db,
                "clear",
                "owner",
                target=net.key.public_key_hex,
                reason="examined",
                evidence=law.previous(db, "device", "owner"),
            )
            law.apply(
                db,
                data,
                [sim.recovery["owner"].sign_payload(data), *sim.signatures(data, "appeal")],
            )

        with pytest.raises(law.Held, match="Fresh independent"):
            clear()
        monkeypatch.setattr(law, "now", lambda: t + 2)
        sim.verify_device(db, "owner", net.key)
        clear()
        assert net.challenge(db)
        monkeypatch.setattr(law, "now", lambda: t + 3603)
        with pytest.raises(law.Held, match="freshness"):
            net.request(db)


def test_exclusion_and_independent_appeal(net: Network) -> None:
    registry = ProvenExclusionRegistry(net.url)

    def exclude() -> Any:
        return registry.record_proven_exclusion(
            exclusion_id="file",
            actor_id="owner",
            violation_kind="fabricated_or_sybil_evidence",
            corroborating_observations=None,
        )

    with pytest.raises(law.Held) as caught:
        exclude()
    intent = caught.value.intent
    assert intent
    with net.sessions.begin() as db:
        net.submit(db, intent)
    with pytest.raises(law.Held, match="investigation"):
        exclude()
    with net.sessions.begin() as db:
        net.sim.approvals(db, intent)
    target = exclude().proof_sha256
    with net.sessions.begin() as db:
        with pytest.raises(law.Held, match="Excluded"):
            net.request(db)
        appeal = net.sim.command(
            db, "appeal", "owner", target=target, reason="correction", evidence="7" * 64
        )
        law.apply(db, appeal, [net.sim.recovery["owner"].sign_payload(appeal)])
        ruling = net.sim.command(
            db,
            "restore",
            "owner",
            target=target,
            reason="independently upheld correction",
            evidence="8" * 64,
        )
        with pytest.raises(law.Held, match="authorizations"):
            law.apply(db, ruling, net.sim.signatures(ruling, "investigation"))
        law.apply(db, ruling, net.sim.signatures(ruling, "appeal"))
        assert gate.principal(db, "owner").active
        assert db.get(Admission, target)
    assert not registry.check_actor_exclusion(actor_id="owner")


def test_policy_distribution_and_protocol_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from siri.cli import app
    from siri.node.server import create_node_app

    def run(*args: str) -> str:
        result = CliRunner().invoke(app, ["participation", *args])
        assert result.exit_code == 0, (result.stdout, result.exception)
        return result.stdout

    net = Network(tmp_path)
    monkeypatch.setenv("SIRI_DATABASE_URL", net.url)
    assert json.loads(run("policy-info"))["ready"]
    doc = tmp_path / "policies.json"
    doc.write_text(run("export-policy"))
    receiver = f"sqlite:///{tmp_path}/other.db"
    monkeypatch.setenv("SIRI_DATABASE_URL", receiver)
    assert not json.loads(run("policy-info"))["ready"]
    with net.sessions() as db:
        ref = law.current(db).digest
    assert run("sync-policy", str(doc), "--anchor", ref).strip() == ref
    with paired_client(create_node_app(database_url=receiver)) as client:
        status = client.get("/api/p2p/policy").json()
        assert status["policy"] == ref and "officers" not in status
        record = create_signed_peer_record(
            keypair=net.key, display_name="peer", direct_endpoints=[]
        )
        assert verify_peer_record(record)
        body = dict(record.signed_envelope.payload, protocol=1)
        old = record.model_copy(
            update={"protocol": 1, "signed_envelope": net.key.sign_payload(body)}
        )
        assert not verify_peer_record(old)


def test_device_burst_quarantines_only_that_key(net: Network) -> None:
    from siri.identity.records import Denied
    from siri.identity.service import monitor_device

    key = net.key.public_key_hex
    with pytest.raises(Denied, match="burst"), net.sessions.begin() as db:
        for _ in range(121):
            monitor_device(db, key, law.now(), "unlock", None, {})
    with net.sessions.begin() as db:
        risk = db.get(DeviceRisk, key)
        assert risk and risk.suspended
        monitor_device(db, key, law.now(), "withdraw-device", None, {})
        monitor_device(db, "f" * 64, law.now(), "unlock", None, {})
        with pytest.raises(law.Held, match="Quarantined"):
            net.request(db)


def test_suspension_follows_a_subject_to_a_new_node(net: Network, tmp_path: Path) -> None:
    sim = net.sim
    subject = law.digest({"subject": "owner"})
    evidence = "b" * 64
    with net.sessions.begin() as db:
        old = law.current(db)
        genesis = old.body
        blocked = dict(genesis, revision=2, previous=old.digest, suspensions={subject: evidence})
        with pytest.raises(law.Held, match="authorizations"):
            law.install(db, blocked, sim.signatures(blocked, *law.RELEASE))
        signatures = sim.signatures(blocked, *law.RELEASE, "investigation")
        law.install(db, blocked, signatures)
        appeal = sim.command(
            db, "appeal", "owner", target=evidence, reason="misidentification", evidence="a" * 64
        )
        law.apply(db, appeal, [sim.recovery["owner"].sign_payload(appeal)])
        ruling = sim.command(
            db, "restore", "owner", target=evidence, reason="verified", evidence="c" * 64
        )
        ruling_hash = law.apply(db, ruling, sim.signatures(ruling, "appeal"))
        with pytest.raises(law.Held, match="eligibility"):
            law.enrolled(db, "owner")
    sessions = create_session_factory(f"sqlite:///{tmp_path}/new.db")
    with sessions.begin() as db:
        law.synchronize(
            db, [sim.signatures(genesis, *law.RELEASE), signatures], anchor=law.digest(genesis)
        )
        alt = Ed25519KeyPair("other-name")
        safe = Ed25519KeyPair("new-backup")
        proposal = sim.command(
            db,
            "enrollment",
            actor=alt.key_id,
            public=alt.public_key_hex,
            subject=subject,
            recovery=safe.public_key_hex,
            scope="",
            proof="e" * 64,
            controller="alt",
            origin="alt",
        )
        with pytest.raises(law.Held, match="Revoked"):
            law.apply(
                db,
                proposal,
                [
                    alt.sign_payload(proposal),
                    safe.sign_payload(proposal),
                    *sim.signatures(proposal, "registrar"),
                ],
            )
        active = dict(
            genesis, previous=law.digest(blocked), revision=3, reinstatements={subject: ruling_hash}
        )
        with pytest.raises(law.Held, match="authorizations"):
            law.install(db, active, sim.signatures(active, *law.RELEASE, "investigation"))
        law.install(db, active, sim.signatures(active, *law.RELEASE, "appeal"))
        sim.join(db, "owner", net.key)
        assert law.enrolled(db, "owner").subject == subject


def test_objection_survives_a_reissued_device(net: Network) -> None:
    with net.sessions.begin() as db:
        intent = net.challenge(db)
        name = intent["panel"][0]
        gate.observe(
            db,
            net.sim.inspectors[name].sign_payload(
                dict(
                    purpose="siri.observation.v1",
                    witness=name,
                    claim=gate.digest(intent),
                    statement=gate.statement(intent),
                    observed=law.now(),
                    method="receipt",
                    verdict="contradicts",
                    source_sha256="a" * 64,
                )
            ),
        )
        net.sim.verify_device(db, "owner", net.key)
        new_intent = net.challenge(db)
        assert intent != new_intent and gate.statement(intent) == gate.statement(new_intent)
        net.submit(db, new_intent)
        with pytest.raises(law.Held, match="Contradictory"):
            net.request(db)


def test_device_scope_and_qualification(net: Network) -> None:
    sim = net.sim
    with net.sessions.begin() as db:
        device = law.head(db, "device", "owner")
        assert device
        limited = dict(device.body, previous=device.digest, operations=["read"], challenge="2" * 64)
        law.apply(
            db, limited, [net.key.sign_payload(limited), *sim.signatures(limited, "attestor")]
        )
        assert law.device(db, "owner", "read")
        with pytest.raises(law.Held, match="scope"):
            net.request(db)
        blocked = dict(limited, challenge="3" * 64, operations=["*"], previous=law.digest(limited))
        with pytest.raises(law.Held, match="authorizations"):
            law.apply(db, blocked, [net.key.sign_payload(blocked)])
        sim.verify_device(db, "owner", net.key)
        intent = gate.intent_for(
            db, "import_release", "another", {"owner": net.key.public_key_hex}, {}
        )
        sim.supply(db, intent)
        with pytest.raises(law.Held, match="qualification"):
            gate.require(db, "import_release", "another", {"owner": net.key.public_key_hex}, {})


def test_local_governance_operator_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from siri.cli import app
    from siri.node.mesh import load_or_create_node_keypair

    url = f"sqlite:///{tmp_path}/cli.db"
    monkeypatch.setenv("SIRI_DATABASE_URL", url)

    def run(*args: str) -> str:
        result = CliRunner().invoke(app, ["participation", *args])
        assert result.exit_code == 0, (result.stdout, result.exception)
        return result.stdout.strip()

    def file(name: str, text: str) -> str:
        path = tmp_path / name
        path.write_text(text)
        return str(path)

    sim = Simulation()
    with create_session_factory(url)() as db:
        proposed = sim.policy(db)
    for name, officer in proposed["officers"].items():
        key = load_or_create_node_keypair(tmp_path / name, key_id=name)
        officer["public"] = key.public_key_hex
    proposal = file(
        "draft.json",
        json.dumps(
            {
                k: proposed[k]
                for k in ("kind", "test_contract", "evaluation", "reproduction", "officers")
            }
        ),
    )
    body = file("terms.json", run("prepare", proposal))
    anchor = run("fingerprint", body)
    signatures = [
        file(name + ".json", run("sign", str(tmp_path / name), body))
        for name, officer in proposed["officers"].items()
        if officer["role"] in law.RELEASE
    ]
    assert run("apply-auth", *signatures, "--anchor", anchor) == anchor
    assert json.loads(run("review", anchor))["body"] == json.loads(Path(body).read_bytes())


def test_past_payment_remains_auditable_after_witness_key_rotation(net: Network) -> None:
    with net.sessions.begin() as db:
        intent = net.challenge(db)
        net.submit(db, intent)
        receipt = net.request(db)
        witness = intent["panel"][0]
        old = law.enrolled(db, witness)
        replacement = Ed25519KeyPair(witness)
        data = dict(
            old.model_dump(),
            previous=law.previous(db, "enrollment", witness),
            public=replacement.public_key_hex,
        )
        law.apply(
            db,
            data,
            [
                replacement.sign_payload(data),
                net.sim.recovery[witness].sign_payload(data),
                *net.sim.signatures(data, "registrar", "evaluation", "reproduction", "appeal"),
            ],
        )
        net.sim.verify_device(db, witness, replacement)
        with pytest.raises(law.Held):
            gate.revalidate(db, receipt)
        assert gate.audited(db, "SpendSavings", "work", {"owner"}, {"amount": 1}, Fraction(1))


def test_device_lifetime_uses_one_issuance_time(
    net: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    from itertools import count

    # Advance a second on every read to reproduce crossing a clock boundary during signing.
    clock = count(law.now())
    monkeypatch.setattr(law, "now", lambda: next(clock))
    with net.sessions.begin() as db:
        net.sim.verify_device(db, "owner", net.key)
        issued = law.device(db, "owner", "witness")
        assert issued.body["expires"] - issued.body["issued"] == 3600
        extended = dict(
            issued.body,
            previous=issued.digest,
            challenge="e" * 64,
            expires=issued.body["expires"] + 1,
        )
        approvals = [net.key.sign_payload(extended), *net.sim.signatures(extended, "attestor")]
        with pytest.raises(law.Held, match="Device qualification mismatch"):
            law.apply(db, extended, approvals)
        assert law.previous(db, "device", "owner") == issued.digest


def test_recheck_keeps_original_support_and_considers_new_dissent(net: Network) -> None:
    from siri.storage.participation import Observation

    with net.sessions.begin() as db:
        intent = net.challenge(db)
        original = ""
        for i, name in enumerate(intent["panel"]):
            key = net.sim.inspectors[name]
            data = dict(
                purpose="siri.observation.v1",
                witness=name,
                claim=gate.digest(intent),
                statement=gate.statement(intent),
                observed=law.now(),
                method="reproduction" if i == 2 else "inspection",
                verdict="supports",
            )
            first, second = sorted(
                [
                    key.sign_payload(dict(data, source_sha256=gate.digest({"name": name, "n": n})))
                    for n in (1, 2)
                ],
                key=lambda env: env.payload_sha256,
            )
            # Supply the later-sorting document first to reproduce selection by digest.
            gate.observe(db, second)
            if i == 0:
                original = second.payload_sha256
                extra = first
                dissent = key.sign_payload(dict(first.payload, verdict="contradicts"))
        decision = net.request(db)
        assert original in decision.observations
        gate.observe(db, extra)
        gate.revalidate(db, decision)
        assert {e.observation_id for e in gate.evidence(db, decision)} == set(decision.observations)
        with db.begin_nested() as tx:
            db.delete(db.get(Observation, original))
            db.flush()
            with pytest.raises(law.Held):
                gate.revalidate(db, decision)
            tx.rollback()
        gate.observe(db, dissent)
        with pytest.raises(law.Held, match="Contradictory evidence"):
            gate.revalidate(db, decision)
