"""FastAPI local node & zero-setup mobile-ready PWA Opt-In UI."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from siri.crypto_gate.exclusion import (
    ActorCategory,
    InsufficientExclusionProofError,
    ProvenActorExcludedError,
    ProvenExclusionRegistry,
    ViolationKind,
)
from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.crypto_gate.schema import TrustProfile, TruthObservation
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
    ResourceWorkKind,
    SiriCreditsLedger,
)
from siri.exchange.state_machine import UsuryGuardViolation
from siri.node.daemon import (
    BackgroundConditionMonitor,
    build_background_service_manifest,
    probe_live_host_conditions,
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
from siri.pool.schema import UnitSpec
from siri.pool.state_machine import PoolScheduler
from siri.provenance import utc_now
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
    workload_class: str = "public_truth_eval"
    units: list[str] = Field(default_factory=lambda: ["unit-1", "unit-2"])
    required_memory_gb: float = Field(default=4.0, gt=0.0)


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


class CreditLockBackingRequest(BaseModel):
    """Lock 1:1 real backing capacity into SIRI Credits."""

    entry_id: str
    asset_id: str
    member_id: str
    credits: str
    verifier_id: str


class CreditFundEscrowRequest(BaseModel):
    """Move SIRI Credits from requester savings into a cooperative job escrow."""

    entry_id: str
    job_id: str
    requester_id: str
    credits: str


class CreditVerifiedWorkRequest(BaseModel):
    """Automatically pay a member's SIRI Credits savings from verified CPU/GPU/storage work."""

    entry_id: str
    job_id: str
    worker_owner_id: str
    resource_kind: ResourceWorkKind = "cpu_hours"
    work_units: str
    credits_per_work_unit: str = "1"
    verifier_id: str


