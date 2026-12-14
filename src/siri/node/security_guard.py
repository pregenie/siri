"""Live Dual-Gate Truth & Trust Mesh Guard with Hybrid PQ Verification & Plain-English Receipts.

Connects SIRI's cryptographic core (`crypto_gate`) directly into live node/mesh/release actions:
1. Multi-hash (SHA-256 + SHA3-256 + BLAKE2b-256) + Hybrid Ed25519 + Merkle-WOTS+ PQ verification
   with WOTS+ one-time leaf replay protection.
2. ProvenExclusionRegistry check (blocks previously proven-fraudulent peers immediately).
3. Truth Gate (fresh, non-AI-only, origin-independent corroboration — a stolen key CANNOT bypass!).
4. Trust Gate (context-scoped witnessed commitment history or safe newcomer exposure cap).
5. Optional Information-Theoretic Shamir Dual-Gate Threshold (`GF(2^127-1)`) for critical actions.
6. Quiet by default, auditable on demand: every decision emits a clear `PlainEnglishSecurityReceipt`
   with green/amber/red status, zero jargon, exact millisecond cost, and rollback hint.
"""

from __future__ import annotations

import math
import secrets
import time
import uuid
from collections.abc import Sequence
from datetime import datetime
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, Field

from siri.crypto_gate import participation as gate
from siri.crypto_gate.exclusion import ProvenExclusionRegistry
from siri.crypto_gate.post_quantum import (
    MerkleWOTSKeyPair,
    compute_multihash_bytes,
)
from siri.crypto_gate.primitives import (
    DualGateCoexistenceViolation,
    Ed25519KeyPair,
    SignedEnvelope,
    WitnessShare,
    reconstruct_dual_gate_secret,
    split_dual_gate_secret,
    verify_signed_envelope,
)
from siri.crypto_gate.schema import (
    AdaptiveDefensePolicy,
    TrustProfile,
    TruthObservation,
)
from siri.crypto_gate.state_machine import evaluate_trust_gate, evaluate_truth_gate
from siri.provenance import utc_now

ReceiptStatus = Literal["verified", "limited", "blocked"]
MeshActionKind = Literal["admit_peer", "accept_checkpoint", "adopt_release", "raise_exposure"]


class PlainEnglishSecurityReceipt(BaseModel):
    """Human-readable, auditable security receipt (quiet by default, clear on demand)."""

    intent: gate.Data | None = Field(default=None, exclude=True)
    receipt_id: str
    action: MeshActionKind
    peer_id: str
    status: ReceiptStatus
    plain_english_summary: str
    crypto_checks_passed: bool
    hybrid_pq_verified: bool
    multihash_verified: bool
    truth_verified: bool
    truth_independent_origins: int
    trust_verified: bool
    trust_witness_count: int
    threshold_gate_verified: bool | None = None
    verification_ms: float
    rollback_or_revoke_hint: str
    details: list[str] = Field(default_factory=list)


