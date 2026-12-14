"""FastAPI local node & zero-setup mobile-ready PWA Opt-In UI."""

from __future__ import annotations

import csv
import io
import json
import secrets
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from siri.crypto_gate import participation as gate
from siri.crypto_gate.exclusion import (
    ActorCategory,
    InsufficientExclusionProofError,
    ProvenActorExcludedError,
    ProvenExclusionRegistry,
    ViolationKind,
)
from siri.crypto_gate.primitives import Ed25519KeyPair, SignedEnvelope, verify_signed_envelope
from siri.crypto_gate.schema import TrustProfile
from siri.exchange.catalog import (
    CommunityCatalogAndNegotiation,
    NegotiationRuleError,
    OfferCategory,
    SettlementMode,
)
from siri.exchange.exposure_policy import ExposureGateViolation, ExposureTierPolicy
from siri.exchange.reciprocal_settlement import (
    FractionalLendingViolation,
    InsufficientUnreservedCapacityError,
)
from siri.exchange.signed_commitments import (
    CommitmentIntegrityViolation,
    SignedCommitmentStore,
    SignedExchangeRecord,
)
from siri.exchange.siri_credits import (
    CreditIntegrityViolation,
    SiriCreditsLedger,
)
from siri.exchange.state_machine import UsuryGuardViolation
from siri.exchange.value import Acceptance, Attestation, Fund, Order, reference
from siri.live import api as live_api
from siri.live.generation import StreamFn
from siri.node.artifacts import ContentAddressedArtifactStore
from siri.node.daemon import (
    BackgroundConditionMonitor,
    build_background_service_manifest,
    probe_live_host_conditions,
)
from siri.node.mesh import (
    PeerAddressBook,
    PeerRecord,
    ReplicatedExperimentLedger,
    ReplicatedExperimentState,
    create_household_invitation,
    create_signed_peer_record,
    derive_peer_id,
)
from siri.node.nostr_transport import (
    BackgroundNostrBridgeLoop,
    NostrHomeNodeBridge,
    NostrKeyPair,
)
from siri.node.p2p import pull_and_sync_from_peer
from siri.node.pairing import PhonePairingManager, detect_lan_ip
from siri.node.platforms import PlatformRegistry, probe_local_platform
from siri.node.recovery import (
    DeviceRecoveryMachine,
    EncryptedRecoveryKit,
    RecoveryAuthenticationError,
    export_encrypted_recovery_kit,
    restore_from_recovery_kit,
)
from siri.node.relay import (
    BackgroundRelayPollerLoop,
    HomeNodeRelayPoller,
    render_qr_svg,
)
from siri.node.schema import DeviceConditionSnapshot, OptInContract
from siri.node.state_machine import NodeOnboardingMachine, check_node_onboarding_fsm_spec
from siri.pool.schema import EvidenceVerdict, HardwareClass, StandingPolicy, UnitSpec
from siri.pool.state_machine import PoolScheduler
from siri.pool.telemetry import (
    ResourceMeasurements,
    build_quarter_end_summary,
    compute_scheduler_job_telemetry,
)
from siri.release.bundle import (
    BundleIntegrityViolation,
    SignedReleaseBundle,
    import_verified_bundle_into_controller,
    verify_signed_release_bundle,
)
from siri.release.state_machine import ReleaseController
from siri.storage.database import create_session_factory
from siri.storage.models import NodeInstanceRecord, ProvenExclusionRecord


class PeerRecordsPayload(BaseModel):
    """Blockchain-free batch of signed commitments, receipts, and offsets exchanged over P2P."""

    records: list[SignedExchangeRecord] = Field(default_factory=list)


class PeerPullRequest(BaseModel):
    """Request to pull and verify signed agreements from another SIRI node URL."""

    peer_url: str
    participant_id: str | None = None


class PoolJobSubmitRequest(BaseModel):
    """Phone/browser job submission into the cooperative compute pool."""

    job_id: str
    submitter_id: str
    origin_device_id: str | None = None
    workload_class: str = "public_truth_eval"
    workload_version: str = "v1"
    goal: str | None = None
    completion_condition: str = "All leaf units independently verified."
    units: list[str] = Field(default_factory=lambda: ["unit-1", "unit-2"])
    unit_specs: list[UnitSpec] | None = None
    required_memory_gb: float = Field(default=4.0, gt=0.0)
    required_independent_evidence: int = Field(default=0, ge=0)
    priority: int = 0


class PoolJobCancelRequest(BaseModel):
    """Explicit requester cancellation for an active cooperative pool job."""

    requester_id: str
    reason: str = "requester_cancelled"


class PoolDeviceEnrollRequest(BaseModel):
    """Enroll a participant device once under a standing contribution policy."""

    authorization: SignedEnvelope | None = None

    device_id: str
    owner_id: str
    hardware_class: HardwareClass = "laptop"
    policy: StandingPolicy = Field(default_factory=StandingPolicy)
    available: bool = True
    offered_memory_gb: float = Field(default=4.0, gt=0.0)
    max_concurrent_units: int = Field(default=1, ge=0)
    can_verify: bool = True


class PoolDeviceOfferRequest(BaseModel):
    """Update live availability and offered capacity for an enrolled pool device."""

    available: bool
    offered_memory_gb: float | None = Field(default=None, gt=0.0)
    max_concurrent_units: int | None = Field(default=None, ge=0)
    can_verify: bool | None = None
    run_tick: bool = True


class PoolDeviceWithdrawRequest(BaseModel):
    """Locally enforced device withdrawal recording measured stop delay."""

    reason: str = "owner_withdrew"
    stop_delay_ms: float = Field(default=0.0, ge=0.0)


class PoolEvidenceCreateRequest(BaseModel):
    """Record an independent workload evidence observation."""

    authorization: SignedEnvelope | None = None

    evidence_id: str
    workload_version: str
    origin_source_id: str
    reporter_id: str
    verdict: EvidenceVerdict = "approved"
    expires_at: str | None = None


class PoolEvidenceRevokeRequest(BaseModel):
    """Revoke previously recorded workload evidence."""

    authority: str


class PoolWorkerPollRequest(BaseModel):
    """Worker poll request optionally refreshing live offer state."""

    available: bool | None = None
    offered_memory_gb: float | None = Field(default=None, gt=0.0)
    max_concurrent_units: int | None = Field(default=None, ge=0)
    can_verify: bool | None = None
    verification_limit: int = Field(default=20, ge=0)


class PoolUnitLeaseActionRequest(BaseModel):
    """Worker lease-scoped action (start or heartbeat renewal)."""

    device_id: str
    lease_generation: int = Field(ge=1)


class PoolUnitCheckpointRequest(BaseModel):
    """Persist a resumable checkpoint for a running work unit."""

    device_id: str
    lease_generation: int = Field(ge=1)
    checkpoint: dict[str, Any] = Field(default_factory=dict)


class PoolUnitOomRequest(BaseModel):
    """Report memory exhaustion on a leased work unit, optionally splitting payloads."""

    device_id: str
    lease_generation: int = Field(ge=1)
    observed_required_memory_gb: float = Field(gt=0.0)
    split_payloads: list[dict[str, Any]] | None = None


class PoolUnitSubmitResultRequest(BaseModel):
    """Submit a worker completion receipt for a leased work unit."""

    device_id: str
    lease_generation: int = Field(ge=1)
    result_payload: dict[str, Any] = Field(default_factory=dict)


class PoolUnitVerifyRequest(BaseModel):
    """Submit an independent verification verdict from a different owner's device."""

    verifier_device_id: str
    accepted: bool
    observed_payload: dict[str, Any] | None = None
    notes: str = ""


class ReleaseBundleVerifyRequest(BaseModel):
    """Verify an Ed25519-signed cross-owner release/reproduction bundle."""

    bundle: SignedReleaseBundle
    expected_keys: dict[str, str] | None = None


class ReleaseBundleImportRequest(BaseModel):
    """Verify and import a signed cross-owner release bundle into ReleaseController."""

    bundle: SignedReleaseBundle
    expected_keys: dict[str, str] | None = None
    auto_evolve: bool = False
    standing_policy_ref: str = "standing-auto-evolution-v1"


class ReleaseRollbackRequest(BaseModel):
    """One-step local rollback to the previous accepted baseline version."""

    reviewer_id: str
    rationale: str = "owner_initiated_rollback"


class PairClaimRequest(BaseModel):
    """Phone request consuming a single-use 6-character pairing code."""

    challenge_code: str
    phone_device_id: str
    phone_label: str = "Mobile Browser"


class CapacityAssetRegisterRequest(BaseModel):
    """Register real local backing capacity (grain, shop hours, solar, compute)."""

    asset_id: str
    owner_id: str
    asset_kind: str
    unit: str
    total_available: str


class DirectCommitmentCreateRequest(BaseModel):
    """Create a mutually Ed25519-signed DirectCommitment with 4-tier exposure enforcement."""

    commitment_id: str
    obligor_id: str
    beneficiary_id: str
    quantity: str
    unit_label: str
    asset_id: str | None = None
    fallback_terms: str = ""
    notes: str = ""
    interest_rate: float = 0.0
    backing_ratio: float = 1.0
    is_simultaneous_or_prepaid: bool = False
    is_multilateral_or_cross_shard: bool = False
    tranche_count: int = 1
    has_conservative_fallback_lock: bool = False
    witness_ids: list[str] = Field(default_factory=list)
    truth_observation_origins: list[str] = Field(default_factory=list)
    obligor_trust_profile: TrustProfile | None = None
    enforce_graduated_policy: bool = True


class DeliveryReceiptCreateRequest(BaseModel):
    """Record a beneficiary-signed DeliveryReceipt against an open DirectCommitment."""

    receipt_id: str
    commitment_id: str
    beneficiary_id: str
    quantity: str
    notes: str = ""


class MultilateralOffsetCreateRequest(BaseModel):
    """Record a mutually signed 3-party MultilateralOffset clearing real goods/services."""

    offset_id: str
    commitment_id: str
    obligor_id: str
    beneficiary_id: str
    new_beneficiary_id: str
    quantity: str
    notes: str = ""


class ProvenExclusionCreateRequest(BaseModel):
    """Record an independently corroborated exclusion (>=2 non-AI origins required)."""

    exclusion_id: str
    actor_id: str
    actor_category: ActorCategory = "participant"
    violation_kind: ViolationKind
    corroborating_origins: list[str] = Field(default_factory=list)
    ai_only_origins: list[str] = Field(default_factory=list)
    exempt_institutional_authority: bool = False
    notes: str = ""


class RecoveryKitExportRequest(BaseModel):
    """Export an scrypt+AES-256-GCM encrypted offline recovery kit for this node."""

    node_id: str
    owner_id: str
    passphrase: str


class RecoveryKitRestoreRequest(BaseModel):
    """Verify an encrypted recovery kit and optionally rotate & revoke the old device key."""

    kit: EncryptedRecoveryKit
    passphrase: str
    rotate_and_revoke_old_key: bool = False


class CreditSpendRequest(BaseModel):
    """Spend saved SIRI Credits directly for real goods or services."""

    sender_signature: SignedEnvelope | None = None

    entry_id: str
    from_member_id: str
    to_member_id: str
    credits: str
    notes: str = ""


class CatalogOfferCreateRequest(BaseModel):
    """Publish a real-world local offer anchored in explicit physical units & SIRI Credits."""

    offer_id: str
    provider_id: str
    title: str
    category: OfferCategory = "service"
    physical_unit_label: str
    credits_per_unit: str
    available_units: str
    fallback_terms: str = ""


class NegotiationStartRequest(BaseModel):
    """Start a guided 0%-interest Offer negotiation."""

    negotiation_id: str
    buyer_id: str
    provider_id: str
    physical_unit_label: str
    physical_units: str
    credits_total: str
    offer_id: str | None = None
    fallback_terms: str = ""
    message: str = ""
    interest_rate: float = 0.0


class NegotiationCounterRequest(BaseModel):
    """Submit a counter-offer updating physical quantity, credits, or fallback terms."""

    actor_id: str
    physical_units: str
    credits_total: str
    fallback_terms: str | None = None
    message: str = ""
    interest_rate: float = 0.0


class NegotiationAcceptRequest(BaseModel):
    """Accept the other party's terms and settle via savings or signed commitment."""

    accepting_actor_id: str
    settlement_mode: SettlementMode = "spend_credits"


class NegotiationDeclineRequest(BaseModel):
    """Decline a negotiation with zero obligation."""

    actor_id: str
    reason: str = "Declined cleanly."

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_LOGO_PATH = _ASSETS_DIR / "siri-logo.jpeg"
_FAVICON_PATH = _ASSETS_DIR / "favicon.png"

