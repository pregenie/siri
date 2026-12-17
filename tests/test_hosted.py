"""Public service integration. Never send member data, run paid providers or mint real funds."""

from __future__ import annotations

import hashlib
import hmac
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException
from fastapi.testclient import TestClient

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.hosted import billing, library, scheduler
from siri.hosted.router import Confirm, Question, Router
from siri.hosted.service import create_app
from siri.hosted.store import Data, Model, Settings, Store, canonical, digest, now, uid
from siri.release.bundle import (
    attach_signed_candidate,
    attach_signed_evaluation,
    attach_signed_reproduction,
    attach_signed_test_contract,
    compute_artifact_tree_sha256,
    create_signed_proposal_bundle,
    import_verified_bundle_into_controller,
    save_release_bundle,
)
from siri.release.schema import FrozenCandidate, FrozenTestContract, ReleaseVerificationReport

ORIGIN = "http://127.0.0.1:8493"
HEAD = {"Origin": ORIGIN, "X-SIRI-Workspace": "1"}


def settings(path: Path) -> Settings:
    local = Model(
        name="house",
        kind="hosted",
        engine="compatible",
        model="tiny",
        revision="v1",
        license="test",
        label="Small",
        origin="http://127.0.0.1:5000",
        price=5,
    )
    return Settings(
        directory=str(path),
        origin=ORIGIN,
        trial=True,
        files=True,
        models=[
            local,
            local.model_copy(update={"name": "better", "scores": {"general": 95}, "price": 10}),
            local.model_copy(update={"name": "outside", "kind": "commercial", "price": 0}),
            local.model_copy(update={"name": "lab", "kind": "experimental", "price": 0}),
        ],
    )


class Browser:
    def __init__(self, c: TestClient, name: str = "reader") -> None:
        self.client = c
        key = self.key = Ed25519PrivateKey.generate()
        self.owner = key.public_key().public_bytes_raw().hex()
        nonce = c.post("/api/public/challenge", headers=HEAD, json={"name": name}).json()["nonce"]
        box = {"kind": "public-key", "ciphertext": uid()}
        payload = {"name": name, "nonce": nonce, "box": box}
        signature = key.sign(
            canonical(dict(payload, purpose="siri.public.login.v1", origin=ORIGIN))
        )
        proof = dict(payload, owner=self.owner, signature=signature.hex())
        self.token = c.post("/api/public/login", headers=HEAD, json=proof).json()["token"]
        assert c.post("/api/public/login", headers=HEAD, json=proof).status_code == 401

    def send(
        self, op: str, data: Data | None = None, *, expected: int = 200, raw: bytes = b""
    ) -> Data:
        path = "/api/public/" + op
        body = raw or canonical(data or {})
        nonce = uid()
        proof = self.key.sign(
            canonical(
                dict(
                    purpose="siri.public.request.v1",
                    origin=ORIGIN,
                    path=path.split("?")[0],
                    query=path.partition("?")[2],
                    nonce=nonce,
                    session=digest(self.token.encode()),
                    body=digest(body),
                )
            )
        )
        h = {
            **HEAD,
            "X-Proof": proof.hex(),
            "X-Nonce": nonce,
            "Authorization": "Bearer " + self.token,
            "Content-Type": "application/octet-stream" if raw else "application/json",
        }
        res = self.client.post(path, headers=h, content=body)
        assert res.status_code == expected, res.text[:190]
        if op == "limit" and res.is_success:
            assert self.client.post(path, headers=h, content=body).status_code == 409
        result: Data = res.json()
        return result


