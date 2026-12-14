"""Offline owner, registry and remote discovery boundary probes."""

import json
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from test_workspace_exchange import Market
from typer.testing import CliRunner

from siri.cli import app
from siri.identity import pairing, vault
from siri.identity.optional_oidc import Challenge
from siri.identity.records import Data, Denied, sha, sign, strict
from siri.identity.service import Commands, signed_request


def test_terminal_kit_no_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "empty.db"
    monkeypatch.setenv("SIRI_DATABASE_URL", f"sqlite:///{db}")
    entry = CliRunner()
    home = tmp_path / "private"
    kit = tmp_path / "kit"
    secret = "temporary password"

    def invoke(op: str, *args: str, passwords: list[str] | None = None) -> Data:
        with patch("siri.identity.cli.getpass", side_effect=passwords or [secret]):
            result = entry.invoke(app, ["identity", op, "--home", str(home), *args])
        assert result.exit_code == 0, result.stdout
        assert secret not in result.stdout
        return dict(json.loads(result.stdout))

    owner = invoke("create", passwords=[secret] * 2)["owner"]
    assert invoke("show")["state"]["owner"] == owner
    # Simulate a previously verified link. Removal must work offline without even importing JWT.
    device_file = home / "device.json"
    profile = vault.unseal(strict(device_file.read_bytes()), secret, "device")
    from siri.identity.cli import persist

    persist(
        device_file,
        {**profile, "provider": {"issuer": "offline", "subject": "known"}},
        secret,
        True,
    )
    with (
        patch.dict("sys.modules", {"jwt": None}),
        patch("socket.create_connection", side_effect=AssertionError),
    ):
        assert invoke("optional-unlink") == {"optional_link": False}
        assert invoke("unlock")["state"]["owner"] == owner
        assert vault.unseal(strict(device_file.read_bytes()), secret, "device") == profile
    invoke("backup", "--out", str(kit), passwords=[secret, "kit " + secret, "kit " + secret])
    assert invoke("verify", "--file", str(kit), "--expected", owner, passwords=["kit " + secret])[
        "verified"
    ]
    home = tmp_path / "restored"
    assert (
        invoke(
            "restore",
            "--file",
            str(kit),
            "--expected",
            owner,
            passwords=["kit " + secret, secret, secret],
        )["owner"]
        == owner
    )
    assert not db.exists()
    assert invoke("show")["state"]["pending"]
    with pytest.raises(Denied):
        vault.restore(
            {**strict(kit.read_bytes()), "suite": "other"}, "kit " + secret, owner, "offline"
        )
    with pytest.raises(Denied):
        strict(b'{"a":1,"a":1}')


def test_status_device_denials_and_history_fork(tmp_path: Path) -> None:
    c = Commands(f"sqlite:///{tmp_path}/status.db")
    owner = vault.create("Owner", c.ledger)
    invitation = pairing.invite(owner, c.ledger)
    with patch("time.time", return_value=time.time() + 301), pytest.raises(Denied):
        pairing.respond(invitation)
    seed, answer = pairing.respond(invitation)
    approved = pairing.approve(owner, answer, sha(answer)[:12])
    phone = {"device": seed, "chain": approved["chain"]}
    session = c.execute(signed_request(phone, c.ledger, "unlock", {}))["session"]
    assert c.execute(signed_request(phone, c.ledger, "jobs", {}, sid=session)) == {"jobs": []}
    for op in (
        "statement",
        "settle",
        "link",
        "capture",
        "publish",
        "orders",
        "pair",
        "export",
        "provider",
        "share",
        "market",
        "sync",
    ):
        with pytest.raises(Denied):
            c.execute(signed_request(phone, c.ledger, op, {}, sid=session))
    with pytest.raises(Denied):
        c.execute(signed_request(phone, c.ledger, "jobs", {"member": "other"}, sid=session))
    thief = {**phone, "device": vault.seed()}
    with pytest.raises(Denied):
        c.execute(signed_request(thief, c.ledger, "unlock", {}))
    fork = vault.advance(owner, owner["chain"][-1]["body"]["devices"], rotate=True)
    with pytest.raises(Denied, match="Conflicting"):
        c.execute(signed_request(fork, c.ledger, "unlock", {}))
    with pytest.raises(Denied, match="Conflicting"):
        c.execute(signed_request(phone, c.ledger, "jobs", {}, sid=session))


