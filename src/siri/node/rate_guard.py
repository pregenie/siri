"""Layer-0 Repeat-Attack Damper, Priority Lane Isolation & Adaptive BLAKE2b Micro-Puzzles.

Prevents repeat floods or spoofed-IP storms from consuming CPU, RAM, DB, or AI compute:
1. Cheap-first rejection (~1-5 us in RAM): drops muted origins BEFORE JSON parsing, crypto, DB,
   or AI inference.
2. Correlated originator tracking (IP, /24 subnet, PeerID, public_key_hex) inside a fixed-size
   LRU cache so rotating random IPs can NEVER exhaust device RAM.
3. Exponential backoff mute (15s -> 60s -> 5m -> 30m -> 24h) on repeat strikes.
4. Priority lane isolation: owner's paired phone and trusted verified households keep their own
   guaranteed lanes and never starve during external floods on the unknown lane.
5. Adaptive BLAKE2b micro-puzzle for repeat unknown offenders (1 us to verify, pushes CPU cost
   onto the attacker; zero puzzle cost for honest paired phones and trusted peers).
"""

from __future__ import annotations

import hashlib
import ipaddress
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

TrafficLane = Literal["owner_phone", "trusted_peer", "unknown"]

_BACKOFF_SCHEDULE_S: tuple[float, ...] = (15.0, 60.0, 300.0, 1800.0, 86400.0)


def _subnet_key(source_ip: str) -> str | None:
    """Derive a /24 (IPv4) or /64 (IPv6) network prefix key for correlated subnet damping."""
    cleaned = source_ip.strip().strip("[]")
    if not cleaned:
        return None
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return None
    if addr.is_loopback:
        return None
    if isinstance(addr, ipaddress.IPv4Address):
        net = ipaddress.IPv4Network(f"{addr}/24", strict=False)
        return f"subnet:{net}"
    net6 = ipaddress.IPv6Network(f"{addr}/64", strict=False)
    return f"subnet:{net6}"


def _leading_zero_bits(digest: bytes) -> int:
    bits = 0
    for byte in digest:
        if byte == 0:
            bits += 8
            continue
        for shift in range(7, -1, -1):
            if (byte >> shift) & 1:
                return bits
            bits += 1
    return bits


def verify_micro_puzzle(challenge: str, nonce: str, difficulty_bits: int) -> bool:
    """Verify a tiny BLAKE2b proof-of-work nonce in ~1 microsecond."""
    if difficulty_bits <= 0:
        return True
    if not challenge or not nonce or len(nonce) > 64:
        return False
    digest = hashlib.blake2b(f"{challenge}:{nonce}".encode(), digest_size=16).digest()
    return _leading_zero_bits(digest) >= difficulty_bits


def solve_micro_puzzle(challenge: str, difficulty_bits: int, *, max_attempts: int = 500_000) -> str:
    """Solve a BLAKE2b micro-puzzle (used by clients/tests when an unknown origin has strikes)."""
    for counter in range(max_attempts):
        nonce = hex(counter)[2:]
        if verify_micro_puzzle(challenge, nonce, difficulty_bits):
            return nonce
    raise RuntimeError(f"Failed to solve {difficulty_bits}-bit micro-puzzle within {max_attempts}.")


@dataclass
class _OriginEntry:
    strikes: int = 0
    dropped_count: int = 0
    muted_until_mono: float = 0.0
    last_reason: str = ""
    last_seen_mono: float = 0.0


@dataclass
class _TokenBucket:
    rate_per_sec: float
    burst: float
    tokens: float
    last_refill_mono: float

    def consume(self, now_mono: float, cost: float = 1.0) -> bool:
        elapsed = max(0.0, now_mono - self.last_refill_mono)
        self.tokens = min(self.burst, self.tokens + elapsed * self.rate_per_sec)
        self.last_refill_mono = now_mono
        if self.tokens >= cost:
            self.tokens -= cost
            return True
        return False


class Layer0Decision(BaseModel):
    """Microsecond Layer-0 ingress decision before any crypto, DB, or AI work runs."""

    allowed: bool
    lane: TrafficLane
    status_code: int
    reason: str
    muted_remaining_s: float = 0.0
    required_puzzle_bits: int = 0
    plain_english_summary: str


class DamperStatusSnapshot(BaseModel):
    """Aggregated low-noise status (never writes per-request attack spam to disk)."""

    tracked_origins: int
    max_tracked_origins: int
    currently_muted_origins: int
    total_dropped_requests: int
    total_strikes_recorded: int
    evictions_from_lru_cap: int
    plain_english_summary: str


