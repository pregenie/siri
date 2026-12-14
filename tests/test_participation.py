"""Real gate, real signatures and temporary SQLite. No rehearsal providers."""

from __future__ import annotations

import inspect
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from credit_cases import Town
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from siri.crypto_gate import constitution as law
from siri.crypto_gate import participation as gate
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.crypto_gate.rehearsal import Simulation
from siri.crypto_gate.schema import TrustProfile, TruthObservation
from siri.crypto_gate.state_machine import CryptoEngagementMachine
from siri.exchange.signed_commitments import SignedCommitmentStore
from siri.node.mesh import create_signed_peer_record, sign_experiment_state
from siri.node.rehearsal import paired_client
from siri.node.server import create_node_app
from siri.provenance import utc_now
from siri.storage.database import create_session_factory
from siri.storage.participation import Admission, Outcome


class Community:
    def __init__(self, folder: Path):
        self.url = f"sqlite:///{folder}/local.db"
        self.sessions = create_session_factory(self.url)
        self.sim = Simulation()
        self.keys = {
            k: Ed25519KeyPair(k) for k in ("provider", "recipient", "one", "two", "three", "four")
        }

    def enroll(self) -> None:
        with self.sessions.begin() as db:
            self.sim.bootstrap(db, witnesses=False)
            for who, kp in self.keys.items():
                if not law.head(db, "enrollment", who):
                    self.sim.join(
                        db, who, kp, scope="*" if who in {"one", "two", "three", "four"} else ""
                    )

    def sign(
        self,
        intent: gate.Data,
        *people: str,
        age: int = 0,
        verdict: str = "supports",
        common: str | None = None,
    ) -> None:
        with self.sessions.begin() as db:
            gate.serialize(db)
            self.sim.approvals(db, intent)
            for i, who in enumerate(intent["panel"] if len(people) > 1 else people):
                gate.observe(
                    db,
                    self.keys[who].sign_payload(
                        {
                            "purpose": "siri.observation.v1",
                            "witness": who,
                            "claim": gate.digest(intent),
                            "statement": gate.statement(intent),
                            "source_sha256": gate.digest(
                                {"source": common or who, "intent": intent}
                            ),
                            "observed": int(utc_now().timestamp()) - age,
                            "method": "reproduction" if i == 2 else "measurement",
                            "verdict": verdict,
                        }
                    ),
                )

    def held(self, fn: Any, *args: Any, **kwargs: Any) -> gate.Data:
        with pytest.raises(gate.Held) as e:
            fn(*args, **kwargs)
        assert e.value.intent
        return e.value.intent

    def commit(self, name: str = "example", qty: int = 5) -> Any:
        return SignedCommitmentStore(self.url).create_commitment(
            commitment_id=name,
            obligor_id="provider",
            beneficiary_id="recipient",
            obligor_keypair=self.keys["provider"],
            beneficiary_keypair=self.keys["recipient"],
            quantity=qty,
            unit_label="hour",
            is_simultaneous_or_prepaid=True,
            obligor_trust_profile=TrustProfile(
                peer_id="provider",
                activity_context="hour",
                fulfilled_commitments=99,
                total_commitments=99,
                independent_witness_origins=["unverified-a", "unverified-b"],
            ),
            truth_observations=[
                TruthObservation(
                    observation_id=str(i),
                    origin_source_id=str(i),
                    observed_at=utc_now(),
                    supports_claim=True,
                )
                for i in range(2)
            ],
        )


@pytest.fixture
def node(tmp_path: Path) -> Community:
    c = Community(tmp_path)
    c.enroll()
    return c


