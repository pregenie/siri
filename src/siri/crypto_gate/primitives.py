"""Audited cryptographic primitives (FIXED — never mutated by AI self-evolution).

Provides:
- Ed25519 key generation, canonical SHA-256 envelope signing, and signature verification
  via the audited `cryptography` library.
- Exact finite-field Shamir Secret Sharing over prime P = 2^127 - 1 with mandatory
  dual-gate (Truth + Trust) origin-independent threshold reconstruction.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Sequence
from typing import Any, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from pydantic import BaseModel

from siri.crypto_gate.post_quantum import (
    MerkleWOTSKeyPair,
    MultiHashCommitment,
    PostQuantumSignature,
    compute_multihash_bytes,
    verify_multihash_bytes,
    verify_pq_signature,
)
from siri.provenance import sha256_bytes

# 127-bit Mersenne prime for exact Shamir Secret Sharing over GF(P)
_SHAMIR_PRIME = (1 << 127) - 1


class DualGateCoexistenceViolation(PermissionError):
    """Raised when threshold key release lacks independent Truth AND Trust witness shares."""


class SignedEnvelope(BaseModel):
    """Content-addressed, multi-hash, hybrid Ed25519 + post-quantum signed canonical envelope."""

    signer_id: str
    public_key_hex: str
    payload: dict[str, Any]
    payload_sha256: str
    signature_hex: str
    multihash: MultiHashCommitment | None = None
    pq_signature: PostQuantumSignature | None = None


def canonical_json_bytes(payload: dict[str, Any]) -> bytes:
    """Deterministic UTF-8 canonical JSON serialization for hashing and signing."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


class Ed25519KeyPair:
    """Local device signing identity supporting Ed25519 + optional hybrid Merkle-WOTS+ PQ key."""

    def __init__(
        self,
        key_id: str,
        private_key: Ed25519PrivateKey | None = None,
        *,
        pq_keypair: MerkleWOTSKeyPair | None = None,
        enable_pq: bool = False,
    ) -> None:
        self.key_id = key_id
        self._private_key = private_key or Ed25519PrivateKey.generate()
        self._public_key = self._private_key.public_key()
        self._pq_keypair: MerkleWOTSKeyPair | None = (
            pq_keypair
            if pq_keypair is not None
            else (MerkleWOTSKeyPair() if enable_pq else None)
        )

    @property
    def public_key_hex(self) -> str:
        raw = self._public_key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return raw.hex()

    @property
    def pq_root_hex(self) -> str | None:
        return self._pq_keypair.root_hex if self._pq_keypair is not None else None

    def sign_payload(self, payload: dict[str, Any]) -> SignedEnvelope:
        """Sign canonical JSON with 3-family multi-hash, Ed25519, and optional PQ WOTS+."""
        raw = canonical_json_bytes(payload)
        mh = compute_multihash_bytes(raw)
        sig = self._private_key.sign(raw)
        pq_sig: PostQuantumSignature | None = None
        if self._pq_keypair is not None:
            pq_sig = self._pq_keypair.sign_digest(mh.combined_digest_bytes())
        return SignedEnvelope(
            signer_id=self.key_id,
            public_key_hex=self.public_key_hex,
            payload=payload,
            payload_sha256=mh.sha256,
            signature_hex=sig.hex(),
            multihash=mh,
            pq_signature=pq_sig,
        )


def verify_signed_envelope(
    envelope: SignedEnvelope,
    expected_public_key_hex: str | None = None,
    *,
    require_multihash: bool = False,
    require_hybrid_pq: bool = False,
    expected_pq_root_hex: str | None = None,
) -> bool:
    """Verify Ed25519, 3-family multi-hash, and optional hybrid PQ signature integrity."""
    if expected_public_key_hex is not None and envelope.public_key_hex != expected_public_key_hex:
        return False
    raw = canonical_json_bytes(envelope.payload)
    if sha256_bytes(raw) != envelope.payload_sha256:
        return False

    if envelope.multihash is not None:
        if not verify_multihash_bytes(raw, envelope.multihash):
            return False
        if envelope.multihash.sha256 != envelope.payload_sha256:
            return False
    elif require_multihash:
        return False

    try:
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(envelope.public_key_hex))
        pub.verify(bytes.fromhex(envelope.signature_hex), raw)
    except (ValueError, InvalidSignature):
        return False

    if envelope.pq_signature is not None:
        mh = envelope.multihash or compute_multihash_bytes(raw)
        if expected_pq_root_hex and envelope.pq_signature.pq_root_hex != expected_pq_root_hex:
            return False
        if not verify_pq_signature(mh.combined_digest_bytes(), envelope.pq_signature):
            return False
    elif require_hybrid_pq:
        return False

    return True


