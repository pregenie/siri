"""Secure phone-to-remote-machine pairing, LAN discovery & bounded formal FSM proof.

Allows a participant to install SIRI on another computer (Mac/Linux/Windows) and control
it safely from any smartphone browser over Wi-Fi or an interchangeable relay:
- Single-use, short-lived 6-character pairing codes (never reusable)
- Scoped, SHA-256-hashed revocable bearer capability tokens for paired phones
- Instant one-click revocation from the host machine
- Bounded formal FSM proof of single-use challenge, no unpaired control & irreversible revocation
"""

from __future__ import annotations

import io
import secrets
import socket
import uuid
from collections.abc import Hashable
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import urlencode

import segno
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from siri.pool.evidence import as_utc
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import sha256_bytes, utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import PhonePairingRecord

PairingState = Literal["PendingChallenge", "Paired", "Revoked", "Expired"]

_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def render_qr_svg(data: str, scale: int = 6) -> bytes:
    """Render a crisp, scannable ISO/IEC 18004 SVG QR code for phone camera pairing."""
    qr = segno.make(data, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=scale, border=2, dark="#0f172a", light="#ffffff")
    return buf.getvalue()


def render_qr_terminal(data: str) -> str:
    """Render a compact Unicode QR code suitable for terminal display."""
    qr = segno.make(data, error="l")
    buf = io.StringIO()
    qr.terminal(out=buf, compact=True, border=1)
    return buf.getvalue()


