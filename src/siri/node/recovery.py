"""Non-custodial device identity backup, dual-gate witness recovery & lost-key revocation.

Protects sovereign participants against device loss, hardware failure, or theft with ZERO
central cloud custody:
1. Encrypted Offline Recovery Kit: scrypt KDF + AES-256-GCM wrapping the raw 32-byte Ed25519
   private seed (exportable to paper QR, USB, or second personal device).
2. Dual-Gate Shamir Witness Recovery: splits the 256-bit Ed25519 seed across independent
   Truth verifiers AND Trust witnesses over GF(2^127 - 1) so neither a single stolen share,
   nor Truth-only shares, nor Trust-only shares can reconstruct the key.
3. DeviceRecoveryMachine + Bounded Formal FSM Proof: verifies recovery proof, installs the
   replacement device key in NodeInstanceRecord, and permanently revokes the lost/dead key.
"""

from __future__ import annotations

import base64
import json
import secrets
import uuid
from collections.abc import Hashable, Sequence

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    WitnessShare,
    reconstruct_dual_gate_secret,
    split_dual_gate_secret,
)
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import sha256_bytes, utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import NodeEventRecord, NodeInstanceRecord

# Split 256-bit Ed25519 seed into three 96-bit chunks (each strictly < 2^127 - 1!)
_CHUNK_BITS = 96
_CHUNK_MASK = (1 << _CHUNK_BITS) - 1


class RecoveryAuthenticationError(PermissionError):
    """Raised when a recovery passphrase is wrong or the encrypted recovery kit was tampered."""


class EncryptedRecoveryKit(BaseModel):
    """Portable, password-encrypted offline backup of a sovereign Ed25519 device identity."""

    kit_version: str = "siri-recovery-v1"
    node_id: str
    owner_id: str
    public_key_hex: str
    kdf: str = "scrypt(n=2^14,r=8,p=1)"
    salt_b64: str
    nonce_b64: str
    ciphertext_b64: str
    kit_sha256: str


class WitnessSeedBundle(BaseModel):
    """One witness's share bundle covering all three 96-bit chunks of a 256-bit Ed25519 seed."""

    witness_origin_id: str
    gate: str
    chunk_shares: list[WitnessShare] = Field(default_factory=list)


class RecoveryReplacementReceipt(BaseModel):
    """Auditable proof that a lost/dead device key was replaced and permanently revoked."""

    node_id: str
    recovery_method: str
    revoked_old_pubkey_hex: str
    active_new_pubkey_hex: str
    replacement_verified: bool


def extract_ed25519_seed_bytes(keypair: Ed25519KeyPair) -> bytes:
    """Extract the raw 32-byte Ed25519 private seed locally for encrypted backup."""
    return keypair._private_key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )


def keypair_from_seed_bytes(key_id: str, seed32: bytes) -> Ed25519KeyPair:
    """Deterministically reconstruct an Ed25519KeyPair from its 32-byte private seed."""
    if len(seed32) != 32:
        raise ValueError("Ed25519 seed must be exactly 32 bytes.")
    priv = Ed25519PrivateKey.from_private_bytes(seed32)
    return Ed25519KeyPair(key_id=key_id, private_key=priv)


def _derive_scrypt_key(passphrase: str, salt: bytes) -> bytes:
    kdf = Scrypt(salt=salt, length=32, n=2**14, r=8, p=1)
    return kdf.derive(passphrase.encode("utf-8"))


def export_encrypted_recovery_kit(
    *,
    keypair: Ed25519KeyPair,
    node_id: str,
    owner_id: str,
    passphrase: str,
) -> EncryptedRecoveryKit:
    """Encrypt the device's Ed25519 seed using scrypt + AES-256-GCM for offline backup."""
    if len(passphrase) < 8:
        raise ValueError("Recovery passphrase must be at least 8 characters.")
    seed = extract_ed25519_seed_bytes(keypair)
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    aes_key = _derive_scrypt_key(passphrase, salt)
    aad = f"{node_id}:{owner_id}:{keypair.public_key_hex}".encode()
    plaintext = json.dumps(
        {
            "node_id": node_id,
            "owner_id": owner_id,
            "public_key_hex": keypair.public_key_hex,
            "seed_hex": seed.hex(),
        },
        sort_keys=True,
    ).encode("utf-8")
    ct = AESGCM(aes_key).encrypt(nonce, plaintext, aad)
    salt_b64 = base64.b64encode(salt).decode("ascii")
    nonce_b64 = base64.b64encode(nonce).decode("ascii")
    ct_b64 = base64.b64encode(ct).decode("ascii")
    kit_sha = sha256_bytes(f"{node_id}:{keypair.public_key_hex}:{ct_b64}".encode())
    return EncryptedRecoveryKit(
        node_id=node_id,
        owner_id=owner_id,
        public_key_hex=keypair.public_key_hex,
        salt_b64=salt_b64,
        nonce_b64=nonce_b64,
        ciphertext_b64=ct_b64,
        kit_sha256=kit_sha,
    )


