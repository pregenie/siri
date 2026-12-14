"""DNS-free sovereign mesh: persistent PeerID, signed invitations, failover & checkpoint survival.

Guarantees SIRI keeps operating and self-improving after public DNS or the founding operator
disappears:
1. Persistent Ed25519 PeerID (`siri-peer-<sha256[:24]>`) that survives IP changes and restarts.
2. Any participant can introduce a new household via a signed `HouseholdInvitation` (zero DNS).
3. Multi-route literal-IP failover (direct peer -> backup peer -> community relay) with <60s SLA.
4. Content-addressed replicated experiment & checkpoint ledger so surviving workers resume
   interrupted training from the last verified checkpoint SHA-256.
5. `block_public_dns()` context manager mechanically blocking hostname DNS lookups for shutdown
   drills and conformance verification.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import socket
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)
from pydantic import BaseModel, Field

from siri.crypto_gate import constitution as law
from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    SignedEnvelope,
    verify_signed_envelope,
)
from siri.node.network import in_process, session_hooks
from siri.node.p2p import SyncHttpClient
from siri.pool.evidence import as_utc
from siri.provenance import sha256_bytes, utc_now

ExperimentStatus = Literal[
    "running",
    "checkpointed",
    "resumed",
    "candidate_ready",
    "independently_evaluated",
    "adopted",
]

_STATUS_ORDER: dict[ExperimentStatus, int] = {
    "running": 0,
    "checkpointed": 1,
    "resumed": 2,
    "candidate_ready": 3,
    "independently_evaluated": 4,
    "adopted": 5,
}


def derive_peer_id(public_key_hex: str) -> str:
    """Derive a stable cryptographic PeerID independent of IP addresses or DNS names."""
    digest = sha256_bytes(public_key_hex.lower().encode("ascii"))
    return f"siri-peer-{digest[:24]}"


def is_ip_literal(host: str) -> bool:
    """Return True strictly when host is a raw IPv4 or IPv6 literal (requires zero DNS)."""
    cleaned = host.strip().strip("[]")
    if not cleaned:
        return False
    try:
        ipaddress.ip_address(cleaned)
        return True
    except ValueError:
        return False


def is_dns_free_url(url: str) -> bool:
    """Return True if a URL targets a raw IP literal without requiring public DNS."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https", "ws", "wss"}:
        return False
    if not parsed.hostname:
        return False
    return is_ip_literal(parsed.hostname)


