"""Tests for global zero-config relay failover, anti-tamper/anti-replay defense & QR pairing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from network_fixtures import mailbox_sessions, verify_fixture
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.node.p2p import SyncHttpClient
from siri.node.rehearsal import paired_client
from siri.node.relay import (
    GlobalTransportRouter,
    HomeNodeRelayPoller,
    RelayedEnvelope,
    check_relay_failover_fsm_spec,
    create_relay_app,
)
from siri.node.schema import OptInContract, PlatformProbe
from siri.node.server import create_node_app
from siri.node.state_machine import NodeOnboardingMachine


def test_relay_failover_fsm_formal_proof() -> None:
    formal = check_relay_failover_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True


def test_global_failover_end_to_end_signed_and_adversarial_relay_defense(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_url = f"sqlite:///{tmp_path / 'home_nat_node.db'}"
    home_kp = Ed25519KeyPair(key_id="home-mac-behind-nat")
    phone_kp = Ed25519KeyPair(key_id="traveling-iphone")
    stranger_kp = Ed25519KeyPair(key_id="hostile-attacker")

    # Home computer runs behind NAT and is Ready
    onboarding = NodeOnboardingMachine(database_url=db_url)
    onboarding.opt_in_and_setup(
        opt_in=OptInContract(
            owner_id="philip",
            node_id="home-mac",
            max_ram_gb=8.0,
            max_disk_gb=10.0,
        ),
        probe=PlatformProbe(
            os_name="darwin",
            arch="arm64",
            total_ram_gb=24.0,
            free_disk_gb=100.0,
            accelerator="apple_metal",
            installed_runtimes=["ollama"],
        ),
    )
    assert onboarding.get_status("home-mac").state == "Ready"

    # Simulate: LAN unreachable + Relay 1 DOWN (503/network error) + Relay 2 HEALTHY
    relay_2_app = create_relay_app()
    relay_2_client = TestClient(relay_2_app, base_url="https://testserver")
    mailbox_sessions(
        relay_2_client,
        tmp_path,
        monkeypatch,
        [home_kp.public_key_hex, phone_kp.public_key_hex, stranger_kp.public_key_hex],
    )

    def _dead_transport(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Relay offline / unreachable")

    dead_client = httpx.Client(transport=httpx.MockTransport(_dead_transport))

    def _client_factory(base_url: str) -> SyncHttpClient:
        if base_url == "https://relay-2.community.siri":
            return relay_2_client
        return dead_client

    router = GlobalTransportRouter(
        direct_lan_url="http://192.168.1.42:8420",
        relay_urls=["https://relay-1-down.siri", "https://relay-2.community.siri"],
        client_factory=_client_factory,
    )

    # 1. Phone on cellular sends Ed25519-signed job submission -> seamlessly fails over to Relay 2!
    deliv = router.send_signed_command(
        sender_keypair=phone_kp,
        recipient_pubkey_hex=home_kp.public_key_hex,
        action="pool_submit",
        params={"job_id": "global-cell-job-1", "units": ["c1", "c2"]},
    )
    assert deliv.delivered is True
    assert deliv.transport_used == "https://relay-2.community.siri"
    assert deliv.attempted_transports == [
        "http://192.168.1.42:8420",
        "https://relay-1-down.siri",
        "https://relay-2.community.siri",
    ]

    # 2. Home node behind NAT polls Relay 2 outbound-only, verifies Ed25519, executes & signs reply
    verify_fixture(db_url, "sender", home_kp.public_key_hex, phone_kp.public_key_hex)
    poller = HomeNodeRelayPoller(
        database_url=db_url,
        home_keypair=home_kp,
        host_node_id="home-mac",
        authorized_phone_pubkeys={phone_kp.public_key_hex},
        client_factory=_client_factory,
    )
    outcome = poller.poll_relay_once("https://relay-2.community.siri")
    assert outcome.executed_count == 1
    assert outcome.responses_posted == 1

    # 3. Phone pulls & verifies home node's Ed25519-signed response
    replies = router.poll_verified_responses(
        phone_pubkey_hex=phone_kp.public_key_hex,
        expected_home_pubkey_hex=home_kp.public_key_hex,
    )
    assert len(replies) == 1
    assert replies[0].payload["result"]["job_id"] == "global-cell-job-1"
    assert replies[0].payload["result"]["state"] == "WaitingForCapacity"

    # 4. Adversarial Relay Defense:
    # (a) Unpaired stranger sends valid Ed25519 command -> REJECTED!
    router.send_signed_command(
        sender_keypair=stranger_kp,
        recipient_pubkey_hex=home_kp.public_key_hex,
        action="withdraw",
    )
    # (b) Compromised relay mutates a paired phone's command payload in transit -> REJECTED!
    t_now = datetime.now(tz=UTC)
    legit_signed = phone_kp.sign_payload(
        {
            "envelope_id": "env-tampered-1",
            "recipient_pubkey_hex": home_kp.public_key_hex,
            "action": "status",
            "params": {},
        }
    )
    tampered_signed = legit_signed.model_copy(
        update={
            "payload": {
                **legit_signed.payload,
                "action": "withdraw",
            }
        }
    )
    relay_2_client.post(
        "/relay/enqueue",
        json=RelayedEnvelope(
            envelope_id="env-tampered-1",
            recipient_pubkey_hex=home_kp.public_key_hex,
            sender_pubkey_hex=phone_kp.public_key_hex,
            kind="command",
            signed_envelope=tampered_signed,
            created_at=t_now,
            expires_at=t_now + timedelta(minutes=5),
        ).model_dump(mode="json"),
    )
    # (c) Compromised relay replays the already-executed job envelope_id -> REJECTED!
    replayed_signed = phone_kp.sign_payload(
        {
            "envelope_id": deliv.envelope_id,
            "recipient_pubkey_hex": home_kp.public_key_hex,
            "action": "withdraw",
            "params": {},
        }
    )
    relay_2_client.post(
        "/relay/enqueue",
        json=RelayedEnvelope(
            envelope_id=deliv.envelope_id,
            recipient_pubkey_hex=home_kp.public_key_hex,
            sender_pubkey_hex=phone_kp.public_key_hex,
            kind="command",
            signed_envelope=replayed_signed,
            created_at=t_now,
            expires_at=t_now + timedelta(minutes=5),
        ).model_dump(mode="json"),
    )

    adv = poller.poll_relay_once("https://relay-2.community.siri")
    assert adv.executed_count == 0
    assert adv.rejected_unauthorized_sender == 1
    assert adv.rejected_forged_or_tampered == 1
    assert adv.rejected_replayed == 1
    # Home node remained safely Ready (never withdrawn by any attack!)
    assert onboarding.get_status("home-mac").state == "Ready"

    dead_client.close()
    relay_2_client.close()


def test_qr_svg_endpoint_and_relay_cli(tmp_path: Path) -> None:
    web_app = create_node_app(database_url=f"sqlite:///{tmp_path / 'qr_node.db'}")
    with paired_client(web_app) as client:
        qr = client.get("/api/pair/qr.svg?url=http://192.168.1.42:8420/?code=K7M4P9")
        assert qr.status_code == 200
        assert qr.headers["content-type"] == "image/svg+xml"
        assert "<svg" in qr.text and "</svg>" in qr.text

    runner = CliRunner()
    res = runner.invoke(app, ["relay", "check-spec"])
    assert res.exit_code == 0
    assert '"all_invariants_hold": true' in res.stdout