def test_mandatory_on_small_prepaid_sync_and_completion(node: Community, tmp_path: Path) -> None:
    intent = node.held(node.commit)
    node.sign(intent, "one", "two")
    assert node.held(node.commit, qty=6) != intent
    node.commit()
    store = SignedCommitmentStore(node.url)
    other = Community(tmp_path / "second")
    other.keys = node.keys
    other.enroll()
    peer = SignedCommitmentStore(other.url)
    batch = store.export_records()
    assert other.held(peer.sync_records, batch)["domain"] != intent["domain"]
    assert peer.audit_store().record_count == 0
    other.sign(other.held(peer.sync_records, batch), "one", "two")
    assert peer.sync_records(batch).new_records_merged == 1
    receipt = dict(
        receipt_id="delivery",
        commitment_id="example",
        beneficiary_keypair=node.keys["recipient"],
        quantity=5,
    )
    proof = node.held(store.record_delivery_receipt, **receipt)
    assert store.audit_store().open_obligations_exact["example"] == "5"
    node.sign(proof, "one", "two")
    store.record_delivery_receipt(**receipt)  # type: ignore[arg-type]
    store.record_delivery_receipt(**receipt)  # type: ignore[arg-type]
    with create_session_factory(node.url)() as db:
        assert gate.history(db, "provider", "commitment/hour").fulfilled_commitments == 1
        assert gate.history(db, "provider", "commitment/kg").total_commitments == 0
        assert db.scalar(select(func.count()).select_from(Outcome)) == 1


@pytest.mark.parametrize("shared", ["controller", "origin", "source", "party", "stale", "conflict"])
def test_independence_and_contradiction(node: Community, shared: str) -> None:
    intent = node.held(node.commit)
    node.sign(
        intent,
        "one",
        "two",
        common="copy" if shared == "source" else None,
        age=310 if shared == "stale" else 0,
    )
    if shared == "conflict":
        node.sign(intent, "three", verdict="contradicts")
    if shared in {"party", "controller", "origin"}:
        with node.sessions.begin() as db:
            second = gate.principal(db, intent["panel"][1])
            setattr(
                second,
                "controller" if shared == "party" else shared,
                "provider" if shared == "party" else intent["panel"][0],
            )
    with pytest.raises(gate.Held):
        node.commit()
    assert SignedCommitmentStore(node.url).audit_store().record_count == 0
    with node.sessions() as db:
        assert not db.scalar(select(Admission))


def test_controlled_newcomer_and_signed_history(node: Community) -> None:
    intent = node.held(node.commit, qty=11)
    node.sign(intent, "one", "two")
    with pytest.raises(gate.Held, match="DeniedTrust"):
        node.commit(qty=11)

    def record(state: gate.Verdict) -> None:
        with node.sessions.begin() as db:
            gate.serialize(db)
            gate.outcome(db, "provider", "commitment/hour", "earlier", state)

    for state in ("disputed", "remedied"):
        node.sign(node.held(record, state), "one", "two")
        record(state)
    with node.sessions() as db:
        profile = gate.history(db, "provider", "commitment/hour")
        assert (
            profile.total_commitments,
            profile.unresolved_disputes,
            profile.remedied_failures,
        ) == (1, 0, 1)
        assert db.scalar(select(func.count()).select_from(Outcome)) == 2
    with pytest.raises(gate.Held, match="DeniedTrust"):
        node.commit(qty=11)


def test_concurrent_limits_and_revocation(node: Community) -> None:
    for ref in ["a", "b"]:
        node.sign(node.held(node.commit, ref, 6), "one", "two")

    def run(ref: str) -> bool:
        try:
            node.commit(ref, 6)
        except gate.Held:
            return False
        return True

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, ["a", "b"])) == [False, True]
    assert SignedCommitmentStore(node.url).audit_store().record_count == 1


