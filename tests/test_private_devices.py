"""Exercise the signed private queue, including an unrelated owner and device withdrawal."""

import secrets
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from network_fixtures import verify_fixture

from siri.crypto_gate.rehearsal import Simulation
from siri.identity import vault
from siri.identity.records import READ, Data, Denied, sha, verify
from siri.identity.service import Commands, signed_request
from siri.node.server import create_node_app
from siri.workspace.coordinator import private_app
from siri.workspace.personal import SCOPE
from siri.workspace.worker import PersonalWorker, decrypt, seal


def household(url: str, commands: Commands, sim: Simulation | None = None) -> list[Data]:
    sim = sim or Simulation()
    seeds = [vault.seed() for _ in range(4)]
    root = vault.create("Phone", commands.ledger)
    seeds[0] = root["device"]
    roles = ["Phone", "Desk", "Travel", "Server"]
    grant = {
        vault.key(seed).public_key_hex: vault.grant(label, READ + [SCOPE], commands.ledger)
        for label, seed in zip(roles, seeds, strict=True)
    }
    root = vault.advance(root, grant)
    household = [root] + [
        dict(device=seed, label=roles[j], chain=root["chain"])
        for j, seed in enumerate(seeds[1:], 1)
    ]
    unrelated = vault.create("Unrelated", commands.ledger)
    pub = vault.key(unrelated["device"]).public_key_hex
    unrelated = vault.advance(
        unrelated, {pub: vault.grant("Other", READ + [SCOPE], commands.ledger)}
    )
    household.append(unrelated)
    for account in household:
        verify_fixture(
            url, "workspace", commands.ledger, vault.key(account["device"]).public_key_hex, sim
        )
    return household