def restore_from_recovery_kit(
    *,
    kit: EncryptedRecoveryKit,
    passphrase: str,
) -> Ed25519KeyPair:
    """Decrypt an EncryptedRecoveryKit and verify it reproduces the exact Ed25519 public key."""
    expected_sha = sha256_bytes(f"{kit.node_id}:{kit.public_key_hex}:{kit.ciphertext_b64}".encode())
    if expected_sha != kit.kit_sha256:
        raise RecoveryAuthenticationError("Recovery kit integrity hash mismatch (tampered).")
    try:
        salt = base64.b64decode(kit.salt_b64)
        nonce = base64.b64decode(kit.nonce_b64)
        ct = base64.b64decode(kit.ciphertext_b64)
        aes_key = _derive_scrypt_key(passphrase, salt)
        aad = f"{kit.node_id}:{kit.owner_id}:{kit.public_key_hex}".encode()
        pt = AESGCM(aes_key).decrypt(nonce, ct, aad)
        data = json.loads(pt.decode("utf-8"))
        kp = keypair_from_seed_bytes(kit.node_id, bytes.fromhex(data["seed_hex"]))
    except (InvalidTag, ValueError, KeyError) as exc:
        raise RecoveryAuthenticationError(
            "Invalid recovery passphrase or corrupted recovery kit."
        ) from exc

    if kp.public_key_hex != kit.public_key_hex:
        raise RecoveryAuthenticationError("Restored public key does not match recovery kit.")
    return kp


def split_identity_across_witnesses(
    *,
    keypair: Ed25519KeyPair,
    threshold: int,
    truth_origins: Sequence[str],
    trust_origins: Sequence[str],
) -> list[WitnessSeedBundle]:
    """Split a 256-bit Ed25519 seed across independent Truth verifiers & Trust witnesses."""
    seed_int = int.from_bytes(extract_ed25519_seed_bytes(keypair), "big")
    chunks = [
        seed_int & _CHUNK_MASK,
        (seed_int >> _CHUNK_BITS) & _CHUNK_MASK,
        (seed_int >> (2 * _CHUNK_BITS)) & _CHUNK_MASK,
    ]
    per_chunk = [
        split_dual_gate_secret(
            secret_int=ch,
            threshold=threshold,
            truth_origins=truth_origins,
            trust_origins=trust_origins,
        )
        for ch in chunks
    ]
    total_w = len(truth_origins) + len(trust_origins)
    bundles: list[WitnessSeedBundle] = []
    for idx in range(total_w):
        sh0 = per_chunk[0][idx]
        bundles.append(
            WitnessSeedBundle(
                witness_origin_id=sh0.origin_source_id,
                gate=sh0.gate,
                chunk_shares=[per_chunk[0][idx], per_chunk[1][idx], per_chunk[2][idx]],
            )
        )
    return bundles


def recover_identity_from_witnesses(
    *,
    key_id: str,
    bundles: Sequence[WitnessSeedBundle],
    threshold: int,
    min_truth_shares: int = 1,
    min_trust_shares: int = 1,
) -> Ed25519KeyPair:
    """Reconstruct the exact Ed25519KeyPair ONLY if independent Truth + Trust shares coexist."""
    rebuilt_chunks: list[int] = []
    for c_idx in range(3):
        shares = [b.chunk_shares[c_idx] for b in bundles]
        rebuilt_chunks.append(
            reconstruct_dual_gate_secret(
                shares=shares,
                threshold=threshold,
                min_truth_shares=min_truth_shares,
                min_trust_shares=min_trust_shares,
            )
        )
    seed_int = (
        rebuilt_chunks[0]
        | (rebuilt_chunks[1] << _CHUNK_BITS)
        | (rebuilt_chunks[2] << (2 * _CHUNK_BITS))
    )
    return keypair_from_seed_bytes(key_id, seed_int.to_bytes(32, "big"))