def test_payment_and_replay_require_independent_proof(node: Community) -> None:
    town = Town(node.url)
    node.keys.update(town.keys)
    node.enroll()
    ledger = town.ledger
    ledger.register_backing_capacity(
        asset_id="solar",
        owner_id="marcus",
        asset_kind="electricity",
        unit="kWh",
        total_available=100,
    )
    b = town.backing()
    node.sign(node.held(ledger.apply_backing, b), "one", "two")
    ledger.apply_backing(b)
    q = ledger.quote(town.order())
    f = town.terms(q)
    node.sign(node.held(ledger.fund, f), "one", "two")
    ledger.fund(f)
    a = town.accept(q, town.delivery(q))
    claim = node.held(ledger.accept, "one", a)
    assert ledger.receipt("one")["state"] == "funded"
    assert ledger.get_savings("devon").savings_balance_exact == "0"
    node.sign(claim, "one", "two")
    assert ledger.accept("one", a) == ledger.accept("one", a) == "paid"
    assert ledger.audit_conservation().strict_conservation_holds
    with node.sessions() as db:
        assert gate.history(db, "devon", "credits/community/knowledge").total_commitments == 1
    assert ledger.get_savings("devon").savings_balance_exact == "12"
    body = {
        "entry_id": "purchase",
        "from_member_id": "devon",
        "to_member_id": "marcus",
        "credits": "3",
    }
    signature = town.keys["devon"].sign_payload(
        {
            "entry_id": "purchase",
            "entry_kind": "SpendSavings",
            "from": "devon",
            "to": "marcus",
            "credits": "3",
            "notes": "",
        }
    )
    path = "/api/credits/spend"
    options: dict[str, Any] = {}
    if "isolated_fixture" in inspect.signature(create_node_app).parameters:
        # In the combined workspace, the owner boundary precedes all classic handlers.
        with TestClient(create_node_app(database_url=node.url)) as protected:
            assert protected.post(path, json=body).status_code == 403
        options["isolated_fixture"] = True
    with paired_client(create_node_app(database_url=node.url, **options)) as client:
        assert client.post(path, json=body).status_code == 400
        request = {**body, "sender_signature": signature.model_dump(mode="json")}
        challenge = client.post(path, json=request)
        assert challenge.status_code == 403
        node.sign(challenge.json()["intent"], "one", "two")
        assert client.post(path, json={**request, "credits": "4"}).status_code == 400
        assert client.post(path, json=request).status_code == 200
        assert client.post(path, json=request).status_code == 400
    assert ledger.get_savings("devon").savings_balance_exact == "9"
    with node.sessions.begin() as db:
        gate.principal(db, "two").active = False
    assert ledger.audit_conservation().strict_conservation_holds


def test_capability_revoked_on_witness_loss(node: Community) -> None:
    actor = node.keys["provider"]
    machine = CryptoEngagementMachine(database_url=node.url, node_keypair=Ed25519KeyPair("node"))
    payload = {"action": "compute", "session": "first", "exposure": 5}
    with node.sessions() as db:
        intent = gate.intent_for(
            db, "engage", "compute", {"provider": actor.public_key_hex}, payload, Fraction(5)
        )
    first = machine.request_engagement(
        session_id="first",
        signed_request=actor.sign_payload(payload),
        trust_profile=TrustProfile(peer_id=actor.key_id, activity_context="compute"),
        observations=[],
        requested_exposure_units=5,
    )
    assert (
        first.state == "HeldForEvidence"
        and first.intent == intent
        and not first.capability_envelope
    )
    node.sign(intent, "one", "two")
    result = machine.request_engagement(
        session_id="first",
        signed_request=actor.sign_payload(payload),
        trust_profile=TrustProfile(peer_id=actor.key_id, activity_context="compute"),
        observations=[],
        requested_exposure_units=5,
    )
    assert result.engaged and machine.is_capability_active("first")
    with node.sessions.begin() as db:
        gate.principal(db, intent["panel"][0]).active = False
    assert not machine.is_capability_active("first")


def test_no_automatic_verified_answer_or_peer_admission(node: Community) -> None:
    kp = node.keys["provider"]
    rec = create_signed_peer_record(keypair=kp, display_name="worker", direct_endpoints=[])
    app = create_node_app(
        database_url=node.url, live_answer_rich_fn=lambda q: {"answer": "unverified"}
    )
    with paired_client(app) as cli:
        ans = cli.post("/api/p2p/ask", json={"question": "observed?"}).json()
        assert (
            ans["epistemic_status"]
            == ans["signed_envelope"]["payload"]["epistemic_status"]
            == "unknown"
        )
        url = "/api/p2p/peers/gossip"
        args = {"peers": [rec.model_dump(mode="json")]}
        assert cli.post(url, json=args).status_code == 403
        assert not app.state.peer_book.get_peer(rec.peer_id)
        worker = node.keys["three"]
        rec = create_signed_peer_record(
            keypair=(new := Ed25519KeyPair("new")), display_name="worker", direct_endpoints=[]
        )
        with node.sessions.begin() as db:
            node.sim.join(db, rec.peer_id, new)
        args = {"peers": [rec.model_dump(mode="json")]}
        challenge = cli.post(url, json=args)
        assert challenge.status_code == 403
        node.sign(challenge.json()["intent"], "one", "two")
        assert cli.post(url, json=args).json()["merged"] == 1
        state = sign_experiment_state(
            worker_keypair=worker,
            experiment_id="exp",
            generation=1,
            base_model_sha256="a" * 64,
            dataset_sha256="b" * 64,
            training_recipe={},
            total_target_steps=2,
            completed_steps=1,
            latest_checkpoint_sha256="c" * 64,
            checkpoint_mirror_peers=[],
            status="checkpointed",
        )
        assert (
            cli.post(
                "/api/p2p/experiments/sync", json={"experiments": [state.model_dump(mode="json")]}
            ).status_code
            == 403
        )
        assert not app.state.experiment_ledger.get("exp")
        assert app.state.peer_book.get_peer(rec.peer_id)
        with node.sessions.begin() as db:
            gate.principal(db, challenge.json()["intent"]["panel"][0]).active = False
        assert not app.state.peer_book.get_peer(rec.peer_id)