def test_household(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/home.db"
    c = Commands(url)
    profiles = household(url, c)
    root = profiles[0]

    def send(signed: Data) -> Data:
        return c.execute(signed, via_node=True)

    def new_worker(i: int) -> PersonalWorker:
        def local(value: Any) -> Any:
            return {"answer": sorted(value), "on": profiles[i]["label"]}

        return PersonalWorker(profiles[i], send, {"sort": local})

    devices = [new_worker(i) for i in range(5)]
    for worker in devices:
        worker.start()
    caller, desk, travel, server, other = devices
    offers = caller.call("personal-list")["workers"]
    assert {w["offer"]["public"] for w in offers} == {w.device for w in devices[:4]}
    assert len(other.call("personal-list")["workers"]) == 1

    def submit(src: PersonalWorker, dst: PersonalWorker) -> tuple[str, ec.EllipticCurvePrivateKey]:
        token = secrets.token_hex(16)
        key = ec.generate_private_key(ec.SECP256R1())
        offer = next(w["offer"] for w in offers if w["offer"]["public"] == dst.device)
        packet = seal(
            src.profile,
            key,
            dst.device,
            offer["body"]["key"],
            "sort",
            token,
            ["private kiwi", "apple"],
            result=False,
        )
        src.call("personal-send", packet=packet, offer=sha(offer))
        return token, key

    with pytest.raises(Denied):
        submit(other, server)
    with pytest.raises(Denied):
        submit(caller, caller)
    active = [
        (target, *submit(src, target), src)
        for src, target in [(caller, desk), (caller, travel), (caller, server), (desk, caller)]
    ]
    with pytest.raises(Denied):
        submit(caller, server)
    assert other.call("personal-check", id=active[0][1]) == {"state": "unavailable"}
    assert all(w["busy"] for w in caller.call("personal-list")["workers"])
    travel.call("personal-stop")
    assert caller.call("personal-check", id=active[1][1])["state"] == "unavailable"
    for dst, token, key, src in active:
        if dst is travel:
            continue
        assert dst.poll()
        result = src.call("personal-check", id=token)["packet"]
        body = verify(result, dst.device, "siri.personal.result.v1")
        assert body["id"] == token and body["peer"] == src.device
        assert decrypt(key, body) == {
            "ok": True,
            "value": {"answer": ["apple", "private kiwi"], "on": dst.profile["label"]},
        }
        src.call("personal-cancel", id=token)
        assert src.call("personal-check", id=token)["state"] == "unavailable"
    assert b"private kiwi" not in (tmp_path / "home.db").read_bytes()
    token, _ = submit(caller, server)
    msg = server.call("personal-take")["packet"]
    assert not server.call("personal-take").get("packet")
    reply = server.handle(msg)
    with pytest.raises(Denied):
        server.handle(msg)
    caller.call("personal-cancel", id=token)
    with pytest.raises(Denied):
        server.call("personal-finish", packet=reply)
    # The CLI's --once worker exits before the sender's next poll.
    done, opening_key = submit(caller, server)
    assert server.poll()
    token, _ = submit(caller, server)
    server.stop()
    assert caller.call("personal-check", id=token)["state"] == "unavailable"
    finished = caller.call("personal-check", id=done)
    assert finished["state"] == "complete"
    sealed = verify(finished["packet"], server.device, "siri.personal.result.v1")
    assert decrypt(opening_key, sealed)["value"]["on"] == "Server"
    assert other.call("personal-check", id=done)["state"] == "unavailable"
    caller.call("personal-cancel", id=done)
    assert caller.call("personal-check", id=done)["state"] == "unavailable"
    grants = dict(root["chain"][-1]["body"]["devices"])
    del grants[desk.device]
    changed = vault.advance(root, grants, revoke=[desk.device])
    send(signed_request(changed, c.ledger, "unlock", {}))
    with pytest.raises(Denied):
        desk.call("personal-list")


def test_https_origin_limits(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/host.db"
    c = Commands(url)
    a = household(url, c)[0]
    origin = "https://home.example.org"
    headers = {"Origin": origin, "X-SIRI-Workspace": "1"}
    path = "/api/v2/command"
    with TestClient(create_node_app(database_url=url), base_url=origin) as client:
        assert client.get("/api/v2/status").status_code == 403
    app = private_app(url, origin)
    with TestClient(app, base_url=origin) as client:
        assert client.get("/api/monitor").status_code == 404
        assert client.post("/api/workspace/extract").status_code == 404
        assert 'data-personal="1"' in client.get("/").text
        assert client.get("/api/v2/status").json()["ledger"] == c.ledger
        packet = signed_request(a, c.ledger, "unlock", {})
        assert (
            client.post(
                path, headers={**headers, "Origin": "https://unrelated.invalid"}, json=packet
            ).status_code
            == 403
        )
        sid = client.post(path, headers=headers, json=packet).json()["session"]

        def query(op: str) -> int:
            response = client.post(
                path, headers=headers, json=signed_request(a, c.ledger, op, {}, sid=sid)
            )
            return int(response.status_code)

        assert query("personal-list") == 200
        assert query("investigate") == 403
        assert query("statement") == 403
        assert query("node-chat") == 403
        assert query("lock") == 200
        assert query("personal-list") == 401
    with TestClient(app, base_url="https://other.invalid") as client:
        assert client.get("/api/v2/status").status_code == 403


def test_private_grant_is_explicit_and_bound_to_signed_pairing(tmp_path: Path) -> None:
    from siri.identity import pairing
    from siri.workspace.worker import statistics, word_count

    url = f"sqlite:///{tmp_path}/invite.db"
    c = Commands(url)
    owner = vault.create("Desk", c.ledger)
    ordinary = pairing.invite(owner, c.ledger)
    assert SCOPE not in ordinary["body"]["scopes"]
    invite = pairing.invite(owner, c.ledger, personal=True)
    device, response = pairing.respond(invite)
    approved = pairing.approve(owner, response, sha(response)[:12])
    peer = {"chain": approved["chain"], "device": device}
    worker = PersonalWorker(peer, c.execute, {"statistics": statistics, "word_count": word_count})
    assert worker.handlers["word_count"]("test words")["words"] == 2
    assert worker.handlers["statistics"]([5, 6])["mean"] == 5.5
    with pytest.raises(Denied):
        worker.handlers["statistics"]([True])
    with pytest.raises(Denied):
        worker.start()
    # The private HTTPS surface rejects an owner-approved but unverified device at unlock.
    origin = "https://host.invalid"
    with TestClient(private_app(url, origin), base_url=origin) as client:
        result = client.post(
            "/api/v2/command",
            json=signed_request(peer, c.ledger, "unlock", {}),
            headers={"X-SIRI-Workspace": "1"},
        )
        assert result.status_code == 403
    invite["body"]["scopes"].append("market.order")
    with pytest.raises(Denied):
        pairing.respond(invite)
