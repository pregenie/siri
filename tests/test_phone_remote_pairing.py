"""Tests for phone-to-remote-machine pairing, remote auth gating & revocation."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from siri.cli import app
from siri.node.pairing import check_phone_pairing_fsm_spec
from siri.node.rehearsal import paired_client, witness_pairing
from siri.node.server import create_node_app


def test_phone_pairing_fsm_formal_proof() -> None:
    formal = check_phone_pairing_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True


def test_remote_phone_pairing_blocks_unpaired_allows_paired_and_enforces_revocation(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'remote_host.db'}"
    web_app = create_node_app(
        database_url=db_url,
        require_pairing_for_remote=True,
        host_node_id="workshop-linux-box",
        bind_port=8420,
    )
    remote_headers = {"X-SIRI-Remote-Client": "192.168.1.99"}

    with TestClient(web_app, base_url="https://testserver") as client:
        # 1. Unpaired remote phone CANNOT control host or generate pairing codes
        assert client.post("/api/pair/create", headers=remote_headers).status_code == 403
        assert (
            client.post(
                "/api/opt-in",
                headers=remote_headers,
                json={
                    "owner_id": "stranger",
                    "node_id": "workshop-linux-box",
                    "max_ram_gb": 8.0,
                    "max_disk_gb": 10.0,
                },
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/pool/submit",
                headers=remote_headers,
                json={"job_id": "j-unauth", "submitter_id": "stranger"},
            ).status_code
            == 401
        )

        # 2. Host (localhost) generates a single-use 6-char pairing code
        host = paired_client(web_app)
        ch = host.post("/api/pair/create").json()
        code = ch["challenge_code"]
        assert len(code) == 6
        assert f"#code={code}" in ch["phone_connect_url"]

        # 3. Phone claims the pairing code -> receives revocable bearer token
        claim = client.post(
            "/api/pair/claim",
            headers=remote_headers,
            json={
                "challenge_code": code,
                "phone_device_id": "philip-iphone",
                "phone_label": "Philip iPhone",
            },
        )
        assert claim.status_code == 200
        witness_pairing(web_app, claim.json())
        token = claim.json()["token"]
        assert token.startswith("siri_ph_")

        # 4. Single-use invariant: second claim of same code is REJECTED (HTTP 400)
        reuse = client.post(
            "/api/pair/claim",
            headers=remote_headers,
            json={
                "challenge_code": code,
                "phone_device_id": "attacker-phone",
            },
        )
        assert reuse.status_code == 400

        # 5. Paired phone controls remote host cleanly with X-SIRI-Phone-Token
        paired_headers = {**remote_headers, "X-SIRI-Phone-Token": token}
        opt = client.post(
            "/api/opt-in",
            headers=paired_headers,
            json={
                "owner_id": "philip",
                "node_id": "workshop-linux-box",
                "max_ram_gb": 8.0,
                "max_disk_gb": 10.0,
            },
        )
        assert opt.status_code == 200
        assert opt.json()["state"] == "Ready"
        assert opt.json()["verification_verdict"] == "CONCLUSIVE_PASS"

        job = client.post(
            "/api/pool/submit",
            headers=paired_headers,
            json={
                "job_id": "remote-phone-job-1",
                "submitter_id": "philip-iphone",
                "units": ["u1", "u2"],
            },
        )
        assert job.status_code == 200
        assert job.json()["state"] == "WaitingForCapacity"

        assert (
            client.post("/api/pause/workshop-linux-box", headers=paired_headers).json()["state"]
            == "Paused"
        )
        assert (
            client.post("/api/resume/workshop-linux-box", headers=paired_headers).json()["state"]
            == "Ready"
        )

        info = host.get("/api/connect-info").json()
        assert info["require_pairing_for_remote"] is True
        assert len(info["paired_phones"]) == 2

        # 6. Host revokes phone -> token immediately fails with HTTP 401!
        rev = host.post("/api/pair/revoke/philip-iphone")
        assert rev.status_code == 200 and rev.json()["revoked_sessions"] == 1
        assert (
            client.post("/api/pause/workshop-linux-box", headers=paired_headers).status_code == 401
        )

    # CLI pair-code smoke test
    runner = CliRunner()
    env = {"SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_pair.db'}", "COLUMNS": "160"}
    res = runner.invoke(app, ["node", "pair-code", "--node-id", "remote-mac"], env=env)
    assert res.exit_code == 0, res.stdout
    assert "Phone Pairing Code:" in res.stdout
    assert "#code=" in res.stdout
