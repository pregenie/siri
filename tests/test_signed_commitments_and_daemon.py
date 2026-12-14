"""Tests for blockchain-free signed commitments, offline P2P merge & native background daemon."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.exchange.reciprocal_settlement import (
    FractionalLendingViolation,
    InsufficientUnreservedCapacityError,
)
from siri.exchange.signed_commitments import (
    CommitmentIntegrityViolation,
    SignedCommitmentStore,
    check_signed_commitment_fsm_spec,
)
from siri.exchange.state_machine import UsuryGuardViolation
from siri.node.daemon import (
    BackgroundConditionMonitor,
    build_background_service_manifest,
    validate_service_manifest,
)
from siri.node.platforms import PlatformRegistry
from siri.node.rehearsal import paired_client
from siri.node.schema import DeviceConditionSnapshot, OptInContract, PlatformProbe
from siri.node.server import create_node_app
from siri.node.state_machine import NodeOnboardingMachine


def test_signed_commitment_fsm_formal_proof() -> None:
    report = check_signed_commitment_fsm_spec()
    assert report.all_invariants_hold is True
    assert report.deadlock_free is True
    assert report.states_explored >= 6


def test_direct_commitments_guards_offset_and_offline_global_merge(tmp_path: Path) -> None:
    node_a = SignedCommitmentStore(f"sqlite:///{tmp_path / 'node_a.db'}")
    elena = Ed25519KeyPair(key_id="elena")
    marcus = Ed25519KeyPair(key_id="marcus")
    priya = Ed25519KeyPair(key_id="priya")
    sam_witness = Ed25519KeyPair(key_id="sam")
    impostor_marcus = Ed25519KeyPair(key_id="marcus")

    node_a.register_capacity_slot(
        asset_id="wheat-bin-1",
        owner_id="elena",
        asset_kind="grade_a_wheat",
        unit="kg_grade_a_wheat",
        total_available=500,
    )

    # Mechanically blocked: interest over time (usury)
    with pytest.raises(UsuryGuardViolation):
        node_a.create_commitment(
            commitment_id="bad-usury",
            obligor_keypair=elena,
            beneficiary_keypair=marcus,
            obligor_id="elena",
            beneficiary_id="marcus",
            quantity=100,
            unit_label="kg_grade_a_wheat",
            interest_rate=0.05,
        )

    # Mechanically blocked: fractional backing
    with pytest.raises(FractionalLendingViolation):
        node_a.create_commitment(
            commitment_id="bad-frac",
            obligor_keypair=elena,
            beneficiary_keypair=marcus,
            obligor_id="elena",
            beneficiary_id="marcus",
            quantity=100,
            unit_label="kg_grade_a_wheat",
            backing_ratio=0.5,
        )

    # Mechanically blocked: over-booking local registered bin (> 500 kg)
    with pytest.raises(InsufficientUnreservedCapacityError):
        node_a.create_commitment(
            commitment_id="bad-overbook",
            obligor_keypair=elena,
            beneficiary_keypair=marcus,
            obligor_id="elena",
            beneficiary_id="marcus",
            quantity=600,
            unit_label="kg_grade_a_wheat",
            asset_id="wheat-bin-1",
        )

    # 1. Direct bilateral commitment: Elena -> Marcus (300 kg wheat), NO third-party tollbooth!
    c1 = node_a.create_commitment(
        commitment_id="c-tractor-1",
        obligor_keypair=elena,
        beneficiary_keypair=marcus,
        obligor_id="elena",
        beneficiary_id="marcus",
        quantity=300,
        tranche_count=2,
        unit_label="kg_grade_a_wheat",
        asset_id="wheat-bin-1",
        fallback_terms="Pre-authorized grain sorter slot at 160 kg/hr conservative rate",
    )
    assert len(c1.signatures) == 2

    # Double-booking remaining capacity (> 150 kg left in 500 kg bin) is blocked
    with pytest.raises(InsufficientUnreservedCapacityError):
        node_a.create_commitment(
            commitment_id="c-double-book",
            obligor_keypair=elena,
            beneficiary_keypair=priya,
            obligor_id="elena",
            beneficiary_id="priya",
            quantity=250,
            unit_label="kg_grade_a_wheat",
            asset_id="wheat-bin-1",
        )

    # 2. Impostor with same member name ("marcus") but different Ed25519 key is rejected!
    with pytest.raises(CommitmentIntegrityViolation, match="key does not match"):
        node_a.record_delivery_receipt(
            receipt_id="r-forged",
            commitment_id="c-tractor-1",
            beneficiary_keypair=impostor_marcus,
            quantity=100,
        )

    # 3. Genuine receipt signed by Marcus (+ optional witness Sam)
    r1 = node_a.record_delivery_receipt(
        receipt_id="r-1",
        commitment_id="c-tractor-1",
        beneficiary_keypair=marcus,
        quantity=150,
        optional_witness_keypairs=[sam_witness],
    )
    assert len(r1.signatures) == 2

    # Exact idempotent replay returns same record; conflicting quantity under same ID is rejected
    r1_replay = node_a.record_delivery_receipt(
        receipt_id="r-1",
        commitment_id="c-tractor-1",
        beneficiary_keypair=marcus,
        quantity=150,
    )
    assert r1_replay.content_digest == r1.content_digest
    with pytest.raises(CommitmentIntegrityViolation, match="Conflicting receipt replay"):
        node_a.record_delivery_receipt(
            receipt_id="r-1",
            commitment_id="c-tractor-1",
            beneficiary_keypair=marcus,
            quantity=100,
        )

    # Over-delivery beyond remaining 150 kg is blocked
    with pytest.raises(CommitmentIntegrityViolation, match="exceeds remaining"):
        node_a.record_delivery_receipt(
            receipt_id="r-over",
            commitment_id="c-tractor-1",
            beneficiary_keypair=marcus,
            quantity=201,
        )

    # 4. Three-way multilateral offset: Elena + Marcus + Priya settle remaining 150 kg cleanly
    node_a.record_multilateral_offset(
        offset_id="off-1",
        commitment_id="c-tractor-1",
        quantity=150,
        participant_keypairs=[elena, marcus, priya],
        notes="Elena delivers 150 kg to Priya; Priya supplies workshop solar power to Marcus.",
    )
    audit_a = node_a.audit_store()
    assert audit_a.all_verified is True
    assert audit_a.settled_commitment_count == 1
    assert audit_a.open_commitment_count == 0
    assert Fraction(audit_a.open_obligations_exact["c-tractor-1"]) == Fraction(0)

    # 5. Offline-first global sovereignty: Node B operates completely disconnected on another trade
    node_b = SignedCommitmentStore(f"sqlite:///{tmp_path / 'node_b.db'}")
    node_b.create_commitment(
        commitment_id="c-remote-2",
        obligor_keypair=priya,
        beneficiary_keypair=marcus,
        obligor_id="priya",
        beneficiary_id="marcus",
        quantity=Fraction(15, 2),
        unit_label="kwh_solar",
    )
    node_b.record_delivery_receipt(
        receipt_id="r-remote-1",
        commitment_id="c-remote-2",
        beneficiary_keypair=marcus,
        quantity=Fraction(5, 2),
    )

    # Bidirectional merge in opposite directions converges to the IDENTICAL state_fingerprint!
    b_after = node_b.sync_records(node_a.export_records())
    a_after = node_a.sync_records(node_b.export_records())
    assert a_after.all_verified is True
    assert b_after.all_verified is True
    assert a_after.state_fingerprint == b_after.state_fingerprint
    assert a_after.record_count == 5
    assert Fraction(a_after.open_obligations_exact["c-remote-2"]) == Fraction(5)

    # Sovereign selective sharing: Elena's private export excludes Marcus<->Priya agreement
    elena_only = node_a.export_records(participant_id="elena")
    assert all("elena" in r.participants for r in elena_only)
    assert all(r.commitment_id == "c-tractor-1" for r in elena_only)

    # Tampered record rejected on Node C during sync
    tampered = list(node_a.export_records())
    tampered[0] = tampered[0].model_copy(update={"quantity_exact": "9999"})
    node_c = SignedCommitmentStore(f"sqlite:///{tmp_path / 'node_c.db'}")
    with pytest.raises(CommitmentIntegrityViolation, match="digest mismatch"):
        node_c.sync_records(tampered)


def test_native_background_daemons_live_monitor_and_cli(tmp_path: Path) -> None:
    reg = PlatformRegistry()
    expected_kinds = {
        "macos_apple_silicon": "launchd",
        "macos_intel": "launchd",
        "linux_cuda": "systemd_user",
        "linux_cpu": "systemd_user",
        "windows_x64": "windows_task",
        "mobile_pwa": "pwa_service_worker",
    }
    for spec in reg.list_platforms():
        manifest = build_background_service_manifest(node_id="coop-node-1", spec=spec)
        assert manifest.service_kind == expected_kinds[spec.platform_id]
        ok, _ = validate_service_manifest(manifest)
        assert ok is True

    # Live background condition monitor drives Ready -> Paused -> Ready automatically
    db_url = f"sqlite:///{tmp_path / 'bg_monitor.db'}"
    machine = NodeOnboardingMachine(database_url=db_url)
    machine.opt_in_and_setup(
        opt_in=OptInContract(
            owner_id="alice",
            node_id="bg-node",
            max_ram_gb=8.0,
            max_disk_gb=10.0,
            only_when_plugged_in=True,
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

    state_flag = {"plugged": False}

    def _probe() -> DeviceConditionSnapshot:
        return DeviceConditionSnapshot(
            is_idle=True,
            is_plugged_in=state_flag["plugged"],
            is_on_wifi=True,
            available_ram_gb=12.0,
        )

    monitor = BackgroundConditionMonitor(
        poll_interval_s=0.05,
        condition_probe=_probe,
        on_tick=machine.evaluate_all_active_nodes,
    )
    monitor.run_once()
    assert machine.get_status("bg-node").state == "Paused"

    state_flag["plugged"] = True
    monitor.run_once()
    assert machine.get_status("bg-node").state == "Ready"

    # FastAPI lifespan starts live monitor + serves /sw.js, /api/monitor, /api/daemon/{node_id}
    web_app = create_node_app(
        database_url=db_url,
        monitor_poll_interval_s=0.05,
        condition_probe=_probe,
    )
    with paired_client(web_app) as client:
        assert client.get("/sw.js").status_code == 200
        mon = client.get("/api/monitor").json()
        assert mon["running"] is True
        assert mon["tick_count"] >= 1
        dmn = client.get("/api/daemon/bg-node").json()
        assert dmn["runs_in_background"] is True

    # CLI smoke tests for daemon-config & direct-demo
    runner = CliRunner()
    env = {"SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_both.db'}", "COLUMNS": "160"}
    plist_out = tmp_path / "org.siri.node.test.plist"
    d_res = runner.invoke(
        app,
        [
            "node",
            "daemon-config",
            "--node-id",
            "test-mac",
            "--platform-id",
            "macos_apple_silicon",
            "--write-path",
            str(plist_out),
        ],
        env=env,
    )
    assert d_res.exit_code == 0, d_res.stdout
    assert plist_out.exists()
    assert "launchd" in d_res.stdout

    c_res = runner.invoke(app, ["exchange", "direct-demo"], env=env)
    assert c_res.exit_code == 0, c_res.stdout
    assert "zero_interest=True" in c_res.stdout
    assert "fingerprints_match=True" in c_res.stdout


pytestmark = pytest.mark.usefixtures("signed_scenario")