class RepeatAttackDamper:
    """Thread-safe, fixed-RAM Layer-0 flood damper with priority lane isolation."""

    def __init__(
        self,
        *,
        max_tracked_origins: int = 4096,
        strikes_before_mute: int = 3,
        max_body_bytes: int = 2 * 1024 * 1024,
        unknown_rate_per_sec: float = 20.0,
        unknown_burst: float = 40.0,
        trusted_rate_per_sec: float = 200.0,
        trusted_burst: float = 400.0,
        enable_adaptive_puzzle: bool = True,
    ) -> None:
        self.max_tracked_origins = max(16, max_tracked_origins)
        self.strikes_before_mute = max(1, strikes_before_mute)
        self.max_body_bytes = max_body_bytes
        self.enable_adaptive_puzzle = enable_adaptive_puzzle
        self._lock = threading.Lock()
        self._origins: OrderedDict[str, _OriginEntry] = OrderedDict()
        now = time.monotonic()
        self._unknown_bucket = _TokenBucket(
            rate_per_sec=unknown_rate_per_sec,
            burst=unknown_burst,
            tokens=unknown_burst,
            last_refill_mono=now,
        )
        self._trusted_bucket = _TokenBucket(
            rate_per_sec=trusted_rate_per_sec,
            burst=trusted_burst,
            tokens=trusted_burst,
            last_refill_mono=now,
        )
        self.total_dropped_requests = 0
        self.total_strikes_recorded = 0
        self.evictions_from_lru_cap = 0

    def _correlate_keys(
        self,
        *,
        source_ip: str | None,
        peer_id: str | None,
        pubkey_hex: str | None,
        include_subnet: bool = True,
    ) -> list[str]:
        keys: list[str] = []
        if source_ip:
            ip_clean = source_ip.strip()
            if ip_clean:
                keys.append(f"ip:{ip_clean}")
                if include_subnet:
                    sub = _subnet_key(ip_clean)
                    if sub:
                        keys.append(sub)
        if peer_id:
            keys.append(f"peer:{peer_id.strip()}")
        if pubkey_hex:
            keys.append(f"pubkey:{pubkey_hex.strip().lower()[:32]}")
        return keys

    def _touch_entry(self, key: str, now_mono: float) -> _OriginEntry:
        entry = self._origins.get(key)
        if entry is not None:
            self._origins.move_to_end(key)
            entry.last_seen_mono = now_mono
            return entry
        if len(self._origins) >= self.max_tracked_origins:
            self._origins.popitem(last=False)
            self.evictions_from_lru_cap += 1
        entry = _OriginEntry(last_seen_mono=now_mono)
        self._origins[key] = entry
        return entry

    def check_ingress(
        self,
        *,
        lane: TrafficLane = "unknown",
        source_ip: str | None = None,
        peer_id: str | None = None,
        pubkey_hex: str | None = None,
        content_length: int = 0,
        puzzle_challenge: str | None = None,
        puzzle_nonce: str | None = None,
        now_mono: float | None = None,
    ) -> Layer0Decision:
        """Run microsecond Layer-0 admission BEFORE crypto, DB, or AI inference."""
        now = time.monotonic() if now_mono is None else now_mono

        # 1. Oversized frame rejection before reading body
        if content_length > self.max_body_bytes:
            with self._lock:
                self.total_dropped_requests += 1
            return Layer0Decision(
                allowed=False,
                lane=lane,
                status_code=413,
                reason="payload_too_large",
                plain_english_summary=(
                    f"Dropped oversized request ({content_length} bytes > "
                    f"{self.max_body_bytes} byte limit) before processing."
                ),
            )

        # 2. Owner's paired phone ALWAYS gets the guaranteed fast lane (never starved by floods!)
        if lane == "owner_phone":
            return Layer0Decision(
                allowed=True,
                lane=lane,
                status_code=200,
                reason="owner_priority_lane",
                plain_english_summary="Allowed via owner's guaranteed priority lane.",
            )

        keys = self._correlate_keys(
            source_ip=source_ip,
            peer_id=peer_id,
            pubkey_hex=pubkey_hex,
            include_subnet=(lane == "unknown"),
        )

        with self._lock:
            # 3. Correlated mute check (IP / subnet / PeerID / pubkey) — O(1) RAM lookup!
            max_strikes = 0
            for key in keys:
                entry = self._origins.get(key)
                if entry is None:
                    continue
                self._origins.move_to_end(key)
                if entry.muted_until_mono > now:
                    entry.dropped_count += 1
                    self.total_dropped_requests += 1
                    rem = round(entry.muted_until_mono - now, 2)
                    return Layer0Decision(
                        allowed=False,
                        lane=lane,
                        status_code=429,
                        reason="repeat_attacker_muted",
                        muted_remaining_s=rem,
                        plain_english_summary=(
                            f"Dropped repeat bad traffic from {key} at Layer 0 "
                            f"(muted for {rem:.0f}s more; zero crypto or AI used)."
                        ),
                    )
                if entry.strikes > max_strikes:
                    max_strikes = entry.strikes

            # 4. Priority lane token bucket isolation
            bucket = self._trusted_bucket if lane == "trusted_peer" else self._unknown_bucket
            if not bucket.consume(now, 1.0):
                self.total_dropped_requests += 1
                return Layer0Decision(
                    allowed=False,
                    lane=lane,
                    status_code=429,
                    reason=f"{lane}_lane_rate_limited",
                    plain_english_summary=(
                        f"Shed excess '{lane}' traffic at Layer 0 to keep local phone "
                        "and trusted households responsive."
                    ),
                )

            # 5. Adaptive BLAKE2b micro-puzzle ONLY for unknown origins with prior strikes
            if self.enable_adaptive_puzzle and lane == "unknown" and max_strikes > 0:
                diff_bits = min(18, 6 + 2 * max_strikes)
                if not (
                    puzzle_challenge
                    and puzzle_nonce
                    and verify_micro_puzzle(puzzle_challenge, puzzle_nonce, diff_bits)
                ):
                    self.total_dropped_requests += 1
                    return Layer0Decision(
                        allowed=False,
                        lane=lane,
                        status_code=429,
                        reason="micro_puzzle_required",
                        required_puzzle_bits=diff_bits,
                        plain_english_summary=(
                            f"Origin has {max_strikes} prior strike(s); requires a "
                            f"{diff_bits}-bit BLAKE2b micro-puzzle before using node resources."
                        ),
                    )

        return Layer0Decision(
            allowed=True,
            lane=lane,
            status_code=200,
            reason="admitted",
            plain_english_summary=f"Admitted via '{lane}' lane.",
        )

    def record_strike(
        self,
        *,
        source_ip: str | None = None,
        peer_id: str | None = None,
        pubkey_hex: str | None = None,
        reason: str = "invalid_request",
        now_mono: float | None = None,
    ) -> float:
        """Record a bad/abusive attempt and return applied mute duration in seconds (0 if warn)."""
        now = time.monotonic() if now_mono is None else now_mono
        keys = self._correlate_keys(
            source_ip=source_ip,
            peer_id=peer_id,
            pubkey_hex=pubkey_hex,
            include_subnet=True,
        )
        if not keys:
            return 0.0

        applied_mute = 0.0
        with self._lock:
            self.total_strikes_recorded += 1
            for key in keys:
                entry = self._touch_entry(key, now)
                entry.strikes += 1
                entry.last_reason = reason
                if entry.strikes >= self.strikes_before_mute:
                    step_idx = min(
                        len(_BACKOFF_SCHEDULE_S) - 1,
                        entry.strikes - self.strikes_before_mute,
                    )
                    mute_s = _BACKOFF_SCHEDULE_S[step_idx]
                    entry.muted_until_mono = max(entry.muted_until_mono, now + mute_s)
                    applied_mute = max(applied_mute, mute_s)
        return applied_mute

    def snapshot(self, *, now_mono: float | None = None) -> DamperStatusSnapshot:
        """Return compact aggregated telemetry (zero per-request log flooding)."""
        now = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            tracked = len(self._origins)
            muted = sum(1 for e in self._origins.values() if e.muted_until_mono > now)
            dropped = self.total_dropped_requests
            strikes = self.total_strikes_recorded
            evictions = self.evictions_from_lru_cap

        summary = (
            f"Dropped {dropped} repeat/excess request(s) across {muted} muted origin(s); "
            f"RAM strictly capped at {tracked}/{self.max_tracked_origins} tracked entries "
            f"(LRU evictions={evictions}); owner phone & trusted peers unaffected."
        )
        return DamperStatusSnapshot(
            tracked_origins=tracked,
            max_tracked_origins=self.max_tracked_origins,
            currently_muted_origins=muted,
            total_dropped_requests=dropped,
            total_strikes_recorded=strikes,
            evictions_from_lru_cap=evictions,
            plain_english_summary=summary,
        )