def test_local_operators_sign_real_observations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from typer.testing import CliRunner

    from siri.cli import app
    from siri.node.mesh import load_or_create_node_keypair

    monkeypatch.setenv("SIRI_DATABASE_URL", f"sqlite:///{tmp_path}/receipts.db")

    def run(*args: str, code: int = 0) -> str:
        result = CliRunner().invoke(app, ["participation", *args])
        assert result.exit_code == code, (result.stdout, result.exception)
        return result.stdout

    sim = Simulation()
    sessions = create_session_factory(f"sqlite:///{tmp_path}/receipts.db")
    for who in ["west", "east", "north", "courier"]:
        kp = load_or_create_node_keypair(tmp_path / who, key_id=who)
        run(
            "pin",
            who,
            kp.public_key_hex,
            who,
            who,
            *(["--scope", "delivery"] if who != "courier" else []),
        )
        with sessions.begin() as db:
            sim.bootstrap(db, witnesses=False)
            sim.join(db, who, kp, scope="delivery" if who != "courier" else "")
    action = ("outcome", "courier", "delivery", "package-01", "fulfilled")
    challenge = json.loads(run(*action, code=2))["intent"]
    target = tmp_path / "intent.json"
    target.write_text(json.dumps(challenge))
    for i, who in enumerate(challenge["panel"]):
        approval = run(
            "attest",
            str(tmp_path / who),
            str(target),
            gate.digest({"doc": who}),
            "reproduction" if i == 2 else "receipt",
            "supports",
            str(int(utc_now().timestamp())),
        )
        path = tmp_path / (who + ".json")
        path.write_text(approval)
        run("import", str(path))
    run(*action)
    run(*action)
    assert json.loads(run("history", "courier", "delivery"))["fulfilled_commitments"] == 1
    assert json.loads(run("receipt", gate.digest(challenge)))["intent"] == challenge
    run("revoke", "west")


def test_pool_network_claims_and_signatures(node: Community) -> None:
    from siri.node.server import PoolEvidenceCreateRequest

    req = PoolEvidenceCreateRequest(
        evidence_id="first",
        workload_version="v1",
        origin_source_id="provider",
        reporter_id="provider",
    )
    data = req.model_dump(mode="json", exclude={"authorization"})
    path = "/api/pool/evidence"
    remote = {"X-SIRI-Remote-Client": "yes"}
    with paired_client(create_node_app(database_url=node.url)) as client:
        assert client.post(path, json=data, headers=remote).status_code == 403
        sig = node.keys["provider"].sign_payload({"action": "report_evidence", "request": data})
        body = {**data, "authorization": sig.model_dump(mode="json")}
        challenge = client.post(path, json=body)
        assert challenge.status_code == 403 and challenge.json()["intent"]
        node.sign(challenge.json()["intent"], "one", "two")
        assert (
            client.post(path, json={**body, "workload_version": "v2"}, headers=remote).status_code
            == 403
        )
        assert client.post(path, json=body, headers=remote).status_code == 200
        assert (
            client.post(
                "/api/pool/devices/enroll",
                json={"device_id": "machine", "owner_id": "provider"},
                headers=remote,
            ).status_code
            == 403
        )


