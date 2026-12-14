"""Local file signer. Versioned portable WebCrypto-compatible AES-GCM envelopes."""

from __future__ import annotations

import os
import secrets
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.identity.records import (
    READ,
    Data,
    Denied,
    authority,
    canonical,
    fields,
    require,
    sha,
    sign,
    strict,
)
from siri.node.recovery import extract_ed25519_seed_bytes, keypair_from_seed_bytes

SUITE = "siri.vault.v1.pbkdf2-sha256-600000.aes256gcm"


def key(seed: str) -> Ed25519KeyPair:
    return keypair_from_seed_bytes("workspace", bytes.fromhex(seed))


def seed() -> str:
    return extract_ed25519_seed_bytes(Ed25519KeyPair(key_id="workspace")).hex()


def derive(password: str, salt: bytes) -> bytes:
    require(
        12 <= len(password) <= 1024 and len(salt) == 16, "Use a passphrase of 12 to 1024 characters"
    )
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=600000).derive(
        password.encode()
    )


def seal(data: Data, password: str, kind: str) -> Data:
    salt, nonce = os.urandom(16), os.urandom(12)
    meta = {"suite": SUITE, "kind": kind, "salt": salt.hex(), "nonce": nonce.hex()}
    ct = AESGCM(derive(password, salt)).encrypt(nonce, canonical(data), canonical(meta))
    return {**meta, "ciphertext": ct.hex()}


def unseal(envelope: Data, password: str, kind: str) -> Data:
    fields(envelope, "suite", "kind", "salt", "nonce", "ciphertext")
    require(envelope["suite"] == SUITE and envelope["kind"] == kind, "Unsupported vault")
    meta = {k: v for k, v in envelope.items() if k != "ciphertext"}
    require(len(meta["nonce"]) == 24 and len(meta["salt"]) == 32, "Invalid vault")
    try:
        raw = AESGCM(derive(password, bytes.fromhex(meta["salt"]))).decrypt(
            bytes.fromhex(meta["nonce"]), bytes.fromhex(envelope["ciphertext"]), canonical(meta)
        )
    except InvalidTag as exc:
        raise Denied("Wrong passphrase or damaged vault", "unauthenticated") from exc
    return strict(raw, 8 * 1024 * 1024)


def write(path: Path, data: Data, *, replace: bool = False) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + secrets.token_hex(10))
    with os.fdopen(os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "wb") as f:
        f.write(canonical(data))
        f.flush()
        os.fsync(f.fileno())
    try:
        if replace:
            os.replace(temp, path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def grant(
    label: str, scopes: list[str], audience: str, limit: str = "0", duration: int = 86400 * 30
) -> Data:
    return {
        "label": label,
        "scopes": scopes,
        "expires": int(time.time()) + duration,
        "audience": audience,
        "limit": limit,
    }


def advance(
    profile: Data,
    devices: Data,
    *,
    revoke: list[str] | None = None,
    rotate: bool = False,
    pending: bool = False,
) -> Data:
    history = profile["chain"]
    owner = sha(history[0]["body"])
    old = key(profile["root"])
    prev = sha(history[-1])
    previous = history[-1]["body"].get("revoked", [])
    new_seed = seed() if rotate else profile["root"]
    new = key(new_seed)
    body = {
        "purpose": "siri.authority.v1",
        "owner": owner,
        "previous": prev,
        "epoch": len(history),
        "devices": devices,
        "revoked": sorted(set(previous + (revoke or []))),
        "pending": pending,
        "root": new.public_key_hex,
        "replacement": sign(new, {"purpose": "siri.rotate.v1", "owner": owner, "previous": prev})
        if rotate
        else None,
    }
    updated = {**profile, "root": new_seed, "chain": [*history, sign(old, body)]}
    authority(updated["chain"])
    return updated


def create(label: str, audience: str) -> Data:
    root, device = seed(), seed()
    genesis = sign(
        key(root),
        {"purpose": "siri.owner.v1", "algorithm": "Ed25519", "key": key(root).public_key_hex},
    )
    return advance(
        {"chain": [genesis], "root": root, "device": device, "label": label, "verified": False},
        {key(device).public_key_hex: grant(label, READ, audience)},
    )


def check(profile: Data, expected: str) -> Data:
    state = authority(profile["chain"])
    require(
        state["owner"] == expected and state["root"] == key(profile["root"]).public_key_hex,
        "Unexpected owner fingerprint",
    )
    challenge = {"purpose": "siri.restore-check.v1", "nonce": secrets.token_hex(32)}
    from siri.identity.records import verify

    verify(sign(key(profile["root"]), challenge), state["root"], challenge["purpose"])
    return state


def backup(profile: Data, password: str) -> Data:
    return seal(
        {"root": profile["root"], "chain": profile["chain"], "label": profile["label"]},
        password,
        "owner-kit",
    )


def restore(kit: Data, password: str, expected: str, audience: str) -> Data:
    profile = unseal(kit, password, "owner-kit")
    state = check(profile, expected)
    profile.update(device=seed(), verified=True)
    return advance(
        profile,
        {key(profile["device"]).public_key_hex: grant(profile["label"], READ, audience)},
        revoke=list(state["devices"]),
        pending=True,
    )