class CreditSpendRequest(BaseModel):
    """Spend saved SIRI Credits directly for real goods or services."""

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
    .stat-v { font-size:1.15rem; font-weight:700; }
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
  </div>

  <div id="tab-value" class="tab-pane active">
    <div class="card">
      <div class="sub" style="margin:0;">SIRI Credits Savings &amp; Computer Work Earnings</div>
      <div id="heroBalance" class="hero-bal">0 SIRI Credits</div>
      <p id="heroHeadline" class="sub">
        Verified CPU, GPU &amp; storage Work Units credit your savings automatically (0% fees).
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
        <pre id="savOut">Verified CPU/GPU/storage Work Units credit savings automatically.</pre>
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
</div>
<script>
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
async function refreshDashboard(){
  const m = encodeURIComponent(document.getElementById('activeMember').value || 'devon');
  try {
    const r = await fetch('/api/value/dashboard/' + m);
    if (!r.ok) return;
    const d = await r.json();
    const balTxt = `${d.savings_balance_display} SIRI Credits`;
    document.getElementById('heroBalance').textContent = balTxt;
    document.getElementById('heroHeadline').textContent = d.headline;
    document.getElementById('statCompute').textContent = d.earned_compute_display;
    document.getElementById('statStorage').textContent = d.earned_storage_display;
    document.getElementById('statPhysical').textContent = d.earned_physical_display;
    const tl = document.getElementById('timelineBox');
    tl.innerHTML = (d.recent_activity || []).slice(0, 6).map(a =>
      `<div class="item-box"><strong>${a.headline}</strong></div>`
    ).join('') || '<div class="sub">No activity yet.</div>';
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
async function submitDemoJob(){
  const payload = {
    job_id: 'job-' + Date.now(),
    submitter_id: document.getElementById('owner').value || 'phone-member',
    workload_class: 'public_truth_eval',
    units: ['claim-1', 'claim-2']
  };
  try {
    const res = await smartCall('/api/pool/submit', 'POST', 'pool_submit', payload);
    document.getElementById('p2pOut').textContent = JSON.stringify(res.data, null, 2);
  } catch (_e) {
    const q = JSON.parse(localStorage.getItem('siri_offline_jobs') || '[]');
    q.push(payload);
    localStorage.setItem('siri_offline_jobs', JSON.stringify(q));
    document.getElementById('p2pOut').textContent = `Offline: queued ${q.length} job(s) locally.`;
  }
}
async function flushOfflineQueue(){
  const q = JSON.parse(localStorage.getItem('siri_offline_jobs') || '[]');
  const remaining = [];
  for (const job of q) {
    try {
      const res = await smartCall('/api/pool/submit', 'POST', 'pool_submit', job);
      if (!res.ok) remaining.push(job);
    } catch (_e) { remaining.push(job); }
  }
  localStorage.setItem('siri_offline_jobs', JSON.stringify(remaining));
  document.getElementById('p2pOut').textContent =
    `Synced queue. Remaining offline: ${remaining.length}`;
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
  const r = await fetch('/api/credits/savings/' + m);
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
  const r = await fetch('/api/credits/audit');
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

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await monitor.start()
        await relay_loop.start()
        await nostr_loop.start()
        try:
            yield
        finally:
            await nostr_loop.stop()
            await relay_loop.stop()
            await monitor.stop()

    app = FastAPI(title="SIRI Zero-Setup Sovereign Node", version="0.1.0", lifespan=_lifespan)

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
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
                "background_color": "#0b1120",
                "theme_color": "#0f172a",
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
    pool_scheduler = PoolScheduler(database_url=database_url)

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
        except CommitmentIntegrityViolation as exc:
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
        except (CommitmentIntegrityViolation, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return res.model_dump()

    # --- Phone/Web Cooperative Compute Pool Endpoints ---
    @app.post("/api/pool/submit")
    def api_pool_submit(req: PoolJobSubmitRequest, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "pool:submit")
        specs = [
            UnitSpec(unit_id=f"{req.job_id}-{u}", required_memory_gb=req.required_memory_gb)
            for u in req.units
        ]
        job = pool_scheduler.submit_job(
            job_id=req.job_id,
            requester_id=req.submitter_id,
            origin_device_id=req.submitter_id,
            workload_class=req.workload_class,
            workload_version="v1",
            goal=f"Cooperative {req.workload_class} job",
            completion_condition="All leaf units independently verified.",
            units=specs,
            required_independent_evidence=0,
        )
        return job.model_dump()

    @app.get("/api/pool/jobs/{job_id}")
    def api_pool_job(job_id: str) -> dict[str, Any]:
        try:
            job = pool_scheduler.get_job_status(job_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return job.model_dump()

    # --- Interactive Exchange, Proven Exclusion & Non-Custodial Recovery Endpoints ---
    exclusions = ProvenExclusionRegistry(database_url=database_url)
    credits_ledger = SiriCreditsLedger(database_url=database_url)
    catalog_engine = CommunityCatalogAndNegotiation(database_url=database_url)
    recovery_machine = DeviceRecoveryMachine(database_url=database_url)
    session_factory = create_session_factory(database_url)
    member_keypairs: dict[str, Ed25519KeyPair] = {host_node_id: node_kp}
    default_exposure_policy = ExposureTierPolicy()

    def _member_kp(member_id: str) -> Ed25519KeyPair:
        if member_id not in member_keypairs:
            member_keypairs[member_id] = Ed25519KeyPair(key_id=member_id)
        return member_keypairs[member_id]

    @app.get("/api/value/dashboard/{member_id}")
    def api_value_dashboard(member_id: str) -> dict[str, Any]:
        return catalog_engine.get_member_value_dashboard(member_id).model_dump()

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
    def api_credits_savings(member_id: str) -> dict[str, Any]:
        return credits_ledger.get_savings(member_id).model_dump()

    @app.get("/api/credits/audit")
    def api_credits_audit() -> dict[str, Any]:
        return credits_ledger.audit_conservation().model_dump()

    @app.post("/api/credits/lock-backing")
    def api_credits_lock_backing(
        req: CreditLockBackingRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            out = credits_ledger.lock_backing_to_credits(
                entry_id=req.entry_id,
                asset_id=req.asset_id,
                member_id=req.member_id,
                credits=req.credits,
                verifier_id=req.verifier_id,
                signer_keypair=_member_kp(req.member_id),
            )
        except ProvenActorExcludedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (
            CreditIntegrityViolation,
            FractionalLendingViolation,
            InsufficientUnreservedCapacityError,
            UsuryGuardViolation,
            ValueError,
        ) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return out.model_dump()

    @app.post("/api/credits/fund-escrow")
    def api_credits_fund_escrow(
        req: CreditFundEscrowRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            out = credits_ledger.fund_job_escrow(
                entry_id=req.entry_id,
                job_id=req.job_id,
                requester_id=req.requester_id,
                credits=req.credits,
            )
        except ProvenActorExcludedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (CreditIntegrityViolation, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return out.model_dump()

    @app.post("/api/credits/record-work")
    def api_credits_record_work(
        req: CreditVerifiedWorkRequest, request: Request
    ) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            out = credits_ledger.credit_verified_work(
                entry_id=req.entry_id,
                job_id=req.job_id,
                worker_owner_id=req.worker_owner_id,
                resource_kind=req.resource_kind,
                work_units=req.work_units,
                credits_per_work_unit=req.credits_per_work_unit,
                verifier_id=req.verifier_id,
                verifier_keypair=_member_kp(req.verifier_id),
            )
        except ProvenActorExcludedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (CreditIntegrityViolation, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return out.model_dump()

    @app.post("/api/credits/spend")
    def api_credits_spend(req: CreditSpendRequest, request: Request) -> dict[str, Any]:
        _require_control_auth(request, "node:control")
        try:
            out = credits_ledger.spend_savings(
                entry_id=req.entry_id,
                from_member_id=req.from_member_id,
                to_member_id=req.to_member_id,
                credits=req.credits,
                sender_keypair=_member_kp(req.from_member_id),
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
        now = utc_now()
        obs = [
            TruthObservation(
                observation_id=f"ui-obs-{idx}",
                origin_source_id=origin,
                observed_at=now - timedelta(seconds=10),
                supports_claim=True,
                evidence_domain="physical_inspection",
            )
            for idx, origin in enumerate(req.truth_observation_origins)
        ]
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
                exposure_policy=default_exposure_policy if req.enforce_graduated_policy else None,
                is_simultaneous_or_prepaid=req.is_simultaneous_or_prepaid,
                is_multilateral_or_cross_shard=req.is_multilateral_or_cross_shard,
                truth_observations=obs,
                obligor_trust_profile=req.obligor_trust_profile,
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
        except (CommitmentIntegrityViolation, ValueError) as exc:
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
        except (CommitmentIntegrityViolation, ValueError) as exc:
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
        now = utc_now()
        obs = [
            TruthObservation(
                observation_id=f"ex-obs-{idx}",
                origin_source_id=origin,
                observed_at=now,
                supports_claim=True,
                ai_only_opinion=False,
            )
            for idx, origin in enumerate(req.corroborating_origins)
        ] + [
            TruthObservation(
                observation_id=f"ex-ai-{idx}",
                origin_source_id=origin,
                observed_at=now,
                supports_claim=True,
                ai_only_opinion=True,
            )
            for idx, origin in enumerate(req.ai_only_origins)
        ]
        try:
            entry = exclusions.record_proven_exclusion(
                exclusion_id=req.exclusion_id,
                actor_id=req.actor_id,
                actor_category=req.actor_category,
                violation_kind=req.violation_kind,
                corroborating_observations=obs,
                notes=req.notes,
                exempt_institutional_authority=req.exempt_institutional_authority,
            )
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