class DualGateMeshGuard:
    """Enforces Hybrid PQ + Truth + Trust + Shamir Threshold + Exclusion on live mesh actions."""

    def __init__(
        self,
        *,
        policy: AdaptiveDefensePolicy | None = None,
        exclusion_registry: ProvenExclusionRegistry | None = None,
    ) -> None:
        self.policy = policy or AdaptiveDefensePolicy(policy_version="mesh-defense-v1.0")
        self.exclusion_registry = exclusion_registry
        # Track (pq_root_hex, leaf_index) -> payload_sha256 to prevent WOTS+ leaf replay/forgery
        self._seen_pq_leaves: dict[tuple[str, int], str] = {}
        self.receipts: list[PlainEnglishSecurityReceipt] = []

    def evaluate_action(
        self,
        *,
        action: MeshActionKind,
        peer_id: str,
        signed_envelope: SignedEnvelope,
        truth_observations: Sequence[TruthObservation],
        trust_profile: TrustProfile,
        requested_exposure_units: float = 10.0,
        require_hybrid_pq: bool = True,
        expected_pq_root_hex: str | None = None,
        witness_shares: Sequence[WitnessShare] | None = None,
        required_share_threshold: int | None = None,
        expected_threshold_secret: int | None = None,
        now: datetime | None = None,
    ) -> PlainEnglishSecurityReceipt:
        """Only the receiving node supplies facts and history for live actions."""
        ctx = "mesh/" + action
        facts: list[TruthObservation] = []
        profile = TrustProfile(peer_id=peer_id, activity_context=ctx)
        challenge = None
        if (
            self.exclusion_registry
            and math.isfinite(requested_exposure_units)
            and requested_exposure_units >= 0
            and signed_envelope.signer_id == peer_id
            and signed_envelope.payload.get("action") == action
            and signed_envelope.payload.get("exposure") == requested_exposure_units
            and verify_signed_envelope(
                signed_envelope, require_multihash=True, require_hybrid_pq=True
            )
        ):
            with self.exclusion_registry._session_factory() as db:
                try:
                    decision = gate.require(
                        db,
                        action,
                        ctx,
                        {peer_id: signed_envelope.public_key_hex},
                        signed_envelope.payload,
                        Fraction(str(requested_exposure_units)),
                        record=False,
                    )
                    profile = TrustProfile.model_validate(decision.profiles[peer_id])
                    facts = gate.evidence(db, decision)
                except gate.Held as exc:
                    challenge = exc.intent
        receipt = self._evaluate(
            action=action,
            peer_id=peer_id,
            signed_envelope=signed_envelope,
            truth_observations=facts,
            trust_profile=profile,
            requested_exposure_units=requested_exposure_units,
            require_hybrid_pq=True,
            expected_pq_root_hex=expected_pq_root_hex,
            witness_shares=witness_shares,
            required_share_threshold=required_share_threshold,
            expected_threshold_secret=expected_threshold_secret,
        )
        return receipt.model_copy(update={"intent": challenge})

    def _evaluate(
        self,
        *,
        action: MeshActionKind,
        peer_id: str,
        signed_envelope: SignedEnvelope,
        truth_observations: Sequence[TruthObservation],
        trust_profile: TrustProfile,
        requested_exposure_units: float = 10.0,
        require_hybrid_pq: bool = True,
        expected_pq_root_hex: str | None = None,
        witness_shares: Sequence[WitnessShare] | None = None,
        required_share_threshold: int | None = None,
        expected_threshold_secret: int | None = None,
        now: datetime | None = None,
    ) -> PlainEnglishSecurityReceipt:
        """Evaluate a live mesh/release action across crypto, exclusion, Truth, Trust & Shamir."""
        started = time.perf_counter()
        ts = now or utc_now()
        rid = f"sec-{uuid.uuid4().hex[:10]}"
        details: list[str] = []

        # 1. Multi-hash + Hybrid Ed25519 + Post-Quantum WOTS+ signature check
        mh_ok = signed_envelope.multihash is not None
        pq_present = signed_envelope.pq_signature is not None
        crypto_ok = verify_signed_envelope(
            signed_envelope,
            require_multihash=True,
            require_hybrid_pq=require_hybrid_pq,
            expected_pq_root_hex=expected_pq_root_hex,
        )
        pq_replay = False
        if crypto_ok and signed_envelope.pq_signature is not None:
            leaf_key = (
                signed_envelope.pq_signature.pq_root_hex,
                signed_envelope.pq_signature.leaf_index,
            )
            prev_sha = self._seen_pq_leaves.get(leaf_key)
            if prev_sha is not None and prev_sha != signed_envelope.payload_sha256:
                pq_replay = True
                crypto_ok = False
                details.append("One-time post-quantum signature leaf reuse detected.")
            else:
                self._seen_pq_leaves[leaf_key] = signed_envelope.payload_sha256

        if not crypto_ok:
            elapsed = round((time.perf_counter() - started) * 1000.0, 3)
            msg = (
                "Blocked: the security signature was reused or tampered with."
                if pq_replay
                else (
                    "Blocked: this message failed multi-hash or post-quantum signature "
                    "verification."
                )
            )
            receipt = PlainEnglishSecurityReceipt(
                receipt_id=rid,
                action=action,
                peer_id=peer_id,
                status="blocked",
                plain_english_summary=msg,
                crypto_checks_passed=False,
                hybrid_pq_verified=False,
                multihash_verified=mh_ok,
                truth_verified=False,
                truth_independent_origins=0,
                trust_verified=False,
                trust_witness_count=0,
                verification_ms=elapsed,
                rollback_or_revoke_hint=(
                    "No change was applied. Verify the sender's QR/PeerID out-of-band."
                ),
                details=details or ["verify_signed_envelope failed"],
            )
            self.receipts.append(receipt)
            return receipt

        # 2. Proven exclusion check (blocks proven-fraudulent peers by both ID and pubkey)
        if (
            self.exclusion_registry is not None
            and self.exclusion_registry.check_actor_exclusion(
                actor_id=peer_id,
                actor_pubkey_hex=signed_envelope.public_key_hex,
            )
            is not None
        ):
            elapsed = round((time.perf_counter() - started) * 1000.0, 3)
            receipt = PlainEnglishSecurityReceipt(
                receipt_id=rid,
                action=action,
                peer_id=peer_id,
                status="blocked",
                plain_english_summary=(
                    f"Blocked: '{peer_id}' is currently excluded due to prior verified fraud."
                ),
                crypto_checks_passed=True,
                hybrid_pq_verified=pq_present,
                multihash_verified=True,
                truth_verified=False,
                truth_independent_origins=0,
                trust_verified=False,
                trust_witness_count=0,
                verification_ms=elapsed,
                rollback_or_revoke_hint="Peer remains excluded until remediation expires.",
                details=["proven_exclusion_active"],
            )
            self.receipts.append(receipt)
            return receipt

        # 3. Truth Gate (fresh, non-AI-only, origin-independent corroboration)
        truth_ok, truth_origins, truth_reason = evaluate_truth_gate(
            observations=truth_observations,
            policy=self.policy,
            now=ts,
        )
        details.append(f"truth={truth_reason}")

        # 4. Trust Gate (context-scoped witnessed commitment history or newcomer cap)
        trust_ok, trust_witnesses, trust_reason = evaluate_trust_gate(
            profile=trust_profile,
            requested_exposure_units=requested_exposure_units,
            policy=self.policy,
        )
        details.append(f"trust={trust_reason}")

        # 5. Optional Information-Theoretic Shamir Dual-Gate Threshold check (GF(2^127-1))
        threshold_ok: bool | None = None
        if witness_shares is not None and required_share_threshold is not None:
            try:
                recovered = reconstruct_dual_gate_secret(
                    shares=witness_shares,
                    threshold=required_share_threshold,
                    min_truth_shares=1,
                    min_trust_shares=1,
                )
                threshold_ok = (
                    True
                    if expected_threshold_secret is None
                    else (recovered == expected_threshold_secret)
                )
                details.append(f"shamir_threshold={'ok' if threshold_ok else 'secret_mismatch'}")
            except DualGateCoexistenceViolation as exc:
                threshold_ok = False
                details.append(f"shamir_threshold_denied:{exc}")

        elapsed = round((time.perf_counter() - started) * 1000.0, 3)

        if not truth_ok or not trust_ok or (threshold_ok is False):
            reasons_plain: list[str] = []
            if not truth_ok:
                reasons_plain.append(
                    f"only {truth_origins} independent fresh evidence source(s) verified it "
                    f"(need {self.policy.min_independent_truth_observations})"
                )
            if not trust_ok:
                reasons_plain.append(
                    f"'{peer_id}' does not yet have enough witnessed commitment history "
                    f"for this level of access (requested {requested_exposure_units:g} units)"
                )
            if threshold_ok is False:
                reasons_plain.append(
                    "independent Truth AND Trust witness approvals did not both coexist"
                )
            summary = (
                f"Blocked '{action}' from '{peer_id}' even though its signature was valid: "
                + "; and ".join(reasons_plain)
                + "."
            )
            receipt = PlainEnglishSecurityReceipt(
                receipt_id=rid,
                action=action,
                peer_id=peer_id,
                status="blocked",
                plain_english_summary=summary,
                crypto_checks_passed=True,
                hybrid_pq_verified=pq_present,
                multihash_verified=True,
                truth_verified=truth_ok,
                truth_independent_origins=truth_origins,
                trust_verified=trust_ok,
                trust_witness_count=trust_witnesses,
                threshold_gate_verified=threshold_ok,
                verification_ms=elapsed,
                rollback_or_revoke_hint=(
                    "No change was applied. Wait for independent peer verification or keep "
                    "the request within safe newcomer limits."
                ),
                details=details,
            )
            self.receipts.append(receipt)
            return receipt

        # Passed both gates: distinguish full verified peer vs bounded newcomer
        is_limited = trust_reason == "graduated_bounded_exposure"
        status: ReceiptStatus = "limited" if is_limited else "verified"
        if is_limited:
            summary = (
                f"Allowed '{action}' from new peer '{peer_id}' under safe low limits "
                f"({requested_exposure_units:g} units): verified by {truth_origins} independent "
                "evidence sources and hybrid post-quantum signature."
            )
        else:
            summary = (
                f"Verified '{action}' from '{peer_id}': confirmed by {truth_origins} independent "
                f"evidence sources, {trust_witnesses} independent trust witnesses, and hybrid "
                "post-quantum signature."
            )

        receipt = PlainEnglishSecurityReceipt(
            receipt_id=rid,
            action=action,
            peer_id=peer_id,
            status=status,
            plain_english_summary=summary,
            crypto_checks_passed=True,
            hybrid_pq_verified=pq_present,
            multihash_verified=True,
            truth_verified=True,
            truth_independent_origins=truth_origins,
            trust_verified=True,
            trust_witness_count=trust_witnesses,
            threshold_gate_verified=threshold_ok,
            verification_ms=elapsed,
            rollback_or_revoke_hint=(
                "You can reverse this change in one step with `siri release rollback` or revoke "
                "peer access locally."
            ),
            details=details,
        )
        self.receipts.append(receipt)
        return receipt