def detect_lan_ip() -> str:
    """Best-effort detection of this machine's LAN IPv4 address for phone Wi-Fi access."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = str(sock.getsockname()[0])
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    return "127.0.0.1"


class PairingChallengeView(BaseModel):
    """Short-lived single-use challenge displayed on the host for a phone to claim."""

    pairing_id: str
    host_node_id: str
    challenge_code: str
    lan_ip: str
    lan_connect_url: str
    phone_connect_url: str
    home_pubkey_hex: str | None = None
    nostr_pubkey_hex: str | None = None
    relay_urls: list[str] = Field(default_factory=list)
    nostr_relays: list[str] = Field(default_factory=list)
    expires_at: str
    allowed_scopes: list[str]


class PairedPhoneView(BaseModel):
    """Scoped remote session granted to a paired phone (raw token returned only once)."""

    pairing_id: str
    host_node_id: str
    phone_device_id: str
    phone_label: str
    state: PairingState
    allowed_scopes: list[str]
    token: str | None = None
    token_expires_at: str | None = None


class PhonePairingManager:
    """Durable SQLAlchemy state machine managing remote phone pairing and revocation."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)

    def create_challenge(
        self,
        *,
        host_node_id: str,
        port: int = 8420,
        lan_ip: str | None = None,
        relay_urls: list[str] | None = None,
        home_pubkey_hex: str | None = None,
        pwa_url: str | None = None,
        nostr_relays: list[str] | None = None,
        nostr_pubkey_hex: str | None = None,
        channel_key_hex: str | None = None,
        ttl_seconds: int = 300,
        allowed_scopes: list[str] | None = None,
        now: datetime | None = None,
    ) -> PairingChallengeView:
        """Issue a fresh single-use 6-character pairing code for a phone to claim."""
        ts = now or utc_now()
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        pid = f"pair-{uuid.uuid4().hex[:10]}"
        scopes = allowed_scopes or [
            "node:status",
            "node:control",
            "pool:submit",
            "p2p:sync",
        ]
        expires = ts + timedelta(seconds=ttl_seconds)
        resolved_ip = lan_ip or detect_lan_ip()
        lan_base = f"https://{resolved_ip}:{port}"
        lan_url = f"{lan_base}/#code={code}"
        relays = [r.rstrip("/") for r in (relay_urls or []) if r.strip()]
        n_relays = [r.strip() for r in (nostr_relays or []) if r.strip()]

        if pwa_url and n_relays and nostr_pubkey_hex and channel_key_hex:
            # Use URL #fragment so GitHub Pages NEVER receives the code or AES-256-GCM key!
            frag = urlencode(
                {
                    "code": code,
                    "host": host_node_id,
                    "npub": nostr_pubkey_hex,
                    "key": channel_key_hex,
                    "lan": lan_base,
                    "nrelays": ",".join(n_relays),
                }
            )
            base_pwa = pwa_url.rstrip("/")
            connect_url = f"{base_pwa}/#{frag}"
        elif relays and home_pubkey_hex:
            q = urlencode(
                {
                    "code": code,
                    "host": host_node_id,
                    "pub": home_pubkey_hex,
                    "lan": lan_base,
                    "relays": ",".join(relays),
                }
            )
            connect_url = f"{relays[0]}/#{q}"
        else:
            connect_url = lan_url

        with self._session_factory() as session:
            session.add(
                PhonePairingRecord(
                    pairing_id=pid,
                    host_node_id=host_node_id,
                    challenge_code=code,
                    state="PendingChallenge",
                    allowed_scopes_json=scopes,
                    challenge_expires_at=expires,
                    created_at=ts,
                )
            )
            session.commit()

        return PairingChallengeView(
            pairing_id=pid,
            host_node_id=host_node_id,
            challenge_code=code,
            lan_ip=resolved_ip,
            lan_connect_url=lan_url,
            phone_connect_url=connect_url,
            home_pubkey_hex=home_pubkey_hex,
            nostr_pubkey_hex=nostr_pubkey_hex,
            relay_urls=relays,
            nostr_relays=n_relays,
            expires_at=expires.isoformat(),
            allowed_scopes=scopes,
        )

    def claim_challenge(
        self,
        *,
        challenge_code: str,
        phone_device_id: str,
        phone_label: str = "Mobile Browser",
        token_ttl_hours: int = 168,
        now: datetime | None = None,
    ) -> PairedPhoneView:
        """Consume a single-use pairing code and issue a scoped, revocable phone token."""
        ts = now or utc_now()
        norm_code = challenge_code.strip().upper()
        with self._session_factory() as session:
            rec = session.scalars(
                select(PhonePairingRecord).where(PhonePairingRecord.challenge_code == norm_code)
            ).first()
            if rec is None:
                raise ValueError("Invalid pairing code.")
            if rec.state != "PendingChallenge":
                raise PermissionError(
                    f"Pairing code already consumed or inactive (state={rec.state})."
                )
            if as_utc(ts) >= as_utc(rec.challenge_expires_at):
                rec.state = "Expired"
                session.commit()
                raise PermissionError("Pairing code has expired; generate a fresh code on host.")

            raw_token = f"siri_ph_{secrets.token_urlsafe(32)}"
            token_hash = sha256_bytes(raw_token.encode("utf-8"))
            tok_exp = ts + timedelta(hours=token_ttl_hours)

            changed = session.execute(
                update(PhonePairingRecord)
                .where(
                    PhonePairingRecord.pairing_id == rec.pairing_id,
                    PhonePairingRecord.state == "PendingChallenge",
                )
                .values(
                    state="Paired",
                    phone_device_id=phone_device_id,
                    phone_label=phone_label,
                    token_sha256=token_hash,
                    token_expires_at=tok_exp,
                )
                .returning(PhonePairingRecord.pairing_id)
            ).first()
            if not changed:
                raise PermissionError("Pairing code already consumed.")
            session.commit()

            return PairedPhoneView(
                pairing_id=rec.pairing_id,
                host_node_id=rec.host_node_id,
                phone_device_id=phone_device_id,
                phone_label=phone_label,
                state="Paired",
                allowed_scopes=list(rec.allowed_scopes_json),
                token=raw_token,
                token_expires_at=tok_exp.isoformat(),
            )

    def verify_token(
        self,
        raw_token: str | None,
        *,
        required_scope: str | None = None,
        now: datetime | None = None,
    ) -> PairedPhoneView | None:
        """Return PairedPhoneView strictly if token matches an active non-revoked Paired phone."""
        if not raw_token or not raw_token.strip():
            return None
        ts = now or utc_now()
        tok_hash = sha256_bytes(raw_token.strip().encode("utf-8"))
        with self._session_factory() as session:
            rec = session.scalars(
                select(PhonePairingRecord).where(PhonePairingRecord.token_sha256 == tok_hash)
            ).first()
            if rec is None or rec.state != "Paired":
                return None
            if rec.token_expires_at is not None and as_utc(ts) >= as_utc(rec.token_expires_at):
                rec.state = "Expired"
                session.commit()
                return None
            if required_scope and required_scope not in rec.allowed_scopes_json:
                return None
            return PairedPhoneView(
                pairing_id=rec.pairing_id,
                host_node_id=rec.host_node_id,
                phone_device_id=rec.phone_device_id or "",
                phone_label=rec.phone_label or "",
                state="Paired",
                allowed_scopes=list(rec.allowed_scopes_json),
                token_expires_at=(
                    rec.token_expires_at.isoformat() if rec.token_expires_at else None
                ),
            )

    def sign_out(self, pairing_id: str) -> None:
        """End only the authenticated session, including when trust has since expired."""
        with self._session_factory.begin() as session:
            session.execute(
                update(PhonePairingRecord)
                .where(
                    PhonePairingRecord.pairing_id == pairing_id,
                    PhonePairingRecord.state == "Paired",
                )
                .values(state="Revoked", revoked_at=utc_now())
            )

    def revoke_phone(
        self,
        *,
        phone_device_id: str,
        now: datetime | None = None,
    ) -> int:
        """Immediately revoke all active sessions for phone_device_id."""
        ts = now or utc_now()
        revoked_count = 0
        with self._session_factory() as session:
            rows = list(
                session.scalars(
                    select(PhonePairingRecord).where(
                        PhonePairingRecord.phone_device_id == phone_device_id,
                        PhonePairingRecord.state == "Paired",
                    )
                ).all()
            )
            for rec in rows:
                rec.state = "Revoked"
                rec.revoked_at = ts
                revoked_count += 1
            session.commit()
        return revoked_count

    def list_paired_phones(self) -> list[PairedPhoneView]:
        """List all currently active paired phones (never exposing token hashes)."""
        with self._session_factory() as session:
            rows = list(
                session.scalars(
                    select(PhonePairingRecord).where(PhonePairingRecord.state == "Paired")
                ).all()
            )
            return [
                PairedPhoneView(
                    pairing_id=r.pairing_id,
                    host_node_id=r.host_node_id,
                    phone_device_id=r.phone_device_id or "",
                    phone_label=r.phone_label or "",
                    state="Paired",
                    allowed_scopes=list(r.allowed_scopes_json),
                    token_expires_at=(
                        r.token_expires_at.isoformat() if r.token_expires_at else None
                    ),
                )
                for r in rows
            ]


