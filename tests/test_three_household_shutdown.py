"""Tests for DNS-free persistent PeerID, invitations, offline resolution & 3-household shutdown."""

from __future__ import annotations

import json
import socket
from datetime import timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.inference.mlx import MLXBackend
from siri.node.mesh import (
    PeerAddressBook,
    block_public_dns,
    create_household_invitation,
    create_signed_peer_record,
    derive_peer_id,
    is_dns_free_url,
    load_or_create_node_keypair,
    verify_peer_record,
)
from siri.node.shutdown_drill import run_three_household_shutdown_drill
from siri.provenance import utc_now
from siri.release.bundle import compute_artifact_tree_sha256
from siri.specialization.trainer import TrainingConfig, build_training_command


def test_block_public_dns_blocks_domains_and_allows_ip_literals() -> None:
    assert is_dns_free_url("http://10.0.2.20:8420") is True
    assert is_dns_free_url("http://[::1]:8420") is True
    assert is_dns_free_url("https://pregenie.github.io/siri/") is False
    assert is_dns_free_url("wss://relay.damus.io") is False

    with block_public_dns():
        with pytest.raises(OSError, match="Public DNS disabled"):
            socket.getaddrinfo("pregenie.github.io", 443)
        with pytest.raises(OSError, match="Public DNS disabled"):
            socket.getaddrinfo("huggingface.co", 443)
        # Raw literal IPv4 continues working with zero DNS
        res = socket.getaddrinfo("127.0.0.1", 8420)
        assert len(res) >= 1


def test_persistent_peer_id_ip_rotation_and_invitation_tamper_rejection(tmp_path: Path) -> None:
    key_file = tmp_path / "home.key"
    kp1 = load_or_create_node_keypair(key_file, key_id="household-a")
    kp2 = load_or_create_node_keypair(key_file, key_id="household-a")
    assert kp1.public_key_hex == kp2.public_key_hex
    assert derive_peer_id(kp1.public_key_hex) == derive_peer_id(kp2.public_key_hex)

    # Same PeerID updates its IP address when ISP rotates home IP
    t0 = utc_now()
    rec_old = create_signed_peer_record(
        keypair=kp1,
        display_name="household-a",
        direct_endpoints=["http://198.51.100.10:8420"],
        relay_endpoints=["http://203.0.113.5:8430"],
        now=t0,
    )
    rec_new = create_signed_peer_record(
        keypair=kp1,
        display_name="household-a",
        direct_endpoints=["http://198.51.100.99:8420"],
        relay_endpoints=["http://203.0.113.5:8430"],
        now=t0 + timedelta(minutes=5),
    )
    book = PeerAddressBook(tmp_path / "peers.json")
    assert book.upsert_peer(rec_old) is True
    assert book.upsert_peer(rec_new) is True
    stored = book.get_peer(rec_old.peer_id)
    assert stored is not None
    assert stored.direct_endpoints == ["http://198.51.100.99:8420"]

    # Tampered endpoint in PeerRecord fails cryptographic verification
    tampered = rec_new.model_copy(update={"direct_endpoints": ["http://192.0.2.66:8420"]})
    assert verify_peer_record(tampered) is False
    with pytest.raises(PermissionError):
        book.upsert_peer(tampered)

    # Expired household invitation is rejected
    expired_inv = create_household_invitation(
        inviter_keypair=kp1,
        inviter_peer=rec_new,
        expires_in_hours=-1.0,
        now=t0,
    )
    fresh_book = PeerAddressBook(tmp_path / "fresh.json")
    with pytest.raises(PermissionError):
        fresh_book.accept_invitation(expired_inv, now=t0)