class SecurityAuditBenchmarkReport(BaseModel):
    """Live break-in test + exact millisecond overhead benchmark for SIRI's layered defense."""

    multihash_10mb_ms: float
    hybrid_sign_ms: float
    hybrid_verify_ms: float
    dual_gate_full_eval_ms: float
    stolen_hybrid_key_blocked: bool
    tampered_pq_proof_blocked: bool
    wots_leaf_replay_blocked: bool
    truth_only_shamir_blocked: bool
    honest_dual_gate_verified: bool
    all_attacks_defeated: bool
    sample_blocked_receipt: str
    sample_verified_receipt: str


def run_security_audit_and_benchmark() -> SecurityAuditBenchmarkReport:
    """Run hostile break-in drills & measure exact millisecond overhead on this machine."""
    now = utc_now()

    # 1. Benchmark 3-family multi-hash on a realistic 10 MB payload (same size as a LoRA adapter)
    payload_10mb = b"SIRI-LORA-BENCHMARK" * (10 * 1024 * 1024 // 19)
    t0 = time.perf_counter()
    compute_multihash_bytes(payload_10mb)
    mh_10mb_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    # 2. Benchmark Hybrid Ed25519 + Merkle-WOTS+ PQ sign & verify
    kp = Ed25519KeyPair(key_id="honest-household-b", pq_keypair=MerkleWOTSKeyPair(tree_height=4))
    t1 = time.perf_counter()
    env = kp.sign_payload({"action": "adopt_release", "version": "cycle2-lora-v2"})
    sign_ms = round((time.perf_counter() - t1) * 1000.0, 2)

    t2 = time.perf_counter()
    assert verify_signed_envelope(env, require_multihash=True, require_hybrid_pq=True) is True
    verify_ms = round((time.perf_counter() - t2) * 1000.0, 2)

    guard = DualGateMeshGuard()

    # Attack 1: Hostile attacker steals valid Hybrid (Ed25519 + PQ) key but has only AI opinion
    stolen_receipt = guard._evaluate(
        action="adopt_release",
        peer_id="stolen-key-attacker",
        signed_envelope=kp.sign_payload({"action": "adopt_release", "version": "poisoned-v9"}),
        truth_observations=[
            TruthObservation(
                observation_id="ai-fake-1",
                origin_source_id="attacker-llm",
                observed_at=now,
                supports_claim=True,
                ai_only_opinion=True,
            )
        ],
        trust_profile=TrustProfile(
            peer_id="stolen-key-attacker",
            activity_context="model_release",
            is_newcomer=True,
        ),
        requested_exposure_units=500.0,
        now=now,
    )

    # Attack 2: Valid Ed25519 signature, tampered post-quantum Merkle-WOTS+ proof
    assert env.pq_signature is not None
    bad_chains = list(env.pq_signature.wots_chains_hex)
    bad_chains[0] = "00" * 32
    tampered_env = env.model_copy(
        update={"pq_signature": env.pq_signature.model_copy(update={"wots_chains_hex": bad_chains})}
    )
    tampered_pq_receipt = guard._evaluate(
        action="adopt_release",
        peer_id="pq-tamper",
        signed_envelope=tampered_env,
        truth_observations=[],
        trust_profile=TrustProfile(peer_id="pq-tamper", activity_context="model_release"),
        now=now,
    )

    # Attack 3: WOTS+ leaf replay (reusing leaf_index with a different payload)
    replay_sk_seed = secrets.token_bytes(32)
    replay_pub_seed = secrets.token_bytes(32)
    replay_kp = Ed25519KeyPair(
        key_id="replay-test",
        pq_keypair=MerkleWOTSKeyPair(
            secret_seed=replay_sk_seed, pub_seed=replay_pub_seed, tree_height=3
        ),
    )
    first_env = replay_kp.sign_payload({"msg": "legit-1"})
    truth_ok_obs = [
        TruthObservation(
            observation_id="obs-a",
            origin_source_id="household-a",
            observed_at=now,
            supports_claim=True,
        ),
        TruthObservation(
            observation_id="obs-b",
            origin_source_id="household-b",
            observed_at=now,
            supports_claim=True,
        ),
    ]
    trusted_prof = TrustProfile(
        peer_id="honest-household-b",
        activity_context="model_release",
        is_newcomer=False,
        total_commitments=10,
        fulfilled_commitments=10,
        counted_successes=10,
        active_days=10,
        history_days=35,
        counterparties=4,
        demonstrated_units=12,
        independent_witness_origins=["household-a", "household-c", "household-d"],
    )
    guard._evaluate(
        action="accept_checkpoint",
        peer_id="replay-test",
        signed_envelope=first_env,
        truth_observations=truth_ok_obs,
        trust_profile=trusted_prof,
        now=now,
    )
    # Forge a second envelope attempting to reuse the same (pq_root, leaf_index=0)
    replay_kp_dup = Ed25519KeyPair(
        key_id="replay-test",
        pq_keypair=MerkleWOTSKeyPair(
            secret_seed=replay_sk_seed,
            pub_seed=replay_pub_seed,
            tree_height=3,
            next_leaf_index=0,
        ),
    )
    replayed_env = replay_kp_dup.sign_payload({"msg": "forged-2"})
    replay_receipt = guard._evaluate(
        action="accept_checkpoint",
        peer_id="replay-test",
        signed_envelope=replayed_env,
        truth_observations=truth_ok_obs,
        trust_profile=trusted_prof,
        now=now,
    )

    # Attack 4: Information-theoretic Shamir dual-gate with Truth-only shares (no Trust share)
    secret_val = 9876543210123456789
    shares = split_dual_gate_secret(
        secret_int=secret_val,
        threshold=2,
        truth_origins=["truth-node-1", "truth-node-2"],
        trust_origins=["trust-node-1", "trust-node-2"],
    )
    truth_only = [s for s in shares if s.gate == "truth"]
    shamir_blocked_receipt = guard._evaluate(
        action="adopt_release",
        peer_id="honest-household-b",
        signed_envelope=kp.sign_payload({"action": "adopt_release", "step": "shamir-bad"}),
        truth_observations=truth_ok_obs,
        trust_profile=trusted_prof,
        witness_shares=truth_only,
        required_share_threshold=2,
        expected_threshold_secret=secret_val,
        now=now,
    )

    # Honest peer: Hybrid PQ + Truth + Trust + Coexisting Truth & Trust Shamir shares
    coexisting_shares = [shares[0], shares[2]]
    honest_receipt = guard._evaluate(
        action="adopt_release",
        peer_id="honest-household-b",
        signed_envelope=kp.sign_payload({"action": "adopt_release", "version": "cycle2-verified"}),
        truth_observations=truth_ok_obs,
        trust_profile=trusted_prof,
        witness_shares=coexisting_shares,
        required_share_threshold=2,
        expected_threshold_secret=secret_val,
        now=now,
    )

    all_ok = (
        stolen_receipt.status == "blocked"
        and tampered_pq_receipt.status == "blocked"
        and replay_receipt.status == "blocked"
        and shamir_blocked_receipt.status == "blocked"
        and honest_receipt.status == "verified"
    )

    return SecurityAuditBenchmarkReport(
        multihash_10mb_ms=mh_10mb_ms,
        hybrid_sign_ms=sign_ms,
        hybrid_verify_ms=verify_ms,
        dual_gate_full_eval_ms=honest_receipt.verification_ms,
        stolen_hybrid_key_blocked=(stolen_receipt.status == "blocked"),
        tampered_pq_proof_blocked=(tampered_pq_receipt.status == "blocked"),
        wots_leaf_replay_blocked=(replay_receipt.status == "blocked"),
        truth_only_shamir_blocked=(shamir_blocked_receipt.status == "blocked"),
        honest_dual_gate_verified=(honest_receipt.status == "verified"),
        all_attacks_defeated=all_ok,
        sample_blocked_receipt=stolen_receipt.plain_english_summary,
        sample_verified_receipt=honest_receipt.plain_english_summary,
    )
