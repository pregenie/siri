"""End-to-end tests for client-isolated ship/hotel Wi-Fi & cellular QR pairing via relays."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from network_fixtures import mailbox_sessions, verify_fixture

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.node.p2p import SyncHttpClient
from siri.node.pairing import PhonePairingManager
from siri.node.rehearsal import paired_client
from siri.node.relay import (
    GlobalTransportRouter,
    HomeNodeRelayPoller,
    create_relay_app,
)
from siri.node.server import create_node_app


def test_ship_wifi_client_isolation_qr_pairing_control_and_revocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Proves full browser-to-laptop pairing & control when LAN is 100% blocked (ship Wi-Fi)."""
    db_url = f"sqlite:///{tmp_path / 'ship_macbook.db'}"
    home_kp = Ed25519KeyPair(key_id="ship-macbook")

    # Relay #1 is down/unreachable; Relay #2 serves BOTH the PWA HTML and the stateless mailbox
    relay_2_app = create_relay_app()
    relay_2_client = TestClient(relay_2_app, base_url="https://testserver")
    mailbox_sessions(
        relay_2_client, tmp_path, monkeypatch, [home_kp.public_key_hex, "phone-ship-safari-1"]
    )

    def _dead(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Client isolation / relay 1 unreachable")

    dead_client = httpx.Client(transport=httpx.MockTransport(_dead))

    def _factory(base_url: str) -> SyncHttpClient:
        if base_url == "https://relay-2.siri.community":
            return relay_2_client
        return dead_client

    # 1. MacBook creates a dual-path QR challenge encoding LAN + interchangeable relays
    node_app = create_node_app(
        database_url=db_url,
        host_node_id="ship-macbook",
        require_pairing_for_remote=True,
        relay_urls=["https://relay-1-down.siri", "https://relay-2.siri.community"],
        home_keypair=home_kp,
    )
    with paired_client(node_app) as host_client:
        ch = host_client.post("/api/pair/create").json()
        parsed = urlparse(ch["phone_connect_url"])
        qs = parse_qs(parsed.fragment)
        assert qs["code"][0] == ch["challenge_code"]
        assert qs["pub"][0] == home_kp.public_key_hex
        assert "https://relay-2.siri.community" in qs["relays"][0]
        assert qs["lan"][0].startswith("https://")

        # 2. Phone on ship Wi-Fi loads PWA directly from Relay #2 (even with LAN isolated!)
        assert relay_2_client.get("/").status_code == 200
        assert "Sifris — Zero-Setup Sovereign Node" in relay_2_client.get("/classic.html").text
        assert relay_2_client.get("/favicon.ico").status_code == 200
        assert relay_2_client.get("/logo.jpeg").status_code == 200
        assert "workspace.js" in relay_2_client.get("/sw.js").text
        assert "data-node" not in relay_2_client.get("/").text
        assert relay_2_client.get("/api/v2/status").status_code == 404
        for path in (
            "/live/",
            "/live/workspace.js",
            "/live/workspace-auth.js",
            "/live/workspace.css",
            "/live/models.js",
            "/live/assets.json",
            "/favicon.png",
        ):
            assert relay_2_client.get(path).status_code == 200, path

        # 3. Phone sends browser `pair_claim` -> fails over past LAN & dead Relay #1 to Relay #2
        router = GlobalTransportRouter(
            direct_lan_url=qs["lan"][0],
            relay_urls=qs["relays"][0].split(","),
            client_factory=_factory,
        )
        phone_mailbox = "phone-ship-safari-1"
        pair_deliv = router.send_browser_command(
            phone_mailbox_id=phone_mailbox,
            recipient_pubkey_hex=home_kp.public_key_hex,
            action="pair_claim",
            params={
                "challenge_code": qs["code"][0],
                "phone_device_id": phone_mailbox,
                "phone_label": "Philip iPhone on Cruise",
            },
        )
        assert pair_deliv.delivered is True
        assert pair_deliv.transport_used == "https://relay-2.siri.community"

        # 4. MacBook polls Relay #2 outbound-only, validates single-use code, returns signed token
        poller = HomeNodeRelayPoller(
            database_url=db_url,
            home_keypair=home_kp,
            host_node_id="ship-macbook",
            client_factory=_factory,
        )
        out1 = poller.poll_relay_once("https://relay-2.siri.community")
        assert out1.executed_count == 1
        assert out1.responses_posted == 1

        replies1 = router.poll_verified_responses(
            phone_pubkey_hex=phone_mailbox,
            expected_home_pubkey_hex=home_kp.public_key_hex,
        )
        assert len(replies1) == 1
        assert replies1[0].payload["ok"] is True
        phone_token = replies1[0].payload["result"]["token"]
        from siri.node.network import fingerprint

        verify_fixture(db_url, "device", ch["pairing_id"], fingerprint(phone_token))
        assert phone_token.startswith("siri_ph_")

        # 5. Phone uses token over Relay #2 to opt in MacBook, submit a pool job, and pause
        router.send_browser_command(
            phone_mailbox_id=phone_mailbox,
            recipient_pubkey_hex=home_kp.public_key_hex,
            action="opt_in",
            params={
                "owner_id": "philip",
                "node_id": "ship-macbook",
                "max_ram_gb": 8.0,
                "max_disk_gb": 10.0,
            },
            phone_token=phone_token,
        )
        router.send_browser_command(
            phone_mailbox_id=phone_mailbox,
            recipient_pubkey_hex=home_kp.public_key_hex,
            action="pool_submit",
            params={"job_id": "cruise-job-1", "units": ["c1", "c2"]},
            phone_token=phone_token,
        )
        out2 = poller.poll_relay_once("https://relay-2.siri.community")
        assert out2.executed_count == 2

        replies2 = router.poll_verified_responses(
            phone_pubkey_hex=phone_mailbox,
            expected_home_pubkey_hex=home_kp.public_key_hex,
        )
        assert len(replies2) == 2
        assert replies2[0].payload["result"]["state"] == "Ready"
        assert replies2[1].payload["result"]["state"] == "WaitingForCapacity"

        # 6. MacBook revokes phone -> next relayed browser command is REJECTED immediately!
        assert PhonePairingManager(db_url).revoke_phone(phone_device_id=phone_mailbox) == 1
        router.send_browser_command(
            phone_mailbox_id=phone_mailbox,
            recipient_pubkey_hex=home_kp.public_key_hex,
            action="withdraw",
            params={"node_id": "ship-macbook"},
            phone_token=phone_token,
        )
        out3 = poller.poll_relay_once("https://relay-2.siri.community")
        assert out3.executed_count == 0
        assert out3.rejected_unauthorized_sender == 1
        assert host_client.get("/api/status/ship-macbook").json()["state"] == "Ready"

    dead_client.close()
    relay_2_client.close()