def test_live_mesh_identification_does_not_replace_verification(node: Community) -> None:
    from siri.crypto_gate.post_quantum import MerkleWOTSKeyPair

    peer = Ed25519KeyPair("participant", pq_keypair=MerkleWOTSKeyPair(tree_height=3))
    with node.sessions.begin() as db:
        node.sim.join(db, peer.key_id, peer)
    args = {"action": "admit_peer", "exposure": 4}
    req = {
        "action": "admit_peer",
        "requested_exposure_units": 4,
        "signed_envelope": peer.sign_payload(args).model_dump(mode="json"),
    }
    with paired_client(create_node_app(database_url=node.url)) as client:
        path = "/api/p2p/security/evaluate"
        response = client.post(path, json=req).json()
        assert response["status"] == "blocked"
        node.sign(response["intent"], "one", "two")
        assert client.post(path, json=req).json()["status"] == "limited"
        assert (
            client.post(path, json={**req, "action": "raise_exposure"}).json()["status"]
            == "blocked"
        )
    with node.sessions() as db:
        assert db.scalar(select(Admission)) is None


def test_replaying_evidence_does_not_inflate_reliability(node: Community) -> None:
    def finish(ref: str) -> None:
        with node.sessions.begin() as db:
            gate.serialize(db)
            gate.outcome(db, "provider", "repair", ref, "fulfilled")

    for tag in ("job-1", "job-2"):
        intent = node.held(finish, tag)
        with node.sessions.begin() as db:
            for i, name in enumerate(intent["panel"]):
                gate.observe(
                    db,
                    node.keys[name].sign_payload(
                        {
                            "purpose": "siri.observation.v1",
                            "witness": name,
                            "claim": gate.digest(intent),
                            "statement": gate.statement(intent),
                            "source_sha256": gate.digest({"receipt": name}),
                            "method": "reproduction" if i == 2 else "receipt",
                            "verdict": "supports",
                            "observed": int(utc_now().timestamp()),
                        }
                    ),
                )
        if tag == "job-1":
            finish(tag)
        else:
            with pytest.raises(gate.Held, match="already credited"):
                finish(tag)
    with node.sessions() as db:
        assert gate.history(db, "provider", "repair").total_commitments == 1


def test_release_requires_receiving_node_evidence(node: Community) -> None:
    from siri.release.bundle import (
        create_signed_proposal_bundle,
        import_verified_bundle_into_controller,
    )
    from siri.release.state_machine import ReleaseController

    controller = ReleaseController(node.url)
    proposal = create_signed_proposal_bundle(
        release_id="release-1",
        baseline_version="v1",
        proposer_keypair=node.keys["provider"],
        summary="proposal",
        predicted_benefit="test",
    )
    challenge = node.held(import_verified_bundle_into_controller, controller, proposal)
    assert controller.get_proposal("release-1") is None
    node.sign(challenge, "one", "two")
    import_verified_bundle_into_controller(controller, proposal)
    assert controller.get_proposal("release-1") is not None


def test_claim_verified_only_for_exact_cited_answer(node: Community) -> None:
    answer = {"answer": "6", "epistemic_status": "verified_fact", "cited_records": ["receipt-001"]}
    app = create_node_app(
        database_url=node.url,
        home_keypair=(home := Ed25519KeyPair("engine")),
        active_backend_name="test-engine",
        active_model_label="example",
        live_answer_rich_fn=lambda q: dict(answer),
    )
    peer = app.state.peer_record
    args = {"question": "How many?"}
    with node.sessions.begin() as db:
        node.sim.join(db, peer.peer_id, home)
        intent = gate.intent_for(
            db,
            "verify_answer",
            "information",
            {peer.peer_id: peer.public_key_hex},
            {
                **args,
                "answer": "6",
                "sources": ["receipt-001"],
                "model": "example",
                "adapter": None,
            },
        )
    with paired_client(app) as cli:

        def status() -> str:
            return str(cli.post("/api/p2p/ask", json=args).json()["epistemic_status"])

        assert status() == "unknown"
        node.sign(intent, "one", "two")
        assert status() == "verified_fact"
        answer["answer"] = "7"
        assert status() == "unknown"