def load_or_create_node_keypair(key_path: Path, *, key_id: str | None = None) -> Ed25519KeyPair:
    """Persistently load or create a device's permanent Ed25519 identity keypair."""
    if key_path.exists():
        raw = json.loads(key_path.read_text(encoding="utf-8"))
        priv_bytes = bytes.fromhex(str(raw["private_key_hex"]))
        stored_id = str(raw.get("key_id") or key_id or "local-node")
        return Ed25519KeyPair(
            key_id=stored_id,
            private_key=Ed25519PrivateKey.from_private_bytes(priv_bytes),
        )

    priv = Ed25519PrivateKey.generate()
    kp = Ed25519KeyPair(key_id=key_id or "local-node", private_key=priv)
    priv_bytes = priv.private_bytes(
        encoding=Encoding.Raw,
        format=PrivateFormat.Raw,
        encryption_algorithm=NoEncryption(),
    )
    key_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "key_id": kp.key_id,
        "peer_id": derive_peer_id(kp.public_key_hex),
        "public_key_hex": kp.public_key_hex,
        "private_key_hex": priv_bytes.hex(),
    }
    key_path.write_text(json.dumps(payload, indent=2) + chr(10), encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(key_path, 0o600)
    return kp


@contextlib.contextmanager
def block_public_dns() -> Iterator[None]:
    """Mechanically disable hostname DNS resolution while permitting literal IPv4/IPv6."""
    orig_getaddrinfo = socket.getaddrinfo

    def _dns_blocked_getaddrinfo(
        host: Any,
        port: Any,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> Any:
        if host is not None:
            host_str = host.decode("ascii") if isinstance(host, bytes) else str(host)
            if host_str and not is_ip_literal(host_str):
                raise OSError(
                    f"Public DNS disabled (SIRI DNS-free guard blocked hostname '{host_str}')."
                )
        return orig_getaddrinfo(host, port, family, type, proto, flags)

    socket.getaddrinfo = _dns_blocked_getaddrinfo
    try:
        yield
    finally:
        socket.getaddrinfo = orig_getaddrinfo


class PeerRecord(BaseModel):
    """Self-signed cryptographic contact card binding PeerID to reachable literal-IP routes."""

    protocol: int = 0
    build: str = ""
    peer_id: str
    public_key_hex: str
    display_name: str
    direct_endpoints: list[str] = Field(default_factory=list)
    relay_endpoints: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    updated_at: datetime
    signed_envelope: SignedEnvelope


def create_signed_peer_record(
    *,
    keypair: Ed25519KeyPair,
    display_name: str,
    direct_endpoints: Sequence[str],
    relay_endpoints: Sequence[str] = (),
    capabilities: Sequence[str] = ("inference", "training", "artifact_mirror", "verifier"),
    now: datetime | None = None,
) -> PeerRecord:
    """Sign a PeerRecord binding this node's cryptographic PeerID to its current addresses."""
    ts = as_utc(now or utc_now())
    peer_id = derive_peer_id(keypair.public_key_hex)
    direct = [u.rstrip("/") for u in direct_endpoints if u.strip()]
    relays = [u.rstrip("/") for u in relay_endpoints if u.strip()]
    caps = sorted({c.strip() for c in capabilities if c.strip()})
    payload = {
        "protocol": law.PROTOCOL,
        "build": law.build_digest(),
        "peer_id": peer_id,
        "public_key_hex": keypair.public_key_hex,
        "display_name": display_name,
        "direct_endpoints": direct,
        "relay_endpoints": relays,
        "capabilities": caps,
        "updated_at": ts.isoformat(),
    }
    env = keypair.sign_payload(payload)
    return PeerRecord(
        protocol=law.PROTOCOL,
        build=law.build_digest(),
        peer_id=peer_id,
        public_key_hex=keypair.public_key_hex,
        display_name=display_name,
        direct_endpoints=direct,
        relay_endpoints=relays,
        capabilities=caps,
        updated_at=ts,
        signed_envelope=env,
    )


def verify_peer_record(record: PeerRecord) -> bool:
    """Verify Ed25519 self-signature and PeerID-to-pubkey cryptographic binding."""
    if record.protocol != law.PROTOCOL or record.build != law.build_digest():
        return False
    if record.peer_id != derive_peer_id(record.public_key_hex):
        return False
    if record.signed_envelope.public_key_hex != record.public_key_hex:
        return False
    if not verify_signed_envelope(record.signed_envelope):
        return False
    expected = record.model_dump(exclude={"signed_envelope"})
    expected["updated_at"] = as_utc(record.updated_at).isoformat()
    return record.signed_envelope.payload == expected


class HouseholdInvitation(BaseModel):
    """Signed invitation allowing ANY surviving household to introduce a brand-new device."""

    invitation_id: str
    inviter_peer: PeerRecord
    bootstrap_peers: list[PeerRecord] = Field(default_factory=list)
    relay_endpoints: list[str] = Field(default_factory=list)
    created_at: datetime
    expires_at: datetime
    signed_envelope: SignedEnvelope


def create_household_invitation(
    *,
    inviter_keypair: Ed25519KeyPair,
    inviter_peer: PeerRecord,
    bootstrap_peers: Sequence[PeerRecord] = (),
    relay_endpoints: Sequence[str] = (),
    expires_in_hours: float = 24.0,
    now: datetime | None = None,
) -> HouseholdInvitation:
    """Issue a signed invitation carrying PeerIDs and literal-IP routes (zero DNS)."""
    ts = as_utc(now or utc_now())
    exp = ts + timedelta(hours=expires_in_hours)
    inv_id = f"inv-{uuid.uuid4().hex[:10]}"
    relays = [u.rstrip("/") for u in relay_endpoints if u.strip()]
    peers = [p for p in bootstrap_peers if verify_peer_record(p)]
    payload = {
        "invitation_id": inv_id,
        "inviter_peer_id": inviter_peer.peer_id,
        "bootstrap_peer_ids": [p.peer_id for p in peers],
        "relay_endpoints": relays,
        "created_at": ts.isoformat(),
        "expires_at": exp.isoformat(),
    }
    env = inviter_keypair.sign_payload(payload)
    return HouseholdInvitation(
        invitation_id=inv_id,
        inviter_peer=inviter_peer,
        bootstrap_peers=peers,
        relay_endpoints=relays,
        created_at=ts,
        expires_at=exp,
        signed_envelope=env,
    )


def verify_household_invitation(
    invitation: HouseholdInvitation,
    *,
    now: datetime | None = None,
) -> bool:
    """Verify inviter signature, expiry, and nested PeerRecord integrity."""
    ts = as_utc(now or utc_now())
    if ts > as_utc(invitation.expires_at):
        return False
    if not verify_peer_record(invitation.inviter_peer):
        return False
    if invitation.signed_envelope.public_key_hex != invitation.inviter_peer.public_key_hex:
        return False
    if not verify_signed_envelope(invitation.signed_envelope):
        return False
    return invitation.signed_envelope.payload == {
        "invitation_id": invitation.invitation_id,
        "inviter_peer_id": invitation.inviter_peer.peer_id,
        "bootstrap_peer_ids": [p.peer_id for p in invitation.bootstrap_peers],
        "relay_endpoints": invitation.relay_endpoints,
        "created_at": as_utc(invitation.created_at).isoformat(),
        "expires_at": as_utc(invitation.expires_at).isoformat(),
    } and all(verify_peer_record(p) for p in invitation.bootstrap_peers)


class PeerAddressBook:
    """Durable, cryptographically verified contact table surviving IP rotation & DNS outages."""

    def __init__(self, store_path: Path | None = None) -> None:
        self._store_path = store_path
        self.admit: Callable[[str, str, SignedEnvelope], None] | None = None
        self.authorized: Callable[[str, str, SignedEnvelope], bool] | None = None
        self._inactive: list[dict[str, Any]] = []
        self._peers: dict[str, PeerRecord] = {}
        self._relays: list[str] = []
        if store_path is not None and store_path.exists():
            self._load()

    def _load(self) -> None:
        assert self._store_path is not None
        raw = json.loads(self._store_path.read_text(encoding="utf-8"))
        for item in raw.get("peers", []):
            rec = PeerRecord.model_validate(item)
            if verify_peer_record(rec):
                self._peers[rec.peer_id] = rec
            else:
                self._inactive.append(item)
        self._relays = list(raw.get("relays", []))

    def _save(self) -> None:
        if self._store_path is None:
            return
        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "peers": self._inactive + [p.model_dump(mode="json") for p in self._peers.values()],
            "relays": self._relays,
        }
        self._store_path.write_text(json.dumps(data, indent=2) + chr(10), encoding="utf-8")

    def upsert_peer(self, record: PeerRecord) -> bool:
        """Accept a verified PeerRecord if new or newer than the stored route for that PeerID."""
        if not verify_peer_record(record):
            raise PermissionError(
                f"Rejected forged or mismatched PeerRecord for '{record.peer_id}'."
            )
        existing = self._peers.get(record.peer_id)
        if existing is not None and as_utc(record.updated_at) < as_utc(existing.updated_at):
            return False
        if self.admit:
            self.admit("admit_peer", record.peer_id, record.signed_envelope)
        self._peers[record.peer_id] = record
        for r in record.relay_endpoints:
            if r not in self._relays:
                self._relays.append(r)
        self._save()
        return True

    def merge_peers(self, records: Sequence[PeerRecord]) -> int:
        accepted = 0
        for rec in records:
            if verify_peer_record(rec) and self.upsert_peer(rec):
                accepted += 1
        return accepted

    def accept_invitation(
        self,
        invitation: HouseholdInvitation,
        *,
        now: datetime | None = None,
    ) -> int:
        """Join the network through any surviving household's signed invitation."""
        if not verify_household_invitation(invitation, now=now):
            raise PermissionError(
                f"HouseholdInvitation '{invitation.invitation_id}' failed signature/expiry check."
            )
        count = 0
        if self.upsert_peer(invitation.inviter_peer):
            count += 1
        for peer in invitation.bootstrap_peers:
            if self.upsert_peer(peer):
                count += 1
        for relay in invitation.relay_endpoints:
            if relay not in self._relays:
                self._relays.append(relay)
        self._save()
        return count

    def get_peer(self, peer_id: str) -> PeerRecord | None:
        peer = self._peers.get(peer_id)
        if (
            peer
            and self.authorized
            and (
                not verify_peer_record(peer)
                or not self.authorized("admit_peer", peer.peer_id, peer.signed_envelope)
            )
        ):
            return None
        return peer

    def list_peers(self) -> list[PeerRecord]:
        return [p for k in sorted(self._peers) if (p := self.get_peer(k))]

    def list_relays(self) -> list[str]:
        if self.authorized:
            return list(dict.fromkeys(r for p in self.list_peers() for r in p.relay_endpoints))
        return list(self._relays)

    def all_direct_endpoints(self, *, dns_free_only: bool = False) -> list[str]:
        urls: list[str] = []
        for peer in self.list_peers():
            for ep in peer.direct_endpoints:
                if dns_free_only and not is_dns_free_url(ep):
                    continue
                if ep not in urls:
                    urls.append(ep)
        return urls


class ReplicatedExperimentState(BaseModel):
    """Content-addressed, Ed25519-signed experiment & checkpoint record surviving worker loss."""

    protocol: int = 0
    build: str = ""
    experiment_id: str
    generation: int = Field(default=1, ge=1)
    base_model_sha256: str
    dataset_sha256: str
    training_recipe: dict[str, Any] = Field(default_factory=dict)
    total_target_steps: int = Field(ge=1)
    completed_steps: int = Field(default=0, ge=0)
    latest_checkpoint_sha256: str | None = None
    checkpoint_mirror_peers: list[str] = Field(default_factory=list)
    active_worker_peer_id: str
    status: ExperimentStatus = "running"
    candidate_sha256: str | None = None
    evaluation_summary: dict[str, Any] | None = None
    updated_at: datetime
    signed_envelope: SignedEnvelope


def sign_experiment_state(
    *,
    worker_keypair: Ed25519KeyPair,
    experiment_id: str,
    generation: int,
    base_model_sha256: str,
    dataset_sha256: str,
    training_recipe: dict[str, Any],
    total_target_steps: int,
    completed_steps: int,
    latest_checkpoint_sha256: str | None,
    checkpoint_mirror_peers: Sequence[str],
    status: ExperimentStatus,
    candidate_sha256: str | None = None,
    evaluation_summary: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> ReplicatedExperimentState:
    """Create an Ed25519-signed replicable experiment checkpoint state."""
    ts = as_utc(now or utc_now())
    peer_id = derive_peer_id(worker_keypair.public_key_hex)
    mirrors = [m.rstrip("/") for m in checkpoint_mirror_peers if m.strip()]
    payload = {
        "protocol": law.PROTOCOL,
        "build": law.build_digest(),
        "experiment_id": experiment_id,
        "generation": generation,
        "base_model_sha256": base_model_sha256,
        "training_recipe": training_recipe,
        "evaluation_summary": evaluation_summary,
        "dataset_sha256": dataset_sha256,
        "total_target_steps": total_target_steps,
        "completed_steps": completed_steps,
        "latest_checkpoint_sha256": latest_checkpoint_sha256,
        "checkpoint_mirror_peers": mirrors,
        "active_worker_peer_id": peer_id,
        "status": status,
        "candidate_sha256": candidate_sha256,
        "updated_at": ts.isoformat(),
    }
    env = worker_keypair.sign_payload(payload)
    return ReplicatedExperimentState(
        protocol=law.PROTOCOL,
        build=law.build_digest(),
        experiment_id=experiment_id,
        generation=generation,
        base_model_sha256=base_model_sha256,
        dataset_sha256=dataset_sha256,
        training_recipe=training_recipe,
        total_target_steps=total_target_steps,
        completed_steps=completed_steps,
        latest_checkpoint_sha256=latest_checkpoint_sha256,
        checkpoint_mirror_peers=mirrors,
        active_worker_peer_id=peer_id,
        status=status,
        candidate_sha256=candidate_sha256,
        evaluation_summary=evaluation_summary,
        updated_at=ts,
        signed_envelope=env,
    )


def verify_experiment_state(state: ReplicatedExperimentState) -> bool:
    """Verify Ed25519 signature and worker PeerID binding on a replicated experiment state."""
    if state.protocol != law.PROTOCOL or state.build != law.build_digest():
        return False
    if state.active_worker_peer_id != derive_peer_id(state.signed_envelope.public_key_hex):
        return False
    if not verify_signed_envelope(state.signed_envelope):
        return False
    expected = state.model_dump(exclude={"signed_envelope"})
    expected["updated_at"] = as_utc(state.updated_at).isoformat()
    return state.signed_envelope.payload == expected


class ReplicatedExperimentLedger:
    """Local replicated experiment store enabling any surviving worker to resume checkpoints."""

    def __init__(self, store_path: Path | None = None) -> None:
        self._store_path = store_path
        self.admit: Callable[[str, str, SignedEnvelope], None] | None = None
        self.authorized: Callable[[str, str, SignedEnvelope], bool] | None = None
        self._inactive: list[dict[str, Any]] = []
        self._states: dict[str, ReplicatedExperimentState] = {}
        if store_path is not None and store_path.exists():
            self._load()

    def _load(self) -> None:
        assert self._store_path is not None
        raw = json.loads(self._store_path.read_text(encoding="utf-8"))
        for row in raw:
            st = ReplicatedExperimentState.model_validate(row)
            if verify_experiment_state(st):
                self._states[st.experiment_id] = st
            else:
                self._inactive.append(row)

    def _save(self) -> None:
        if self._store_path is None:
            return
        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        data = self._inactive + [s.model_dump(mode="json") for s in self._states.values()]
        self._store_path.write_text(json.dumps(data, indent=2) + chr(10), encoding="utf-8")

    def upsert(self, state: ReplicatedExperimentState) -> bool:
        """Accept verified experiment progress monotonically (higher steps or status)."""
        if not verify_experiment_state(state):
            raise PermissionError(
                f"Rejected forged ReplicatedExperimentState for '{state.experiment_id}'."
            )
        existing = self._states.get(state.experiment_id)
        if existing is not None:
            cur_rank = (existing.completed_steps, _STATUS_ORDER[existing.status])
            new_rank = (state.completed_steps, _STATUS_ORDER[state.status])
            if new_rank < cur_rank:
                return False
        if self.admit:
            self.admit("accept_checkpoint", state.active_worker_peer_id, state.signed_envelope)
        self._states[state.experiment_id] = state
        self._save()
        return True

    def get(self, experiment_id: str) -> ReplicatedExperimentState | None:
        state = self._states.get(experiment_id)
        if (
            state
            and self.authorized
            and (
                not verify_experiment_state(state)
                or not self.authorized(
                    "accept_checkpoint", state.active_worker_peer_id, state.signed_envelope
                )
            )
        ):
            return None
        return state

    def list_experiments(self) -> list[ReplicatedExperimentState]:
        return [s for k in sorted(self._states) if (s := self.get(k))]


class LivePeerAnswer(BaseModel):
    """Signed bounded live answer (< 60s SLA) delivered by a surviving peer node."""

    question_id: str
    answering_peer_id: str
    answering_pubkey_hex: str
    answer: str
    epistemic_status: str
    confidence: float
    elapsed_ms: float
    within_one_minute_sla: bool
    route_used: str
    attempted_routes: list[str] = Field(default_factory=list)
    backend_name: str = "unknown"
    model_ref: str = "unknown"
    adapter_sha256: str | None = None
    is_simulated: bool = False
    signed_envelope: SignedEnvelope


class ServiceSlaSummary(BaseModel):
    """Observed 60-second service latency & admission telemetry (p50/p95/p99 + misses)."""

    total_requests: int
    admitted_requests: int
    admission_rate: float
    completed_on_time: int
    deadline_misses: int
    p50_ms: float
    p95_ms: float
    p99_ms: float
    min_required_tok_s: float


def min_required_tokens_per_second(
    *,
    output_budget_tokens: int = 384,
    non_generation_overhead_s: float = 12.0,
    deadline_seconds: float = 60.0,
) -> float:
    """Compute minimum generation speed required to finish within the 60-second deadline."""
    gen_window = max(1.0, deadline_seconds - non_generation_overhead_s)
    return round(output_budget_tokens / gen_window, 2)


def admit_worker_for_sla(
    *,
    measured_slow_tok_s: float,
    queue_delay_s: float = 0.0,
    output_budget_tokens: int = 384,
    non_generation_overhead_s: float = 12.0,
    deadline_seconds: float = 60.0,
) -> tuple[bool, float]:
    """Check whether a worker can finish within the 60s deadline (requires >=8 tok/s at 384/12s)."""
    if measured_slow_tok_s <= 0.0:
        return False, float("inf")
    est_total_s = (
        queue_delay_s + non_generation_overhead_s + (output_budget_tokens / measured_slow_tok_s)
    )
    return (est_total_s <= deadline_seconds), round(est_total_s, 2)


def summarize_service_sla(
    *,
    latencies_ms: Sequence[float],
    admitted_requests: int,
    total_requests: int,
    deadline_seconds: float = 60.0,
) -> ServiceSlaSummary:
    """Compute p50, p95, p99, admission rate, and deadline misses over observed requests."""
    sorted_lat = sorted(latencies_ms)
    n = len(sorted_lat)

    def _pct(q: float) -> float:
        if n == 0:
            return 0.0
        idx = min(n - 1, max(0, int(round(q * (n - 1)))))
        return round(sorted_lat[idx], 2)

    deadline_ms = deadline_seconds * 1000.0
    on_time = sum(1 for x in sorted_lat if x <= deadline_ms)
    misses = max(0, total_requests - on_time)
    return ServiceSlaSummary(
        total_requests=total_requests,
        admitted_requests=admitted_requests,
        admission_rate=round(admitted_requests / max(1, total_requests), 4),
        completed_on_time=on_time,
        deadline_misses=misses,
        p50_ms=_pct(0.50),
        p95_ms=_pct(0.95),
        p99_ms=_pct(0.99),
        min_required_tok_s=min_required_tokens_per_second(deadline_seconds=deadline_seconds),
    )


def ask_surviving_peers(
    *,
    question: str,
    candidate_endpoints: Sequence[str],
    expected_peer_ids: set[str] | None = None,
    enforce_dns_free: bool = True,
    sla_seconds: float = 60.0,
    client_factory: Callable[[str], SyncHttpClient] | None = None,
) -> LivePeerAnswer:
    """Query surviving peers under ONE shared end-to-end deadline with Ed25519 verification."""
    started = time.perf_counter()
    deadline_mono = started + sla_seconds
    attempted: list[str] = []
    errors: dict[str, str] = {}

    for raw_ep in candidate_endpoints:
        remaining = deadline_mono - time.perf_counter()
        if remaining <= 0.05:
            errors["deadline"] = "shared_end_to_end_deadline_exhausted"
            break
        ep = raw_ep.rstrip("/")
        if not ep:
            continue
        if enforce_dns_free and not is_dns_free_url(ep):
            errors[ep] = "rejected_non_ip_hostname_under_dns_free_mode"
            continue
        attempted.append(ep)
        owned = client_factory is None
        per_attempt_timeout = max(0.1, min(15.0, remaining))
        client: SyncHttpClient = (
            in_process(client_factory(ep))
            if client_factory is not None
            else httpx.Client(
                trust_env=False,
                event_hooks=session_hooks(ep),
                base_url=ep,
                timeout=per_attempt_timeout,
            )
        )
        try:
            resp = client.post("/api/p2p/ask", json={"question": question})
            if resp.status_code != 200:
                errors[ep] = f"http_{resp.status_code}"
                continue
            data = resp.json()
            env = SignedEnvelope.model_validate(data["signed_envelope"])
            if not verify_signed_envelope(env):
                errors[ep] = "invalid_ed25519_signature"
                continue
            # Transport fields cannot rewrite a signed answer or repurpose an old question.
            if env.payload.get("question") != question.strip() or any(
                data.get(k) != env.payload.get(k)
                for k in (
                    "answer",
                    "question_id",
                    "answering_peer_id",
                    "epistemic_status",
                    "confidence",
                    "backend_name",
                    "model_ref",
                    "adapter_sha256",
                    "is_simulated",
                    "cited_records",
                )
            ):
                errors[ep] = "answer_binding_mismatch"
                continue
            data = env.payload
            ans_peer_id = str(data["answering_peer_id"])
            if ans_peer_id != derive_peer_id(env.public_key_hex):
                errors[ep] = "peer_id_pubkey_mismatch"
                continue
            if expected_peer_ids is not None and ans_peer_id not in expected_peer_ids:
                errors[ep] = "unexpected_peer_id"
                continue

            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            backend_name = str(data.get("backend_name") or "unknown")
            model_ref = str(data.get("model_ref") or data.get("active_model_label") or "unknown")
            adapter_sha = str(data["adapter_sha256"]) if data.get("adapter_sha256") else None
            is_sim = bool(
                data.get(
                    "is_simulated",
                    backend_name.lower() in {"mock", "deterministic"},
                )
            )
            return LivePeerAnswer(
                question_id=str(data["question_id"]),
                answering_peer_id=ans_peer_id,
                answering_pubkey_hex=env.public_key_hex,
                answer=str(data["answer"]),
                epistemic_status=(
                    "unknown"
                    if data.get("epistemic_status") == "verified_fact"
                    else str(data.get("epistemic_status") or "unknown")
                ),
                confidence=float(data.get("confidence", 0.85)),
                elapsed_ms=elapsed_ms,
                within_one_minute_sla=(elapsed_ms <= sla_seconds * 1000.0),
                route_used=ep,
                attempted_routes=attempted,
                backend_name=backend_name,
                model_ref=model_ref,
                adapter_sha256=adapter_sha,
                is_simulated=is_sim,
                signed_envelope=env,
            )
        except Exception as exc:
            errors[ep] = f"error:{exc}"
            continue
        finally:
            if owned:
                client.close()

    raise RuntimeError(f"No surviving peer answered within SLA: {errors}")


def sync_peers_and_experiments(
    *,
    peer_url: str,
    local_address_book: PeerAddressBook,
    local_experiments: ReplicatedExperimentLedger,
    enforce_dns_free: bool = True,
    client_factory: Callable[[str], SyncHttpClient] | None = None,
) -> dict[str, int]:
    """Bidirectionally gossip verified PeerRecords & replicated experiment checkpoints."""
    ep = peer_url.rstrip("/")
    if enforce_dns_free and not is_dns_free_url(ep):
        raise PermissionError(f"DNS-free sync rejected hostname URL '{ep}'.")

    owned = client_factory is None
    client: SyncHttpClient = (
        in_process(client_factory(ep))
        if client_factory is not None
        else httpx.Client(trust_env=False, event_hooks=session_hooks(ep), base_url=ep, timeout=10.0)
    )
    try:
        # 1. Gossip signed PeerRecords
        p_resp = client.post(
            "/api/p2p/peers/gossip",
            json={"peers": [p.model_dump(mode="json") for p in local_address_book.list_peers()]},
        )
        p_resp.raise_for_status()
        remote_peers = [PeerRecord.model_validate(r) for r in p_resp.json().get("peers", [])]
        merged_peers = local_address_book.merge_peers(remote_peers)

        # 2. Sync replicated experiment states
        e_resp = client.post(
            "/api/p2p/experiments/sync",
            json={
                "experiments": [
                    e.model_dump(mode="json") for e in local_experiments.list_experiments()
                ]
            },
        )
        e_resp.raise_for_status()
        merged_exps = 0
        for row in e_resp.json().get("experiments", []):
            st = ReplicatedExperimentState.model_validate(row)
            if verify_experiment_state(st) and local_experiments.upsert(st):
                merged_exps += 1

        return {"merged_peers": merged_peers, "merged_experiments": merged_exps}
    finally:
        if owned:
            client.close()