def test_hosted_access_archive_and_approval(tmp_path: Path) -> None:
    cfg = settings(tmp_path)
    app = create_app(cfg)
    with TestClient(app, base_url=ORIGIN) as c:
        homepage = c.get("/").text
        assert "AI We Own" in homepage and "Sifris Local" in homepage
        assert c.get("/manifest.json").json()["name"] == "Sifris Local"
        assert "data-hosted" in c.get("/public.html").text
        assert "data-hosted" not in c.get("/app.html").text
        assert c.post("/api/public/quote", headers=HEAD, json={}).status_code == 401
        assert c.get("/api/v2/status").status_code == 404
        assert c.get("/api/desktop/engines").status_code == 404
        assert c.post("/api/public/status", json={}).status_code == 403
        a, b = Browser(c), Browser(c, "second")
        a.send("interest", {"kind": "compute"})
        assert a.send("status")["interests"][0]["kind"] == "compute"
        assert not a.send("status")["offers"]
        assert not b.send("status")["interests"]
        a.send("interest", {"kind": "withdraw"})
        assert not a.send("status")["interests"]
        sealed = {"kind": "public-history", "ciphertext": uid()}
        a.send("archive", dict(version=0, box=sealed))
        a.send("archive", dict(version=0, box=None), expected=409)
        assert not b.send("history")["box"] and a.send("history")["box"] == sealed
        a.send("search", dict(kind="food", query="7", approved=True), expected=403)
        doc = a.send("extract?format=html", raw=b"<main>My test report</main>")
        assert "test report" in doc["text"]
        suggestion = dict(topic="unit mismatch", evidence="The service reports seconds, not hours.")
        a.send("propose", dict(suggestion, consent=False), expected=403)
        proposal = a.send("propose", dict(suggestion, consent=True))
        scheduler.audit(app.state.store)
        assert a.send("status")["submissions"][0]["state"] == "review"
        assert not b.send("status")["submissions"]
        b.send("withdraw", proposal, expected=409)
        a.send("withdraw", proposal)
        a.send("logout")
        a.send("status", expected=401)
    with pytest.raises(ValueError):
        Store(cfg.model_copy(update={"trial": False}))


def test_quote_replay_withdrawal_and_refund(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings(tmp_path))
    calls = []

    def infer(model: Model, question: str, context: str) -> str:
        calls.append(model.name)
        if model.name == "outside":
            raise TimeoutError
        return "Answer from " + model.name

    monkeypatch.setattr(app.state.router, "invoke", infer)
    with TestClient(app, base_url=ORIGIN) as c:
        a = Browser(c)
        q = dict(question="Write a haiku", maximum=100)
        a.send("quote", q, expected=402)
        a.send("limit", {"units": 5})
        price = a.send("quote", q)
        assert price["name"] == "house"
        req = dict(q, order=price["order"], destination="house", price=5)
        a.send("confirm", dict(req, question="another"), expected=409)
        a.send("confirm", dict(req, price=0), expected=403)
        a.send("limit", {"units": 0})
        a.send("confirm", req, expected=402)
        a.send("limit", {"units": 10})
        a.send("confirm", req)
        a.send("confirm", req, expected=409)
        assert a.send("quote", q)["name"] == "better"
        a.send("quote", dict(q, model="lab"), expected=409)
        ext = dict(q, model="outside")
        quote = a.send("quote", ext)
        request = dict(ext, order=quote["order"], destination="outside", price=0)
        a.send("confirm", request, expected=403)
        a.send("confirm", dict(request, external=True), expected=502)
        assert calls == ["house", "outside"]
        assert a.send("status")["balance"] == 995
        model = app.state.store.cfg.models[0].model_copy(
            update={"owner": a.owner, "name": "shared", "kind": "community"}
        )
        app.state.store.cfg.models.append(model)
        b = Browser(c, "other")
        b.send("limit", {"units": 8})
        b.send("offer", {"model": "shared", "hours": 1}, expected=403)
        a.send("offer", {"model": "shared", "hours": 1})
        shared = dict(q, model="shared")
        cost = b.send("quote", shared)
        a.send("offer", {"model": "shared", "hours": 0})
        b.send(
            "confirm",
            dict(shared, order=cost["order"], destination="shared", price=5, external=True),
            expected=409,
        )
        assert b.send("status")["balance"] == 1000