_OPT_IN_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="theme-color" content="#0f172a" />
  <link rel="icon" href="/favicon.ico" type="image/png" />
  <link rel="apple-touch-icon" href="/logo.jpeg" />
  <link rel="manifest" href="/manifest.json" />
  <title>SIRI — Sovereign Node Opt-In</title>
  <style>
    :root { --bg:#0b1120; --card:#111827; --border:#1f2937; --fg:#f8fafc; --muted:#94a3b8;
            --accent:#10b981; --warn:#f59e0b; --danger:#ef4444; }
    * { box-sizing:border-box; }
    body { margin:0; font-family:system-ui,-apple-system,sans-serif; background:var(--bg);
           color:var(--fg); line-height:1.5; padding:16px; }
    .wrap { max-width:720px; margin:0 auto; }
    .card { background:var(--card); border:1px solid var(--border); border-radius:12px;
            padding:20px; margin-bottom:16px; }
    .brand > div { min-width:0; overflow-wrap:anywhere; }
    .brand .badge { flex-shrink:0; }
    #communityQuote :is(label,input,select) { min-width:0; max-width:100%; }
    #communityQuote :is(input,select) { display:block; margin-top:4px; padding:7px;
      background:#0f172a; color:var(--fg); border:1px solid var(--border); border-radius:6px; }
    #downloadQuote { color:var(--accent); }
    .brand { display:flex; align-items:center; gap:14px; margin-bottom:10px; }
    .logo { width:56px; height:56px; border-radius:12px; object-fit:cover;
            border:1px solid var(--border); flex-shrink:0; }
    h1 { font-size:1.35rem; margin:0 0 4px; }
    .sub { color:var(--muted); font-size:0.9rem; margin:0 0 12px; }
    label { display:block; margin:10px 0 4px; font-size:0.9rem; }
    input[type="text"], input[type="range"] { width:100%; }
    input[type="text"] { background:#0f172a; color:var(--fg); border:1px solid var(--border);
                         border-radius:8px; padding:8px 10px; }
    .row { display:flex; gap:12px; flex-wrap:wrap; align-items:center; margin:8px 0; }
    .chk { display:flex; gap:8px; align-items:center; font-size:0.9rem; }
    button { border:0; border-radius:8px; padding:10px 16px; font-weight:600; cursor:pointer; }
    .btn-primary { background:var(--accent); color:#052e16; }
    .btn-warn { background:var(--warn); color:#451a03; }
    .btn-danger { background:var(--danger); color:#fff; }
    .badge { display:inline-block; padding:3px 10px; border-radius:999px; font-size:0.8rem;
             font-weight:600; background:#1e293b; }
    .badge-ok { background:#064e3b; color:#6ee7b7; }
    .tabs { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:14px; }
    .tab-btn { background:#1e293b; color:#cbd5e1; padding:8px 14px; border-radius:999px;
               font-size:0.88rem; }
    .tab-btn.active { background:var(--accent); color:#052e16; }
    .tab-pane { display:none; }
    .tab-pane.active { display:block; }
    .hero-bal { font-size:2rem; font-weight:700; color:#6ee7b7; margin:4px 0; }
    .stat-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr));
                 gap:10px; margin:12px 0; }
    .stat { background:#0f172a; border:1px solid var(--border); border-radius:10px; padding:10px; }
    .stat-k { font-size:0.78rem; color:var(--muted); }
    .stat-v { overflow-wrap:anywhere; font-size:1.15rem; font-weight:700; }
    .item-box { background:#0f172a; border:1px solid var(--border); border-radius:10px;
                padding:12px; margin:8px 0; }
    details summary { cursor:pointer; color:var(--muted); font-size:0.86rem; margin-top:8px; }
    pre { background:#020617; border:1px solid var(--border); border-radius:8px; padding:12px;
          overflow:auto; font-size:0.8rem; }
  </style>
</head>
<body>
<div class="wrap">
  <div class="card" style="padding:16px 20px;">
    <div class="brand" style="margin-bottom:6px;">
      <img class="logo" src="/logo.jpeg" alt="SIRI Logo" />
      <div style="flex:1;">
        <h1>SIRI — Zero-Setup Sovereign Node</h1>
        <p class="sub" style="margin:0;">100% Real-Value Economy · 0% Interest · Zero Banks</p>
      </div>
      <span id="pairBadge" class="badge">Local</span>
    </div>
    <div class="row" style="margin-top:8px;">
      <label style="margin:0; flex:1;">Active Member
        <input id="activeMember" type="text" value="devon" onchange="refreshDashboard()" />
      </label>
      <button class="btn-primary" style="margin-top:20px;" onclick="refreshDashboard()">
        Refresh My Value
      </button>
    </div>
  </div>

  <div class="tabs">
    <button class="tab-btn active" onclick="openTab('tab-value', this)">My Value</button>
    <button class="tab-btn" onclick="openTab('tab-catalog', this)">Use My Credits</button>
    <button class="tab-btn" onclick="openTab('tab-negotiate', this)">Negotiate &amp; Agree</button>
    <button class="tab-btn" onclick="openTab('tab-device', this)">My Device</button>
    <button class="tab-btn" onclick="openTab('tab-ask', this)">Ask SIRI</button>
    <button class="tab-btn" onclick="openTab('tab-security', this); refreshSecurityPanel();">
      Security &amp; Research
    </button>
  </div>

  <div id="tab-value" class="tab-pane active">
    <div class="card">
      <div class="sub" style="margin:0;">SIRI Credits Savings &amp; Computer Work Earnings</div>
      <div id="heroBalance" class="hero-bal">Node unavailable</div>
      <p id="heroHeadline" class="sub">
        Connect to your node to see signed contributions and funded community work.
      </p>
      <div class="stat-grid">
        <div class="stat">
          <div class="stat-k">Earned from CPU / GPU</div>
          <div id="statCompute" class="stat-v">0</div>
        </div>
        <div class="stat">
          <div class="stat-k">Earned from Storage</div>
          <div id="statStorage" class="stat-v">0</div>
        </div>
        <div class="stat">
          <div class="stat-k">Earned from Physical Work</div>
          <div id="statPhysical" class="stat-v">0</div>
        </div>
      </div>
      <h2 style="font-size:1rem">Contribution statement</h2>
      <p class="sub">Credits from useful services, including knowledge, health and independence.
        Your net benefit covers provider earnings less measured energy and reported costs.
        Reviewer income and purchases are shown separately.</p>
      <div id="contributions" class="stat-grid" aria-live="polite">Waiting for node data</div>
      <p id="usefulWork" class="sub"></p>
      <details><summary>How credits are calculated</summary>
        <p>One reference basket contains 250 Wh, 250 compute blocks, 250 GB-hours of
        storage and 250 MB of transfer. The price multiplier is (1 + pending orders)
        divided by (1 + available offers), limited to 0.5–2.
        An additional 5% funds verification.</p>
        <p>Each community project requires a signed need, a measurable improvement,
        evidence of AI assistance and acceptance by a beneficiary and independent reviewer.
        Entertainment, idle capacity and longer runtimes earn nothing.</p>
      </details>
      <details>
        <summary>Plan a community project</summary>
        <p class="sub">Choose a result someone else can confirm. Your files stay on
          this device. Only their fingerprints enter the quote. Keep names and
          health details out of these documents and use private, random identifiers.</p>
        <form id="communityQuote" onsubmit="event.preventDefault(); previewProject(this)">
          <div class="row">
            <label>Goal<select name="purpose" required>
              <option value="knowledge">A new skill demonstrated</option>
              <option value="health">Access to care gained</option>
              <option value="sovereignty">New independent capability</option>
              <option value="food">Food access</option>
              <option value="water">Water access</option>
              <option value="housing">Shelter</option>
              <option value="energy">Energy access</option>
              <option value="livelihood">Productive capacity</option>
            </select></label>
            <label>Minimum gain in people or households
              <input type="number" name="target" min="1" value="1" required></label>
          </div>
          <div class="row">
            <label>Project ID<input name="order_id" required></label>
            <label>Sponsor ID<input name="sponsor" required></label>
            <label>Contributor ID<input name="provider" required></label>
            <label>Beneficiary ID<input name="beneficiary" required></label>
            <label>Reviewer ID<input name="reviewer" required></label>
          </div>
          <label>Community need<input type="file" name="need" required></label>
          <label>Acceptance test<input type="file" name="test" required></label>
          <div class="row"><button class="btn-primary">Preview price</button>
            <a id="downloadQuote" download="quote.json" hidden>Save quote for signing</a></div>
          <p id="previewText" role="status"></p>
        </form>
      </details>
      <div class="row">
        <button class="btn-primary" onclick="seedTownDemo()">Load Sample Town Offers</button>
        <button class="btn-warn" onclick="auditCredits()">Verify 1:1 Conservation</button>
      </div>
      <div id="timelineBox" style="margin-top:12px;"></div>
      <details>
        <summary>Technical Proof &amp; Direct Credit Tools</summary>
        <div class="row">
          <label style="flex:1;">Member ID
            <input id="savMember" type="text" value="devon" />
          </label>
          <label style="flex:1;">Spend To <input id="savTo" type="text" value="marcus" /></label>
          <label style="flex:1;">Credits <input id="savAmt" type="text" value="15" /></label>
        </div>
        <div class="row">
          <button class="btn-primary" onclick="refreshSavings()">Check My SIRI Credits</button>
          <button class="btn-warn" onclick="spendSavings()">Spend Savings</button>
        </div>
        <pre id="savOut">Only accepted work on funded agreements earns credits.</pre>
      </details>
    </div>
  </div>

  <div id="tab-catalog" class="tab-pane">
    <div class="card">
      <h1 style="font-size:1.1rem;">What Your SIRI Credits Can Buy Today</h1>
      <p class="sub">Every local offer states its exact physical unit and SIRI Credits rate.</p>
      <div id="catalogList">
        No local offers yet. Click "Load Sample Town Offers" or publish yours.
      </div>
    </div>
    <div class="card">
      <h1 style="font-size:1.05rem;">Publish What I Offer</h1>
      <div class="row">
        <label style="flex:1;">Title
          <input id="offTitle" type="text" value="Tractor Tune-Up" />
        </label>
        <label style="flex:1;">Physical Unit
          <input id="offUnit" type="text" value="service hour" />
        </label>
      </div>
      <div class="row">
        <label style="flex:1;">Credits per Unit
          <input id="offRate" type="text" value="10" />
        </label>
        <label style="flex:1;">Units Available
          <input id="offAvail" type="text" value="5" />
        </label>
      </div>
      <label>Plain-English Fallback Terms
        <input id="offFb" type="text" value="Pre-authorized workshop hours at 1:1 rate" />
      </label>
      <div class="row">
        <button class="btn-primary" onclick="publishOffer()">Publish Offer to Local Catalog</button>
      </div>
    </div>
  </div>

  <div id="tab-negotiate" class="tab-pane">
    <div class="card">
      <h1 style="font-size:1.1rem;">
        Guided Negotiation (Offer &rarr; Counter-Offer &rarr; Agree)
      </h1>
      <p class="sub">0% interest, plain-English terms, mutual consent required.</p>
      <div class="row">
        <label style="flex:1;">Negotiation ID <input id="negId" type="text" value="neg-1" /></label>
        <label style="flex:1;">Offer ID <input id="negOfferId" type="text" value="" /></label>
      </div>
      <div class="row">
        <label style="flex:1;">Buyer <input id="negBuyer" type="text" value="devon" /></label>
        <label style="flex:1;">Provider <input id="negProv" type="text" value="marcus" /></label>
      </div>
      <div class="row">
        <label style="flex:1;">Physical Unit
          <input id="negUnit" type="text" value="repair job" />
        </label>
        <label style="flex:1;">Quantity <input id="negQty" type="text" value="1" /></label>
        <label style="flex:1;">Total Credits <input id="negCred" type="text" value="15" /></label>
      </div>
      <label>Message / Note
        <input id="negMsg" type="text" value="Proposed fair-value local exchange." />
      </label>
      <div class="row">
        <button class="btn-primary" onclick="startNeg()">1. Propose Offer</button>
        <button class="btn-warn" onclick="counterNeg()">2. Send Counter-Offer</button>
        <button class="btn-primary" onclick="acceptNeg()">3. Accept &amp; Pay Savings</button>
        <button class="btn-danger" onclick="declineNeg()">Decline</button>
      </div>
      <div id="negSummary" class="item-box">No active negotiation selected yet.</div>
      <details>
        <summary>Technical Proof (Negotiation JSON)</summary>
        <pre id="negOut">Awaiting negotiation...</pre>
      </details>
    </div>

    <details class="card" style="padding:14px 20px;">
      <summary style="font-weight:600; color:var(--fg);">
        Equitable Exchange (Commitments, Receipts &amp; Offsets) &amp; Proven Exclusions
      </summary>
      <div style="margin-top:12px;">
        <div class="row">
          <label style="flex:1;">Commitment ID
            <input id="cmId" type="text" value="cm-town-1" />
          </label>
          <label style="flex:1;">Asset ID
            <input id="cmAsset" type="text" value="grain-lot-1" />
          </label>
        </div>
        <div class="row">
          <label style="flex:1;">Obligor <input id="cmOb" type="text" value="elena" /></label>
          <label style="flex:1;">Beneficiary <input id="cmBen" type="text" value="marcus" /></label>
          <label style="flex:1;">3rd Party <input id="cmThird" type="text" value="priya" /></label>
        </div>
        <div class="row">
          <label style="flex:1;">Quantity <input id="cmQty" type="text" value="40" /></label>
          <label style="flex:1;">Unit <input id="cmUnit" type="text" value="kg_wheat" /></label>
        </div>
        <div class="row">
          <button class="btn-primary" onclick="registerAsset()">1. Lock Asset (500)</button>
          <button class="btn-primary" onclick="createCommitment()">2. Sign Commitment</button>
          <button class="btn-warn" onclick="recordReceipt()">3. Delivery Receipt</button>
          <button class="btn-warn" onclick="recordOffset()">4. 3-Way Offset</button>
        </div>
        <pre id="exOut">Direct Ed25519 agreements (0% interest, 1:1 capacity locked)...</pre>

        <h1 style="font-size:1.0rem; margin-top:16px;">
          Proven Exclusions (Zero Bank / Gov Exemptions)
        </h1>
        <div class="row">
          <label style="flex:1;">Actor ID
            <input id="exActor" type="text" value="mega-bank" />
          </label>
          <label style="flex:1;">Origins (2+)
            <input id="exOrigins" type="text" value="auditor-1,auditor-2" />
          </label>
        </div>
        <div class="row">
          <button class="btn-danger" onclick="submitExclusion()">
            Record Corroborated Exclusion
          </button>
          <button class="btn-warn" onclick="listExclusions()">Inspect Active Exclusions</button>
        </div>
        <pre id="exclOut">Requires &gt;=2 independent non-AI origins (rumors blocked)...</pre>
      </div>
    </details>
  </div>

  <div id="tab-device" class="tab-pane">
    <div class="card">
      <h1 style="font-size:1.1rem;">My Device Opt-In &amp; Limits</h1>
      <p class="sub">Choose your max RAM/storage and conditions. Pause or withdraw anytime.</p>
      <div id="hw" class="sub">Detecting hardware...</div>
      <label>Owner ID <input id="owner" type="text" value="local-member" /></label>
      <label>Node ID <input id="node" type="text" value="my-siri-device" /></label>
      <label>Max RAM Allocation: <strong id="ramVal">8</strong> GB
        <input id="ram" type="range" min="1" max="32" value="8"
               oninput="ramVal.textContent=this.value" />
      </label>
      <label>Max Storage Allocation: <strong id="diskVal">10</strong> GB
        <input id="disk" type="range" min="1" max="50" value="10"
               oninput="diskVal.textContent=this.value" />
      </label>
      <div class="row">
        <label class="chk"><input id="idle" type="checkbox" checked /> Only when idle</label>
        <label class="chk">
          <input id="plugged" type="checkbox" checked /> Only when plugged in
        </label>
        <label class="chk"><input id="wifi" type="checkbox" checked /> Only on Wi-Fi</label>
        <label class="chk"><input id="autoinst" type="checkbox" checked /> Auto-install deps</label>
      </div>
      <div class="row" style="margin-top:14px;">
        <button class="btn-primary" onclick="optIn()">Opt In &amp; Auto-Setup</button>
        <button class="btn-warn" onclick="act('pause')">Pause</button>
        <button class="btn-primary" onclick="act('resume')">Resume</button>
        <button class="btn-danger" onclick="act('withdraw')">Withdraw</button>
      </div>
      <div class="row" style="margin-top:10px;">
        <strong>Status:</strong> <span id="stateBadge" class="badge">Unconfigured</span>
      </div>
      <details>
        <summary>Technical Proof (Device Setup Report)</summary>
        <pre id="out">Awaiting opt-in...</pre>
      </details>
    </div>

    <div class="card">
      <h1 style="font-size:1.05rem;">Phone &amp; Remote Machine Pairing</h1>
      <div class="row">
        <button class="btn-primary" onclick="createPairCode()">Connect Phone (Show QR)</button>
      </div>
      <div id="qrBox" style="display:none; margin:12px 0;">
        <img id="qrImg" alt="Scan with Phone Camera"
             style="width:180px; height:180px; border-radius:10px; background:#fff; padding:6px;" />
      </div>
      <label>Enter 6-Char Pairing Code (on Phone)
        <input id="pairCode" type="text" placeholder="e.g. K7M4P9" />
      </label>
      <div class="row">
        <button class="btn-primary" onclick="claimPairCode()">Pair This Phone</button>
        <button class="btn-warn" onclick="flushOfflineQueue()">Sync Offline Queue</button>
      </div>
      <details>
        <summary>Technical Proof (Pairing Details)</summary>
        <pre id="pairOut">Click "Connect Phone (Show QR)" and scan with your phone camera.</pre>
      </details>
    </div>

    <div class="card">
      <h1 style="font-size:1.05rem;">Non-Custodial Backup &amp; Device Recovery Kit</h1>
      <p class="sub">
        Your private signing key stays strictly on this device (never uploaded or synced to any
        server). Export a passphrase-encrypted kit below to recover cleanly if this device is lost.
      </p>
      <label>Recovery Passphrase (min 8 chars)
        <input id="recPass" type="text" placeholder="Enter strong passphrase..." />
      </label>
      <div class="row">
        <button class="btn-primary" onclick="exportRecoveryKit()">Download Encrypted Kit</button>
        <button class="btn-warn" onclick="verifyRecoveryKit()">Verify Saved Kit</button>
      </div>
      <details>
        <summary>Technical Proof (Encrypted Kit JSON)</summary>
        <pre id="recOut">scrypt + AES-256-GCM local backup (zero cloud custody)...</pre>
      </details>
    </div>

    <div class="card">
      <div class="row" style="justify-content:space-between; margin-top:0;">
        <h1 style="font-size:1.05rem; margin:0;">Research Jobs &amp; Offline Queue</h1>
        <span id="offlineQueueBadge" class="badge">0 queued offline</span>
      </div>
      <p class="sub">
        Submit cooperative jobs from your phone even when offline or at zero capacity.
        Jobs sync automatically when a peer is reachable and can be tracked, cancelled,
        or exported as JSON/CSV anytime.
      </p>
      <div class="row">
        <label style="flex:1;">Job ID (blank = auto)
          <input id="poolJobId" type="text" placeholder="e.g. truth-pilot-1" />
        </label>
        <label style="flex:1;">Workload Class
          <input id="poolWorkload" type="text" value="public_truth_eval" />
        </label>
      </div>
      <label>Goal
        <input id="poolGoal" type="text"
               value="Evaluate public truth claims cooperatively" />
      </label>
      <div class="row">
        <label style="flex:2;">Work Units (comma-separated)
          <input id="poolUnits" type="text" value="claim-1,claim-2" />
        </label>
        <label style="flex:1;">Min RAM (GB)
          <input id="poolMem" type="text" value="2" />
        </label>
      </div>
      <div class="row">
        <button class="btn-primary" onclick="submitResearchJob()">Submit Research Job</button>
        <button class="btn-warn" onclick="flushOfflineQueue()">Sync Offline Queue</button>
        <button class="btn-danger" onclick="clearOfflineQueue()">Clear Offline Drafts</button>
      </div>
      <div id="offlineQueueBox" style="margin-top:8px;"></div>
      <div class="row" style="margin-top:12px; justify-content:space-between;">
        <div class="row" style="margin:0;">
          <button class="btn-primary" onclick="refreshPoolJobs()">Refresh Jobs</button>
          <label class="chk">
            <input id="poolAutoPoll" type="checkbox" onchange="togglePoolAutoPoll()" />
            Auto-refresh (5s)
          </label>
        </div>
        <span id="poolJobsCount" class="sub" style="margin:0;">0 jobs</span>
      </div>
      <div id="poolJobsList" style="margin-top:10px;">
        <div class="sub">No cooperative jobs loaded yet.</div>
      </div>
      <details style="margin-top:10px;">
        <summary>Technical Proof (Selected Job / Telemetry / Sync Log)</summary>
        <pre id="poolJobDetail">Select a job to inspect status, telemetry, or export SHA-256.</pre>
      </details>
    </div>

    <details class="card" style="padding:14px 20px;">
      <summary style="font-weight:600; color:var(--fg);">
        Cooperative Pool &amp; Peer-to-Peer Sync
      </summary>
      <div style="margin-top:10px;">
        <div class="row">
          <button class="btn-primary" onclick="submitDemoJob()">Submit Pool Job (Phone/Web)</button>
          <button class="btn-warn" onclick="refreshAudit()">Verify Local Agreements</button>
        </div>
        <label>Sync From Peer Node URL
          <input id="peerUrl" type="text" placeholder="http://192.168.1.50:8420" />
        </label>
        <div class="row">
          <button class="btn-primary" onclick="pullPeer()">Sync Agreements From Peer</button>
        </div>
        <pre id="p2pOut">Ready for pool submissions &amp; peer-to-peer sync...</pre>
      </div>
    </details>
  </div>

  <div id="tab-ask" class="tab-pane">
    <div class="card">
      <div class="row" style="justify-content:space-between; margin:0 0 6px;">
        <strong>Ask SIRI — Sovereign Local AI</strong>
        <span id="askModelBadge" class="badge badge-ok">Local Model Ready</span>
      </div>
      <p class="sub">
        Ask a question or paste a claim with evidence records. Runs 100% locally on your hardware
        with calibrated confidence, citations, and a signed verification receipt.
      </p>
      <label>Question or Claim + Evidence Records
        <input id="askPrompt" type="text"
          placeholder="Claim: Pump 2 ran below 40C. Records: [R1, origin=Sensor-A] Logged 34C..." />
      </label>
      <div class="row">
        <button class="btn-primary" onclick="askSiriLocal()">Ask Local SIRI</button>
        <button class="btn-warn" onclick="fillSampleClaim()">Load Sample Claim</button>
      </div>
      <div id="askAnswerBox" class="item-box" style="margin-top:12px;">
        <span class="sub">Ready for your question.</span>
      </div>
    </div>
  </div>

  <div id="tab-security" class="tab-pane">
    <div class="card">
      <div class="row" style="justify-content:space-between; margin:0 0 6px;">
        <strong>Plain-English Security &amp; Flood Protection</strong>
        <button class="btn-primary" onclick="refreshSecurityPanel()">Refresh Status</button>
      </div>
      <p class="sub">
        Quiet by default, transparent on demand: 3-family multi-hash, hybrid Ed25519 + post-quantum
        Merkle-WOTS+ signatures, Truth + Trust dual-gating, and Layer-0 repeat-attack damping.
      </p>
      <div id="damperBox" class="item-box">
        <span class="sub">Connect to a local node to inspect live Layer-0 flood telemetry.</span>
      </div>
      <div id="receiptsBox" style="margin-top:8px;"></div>
    </div>

    <div class="card">
      <div class="row" style="justify-content:space-between; margin:0 0 6px;">
        <strong>Autonomous Research Loop (Protocol 001)</strong>
        <button class="btn-warn" onclick="triggerResearchTick()">Run Safe Idle Tick</button>
      </div>
      <p class="sub">
        Uses only idle compute after owner reserves. Never steals capacity from active user jobs
        and auto-rolls back any release that regresses a subgroup or 1-minute SLA.
      </p>
      <div id="researchBox" class="item-box">
        <span class="sub">Connect to a local node to view Protocol 001 decisions.</span>
      </div>
    </div>

    <div class="card">
      <strong>Verified Alpha 1 Empirical Milestones (Apple M4 Pro · Dec 10–12)</strong>
      <p class="sub" style="margin-top:4px;">
        168/168 pytest, ruff, mypy --strict (Dual Linux + Apple Silicon CI green). Verifiable
        adapter + 156-item raw predictions replay published at
        <a href="https://github.com/pregenie/siri/releases/tag/v0.1.0-alpha1-replay"
           target="_blank" style="color:#6ee7b7;">v0.1.0-alpha1-replay</a>.
      </p>
      <div class="stat-grid">
        <div class="stat">
          <div class="stat-k">Qwen2.5-1.5B (4 suites, n=156)</div>
          <div class="stat-v" style="color:#6ee7b7;">51.3% → 76.3%</div>
          <div class="stat-k">+25.0% · 0 regr · 0 fabs</div>
        </div>
        <div class="stat">
          <div class="stat-k">Matched Adapter Recursion</div>
          <div class="stat-v" style="color:#6ee7b7;">66.7% → 75.0%</div>
          <div class="stat-k">M2 beat M0 (+8.3 pp, 0 fabs)</div>
        </div>
        <div class="stat">
          <div class="stat-k">Google Gemma-3-1B (n=156)</div>
          <div class="stat-v" style="color:#6ee7b7;">23.1% → 49.4%</div>
          <div class="stat-k">+26.3% · fabs 45→4 (held)</div>
        </div>
        <div class="stat">
          <div class="stat-k">Capability Router Evolution</div>
          <div class="stat-v" style="color:#6ee7b7;">34.3% → 0.0%</div>
          <div class="stat-k">Oracle gap · 0 violations</div>
        </div>
        <div class="stat">
          <div class="stat-k">Hybrid PQ + Dual-Gate</div>
          <div class="stat-v" style="color:#6ee7b7;">0.31 ms</div>
          <div class="stat-k">3-hash 18.7 ms · All blocked</div>
        </div>
        <div class="stat">
          <div class="stat-k">10k Repeat Flood Drill</div>
          <div class="stat-v" style="color:#6ee7b7;">99.99% shed</div>
          <div class="stat-k">5.04 µs/drop · 100% phone OK</div>
        </div>
        <div class="stat">
          <div class="stat-k">3-Household DNS Shutdown</div>
          <div class="stat-v" style="color:#6ee7b7;">PASS</div>
          <div class="stat-k">DNS blocked · Founder killed</div>
        </div>
        <div class="stat">
          <div class="stat-k">Live MLX Track 4 Pool Pilot</div>
          <div class="stat-v" style="color:#6ee7b7;">3,882/hr</div>
          <div class="stat-k">0 approvals · 0.00 ms stop</div>
        </div>
      </div>
      <details>
        <summary>Full 2-Family × 4-Suite Held-Out Table &amp; Signed Bundle Hashes</summary>
        <pre>Qwen2.5-1.5B Multi-Suite (zero regressions, zero fabrications, n=156):
  claim_verification_v1 (18):   44.4% -> 72.2% (+27.8%, Brier 0.570 -> 0.270)
  truth_v1 (30):                50.0% -> 70.0% (+20.0%, Brier 0.449 -> 0.255)
  trust_v1 (8):                 87.5% -> 87.5% (+0.0%)
  truth_evidence_pilot_100:     50.0% -> 78.0% (+28.0%, Brier 0.500 -> 0.192)
  Equal-Suite Avg: 58.0% -> 76.9% (+18.9%) | Weighted: 51.3% -> 76.3% (+25.0%)

Google Gemma-3-1B Multi-Suite (2nd architecture, n=156, held by strict gate):
  claim_verification_v1 (18):   38.9% -> 38.9% (fabrications 45 -> 4, -91%)
  truth_v1 (30):                50.0% -> 36.7% (-13.3%, flagged by gate)
  trust_v1 (8):                 50.0% -> 75.0% (+25.0%, Brier 0.385 -> 0.152)
  truth_evidence_pilot_100:     10.0% -> 53.0% (+43.0%, Brier 0.872 -> 0.258)

Hybrid-PQ + 3-Family Multi-Hash Signed Multi-Suite Bundle:
  release_id:   rel-siri-qwen25-15b-multi-suite-v1 (4 independent PQ keys)
  bundle_sha256: d5f94d88a326b50d... | tree_sha256: 9e87495e2f142651...
  tree_sha3:     204f981188bc8b4d... | tree_blake2b: 7ba403532fc51142...</pre>
      </details>
    </div>
  </div>
</div>
<script>
function fillSampleClaim(){
  document.getElementById('askPrompt').value =
    'Claim: Cider Press House bottled 90 liters on Sunday. Records: ' +
    '[R1, origin=FlowCounter-1, type=independent_measurement, sig=valid] ' +
    'Flow meter logged 91.2L. [R2, origin=Cellar-Steward, type=witness_receipt, sig=valid] ' +
    'Steward counted 90 filled 1L bottles. Classify as supported, contradicted, or unresolved.';
}
async function askSiriLocal(){
  const q = (document.getElementById('askPrompt').value || '').trim();
  const box = document.getElementById('askAnswerBox');
  if (!q) { box.innerHTML = '<span class="sub">Enter a question or claim first.</span>'; return; }
  box.innerHTML = '<span class="sub">Thinking locally on your device...</span>';
  try {
    const r = await fetch('/api/p2p/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: q }),
    });
    const d = await r.json();
    if (!r.ok) {
      box.textContent = d.detail || d.plain_english_summary || 'Request blocked.';
      return;
    }
    const confPct = Math.round((Number(d.confidence || 0)) * 100);
    const cites = (d.cited_records || []).join(', ') || 'none';
    const lat = d.latency_ms != null ? `${Math.round(d.latency_ms)} ms` : '';
    box.innerHTML =
      `<div class="row" style="margin:0 0 6px;">` +
      `<span class="badge badge-ok">${d.epistemic_status || 'verified'}</span>` +
      `<span class="badge">Confidence: ${confPct}%</span>` +
      `<span class="badge">Cited: ${cites}</span>` +
      (lat ? `<span class="badge">${lat}</span>` : '') +
      `</div>` +
      `<div><strong>Answer:</strong> ${d.answer}</div>` +
      (d.reasoning ? `<div class="sub" style="margin-top:6px;">${d.reasoning}</div>` : '') +
      `<div class="sub" style="margin-top:6px;font-size:0.78rem;">` +
      `Model: ${d.active_model_label || 'local'} · Signed Peer: ${d.answering_peer_id}</div>`;
  } catch (e) {
    box.innerHTML =
      '<span class="sub">Start a local node (uv run siri start --backend mlx) ' +
      'to run Ask SIRI locally.</span>';
  }
}
async function refreshSecurityPanel(){
  try {
    const [askR, dampR, recR, resR] = await Promise.all([
      fetch('/api/ask/status'),
      fetch('/api/p2p/security/damper'),
      fetch('/api/p2p/security/receipts'),
      fetch('/api/research/status'),
    ]);
    if (askR.ok) {
      const a = await askR.json();
      document.getElementById('askModelBadge').textContent = a.active_model_label || 'Local Model';
    }
    if (dampR.ok) {
      const dm = await dampR.json();
      document.getElementById('damperBox').innerHTML =
        `<strong>Layer-0 Flood Damper:</strong> ${dm.plain_english_summary}`;
    }
    if (recR.ok) {
      const rc = await recR.json();
      const list = (rc.receipts || []).slice(-5).reverse();
      document.getElementById('receiptsBox').innerHTML = list.length
        ? list.map(x => {
            const cls = x.status === 'verified' ? 'badge-ok' : '';
            return `<div class="item-box"><span class="badge ${cls}">${x.status}</span> ` +
              `<strong>${x.action}</strong> (${x.verification_ms} ms)<br/>` +
              `<span class="sub">${x.plain_english_summary}</span></div>`;
          }).join('')
        : '<div class="sub">No high-impact security gate events yet (quiet by default).</div>';
    }
    if (resR.ok) {
      const rs = await resR.json();
      const last = rs.last_outcome ? rs.last_outcome.summary : 'No ticks run yet.';
      document.getElementById('researchBox').innerHTML =
        `<strong>Auto-Research:</strong> ${rs.running ? 'Running in background' : 'On-demand'} · ` +
        `Ticks: ${rs.tick_count} · Stored decisions: ${rs.recent_decision_count}<br/>` +
        `<span class="sub">${last}</span>`;
    }
  } catch (_e) {}
}
async function triggerResearchTick(){
  try {
    const r = await fetch('/api/research/tick', { method: 'POST' });
    if (r.ok) await refreshSecurityPanel();
  } catch (_e) {}
}
function openTab(tabId, btn){
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  const el = document.getElementById(tabId);
  if (el) el.classList.add('active');
  if (btn) btn.classList.add('active');
}
function pickOfferForNeg(offer){
  document.getElementById('negId').value = 'neg-' + Date.now();
  document.getElementById('negOfferId').value = offer.offer_id;
  document.getElementById('negBuyer').value = document.getElementById('activeMember').value;
  document.getElementById('negProv').value = offer.provider_id;
  document.getElementById('negUnit').value = offer.physical_unit_label;
  document.getElementById('negQty').value = '1';
  document.getElementById('negCred').value = offer.credits_per_unit_display;
  const navBtns = document.querySelectorAll('.tab-btn');
  openTab('tab-negotiate', navBtns[2]);
}
async function previewProject(form){
  const output = document.getElementById('previewText');
  const link = document.getElementById('downloadQuote');
  link.hidden = true;
  try {
    const fields = new FormData(form);
    const hash = async name => {
      const file = fields.get(name);
      if (!file.size) throw Error('Both documents must contain evidence.');
      const data = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
      return Array.from(new Uint8Array(data), b => b.toString(16).padStart(2,'0')).join('');
    };
    const order = {service:'community',target:Number(fields.get('target')),
      need_sha256:await hash('need'),acceptance_sha256:await hash('test')};
    for (const name of ['purpose','order_id','sponsor','provider','beneficiary','reviewer'])
      order[name] = fields.get(name).trim();
    const response = await fetch('/api/credits/quote', {
      method:'POST',headers:authHeaders(),body:JSON.stringify(order)
    });
    if (!response.ok) throw Error(response.status === 422 ?
      'Check IDs and keep the reviewer and provider independent.' : 'Connect to a paired node.');
    const q = await response.json();
    output.textContent = 'Contributor earns ' + q.reward + ' credits. Reviewer earns ' +
      q.review + '. Total ' + q.total + ' credits. ' + q.pending + ' funded orders, ' +
      q.available + ' offers, multiplier ' + q.multiplier + '. No funds moved.';
    if (link.href) URL.revokeObjectURL(link.href);
    link.href = URL.createObjectURL(new Blob([JSON.stringify(q)],{type:'application/json'}));
    link.hidden = false;
  } catch(e){ output.textContent = e.message; }
}
document.getElementById('communityQuote').addEventListener('input', () => {
  document.getElementById('downloadQuote').hidden = true;
  document.getElementById('previewText').textContent = '';
});
async function refreshDashboard(){
  const m = encodeURIComponent(document.getElementById('activeMember').value || 'devon');
  try {
    const box = document.getElementById('contributions');
    box.textContent = 'Waiting for node data';
    document.getElementById('heroBalance').textContent = 'Node unavailable';
    document.getElementById('heroHeadline').textContent = 'Connect to your node to see savings.';
    for (const id of ['statCompute','statStorage','statPhysical','timelineBox','catalogList'])
      document.getElementById(id).textContent = '';
    document.getElementById('usefulWork').textContent = '';
    const r = await fetch('/api/value/dashboard/' + m, {headers:authHeaders()});
    if (!r.ok) return;
    const d = await r.json();
    if (m !== encodeURIComponent(document.getElementById('activeMember').value || 'devon')) return;
    const balTxt = `${d.savings_balance_display} SIRI Credits`;
    document.getElementById('heroBalance').textContent = balTxt;
    document.getElementById('heroHeadline').textContent = d.headline;
    document.getElementById('statCompute').textContent = d.earned_compute_display;
    document.getElementById('statStorage').textContent = d.earned_storage_display;
    document.getElementById('statPhysical').textContent = d.earned_physical_display;
    const a = d.activity;
    if (a) {
      box.replaceChildren();
      for (const [key, title] of Object.entries({earned:'Provider earnings',
        community:'From community projects', operating_cost:'Operating costs',
        metered_energy_wh:'Reported Wh', independent_windows:'Independent readings',
        net_benefit:'Net provider benefit', review:'Review earnings',
        spent:'Services consumed', reserved:'In escrow'})) {
        const stat = document.createElement('div');
        stat.className = 'stat';
        const label = document.createElement('div');
        label.className = 'stat-k';
        label.textContent = title;
        const value = document.createElement('div');
        value.className = 'stat-v';
        value.textContent = a[key] ?? 'Unknown';
        stat.append(label, value);
        box.append(stat);
      }
      const showUnits = (verb, units) => Object.entries(units).map(([name,n]) => {
        let label = name.replaceAll('_',' ');
        if (Number(n) === 1) label = label.replace(' projects',' project')
          .replace('people ','person ').replace('households ','household ');
        return verb + ' ' + n + ' ' + label;
      });
      document.getElementById('usefulWork').textContent = [
        a.historical !== '0' && 'Historical balance of ' + a.historical +
          ' credits is outside the new spendable balance',
        ...showUnits('Used',a.consumed), ...showUnits('Provided',a.provided),
        ...showUnits('Confirmed gain of',a.improvements),
        a.unknown_energy && 'Missing energy on ' + a.unknown_energy + ' receipt(s)',
        a.incomplete_costs && 'Missing costs on ' + a.incomplete_costs + ' receipt(s)'
      ].filter(Boolean).join(' · ');
    }
    const tl = document.getElementById('timelineBox');
    tl.replaceChildren();
    for (const item of (d.recent_activity || []).slice(0,6)) {
      const line = document.createElement('div');
      line.className = 'item-box';
      line.textContent = item.headline;
      tl.append(line);
    }
    if (!tl.childElementCount) tl.textContent = 'No activity yet.';
    const cat = document.getElementById('catalogList');
    cat.innerHTML = (d.all_offers || []).map(o => {
      const okTxt = `Affordable now: up to ${o.max_affordable_units_display}`;
      const badge = o.can_afford_now
        ? `<span class="badge badge-ok">${okTxt}</span>`
        : `<span class="badge">Need ${o.credits_per_unit_display} Credits</span>`;
      const esc = JSON.stringify(o).replace(/"/g, '&quot;');
      return `<div class="item-box"><strong>${o.title}</strong> (${o.provider_id})<br/>` +
        `<span class="sub">${o.plain_english_rate}</span><div class="row">${badge}` +
        `<button class="btn-primary" onclick="pickOfferForNeg(${esc})">Negotiate / Use</button>` +
        `</div></div>`;
    }).join('') || '<div class="sub">No local offers published yet.</div>';
  } catch (_e) {}
}
async function seedTownDemo(){
  await fetch('/api/catalog/seed-demo', {method:'POST', headers:authHeaders()});
  refreshDashboard();
}
async function publishOffer(){
  const body = {
    offer_id: 'off-' + Date.now(),
    provider_id: document.getElementById('activeMember').value || 'local-member',
    title: document.getElementById('offTitle').value,
    category: 'service',
    physical_unit_label: document.getElementById('offUnit').value,
    credits_per_unit: document.getElementById('offRate').value,
    available_units: document.getElementById('offAvail').value,
    fallback_terms: document.getElementById('offFb').value
  };
  await fetch('/api/catalog/offers', {
    method:'POST', headers:authHeaders(), body:JSON.stringify(body)
  });
  refreshDashboard();
}
async function startNeg(){
  const body = {
    negotiation_id: document.getElementById('negId').value,
    offer_id: document.getElementById('negOfferId').value || null,
    buyer_id: document.getElementById('negBuyer').value,
    provider_id: document.getElementById('negProv').value,
    physical_unit_label: document.getElementById('negUnit').value,
    physical_units: document.getElementById('negQty').value,
    credits_total: document.getElementById('negCred').value,
    message: document.getElementById('negMsg').value
  };
  const r = await fetch('/api/negotiations', {
    method:'POST', headers:authHeaders(), body:JSON.stringify(body)
  });
  const d = await r.json();
  document.getElementById('negSummary').textContent = d.plain_english_summary || d.detail || '';
  document.getElementById('negOut').textContent = JSON.stringify(d, null, 2);
}
async function counterNeg(){
  const id = encodeURIComponent(document.getElementById('negId').value);
  const body = {
    actor_id: document.getElementById('activeMember').value,
    physical_units: document.getElementById('negQty').value,
    credits_total: document.getElementById('negCred').value,
    message: document.getElementById('negMsg').value
  };
  const r = await fetch(`/api/negotiations/${id}/counter`, {
    method:'POST', headers:authHeaders(), body:JSON.stringify(body)
  });
  const d = await r.json();
  document.getElementById('negSummary').textContent = d.plain_english_summary || d.detail || '';
  document.getElementById('negOut').textContent = JSON.stringify(d, null, 2);
}
async function acceptNeg(){
  const id = encodeURIComponent(document.getElementById('negId').value);
  const r = await fetch(`/api/negotiations/${id}/accept`, {
    method:'POST',
    headers:authHeaders(),
    body:JSON.stringify({
      accepting_actor_id: document.getElementById('activeMember').value,
      settlement_mode: 'spend_credits'
    })
  });
  const d = await r.json();
  document.getElementById('negSummary').textContent = d.plain_english_summary || d.detail || '';
  document.getElementById('negOut').textContent = JSON.stringify(d, null, 2);
  refreshDashboard();
}
async function declineNeg(){
  const id = encodeURIComponent(document.getElementById('negId').value);
  const r = await fetch(`/api/negotiations/${id}/decline`, {
    method:'POST',
    headers:authHeaders(),
    body:JSON.stringify({actor_id: document.getElementById('activeMember').value})
  });
  const d = await r.json();
  document.getElementById('negSummary').textContent = `State: ${d.state || d.detail}`;
  document.getElementById('negOut').textContent = JSON.stringify(d, null, 2);
}
function authHeaders(){
  const h = {'Content-Type':'application/json'};
  const tok = localStorage.getItem('siri_phone_token');
  if (tok) h['X-SIRI-Phone-Token'] = tok;
  return h;
}
function getPhoneId(){
  let pid = localStorage.getItem('siri_phone_id');
  if (!pid) {
    pid = 'phone-' + Math.random().toString(36).slice(2, 10);
    localStorage.setItem('siri_phone_id', pid);
  }
  return pid;
}
function getRelayList(){
  const raw = localStorage.getItem('siri_relays') || '';
  return raw.split(',').map(s => s.trim()).filter(Boolean);
}
function refreshPairBadge(via){
  const tok = localStorage.getItem('siri_phone_token');
  const label = tok ? (via ? `Paired (${via})` : 'Paired Phone') : 'Host / Unpaired';
  document.getElementById('pairBadge').textContent = label;
}
async function tryDirectFetch(path, method, body){
  const lan = localStorage.getItem('siri_lan_base');
  const hasRemote = !!(localStorage.getItem('siri_home_pub') || localStorage.getItem('siri_npub'));
  const bases = [];
  if (!hasRemote) bases.push('');
  if (lan) bases.push(lan);
  for (const base of bases) {
    const ctrl = new AbortController();
    const tid = setTimeout(() => ctrl.abort(), 800);
    try {
      const opts = {method, headers: authHeaders(), signal: ctrl.signal};
      if (body !== undefined) opts.body = JSON.stringify(body);
      const r = await fetch(base + path, opts);
      clearTimeout(tid);
      if (r.ok || r.status === 400 || r.status === 401 || r.status === 403) {
        return {ok: r.ok, status: r.status, data: await r.json(), via: base ? 'LAN' : 'Local'};
      }
    } catch (_e) { clearTimeout(tid); }
  }
  return null;
}
// --- Zero-Dependency Pure-JS BIP-340 Schnorr + WebCrypto AES-256-GCM Nostr Transport ---
const _P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2Fn;
const _N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141n;
const _G = [
  0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798n,
  0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8n
];
function _mod(a, m){ const r = a % m; return r >= 0n ? r : r + m; }
function _pow(b, e, m){
  let r = 1n, x = _mod(b, m);
  while (e > 0n) { if (e & 1n) r = (r * x) % m; x = (x * x) % m; e >>= 1n; }
  return r;
}
function _pAdd(a, b){
  if (!a) return b; if (!b) return a;
  const [x1, y1] = a, [x2, y2] = b;
  if (x1 === x2 && y1 !== y2) return null;
  const lam = x1 === x2
    ? _mod(3n * x1 * x1 * _pow(2n * y1, _P - 2n, _P), _P)
    : _mod((y2 - y1) * _pow(x2 - x1, _P - 2n, _P), _P);
  const x3 = _mod(lam * lam - x1 - x2, _P);
  return [x3, _mod(lam * (x1 - x3) - y1, _P)];
}
function _pMul(pt, k){
  let r = null, add = pt, n = _mod(k, _N);
  while (n > 0n) { if (n & 1n) r = _pAdd(r, add); add = _pAdd(add, add); n >>= 1n; }
  return r;
}
function _b2h(u8){ return Array.from(u8, b => b.toString(16).padStart(2, '0')).join(''); }
function _h2b(h){
  const u = new Uint8Array(h.length / 2);
  for (let i = 0; i < u.length; i++) u[i] = parseInt(h.slice(i * 2, i * 2 + 2), 16);
  return u;
}
function _b2n(u8){ return BigInt('0x' + _b2h(u8)); }
function _n2b(n){ return _h2b(n.toString(16).padStart(64, '0')); }
async function _sha(u8){ return new Uint8Array(await crypto.subtle.digest('SHA-256', u8)); }
async function _tagHash(tag, msg){
  const th = await _sha(new TextEncoder().encode(tag));
  const buf = new Uint8Array(64 + msg.length);
  buf.set(th, 0); buf.set(th, 32); buf.set(msg, 64);
  return _sha(buf);
}
function _getNostrPriv(){
  let h = localStorage.getItem('siri_npriv');
  if (!h) {
    const u = crypto.getRandomValues(new Uint8Array(32));
    h = _b2h(u); localStorage.setItem('siri_npriv', h);
  }
  return _h2b(h);
}
async function _signBip340(msg32, sec){
  const d0 = _b2n(sec), pt = _pMul(_G, d0);
  const d = (pt[1] % 2n === 0n) ? d0 : (_N - d0);
  const px = _n2b(pt[0]);
  const aux = crypto.getRandomValues(new Uint8Array(32));
  const t = d ^ _b2n(await _tagHash('BIP0340/aux', aux));
  const nbuf = new Uint8Array(96);
  nbuf.set(_n2b(t), 0); nbuf.set(px, 32); nbuf.set(msg32, 64);
  const k0 = _b2n(await _tagHash('BIP0340/nonce', nbuf)) % _N;
  const rpt = _pMul(_G, k0);
  const k = (rpt[1] % 2n === 0n) ? k0 : (_N - k0);
  const rx = _n2b(rpt[0]);
  const cbuf = new Uint8Array(96);
  cbuf.set(rx, 0); cbuf.set(px, 32); cbuf.set(msg32, 64);
  const e = _b2n(await _tagHash('BIP0340/challenge', cbuf)) % _N;
  const s = _mod(k + e * d, _N);
  const sig = new Uint8Array(64);
  sig.set(rx, 0); sig.set(_n2b(s), 32);
  return {pub: _b2h(px), sig: _b2h(sig)};
}
async function _aesEnc(obj, keyHex){
  const key = await crypto.subtle.importKey('raw', _h2b(keyHex), 'AES-GCM', false, ['encrypt']);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const raw = new TextEncoder().encode(JSON.stringify(obj));
  const ct = new Uint8Array(await crypto.subtle.encrypt({name:'AES-GCM', iv}, key, raw));
  return btoa(String.fromCharCode(...iv)) + '.' + btoa(String.fromCharCode(...ct));
}
async function _aesDec(blob, keyHex){
  const [ivB, ctB] = blob.split('.');
  const iv = Uint8Array.from(atob(ivB), c => c.charCodeAt(0));
  const ct = Uint8Array.from(atob(ctB), c => c.charCodeAt(0));
  const key = await crypto.subtle.importKey('raw', _h2b(keyHex), 'AES-GCM', false, ['decrypt']);
  const raw = await crypto.subtle.decrypt({name:'AES-GCM', iv}, key, ct);
  return JSON.parse(new TextDecoder().decode(raw));
}
async function sendViaNostr(action, params){
  const npub = localStorage.getItem('siri_npub');
  const ckey = localStorage.getItem('siri_ckey');
  const rawRelays = localStorage.getItem('siri_nrelays') || '';
  const relays = rawRelays.split(',').map(s => s.trim()).filter(Boolean);
  if (!npub || !ckey || !relays.length || !crypto.subtle) return null;
  const sec = _getNostrPriv();
  const myPub = _b2h(_n2b(_pMul(_G, _b2n(sec))[0]));
  const reqId = 'nreq-' + Date.now() + '-' + Math.random().toString(36).slice(2, 8);
  const content = await _aesEnc({
    kind:'command', request_id: reqId, action, params: params || {},
    phone_token: localStorage.getItem('siri_phone_token') || null
  }, ckey);
  const created_at = Math.floor(Date.now() / 1000);
  const tags = [['p', npub]];
  const ser = JSON.stringify([0, myPub, created_at, 21078, tags, content]);
  const idBytes = await _sha(new TextEncoder().encode(ser));
  const id = _b2h(idBytes);
  const {sig} = await _signBip340(idBytes, sec);
  const evt = {id, pubkey: myPub, created_at, kind: 21078, tags, content, sig};
  return new Promise((resolve) => {
    let settled = false;
    const sockets = [];
    const finish = (val) => {
      if (settled) return; settled = true;
      sockets.forEach(s => { try { s.close(); } catch (_e) {} });
      resolve(val);
    };
    const timer = setTimeout(() => finish(null), 12000);
    for (const url of relays) {
      try {
        const ws = new WebSocket(url);
        sockets.push(ws);
        ws.onopen = () => {
          ws.send(JSON.stringify(['REQ', 'r-' + reqId.slice(-6), {kinds:[21078], '#p':[myPub]}]));
          ws.send(JSON.stringify(['EVENT', evt]));
        };
        ws.onmessage = async (m) => {
          try {
            const msg = JSON.parse(m.data);
            if (msg[0] === 'EVENT' && msg[2] && msg[2].pubkey === npub) {
              const dec = await _aesDec(msg[2].content, ckey);
              if (dec && dec.in_reply_to === reqId) {
                clearTimeout(timer);
                finish({ok: !!dec.ok, data: dec.result, via: 'Encrypted Nostr'});
              }
            }
          } catch (_e) {}
        };
      } catch (_e) {}
    }
  });
}
async function sendViaRelays(action, params){
  const homePub = localStorage.getItem('siri_home_pub');
  const relays = getRelayList();
  if (!homePub || !relays.length) return null;
  const pid = getPhoneId();
  const eid = 'benv-' + Date.now() + '-' + Math.random().toString(36).slice(2, 8);
  const nowIso = new Date().toISOString();
  const expIso = new Date(Date.now() + 300000).toISOString();
  const env = {
    envelope_id: eid,
    recipient_pubkey_hex: homePub,
    sender_pubkey_hex: pid,
    kind: 'command',
    browser_command: {
      envelope_id: eid,
      action,
      params: params || {},
      phone_token: localStorage.getItem('siri_phone_token') || null
    },
    created_at: nowIso,
    expires_at: expIso
  };
  for (const relay of relays) {
    try {
      const r = await fetch(relay + '/relay/enqueue', {
        method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify(env)
      });
      if (!r.ok) continue;
      for (let i = 0; i < 24; i++) {
        await new Promise(res => setTimeout(res, 500));
        const pr = await fetch(relay + '/relay/poll/' + encodeURIComponent(pid));
        if (!pr.ok) continue;
        const pdata = await pr.json();
        for (const item of (pdata.envelopes || [])) {
          const pl = item.signed_envelope && item.signed_envelope.payload;
          if (pl && pl.in_reply_to === eid) {
            fetch(relay + '/relay/ack/' + encodeURIComponent(pid) + '/' + item.envelope_id, {
              method:'POST'
            }).catch(() => {});
            return {ok: !!pl.ok, data: pl.result, via: 'Global Relay'};
          }
        }
      }
    } catch (_e) { continue; }
  }
  return null;
}
async function smartCall(directPath, method, relayAction, body){
  const direct = await tryDirectFetch(directPath, method, body);
  if (direct) return direct;
  const nostrRes = await sendViaNostr(relayAction, body);
  if (nostrRes) return nostrRes;
  const relayed = await sendViaRelays(relayAction, body);
  if (relayed) return relayed;
  throw new Error('offline');
}
async function createPairCode(){
  const r = await fetch('/api/pair/create', {method:'POST', headers:authHeaders()});
  const d = await r.json();
  if (r.ok && d.phone_connect_url) {
    document.getElementById('qrImg').src =
      '/api/pair/qr.svg?url=' + encodeURIComponent(d.phone_connect_url);
    document.getElementById('qrBox').style.display = 'block';
  }
  document.getElementById('pairOut').textContent = JSON.stringify(d, null, 2);
}
async function claimPairCode(codeOverride){
  const code = (codeOverride || document.getElementById('pairCode').value || '').trim();
  if (!code) return;
  const body = {
    challenge_code: code,
    phone_device_id: getPhoneId(),
    phone_label: navigator.userAgent.slice(0, 40)
  };
  try {
    const res = await smartCall('/api/pair/claim', 'POST', 'pair_claim', body);
    if (res.ok && res.data && res.data.token) {
      localStorage.setItem('siri_phone_token', res.data.token);
      refreshPairBadge(res.via);
    }
    document.getElementById('pairOut').textContent = JSON.stringify(res.data, null, 2);
  } catch (_e) {
    document.getElementById('pairOut').textContent = 'Unable to reach host node or relays.';
  }
}
async function loadProbe(){
  try {
    const r = await fetch('/api/probe');
    if (!r.ok) throw new Error('relay');
    const p = await r.json();
    const rts = p.installed_runtimes.join(', ') || 'auto-install';
    document.getElementById('hw').textContent =
      `Detected: ${p.os_name}/${p.arch} (${p.accelerator}) · ` +
      `${p.total_ram_gb} GB RAM · ${p.free_disk_gb} GB free · runtimes=[${rts}]`;
  } catch (_e) {
    document.getElementById('hw').textContent =
      'Mobile PWA Mode · Auto-routing via Direct LAN or Global Relay';
  }
}
async function optIn(){
  const body = {
    owner_id: document.getElementById('owner').value,
    node_id: document.getElementById('node').value,
    max_ram_gb: Number(document.getElementById('ram').value),
    max_disk_gb: Number(document.getElementById('disk').value),
    only_when_idle: document.getElementById('idle').checked,
    only_when_plugged_in: document.getElementById('plugged').checked,
    only_on_wifi: document.getElementById('wifi').checked,
    allow_auto_install: document.getElementById('autoinst').checked
  };
  const res = await smartCall('/api/opt-in', 'POST', 'opt_in', body);
  const d = res.data || {};
  const v = d.verification_verdict || '-';
  document.getElementById('stateBadge').textContent = `${d.state || 'Error'} (${v})`;
  document.getElementById('out').textContent = JSON.stringify(d, null, 2);
}
async function act(kind){
  const nid = document.getElementById('node').value;
  const res = await smartCall(`/api/${kind}/${encodeURIComponent(nid)}`, 'POST', kind, {
    node_id: nid
  });
  const d = res.data || {};
  document.getElementById('stateBadge').textContent = d.state || 'Error';
  document.getElementById('out').textContent = JSON.stringify(d, null, 2);
}
let _poolPollTimer = null;
function getOfflineJobQueue(){
  try {
    return JSON.parse(localStorage.getItem('siri_offline_jobs') || '[]');
  } catch (_e) { return []; }
}
function saveOfflineJobQueue(queue){
  localStorage.setItem('siri_offline_jobs', JSON.stringify(queue));
  renderOfflineQueue();
}
function renderOfflineQueue(){
  const q = getOfflineJobQueue();
  const badge = document.getElementById('offlineQueueBadge');
  if (badge) {
    badge.textContent = `${q.length} queued offline`;
    badge.className = q.length ? 'badge' : 'badge badge-ok';
  }
  const box = document.getElementById('offlineQueueBox');
  if (!box) return;
  if (!q.length) { box.innerHTML = ''; return; }
  box.innerHTML = q.map(j =>
    `<div class="item-box"><strong>Queued Offline: ${j.job_id}</strong> ` +
    `<span class="sub">(${(j.units || []).length} units · ${j.workload_class})</span></div>`
  ).join('');
}
function clearOfflineQueue(){
  saveOfflineJobQueue([]);
  const out = document.getElementById('poolJobDetail');
  if (out) out.textContent = 'Cleared offline queued job drafts.';
}
function _buildResearchJobPayload(){
  const rawId = (document.getElementById('poolJobId')?.value || '').trim();
  const jobId = rawId || ('job-' + Date.now());
  const rawUnits = (document.getElementById('poolUnits')?.value || 'claim-1,claim-2')
    .split(',').map(s => s.trim()).filter(Boolean);
  const mem = Math.max(0.5, Number(document.getElementById('poolMem')?.value || 2));
  const submitter = (
    document.getElementById('activeMember')?.value
    || document.getElementById('owner')?.value
    || 'phone-member'
  ).trim();
  return {
    job_id: jobId,
    submitter_id: submitter,
    origin_device_id: getPhoneId(),
    workload_class: (document.getElementById('poolWorkload')?.value || 'public_truth_eval').trim(),
    goal: (document.getElementById('poolGoal')?.value || 'Cooperative research job').trim(),
    units: rawUnits.length ? rawUnits : ['claim-1'],
    required_memory_gb: mem
  };
}
async function submitResearchJob(){
  const payload = _buildResearchJobPayload();
  const detailEl = document.getElementById('poolJobDetail');
  const p2pEl = document.getElementById('p2pOut');
  try {
    const res = await smartCall('/api/pool/submit', 'POST', 'pool_submit', payload);
    const txt = JSON.stringify(res.data, null, 2);
    if (detailEl) detailEl.textContent = txt;
    if (p2pEl) p2pEl.textContent = txt;
    if (res.ok) {
      const idEl = document.getElementById('poolJobId');
      if (idEl) idEl.value = '';
      await refreshPoolJobs();
    }
  } catch (_e) {
    const q = getOfflineJobQueue();
    q.push({...payload, queued_at: new Date().toISOString()});
    saveOfflineJobQueue(q);
    const msg = `Offline: saved "${payload.job_id}" locally (${q.length} queued). ` +
      'Will sync automatically when a peer is reachable.';
    if (detailEl) detailEl.textContent = msg;
    if (p2pEl) p2pEl.textContent = msg;
  }
}
async function submitDemoJob(){
  return submitResearchJob();
}
async function flushOfflineQueue(){
  const q = getOfflineJobQueue();
  const remaining = [];
  let synced = 0;
  for (const job of q) {
    const {queued_at: _qa, ...cleanPayload} = job;
    try {
      const res = await smartCall('/api/pool/submit', 'POST', 'pool_submit', cleanPayload);
      if (res.ok) { synced += 1; } else { remaining.push(job); }
    } catch (_e) { remaining.push(job); }
  }
  saveOfflineJobQueue(remaining);
  const msg = `Synced ${synced} job(s). Remaining offline: ${remaining.length}`;
  const detailEl = document.getElementById('poolJobDetail');
  const p2pEl = document.getElementById('p2pOut');
  if (detailEl) detailEl.textContent = msg;
  if (p2pEl) p2pEl.textContent = msg;
  if (synced > 0) await refreshPoolJobs();
}
function togglePoolAutoPoll(){
  const chk = document.getElementById('poolAutoPoll');
  if (_poolPollTimer) { clearInterval(_poolPollTimer); _poolPollTimer = null; }
  if (chk && chk.checked) {
    refreshPoolJobs();
    _poolPollTimer = setInterval(refreshPoolJobs, 5000);
  }
}
async function refreshPoolJobs(){
  try {
    const res = await tryDirectFetch('/api/pool/jobs', 'GET');
    if (!res || !res.ok || !Array.isArray(res.data)) return;
    const jobs = res.data;
    const cnt = document.getElementById('poolJobsCount');
    if (cnt) cnt.textContent = `${jobs.length} job(s)`;
    const box = document.getElementById('poolJobsList');
    if (!box) return;
    if (!jobs.length) {
      box.innerHTML = '<div class="sub">No cooperative jobs submitted yet.</div>';
      return;
    }
    box.innerHTML = jobs.map(j => {
      const done = j.state === 'Completed' || j.state === 'Cancelled';
      const badgeCls = j.state === 'Completed' ? 'badge badge-ok' : 'badge';
      const unmet = j.unmet_requirement ? ` · waiting: ${j.unmet_requirement}` : '';
      const jid = encodeURIComponent(j.job_id);
      const cancelBtn = done
        ? ''
        : `<button class="btn-danger" onclick="cancelPoolJob('${jid}')">Cancel</button>`;
      return `<div class="item-box">` +
        `<div class="row" style="justify-content:space-between; margin:0;">` +
        `<strong>${j.job_id}</strong><span class="${badgeCls}">${j.state}</span></div>` +
        `<div class="sub">${j.verified_units}/${j.total_leaf_units} verified · ` +
        `approvals: ${j.per_job_human_approvals}${unmet}</div>` +
        `<div class="row" style="margin-bottom:0;">` +
        `<button class="btn-primary" onclick="inspectPoolJob('${jid}')">Inspect</button>` +
        `<button class="btn-warn" onclick="exportPoolJobJson('${jid}')">Export JSON</button>` +
        `<button class="btn-warn" onclick="exportPoolJobCsv('${jid}')">Export CSV</button>` +
        `${cancelBtn}</div></div>`;
    }).join('');
  } catch (_e) {}
}
async function inspectPoolJob(encodedJobId){
  const jid = decodeURIComponent(encodedJobId);
  const res = await tryDirectFetch(`/api/pool/jobs/${encodedJobId}/telemetry`, 'GET');
  const detailEl = document.getElementById('poolJobDetail');
  if (detailEl && res) {
    detailEl.textContent = JSON.stringify(res.data, null, 2);
  }
  return jid;
}
async function cancelPoolJob(encodedJobId){
  const requester = (
    document.getElementById('activeMember')?.value
    || document.getElementById('owner')?.value
    || 'phone-member'
  ).trim();
  const res = await smartCall(
    `/api/pool/jobs/${encodedJobId}/cancel`,
    'POST',
    'pool_cancel',
    {requester_id: requester, reason: 'phone_user_cancelled'}
  );
  const detailEl = document.getElementById('poolJobDetail');
  if (detailEl) detailEl.textContent = JSON.stringify(res.data, null, 2);
  await refreshPoolJobs();
}
function _triggerPhoneDownload(filename, content, mimeType){
  const blob = new Blob([content], {type: mimeType});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function exportPoolJobJson(encodedJobId){
  const jid = decodeURIComponent(encodedJobId);
  const res = await tryDirectFetch(`/api/pool/jobs/${encodedJobId}/export`, 'GET');
  if (!res || !res.ok) return;
  const text = JSON.stringify(res.data, null, 2);
  _triggerPhoneDownload(`siri-job-${jid}.json`, text, 'application/json');
  const detailEl = document.getElementById('poolJobDetail');
  if (detailEl) {
    detailEl.textContent =
      `Exported siri-job-${jid}.json (SHA-256: ${res.data.export_sha256})\n` + text;
  }
}
async function exportPoolJobCsv(encodedJobId){
  const jid = decodeURIComponent(encodedJobId);
  const r = await fetch(`/api/pool/jobs/${encodedJobId}/export.csv`, {headers: authHeaders()});
  if (!r.ok) return;
  const csvText = await r.text();
  _triggerPhoneDownload(`siri-job-${jid}.csv`, csvText, 'text/csv;charset=utf-8');
  const detailEl = document.getElementById('poolJobDetail');
  if (detailEl) detailEl.textContent = `Exported siri-job-${jid}.csv\n` + csvText;
}
async function refreshAudit(){
  const res = await smartCall('/api/p2p/audit', 'GET', 'audit', {});
  document.getElementById('p2pOut').textContent = JSON.stringify(res.data, null, 2);
}
async function pullPeer(){
  const url = document.getElementById('peerUrl').value.trim();
  if (!url) return;
  const r = await fetch('/api/p2p/pull-from-peer', {
    method:'POST',
    headers:authHeaders(),
    body:JSON.stringify({peer_url: url})
  });
  document.getElementById('p2pOut').textContent = JSON.stringify(await r.json(), null, 2);
}
async function refreshSavings(){
  const m = encodeURIComponent(document.getElementById('savMember').value);
  const r = await fetch('/api/credits/savings/' + m, {headers:authHeaders()});
  document.getElementById('savOut').textContent = JSON.stringify(await r.json(), null, 2);
}
async function spendSavings(){
  const body = {
    entry_id: 'sp-' + Date.now(),
    from_member_id: document.getElementById('savMember').value,
    to_member_id: document.getElementById('savTo').value,
    credits: document.getElementById('savAmt').value,
    notes: 'Direct SIRI Credits payment from savings'
  };
  const r = await fetch('/api/credits/spend', {
    method:'POST', headers:authHeaders(), body:JSON.stringify(body)
  });
  document.getElementById('savOut').textContent = JSON.stringify(await r.json(), null, 2);
}
async function auditCredits(){
  const r = await fetch('/api/credits/audit', {headers:authHeaders()});
  document.getElementById('savOut').textContent = JSON.stringify(await r.json(), null, 2);
}
async function registerAsset(){
  const body = {
    asset_id: document.getElementById('cmAsset').value,
    owner_id: document.getElementById('cmOb').value,
    asset_kind: 'physical_stock',
    unit: document.getElementById('cmUnit').value,
    total_available: '500'
  };
  const r = await fetch('/api/exchange/assets', {
    method:'POST', headers:authHeaders(), body:JSON.stringify(body)
  });
  document.getElementById('exOut').textContent = JSON.stringify(await r.json(), null, 2);
}
async function createCommitment(){
  const body = {
    commitment_id: document.getElementById('cmId').value,
    asset_id: document.getElementById('cmAsset').value,
    obligor_id: document.getElementById('cmOb').value,
    beneficiary_id: document.getElementById('cmBen').value,
    quantity: document.getElementById('cmQty').value,
    unit_label: document.getElementById('cmUnit').value,
    fallback_terms: 'Pre-authorized local capacity fallback'
  };
  const r = await fetch('/api/exchange/commitments', {
    method:'POST', headers:authHeaders(), body:JSON.stringify(body)
  });
  document.getElementById('exOut').textContent = JSON.stringify(await r.json(), null, 2);
}
async function recordReceipt(){
  const body = {
    receipt_id: 'rcpt-' + Date.now(),
    commitment_id: document.getElementById('cmId').value,
    beneficiary_id: document.getElementById('cmBen').value,
    quantity: document.getElementById('cmQty').value
  };
  const r = await fetch('/api/exchange/receipts', {
    method:'POST', headers:authHeaders(), body:JSON.stringify(body)
  });
  document.getElementById('exOut').textContent = JSON.stringify(await r.json(), null, 2);
}
async function recordOffset(){
  const body = {
    offset_id: 'off-' + Date.now(),
    commitment_id: document.getElementById('cmId').value,
    obligor_id: document.getElementById('cmOb').value,
    beneficiary_id: document.getElementById('cmBen').value,
    new_beneficiary_id: document.getElementById('cmThird').value,
    quantity: document.getElementById('cmQty').value
  };
  const r = await fetch('/api/exchange/offsets', {
    method:'POST', headers:authHeaders(), body:JSON.stringify(body)
  });
  document.getElementById('exOut').textContent = JSON.stringify(await r.json(), null, 2);
}
async function submitExclusion(){
  const origins = document.getElementById('exOrigins').value
    .split(',').map(s => s.trim()).filter(Boolean);
  const body = {
    exclusion_id: 'excl-' + Date.now(),
    actor_id: document.getElementById('exActor').value,
    actor_category: 'bank',
    violation_kind: 'fractional_unbacked_issuance',
    corroborating_origins: origins
  };
  const r = await fetch('/api/exclusions', {
    method:'POST', headers:authHeaders(), body:JSON.stringify(body)
  });
  document.getElementById('exclOut').textContent = JSON.stringify(await r.json(), null, 2);
}
async function listExclusions(){
  const r = await fetch('/api/exclusions');
  document.getElementById('exclOut').textContent = JSON.stringify(await r.json(), null, 2);
}
async function exportRecoveryKit(){
  const body = {
    node_id: document.getElementById('node').value,
    owner_id: document.getElementById('owner').value,
    passphrase: document.getElementById('recPass').value
  };
  const r = await fetch('/api/recovery/export', {
    method:'POST', headers:authHeaders(), body:JSON.stringify(body)
  });
  const d = await r.json();
  if (r.ok && d.kit_sha256) localStorage.setItem('siri_last_recovery_kit', JSON.stringify(d));
  document.getElementById('recOut').textContent = JSON.stringify(d, null, 2);
}
async function verifyRecoveryKit(){
  const raw = localStorage.getItem('siri_last_recovery_kit');
  if (!raw) { document.getElementById('recOut').textContent = 'Export a kit first.'; return; }
  const r = await fetch('/api/recovery/verify-restore', {
    method:'POST',
    headers:authHeaders(),
    body:JSON.stringify({
      kit: JSON.parse(raw),
      passphrase: document.getElementById('recPass').value,
      rotate_and_revoke_old_key: false
    })
  });
  document.getElementById('recOut').textContent = JSON.stringify(await r.json(), null, 2);
}
const rawParams = window.location.hash.length > 1
  ? window.location.hash.slice(1)
  : window.location.search.slice(1);
const qs = new URLSearchParams(rawParams);
if (qs.get('pub')) localStorage.setItem('siri_home_pub', qs.get('pub'));
if (qs.get('npub')) localStorage.setItem('siri_npub', qs.get('npub'));
if (qs.get('key')) localStorage.setItem('siri_ckey', qs.get('key'));
if (qs.get('nrelays')) localStorage.setItem('siri_nrelays', qs.get('nrelays'));
if (qs.get('lan')) localStorage.setItem('siri_lan_base', qs.get('lan'));
if (qs.get('relays')) localStorage.setItem('siri_relays', qs.get('relays'));
if (qs.get('host')) document.getElementById('node').value = qs.get('host');
if (window.location.hash.length > 1 && history.replaceState) {
  history.replaceState(null, '', window.location.pathname);
}
refreshPairBadge();
loadProbe();
refreshDashboard();
renderOfflineQueue();
refreshPoolJobs();
const urlCode = qs.get('code');
if (urlCode) { claimPairCode(urlCode); }
window.addEventListener('online', flushOfflineQueue);
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(() => {});
}
</script>
</body>
</html>
"""


def get_pwa_html() -> str:
    from siri.live import WEB

    return (WEB.parent / "index.html").read_text(encoding="utf8")


def workspace_assets(app: FastAPI) -> None:
    from siri.live import WEB

    @app.get("/live/{name}", include_in_schema=False)
    def asset(name: str) -> Response:
        if name not in {
            "workspace.css",
            "workspace-auth.js",
            "workspace.js",
            "guide.js",
            "efficiency.js",
            "engine-policy.json",
            "platform.json",
            "guide-rules.json",
            "sensors.js",
            "install-model.js",
            "assets.json",
            "models.js",
        }:
            return Response(status_code=404)
        return FileResponse(WEB / name, headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/favicon.png", include_in_schema=False)
    def workspace_icon() -> FileResponse:
        return FileResponse(_FAVICON_PATH, media_type="image/png")


def get_classic_html() -> str:
    """Return the shared mobile-ready SIRI PWA HTML shell (served by both nodes & relays)."""
    return _OPT_IN_HTML


def create_node_app(
    *,
    database_url: str,
    registry: PlatformRegistry | None = None,
    execute_install_commands: bool = False,
    monitor_poll_interval_s: float = 15.0,
    condition_probe: Callable[[], DeviceConditionSnapshot] = probe_live_host_conditions,
    require_pairing_for_remote: bool = False,
    host_node_id: str = "local-node",
    bind_port: int = 8420,
    relay_urls: list[str] | None = None,
    home_keypair: Ed25519KeyPair | None = None,
    relay_poll_interval_s: float = 1.5,
    pwa_url: str | None = None,
    nostr_relays: list[str] | None = None,
    nostr_keypair: NostrKeyPair | None = None,
    channel_key_hex: str | None = None,
    pool_lease_ttl_seconds: int = 300,
    artifact_roots: Sequence[Path] | None = None,
    direct_endpoints: Sequence[str] | None = None,
    address_book: PeerAddressBook | None = None,
    experiment_ledger: ReplicatedExperimentLedger | None = None,
    live_answer_fn: Callable[[str], tuple[str, str, float]] | None = None,
    live_answer_rich_fn: Callable[[str], dict[str, Any]] | None = None,
    live_stream_fn: StreamFn | None = None,
    workspace_chat_fn: StreamFn | None = None,
    chat_router: Callable[[str], tuple[str, StreamFn]] | None = None,
    active_model_label: str = "local-sovereign-model",
    active_backend_name: str = "mock",
    active_adapter_sha256: str | None = None,
    live_model_unavailable: bool = False,
    rate_guard: Any | None = None,
    enable_auto_research: bool = False,
    isolated_fixture: bool = False,
    research_poll_interval_s: float = 30.0,
) -> FastAPI:
    """Create the FastAPI local node, background monitors & mobile-ready Opt-In PWA."""
    reg = registry or PlatformRegistry()
    machine = NodeOnboardingMachine(database_url=database_url, registry=reg)
    pairing = PhonePairingManager(database_url=database_url)
    node_kp = home_keypair or Ed25519KeyPair(key_id=host_node_id)
    configured_relays = [u.rstrip("/") for u in (relay_urls or []) if u.strip()]
    configured_nostr = [u.strip() for u in (nostr_relays or []) if u.strip()]
    n_kp = nostr_keypair or NostrKeyPair()
    ch_key = channel_key_hex or secrets.token_hex(32)
    nostr_bridge = NostrHomeNodeBridge(
        database_url=database_url,
        nostr_keypair=n_kp,
        channel_key_hex=ch_key,
        host_node_id=host_node_id,
    )
    nostr_loop = BackgroundNostrBridgeLoop(
        bridge=nostr_bridge,
        relay_wss_urls=configured_nostr,
    )
    relay_poller = HomeNodeRelayPoller(
        database_url=database_url,
        home_keypair=node_kp,
        host_node_id=host_node_id,
    )
    relay_loop = BackgroundRelayPollerLoop(
        poller=relay_poller,
        relay_urls=configured_relays,
        poll_interval_s=relay_poll_interval_s,
    )
    monitor = BackgroundConditionMonitor(
        poll_interval_s=monitor_poll_interval_s,
        condition_probe=condition_probe,
        on_tick=machine.evaluate_all_active_nodes,
    )

    def _is_loopback(request: Request) -> bool:
        if request.headers.get("X-SIRI-Remote-Client"):
            return False
        client_host = request.client.host if request.client else ""
        return client_host in {"127.0.0.1", "::1", "localhost", "testclient"}

    def _require_control_auth(request: Request, scope: str) -> None:
        if not require_pairing_for_remote or _is_loopback(request):
            return
        tok = request.headers.get("X-SIRI-Phone-Token")
        if pairing.verify_token(tok, required_scope=scope) is None:
            raise HTTPException(
                status_code=401,
                detail="Remote phone pairing required (missing, expired, or revoked token).",
            )

    from siri.research.daemon import AutonomousResearchDaemon

    auto_research_pool = PoolScheduler(
        database_url=database_url,
        lease_ttl_seconds=pool_lease_ttl_seconds,
    )
    research_daemon = AutonomousResearchDaemon(
        database_url=database_url,
        pool_scheduler=auto_research_pool,
        poll_interval_s=research_poll_interval_s,
    )

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await monitor.start()
        await relay_loop.start()
        await nostr_loop.start()
        if enable_auto_research:
            await research_daemon.start()
        try:
            yield
        finally:
            if live_service:
                await live_service.close()
            await research_daemon.stop()
            await nostr_loop.stop()
            await relay_loop.stop()
            await monitor.stop()

    app = FastAPI(title="SIRI Zero-Setup Sovereign Node", version="0.1.0", lifespan=_lifespan)
    from siri.identity.service import Commands, install

    commands = Commands(database_url)
    install(app, commands)

    # Pre-v2 clients can neither select a private account by name nor sign on its behalf.
    # Exercise their compatibility handlers only inside explicit in-process fixture tests.
    @app.middleware("http")
    async def owner_boundary(request: Request, call_next: Callable[[Request], Any]) -> Response:
        path = request.url.path.rstrip("/")
        protected = path.startswith(
            (
                "/api/value/",
                "/api/exchange/",
                "/api/recovery/",
                "/api/negotiations",
                "/api/exclusions",
                "/api/catalog/",
                "/api/credits/",
            )
        )
        fixture = (
            isolated_fixture and request.client is not None and request.client.host == "testclient"
        )
        if (
            protected
            and not fixture
            and path not in {"/api/credits/policy", "/api/credits/record-work"}
        ):
            return JSONResponse({"detail": "Owner proof required. Use the signed workspace."}, 403)
        return await call_next(request)  # type: ignore[no-any-return]

    live_service = live_api.install(
        app, database_url, live_stream_fn, active_model_label, active_backend_name == "mock"
    )
    if live_service is not None:
        live_service.workspace_chat = workspace_chat_fn
        live_service.chat_router = chat_router
    app.state.research_daemon = research_daemon

    @app.get("/api/research/status")
    def api_research_status() -> dict[str, Any]:
        return research_daemon.status_dict()

    @app.post("/api/research/tick")
    def api_research_tick(request: Request) -> dict[str, Any]:
        _require_control_auth(request, "write")
        return research_daemon.run_tick().model_dump(mode="json")

    @app.get("/api/research/decisions")
    def api_research_decisions(limit: int = 20) -> dict[str, Any]:
        decisions = research_daemon.allocator.list_decisions(limit=limit)
        items = [d.model_dump(mode="json") for d in decisions]
        return {"decision_count": len(items), "decisions": items}

    @app.get("/", response_class=HTMLResponse)
    def workspace(request: Request) -> HTMLResponse:
        html = get_pwa_html().replace('href="./live/"', 'href="/live"')
        if live_api.local_only(request):
            html = html.replace("<body>", '<body data-node="1">')
        return HTMLResponse(html, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})

    workspace_assets(app)

    @app.get("/classic.html", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        if live_service and live_api.local_only(request):
            return HTMLResponse(
                _OPT_IN_HTML.replace(
                    '<span id="pairBadge"',
                    '<a href="/live" style="color:#67e8f9;font-weight:600">Live observations</a>'
                    ' <span id="pairBadge"',
                    1,
                )
            )
        return HTMLResponse(_OPT_IN_HTML)

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(_FAVICON_PATH, media_type="image/png")

    @app.get("/logo.jpeg")
    def logo() -> FileResponse:
        return FileResponse(_LOGO_PATH, media_type="image/jpeg")

    @app.get("/sw.js")
    def service_worker() -> Response:
        mobile_spec = next(
            (s for s in reg.list_platforms() if s.platform_id == "mobile_pwa"),
            reg.list_platforms()[0],
        )
        manifest = build_background_service_manifest(node_id="pwa", spec=mobile_spec)
        return Response(content=manifest.content, media_type="application/javascript")

    @app.get("/api/monitor")
    def api_monitor() -> dict[str, Any]:
        return {
            "running": monitor.running,
            "tick_count": monitor.tick_count,
            "poll_interval_s": monitor.poll_interval_s,
            "last_snapshot": (
                monitor.last_snapshot.model_dump() if monitor.last_snapshot else None
            ),
        }

    @app.get("/api/daemon/{node_id}")
    def api_daemon(node_id: str, host: str = "127.0.0.1", port: int = 8420) -> dict[str, Any]:
        probe = probe_local_platform()
        spec = reg.match_platform(probe)
        return build_background_service_manifest(
            node_id=node_id, spec=spec, host=host, port=port
        ).model_dump()

    @app.get("/manifest.json")
    def pwa_manifest() -> JSONResponse:
        return JSONResponse(
            {
                "name": "SIRI Sovereign Node",
                "short_name": "SIRI",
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

    @app.get("/api/probe")
    def api_probe() -> dict[str, Any]:
        return probe_local_platform().model_dump()

    @app.get("/api/platforms")
    def api_platforms() -> list[dict[str, Any]]:
        return [spec.model_dump() for spec in reg.list_platforms()]

    @app.get("/api/formal-check")
    def api_formal_check() -> dict[str, Any]:
        return check_node_onboarding_fsm_spec().model_dump()

    @app.get("/api/connect-info")
    def api_connect_info() -> dict[str, Any]:
        lan_ip = detect_lan_ip()
        return {
            "host_node_id": host_node_id,
            "home_pubkey_hex": node_kp.public_key_hex,
            "nostr_pubkey_hex": n_kp.pubkey_hex,
            "pwa_url": pwa_url,
            "lan_ip": lan_ip,
            "phone_base_url": f"http://{lan_ip}:{bind_port}",
            "relay_urls": configured_relays,
            "nostr_relays": configured_nostr,
            "nostr_connected_relays": sorted(nostr_loop.connected_relays),
            "relay_poller_running": relay_loop.running,
            "require_pairing_for_remote": require_pairing_for_remote,
            "paired_phones": [p.model_dump() for p in pairing.list_paired_phones()],
        }

    @app.get("/api/pair/qr.svg")
    def api_pair_qr(url: str) -> Response:
        return Response(content=render_qr_svg(url), media_type="image/svg+xml")

    @app.post("/api/pair/create")
    def api_pair_create(request: Request) -> dict[str, Any]:
        if require_pairing_for_remote and not _is_loopback(request):
            raise HTTPException(
                status_code=403,
                detail="Pairing codes may only be generated locally on the host machine.",
            )
        return pairing.create_challenge(
            host_node_id=host_node_id,
            port=bind_port,
            relay_urls=configured_relays,
            home_pubkey_hex=node_kp.public_key_hex,
            pwa_url=pwa_url,
            nostr_relays=configured_nostr,
            nostr_pubkey_hex=n_kp.pubkey_hex,
            channel_key_hex=ch_key,
        ).model_dump()

    @app.post("/api/pair/claim")
    def api_pair_claim(req: PairClaimRequest) -> dict[str, Any]:
        try:
            paired = pairing.claim_challenge(
                challenge_code=req.challenge_code,
                phone_device_id=req.phone_device_id,
                phone_label=req.phone_label,
            )
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return paired.model_dump()

    @app.post("/api/pair/revoke/{phone_device_id}")
    def api_pair_revoke(phone_device_id: str, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        count = pairing.revoke_phone(phone_device_id=phone_device_id)
        return {"phone_device_id": phone_device_id, "revoked_sessions": count}

    @app.post("/api/opt-in")
    def api_opt_in(contract: OptInContract, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        snap = machine.opt_in_and_setup(
            opt_in=contract,
            execute_install_commands=execute_install_commands,
        )
        return snap.model_dump()

    @app.get("/api/status/{node_id}")
    def api_status(node_id: str) -> dict[str, Any]:
        try:
            return machine.get_status(node_id).model_dump()
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/conditions/{node_id}")
    def api_conditions(
        node_id: str, snapshot: DeviceConditionSnapshot, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            return machine.evaluate_conditions(node_id=node_id, conditions=snapshot).model_dump()
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/pause/{node_id}")
    def api_pause(node_id: str, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            return machine.pause(node_id).model_dump()
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/resume/{node_id}")
    def api_resume(node_id: str, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            return machine.resume(node_id).model_dump()
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/withdraw/{node_id}")
    def api_withdraw(node_id: str, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            return machine.withdraw(node_id).model_dump()
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- Peer-to-Peer Blockchain-Free Signed Agreement Sync Endpoints ---
    commitments = SignedCommitmentStore(database_url=database_url)
    artifact_store = ContentAddressedArtifactStore(roots=artifact_roots)
    peer_book = address_book or PeerAddressBook()
    exp_ledger = experiment_ledger or ReplicatedExperimentLedger()
    self_direct = (
        [u.rstrip("/") for u in direct_endpoints if u.strip()]
        if direct_endpoints
        else [f"http://{detect_lan_ip()}:{bind_port}"]
    )
    self_peer_record = create_signed_peer_record(
        keypair=node_kp,
        display_name=host_node_id,
        direct_endpoints=self_direct,
        relay_endpoints=configured_relays,
    )
    from siri.crypto_gate import constitution as law
    from siri.storage.participation import Admission, DecisionIndex

    verification = create_session_factory(database_url)

    @app.exception_handler(gate.Held)
    async def held_action(request: Request, exc: gate.Held) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={
                "state": "HeldForEvidence",
                "detail": exc.reason,
                "intent": exc.intent if _is_loopback(request) else None,
            },
        )

    def admit(action: str, actor: str, env: SignedEnvelope) -> None:
        if actor == self_peer_record.peer_id and env.public_key_hex == node_kp.public_key_hex:
            return
        with verification.begin() as db:
            gate.serialize(db)
            gate.require(db, action, "mesh/" + action, {actor: env.public_key_hex}, env.payload)

    def authorized(action: str, actor: str, env: SignedEnvelope) -> bool:
        if actor == self_peer_record.peer_id and env.public_key_hex == node_kp.public_key_hex:
            return True
        with verification() as db:
            try:
                idx = db.get(DecisionIndex, gate.mesh_index(action, actor, env.payload))
                decision = db.get(Admission, idx.admission) if idx else None
                if (
                    not decision
                    or decision.intent["parties"] != {actor: env.public_key_hex}
                    or decision.intent["action"] != action
                    or decision.intent["terms_sha256"] != gate.digest(env.payload)
                ):
                    return False
                gate.revalidate(db, decision)
            except (gate.Held, ValueError):
                return False
            return True

    peer_book.authorized = authorized
    exp_ledger.authorized = authorized
    peer_book.admit = admit
    exp_ledger.admit = admit
    peer_book.upsert_peer(self_peer_record)
    app.state.artifact_store = artifact_store
    app.state.peer_book = peer_book
    app.state.experiment_ledger = exp_ledger
    app.state.peer_record = self_peer_record
    app.state.peer_id = self_peer_record.peer_id
    from siri.crypto_gate.primitives import SignedEnvelope as _SignedEnv
    from siri.crypto_gate.schema import TrustProfile as _TrustProfile
    from siri.node.rate_guard import RepeatAttackDamper, TrafficLane
    from siri.node.security_guard import DualGateMeshGuard, MeshActionKind

    damper: RepeatAttackDamper = (
        rate_guard
        if isinstance(rate_guard, RepeatAttackDamper)
        else RepeatAttackDamper(unknown_rate_per_sec=100.0, unknown_burst=200.0)
    )
    security_guard = DualGateMeshGuard(
        exclusion_registry=ProvenExclusionRegistry(database_url=database_url)
    )
    app.state.security_guard = security_guard
    app.state.rate_guard = damper
    pool_scheduler = PoolScheduler(
        database_url=database_url,
        lease_ttl_seconds=pool_lease_ttl_seconds,
    )

    @app.middleware("http")
    async def layer0_repeat_attack_damper(
        request: Request,
        call_next: Callable[[Request], Any],
    ) -> Any:
        # Guard P2P ingress routes before JSON parsing, crypto verification, DB, or AI work
        path = request.url.path
        if path == "/live" or path.startswith("/api/live/"):
            blocked = live_api.gate(request)
            if blocked is not None:
                return blocked
        if not path.startswith("/api/p2p/") or path == "/api/p2p/security/damper":
            return await call_next(request)

        src_ip = request.headers.get("X-SIRI-Source-IP") or (
            request.client.host if request.client else "127.0.0.1"
        )
        hdr_peer = request.headers.get("X-SIRI-Peer-ID")
        hdr_pub = request.headers.get("X-SIRI-Pubkey")
        phone_tok = request.headers.get("X-SIRI-Phone-Token")
        hdr_lane = request.headers.get("X-SIRI-Lane")

        lane: TrafficLane
        is_loopback = src_ip in {"127.0.0.1", "::1", "testclient"}
        if (phone_tok and pairing.verify_token(phone_tok) is not None) or (
            hdr_lane == "owner_phone" and is_loopback
        ):
            lane = "owner_phone"
        elif is_loopback and not hdr_peer and not hdr_pub:
            # Localhost loopback admin/test requests without spoofed external IP
            lane = "owner_phone"
        else:
            lane = "unknown"

        raw_cl = request.headers.get("content-length")
        content_len = int(raw_cl) if raw_cl and raw_cl.isdigit() else 0
        decision = damper.check_ingress(
            lane=lane,
            source_ip=src_ip,
            peer_id=hdr_peer,
            pubkey_hex=hdr_pub,
            content_length=content_len,
            puzzle_challenge=request.headers.get("X-SIRI-Puzzle-Challenge"),
            puzzle_nonce=request.headers.get("X-SIRI-Puzzle-Nonce"),
        )
        if not decision.allowed:
            return JSONResponse(
                status_code=decision.status_code,
                content=decision.model_dump(),
            )
        return await call_next(request)

    _allowed_actions: dict[str, MeshActionKind] = {
        "admit_peer": "admit_peer",
        "accept_checkpoint": "accept_checkpoint",
        "adopt_release": "adopt_release",
        "raise_exposure": "raise_exposure",
    }

    @app.post("/api/p2p/security/evaluate")
    def api_p2p_security_evaluate(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
        raw_action = str(payload.get("action", "admit_peer"))
        action_kind = _allowed_actions.get(raw_action)
        if action_kind is None:
            raise HTTPException(status_code=400, detail=f"Unsupported action '{raw_action}'.")
        import math

        try:
            env = _SignedEnv.model_validate(payload["signed_envelope"])
            exposure = float(payload.get("requested_exposure_units", 10))
            if not math.isfinite(exposure) or exposure < 0:
                raise ValueError
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail="Invalid signed request") from exc
        peer_id_str = str(payload.get("peer_id") or env.signer_id)
        context = "mesh/" + action_kind
        receipt = security_guard.evaluate_action(
            action=action_kind,
            peer_id=peer_id_str,
            signed_envelope=env,
            truth_observations=[],
            trust_profile=_TrustProfile(peer_id=peer_id_str, activity_context=context),
            requested_exposure_units=exposure,
            require_hybrid_pq=True,
        )
        if receipt.status == "blocked":
            src_ip = request.headers.get("X-SIRI-Source-IP")
            damper.record_strike(
                source_ip=src_ip,
                peer_id=peer_id_str,
                pubkey_hex=env.public_key_hex,
                reason=receipt.plain_english_summary[:80],
            )
        result = receipt.model_dump(mode="json")
        if receipt.intent and _is_loopback(request):
            result["intent"] = receipt.intent
        return result

    @app.get("/api/p2p/security/receipts")
    def api_p2p_security_receipts() -> dict[str, Any]:
        return {
            "receipt_count": len(security_guard.receipts),
            "receipts": [r.model_dump(mode="json") for r in security_guard.receipts],
        }

    @app.get("/api/p2p/security/damper")
    def api_p2p_security_damper() -> dict[str, Any]:
        return damper.snapshot().model_dump(mode="json")

    @app.get("/api/p2p/policy")
    def participation_policy() -> dict[str, Any]:
        with verification() as db:
            return law.status(db)

    @app.get("/api/p2p/identity")
    def api_p2p_identity() -> dict[str, Any]:
        return self_peer_record.model_dump(mode="json")

    @app.get("/api/p2p/peers")
    def api_p2p_peers() -> dict[str, Any]:
        peers = [p.model_dump(mode="json") for p in peer_book.list_peers()]
        return {"peer_count": len(peers), "peers": peers, "relays": peer_book.list_relays()}

    @app.post("/api/p2p/peers/gossip")
    def api_p2p_peers_gossip(payload: dict[str, Any]) -> dict[str, Any]:
        incoming = [PeerRecord.model_validate(r) for r in payload.get("peers", [])]
        try:
            merged = peer_book.merge_peers(incoming)
        except gate.Held:
            raise
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {
            "merged": merged,
            "peers": [p.model_dump(mode="json") for p in peer_book.list_peers()],
            "relays": peer_book.list_relays(),
        }

    @app.post("/api/p2p/invite")
    def api_p2p_invite(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        hours = float((payload or {}).get("expires_in_hours", 24.0))
        others = [p for p in peer_book.list_peers() if p.peer_id != self_peer_record.peer_id]
        inv = create_household_invitation(
            inviter_keypair=node_kp,
            inviter_peer=self_peer_record,
            bootstrap_peers=others,
            relay_endpoints=peer_book.list_relays(),
            expires_in_hours=hours,
        )
        return inv.model_dump(mode="json")

    @app.get("/api/p2p/experiments")
    def api_p2p_experiments() -> dict[str, Any]:
        exps = [e.model_dump(mode="json") for e in exp_ledger.list_experiments()]
        return {"experiment_count": len(exps), "experiments": exps}

    @app.post("/api/p2p/experiments/sync")
    def api_p2p_experiments_sync(payload: dict[str, Any]) -> dict[str, Any]:
        merged = 0
        for row in payload.get("experiments", []):
            st = ReplicatedExperimentState.model_validate(row)
            try:
                if exp_ledger.upsert(st):
                    merged += 1
            except gate.Held:
                raise
            except PermissionError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "merged": merged,
            "experiments": [e.model_dump(mode="json") for e in exp_ledger.list_experiments()],
        }

    @app.get("/api/ask/status")
    def api_ask_status() -> dict[str, Any]:
        is_sim = active_backend_name.lower() in {"mock", "deterministic"}
        return {
            "active_model_label": active_model_label,
            "backend_name": active_backend_name,
            "adapter_sha256": active_adapter_sha256,
            "is_simulated": is_sim,
            "live_model_unavailable": live_model_unavailable,
            "workspace_stream": bool(workspace_chat_fn and live_service),
            "live_model_wired": (
                not live_model_unavailable
                and (live_answer_rich_fn is not None or live_answer_fn is not None)
            ),
            "peer_id": self_peer_record.peer_id,
        }

    @app.post("/api/p2p/ask")
    def api_p2p_ask(payload: dict[str, Any]) -> dict[str, Any]:
        import time as _time

        if live_model_unavailable:
            raise HTTPException(
                status_code=503,
                detail=(
                    "No live local model is configured on this node. Start with "
                    "`--backend mlx` or `--backend ollama` (or `--backend mock` for tests)."
                ),
            )
        question = str(payload.get("question", "")).strip()
        if not question:
            raise HTTPException(status_code=400, detail="question must be non-empty.")
        qid = f"q-{secrets.token_hex(6)}"
        t_start = _time.perf_counter()
        cited_records: list[str] = []
        reasoning = ""
        if live_answer_rich_fn is not None:
            rich = live_answer_rich_fn(question)
            answer = str(rich.get("answer", ""))
            ep_status = str(rich.get("epistemic_status") or "unknown")
            conf = float(rich.get("confidence", 0.5))
            raw_sources = rich.get("cited_records")
            if isinstance(raw_sources, list):
                cited_records = [c for c in raw_sources if isinstance(c, str) and c.strip()]
            reasoning = str(rich.get("reasoning", ""))
        elif live_answer_fn is not None:
            answer, ep_status, conf = live_answer_fn(question)
        else:
            from siri.eval.parser import parse_model_response
            from siri.inference.base import GenerationRequest
            from siri.inference.mock import MockBackend

            be = MockBackend(profile="specialized")
            resp = be.generate(
                GenerationRequest(
                    model_ref="local-sovereign-model",
                    system_prompt=(
                        "Answer concisely in JSON with keys answer, epistemic_status, confidence."
                    ),
                    user_prompt=question,
                    temperature=0.0,
                    max_tokens=256,
                )
            )
            parsed = parse_model_response(resp.raw_text)
            answer = parsed.answer
            ep_status = parsed.epistemic_status or "unknown"
            conf = parsed.confidence
            cited_records = list(parsed.cited_records)
            reasoning = parsed.reasoning

        latency_ms = round((_time.perf_counter() - t_start) * 1000.0, 2)
        is_sim = active_backend_name.lower() in {"mock", "deterministic"}
        ans_peer_id = derive_peer_id(node_kp.public_key_hex)
        if ep_status not in {"hypothesis", "inference", "belief", "unknown", "verified_fact"}:
            ep_status = "unknown"
        if ep_status == "verified_fact":
            ep_status = "unknown"
            if not is_sim and live_answer_rich_fn is not None and answer.strip() and cited_records:
                try:
                    with verification.begin() as db:
                        gate.serialize(db)
                        gate.require(
                            db,
                            "verify_answer",
                            "information",
                            {ans_peer_id: node_kp.public_key_hex},
                            {
                                "question": question,
                                "answer": answer,
                                "sources": cited_records,
                                "model": active_model_label,
                                "adapter": active_adapter_sha256,
                            },
                        )
                    ep_status = "verified_fact"
                except gate.Held:
                    pass
        signed = node_kp.sign_payload(
            {
                "question_id": qid,
                "answering_peer_id": ans_peer_id,
                "question": question,
                "answer": answer,
                "epistemic_status": ep_status,
                "confidence": conf,
                "cited_records": cited_records,
                "backend_name": active_backend_name,
                "model_ref": active_model_label,
                "adapter_sha256": active_adapter_sha256,
                "is_simulated": is_sim,
            }
        )
        return {
            "question_id": qid,
            "answering_peer_id": ans_peer_id,
            "answer": answer,
            "epistemic_status": ep_status,
            "confidence": conf,
            "cited_records": cited_records,
            "reasoning": reasoning,
            "active_model_label": active_model_label,
            "backend_name": active_backend_name,
            "model_ref": active_model_label,
            "adapter_sha256": active_adapter_sha256,
            "is_simulated": is_sim,
            "latency_ms": latency_ms,
            "signed_envelope": signed.model_dump(mode="json"),
        }

    @app.get("/api/p2p/artifacts")
    def api_p2p_artifacts() -> dict[str, Any]:
        manifests = [m.model_dump() for m in artifact_store.list_manifests()]
        return {"artifact_count": len(manifests), "artifacts": manifests}

    @app.get("/api/p2p/artifacts/{tree_sha256}/manifest")
    def api_p2p_artifact_manifest(tree_sha256: str) -> dict[str, Any]:
        manifest = artifact_store.get_manifest(tree_sha256)
        if manifest is None:
            raise HTTPException(
                status_code=404,
                detail=f"Artifact tree '{tree_sha256}' not found on this node.",
            )
        return manifest.model_dump()

    @app.get("/api/p2p/artifacts/{tree_sha256}/file/{relative_path:path}")
    def api_p2p_artifact_file(tree_sha256: str, relative_path: str) -> Response:
        try:
            file_path, expected_sha = artifact_store.resolve_file(tree_sha256, relative_path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return Response(
            content=file_path.read_bytes(),
            media_type="application/octet-stream",
            headers={"X-SIRI-Artifact-SHA256": expected_sha},
        )

    @app.get("/api/p2p/records")
    def api_p2p_records(
        participant_id: str | None = None,
        commitment_id: str | None = None,
    ) -> dict[str, Any]:
        records = [
            r.model_dump(mode="json")
            for r in commitments.export_records(
                participant_id=participant_id,
                commitment_id=commitment_id,
            )
        ]
        audit = commitments.audit_store()
        return {
            "state_fingerprint": audit.state_fingerprint,
            "record_count": len(records),
            "records": records,
        }

    @app.get("/api/p2p/audit")
    def api_p2p_audit() -> dict[str, Any]:
        return commitments.audit_store().model_dump()

    @app.post("/api/p2p/sync")
    def api_p2p_sync(payload: PeerRecordsPayload) -> dict[str, Any]:
        try:
            audit = commitments.sync_records(payload.records)
        except (CommitmentIntegrityViolation, ExposureGateViolation) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return audit.model_dump()

    @app.post("/api/p2p/pull-from-peer")
    def api_p2p_pull(req: PeerPullRequest, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "p2p:sync")
        try:
            res = pull_and_sync_from_peer(
                local_store=commitments,
                peer_url=req.peer_url,
                participant_id=req.participant_id,
            )
        except (CommitmentIntegrityViolation, ExposureGateViolation, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return res.model_dump()

    # --- Phone/Web Cooperative Compute Pool Endpoints ---
    def _pool_http_error(exc: Exception) -> HTTPException:
        if isinstance(exc, PermissionError):
            return HTTPException(status_code=403, detail=str(exc))
        msg = str(exc)
        status = 404 if "not found" in msg.lower() or "unknown " in msg.lower() else 400
        return HTTPException(status_code=status, detail=msg)

    @app.post("/api/pool/submit")
    def api_pool_submit(req: PoolJobSubmitRequest, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "pool:submit")
        specs = (
            list(req.unit_specs)
            if req.unit_specs is not None
            else [
                UnitSpec(unit_id=f"{req.job_id}-{u}", required_memory_gb=req.required_memory_gb)
                for u in req.units
            ]
        )
        try:
            job = pool_scheduler.submit_job(
                job_id=req.job_id,
                requester_id=req.submitter_id,
                origin_device_id=req.origin_device_id or req.submitter_id,
                workload_class=req.workload_class,
                workload_version=req.workload_version,
                goal=req.goal or f"Cooperative {req.workload_class} job",
                completion_condition=req.completion_condition,
                units=specs,
                required_independent_evidence=req.required_independent_evidence,
                priority=req.priority,
            )
        except Exception as exc:
            raise _pool_http_error(exc) from exc
        return job.model_dump()

    @app.get("/api/pool/jobs")
    def api_pool_list_jobs() -> list[dict[str, Any]]:
        return [j.model_dump() for j in pool_scheduler.list_jobs()]

    @app.get("/api/pool/jobs/{job_id}")
    def api_pool_job(job_id: str) -> dict[str, Any]:
        try:
            job = pool_scheduler.get_job_status(job_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return job.model_dump()

    @app.get("/api/pool/jobs/{job_id}/units")
    def api_pool_job_units(job_id: str) -> list[dict[str, Any]]:
        try:
            units = pool_scheduler.list_unit_views(job_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return [u.model_dump() for u in units]

    @app.post("/api/pool/jobs/{job_id}/cancel")
    def api_pool_job_cancel(
        job_id: str, req: PoolJobCancelRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "pool:submit")
        try:
            snap = pool_scheduler.cancel_job(
                job_id=job_id,
                requester_id=req.requester_id,
                reason=req.reason,
            )
        except (PermissionError, ValueError) as exc:
            raise _pool_http_error(exc) from exc
        return snap.model_dump()

    @app.get("/api/pool/jobs/{job_id}/export")
    def api_pool_job_export(job_id: str) -> dict[str, Any]:
        try:
            bundle = pool_scheduler.export_job_record(job_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return bundle.model_dump()

    @app.get("/api/pool/jobs/{job_id}/export.csv")
    def api_pool_job_export_csv(job_id: str) -> Response:
        try:
            bundle = pool_scheduler.export_job_record(job_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "job_id",
                "unit_id",
                "state",
                "attempt",
                "required_memory_gb",
                "submitted_by_device_id",
                "submitted_by_owner_id",
                "verified_by_device_id",
                "verified_by_owner_id",
                "accepted_result_json",
                "dispute_count",
                "updated_at",
                "export_sha256",
            ]
        )
        for u in bundle.units:
            if u.state == "Split":
                continue
            writer.writerow(
                [
                    bundle.job_id,
                    u.unit_id,
                    u.state,
                    u.attempt,
                    u.required_memory_gb,
                    u.submitted_by_device_id or "",
                    u.submitted_by_owner_id or "",
                    u.verified_by_device_id or "",
                    u.verified_by_owner_id or "",
                    json.dumps(u.accepted_result, sort_keys=True)
                    if u.accepted_result is not None
                    else "",
                    len(u.disputes),
                    u.updated_at,
                    bundle.export_sha256,
                ]
            )
        safe_id = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in job_id)
        return Response(
            content=buf.getvalue().encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="siri-job-{safe_id}.csv"',
            },
        )

    @app.get("/api/pool/jobs/{job_id}/telemetry")
    def api_pool_job_telemetry(
        job_id: str,
        bytes_sent: int = 0,
        bytes_received: int = 0,
        energy_wh: float | None = None,
        hosting_cost_usd: float | None = None,
        electricity_cost_usd: float | None = None,
    ) -> dict[str, Any]:
        try:
            meas = ResourceMeasurements(
                bytes_sent=bytes_sent,
                bytes_received=bytes_received,
                energy_wh=energy_wh,
                hosting_cost_usd=hosting_cost_usd,
                electricity_cost_usd=electricity_cost_usd,
            )
            tel = compute_scheduler_job_telemetry(
                pool_scheduler,
                job_id,
                measurements=meas,
            )
        except ValueError as exc:
            raise _pool_http_error(exc) from exc
        return tel.model_dump()

    @app.get("/api/pool/telemetry/summary")
    def api_pool_telemetry_summary() -> dict[str, Any]:
        return build_quarter_end_summary(pool_scheduler).model_dump()

    @app.get("/api/pool/events")
    def api_pool_events(job_id: str | None = None) -> list[dict[str, Any]]:
        return [e.model_dump() for e in pool_scheduler.list_event_views(job_id=job_id)]

    @app.get("/api/pool/devices")
    def api_pool_devices() -> list[dict[str, Any]]:
        return [d.model_dump() for d in pool_scheduler.list_devices()]

    def pool_authorization(
        req: PoolDeviceEnrollRequest | PoolEvidenceCreateRequest, db: Any
    ) -> None:
        is_device = isinstance(req, PoolDeviceEnrollRequest)
        action = "enroll_device" if is_device else "report_evidence"
        actor = req.owner_id if isinstance(req, PoolDeviceEnrollRequest) else req.reporter_id
        env = req.authorization
        terms = {
            "action": action,
            "request": req.model_dump(mode="json", exclude={"authorization"}),
        }
        if (
            not env
            or env.signer_id != actor
            or env.payload_sha256 != gate.digest(terms)
            or not verify_signed_envelope(env, require_multihash=True)
        ):
            raise gate.Held("Signed owner or reporter request required")
        gate.serialize(db)
        person = gate.principal(db, actor, env.public_key_hex)
        if isinstance(req, PoolEvidenceCreateRequest) and person.origin != req.origin_source_id:
            raise gate.Held("Evidence origin differs from local enrollment")
        gate.require(db, action, "pool/" + action, {actor: person.public}, terms)

    @app.post("/api/pool/devices/enroll")
    def api_pool_enroll_device(
        req: PoolDeviceEnrollRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        rec = pool_scheduler.enroll_device(
            admission=(
                None
                if _is_loopback(request) and req.authorization is None
                else lambda db: pool_authorization(req, db)
            ),
            device_id=req.device_id,
            owner_id=req.owner_id,
            hardware_class=req.hardware_class,
            policy=req.policy,
            available=req.available,
            offered_memory_gb=req.offered_memory_gb,
            max_concurrent_units=req.max_concurrent_units,
            can_verify=req.can_verify,
        )
        return pool_scheduler._device_to_view(rec).model_dump()

    @app.post("/api/pool/devices/{device_id}/offer")
    def api_pool_update_offer(
        device_id: str, req: PoolDeviceOfferRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            rec = pool_scheduler.update_offer(
                device_id=device_id,
                available=req.available,
                offered_memory_gb=req.offered_memory_gb,
                max_concurrent_units=req.max_concurrent_units,
                can_verify=req.can_verify,
            )
        except ValueError as exc:
            raise _pool_http_error(exc) from exc
        if req.run_tick:
            pool_scheduler.tick()
        return pool_scheduler._device_to_view(rec).model_dump()

    @app.post("/api/pool/devices/{device_id}/withdraw")
    def api_pool_withdraw_device(
        device_id: str, req: PoolDeviceWithdrawRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            requeued = pool_scheduler.withdraw_device(
                device_id=device_id,
                reason=req.reason,
                stop_delay_ms=req.stop_delay_ms,
            )
        except ValueError as exc:
            raise _pool_http_error(exc) from exc
        pool_scheduler.tick()
        return {
            "device_id": device_id,
            "status": "withdrawn",
            "stop_delay_ms": req.stop_delay_ms,
            "requeued_units": requeued,
        }

    @app.post("/api/pool/evidence")
    def api_pool_add_evidence(
        req: PoolEvidenceCreateRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "p2p:sync")
        expires_dt: datetime | None = None
        if req.expires_at is not None:
            try:
                expires_dt = datetime.fromisoformat(req.expires_at)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        rec = pool_scheduler.add_evidence(
            admission=(
                None
                if _is_loopback(request) and req.authorization is None
                else lambda db: pool_authorization(req, db)
            ),
            evidence_id=req.evidence_id,
            workload_version=req.workload_version,
            origin_source_id=req.origin_source_id,
            reporter_id=req.reporter_id,
            verdict=req.verdict,
            expires_at=expires_dt,
        )
        pool_scheduler.tick()
        return {
            "evidence_id": rec.evidence_id,
            "workload_version": rec.workload_version,
            "origin_source_id": rec.origin_source_id,
            "verdict": rec.verdict,
        }

    @app.post("/api/pool/evidence/{evidence_id}/revoke")
    def api_pool_revoke_evidence(
        evidence_id: str, req: PoolEvidenceRevokeRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "p2p:sync")
        try:
            pool_scheduler.revoke_evidence(evidence_id=evidence_id, authority=req.authority)
        except ValueError as exc:
            raise _pool_http_error(exc) from exc
        pool_scheduler.tick()
        return {"evidence_id": evidence_id, "revoked": True}

    @app.post("/api/pool/tick")
    def api_pool_tick(request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        leased = pool_scheduler.tick()
        return {"leased_units": leased}

    @app.post("/api/pool/workers/{device_id}/poll")
    def api_pool_worker_poll(
        device_id: str, req: PoolWorkerPollRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            res = pool_scheduler.poll_worker(
                device_id=device_id,
                available=req.available,
                offered_memory_gb=req.offered_memory_gb,
                max_concurrent_units=req.max_concurrent_units,
                can_verify=req.can_verify,
                verification_limit=req.verification_limit,
            )
        except ValueError as exc:
            raise _pool_http_error(exc) from exc
        return res.model_dump()

    @app.post("/api/pool/units/{unit_id}/start")
    def api_pool_unit_start(
        unit_id: str, req: PoolUnitLeaseActionRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            unit = pool_scheduler.start_unit(
                unit_id=unit_id,
                device_id=req.device_id,
                lease_generation=req.lease_generation,
            )
        except (PermissionError, ValueError) as exc:
            raise _pool_http_error(exc) from exc
        return {
            "unit_id": unit.unit_id,
            "state": unit.state,
            "lease_generation": unit.lease_generation,
            "lease_expires_at": (
                unit.lease_expires_at.isoformat() if unit.lease_expires_at else None
            ),
        }

    @app.post("/api/pool/units/{unit_id}/heartbeat")
    def api_pool_unit_heartbeat(
        unit_id: str, req: PoolUnitLeaseActionRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            unit = pool_scheduler.renew_lease(
                unit_id=unit_id,
                device_id=req.device_id,
                lease_generation=req.lease_generation,
            )
        except (PermissionError, ValueError) as exc:
            raise _pool_http_error(exc) from exc
        return {
            "unit_id": unit.unit_id,
            "state": unit.state,
            "lease_generation": unit.lease_generation,
            "lease_expires_at": (
                unit.lease_expires_at.isoformat() if unit.lease_expires_at else None
            ),
        }

    @app.post("/api/pool/units/{unit_id}/checkpoint")
    def api_pool_unit_checkpoint(
        unit_id: str, req: PoolUnitCheckpointRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            pool_scheduler.save_checkpoint(
                unit_id=unit_id,
                device_id=req.device_id,
                lease_generation=req.lease_generation,
                checkpoint=req.checkpoint,
            )
        except ValueError as exc:
            raise _pool_http_error(exc) from exc
        return {"unit_id": unit_id, "checkpoint": req.checkpoint}

    @app.post("/api/pool/units/{unit_id}/oom")
    def api_pool_unit_oom(
        unit_id: str, req: PoolUnitOomRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            created = pool_scheduler.report_memory_exhaustion(
                unit_id=unit_id,
                device_id=req.device_id,
                lease_generation=req.lease_generation,
                observed_required_memory_gb=req.observed_required_memory_gb,
                split_payloads=req.split_payloads,
            )
        except ValueError as exc:
            raise _pool_http_error(exc) from exc
        return {"unit_id": unit_id, "created_units": created}

    @app.post("/api/pool/units/{unit_id}/submit-result")
    def api_pool_unit_submit_result(
        unit_id: str, req: PoolUnitSubmitResultRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            outcome = pool_scheduler.submit_result(
                unit_id=unit_id,
                device_id=req.device_id,
                lease_generation=req.lease_generation,
                result_payload=req.result_payload,
            )
        except ValueError as exc:
            raise _pool_http_error(exc) from exc
        return {"unit_id": unit_id, "outcome": outcome}

    @app.post("/api/pool/units/{unit_id}/verify")
    def api_pool_unit_verify(
        unit_id: str, req: PoolUnitVerifyRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            outcome = pool_scheduler.verify_unit(
                unit_id=unit_id,
                verifier_device_id=req.verifier_device_id,
                accepted=req.accepted,
                observed_payload=req.observed_payload,
                notes=req.notes,
            )
        except (PermissionError, ValueError) as exc:
            raise _pool_http_error(exc) from exc
        return {"unit_id": unit_id, "outcome": outcome}

    # --- Signed Cross-Owner Model-Release & Reproduction Endpoints ---
    release_controller = ReleaseController(database_url=database_url)

    @app.get("/api/release/baseline")
    def api_release_baseline() -> dict[str, Any]:
        base = release_controller.get_accepted_baseline()
        if base is None:
            return {
                "track": release_controller.track,
                "current_version": None,
                "previous_version": None,
                "promotion_count": 0,
            }
        return {
            "track": base.track,
            "current_version": base.current_version,
            "previous_version": base.previous_version,
            "last_release_id": base.last_release_id,
            "promotion_count": base.promotion_count,
        }

    @app.get("/api/release/proposals")
    def api_release_proposals() -> list[dict[str, Any]]:
        return [
            {
                "release_id": p.release_id,
                "baseline_version": p.baseline_version,
                "proposer_id": p.proposer_id,
                "state": p.state,
                "summary": p.summary,
                "reviewer_id": p.reviewer_id,
                "decision_rationale": p.decision_rationale,
            }
            for p in release_controller.list_proposals()
        ]

    @app.get("/api/release/proposals/{release_id}/replay")
    def api_release_replay(release_id: str) -> dict[str, Any]:
        try:
            return release_controller.replay(release_id).model_dump()
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/release/bundles/verify")
    def api_release_bundle_verify(req: ReleaseBundleVerifyRequest) -> dict[str, Any]:
        return verify_signed_release_bundle(
            req.bundle, expected_keys=req.expected_keys
        ).model_dump()

    @app.post("/api/release/bundles/import")
    def api_release_bundle_import(
        req: ReleaseBundleImportRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "p2p:sync")
        try:
            res = import_verified_bundle_into_controller(
                release_controller,
                req.bundle,
                expected_keys=req.expected_keys,
                auto_evolve=req.auto_evolve,
                standing_policy_ref=req.standing_policy_ref,
            )
        except BundleIntegrityViolation as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (PermissionError, ValueError) as exc:
            raise _pool_http_error(exc) from exc
        return res.model_dump()

    @app.post("/api/release/rollback")
    def api_release_rollback(
        req: ReleaseRollbackRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            base = release_controller.rollback(
                reviewer_id=req.reviewer_id,
                rationale=req.rationale,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "track": base.track,
            "current_version": base.current_version,
            "previous_version": base.previous_version,
            "promotion_count": base.promotion_count,
        }

    # --- Interactive Exchange, Proven Exclusion & Non-Custodial Recovery Endpoints ---
    exclusions = ProvenExclusionRegistry(database_url=database_url)
    credits_ledger = SiriCreditsLedger(database_url=database_url)
    catalog_engine = CommunityCatalogAndNegotiation(database_url=database_url)
    recovery_machine = DeviceRecoveryMachine(database_url=database_url)
    session_factory = create_session_factory(database_url)
    member_keypairs: dict[str, Ed25519KeyPair] = {host_node_id: node_kp}
    default_exposure_policy = ExposureTierPolicy()

    def _member_kp(member_id: str) -> Ed25519KeyPair:
        if not isolated_fixture:
            raise HTTPException(status_code=403,detail="No server-generated member keys")
        if member_id not in member_keypairs:
            member_keypairs[member_id] = Ed25519KeyPair(key_id=member_id)
        return member_keypairs[member_id]

    @app.get("/api/value/dashboard/{member_id}")
    def api_value_dashboard(member_id: str, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        data = catalog_engine.get_member_value_dashboard(member_id).model_dump()
        data["activity"] = credits_ledger.activity(member_id)
        return data

    @app.get("/api/catalog/offers")
    def api_catalog_list(member_id: str | None = None) -> list[dict[str, Any]]:
        return [o.model_dump() for o in catalog_engine.list_catalog(member_id=member_id)]

    @app.post("/api/catalog/offers")
    def api_catalog_publish(
        req: CatalogOfferCreateRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            view = catalog_engine.publish_offer(
                offer_id=req.offer_id,
                provider_id=req.provider_id,
                title=req.title,
                category=req.category,
                physical_unit_label=req.physical_unit_label,
                credits_per_unit=req.credits_per_unit,
                available_units=req.available_units,
                fallback_terms=req.fallback_terms,
            )
        except ProvenActorExcludedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return view.model_dump()

    @app.post("/api/catalog/seed-demo")
    def api_catalog_seed_demo(request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        return catalog_engine.seed_town_demo()

    @app.post("/api/negotiations")
    def api_negotiation_start(
        req: NegotiationStartRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            view = catalog_engine.start_negotiation(
                negotiation_id=req.negotiation_id,
                offer_id=req.offer_id,
                buyer_id=req.buyer_id,
                provider_id=req.provider_id,
                physical_unit_label=req.physical_unit_label,
                physical_units=req.physical_units,
                credits_total=req.credits_total,
                fallback_terms=req.fallback_terms,
                message=req.message,
                interest_rate=req.interest_rate,
            )
        except ProvenActorExcludedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (UsuryGuardViolation, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return view.model_dump()

    @app.post("/api/negotiations/{negotiation_id}/counter")
    def api_negotiation_counter(
        negotiation_id: str, req: NegotiationCounterRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            view = catalog_engine.counter_offer(
                negotiation_id=negotiation_id,
                actor_id=req.actor_id,
                physical_units=req.physical_units,
                credits_total=req.credits_total,
                fallback_terms=req.fallback_terms,
                message=req.message,
                interest_rate=req.interest_rate,
            )
        except ProvenActorExcludedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (NegotiationRuleError, UsuryGuardViolation, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return view.model_dump()

    @app.post("/api/negotiations/{negotiation_id}/accept")
    def api_negotiation_accept(
        negotiation_id: str, req: NegotiationAcceptRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            view = catalog_engine.accept_and_settle(
                negotiation_id=negotiation_id,
                accepting_actor_id=req.accepting_actor_id,
                settlement_mode=req.settlement_mode,
            )
        except ProvenActorExcludedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (NegotiationRuleError, CreditIntegrityViolation, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return view.model_dump()

    @app.post("/api/negotiations/{negotiation_id}/decline")
    def api_negotiation_decline(
        negotiation_id: str, req: NegotiationDeclineRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            view = catalog_engine.decline(
                negotiation_id=negotiation_id,
                actor_id=req.actor_id,
                reason=req.reason,
            )
        except (NegotiationRuleError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return view.model_dump()

    @app.get("/api/credits/savings/{member_id}")
    def api_credits_savings(member_id: str, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        return credits_ledger.get_savings(member_id).model_dump()

    @app.get("/api/credits/audit")
    def api_credits_audit(request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        return credits_ledger.audit_conservation().model_dump()

    @app.get("/api/credits/policy")
    def credit_policy() -> dict[str, Any]:
        return reference()

    @contextmanager
    def credit_request(request: Request) -> Iterator[None]:
        _require_control_auth(request, "node:control")
        try:
            yield
        except gate.Held:
            raise
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/credits/lock-backing")
    def api_credits_lock_backing(req: Attestation, request: Request) -> dict[str, Any]:
        with credit_request(request):
            return credits_ledger.apply_backing(req).model_dump()

    @app.post("/api/credits/supply")
    def api_credits_supply(req: SignedEnvelope, request: Request) -> dict[str, bool]:
        with credit_request(request):
            credits_ledger.publish_supply(req)
            return {"accepted": True}

    @app.post("/api/credits/quote")
    def api_credits_quote(req: Order, request: Request) -> dict[str, Any]:
        with credit_request(request):
            return credits_ledger.quote(req).model_dump()

    @app.post("/api/credits/fund-escrow")
    def api_credits_fund_escrow(req: Fund, request: Request) -> dict[str, str]:
        with credit_request(request):
            return {"state": credits_ledger.fund(req)}

    @app.get("/api/credits/orders/{order_id}")
    def api_credits_order(order_id: str, request: Request) -> dict[str, Any]:
        with credit_request(request):
            return credits_ledger.receipt(order_id)

    @app.post("/api/credits/orders/{order_id}/cancel")
    def api_credits_cancel(
        order_id: str, req: list[SignedEnvelope], request: Request
    ) -> dict[str, str]:
        with credit_request(request):
            return {"state": credits_ledger.cancel(order_id, req)}

    @app.post("/api/credits/orders/{order_id}/accept")
    def api_credits_accept(order_id: str, req: Acceptance, request: Request) -> dict[str, str]:
        with credit_request(request):
            return {"state": credits_ledger.accept(order_id, req)}

    @app.post("/api/credits/record-work")
    def api_obsolete_work() -> None:
        raise HTTPException(410, "Submit signed evidence for a pre-funded order")

    @app.post("/api/credits/spend")
    def api_credits_spend(req: CreditSpendRequest, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            out = credits_ledger.spend_savings(
                entry_id=req.entry_id,
                from_member_id=req.from_member_id,
                to_member_id=req.to_member_id,
                credits=req.credits,
                sender_signature=req.sender_signature,
                notes=req.notes,
            )
        except ProvenActorExcludedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (CreditIntegrityViolation, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return out.model_dump()

    @app.post("/api/exchange/assets")
    def api_exchange_register_asset(
        req: CapacityAssetRegisterRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            commitments.register_capacity_slot(
                asset_id=req.asset_id,
                owner_id=req.owner_id,
                asset_kind=req.asset_kind,
                unit=req.unit,
                total_available=req.total_available,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "registered": True,
            "asset_id": req.asset_id,
            "owner_id": req.owner_id,
            "total_available": req.total_available,
        }

    @app.post("/api/exchange/commitments")
    def api_exchange_create_commitment(
        req: DirectCommitmentCreateRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        # Independent observations are imported locally. Labels in old forms have no authority.
        try:
            rec = commitments.create_commitment(
                commitment_id=req.commitment_id,
                obligor_keypair=_member_kp(req.obligor_id),
                beneficiary_keypair=_member_kp(req.beneficiary_id),
                obligor_id=req.obligor_id,
                beneficiary_id=req.beneficiary_id,
                quantity=req.quantity,
                unit_label=req.unit_label,
                asset_id=req.asset_id,
                fallback_terms=req.fallback_terms,
                notes=req.notes,
                interest_rate=req.interest_rate,
                backing_ratio=req.backing_ratio,
                optional_witness_keypairs=[_member_kp(w) for w in req.witness_ids],
                exposure_policy=default_exposure_policy,
                is_simultaneous_or_prepaid=req.is_simultaneous_or_prepaid,
                is_multilateral_or_cross_shard=req.is_multilateral_or_cross_shard,
                tranche_count=req.tranche_count,
                has_conservative_fallback_lock=req.has_conservative_fallback_lock,
            )
        except ProvenActorExcludedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (
            UsuryGuardViolation,
            FractionalLendingViolation,
            InsufficientUnreservedCapacityError,
            ExposureGateViolation,
            CommitmentIntegrityViolation,
            ValueError,
        ) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return rec.model_dump(mode="json")

    @app.post("/api/exchange/receipts")
    def api_exchange_record_receipt(
        req: DeliveryReceiptCreateRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            rec = commitments.record_delivery_receipt(
                receipt_id=req.receipt_id,
                commitment_id=req.commitment_id,
                beneficiary_keypair=_member_kp(req.beneficiary_id),
                quantity=req.quantity,
                notes=req.notes,
            )
        except (CommitmentIntegrityViolation, ExposureGateViolation, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return rec.model_dump(mode="json")

    @app.post("/api/exchange/offsets")
    def api_exchange_record_offset(
        req: MultilateralOffsetCreateRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            rec = commitments.record_multilateral_offset(
                offset_id=req.offset_id,
                commitment_id=req.commitment_id,
                quantity=req.quantity,
                participant_keypairs=[
                    _member_kp(req.obligor_id),
                    _member_kp(req.beneficiary_id),
                    _member_kp(req.new_beneficiary_id),
                ],
                notes=req.notes or f"Multilateral offset via {req.new_beneficiary_id}",
            )
        except (CommitmentIntegrityViolation, ExposureGateViolation, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return rec.model_dump(mode="json")

    @app.get("/api/exclusions")
    def api_list_exclusions() -> list[dict[str, Any]]:
        with session_factory() as session:
            rows = list(
                session.scalars(
                    select(ProvenExclusionRecord).where(ProvenExclusionRecord.active.is_(True))
                ).all()
            )
            return [
                {
                    "exclusion_id": r.exclusion_id,
                    "actor_id": r.actor_id,
                    "actor_category": r.actor_category,
                    "violation_kind": r.violation_kind,
                    "corroborating_origins": list(r.corroborating_origins_json),
                    "proof_sha256": r.proof_sha256,
                    "active": r.active,
                }
                for r in rows
            ]

    @app.post("/api/exclusions")
    def api_record_exclusion(
        req: ProvenExclusionCreateRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        # Legacy origin labels are hints. Proof comes from the signed journal.
        if len(set(req.corroborating_origins)) < 2:
            raise HTTPException(status_code=400, detail="Two independent reports required")
        try:
            entry = exclusions.record_proven_exclusion(
                exclusion_id=req.exclusion_id,
                actor_id=req.actor_id,
                actor_category=req.actor_category,
                violation_kind=req.violation_kind,
                corroborating_observations=None,
                notes=req.notes,
                exempt_institutional_authority=req.exempt_institutional_authority,
            )
        except gate.Held:
            raise
        except InsufficientExclusionProofError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return entry.model_dump()

    @app.post("/api/recovery/export")
    def api_recovery_export(req: RecoveryKitExportRequest, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        kp = _member_kp(req.node_id)
        # Ensure NodeInstanceRecord matches this device's active Ed25519 key if configured
        with session_factory() as session:
            rec = session.get(NodeInstanceRecord, req.node_id)
            if rec is not None:
                rec.public_key_hex = kp.public_key_hex
                session.commit()
        try:
            kit = export_encrypted_recovery_kit(
                keypair=kp,
                node_id=req.node_id,
                owner_id=req.owner_id,
                passphrase=req.passphrase,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return kit.model_dump()

    @app.post("/api/recovery/verify-restore")
    def api_recovery_verify_restore(
        req: RecoveryKitRestoreRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            restored_kp = restore_from_recovery_kit(kit=req.kit, passphrase=req.passphrase)
        except RecoveryAuthenticationError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

        if req.rotate_and_revoke_old_key:
            new_kp = Ed25519KeyPair(key_id=req.kit.node_id)
            try:
                receipt = recovery_machine.replace_lost_device_key(
                    node_id=req.kit.node_id,
                    recovered_original_keypair=restored_kp,
                    new_device_keypair=new_kp,
                    recovery_method="encrypted_recovery_kit",
                )
            except (RecoveryAuthenticationError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            member_keypairs[req.kit.node_id] = new_kp
            return {
                "verified": True,
                "rotated": True,
                "receipt": receipt.model_dump(),
            }

        return {
            "verified": True,
            "rotated": False,
            "node_id": req.kit.node_id,
            "public_key_hex": restored_kp.public_key_hex,
        }

    return app