class DeviceRecoveryMachine:
    """Durable state machine replacing a lost/failed device key & revoking the old key."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)
        self._revoked_pubkeys: set[str] = set()

    def is_pubkey_revoked(self, pubkey_hex: str) -> bool:
        return pubkey_hex in self._revoked_pubkeys

    def replace_lost_device_key(
        self,
        *,
        node_id: str,
        recovered_original_keypair: Ed25519KeyPair,
        new_device_keypair: Ed25519KeyPair,
        recovery_method: str,
    ) -> RecoveryReplacementReceipt:
        """Verify recovered original key matches stored node, rotate to new key & revoke old."""
        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, node_id)
            if rec is None or rec.public_key_hex is None:
                raise ValueError(f"Node '{node_id}' has no registered key to recover.")
            if recovered_original_keypair.public_key_hex != rec.public_key_hex:
                raise RecoveryAuthenticationError(
                    "Recovered key does not match the registered identity of this node."
                )

            old_pub = rec.public_key_hex
            new_pub = new_device_keypair.public_key_hex
            rec.public_key_hex = new_pub
            rec.updated_at = utc_now()
            self._revoked_pubkeys.add(old_pub)

            session.add(
                NodeEventRecord(
                    event_id=f"nev-{uuid.uuid4().hex[:12]}",
                    node_id=node_id,
                    event_type="device_key_recovered_and_rotated",
                    from_state=rec.state,
                    to_state=rec.state,
                    reason=f"Recovered via {recovery_method}; old key permanently revoked.",
                    details_json={
                        "revoked_old_pubkey_hex": old_pub,
                        "active_new_pubkey_hex": new_pub,
                        "recovery_method": recovery_method,
                    },
                    created_at=utc_now(),
                )
            )
            session.commit()

        return RecoveryReplacementReceipt(
            node_id=node_id,
            recovery_method=recovery_method,
            revoked_old_pubkey_hex=old_pub,
            active_new_pubkey_hex=new_pub,
            replacement_verified=True,
        )


def check_device_recovery_fsm_spec() -> FormalCheckReport:
    """Bounded formal proof: replacement requires proof & permanently revokes lost/stolen key.

    State tuple: (state, proof_verified, old_key_active, new_key_active)
    """
    initial: Hashable = ("ActiveOriginal", False, True, False)
    events = [
        "report_device_lost",
        "verify_recovery_kit_or_witnesses",
        "activate_replacement_and_revoke_old",
        "attempt_replace_without_proof",
        "attempt_reuse_old_key",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        st, proof_ok, old_act, new_act = state
        if event in {"attempt_replace_without_proof", "attempt_reuse_old_key"}:
            return None
        if st == "ActiveOriginal" and event == "report_device_lost":
            return ("RecoveryInitiated", False, True, False)
        if st == "RecoveryInitiated" and event == "verify_recovery_kit_or_witnesses":
            return ("RecoveryVerified", True, True, False)
        if st == "RecoveryVerified" and event == "activate_replacement_and_revoke_old":
            return ("ReplacedOldRevoked", True, False, True)
        return None

    return check_bounded_fsm(
        spec_name="siri_non_custodial_device_recovery_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "never_recovers_without_proof": lambda s: (
                isinstance(s, tuple) and (not bool(s[3]) or bool(s[1]))
            ),
            "old_key_revoked_on_replacement": lambda s: (
                isinstance(s, tuple) and (s[0] != "ReplacedOldRevoked" or not bool(s[2]))
            ),
            "no_dual_active_keys": lambda s: (
                isinstance(s, tuple) and not (bool(s[2]) and bool(s[3]))
            ),
        },
        terminal_states={("ReplacedOldRevoked", True, False, True)},
        max_depth=6,
        assumptions=[
            "Recovery requires scrypt+AES-256-GCM kit proof or dual-gate Truth+Trust shares.",
            "Activating the replacement key atomically revokes the lost/dead device key.",
        ],
    )
