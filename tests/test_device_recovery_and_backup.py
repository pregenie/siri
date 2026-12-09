"""Tests for non-custodial device backup, dual-gate witness recovery & lost-key revocation."""

from __future__ import annotations

from pathlib import Path

import pytest

from siri.crypto_gate.primitives import DualGateCoexistenceViolation, Ed25519KeyPair
from siri.node.recovery import (
    DeviceRecoveryMachine,
    RecoveryAuthenticationError,
    check_device_recovery_fsm_spec,
    export_encrypted_recovery_kit,
    recover_identity_from_witnesses,
    restore_from_recovery_kit,
    split_identity_across_witnesses,
)
from siri.node.schema import OptInContract, PlatformProbe
from siri.node.state_machine import NodeOnboardingMachine
from siri.storage.database import create_session_factory
from siri.storage.models import NodeInstanceRecord


def test_device_recovery_fsm_formal_proof() -> None:
    formal = check_device_recovery_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True


def test_encrypted_recovery_kit_roundtrip_and_tamper_rejection() -> None:
    orig = Ed25519KeyPair(key_id="philip-macbook")
    kit = export_encrypted_recovery_kit(
        keypair=orig,
        node_id="philip-macbook",
        owner_id="philip",
        passphrase="correct-horse-sovereign-seed",
    )
    restored = restore_from_recovery_kit(kit=kit, passphrase="correct-horse-sovereign-seed")
    assert restored.public_key_hex == orig.public_key_hex

    # Wrong passphrase mechanically rejected
    with pytest.raises(RecoveryAuthenticationError):
        restore_from_recovery_kit(kit=kit, passphrase="wrong-passphrase-123")

    # Tampered ciphertext mechanically rejected
    tampered = kit.model_copy(update={"ciphertext_b64": "AAAA" + kit.ciphertext_b64[4:]})
    with pytest.raises(RecoveryAuthenticationError):
        restore_from_recovery_kit(kit=tampered, passphrase="correct-horse-sovereign-seed")


def test_dual_gate_witness_recovery_and_lost_device_key_rotation(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'recovery.db'}"
    onboarding = NodeOnboardingMachine(database_url=db_url)
    onboarding.opt_in_and_setup(
        opt_in=OptInContract(
            owner_id="alice",
            node_id="alice-laptop",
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

    # Bind a known original Ed25519 identity to the node and split across Truth + Trust witnesses
    orig_kp = Ed25519KeyPair(key_id="alice-laptop")
    with create_session_factory(db_url)() as session:
        rec = session.get(NodeInstanceRecord, "alice-laptop")
        assert rec is not None
        rec.public_key_hex = orig_kp.public_key_hex
        session.commit()

    bundles = split_identity_across_witnesses(
        keypair=orig_kp,
        threshold=3,
        truth_origins=["truth-ver-1", "truth-ver-2", "truth-ver-3"],
        trust_origins=["trust-wit-1", "trust-wit-2", "trust-wit-3"],
    )
    truth_only = [b for b in bundles if b.gate == "truth"]
    trust_only = [b for b in bundles if b.gate == "trust"]

    # Truth-only or Trust-only witnesses CANNOT reconstruct the device seed!
    with pytest.raises(DualGateCoexistenceViolation):
        recover_identity_from_witnesses(key_id="alice-laptop", bundles=truth_only, threshold=3)
    with pytest.raises(DualGateCoexistenceViolation):
        recover_identity_from_witnesses(key_id="alice-laptop", bundles=trust_only, threshold=3)

    # Independent Truth + Trust witnesses reconstruct the exact original Ed25519 key!
    recovered = recover_identity_from_witnesses(
        key_id="alice-laptop",
        bundles=[truth_only[0], truth_only[1], trust_only[0]],
        threshold=3,
    )
    assert recovered.public_key_hex == orig_kp.public_key_hex

    # Activate replacement device key & permanently revoke the lost/dead device key!
    new_kp = Ed25519KeyPair(key_id="alice-new-laptop")
    rm = DeviceRecoveryMachine(db_url)
    receipt = rm.replace_lost_device_key(
        node_id="alice-laptop",
        recovered_original_keypair=recovered,
        new_device_keypair=new_kp,
        recovery_method="dual_gate_shamir_truth_trust_witnesses",
    )
    assert receipt.replacement_verified is True
    assert receipt.revoked_old_pubkey_hex == orig_kp.public_key_hex
    assert receipt.active_new_pubkey_hex == new_kp.public_key_hex
    assert rm.is_pubkey_revoked(orig_kp.public_key_hex) is True
    assert onboarding.get_status("alice-laptop").public_key_hex == new_kp.public_key_hex