def test_offline_siri_sha256_resolution_and_resume_adapter_flag(tmp_path: Path) -> None:
    mirrors = tmp_path / "mirrors"
    model_dir = mirrors / "open-base-1.5b"
    model_dir.mkdir(parents=True)
    (model_dir / "config.json").write_text('{"model": "open"}' + chr(10), encoding="utf-8")
    (model_dir / "weights.safetensors").write_bytes(b"OFFLINE-MODEL-WEIGHTS")
    model_sha = compute_artifact_tree_sha256(model_dir).tree_sha256

    adapter_dir = mirrors / "ckpt-step60"
    adapter_dir.mkdir(parents=True)
    (adapter_dir / "adapter_config.json").write_text('{"rank": 8}' + chr(10), encoding="utf-8")
    (adapter_dir / "0000060_adapters.safetensors").write_bytes(b"CKPT-60")
    adapter_sha = compute_artifact_tree_sha256(adapter_dir).tree_sha256

    with block_public_dns():
        be = MLXBackend(mirror_dirs=[mirrors])
        prov = be.get_model_provenance(f"siri-sha256://{model_sha}::siri-sha256://{adapter_sha}")
        assert Path(prov["model_ref"]).resolve() == model_dir.resolve()
        assert Path(prov["adapter_path"]).resolve() == adapter_dir.resolve()

        cfg = TrainingConfig(
            name="offline-resume",
            trainer="mlx_lora",
            base_model_id="open-base",
            target_model_id="resumed-v2",
            base_model_ref=f"siri-sha256://{model_sha}",
            dataset_dir=tmp_path / "ds",
            output_dir=tmp_path / "out",
            hyperparameters={
                "iters": 60,
                "resume_adapter_file": str(adapter_dir / "0000060_adapters.safetensors"),
                "mask_prompt": True,
            },
        )
        cmd = build_training_command(cfg, local_mirror_dirs=[mirrors])
        assert str(model_dir.resolve()) in cmd
        assert "--resume-adapter-file" in cmd
        assert "--mask-prompt" in cmd


def test_three_household_shutdown_test_with_dns_hard_blocked(tmp_path: Path) -> None:
    report = run_three_household_shutdown_drill(work_dir=tmp_path / "drill")
    assert report.public_dns_blocked is True
    assert report.founder_killed_mid_training is True
    assert report.fresh_household_d_joined_via_survivor is True
    assert report.household_d_peer_count >= 3
    assert report.phone_answer_received is True
    assert report.phone_within_one_minute_sla is True
    assert report.phone_answer_route == "http://10.0.2.20:8420"
    assert report.resumed_from_step == 60
    assert report.completed_to_step == 120
    assert report.resume_command_contains_flag is True
    assert report.independent_evaluation_passed is True
    assert report.adopted_locally_without_founder is True
    assert report.adopted_baseline_version == "cycle2-lora-v2"
    assert report.all_checks_passed is True


def test_cli_node_invite_join_and_shutdown_drill(tmp_path: Path) -> None:
    runner = CliRunner()
    inv_file = tmp_path / "household_a.invite.json"
    env = {"COLUMNS": "160"}

    r_inv = runner.invoke(
        app,
        [
            "node",
            "invite",
            "--node-id",
            "household-a",
            "--endpoint",
            "http://10.0.1.10:8420",
            "--state-dir",
            str(tmp_path / "state_a"),
            "--out",
            str(inv_file),
        ],
        env=env,
    )
    assert r_inv.exit_code == 0, r_inv.stdout
    assert inv_file.exists()
    inv_data = json.loads(inv_file.read_text(encoding="utf-8"))
    assert inv_data["inviter_peer"]["direct_endpoints"] == ["http://10.0.1.10:8420"]

    r_join = runner.invoke(
        app,
        [
            "node",
            "join-invite",
            str(inv_file),
            "--node-id",
            "household-d",
            "--state-dir",
            str(tmp_path / "state_d"),
        ],
        env=env,
    )
    assert r_join.exit_code == 0, r_join.stdout
    assert "Joined DNS-free mesh" in r_join.stdout

    r_drill = runner.invoke(app, ["node", "shutdown-drill"], env=env)
    assert r_drill.exit_code == 0, r_drill.stdout
    assert "THREE-HOUSEHOLD SHUTDOWN TEST: PASS" in r_drill.stdout
