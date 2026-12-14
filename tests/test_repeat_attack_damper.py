"""Tests for Layer-0 Repeat-Attack Damper, Priority Lane Isolation, LRU RAM cap & micro-puzzle."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.post_quantum import MerkleWOTSKeyPair
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.crypto_gate.schema import TrustProfile
from siri.node.mesh import create_signed_peer_record
from siri.node.rate_guard import (
    RepeatAttackDamper,
    run_flood_stress_drill,
    solve_micro_puzzle,
    verify_micro_puzzle,
)
from siri.node.server import create_node_app


def test_10k_flood_stress_drill_and_bounded_ram_lru() -> None:
    report = run_flood_stress_drill(
        attack_requests=10_000,
        ip_spray_count=2_000,
        max_tracked_origins=256,
    )
    assert report.all_checks_passed is True
    assert report.reached_crypto_or_ai <= 3
    assert report.dropped_at_layer0 >= 9_997
    assert report.shed_rate_pct >= 99.97
    assert report.honest_phone_succeeded == report.honest_phone_sent
    assert report.honest_trusted_peer_succeeded == report.honest_trusted_peer_sent
    assert report.peak_tracked_origins <= 256
    assert report.mean_drop_microseconds < 500.0


def test_exponential_backoff_and_adaptive_blake2b_micro_puzzle() -> None:
    damper = RepeatAttackDamper(strikes_before_mute=3, enable_adaptive_puzzle=True)
    ip = "198.51.100.88"
    t0 = 1000.0

    # Clean first attempt admitted without puzzle
    assert damper.check_ingress(lane="unknown", source_ip=ip, now_mono=t0).allowed is True

    # Strike 1 -> warns (0s mute) and triggers lightweight adaptive BLAKE2b micro-puzzle
    assert damper.record_strike(source_ip=ip, reason="bad_sig", now_mono=t0) == 0.0
    d_warn = damper.check_ingress(lane="unknown", source_ip=ip, now_mono=t0 + 1.0)
    assert d_warn.allowed is False
    assert d_warn.reason == "micro_puzzle_required"
    assert d_warn.required_puzzle_bits == 8

    # Solving the micro-puzzle lets a legitimately retrying client pass
    nonce = solve_micro_puzzle("chal-1", d_warn.required_puzzle_bits)
    assert verify_micro_puzzle("chal-1", nonce, d_warn.required_puzzle_bits) is True
    d_solved = damper.check_ingress(
        lane="unknown",
        source_ip=ip,
        puzzle_challenge="chal-1",
        puzzle_nonce=nonce,
        now_mono=t0 + 1.1,
    )
    assert d_solved.allowed is True

    # Escalating strikes trigger exponential mute: 15s -> 60s -> 300s -> 1800s -> 86400s
    assert damper.record_strike(source_ip=ip, reason="bad_sig_2", now_mono=t0 + 2.0) == 0.0
    assert damper.record_strike(source_ip=ip, reason="bad_sig_3", now_mono=t0 + 3.0) == 15.0
    assert damper.record_strike(source_ip=ip, reason="bad_sig_4", now_mono=t0 + 4.0) == 60.0
    assert damper.record_strike(source_ip=ip, reason="bad_sig_5", now_mono=t0 + 5.0) == 300.0

    # Correlated /24 subnet sibling IP is ALSO damped at Layer 0!
    sibling = damper.check_ingress(lane="unknown", source_ip="198.51.100.99", now_mono=t0 + 6.0)
    assert sibling.allowed is False
    assert sibling.reason == "repeat_attacker_muted"

    # Oversized body rejected before reading
    huge = damper.check_ingress(
        lane="unknown", source_ip="10.9.9.9", content_length=10_000_000, now_mono=t0 + 6.0
    )
    assert huge.allowed is False
    assert huge.status_code == 413


def test_live_http_middleware_auto_mutes_repeat_attacker_while_honest_peers_succeed(
    tmp_path: Path,
) -> None:
    damper = RepeatAttackDamper(
        strikes_before_mute=2,
        unknown_rate_per_sec=10.0,
        unknown_burst=20.0,
        enable_adaptive_puzzle=False,
    )
    node_app = create_node_app(
        database_url=f"sqlite:///{tmp_path / 'flood_node.db'}",
        host_node_id="household-a",
        rate_guard=damper,
    )

    # Register a trusted peer in household-a's PeerAddressBook
    trusted_kp = Ed25519KeyPair(key_id="household-b")
    trusted_rec = create_signed_peer_record(
        keypair=trusted_kp,
        display_name="household-b",
        direct_endpoints=["http://10.0.2.20:8420"],
    )
    node_app.state.peer_book.upsert_peer(trusted_rec)

    attacker_kp = Ed25519KeyPair(
        key_id="attacker-x", pq_keypair=MerkleWOTSKeyPair(tree_height=3)
    )

    with TestClient(node_app) as client:
        # Attacker sends 2 bad requests (blocked by DualGateMeshGuard -> auto-strikes Layer 0)
        for idx in range(2):
            env = attacker_kp.sign_payload({"attempt": idx})
            r = client.post(
                "/api/p2p/security/evaluate",
                headers={"X-SIRI-Source-IP": "198.51.100.77", "X-SIRI-Peer-ID": "attacker-x"},
                json={
                    "action": "adopt_release",
                    "peer_id": "attacker-x",
                    "signed_envelope": env.model_dump(mode="json"),
                    "truth_observations": [],
                    "trust_profile": TrustProfile(
                        peer_id="attacker-x",
                        activity_context="model_release",
                        is_newcomer=True,
                    ).model_dump(mode="json"),
                    "requested_exposure_units": 500.0,
                },
            )
            assert r.status_code == 200
            assert r.json()["status"] == "blocked"

        # 3rd request from attacker is immediately dropped at Layer 0 (HTTP 429, zero crypto!)
        r_muted = client.post(
            "/api/p2p/ask",
            headers={"X-SIRI-Source-IP": "198.51.100.77", "X-SIRI-Peer-ID": "attacker-x"},
            json={"question": "flood spam"},
        )
        assert r_muted.status_code == 429
        assert r_muted.json()["reason"] == "repeat_attacker_muted"

        # Honest trusted household peer & owner phone remain 100% responsive (HTTP 200)!
        r_trusted = client.post(
            "/api/p2p/ask",
            headers={
                "X-SIRI-Source-IP": "10.0.2.20",
                "X-SIRI-Peer-ID": trusted_rec.peer_id,
            },
            json={"question": "What is the boiling point of water?"},
        )
        assert r_trusted.status_code == 200

        r_phone = client.post(
            "/api/p2p/ask",
            headers={"X-SIRI-Lane": "owner_phone"},
            json={"question": "Status check from owner phone"},
        )
        assert r_phone.status_code == 200

        snap = client.get("/api/p2p/security/damper").json()
        assert snap["currently_muted_origins"] >= 1
        assert snap["total_dropped_requests"] >= 1


def test_cli_crypto_flood_drill() -> None:
    runner = CliRunner()
    res = runner.invoke(
        app,
        ["crypto", "flood-drill", "--requests", "2000", "--ip-spray", "500"],
        env={"COLUMNS": "160"},
    )
    assert res.exit_code == 0, res.stdout
    assert "FLOOD DRILL: PASS" in res.stdout


pytestmark = pytest.mark.usefixtures("signed_scenario")
