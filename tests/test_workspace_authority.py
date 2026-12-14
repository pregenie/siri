from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from siri.identity import pairing, vault
from siri.identity.records import Data, Denied, authority, sha, strict
from siri.identity.service import Commands, signed_request
from siri.node.server import create_node_app


def test_owner_restart_backup_and_revocation(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path}/a.db"
    commands = Commands(url)
    audience = commands.ledger
    a = vault.create("Owner", audience)
    home = tmp_path / "vault"
    password = "temporary fixture password"
    vault.write(home, vault.seal(a, password, "device"))
    assert a["root"].encode() not in home.read_bytes()
    with pytest.raises(Denied):
        vault.unseal(strict(home.read_bytes()), "wrong password test", "device")
    b = vault.unseal(strict(home.read_bytes()), password, "device")
    state = authority(b["chain"])
    kit = vault.backup(a, password)
    restored = vault.restore(kit, password, state["owner"], audience)
    assert authority(restored["chain"])["pending"] and restored["device"] != a["device"]
    with pytest.raises(Denied):
        vault.restore(kit, password, "not my identity", audience)
    rotated = vault.advance(a, state["devices"], rotate=True)
    assert authority(rotated["chain"])["owner"] == state["owner"] and rotated["root"] != a["root"]
    restarted = Commands(url)
    assert restarted.ledger == audience
    invite = pairing.invite(a, audience)
    newkey, answer = pairing.respond(invite)
    with pytest.raises(Denied):
        pairing.approve(a, answer, "wrong code")
    updated = pairing.approve(a, answer, sha(answer)[:12])
    with pytest.raises(Denied):
        pairing.approve(updated, answer, sha(answer)[:12])
    phone: Data = {"device": newkey, "chain": updated["chain"]}
    sid = restarted.execute(signed_request(phone, audience, "unlock", {}))["session"]
    assert (
        restarted.execute(signed_request(phone, audience, "me", {}, sid=sid))["owner"]
        == state["owner"]
    )
    with pytest.raises(Denied):
        restarted.execute(signed_request(phone, audience, "link", {}, sid=sid))
    revoke = vault.advance(updated, state["devices"], revoke=[answer["public"]])
    restarted.execute(signed_request(revoke, audience, "unlock", {}))
    with pytest.raises(Denied):
        restarted.execute(signed_request(phone, audience, "me", {}, sid=sid))
    with pytest.raises(Denied):
        restarted.execute(signed_request(a, audience, "unlock", {}))


def test_transport_never_selects_a_wallet(tmp_path: Path) -> None:
    with TestClient(create_node_app(database_url=f"sqlite:///{tmp_path}/node.db")) as c:
        endpoint = "/api/v2/command"
        ledger = c.get("/api/v2/status").json()["ledger"]
        owner = vault.create("Fixture", ledger)
        request = signed_request(owner, ledger, "unlock", {})
        headers = {"X-SIRI-Workspace": "1"}
        assert c.post(endpoint, json=request).status_code == 403
        assert (
            c.post(
                endpoint, json=request, headers={**headers, "origin": "https://bad.invalid"}
            ).status_code
            == 403
        )
        result = c.post(endpoint, json=request, headers=headers)
        assert result.status_code == 200, result.text
        sid = result.json()["session"]
        assert c.post(endpoint, json=request, headers=headers).status_code == 409
        for path in (
            "/api/credits/savings/other",
            "/api/value/dashboard/other",
            "/api/credits/audit",
        ):
            assert c.get(path).status_code == 403
        for path in ("/api/credits/spend", "/api/catalog/seed-demo", "/api/recovery/export"):
            assert c.post(path, json={}).status_code == 403
        assert c.post(
            endpoint, json=signed_request(owner, ledger, "lock", {}, sid=sid), headers=headers
        ).is_success
        assert (
            c.post(
                endpoint, json=signed_request(owner, ledger, "me", {}, sid=sid), headers=headers
            ).status_code
            == 401
        )


def test_contribution_controls_are_owner_scoped(tmp_path: Path) -> None:
    from siri.identity.records import READ
    from siri.pool.state_machine import PoolScheduler

    url = f"sqlite:///{tmp_path}/contribution.db"
    c = Commands(url)
    a = vault.create("Owner", c.ledger)
    owner = authority(a["chain"])["owner"]
    key = vault.key(a["device"]).public_key_hex
    pool = PoolScheduler(url)
    for ident, account in [("authorized", owner), ("other", "unrelated")]:
        pool.enroll_device(device_id=ident, owner_id=account, hardware_class="laptop")
    sid = c.execute(signed_request(a, c.ledger, "unlock", {}))["session"]

    def request(op: str, **args: object) -> Data:
        return c.execute(signed_request(a, c.ledger, op, args, sid=sid))

    with pytest.raises(Denied):
        request("resources")
    with pytest.raises(Denied):
        request("guide-status", view="resources")
    a = vault.advance(a, {key: vault.grant("Owner", READ + ["resources.offer"], c.ledger)})
    sid = c.execute(signed_request(a, c.ledger, "unlock", {}))["session"]
    devices = request("resources")["devices"]
    assert len(devices) == 1 and devices[0]["id"] == "authorized"
    limits = {
        "revision": devices[0]["revision"],
        "available": True,
        "verification": False,
        "concurrency": 1,
    }
    with pytest.raises(Denied):
        request("limits", id="other", memory="2", **limits)
    with pytest.raises(Denied):
        request("limits", id="authorized", memory="2000", **limits)
    revised = request("limits", id="authorized", memory="2", **limits)
    assert revised["available"] and revised["memory"] == "2.0"
    totals = request("guide-status", view="resources")
    assert totals["enrolled"] == 1 and totals["memory"] == "2" and totals["slots"] == 1
    assert request("guide-status", view="jobs")["workloads"] == {}
    with pytest.raises(Denied):
        request("guide-status", view="resources", owner="unrelated")
    with pytest.raises(Denied):
        request("guide-status", view="limits")
    with pytest.raises(Denied):
        request("limits", id="authorized", memory="3", **limits)
    final = request("withdraw-device", id="authorized", revision=revised["revision"])
    assert not final["available"] and final["status"] == "withdrawn"
