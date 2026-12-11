"""Multi-hash agility (3 independent families) & pure-Python post-quantum Merkle-WOTS+ signatures.

Design goals:
- Zero external C/Rust PQ dependencies (runs identically across phones, macOS, Linux, Windows).
- Multi-hash agility across three mathematically independent families:
  1. SHA-256 (Merkle-Damgard)
  2. SHA3-256 (Keccak sponge)
  3. BLAKE2b-256 (ChaCha-derived ARX)
- Hash-based post-quantum signatures (Winternitz OTS+ with w=16 + Merkle authentication tree)
  relying ONLY on hash preimage resistance (no elliptic-curve, factoring, or lattice assumptions).
- Fast (~1-3 ms sign/verify) and compact (~2.4 KB), paired with Ed25519 as a hybrid signature so
  an attacker must simultaneously break BOTH classical and post-quantum foundations.
"""

from __future__ import annotations

import hashlib
import secrets
from pathlib import Path

from pydantic import BaseModel

MULTIHASH_SUITE_VERSION = "siri-multihash-v1"
PQ_SIGNATURE_SUITE = "siri-merkle-wots-w16-sha3-blake2b-v1"

# Winternitz parameters (w = 16 -> 4-bit digits, 64 message chains + 3 checksum chains = 67)
_W = 16
_LOG_W = 4
_LEN1 = 64
_LEN2 = 3
_TOTAL_CHAINS = _LEN1 + _LEN2
_DEFAULT_TREE_HEIGHT = 5  # 32 one-time leaves per tree before automatic rollover


class MultiHashCommitment(BaseModel):
    """Simultaneous digest across three independent cryptographic hash families."""

    suite: str = MULTIHASH_SUITE_VERSION
    sha256: str
    sha3_256: str
    blake2b_256: str

    def combined_digest_bytes(self) -> bytes:
        """Bind all three hash families together into one 32-byte domain-separated digest."""
        return hashlib.sha3_256(
            f"{self.suite}|{self.sha256}|{self.sha3_256}|{self.blake2b_256}".encode("ascii")
        ).digest()


def compute_multihash_bytes(data: bytes) -> MultiHashCommitment:
    """Compute SHA-256, SHA3-256, and BLAKE2b-256 simultaneously over raw bytes."""
    return MultiHashCommitment(
        sha256=hashlib.sha256(data).hexdigest(),
        sha3_256=hashlib.sha3_256(data).hexdigest(),
        blake2b_256=hashlib.blake2b(data, digest_size=32).hexdigest(),
    )


def compute_multihash_file(path: Path) -> MultiHashCommitment:
    """Stream a file once and compute SHA-256, SHA3-256, and BLAKE2b-256 simultaneously."""
    h_sha2 = hashlib.sha256()
    h_sha3 = hashlib.sha3_256()
    h_blake = hashlib.blake2b(digest_size=32)
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h_sha2.update(chunk)
            h_sha3.update(chunk)
            h_blake.update(chunk)
    return MultiHashCommitment(
        sha256=h_sha2.hexdigest(),
        sha3_256=h_sha3.hexdigest(),
        blake2b_256=h_blake.hexdigest(),
    )


def verify_multihash_bytes(data: bytes, commitment: MultiHashCommitment) -> bool:
    """Verify ALL three hash families match simultaneously (breaking 1 family cannot forge)."""
    actual = compute_multihash_bytes(data)
    return (
        actual.sha256 == commitment.sha256
        and actual.sha3_256 == commitment.sha3_256
        and actual.blake2b_256 == commitment.blake2b_256
    )


def _pq_prf(seed: bytes, domain: str, index_a: int, index_b: int = 0) -> bytes:
    """Dual-hash PRF mixing SHA3-256 and BLAKE2b-256 for domain-separated key/chain steps."""
    tag = f"{domain}:{index_a}:{index_b}".encode("ascii")
    left = hashlib.sha3_256(seed + tag).digest()
    right = hashlib.blake2b(seed + tag, digest_size=32).digest()
    return hashlib.sha3_256(left + right).digest()


def _chain(value: bytes, start_step: int, steps: int, pub_seed: bytes, chain_idx: int) -> bytes:
    cur = value
    for step in range(start_step, start_step + steps):
        cur = hashlib.sha3_256(
            b"wots-step:" + pub_seed + chain_idx.to_bytes(2, "big") + step.to_bytes(1, "big") + cur
        ).digest()
    return cur


def _digest_to_wots_digits(digest32: bytes) -> list[int]:
    """Encode 32-byte digest into 64 base-16 nibbles + 3 base-16 Winternitz checksum nibbles."""
    digits: list[int] = []
    for byte in digest32:
        digits.append((byte >> 4) & 0x0F)
        digits.append(byte & 0x0F)
    checksum = sum((_W - 1) - d for d in digits)
    cs_digits = [
        (checksum >> 8) & 0x0F,
        (checksum >> 4) & 0x0F,
        checksum & 0x0F,
    ]
    return digits + cs_digits


def _hash_node(left: bytes, right: bytes, pub_seed: bytes) -> bytes:
    return hashlib.blake2b(b"merkle-node:" + pub_seed + left + right, digest_size=32).digest()


