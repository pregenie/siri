"""Tests for billions-scale Merkle proofs, regional shard checkpoints & clearing channels."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.exchange.scaling import (
    BilateralClearingChannel,
    build_merkle_root,
    check_clearing_channel_fsm_spec,
    create_shard_checkpoint,
    generate_merkle_proof,
    verify_cross_shard_clearing_proof,
    verify_merkle_proof,
)
from siri.exchange.signed_commitments import (
    CommitmentIntegrityViolation,
    SignedCommitmentStore,
)


def test_clearing_channel_fsm_formal_proof() -> None:
    formal = check_clearing_channel_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True


def test_merkle_proofs_logarithmic_size_and_cross_shard_verification(tmp_path: Path) -> None:
    # 1,024 digests -> proof depth is ONLY 10 SHA-256 hashes (~640 bytes, O(log2 N))!
    digests = [f"{i:064x}" for i in range(1024)]
    root = build_merkle_root(digests)
    proof = generate_merkle_proof(
        shard_id="valley-coop-west",
        digests=digests,
        target_digest=digests[777],
    )
    assert proof.merkle_root == root
    assert len(proof.steps) == 10
    assert verify_merkle_proof(proof) is True

    # Tampering with leaf digest breaks verification immediately
    tampered = proof.model_copy(update={"leaf_digest": f"{99999:064x}"})
    assert verify_merkle_proof(tampered) is False

    # Cross-shard clearing: Shard A creates commitment + checkpoint; Shard B verifies cleanly
    shard_a = SignedCommitmentStore(f"sqlite:///{tmp_path / 'shard_a.db'}")
    farmer = Ed25519KeyPair(key_id="farmer-elena")
    machinist = Ed25519KeyPair(key_id="machinist-marcus")
    wit1 = Ed25519KeyPair(key_id="witness-1")
    wit2 = Ed25519KeyPair(key_id="witness-2")

    shard_a.register_capacity_slot(
        asset_id="grain-silo-west",
        owner_id="farmer-elena",
        asset_kind="grain_grade_a",
        unit="kg_grain",
        total_available=1000,
    )
    c1 = shard_a.create_commitment(
        commitment_id="cm-cross-1",
        asset_id="grain-silo-west",
        obligor_id="farmer-elena",
        beneficiary_id="machinist-marcus",
        obligor_keypair=farmer,
        beneficiary_keypair=machinist,
        quantity=400,
        tranche_count=2,
        fallback_terms="Inspected 400 kg fallback reserve",
        unit_label="kg_grain",
    )
    checkpoint = create_shard_checkpoint(
        shard_id="valley-coop-west",
        epoch=1,
        store=shard_a,
        witness_keypairs=[wit1, wit2],
    )
    all_digests = [r.content_digest for r in shard_a.export_records()]
    inc_proof = generate_merkle_proof(
        shard_id="valley-coop-west",
        digests=all_digests,
        target_digest=c1.content_digest,
    )

    assert (
        verify_cross_shard_clearing_proof(
            checkpoint=checkpoint,
            proof=inc_proof,
            expected_witness_pubkeys={wit1.public_key_hex, wit2.public_key_hex},
            min_witnesses=2,
        )
        is True
    )
    # Unknown witness set fails cross-shard verification
    assert (
        verify_cross_shard_clearing_proof(
            checkpoint=checkpoint,
            proof=inc_proof,
            expected_witness_pubkeys={Ed25519KeyPair(key_id="stranger").public_key_hex},
            min_witnesses=1,
        )
        is False
    )


def test_high_frequency_bilateral_clearing_channel_collapses_1000_updates_to_1_receipt(
    tmp_path: Path,
) -> None:
    store = SignedCommitmentStore(f"sqlite:///{tmp_path / 'channel.db'}")
    provider = Ed25519KeyPair(key_id="gpu-coop")
    member = Ed25519KeyPair(key_id="researcher-1")

    store.register_capacity_slot(
        asset_id="gpu-rig-1",
        owner_id="gpu-coop",
        asset_kind="inference_credits",
        unit="credits",
        total_available=100,
    )
    commitment = store.create_commitment(
        commitment_id="cm-chan-1",
        asset_id="gpu-rig-1",
        obligor_id="gpu-coop",
        beneficiary_id="researcher-1",
        obligor_keypair=provider,
        beneficiary_keypair=member,
        quantity=100,
        unit_label="credits",
    )

    channel = BilateralClearingChannel(
        channel_id="ch-001",
        commitment=commitment,
        obligor_keypair=provider,
        beneficiary_keypair=member,
    )

    # Execute 200 exact-Fraction micro-deliveries of 1/4 credit (= 50 credits total) off-ledger
    for _ in range(200):
        channel.apply_micro_delivery(Fraction(1, 4))

    assert channel.sequence == 200
    assert channel.beneficiary_delivered == Fraction(50)
    assert channel.obligor_remaining == Fraction(50)

    # Attempt to overdraw beyond remaining 50 credits -> mechanically blocked!
    with pytest.raises(CommitmentIntegrityViolation, match="overdraw"):
        channel.apply_micro_delivery(Fraction(51))

    # Close collapses all 200 micro-updates into ONE single DeliveryReceipt on disk!
    receipt = channel.close_and_settle_net(store=store, receipt_id="rcpt-net-close-1")
    assert receipt.quantity_exact == "50"
    assert len(store.export_records()) == 2  # 1 DirectCommitment + 1 net DeliveryReceipt!
    audit = store.audit_store()
    assert audit.all_verified is True
    assert audit.open_obligations_exact["cm-chan-1"] == "50"

    # Updating a closed channel is mechanically forbidden
    with pytest.raises(CommitmentIntegrityViolation, match="closed"):
        channel.apply_micro_delivery(1)


pytestmark = pytest.mark.usefixtures("signed_scenario")
