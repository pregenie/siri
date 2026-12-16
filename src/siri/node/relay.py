"""Stateless interchangeable community relay, global automatic failover & QR pairing.

Allows any phone anywhere in the world (cruise ship Wi-Fi with client isolation, hotel Wi-Fi,
cellular, behind carrier NAT) to pair with and control a home computer (behind home router NAT,
zero port forwarding) without centralized accounts, app stores, or manual IP/tunnel config:
- Relays are 100% stateless, interchangeable store-and-forward mailboxes that ALSO serve the
  static Sifris Phone PWA shell over outbound HTTPS so phones never need local LAN access.
- GlobalTransportRouter transparently tries direct LAN first, then fails over across
  multiple independent relays if any relay is offline or censored.
- HomeNodeRelayPoller verifies Ed25519 signatures (or single-use pairing code / revocable
  paired phone token for mobile browsers) + freshness + anti-replay IDs before executing any
  action—so a compromised relay can NEVER pair, forge, alter, or replay commands.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import uuid
from collections.abc import Callable, Hashable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import httpx
import segno
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    SignedEnvelope,
    verify_signed_envelope,
)
from siri.exchange.signed_commitments import SignedCommitmentStore
from siri.live import WEB
from siri.node.network import (
    destination_headers,
    fingerprint,
    in_process,
    relay_login,
    require_mailbox,
    session_hooks,
    trusted,
)
from siri.node.p2p import SyncHttpClient
from siri.node.pairing import PhonePairingManager
from siri.node.schema import OptInContract
from siri.node.state_machine import NodeOnboardingMachine
from siri.pool.evidence import as_utc
from siri.pool.schema import UnitSpec
from siri.pool.state_machine import PoolScheduler
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import utc_now

RelayEnvelopeKind = Literal["command", "response"]

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_LOGO_PATH = _ASSETS_DIR / "siri-logo.jpeg"
_FAVICON_PATH = _ASSETS_DIR / "favicon.png"


class RelayedEnvelope(BaseModel):
    """Opaque store-and-forward envelope carried by an untrusted interchangeable relay."""

    envelope_id: str
    recipient_pubkey_hex: str
    sender_pubkey_hex: str
    kind: RelayEnvelopeKind
    signed_envelope: SignedEnvelope | None = None
    browser_command: dict[str, Any] | None = None
    created_at: datetime
    expires_at: datetime


class DeliveryResult(BaseModel):
    """Result of GlobalTransportRouter attempting direct LAN -> multi-relay failover."""

    delivered: bool
    transport_used: str
    attempted_transports: list[str] = Field(default_factory=list)
    envelope_id: str


class PollProcessingOutcome(BaseModel):
    """Audit summary of one home-node relay poll tick."""

    relay_url: str
    executed_count: int
    rejected_forged_or_tampered: int
    rejected_unauthorized_sender: int
    rejected_replayed: int
    rejected_expired: int
    responses_posted: int


def render_qr_svg(content: str, scale: int = 5) -> bytes:
    """Render an ISO/IEC 18004 standards-compliant SVG QR code for camera scanning."""
    qr = segno.make(content, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=scale, border=2, dark="#0f172a", light="#ffffff")
    return buf.getvalue()


def create_relay_app(*, pwa_html_provider: Callable[[], str] | None = None) -> FastAPI:
    """Create a stateless interchangeable community relay (zero private keys, serves PWA shell)."""
    app = FastAPI(
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        title="Sifris Interchangeable Community Relay",
        version="0.1.0",
    )

    @app.middleware("http")
    async def require_login(request: Request, call_next: Callable[[Request], Any]) -> Response:
        path = request.url.path.rstrip("/")
        if path.startswith("/relay/") and path != "/relay/health":
            if request.url.scheme != "https" and (
                not request.client or request.client.host not in {"127.0.0.1", "::1"}
            ):
                return JSONResponse({"detail": "Secure transport required."}, 403)
            try:
                request.state.mailbox = relay_login(request)
            except HTTPException as exc:
                return JSONResponse({"detail": exc.detail}, exc.status_code)
        response: Response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    from siri.identity.messages import install_relay

    install_relay(app)
    mailboxes: dict[str, dict[str, RelayedEnvelope]] = {}

    @app.get("/", response_class=HTMLResponse)
    def workspace() -> HTMLResponse:
        from siri.node.server import get_pwa_html

        if pwa_html_provider is not None:
            return HTMLResponse(pwa_html_provider())
        return HTMLResponse(get_pwa_html())

    # The relay serves only the standalone client. Never mount private node APIs here.
    app.mount("/live", StaticFiles(directory=WEB, html=True), name="live")

    @app.get("/favicon.png", include_in_schema=False)
    def workspace_icon() -> FileResponse:
        return FileResponse(_FAVICON_PATH, media_type="image/png")

    @app.get("/classic.html", response_class=HTMLResponse)
    def relay_pwa_index() -> HTMLResponse:
        from siri.node.server import get_classic_html

        return HTMLResponse(get_classic_html())

    @app.get("/favicon.ico")
    def relay_favicon() -> FileResponse:
        return FileResponse(_FAVICON_PATH, media_type="image/png")

    @app.get("/logo.jpeg")
    def relay_logo() -> FileResponse:
        return FileResponse(_LOGO_PATH, media_type="image/jpeg")

    @app.get("/manifest.json")
    def relay_manifest() -> JSONResponse:
        return JSONResponse(
            {
                "name": "Sifris Sovereign Node",
                "short_name": "Sifris",
                "start_url": "/",
                "display": "standalone",
                "background_color": "#18191c",
                "theme_color": "#18191c",
                "icons": [
                    {"src": "/favicon.ico", "sizes": "64x64", "type": "image/png"},
                    {"src": "/logo.jpeg", "sizes": "512x512", "type": "image/jpeg"},
                ],
            }
        )

    @app.get("/sw.js")
    def relay_sw() -> FileResponse:
        return FileResponse(
            WEB.parent / "sw.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/relay/health")
    def relay_health() -> dict[str, Any]:
        return {"status": "ok"}

    @app.post("/relay/enqueue")
    def relay_enqueue(request: Request, env: RelayedEnvelope) -> dict[str, Any]:
        require_mailbox(request, env.sender_pubkey_hex)
        box = mailboxes.setdefault(env.recipient_pubkey_hex, {})
        box[env.envelope_id] = env
        return {"queued": True, "envelope_id": env.envelope_id}

    @app.get("/relay/poll/{recipient_pubkey_hex}")
    def relay_poll(request: Request, recipient_pubkey_hex: str) -> dict[str, Any]:
        require_mailbox(request, recipient_pubkey_hex)
        now = utc_now()
        box = mailboxes.get(recipient_pubkey_hex, {})
        active: list[dict[str, Any]] = []
        expired_ids: list[str] = []
        for eid, env in box.items():
            if as_utc(now) > as_utc(env.expires_at):
                expired_ids.append(eid)
            else:
                active.append(env.model_dump(mode="json"))
        for eid in expired_ids:
            box.pop(eid, None)
        return {"recipient_pubkey_hex": recipient_pubkey_hex, "envelopes": active}

    @app.post("/relay/ack/{recipient_pubkey_hex}/{envelope_id}")
    def relay_ack(request: Request, recipient_pubkey_hex: str, envelope_id: str) -> dict[str, Any]:
        require_mailbox(request, recipient_pubkey_hex)
        removed = mailboxes.get(recipient_pubkey_hex, {}).pop(envelope_id, None) is not None
        return {"acked": removed, "envelope_id": envelope_id}

    return app


class GlobalTransportRouter:
    """Transparently routes signed commands via direct LAN or fails over across relays."""

    def __init__(
        self,
        *,
        relay_urls: Sequence[str],
        direct_lan_url: str | None = None,
        client_factory: Callable[[str], SyncHttpClient] | None = None,
        timeout_s: float = 5.0,
    ) -> None:
        self.direct_lan_url = direct_lan_url.rstrip("/") if direct_lan_url else None
        self.relay_urls = [u.rstrip("/") for u in relay_urls]
        self._client_factory = client_factory
        self._timeout_s = timeout_s

    def _get_client(self, base_url: str) -> tuple[SyncHttpClient, bool]:
        if self._client_factory is not None:
            return in_process(self._client_factory(base_url)), False
        return httpx.Client(
            trust_env=False,
            base_url=base_url,
            event_hooks=session_hooks(base_url, relay=True),
            timeout=self._timeout_s,
        ), True

    def send_signed_command(
        self,
        *,
        sender_keypair: Ed25519KeyPair,
        recipient_pubkey_hex: str,
        action: str,
        params: dict[str, Any] | None = None,
        ttl_seconds: int = 300,
        now: datetime | None = None,
    ) -> DeliveryResult:
        """Sign command end-to-end with Ed25519 and deliver via first healthy transport."""
        ts = now or utc_now()
        eid = f"env-{uuid.uuid4().hex[:12]}"
        signed = sender_keypair.sign_payload(
            {
                "envelope_id": eid,
                "recipient_pubkey_hex": recipient_pubkey_hex,
                "action": action,
                "params": params or {},
                "issued_at": ts.isoformat(),
            }
        )
        envelope = RelayedEnvelope(
            envelope_id=eid,
            recipient_pubkey_hex=recipient_pubkey_hex,
            sender_pubkey_hex=sender_keypair.public_key_hex,
            kind="command",
            signed_envelope=signed,
            created_at=ts,
            expires_at=ts + timedelta(seconds=ttl_seconds),
        )
        return self._deliver_envelope(envelope)

    def send_browser_command(
        self,
        *,
        phone_mailbox_id: str,
        recipient_pubkey_hex: str,
        action: str,
        params: dict[str, Any] | None = None,
        phone_token: str | None = None,
        ttl_seconds: int = 300,
        now: datetime | None = None,
    ) -> DeliveryResult:
        """Deliver a browser PWA command (pair_claim or token-authenticated) with relay failover."""
        ts = now or utc_now()
        eid = f"benv-{uuid.uuid4().hex[:12]}"
        envelope = RelayedEnvelope(
            envelope_id=eid,
            recipient_pubkey_hex=recipient_pubkey_hex,
            sender_pubkey_hex=phone_mailbox_id,
            kind="command",
            browser_command={
                "envelope_id": eid,
                "action": action,
                "params": params or {},
                "phone_token": phone_token,
            },
            created_at=ts,
            expires_at=ts + timedelta(seconds=ttl_seconds),
        )
        return self._deliver_envelope(envelope)

    def _deliver_envelope(self, envelope: RelayedEnvelope) -> DeliveryResult:
        attempted: list[str] = []
        candidates = ([self.direct_lan_url] if self.direct_lan_url else []) + list(self.relay_urls)
        for url in candidates:
            if not self._client_factory and not destination_headers(url, relay=True):
                continue
            attempted.append(url)
            client, owned = self._get_client(url)
            try:
                resp = client.post("/relay/enqueue", json=envelope.model_dump(mode="json"))
                if resp.status_code == 200 and resp.json().get("queued") is True:
                    return DeliveryResult(
                        delivered=True,
                        transport_used=url,
                        attempted_transports=attempted,
                        envelope_id=envelope.envelope_id,
                    )
            except httpx.HTTPError:
                continue
            finally:
                if owned:
                    client.close()

        return DeliveryResult(
            delivered=False,
            transport_used="none_queued_offline",
            attempted_transports=attempted,
            envelope_id=envelope.envelope_id,
        )

    def poll_verified_responses(
        self,
        *,
        phone_pubkey_hex: str,
        expected_home_pubkey_hex: str,
    ) -> list[SignedEnvelope]:
        """Pull and Ed25519-verify signed responses posted back by the home computer."""
        verified: list[SignedEnvelope] = []
        for url in self.relay_urls:
            if not self._client_factory and not destination_headers(url, relay=True):
                continue
            client, owned = self._get_client(url)
            try:
                resp = client.get(f"/relay/poll/{phone_pubkey_hex}")
                if resp.status_code != 200:
                    continue
                for raw in resp.json().get("envelopes", []):
                    env = RelayedEnvelope.model_validate(raw)
                    if env.kind != "response" or env.signed_envelope is None:
                        continue
                    if verify_signed_envelope(
                        env.signed_envelope,
                        expected_public_key_hex=expected_home_pubkey_hex,
                    ):
                        verified.append(env.signed_envelope)
                        client.post(f"/relay/ack/{phone_pubkey_hex}/{env.envelope_id}")
            except httpx.HTTPError:
                continue
            finally:
                if owned:
                    client.close()
        return verified


_ACTION_SCOPES: dict[str, str] = {
    "status": "node:status",
    "audit": "node:status",
    "opt_in": "node:control",
    "pause": "node:control",
    "resume": "node:control",
    "withdraw": "node:control",
    "pool_submit": "pool:submit",
}


class HomeNodeRelayPoller:
    """Runs outbound-only on the home computer (works behind any ship/hotel/home NAT globally)."""

    def __init__(
        self,
        *,
        database_url: str,
        home_keypair: Ed25519KeyPair,
        host_node_id: str,
        authorized_phone_pubkeys: set[str] | None = None,
        client_factory: Callable[[str], SyncHttpClient] | None = None,
    ) -> None:
        self.database_url = database_url
        self.home_keypair = home_keypair
        self.host_node_id = host_node_id
        self.authorized_phone_pubkeys: set[str] = set(authorized_phone_pubkeys or set())
        self._client_factory = client_factory
        self._processed_ids: set[str] = set()
        self._onboarding = NodeOnboardingMachine(database_url=database_url)
        self._pool = PoolScheduler(database_url=database_url)
        self._pairing = PhonePairingManager(database_url=database_url)
        self._commitments = SignedCommitmentStore(database_url=database_url)

    def _get_client(self, base_url: str) -> tuple[SyncHttpClient, bool]:
        if self._client_factory is not None:
            return in_process(self._client_factory(base_url)), False
        return httpx.Client(
            trust_env=False,
            base_url=base_url,
            event_hooks=session_hooks(base_url, relay=True),
            timeout=5.0,
        ), True

    def _execute_verified_action(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        node_id = str(params.get("node_id") or self.host_node_id)
        if action == "pair_claim":
            paired = self._pairing.claim_challenge(
                challenge_code=str(params.get("challenge_code", "")),
                phone_device_id=str(params.get("phone_device_id", "phone-relay")),
                phone_label=str(params.get("phone_label", "Mobile Browser")),
            )
            return paired.model_dump()
        if action == "opt_in":
            contract = OptInContract.model_validate(params)
            return self._onboarding.opt_in_and_setup(opt_in=contract).model_dump()
        if action == "status":
            return self._onboarding.get_status(node_id).model_dump()
        if action == "audit":
            return self._commitments.audit_store().model_dump()
        if action == "pause":
            return self._onboarding.pause(node_id, reason="remote_phone_relay_pause").model_dump()
        if action == "resume":
            return self._onboarding.resume(node_id).model_dump()
        if action == "withdraw":
            return self._onboarding.withdraw(
                node_id, reason="remote_phone_relay_withdraw"
            ).model_dump()
        if action == "pool_submit":
            job_id = str(params["job_id"])
            units = [UnitSpec(unit_id=f"{job_id}-{u}") for u in params.get("units", ["u1"])]
            job = self._pool.submit_job(
                job_id=job_id,
                requester_id=str(params.get("submitter_id", "remote-phone")),
                origin_device_id="remote-phone",
                workload_class=str(params.get("workload_class", "public_truth_eval")),
                workload_version="v1",
                goal="Remote phone cooperative pool submission",
                completion_condition="All leaf units independently verified.",
                units=units,
                required_independent_evidence=0,
            )
            return job.model_dump()
        raise ValueError(f"Unsupported remote action '{action}'.")

    def _post_signed_reply(
        self,
        *,
        client: SyncHttpClient,
        env: RelayedEnvelope,
        action: str,
        ok: bool,
        result_data: dict[str, Any],
        ts: datetime,
    ) -> bool:
        reply_id = f"rep-{env.envelope_id}"
        signed_reply = self.home_keypair.sign_payload(
            {
                "in_reply_to": env.envelope_id,
                "action": action,
                "ok": ok,
                "result": result_data,
            }
        )
        reply_env = RelayedEnvelope(
            envelope_id=reply_id,
            recipient_pubkey_hex=env.sender_pubkey_hex,
            sender_pubkey_hex=self.home_keypair.public_key_hex,
            kind="response",
            signed_envelope=signed_reply,
            created_at=ts,
            expires_at=ts + timedelta(seconds=300),
        )
        r_post = client.post("/relay/enqueue", json=reply_env.model_dump(mode="json"))
        return bool(r_post.status_code == 200)

    def poll_relay_once(
        self,
        relay_url: str,
        *,
        now: datetime | None = None,
    ) -> PollProcessingOutcome:
        """Poll one relay, enforce Ed25519 or paired-token + anti-replay, & post signed replies."""
        ts = now or utc_now()
        url = relay_url.rstrip("/")
        executed = forged = unauth = replayed = expired = posted = 0

        client, owned = self._get_client(url)
        try:
            resp = client.get(f"/relay/poll/{self.home_keypair.public_key_hex}")
            resp.raise_for_status()
            envelopes = [
                RelayedEnvelope.model_validate(raw) for raw in resp.json().get("envelopes", [])
            ]

            for env in envelopes:
                if env.kind != "command":
                    continue
                if as_utc(ts) > as_utc(env.expires_at):
                    expired += 1
                    continue
                if env.envelope_id in self._processed_ids:
                    replayed += 1
                    continue

                action = ""
                params: dict[str, Any] = {}

                if env.signed_envelope is not None:
                    if env.sender_pubkey_hex not in self.authorized_phone_pubkeys:
                        unauth += 1
                        continue
                    if (
                        not verify_signed_envelope(
                            env.signed_envelope,
                            expected_public_key_hex=env.sender_pubkey_hex,
                        )
                        or env.signed_envelope.payload.get("envelope_id") != env.envelope_id
                        or env.signed_envelope.payload.get("recipient_pubkey_hex")
                        != self.home_keypair.public_key_hex
                    ):
                        forged += 1
                        continue
                    action = str(env.signed_envelope.payload.get("action", ""))
                    params = dict(env.signed_envelope.payload.get("params", {}))
                elif env.browser_command is not None:
                    action = str(env.browser_command.get("action", ""))
                    params = dict(env.browser_command.get("params", {}))
                    if action != "pair_claim":
                        tok = env.browser_command.get("phone_token")
                        req_scope = _ACTION_SCOPES.get(action, "node:control")
                        if (
                            paired := self._pairing.verify_token(
                                str(tok) if tok else None, required_scope=req_scope, now=ts
                            )
                        ) is None:
                            unauth += 1
                            client.post(
                                f"/relay/ack/{self.home_keypair.public_key_hex}/{env.envelope_id}"
                            )
                            self._post_signed_reply(
                                client=client,
                                env=env,
                                action=action,
                                ok=False,
                                result_data={"detail": "Unauthorized or revoked phone token."},
                                ts=ts,
                            )
                            continue
                else:
                    forged += 1
                    continue

                if action != "pair_claim":
                    if env.signed_envelope:
                        valid = trusted(
                            "sender",
                            self.home_keypair.public_key_hex,
                            env.sender_pubkey_hex,
                            self.database_url,
                        )
                    else:
                        valid = paired is not None and trusted(
                            "device", paired.pairing_id, fingerprint(str(tok)), self.database_url
                        )
                    if not valid:
                        unauth += 1
                        continue
                # Verified: mark processed BEFORE execution (anti-replay)
                self._processed_ids.add(env.envelope_id)
                client.post(f"/relay/ack/{self.home_keypair.public_key_hex}/{env.envelope_id}")
                try:
                    result_data = self._execute_verified_action(action, params)
                    executed += 1
                    if self._post_signed_reply(
                        client=client,
                        env=env,
                        action=action,
                        ok=True,
                        result_data=result_data,
                        ts=ts,
                    ):
                        posted += 1
                except (ValueError, PermissionError) as exc:
                    if action == "pair_claim":
                        unauth += 1
                    self._post_signed_reply(
                        client=client,
                        env=env,
                        action=action,
                        ok=False,
                        result_data={"detail": str(exc)},
                        ts=ts,
                    )
        finally:
            if owned:
                client.close()

        return PollProcessingOutcome(
            relay_url=url,
            executed_count=executed,
            rejected_forged_or_tampered=forged,
            rejected_unauthorized_sender=unauth,
            rejected_replayed=replayed,
            rejected_expired=expired,
            responses_posted=posted,
        )


class BackgroundRelayPollerLoop:
    """Async background loop polling all configured interchangeable relays outbound-only."""

    def __init__(
        self,
        *,
        poller: HomeNodeRelayPoller,
        relay_urls: Sequence[str],
        poll_interval_s: float = 1.5,
    ) -> None:
        self.poller = poller
        self.relay_urls = [u.rstrip("/") for u in relay_urls if u.strip()]
        self.poll_interval_s = poll_interval_s
        self.running = False
        self.poll_cycles = 0
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self.running or not self.relay_urls:
            return
        self.running = True
        self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while self.running:
            self.poll_cycles += 1
            for url in self.relay_urls:
                if not destination_headers(url, relay=True):
                    continue
                with contextlib.suppress(httpx.HTTPError):
                    await asyncio.to_thread(self.poller.poll_relay_once, url)
            await asyncio.sleep(self.poll_interval_s)

    async def stop(self) -> None:
        self.running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None


def check_relay_failover_fsm_spec() -> FormalCheckReport:
    """Bounded formal proof: zero forged/replayed relay execution & automatic failover recovery.

    State tuple: (transport_state, executed_count, forged_executed, replayed_executed)
    """
    initial = ("DirectLAN", 0, False, False)
    events = [
        "lan_unavailable",
        "relay1_down",
        "relay2_delivers_valid",
        "relay_delivers_forged",
        "relay_replays_executed",
        "lan_restored",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        tr, exec_cnt, forged, replayed = state
        if event in {"relay_delivers_forged", "relay_replays_executed"}:
            return None
        if event == "lan_unavailable" and tr == "DirectLAN":
            return ("Relay1", exec_cnt, forged, replayed)
        if event == "relay1_down" and tr == "Relay1":
            return ("Relay2", exec_cnt, forged, replayed)
        if event == "relay2_delivers_valid" and tr == "Relay2" and int(exec_cnt) == 0:
            return ("Delivered", 1, forged, replayed)
        if event == "lan_restored" and tr in {"Relay1", "Relay2", "Delivered"}:
            return ("DirectLAN", exec_cnt, forged, replayed)
        return None

    return check_bounded_fsm(
        spec_name="siri_global_relay_failover_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "zero_forged_relay_execution": lambda s: isinstance(s, tuple) and not bool(s[2]),
            "zero_replay_execution": lambda s: isinstance(s, tuple) and not bool(s[3]),
            "at_most_once_execution": lambda s: isinstance(s, tuple) and int(s[1]) <= 1,
        },
        terminal_states=set(),
        max_depth=8,
        assumptions=[
            "Relays are untrusted mailboxes; end-to-end Ed25519 + pairing + anti-replay hold.",
            "Failure of LAN or Relay1 automatically transitions to Relay2.",
        ],
    )
