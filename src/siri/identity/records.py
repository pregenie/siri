"""Cross-runtime signed records. Canonical ASCII JSON, integers and strings only."""

from __future__ import annotations

import json
import re
from typing import Any

from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    SignedEnvelope,
    canonical_json_bytes,
    verify_signed_envelope,
)
from siri.provenance import sha256_bytes

Data = dict[str, Any]
READ = [
    "profile.read",
    "jobs.read",
    "sensors.local",
    "workspace.write",
    "accounts.read",
    "market.read",
]
SCOPES = set(
    READ
    + [
        "market.list",
        "market.order",
        "market.spend",
        "inputs.send",
        "messages.exchange",
        "resources.offer",
        "personal.compute",
        "research.read",
    ]
)


class Denied(ValueError):
    def __init__(self, reason: str, code: str = "unauthorized"):
        self.code = code
        super().__init__(reason)


def require(condition: object, reason: str, code: str = "unauthorized") -> None:
    if not condition:
        raise Denied(reason, code)


def unique(pairs: list[tuple[str, Any]]) -> Data:
    result: Data = {}
    for k, v in pairs:
        require(
            k not in result and k not in {"__proto__", "constructor", "prototype"},
            "Duplicate or reserved field",
            "invalid",
        )
        result[k] = v
    return result


def strict(raw: bytes, limit: int = 524288) -> Data:
    require(len(raw) <= limit, "Record too large", "invalid")
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    require(isinstance(value, dict), "Object required", "invalid")
    canonical(value)
    return dict(value)


def canonical(obj: Data) -> bytes:
    def check(v: Any, depth: int = 0) -> None:
        require(depth <= 24, "Record nesting", "invalid")
        if isinstance(v, dict):
            for k, item in v.items():
                require(isinstance(k, str) and k.isascii(), "ASCII field names required", "invalid")
                check(item, depth + 1)
        elif isinstance(v, list):
            for el in v:
                check(el, depth + 1)
        elif isinstance(v, str):
            v.encode("utf-8", "strict")
        elif v is not None:
            require(isinstance(v, int) and abs(v) <= 2**53 - 1, "Unsafe number", "invalid")

    check(obj)
    return canonical_json_bytes(obj)


def sha(obj: Data) -> str:
    return sha256_bytes(canonical(obj))


def fields(obj: Data, *names: str) -> None:
    require(
        isinstance(obj, dict) and set(obj) == set(names), "Unexpected or missing fields", "invalid"
    )


def sign(key: Ed25519KeyPair, body: Data) -> Data:
    canonical(body)
    s = key.sign_payload(body)
    return {"public": key.public_key_hex, "body": body, "signature": s.signature_hex}


def verify(record: Data, public: str | None = None, purpose: str = "") -> Data:
    fields(record, "public", "body", "signature")
    key = record["public"]
    body = record["body"]
    require(
        isinstance(key, str)
        and re.fullmatch("[0-9a-f]{64}", key)
        and (public is None or key == public)
        and isinstance(body, dict)
        and body.get("purpose") == purpose,
        "Wrong signer or purpose",
    )
    env = SignedEnvelope(
        signer_id=key,
        public_key_hex=key,
        payload=body,
        payload_sha256=sha(body),
        signature_hex=record["signature"],
    )
    require(verify_signed_envelope(env, key), "Invalid signature")
    return dict(body)


def authority(chain: list[Data]) -> Data:
    require(isinstance(chain, list) and 2 <= len(chain) <= 128, "Invalid trust history")
    genesis = verify(chain[0], purpose="siri.owner.v1")
    fields(genesis, "purpose", "algorithm", "key")
    require(
        genesis["key"] == chain[0]["public"] and genesis["algorithm"] == "Ed25519", "Bad genesis"
    )
    owner = sha(genesis)
    root = genesis["key"]
    state: Data = {}
    revoked: set[str] = set()
    for epoch, event in enumerate(chain[1:], 1):
        s = verify(event, root, "siri.authority.v1")
        fields(
            s,
            "purpose",
            "owner",
            "epoch",
            "previous",
            "devices",
            "revoked",
            "root",
            "replacement",
            "pending",
        )
        require(
            type(s["epoch"]) is int
            and s["epoch"] == epoch
            and s["owner"] == owner
            and s["previous"] == sha(chain[epoch - 1]),
            "Broken trust history",
            "stale",
        )
        require(
            isinstance(s["devices"], dict)
            and len(s["devices"]) <= 32
            and isinstance(s["revoked"], list)
            and all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in s["revoked"])
            and revoked.issubset(s["revoked"])
            and type(s["pending"]) is bool,
            "Revocation history",
        )
        revoked = set(s["revoked"])
        for public, grant in s["devices"].items():
            fields(grant, "scopes", "expires", "audience", "label", "limit")
            require(
                re.fullmatch("[0-9a-f]{64}", public)
                and public not in revoked
                and public not in {s["root"], root}
                and isinstance(grant["scopes"], list)
                and set(grant["scopes"]) <= SCOPES
                and type(grant["expires"]) is int
                and isinstance(grant["label"], str)
                and len(grant["label"]) <= 80
                and isinstance(grant["audience"], str)
                and isinstance(grant["limit"], str),
                "Invalid device grant",
            )
        if root != s["root"]:
            replacement = verify(s["replacement"], s["root"], "siri.rotate.v1")
            require(
                replacement
                == {"purpose": "siri.rotate.v1", "owner": owner, "previous": s["previous"]},
                "Missing replacement proof",
            )
        else:
            require(s["replacement"] is None, "Unexpected replacement")
        root = s["root"]
        state = s
    return state