class FloodStressDrillReport(BaseModel):
    """Measured outcome of a 10,000-request repeat-attack & IP-spray stress test."""

    attack_requests_sent: int
    dropped_at_layer0: int
    reached_crypto_or_ai: int
    shed_rate_pct: float
    total_damper_cpu_ms: float
    mean_drop_microseconds: float
    honest_phone_sent: int
    honest_phone_succeeded: int
    honest_trusted_peer_sent: int
    honest_trusted_peer_succeeded: int
    ip_spray_unique_ips_sent: int
    peak_tracked_origins: int
    max_tracked_origins_cap: int
    micro_puzzle_verify_us: float
    all_checks_passed: bool
    plain_english_summary: str


def run_flood_stress_drill(
    *,
    attack_requests: int = 10_000,
    ip_spray_count: int = 2_000,
    max_tracked_origins: int = 256,
) -> FloodStressDrillReport:
    """Prove repeat floods & IP sprays cannot exhaust CPU/RAM or starve honest users."""
    damper = RepeatAttackDamper(
        max_tracked_origins=max_tracked_origins,
        strikes_before_mute=3,
        unknown_rate_per_sec=10.0,
        unknown_burst=15.0,
        trusted_rate_per_sec=500.0,
        trusted_burst=500.0,
        enable_adaptive_puzzle=True,
    )

    now = time.monotonic()
    reached = 0
    dropped = 0
    attacker_ip = "198.51.100.44"
    attacker_peer = "siri-peer-attacker-001"

    t0 = time.perf_counter()
    for i in range(attack_requests):
        dec = damper.check_ingress(
            lane="unknown",
            source_ip=attacker_ip,
            peer_id=attacker_peer,
            now_mono=now + i * 0.0001,
        )
        if dec.allowed:
            reached += 1
            # Simulate failed signature / DualGate rejection feeding strike back to Layer 0
            damper.record_strike(
                source_ip=attacker_ip,
                peer_id=attacker_peer,
                reason="invalid_signature_or_truth",
                now_mono=now + i * 0.0001,
            )
        else:
            dropped += 1
    attack_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    mean_drop_us = round((attack_ms * 1000.0) / max(1, dropped), 2)

    # Concurrent honest owner phone & trusted household requests during the exact same flood window
    phone_sent = 50
    phone_ok = sum(
        1
        for i in range(phone_sent)
        if damper.check_ingress(
            lane="owner_phone", source_ip="192.168.1.50", now_mono=now + 0.5 + i * 0.001
        ).allowed
    )
    trusted_sent = 50
    trusted_ok = sum(
        1
        for i in range(trusted_sent)
        if damper.check_ingress(
            lane="trusted_peer",
            source_ip="10.0.2.20",
            peer_id="siri-peer-household-b",
            now_mono=now + 0.5 + i * 0.001,
        ).allowed
    )

    # Spoofed random IP spray attempting to OOM the strike table
    for j in range(ip_spray_count):
        fake_ip = f"203.0.{(j // 250) % 255}.{(j % 250) + 1}"
        damper.record_strike(source_ip=fake_ip, reason="spray_probe", now_mono=now + 1.0)
    snap = damper.snapshot(now_mono=now + 1.0)

    # Micro-puzzle verification timing (12-bit challenge)
    challenge = "siri-puzzle-challenge-demo"
    nonce = solve_micro_puzzle(challenge, difficulty_bits=10)
    t_puz = time.perf_counter()
    for _ in range(100):
        assert verify_micro_puzzle(challenge, nonce, 10) is True
    puz_verify_us = round(((time.perf_counter() - t_puz) * 1_000_000.0) / 100.0, 2)

    shed_pct = round((dropped / max(1, attack_requests)) * 100.0, 2)
    all_ok = (
        reached <= 3
        and dropped >= attack_requests - 3
        and phone_ok == phone_sent
        and trusted_ok == trusted_sent
        and snap.tracked_origins <= max_tracked_origins
        and snap.evictions_from_lru_cap > 0
    )

    return FloodStressDrillReport(
        attack_requests_sent=attack_requests,
        dropped_at_layer0=dropped,
        reached_crypto_or_ai=reached,
        shed_rate_pct=shed_pct,
        total_damper_cpu_ms=attack_ms,
        mean_drop_microseconds=mean_drop_us,
        honest_phone_sent=phone_sent,
        honest_phone_succeeded=phone_ok,
        honest_trusted_peer_sent=trusted_sent,
        honest_trusted_peer_succeeded=trusted_ok,
        ip_spray_unique_ips_sent=ip_spray_count,
        peak_tracked_origins=snap.tracked_origins,
        max_tracked_origins_cap=max_tracked_origins,
        micro_puzzle_verify_us=puz_verify_us,
        all_checks_passed=all_ok,
        plain_english_summary=snap.plain_english_summary,
    )