def test_concurrent_and_expired_orders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = settings(tmp_path)
    store = Store(cfg)
    router = Router(store)
    with store.db() as db:
        db.execute("INSERT INTO accounts(owner,cap,balance) VALUES('member',5,5)")
    monkeypatch.setattr(router, "invoke", lambda *args: "answer")
    q = Question(question="sum", maximum=5)

    def order() -> Confirm:
        k = router.quote("member", q)
        return Confirm(**q.model_dump(), order=k["order"], destination="house", price=5)

    def try_once(r: Confirm) -> int:
        try:
            router.confirm("member", r)
            return 200
        except HTTPException as e:
            return e.status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(try_once, [order(), order()])) == [200, 402]
    with store.db() as db:
        db.execute("UPDATE orders SET state='running',updated=0 WHERE state='paid'")
    scheduler.audit(store)
    scheduler.audit(store)
    with store.db() as db:
        assert db.execute("SELECT balance FROM accounts").fetchone()[0] == 5
    with pytest.raises(HTTPException):
        router.confirm("member", order().model_copy(update={"order": uid()}))


def test_webhook_exact_once_and_admission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = settings(tmp_path).model_copy(update={"trial": False, "checkout_cents": 500})
    app = create_app(cfg)
    monkeypatch.delenv("SIRI_NETWORK_TRUST_DB", raising=False)
    with TestClient(app, base_url=ORIGIN) as c:
        a = Browser(c)
        a.send("quote", dict(question="hello", maximum=100), expected=403)
        assert not a.send("status")["approved"]
        store = app.state.store
        with store.db() as db:
            db.execute("INSERT INTO payments VALUES('id',?,500,'cs_trial','pending')", (a.owner,))
        obj = dict(
            mode="payment",
            livemode=False,
            currency="usd",
            payment_status="paid",
            client_reference_id="id",
            id="cs_trial",
            amount_total=500,
        )
        raw = canonical(
            {"type": "checkout.session.completed", "livemode": False, "data": {"object": obj}}
        )
        monkeypatch.setenv("SIRI_STRIPE_WEBHOOK", "sample-only")
        monkeypatch.setenv("SIRI_STRIPE_KEY", "sk_test_example")
        stamp = str(now())
        mac = hmac.new(b"sample-only", stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
        sig = f"t={stamp},v1={mac}"
        with pytest.raises(HTTPException):
            billing.webhook(store, raw + b" ", sig)
        billing.webhook(store, raw, sig)
        billing.webhook(store, raw, sig)
        assert a.send("status")["balance"] == 5000


@pytest.mark.usefixtures("signed_scenario")
def test_knowledge_release_and_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SIRI_DATABASE_URL", f"sqlite:///{tmp_path}/ledger.db")
    roles = [Ed25519KeyPair(key_id=f"role-{n}") for n in range(5)]
    cfg = settings(tmp_path).model_copy(
        update={"trial": False, "reviewers": {r.key_id: r.public_key_hex for r in roles}}
    )
    store = Store(cfg)
    folder = tmp_path / "candidate"
    folder.mkdir()
    # Optional, offline MLX acceptance walk on a Mac with the matching model.
    actual = os.getenv("SIRI_TEST_PUBLIC_MLX") == "1"
    hosted = Settings.model_validate_json(Path("configs/public-trial.json").read_bytes()).models[0]
    if actual:
        from siri.node.engines import SIRI_ADAPTER

        shutil.copytree(SIRI_ADAPTER, folder / "adapter")
    item = library.Publication(
        deployment=hosted.model,
        base=hosted.revision,
        track="learning",
        version="trial-release",
        proposal_origin=ORIGIN,
        proposals=["idea"],
        license="test-only",
        redistributable=True,
        lessons=[
            library.Lesson(
                match="trial claim",
                refuted=True,
                finding="trial claim failed",
                source="trial evidence",
            )
        ],
    )
    (folder / "release.json").write_text(item.model_dump_json())
    manifest = compute_artifact_tree_sha256(folder)
    contract = FrozenTestContract(
        contract_version="1",
        protected_dataset_sha256="a" * 64,
        scoring_version="test",
        baseline_version="base",
        mandatory_test_ids=["protected"],
    )
    b = create_signed_proposal_bundle(
        release_id="test-release",
        baseline_version="base",
        proposer_keypair=roles[0],
        summary="Test",
        predicted_benefit="Fix one claim",
    )
    b = attach_signed_test_contract(b, test_author_keypair=roles[1], contract=contract)
    b = attach_signed_candidate(
        b,
        implementer_keypair=roles[2],
        artifact_manifest=manifest,
        candidate=FrozenCandidate(
            candidate_version=item.version,
            runtime_spec="test",
            artifact_sha256=manifest.tree_sha256,
        ),
    )
    report = ReleaseVerificationReport(
        reporter_id=roles[3].key_id,
        role="verifier",
        candidate_version=item.version,
        candidate_artifact_sha256=manifest.tree_sha256,
        baseline_version="base",
        protected_dataset_sha256="a" * 64,
        scoring_version="test",
        accuracy_delta=0.05,
        brier_delta=-0.01,
        max_observed_domain_regression=0,
        median_latency_ms=10,
    )
    b = attach_signed_evaluation(b, verifier_keypair=roles[3], report=report)
    with pytest.raises(HTTPException):
        library.verify(store, b, folder)
    b = attach_signed_reproduction(
        b,
        reproducer_keypair=roles[4],
        report=report.model_copy(update={"role": "reproducer", "reporter_id": roles[4].key_id}),
    )
    path = save_release_bundle(b, tmp_path / "signed.json")
    ctl = library.controller(item.track)
    import_verified_bundle_into_controller(ctl, b, expected_keys=cfg.reviewers, artifact_dir=folder)
    assert not library.active(store)
    ctl.promote(release_id=b.release_id, reviewer_id="final-review", rationale="Independent review")
    with pytest.raises(HTTPException, match="Contribution unavailable"):
        library.publish(store, path, folder)
    assert not library.active(store)
    with store.db() as db:
        db.execute(
            "INSERT INTO proposals VALUES('idea','alice','claim','test','review',?,NULL,NULL)",
            (now(),),
        )
    assert library.publish(store, path, folder) == item
    assert library.publish(store, path, folder) == item
    with store.db() as db:
        assert db.execute("SELECT output FROM work").fetchall()[0][0] == b.bundle_sha256
    assert library.retrieve(library.active(store), "TRIAL claim")[0]["refuted"]
    archive = cfg.root / "releases" / b.bundle_sha256 / "download.zip"
    target = Store(
        cfg.model_copy(
            update={"origin": "https://desktop.example", "directory": str(tmp_path / "desktop")}
        )
    )
    monkeypatch.setenv("SIRI_DATABASE_URL", f"sqlite:///{tmp_path}/local-authority.db")
    assert library.receive(target, archive) == "Reproduced"
    assert not library.active(target)
    reviewer = Ed25519KeyPair(key_id="local-review")
    target.cfg.reviewers[reviewer.key_id] = reviewer.public_key_hex
    approval = tmp_path / "approve.json"
    payload = {
        "purpose": "siri.public.decision.v1",
        "origin": target.cfg.origin,
        "action": "promote",
        "track": item.track,
        "bundle": b.bundle_sha256,
        "reason": "Local decision",
        "expires": now() + 600,
    }
    approval.write_text(roles[0].sign_payload(payload).model_dump_json())
    with pytest.raises(HTTPException, match="independent local reviewer"):
        library.receive(target, archive, approval)
    assert not library.active(target)
    approval.write_text(reviewer.sign_payload(payload).model_dump_json())
    assert library.receive(target, archive, approval) == "Promoted"
    local_cfg = tmp_path / "accepted.json"
    local_cfg.write_text(target.cfg.model_dump_json())
    monkeypatch.setenv("SIRI_ACCEPTED_LIBRARY", str(local_cfg))
    assert library.desktop_sources("trial claim")[0]["refuted"]
    with pytest.raises(LookupError):
        library.signed_adapter(target, item.track, hosted.model, "another-snapshot")
    if actual:
        from siri.config import get_settings
        from siri.node.desktop import LocalChat

        adapter = library.signed_adapter(target, item.track, hosted.model, hosted.revision)
        monkeypatch.setenv("SIRI_ACCEPTED_ADAPTER_TRACK", item.track)
        engine = LocalChat(get_settings(), hosted.model)
        try:
            assert engine.answer(hosted.model, "What is 12 plus 3?", output_tokens=32)
            assert engine.loaded and engine.loaded.adapter == adapter
        finally:
            engine.close()
        managed = hosted.model_copy(
            update={
                "track": item.track,
                "base": item.base,
                "revision": item.version,
                "output_tokens": 32,
            }
        )
        target.cfg.models = [managed]
        router = Router(target)
        try:
            eligible = router.available("member", library.active(target))
            assert len(eligible) == 1
            assert router.invoke(eligible[0], "What is 12 plus 3?", "")
            loaded = router.engines[managed.name].loaded
            assert loaded and loaded.adapter == adapter
        finally:
            router.engines[managed.name].close()
    with pytest.raises(HTTPException):
        library.rollback(target, item.track, approval)
    payload["action"] = "rollback"
    approval.write_text(reviewer.sign_payload(payload).model_dump_json())
    assert library.rollback(target, item.track, approval) == "base"
    assert not library.desktop_sources("trial claim")
    monkeypatch.setenv("SIRI_DATABASE_URL", f"sqlite:///{tmp_path}/ledger.db")
    assert scheduler.training_examples(store, tmp_path / "teaching.jsonl") == 1
    (folder / "release.json").write_text("{}")
    with pytest.raises(HTTPException):
        library.verify(store, b, folder)
    ctl.rollback(reviewer_id="final-review", rationale="Withdrawal")
    assert not library.active(store)


@pytest.mark.usefixtures("signed_scenario")
def test_paid_work_and_prepaid_transfer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from credit_cases import Town

    from siri.hosted import identity

    url = f"sqlite:///{tmp_path}/money.db"
    monkeypatch.setenv("SIRI_DATABASE_URL", url)
    town = Town(url)
    town.start()
    q = town.ledger.quote(town.order())
    town.ledger.fund(town.terms(q))
    proof = town.delivery(q)
    acceptance = tmp_path / "signed.json"
    acceptance.write_text(town.accept(q, proof).model_dump_json())
    owner = uid()
    cfg = settings(tmp_path).model_copy(
        update={
            "trial": False,
            "members": {owner: "devon"},
            "units_per_credit": 1000,
            "treasury": "rosa",
        }
    )
    store = Store(cfg)
    with store.db() as db:
        db.execute("INSERT INTO accounts(owner) VALUES(?)", (owner,))
        db.execute(
            "INSERT INTO work VALUES(?,?,?,'inference',NULL,NULL)",
            ("work", owner, proof.output_sha256),
        )
    monkeypatch.setattr(identity, "admitted", lambda store, user: user == owner)
    assert billing.recognize(store, "work", "one", acceptance) == q.reward
    with pytest.raises(HTTPException):
        billing.recognize(store, "work", "one", acceptance)
    town.ledger.spend_savings(
        entry_id="topup",
        from_member_id="devon",
        to_member_id="rosa",
        credits=q.reward,
        sender_keypair=town.keys["devon"],
        notes="siri-public:" + ORIGIN + ":" + owner,
    )
    with pytest.raises(HTTPException):
        billing.redeem(store, uid(), "topup")
    billing.redeem(store, owner, "topup")
    with pytest.raises(HTTPException):
        billing.redeem(store, owner, "topup")
    with store.db() as db:
        assert db.execute("SELECT balance FROM accounts").fetchone()[0] > 0


def test_experiment_queue_requires_permission(tmp_path: Path) -> None:
    from siri.hosted import worker

    plan = worker.Plan(parent="example", model="small", protocol="control", until=now() + 60)
    with pytest.raises(HTTPException):
        worker.run_once(Store(settings(tmp_path / "trial")), plan)
    store = Store(settings(tmp_path).model_copy(update={"trial": False}))
    with pytest.raises(HTTPException):
        worker.run_once(store, plan.model_copy(update={"until": 0}))
    assert "sufficient" in worker.run_once(store, plan)
    assert "scheduled" in worker.run_once(store, plan)


def test_preview_access_and_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from siri.hosted import preview

    cfg = preview.settings(ORIGIN, tmp_path)
    app = create_app(cfg)
    monkeypatch.setattr(Router, "invoke", lambda *args: "A free answer")
    monkeypatch.setattr("siri.hosted.store.PREVIEW_DAILY", 1)
    monkeypatch.setattr("siri.hosted.store.PREVIEW_SHARED", 2)
    with TestClient(app, base_url=ORIGIN) as c:
        assert 'data-preview="1"' in c.get("/").text
        assert c.post("/api/public/quote", json={}, headers=HEAD).status_code == 401
        user, second = Browser(c), Browser(c, "friend")
        status = user.send("status")
        assert not status["approved"] and status["preview"] and not status["trial"]
        assert status["remaining"] == 1 and status["cap"] == status["balance"] == 0
        assert not status["files"] and not status["research"] and not status["card"]
        assert status["models"][0]["destination"] == "Sifris host"
        for route in (
            "checkout",
            "stripe",
            "interest",
            "offer",
            "limit",
            "redeem",
            "search",
            "extract",
            "propose",
            "withdraw",
            "download",
        ):
            user.send(route, expected=403)
        q: Data = {"question": "a unique private message", "maximum": 0}
        user.send("quote", dict(q, context="🙂" * 800), expected=413)
        user.send("quote", dict(q, model="commercial"), expected=409)
        order, other = user.send("quote", q), user.send("quote", q)
        payload = dict(q, price=0, destination=order["name"], order=order["order"])
        second.send("confirm", payload, expected=409)
        user.send("confirm", dict(payload, question="changed"), expected=409)
        user.send("confirm", dict(payload, price=3), expected=403)
        answer = user.send("confirm", payload)
        assert answer["price"] == answer["remaining"] == 0
        assert answer["answer"] == "A free answer"
        user.send("confirm", dict(payload, order=other["order"]), expected=429)
        user.send("quote", q, expected=429)
        assert second.send("status")["remaining"] == 1
        order2 = second.send("quote", q)
        second.send("confirm", dict(payload, order=order2["order"]))
        third = Browser(c, "third")
        third.send("quote", q, expected=429)
        assert third.send("status")["remaining"] == 0
        box = {"kind": "public-history", "ciphertext": uid()}
        user.send("archive", {"version": 0, "box": box})
        assert second.send("history")["box"] is None
        assert user.send("history")["box"] == box
        assert q["question"].encode() not in Store(cfg).path.read_bytes()
        assert Store(cfg).path != Store(settings(tmp_path)).path
        with Store(cfg).db() as db:
            db.execute("UPDATE orders SET updated=updated-86400")
        assert user.send("status")["remaining"] == 1


def test_preview_config_isolation(tmp_path: Path) -> None:
    from siri.hosted.preview import settings as preview_settings

    cfg = preview_settings("https://preview.example.org", tmp_path)
    change: Data
    for change in (
        {"trial": True},
        {"research": True},
        {"files": True},
        {"treasury": "test"},
        {"checkout_cents": 1},
        {"max_parallel": 2},
        {"models": []},
    ):
        with pytest.raises(ValueError):
            Settings.model_validate({**cfg.model_dump(), **change})
    for change in (
        {"price": 1},
        {"kind": "commercial"},
        {"origin": "https://provider.example.org"},
        {"key_env": "SIRI_PROVIDER_TEST"},
        {"owner": "test"},
        {"output_tokens": 1000},
    ):
        with pytest.raises(ValueError):
            Settings.model_validate(
                {
                    **cfg.model_dump(),
                    "models": [{**cfg.models[0].model_dump(), **change}],
                }
            )