def _wots_leaf_public_hash(
    sk_seed: bytes, pub_seed: bytes, leaf_index: int
) -> tuple[list[bytes], bytes]:
    """Derive WOTS+ private chains and compressed 32-byte leaf public hash."""
    sk_chains: list[bytes] = []
    pk_parts: list[bytes] = []
    for chain_idx in range(_TOTAL_CHAINS):
        sk_i = _pq_prf(sk_seed, "wots-sk", leaf_index, chain_idx)
        pk_i = _chain(sk_i, 0, _W - 1, pub_seed, chain_idx)
        sk_chains.append(sk_i)
        pk_parts.append(pk_i)
    leaf_hash = hashlib.sha3_256(
        b"wots-leaf:" + pub_seed + leaf_index.to_bytes(4, "big") + b"".join(pk_parts)
    ).digest()
    return sk_chains, leaf_hash


class PostQuantumSignature(BaseModel):
    """Self-verifying Merkle-WOTS+ hash-based post-quantum signature."""

    suite: str = PQ_SIGNATURE_SUITE
    pq_root_hex: str
    pub_seed_hex: str
    tree_height: int
    leaf_index: int
    wots_chains_hex: list[str]
    auth_path_hex: list[str]


class MerkleWOTSKeyPair:
    """Stateful-index Merkle-WOTS+ post-quantum signing key (hash-based, zero curve math)."""

    def __init__(
        self,
        *,
        secret_seed: bytes | None = None,
        pub_seed: bytes | None = None,
        tree_height: int = _DEFAULT_TREE_HEIGHT,
        next_leaf_index: int = 0,
    ) -> None:
        if tree_height < 1 or tree_height > 8:
            raise ValueError("tree_height must be between 1 and 8.")
        self._secret_seed = secret_seed or secrets.token_bytes(32)
        self._pub_seed = pub_seed or secrets.token_bytes(32)
        self.tree_height = tree_height
        self.max_leaves = 1 << tree_height
        self._next_leaf_index = next_leaf_index
        self._levels: list[list[bytes]] = self._build_tree()

    def _build_tree(self) -> list[list[bytes]]:
        leaves: list[bytes] = []
        for idx in range(self.max_leaves):
            _, leaf_hash = _wots_leaf_public_hash(self._secret_seed, self._pub_seed, idx)
            leaves.append(leaf_hash)
        levels: list[list[bytes]] = [leaves]
        cur = leaves
        while len(cur) > 1:
            nxt = [
                _hash_node(cur[i], cur[i + 1], self._pub_seed)
                for i in range(0, len(cur), 2)
            ]
            levels.append(nxt)
            cur = nxt
        return levels

    @property
    def root_hex(self) -> str:
        return self._levels[-1][0].hex()

    @property
    def pub_seed_hex(self) -> str:
        return self._pub_seed.hex()

    @property
    def remaining_signatures(self) -> int:
        return max(0, self.max_leaves - self._next_leaf_index)

    def sign_digest(self, digest32: bytes) -> PostQuantumSignature:
        """Sign a 32-byte digest with the next unused WOTS+ leaf & Merkle auth path."""
        if len(digest32) != 32:
            raise ValueError("MerkleWOTSKeyPair.sign_digest requires a 32-byte digest.")
        if self._next_leaf_index >= self.max_leaves:
            raise RuntimeError(
                "Merkle-WOTS+ one-time tree exhausted; rotate to a fresh PQ keypair."
            )
        leaf_idx = self._next_leaf_index
        self._next_leaf_index += 1

        digits = _digest_to_wots_digits(digest32)
        sk_chains, _ = _wots_leaf_public_hash(self._secret_seed, self._pub_seed, leaf_idx)
        sig_chains = [
            _chain(sk_chains[i], 0, digits[i], self._pub_seed, i).hex()
            for i in range(_TOTAL_CHAINS)
        ]

        auth_path: list[str] = []
        idx = leaf_idx
        for level in self._levels[:-1]:
            sibling = idx ^ 1
            auth_path.append(level[sibling].hex())
            idx >>= 1

        return PostQuantumSignature(
            pq_root_hex=self.root_hex,
            pub_seed_hex=self.pub_seed_hex,
            tree_height=self.tree_height,
            leaf_index=leaf_idx,
            wots_chains_hex=sig_chains,
            auth_path_hex=auth_path,
        )


def verify_pq_signature(digest32: bytes, sig: PostQuantumSignature) -> bool:
    """Verify a Merkle-WOTS+ hash-based post-quantum signature against its Merkle root."""
    if sig.suite != PQ_SIGNATURE_SUITE:
        return False
    if len(digest32) != 32 or len(sig.wots_chains_hex) != _TOTAL_CHAINS:
        return False
    if len(sig.auth_path_hex) != sig.tree_height:
        return False
    if sig.leaf_index < 0 or sig.leaf_index >= (1 << sig.tree_height):
        return False

    try:
        pub_seed = bytes.fromhex(sig.pub_seed_hex)
        expected_root = bytes.fromhex(sig.pq_root_hex)
        digits = _digest_to_wots_digits(digest32)
        pk_parts: list[bytes] = []
        for i in range(_TOTAL_CHAINS):
            sig_i = bytes.fromhex(sig.wots_chains_hex[i])
            rem_steps = (_W - 1) - digits[i]
            pk_i = _chain(sig_i, digits[i], rem_steps, pub_seed, i)
            pk_parts.append(pk_i)

        node = hashlib.sha3_256(
            b"wots-leaf:"
            + pub_seed
            + sig.leaf_index.to_bytes(4, "big")
            + b"".join(pk_parts)
        ).digest()

        idx = sig.leaf_index
        for sib_hex in sig.auth_path_hex:
            sib = bytes.fromhex(sib_hex)
            if idx % 2 == 0:
                node = _hash_node(node, sib, pub_seed)
            else:
                node = _hash_node(sib, node, pub_seed)
            idx >>= 1
        return node == expected_root
    except ValueError:
        return False
