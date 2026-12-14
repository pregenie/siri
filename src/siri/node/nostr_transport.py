"""Zero-cost end-to-end AES-256-GCM encrypted Nostr (NIP-01 / BIP-340) transport.

Allows phones and home computers to pair and communicate globally (including across
client-isolated cruise ship Wi-Fi, hotels, and cellular CGNAT) with $0 cloud hosting:
- Public volunteer Nostr relays carry ONLY AES-256-GCM ciphertext (fresh 96-bit IV per msg)
  inside standard NIP-01 ephemeral events (kind=21078) signed with BIP-340 Schnorr.
- The 256-bit channel encryption key travels strictly inside the QR code's URL `#fragment`,
  which browsers NEVER transmit to GitHub Pages or any web server.
- Relays are 100% interchangeable and untrusted: taking down any relay simply routes over
  remaining relays; tampering with ciphertext fails AES-GCM authentication immediately.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import secrets
import time
from collections.abc import Sequence
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel
from websockets.asyncio.client import connect

from siri.exchange.signed_commitments import SignedCommitmentStore
from siri.node.network import external_session, fingerprint, trusted
from siri.node.pairing import PhonePairingManager
from siri.node.schema import OptInContract
from siri.node.state_machine import NodeOnboardingMachine
from siri.pool.schema import UnitSpec
from siri.pool.state_machine import PoolScheduler


class _DirectRelay(connect):
    """A redirected origin has no approval for the original session."""

    def process_redirect(self, exc: Exception) -> Exception:
        return exc


DEFAULT_PUBLIC_NOSTR_RELAYS: tuple[str, ...] = (
    "wss://relay.damus.io",
    "wss://nos.lol",
    "wss://relay.primal.net",
)

SIRI_NOSTR_EVENT_KIND = 21078

# secp256k1 domain parameters for exact BIP-340 Schnorr signatures
_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_GX = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
_GY = 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8
_G: tuple[int, int] = (_GX, _GY)

_Point = tuple[int, int] | None


def _tagged_hash(tag: str, msg: bytes) -> bytes:
    tag_hash = hashlib.sha256(tag.encode("utf-8")).digest()
    return hashlib.sha256(tag_hash + tag_hash + msg).digest()


def _point_add(p1: _Point, p2: _Point) -> _Point:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and y1 != y2:
        return None
    if x1 == x2:
        lam = (3 * x1 * x1 * pow(2 * y1, _P - 2, _P)) % _P
    else:
        lam = ((y2 - y1) * pow(x2 - x1, _P - 2, _P)) % _P
    x3 = (lam * lam - x1 - x2) % _P
    y3 = (lam * (x1 - x3) - y1) % _P
    return (x3, y3)


def _point_mul(p: _Point, n: int) -> _Point:
    r: _Point = None
    addend = p
    k = n % _N
    while k:
        if k & 1:
            r = _point_add(r, addend)
        addend = _point_add(addend, addend)
        k >>= 1
    return r


def _lift_x(x: int) -> _Point:
    if x >= _P:
        return None
    y_sq = (pow(x, 3, _P) + 7) % _P
    y = pow(y_sq, (_P + 1) // 4, _P)
    if pow(y, 2, _P) != y_sq:
        return None
    return (x, y if y % 2 == 0 else _P - y)


def bip340_pubkey_from_priv(seckey: bytes) -> bytes:
    """Compute 32-byte x-only BIP-340 public key from 32-byte secp256k1 secret key."""
    d0 = int.from_bytes(seckey, "big")
    if not (1 <= d0 < _N):
        raise ValueError("Invalid secp256k1 private key scalar.")
    pt = _point_mul(_G, d0)
    assert pt is not None
    return pt[0].to_bytes(32, "big")


def bip340_sign(msg32: bytes, seckey: bytes, aux_rand: bytes | None = None) -> bytes:
    """Produce a 64-byte standards-compliant BIP-340 Schnorr signature over 32-byte msg32."""
    if len(msg32) != 32 or len(seckey) != 32:
        raise ValueError("BIP-340 requires 32-byte message digest and 32-byte secret key.")
    d0 = int.from_bytes(seckey, "big")
    if not (1 <= d0 < _N):
        raise ValueError("Invalid secret key scalar.")
    pt = _point_mul(_G, d0)
    assert pt is not None
    d = d0 if pt[1] % 2 == 0 else _N - d0
    px = pt[0].to_bytes(32, "big")

    aux = aux_rand if aux_rand is not None else secrets.token_bytes(32)
    t = d ^ int.from_bytes(_tagged_hash("BIP0340/aux", aux), "big")
    rand = _tagged_hash("BIP0340/nonce", t.to_bytes(32, "big") + px + msg32)
    k0 = int.from_bytes(rand, "big") % _N
    if k0 == 0:
        raise RuntimeError("Degenerate nonce k0 == 0.")
    r_pt = _point_mul(_G, k0)
    assert r_pt is not None
    k = k0 if r_pt[1] % 2 == 0 else _N - k0
    rx = r_pt[0].to_bytes(32, "big")
    e = int.from_bytes(_tagged_hash("BIP0340/challenge", rx + px + msg32), "big") % _N
    s = (k + e * d) % _N
    return rx + s.to_bytes(32, "big")


def bip340_verify(msg32: bytes, pubkey32: bytes, sig64: bytes) -> bool:
    """Verify a 64-byte BIP-340 Schnorr signature against a 32-byte x-only public key."""
    if len(msg32) != 32 or len(pubkey32) != 32 or len(sig64) != 64:
        return False
    pt = _lift_x(int.from_bytes(pubkey32, "big"))
    if pt is None:
        return False
    r = int.from_bytes(sig64[:32], "big")
    s = int.from_bytes(sig64[32:], "big")
    if r >= _P or s >= _N:
        return False
    e = int.from_bytes(_tagged_hash("BIP0340/challenge", sig64[:32] + pubkey32 + msg32), "big") % _N
    r_pt = _point_add(_point_mul(_G, s), _point_mul(pt, _N - e))
    return r_pt is not None and (r_pt[1] % 2 == 0) and (r_pt[0] == r)


class NostrKeyPair:
    """Device-local secp256k1 BIP-340 identity for NIP-01 Nostr relay interoperability."""

    def __init__(self, seckey_bytes: bytes | None = None) -> None:
        self._seckey = seckey_bytes or secrets.token_bytes(32)
        self._pubkey = bip340_pubkey_from_priv(self._seckey)

    @property
    def pubkey_hex(self) -> str:
        return self._pubkey.hex()

    def sign_event_id(self, event_id_hex: str) -> str:
        return bip340_sign(bytes.fromhex(event_id_hex), self._seckey).hex()


def encrypt_aes256_gcm(plaintext_obj: dict[str, Any], channel_key_hex: str) -> str:
    """Encrypt JSON payload using AES-256-GCM -> 'base64(iv12).base64(ciphertext_tag)'."""
    key = bytes.fromhex(channel_key_hex)
    if len(key) != 32:
        raise ValueError("AES-256-GCM requires a 32-byte (64 hex char) channel key.")
    iv = secrets.token_bytes(12)
    raw = json.dumps(plaintext_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ct = AESGCM(key).encrypt(iv, raw, None)
    return f"{base64.b64encode(iv).decode('ascii')}.{base64.b64encode(ct).decode('ascii')}"


def decrypt_aes256_gcm(blob: str, channel_key_hex: str) -> dict[str, Any]:
    """Decrypt and authenticate 'base64(iv12).base64(ciphertext_tag)' using AES-256-GCM."""
    key = bytes.fromhex(channel_key_hex)
    parts = blob.split(".")
    if len(parts) != 2:
        raise ValueError("Malformed AES-256-GCM ciphertext envelope.")
    iv = base64.b64decode(parts[0])
    ct = base64.b64decode(parts[1])
    raw = AESGCM(key).decrypt(iv, ct, None)
    data: dict[str, Any] = json.loads(raw.decode("utf-8"))
    return data


class NostrEvent(BaseModel):
    """Standard NIP-01 Nostr event with verified BIP-340 Schnorr signature."""

    id: str
    pubkey: str
    created_at: int
    kind: int
    tags: list[list[str]]
    content: str
    sig: str


def compute_nostr_event_id(
    *,
    pubkey: str,
    created_at: int,
    kind: int,
    tags: list[list[str]],
    content: str,
) -> str:
    serialized = json.dumps(
        [0, pubkey, created_at, kind, tags, content],
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def build_encrypted_nostr_event(
    *,
    sender_keypair: NostrKeyPair,
    recipient_pubkey_hex: str,
    payload: dict[str, Any],
    channel_key_hex: str,
    created_at: int | None = None,
) -> NostrEvent:
    """Encrypt payload with AES-256-GCM and wrap in a BIP-340-signed NIP-01 event."""
    ts = created_at if created_at is not None else int(time.time())
    ciphertext = encrypt_aes256_gcm(payload, channel_key_hex)
    tags = [["p", recipient_pubkey_hex]]
    eid = compute_nostr_event_id(
        pubkey=sender_keypair.pubkey_hex,
        created_at=ts,
        kind=SIRI_NOSTR_EVENT_KIND,
        tags=tags,
        content=ciphertext,
    )
    sig = sender_keypair.sign_event_id(eid)
    return NostrEvent(
        id=eid,
        pubkey=sender_keypair.pubkey_hex,
        created_at=ts,
        kind=SIRI_NOSTR_EVENT_KIND,
        tags=tags,
        content=ciphertext,
        sig=sig,
    )


def verify_and_decrypt_nostr_event(
    event: NostrEvent,
    *,
    channel_key_hex: str,
) -> dict[str, Any] | None:
    """Verify NIP-01 ID + BIP-340 Schnorr signature, then decrypt AES-256-GCM content."""
    expected_id = compute_nostr_event_id(
        pubkey=event.pubkey,
        created_at=event.created_at,
        kind=event.kind,
        tags=event.tags,
        content=event.content,
    )
    if expected_id != event.id:
        return None
    if not bip340_verify(
        bytes.fromhex(event.id),
        bytes.fromhex(event.pubkey),
        bytes.fromhex(event.sig),
    ):
        return None
    try:
        return decrypt_aes256_gcm(event.content, channel_key_hex)
    except (InvalidTag, ValueError, json.JSONDecodeError):
        return None


_ACTION_SCOPES: dict[str, str] = {
    "status": "node:status",
    "audit": "node:status",
    "opt_in": "node:control",
    "pause": "node:control",
    "resume": "node:control",
    "withdraw": "node:control",
    "pool_submit": "pool:submit",
}


class NostrHomeNodeBridge:
    """Processes AES-256-GCM encrypted Nostr commands locally on the home computer."""

    def __init__(
        self,
        *,
        database_url: str,
        nostr_keypair: NostrKeyPair,
        channel_key_hex: str,
        host_node_id: str,
    ) -> None:
        self.database_url = database_url
        self.nostr_keypair = nostr_keypair
        self.channel_key_hex = channel_key_hex
        self.host_node_id = host_node_id
        self._processed_ids: set[str] = set()
        self._onboarding = NodeOnboardingMachine(database_url=database_url)
        self._pool = PoolScheduler(database_url=database_url)
        self._pairing = PhonePairingManager(database_url=database_url)
        self._commitments = SignedCommitmentStore(database_url=database_url)

    def _execute(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        node_id = str(params.get("node_id") or self.host_node_id)
        if action == "pair_claim":
            return self._pairing.claim_challenge(
                challenge_code=str(params.get("challenge_code", "")),
                phone_device_id=str(params.get("phone_device_id", "nostr-phone")),
                phone_label=str(params.get("phone_label", "Mobile PWA")),
            ).model_dump()
        if action == "opt_in":
            return self._onboarding.opt_in_and_setup(
                opt_in=OptInContract.model_validate(params)
            ).model_dump()
        if action == "status":
            return self._onboarding.get_status(node_id).model_dump()
        if action == "audit":
            return self._commitments.audit_store().model_dump()
        if action == "pause":
            return self._onboarding.pause(node_id, reason="nostr_remote_pause").model_dump()
        if action == "resume":
            return self._onboarding.resume(node_id).model_dump()
        if action == "withdraw":
            return self._onboarding.withdraw(node_id, reason="nostr_remote_withdraw").model_dump()
        if action == "pool_submit":
            job_id = str(params["job_id"])
            units = [UnitSpec(unit_id=f"{job_id}-{u}") for u in params.get("units", ["u1"])]
            return self._pool.submit_job(
                job_id=job_id,
                requester_id=str(params.get("submitter_id", "nostr-phone")),
                origin_device_id="nostr-phone",
                workload_class=str(params.get("workload_class", "public_truth_eval")),
                workload_version="v1",
                goal="Encrypted Nostr phone submission",
                completion_condition="All leaf units independently verified.",
                units=units,
                required_independent_evidence=0,
            ).model_dump()
        raise ValueError(f"Unsupported action '{action}'.")

    def handle_incoming_event(self, event: NostrEvent) -> NostrEvent | None:
        """Decrypt, verify, execute, and return encrypted BIP-340-signed reply event (or None)."""
        if event.kind != SIRI_NOSTR_EVENT_KIND or event.id in self._processed_ids:
            return None
        payload = verify_and_decrypt_nostr_event(event, channel_key_hex=self.channel_key_hex)
        if payload is None:
            return None
        if payload.get("kind") != "command":
            return None

        self._processed_ids.add(event.id)
        req_id = str(payload.get("request_id", event.id))
        action = str(payload.get("action", ""))
        params = dict(payload.get("params", {}))

        if action != "pair_claim":
            tok = payload.get("phone_token")
            scope = _ACTION_SCOPES.get(action, "node:control")
            paired = self._pairing.verify_token(str(tok) if tok else None, required_scope=scope)
            if not paired or not trusted(
                "device", paired.pairing_id, fingerprint(str(tok)), self.database_url
            ):
                return build_encrypted_nostr_event(
                    sender_keypair=self.nostr_keypair,
                    recipient_pubkey_hex=event.pubkey,
                    payload={
                        "kind": "response",
                        "in_reply_to": req_id,
                        "ok": False,
                        "result": {"detail": "Unauthorized or revoked phone token."},
                    },
                    channel_key_hex=self.channel_key_hex,
                )

        try:
            res = self._execute(action, params)
            reply_payload: dict[str, Any] = {
                "kind": "response",
                "in_reply_to": req_id,
                "ok": True,
                "result": res,
            }
        except (ValueError, PermissionError) as exc:
            reply_payload = {
                "kind": "response",
                "in_reply_to": req_id,
                "ok": False,
                "result": {"detail": str(exc)},
            }

        return build_encrypted_nostr_event(
            sender_keypair=self.nostr_keypair,
            recipient_pubkey_hex=event.pubkey,
            payload=reply_payload,
            channel_key_hex=self.channel_key_hex,
        )


class BackgroundNostrBridgeLoop:
    """Async multi-relay WSS subscriber connecting outbound to free public Nostr relays."""

    def __init__(
        self,
        *,
        bridge: NostrHomeNodeBridge,
        relay_wss_urls: Sequence[str] = DEFAULT_PUBLIC_NOSTR_RELAYS,
    ) -> None:
        self.bridge = bridge
        self.relay_wss_urls = [u.strip() for u in relay_wss_urls if u.strip()]
        self.running = False
        self.connected_relays: set[str] = set()
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        if self.running or not self.relay_wss_urls:
            return
        self.running = True
        for url in self.relay_wss_urls:
            self._tasks.append(asyncio.create_task(self._relay_worker(url)))

    async def _relay_worker(self, url: str) -> None:
        sub_id = f"siri-{self.bridge.nostr_keypair.pubkey_hex[:10]}"
        while self.running:
            try:
                if not url.startswith("wss://"):
                    return
                origin = "https://" + url[6:]
                headers = external_session(origin, relay=True)
                async with _DirectRelay(
                    url, additional_headers=headers, open_timeout=8, ping_interval=None, proxy=None
                ) as ws:
                    self.connected_relays.add(url)
                    req = [
                        "REQ",
                        sub_id,
                        {
                            "kinds": [SIRI_NOSTR_EVENT_KIND],
                            "#p": [self.bridge.nostr_keypair.pubkey_hex],
                            "since": int(time.time()) - 60,
                        },
                    ]
                    await ws.send(json.dumps(req))
                    while self.running:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=10)
                        except TimeoutError:
                            if external_session(origin, relay=True) != headers:
                                break
                            continue
                        if external_session(origin, relay=True) != headers:
                            break
                        if not self.running:
                            break
                        if not isinstance(raw, str):
                            continue
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(msg, list) and len(msg) >= 3 and msg[0] == "EVENT":
                            evt = NostrEvent.model_validate(msg[2])
                            reply = await asyncio.to_thread(self.bridge.handle_incoming_event, evt)
                            if (
                                reply is not None
                                and external_session(origin, relay=True) == headers
                            ):
                                await ws.send(json.dumps(["EVENT", reply.model_dump()]))
            except Exception:
                self.connected_relays.discard(url)
                if self.running:
                    await asyncio.sleep(3.0)
            finally:
                self.connected_relays.discard(url)

    async def stop(self) -> None:
        self.running = False
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await t
        self._tasks.clear()
        self.connected_relays.clear()