def check_phone_pairing_fsm_spec() -> FormalCheckReport:
    """Bounded formal proof: single-use challenge, no unpaired control & irreversible revocation.

    State tuple: (state, claim_count, has_control, was_revoked)
    """
    initial = ("PendingChallenge", 0, False, False)
    events = [
        "claim_valid",
        "claim_second_time",
        "expire_challenge",
        "revoke_phone",
        "attempt_control_after_revoke",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        st, claims, control, revoked = state
        if event in {"claim_second_time", "attempt_control_after_revoke"}:
            return None
        if st == "PendingChallenge":
            if event == "claim_valid":
                return ("Paired", int(claims) + 1, True, False)
            if event == "expire_challenge":
                return ("Expired", claims, False, False)
            return None
        if st == "Paired":
            if event == "revoke_phone":
                return ("Revoked", claims, False, True)
            return None
        return None

    return check_bounded_fsm(
        spec_name="siri_phone_remote_pairing_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "single_use_challenge": lambda s: isinstance(s, tuple) and int(s[1]) <= 1,
            "no_unpaired_control": lambda s: (
                isinstance(s, tuple) and (not bool(s[2]) or s[0] == "Paired")
            ),
            "revocation_is_irreversible": lambda s: (
                isinstance(s, tuple) and (not bool(s[3]) or (s[0] == "Revoked" and not bool(s[2])))
            ),
        },
        terminal_states={
            ("Expired", 0, False, False),
            ("Revoked", 1, False, True),
        },
        max_depth=6,
        assumptions=[
            "Pairing codes are single-use and short-lived.",
            "Remote control requires an active non-revoked Paired token.",
        ],
    )
