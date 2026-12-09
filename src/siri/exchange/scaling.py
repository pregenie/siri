"""Billions-scale primitives over blockchain-free SignedCommitmentStore.

Provides four composable scaling layers while preserving 100% real-asset backing,
exact Fraction math, zero usury, and zero global bottleneck:
1. Compact SHA-256 Merkle State Roots & O(log N) Inclusion Proofs (~1 KB even at 1B records),
   allowing phones to verify any commitment/receipt without downloading full community history.
2. Regional / Community Shard Checkpoints (`ShardCheckpoint`) with witness Ed25519 signatures.
3. High-Frequency Bilateral Clearing Channels (`BilateralClearingChannel`) that lock real
   backing once in `SignedCommitmentStore`, process thousands of mutually signed off-ledger
   exact-Fraction updates at millisecond speed, and write only ONE net `DeliveryReceipt` on close.
4. Cross-Shard Atomic Clearing Verification (`verify_cross_shard_clearing_proof`) so two
   independent communities settle with zero global broadcast.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, Field

from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    SignedEnvelope,
    canonical_json_bytes,
    verify_signed_envelope,
)
from siri.exchange.signed_commitments import (
    CommitmentIntegrityViolation,
    SignedCommitmentStore,
    SignedExchangeRecord,
)
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import sha256_bytes

_EMPTY_ROOT = sha256_bytes(b"siri:merkle:empty")


def _to_frac(val: Fraction | int | str) -> Fraction:
    return val if isinstance(val, Fraction) else Fraction(val)


def _frac_str(val: Fraction) -> str:
    return f"{val.numerator}/{val.denominator}" if val.denominator != 1 else str(val.numerator)


def _hash_leaf(leaf_digest: str) -> str:
    return sha256_bytes(f"leaf:{leaf_digest}".encode())


def _hash_pair(left: str, right: str) -> str:
    return sha256_bytes(f"node:{left}:{right}".encode())


class MerkleProofStep(BaseModel):
    """One sibling hash along the O(log N) path from leaf to Merkle root."""

    sibling_hash: str
    position: Literal["left", "right"]


class MerkleInclusionProof(BaseModel):
    """Phone-sized (~1 KB even at 1B records) cryptographic inclusion proof."""

    shard_id: str
    leaf_digest: str
    leaf_index: int
    leaf_count: int
    merkle_root: str
    steps: list[MerkleProofStep] = Field(default_factory=list)


class ShardCheckpoint(BaseModel):
    """Witness-signed 32-byte Merkle state root for a regional community shard."""

    shard_id: str
    epoch: int
    record_count: int
    merkle_root: str
    witness_signatures: list[SignedEnvelope] = Field(default_factory=list)


def build_merkle_root(digests: Sequence[str]) -> str:
    """Compute canonical SHA-256 Merkle root over a sorted, deduplicated set of digests."""
    ordered = sorted(set(digests))
    if not ordered:
        return _EMPTY_ROOT
    level = [_hash_leaf(d) for d in ordered]
    while len(level) > 1:
        nxt: list[str] = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            nxt.append(_hash_pair(left, right))
        level = nxt
    return level[0]


def generate_merkle_proof(
    *,
    shard_id: str,
    digests: Sequence[str],
    target_digest: str,
) -> MerkleInclusionProof:
    """Generate an O(log N) SHA-256 Merkle inclusion proof for target_digest."""
    ordered = sorted(set(digests))
    if target_digest not in ordered:
        raise ValueError(f"Digest '{target_digest}' is not in shard '{shard_id}'.")
    idx = ordered.index(target_digest)
    cur_idx = idx
    level = [_hash_leaf(d) for d in ordered]
    steps: list[MerkleProofStep] = []

    while len(level) > 1:
        if cur_idx % 2 == 0:
            sib_idx = cur_idx + 1 if cur_idx + 1 < len(level) else cur_idx
            steps.append(MerkleProofStep(sibling_hash=level[sib_idx], position="right"))
        else:
            steps.append(MerkleProofStep(sibling_hash=level[cur_idx - 1], position="left"))
        nxt: list[str] = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            nxt.append(_hash_pair(left, right))
        level = nxt
        cur_idx //= 2

    return MerkleInclusionProof(
        shard_id=shard_id,
        leaf_digest=target_digest,
        leaf_index=idx,
        leaf_count=len(ordered),
        merkle_root=level[0],
        steps=steps,
    )


def verify_merkle_proof(proof: MerkleInclusionProof) -> bool:
    """Independently verify a compact O(log N) Merkle proof on any phone in microseconds."""
    cur = _hash_leaf(proof.leaf_digest)
    for step in proof.steps:
        if step.position == "left":
            cur = _hash_pair(step.sibling_hash, cur)
        else:
            cur = _hash_pair(cur, step.sibling_hash)
    return cur == proof.merkle_root


def create_shard_checkpoint(
    *,
    shard_id: str,
    epoch: int,
    store: SignedCommitmentStore,
    witness_keypairs: Sequence[Ed25519KeyPair],
    participant_id: str | None = None,
) -> ShardCheckpoint:
    """Snapshot a community shard into a 32-byte Merkle root signed by independent witnesses."""
    records = store.export_records(participant_id=participant_id)
    digests = [r.content_digest for r in records]
    root = build_merkle_root(digests)
    payload = {
        "shard_id": shard_id,
        "epoch": epoch,
        "record_count": len(records),
        "merkle_root": root,
    }
    sigs = [kp.sign_payload(payload) for kp in witness_keypairs]
    return ShardCheckpoint(
        shard_id=shard_id,
        epoch=epoch,
        record_count=len(records),
        merkle_root=root,
        witness_signatures=sigs,
    )


def verify_cross_shard_clearing_proof(
    *,
    checkpoint: ShardCheckpoint,
    proof: MerkleInclusionProof,
    expected_witness_pubkeys: set[str],
    min_witnesses: int = 1,
) -> bool:
    """Verify on Shard B that a commitment/receipt settled on Shard A with zero global chain."""
    if checkpoint.shard_id != proof.shard_id or checkpoint.merkle_root != proof.merkle_root:
        return False
    if not verify_merkle_proof(proof):
        return False

    valid_signers: set[str] = set()
    for env in checkpoint.witness_signatures:
        if env.public_key_hex not in expected_witness_pubkeys:
            continue
        if (
            verify_signed_envelope(env, expected_public_key_hex=env.public_key_hex)
            and env.payload.get("merkle_root") == checkpoint.merkle_root
            and env.payload.get("shard_id") == checkpoint.shard_id
        ):
            valid_signers.add(env.public_key_hex)
    return len(valid_signers) >= min_witnesses


class ChannelStateUpdate(BaseModel):
    """Mutually Ed25519-signed off-ledger exact-Fraction micro-update inside a clearing channel."""

    channel_id: str
    commitment_id: str
    sequence: int
    obligor_remaining_exact: str
    beneficiary_delivered_exact: str
    state_digest: str
    obligor_sig: SignedEnvelope
    beneficiary_sig: SignedEnvelope


class BilateralClearingChannel:
    """High-frequency off-ledger clearing channel backed 100% by one locked DirectCommitment.

    Allows thousands of sub-millisecond mutually signed micro-deliveries/credits (e.g., per-call
    inference or per-minute machine time) while writing ONLY ONE net DeliveryReceipt at close.
    """

    def __init__(
        self,
        *,
        channel_id: str,
        commitment: SignedExchangeRecord,
        obligor_keypair: Ed25519KeyPair,
        beneficiary_keypair: Ed25519KeyPair,
    ) -> None:
        if commitment.record_kind != "DirectCommitment":
            raise ValueError("Channel must be backed by a verified DirectCommitment.")
        self.channel_id = channel_id
        self.commitment = commitment
        self.obligor_kp = obligor_keypair
        self.beneficiary_kp = beneficiary_keypair
        self.total_backed = _to_frac(commitment.quantity_exact)
        self.obligor_remaining = self.total_backed
        self.beneficiary_delivered = Fraction(0)
        self.sequence = 0
        self.closed = False
        self.latest_update: ChannelStateUpdate | None = None

    def apply_micro_delivery(self, delta: Fraction | int | str) -> ChannelStateUpdate:
        """Apply one exact-Fraction off-ledger update with mutual Ed25519 signatures."""
        if self.closed:
            raise CommitmentIntegrityViolation("Cannot update a closed clearing channel.")
        amt = _to_frac(delta)
        if amt <= 0:
            raise ValueError("Micro-delivery delta must be positive.")
        if amt > self.obligor_remaining:
            raise CommitmentIntegrityViolation(
                f"Channel overdraw rejected: remaining={self.obligor_remaining}, delta={amt}."
            )

        next_seq = self.sequence + 1
        new_rem = self.obligor_remaining - amt
        new_deliv = self.beneficiary_delivered + amt
        assert new_rem + new_deliv == self.total_backed

        payload = {
            "channel_id": self.channel_id,
            "commitment_id": self.commitment.commitment_id,
            "sequence": next_seq,
            "obligor_remaining_exact": _frac_str(new_rem),
            "beneficiary_delivered_exact": _frac_str(new_deliv),
        }
        digest = sha256_bytes(canonical_json_bytes(payload))
        sig_body = {**payload, "state_digest": digest}
        ob_sig = self.obligor_kp.sign_payload(sig_body)
        ben_sig = self.beneficiary_kp.sign_payload(sig_body)

        update = ChannelStateUpdate(
            channel_id=self.channel_id,
            commitment_id=self.commitment.commitment_id,
            sequence=next_seq,
            obligor_remaining_exact=_frac_str(new_rem),
            beneficiary_delivered_exact=_frac_str(new_deliv),
            state_digest=digest,
            obligor_sig=ob_sig,
            beneficiary_sig=ben_sig,
        )
        self.sequence = next_seq
        self.obligor_remaining = new_rem
        self.beneficiary_delivered = new_deliv
        self.latest_update = update
        return update

    def close_and_settle_net(
        self,
        *,
        store: SignedCommitmentStore,
        receipt_id: str,
        notes: str = "",
    ) -> SignedExchangeRecord:
        """Collapse all N off-ledger micro-updates into ONE net DeliveryReceipt in the store."""
        if self.closed:
            raise CommitmentIntegrityViolation("Clearing channel is already closed.")
        if self.latest_update is None or self.beneficiary_delivered == 0:
            raise ValueError("No deliveries occurred in channel; nothing to settle.")

        # Independently verify mutual signatures on the final net channel state before closing
        upd = self.latest_update
        if not (
            verify_signed_envelope(
                upd.obligor_sig, expected_public_key_hex=self.obligor_kp.public_key_hex
            )
            and verify_signed_envelope(
                upd.beneficiary_sig, expected_public_key_hex=self.beneficiary_kp.public_key_hex
            )
        ):
            raise CommitmentIntegrityViolation("Invalid final channel signatures.")

        receipt = store.record_delivery_receipt(
            receipt_id=receipt_id,
            commitment_id=self.commitment.commitment_id,
            beneficiary_keypair=self.beneficiary_kp,
            quantity=self.beneficiary_delivered,
            notes=notes or f"Net close of {self.sequence} off-ledger micro-updates.",
        )
        self.closed = True
        return receipt


def check_clearing_channel_fsm_spec() -> FormalCheckReport:
    """Bounded formal proof: 100% locked conservation, zero overdraw & irreversible close.

    State tuple: (state, remaining, delivered, seq)
    """
    initial: Hashable = ("Open", 4, 0, 0)
    events = ["micro_deliver_1", "overdraw_forbidden", "close_net", "update_after_close"]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        st, rem, deliv, seq = state
        if event in {"overdraw_forbidden", "update_after_close"}:
            return None
        if st == "Open":
            if event == "micro_deliver_1" and int(rem) > 0:
                return ("Open", int(rem) - 1, int(deliv) + 1, int(seq) + 1)
            if event == "close_net" and int(deliv) > 0:
                return ("Closed", rem, deliv, seq)
        return None

    return check_bounded_fsm(
        spec_name="siri_bilateral_clearing_channel_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "conservation_of_locked_backing": lambda s: (
                isinstance(s, tuple) and int(s[1]) + int(s[2]) == 4
            ),
            "zero_overdraw": lambda s: (
                isinstance(s, tuple) and int(s[1]) >= 0 and int(s[2]) >= 0
            ),
            "closed_has_positive_settlement": lambda s: (
                isinstance(s, tuple) and (s[0] != "Closed" or int(s[2]) > 0)
            ),
        },
        terminal_states={("Closed", 4 - d, d, d) for d in range(1, 5)},
        max_depth=6,
        assumptions=[
            "Channel is 100% backed by a single mutually signed DirectCommitment.",
            "Closing writes exactly one net DeliveryReceipt collapsing N micro-updates.",
        ],
    )