def test_bound_channel_lineage_and_retirement(tmp_path: Path) -> None:
    m = Market(tmp_path)
    at = int(time.time() * 1000) - 10
    args = {
        "id": "binding1",
        "session": "abc",
        "instance_id": "Pump P-04",
        "quantity": "Flow",
        "site": "Outlet",
        "method": "Manual",
        "unit": "L/min",
        "instrument": "FS-01",
        "rate": "1",
        "tolerance": 100,
        "start": at - 100,
        "end": at + 1000000,
        "origin": "Reported",
        "calibration": "Unknown",
        "reference": "",
        "replacement": "",
    }
    sample = {"session": "abc", "sequence": 1, "time": at, "value": "7.8", "root": "source-a"}
    assert m.run("devon", "capture", binding=args, samples=[sample, sample])["accepted"] == 1
    assert m.run("devon", "capture", binding=args, samples=[{**sample, "sequence": 2}])[
        "quarantined"
    ]
    neutral = {**args, "id": "neutral", "session": "xyz", "instrument": "FS-02"}
    m.run(
        "devon",
        "capture",
        binding=neutral,
        samples=[{**sample, "value": "0", "session": "xyz", "root": "independent"}],
    )
    panel = m.run(
        "devon", "panel", bindings=["binding1", "neutral"], missing="quarantine", group="fixed"
    )
    check = {"panel": panel["id"], "cutoff": int(time.time() * 1000)}
    full = m.run("devon", "coverage", **check, episode="1", sequences={"binding1": 1, "neutral": 1})
    partial = m.run("devon", "coverage", **check, episode="2", sequences={"binding1": 1})
    assert full["roster"] == partial["roster"] == ["binding1", "neutral"]
    assert full["status"] == "complete" and full["usable"] == 2
    assert partial["status"] == "quarantine" and partial["usable"] == 1 and partial["total"] == 2
    with pytest.raises(Denied):
        m.run("devon", "coverage", **check, episode="2", sequences={"binding1": 1, "neutral": 1})
    new = {**args, "id": "binding2", "session": "def", "site": "Inlet", "replacement": "binding1"}
    with pytest.raises(Denied):
        m.run("devon", "capture", binding=new, samples=[sample])
    m.run("devon", "capture", binding=new, samples=[])
    with pytest.raises(Denied):
        m.run("devon", "capture", binding=args, samples=[sample])
    assert m.run(
        "devon", "panel", bindings=["binding1", "binding2"], missing="quarantine", group="pilot"
    )["channels"] == ["binding1", "binding2"]
    assert m.run("marcus", "inputs") == {"bindings": []}


def test_federation_partition_withdrawal_and_collision(tmp_path: Path) -> None:
    m = Market(tmp_path)
    origin, seller = vault.key(vault.seed()), vault.key(vault.seed())
    m.c.origins["remote"] = origin.public_key_hex
    now = int(time.time())

    def update(version: int = 1, previous: str = "", **changes: object) -> Data:
        t = sign(
            seller,
            {
                "purpose": "siri.discovery.v1",
                "origin": "remote",
                "seller": seller.public_key_hex,
                "id": "repair-remote",
                "category": "repair",
                "unit": "visit",
                "price": "1/3",
                "capacity": "5",
                "audience": "public",
                "expires": now + 600,
                "withdrawn": False,
                "revision": version,
                "previous": previous,
                "terms_hash": "0" * 64,
                **changes,
            },
        )
        stock = sign(
            origin,
            {
                "purpose": "siri.stock.v1",
                "version": version,
                "terms": sha(t),
                "expires": now + 300,
                "left": "4",
            },
        )
        return {"stock": stock, "listing": t}

    one = update()
    for bad in [
        update(audience="other"),
        update(audience="private"),
        update(address="private"),
        {**one, "stock": update(price="12")["stock"]},
    ]:
        with pytest.raises(Denied):
            m.run("devon", "sync", updates=[bad])
    assert m.run("devon", "sync", updates=[one, one]) == {
        "accepted": 1,
        "ignored": 1,
        "conflicts": 0,
    }
    assert m.run("devon", "market")["remote"][0]["discovery_only"]
    with patch("time.time", return_value=now + 320):
        assert m.run("devon", "market")["remote"][0]["stale"]
    assert m.run("devon", "statement")["available"] == "18"
    two = update(2, sha(one["listing"]), withdrawn=True)
    assert m.run("devon", "sync", updates=[two, one])["ignored"] == 1
    assert not m.run("devon", "market")["remote"]
    collision = update(2, sha(one["listing"]), price="9")
    assert m.run("devon", "sync", updates=[collision])["conflicts"] == 1
    assert not m.run("devon", "market")["remote"]


def test_optional_provider_never_replaces_authority(tmp_path: Path) -> None:
    jwt = pytest.importorskip("jwt")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    config = {
        "issuer": "https://issuer.invalid",
        "client": "local",
        "redirect": "http://127.0.0.1:8991/cb",
        "authorize": "https://issuer.invalid/start",
        "token": "https://issuer.invalid/token",
        "public_key": key.public_key()
        .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        .decode(),
    }

    def attempt(**extra: object) -> Data:
        ch = Challenge(config)
        assert "S256" in ch.url()
        stamp = int(time.time())
        payload = {
            "iss": config["issuer"],
            "sub": "one",
            "aud": "local",
            "nonce": ch.nonce,
            "email": "same@example.invalid",
            "iat": stamp,
            "exp": stamp + 60,
            **extra,
        }
        token = jwt.encode(payload, key, algorithm="RS256")
        callback = config["redirect"] + "?code=a&state=" + ch.state
        with httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"id_token": token}))
        ) as client:
            result = ch.resolve(callback, client)
            with pytest.raises(Denied):
                ch.resolve(callback, client)
            return result

    assert attempt() != attempt(sub="other")
    invalid: list[Data] = [{"iss": "wrong"}, {"aud": "other"}, {"nonce": "stale"}, {"exp": 1}]
    for bad in invalid:
        with pytest.raises(Denied):
            attempt(**bad)
    c = Commands(f"sqlite:///{tmp_path}/guest.db")
    with pytest.raises(Denied):
        c.execute(attempt())