class WitnessShare(BaseModel):
    """Single Shamir secret share attributed to an independent Truth or Trust witness origin."""

    share_id: str
    gate: Literal["truth", "trust"]
    origin_source_id: str
    x: int
    y_hex: str


def _eval_poly(coeffs: Sequence[int], x: int, prime: int) -> int:
    acc = 0
    for coef in reversed(coeffs):
        acc = (acc * x + coef) % prime
    return acc


def split_dual_gate_secret(
    *,
    secret_int: int,
    threshold: int,
    truth_origins: Sequence[str],
    trust_origins: Sequence[str],
) -> list[WitnessShare]:
    """Split a capability secret across independent Truth verifiers and Trust witnesses."""
    if not (0 <= secret_int < _SHAMIR_PRIME):
        raise ValueError("secret_int must lie in [0, 2^127 - 1).")
    total_shares = len(truth_origins) + len(trust_origins)
    if threshold < 2 or threshold > total_shares:
        raise ValueError("threshold must be at least 2 and <= total witnesses.")
    if not truth_origins or not trust_origins:
        raise DualGateCoexistenceViolation(
            "Both Truth verifiers and Trust witnesses are required to split a dual-gate secret."
        )

    coeffs = [secret_int] + [secrets.randbelow(_SHAMIR_PRIME) for _ in range(threshold - 1)]
    shares: list[WitnessShare] = []
    idx = 1
    for origin in truth_origins:
        y = _eval_poly(coeffs, idx, _SHAMIR_PRIME)
        shares.append(
            WitnessShare(
                share_id=f"truth-share-{idx}",
                gate="truth",
                origin_source_id=origin,
                x=idx,
                y_hex=hex(y),
            )
        )
        idx += 1
    for origin in trust_origins:
        y = _eval_poly(coeffs, idx, _SHAMIR_PRIME)
        shares.append(
            WitnessShare(
                share_id=f"trust-share-{idx}",
                gate="trust",
                origin_source_id=origin,
                x=idx,
                y_hex=hex(y),
            )
        )
        idx += 1
    return shares


def reconstruct_dual_gate_secret(
    *,
    shares: Sequence[WitnessShare],
    threshold: int,
    min_truth_shares: int = 1,
    min_trust_shares: int = 1,
) -> int:
    """Reconstruct capability secret ONLY if independent Truth AND Trust shares coexist."""
    # Deduplicate by origin_source_id so copied shares from one compromised origin count once
    unique_by_origin: dict[str, WitnessShare] = {}
    for sh in shares:
        if sh.origin_source_id not in unique_by_origin:
            unique_by_origin[sh.origin_source_id] = sh

    deduped = list(unique_by_origin.values())
    truth_cnt = sum(1 for s in deduped if s.gate == "truth")
    trust_cnt = sum(1 for s in deduped if s.gate == "trust")

    if truth_cnt < min_truth_shares or trust_cnt < min_trust_shares:
        raise DualGateCoexistenceViolation(
            f"Dual-gate key release denied: need >= {min_truth_shares} independent Truth and "
            f">= {min_trust_shares} independent Trust shares (got truth={truth_cnt}, "
            f"trust={trust_cnt})."
        )
    if len(deduped) < threshold:
        raise DualGateCoexistenceViolation(
            f"Insufficient independent shares ({len(deduped)} < threshold {threshold})."
        )

    chosen = deduped[:threshold]
    # Exact Lagrange interpolation at x = 0 over GF(_SHAMIR_PRIME)
    secret = 0
    for i, si in enumerate(chosen):
        xi = si.x
        yi = int(si.y_hex, 16)
        num = 1
        den = 1
        for j, sj in enumerate(chosen):
            if i == j:
                continue
            xj = sj.x
            num = (num * (-xj)) % _SHAMIR_PRIME
            den = (den * (xi - xj)) % _SHAMIR_PRIME
        lagrange = (num * pow(den, -1, _SHAMIR_PRIME)) % _SHAMIR_PRIME
        secret = (secret + yi * lagrange) % _SHAMIR_PRIME
    return secret
