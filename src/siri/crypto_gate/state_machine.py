"""Durable Dual-Gated Truth & Trust Cryptographic Engagement State Machine + Bounded FSM Check."""

from __future__ import annotations

import math
import uuid
from collections.abc import Hashable, Sequence
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Any, cast

from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate import participation as gate
from siri.crypto_gate.exclusion import ProvenExclusionRegistry
from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    SignedEnvelope,
    canonical_json_bytes,
    verify_signed_envelope,
)
from siri.crypto_gate.schema import (
    AdaptiveDefensePolicy,
    EngagementDecision,
    EngagementState,
    LiveSessionTelemetry,
    RevocationCheckOutcome,
    TrustProfile,
    TruthObservation,
)
from siri.pool.evidence import as_utc
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import sha256_bytes, utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import CryptoEventRecord, CryptoSessionRecord
from siri.storage.participation import Admission


def evaluate_truth_gate(
    *,
    observations: Sequence[TruthObservation],
    policy: AdaptiveDefensePolicy,
    now: datetime,
) -> tuple[bool, int, str]:
    """Verify fresh, non-AI-only, non-duplicated observations with zero contradiction."""
    now_utc = as_utc(now)
    supporting_origins: set[str] = set()
    has_contradiction = False
    stale_count = 0
    ai_only_skipped = 0

    for obs in observations:
        if obs.ai_only_opinion:
            # Hard invariant: an AI verdict alone can NEVER satisfy a required observation
            ai_only_skipped += 1
            continue
        age_s = (now_utc - as_utc(obs.observed_at)).total_seconds()
        max_age = (
            policy.max_physical_evidence_age_s
            if obs.evidence_domain == "physical_inspection"
            else policy.max_evidence_age_s
        )
        if age_s > max_age or age_s < -30.0:
            stale_count += 1
            continue
        if obs.contradicts_claim:
            has_contradiction = True
        elif obs.supports_claim:
            supporting_origins.add(obs.origin_source_id)

    if has_contradiction:
        return False, len(supporting_origins), "truth_contradiction_detected"
    if len(supporting_origins) < policy.min_independent_truth_observations:
        return (
            False,
            len(supporting_origins),
            (
                f"insufficient_independent_truth({len(supporting_origins)}<"
                f"{policy.min_independent_truth_observations}, stale={stale_count}, "
                f"ai_only_ignored={ai_only_skipped})"
            ),
        )
    return True, len(supporting_origins), "truth_verified"


def evaluate_trust_gate(
    *,
    profile: TrustProfile,
    requested_exposure_units: float,
    policy: AdaptiveDefensePolicy,
) -> tuple[bool, int, str]:
    """Verify calibrated context-scoped trustworthiness without punishing honest imperfection.

    1. Credits honest early disclosure and completed fallback remediations.
    2. Smoothly graduates newcomers (no first-trade cliff when witnesses < 2).
    3. Bounds exposure during a single pending dispute instead of freezing honest peers.
    """
    unique_witnesses = len(set(profile.independent_witness_origins))
    if (
        not math.isfinite(requested_exposure_units)
        or requested_exposure_units < 0
        or profile.fulfilled_commitments > profile.total_commitments
    ):
        return False, unique_witnesses, "invalid_profile_or_exposure"

    # Pending disputes: bound exposure cleanly up to max_bounded_disputes; block beyond that
    if profile.unresolved_disputes > policy.max_unresolved_disputes:
        if (
            profile.unresolved_disputes <= policy.max_bounded_disputes
            and profile.total_commitments > 0
            and requested_exposure_units <= policy.dispute_bounded_exposure_cap
        ):
            pass
        else:
            return False, unique_witnesses, f"unresolved_disputes({profile.unresolved_disputes})"

    from siri.crypto_gate.graduation import ceiling

    tier, limit = ceiling(profile)
    if tier == "new" or unique_witnesses < policy.min_independent_trust_witnesses:
        limit = min(limit, policy.newcomer_max_exposure_units)
    if requested_exposure_units > limit:
        return (
            False,
            unique_witnesses,
            f"graduated_exposure_exceeded({requested_exposure_units}>{limit}, {tier})",
        )
    if profile.total_commitments == 0:
        return True, unique_witnesses, "graduated_bounded_exposure"
    # Established peers: credit honest voluntary disclosures & completed fallback remediations!
    shortfalls = max(0, profile.total_commitments - profile.fulfilled_commitments)
    remedied_credit = min(profile.remedied_failures, shortfalls) * policy.remediation_credit_weight
    disclosure_credit = (
        min(profile.voluntary_disclosures, max(1, shortfalls)) * policy.disclosure_bonus_weight
    )
    effective_rate = min(
        1.0,
        (profile.fulfilled_commitments + remedied_credit + disclosure_credit)
        / profile.total_commitments,
    )
    if effective_rate < policy.min_fulfillment_rate:
        return (
            False,
            unique_witnesses,
            f"effective_reliability_below_policy({effective_rate:.3f}<{policy.min_fulfillment_rate:.3f})",
        )
    if tier == "new":
        return True, unique_witnesses, "graduated_bounded_exposure"
    return True, unique_witnesses, "trust_verified"


def compute_adaptive_duration(
    *,
    profile: TrustProfile,
    independent_truth_count: int,
    requested_exposure_units: float,
    policy: AdaptiveDefensePolicy,
) -> float:
    """Dynamically compute scoped capability duration from live Truth, Trust, and exposure."""
    if profile.is_newcomer or profile.total_commitments == 0:
        raw = min(policy.base_duration_s, policy.newcomer_duration_cap_s)
    else:
        trust_bonus = profile.fulfilled_commitments * policy.trust_depth_bonus_s_per_commitment
        truth_bonus = (
            max(0, independent_truth_count - policy.min_independent_truth_observations) * 30.0
        )
        exposure_divisor = 1.0 + requested_exposure_units * policy.exposure_shrink_factor
        raw = (policy.base_duration_s + trust_bonus + truth_bonus) / exposure_divisor

    clamped = max(policy.min_duration_s, min(policy.max_duration_s, raw))
    return round(clamped, 2)


class CryptoEngagementMachine:
    """Durable state machine enforcing Truth AND Trust coexistence + automatic revocation."""

    def __init__(
        self,
        *,
        database_url: str,
        node_keypair: Ed25519KeyPair,
        policy: AdaptiveDefensePolicy | None = None,
    ) -> None:
        self.database_url = database_url
        self.node_keypair = node_keypair
        self.policy = policy or AdaptiveDefensePolicy(policy_version="defense-v1.0")
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)
        self._exclusions = ProvenExclusionRegistry(database_url)

    def _log(
        self,
        session: Session,
        *,
        session_id: str,
        event_type: str,
        from_state: str | None,
        to_state: str,
        reason: str,
        details: dict[str, Any] | None = None,
        now: datetime,
    ) -> None:
        session.add(
            CryptoEventRecord(
                event_id=f"cev-{uuid.uuid4().hex[:12]}",
                session_id=session_id,
                event_type=event_type,
                from_state=from_state,
                to_state=to_state,
                policy_version=self.policy.policy_version,
                reason=reason,
                details_json=details or {},
                created_at=now,
            )
        )

    def request_engagement(
        self,
        *,
        session_id: str,
        signed_request: SignedEnvelope,
        observations: Sequence[TruthObservation],
        trust_profile: TrustProfile,
        requested_exposure_units: float,
        now: datetime | None = None,
    ) -> EngagementDecision:
        """The caller may request scope but cannot provide its own evidence or track record."""
        if not math.isfinite(requested_exposure_units) or requested_exposure_units < 0:
            raise ValueError("Invalid exposure")
        with self._session_factory() as db:
            gate.serialize(db)
            challenge = None
            decision = None
            denied_trust = None
            profile = TrustProfile(
                peer_id=signed_request.signer_id, activity_context=trust_profile.activity_context
            )
            facts: list[TruthObservation] = []
            payload = signed_request.payload
            bound = (
                verify_signed_envelope(signed_request)
                and profile.peer_id == trust_profile.peer_id
                and payload.get("session") == session_id
                and payload.get("action") == profile.activity_context
                and payload.get("exposure") == requested_exposure_units
                and math.isfinite(requested_exposure_units)
                and requested_exposure_units >= 0
            )
            if bound:
                try:
                    decision = gate.require(
                        db,
                        "engage",
                        profile.activity_context,
                        {profile.peer_id: signed_request.public_key_hex},
                        payload,
                        Fraction(str(requested_exposure_units)),
                        record=False,
                    )
                    profile = TrustProfile.model_validate(decision.profiles[profile.peer_id])
                    facts = gate.evidence(db, decision)
                except gate.Held as exc:
                    challenge = exc.intent
                    if exc.reason.startswith("DeniedTrust"):
                        denied_trust = exc.reason
                        profile = gate.history(db, profile.peer_id, profile.activity_context)
                        if exc.intent:
                            facts = gate.evidence(db, Admission(intent=exc.intent))
            return self._evaluate(
                db,
                session_id=session_id,
                signed_request=signed_request,
                observations=facts,
                trust_profile=profile,
                requested_exposure_units=requested_exposure_units,
                now=now,
                admission=decision,
                denied_trust=denied_trust,
                challenge=challenge,
            )

    def _evaluate(
        self,
        session: Session,
        *,
        session_id: str,
        signed_request: SignedEnvelope,
        observations: Sequence[TruthObservation],
        trust_profile: TrustProfile,
        requested_exposure_units: float,
        now: datetime | None,
        admission: Admission | None,
        denied_trust: str | None = None,
        challenge: gate.Data | None = None,
    ) -> EngagementDecision:
        ts = now or utc_now()
        sig_ok = verify_signed_envelope(signed_request)
        evidence_sha = sha256_bytes(
            canonical_json_bytes({"obs": [o.model_dump(mode="json") for o in observations]})
        )
        exclusion = self._exclusions.check_actor_exclusion(
            actor_id=trust_profile.peer_id,
            actor_pubkey_hex=signed_request.public_key_hex,
        )
        truth_ok, truth_cnt, truth_reason = evaluate_truth_gate(
            observations=observations, policy=self.policy, now=ts
        )
        trust_ok, trust_cnt, trust_reason = evaluate_trust_gate(
            profile=trust_profile,
            requested_exposure_units=requested_exposure_units,
            policy=self.policy,
        )

        if denied_trust:
            trust_ok, trust_reason = False, denied_trust

        # Dual-gate invariant + proven exclusion bar (zero bank/government exemptions)
        state: EngagementState
        engaged = False
        duration_s = 0.0
        capability_env: SignedEnvelope | None = None
        issued_at: datetime | None = None
        expires_at: datetime | None = None

        if exclusion is not None:
            state = "DeniedExcludedActor"
            reason = (
                f"barred_by_proven_exclusion({exclusion.exclusion_id}:{exclusion.violation_kind})"
            )
        elif not sig_ok:
            state = "DeniedTruth"
            reason = "invalid_ed25519_request_signature"
        elif not truth_ok:
            state = "HeldForEvidence" if "insufficient" in truth_reason else "DeniedTruth"
            reason = truth_reason
        elif not trust_ok:
            state = "DeniedTrust"
            reason = trust_reason
        else:
            if admission and not session.get(Admission, admission.digest):
                session.add(admission)
            state = "Engaged"
            engaged = True
            duration_s = compute_adaptive_duration(
                profile=trust_profile,
                independent_truth_count=truth_cnt,
                requested_exposure_units=requested_exposure_units,
                policy=self.policy,
            )
            issued_at = ts
            expires_at = ts + timedelta(seconds=duration_s)
            reason = "engaged_truth_and_trust_coexist"
            capability_env = self.node_keypair.sign_payload(
                {
                    "session_id": session_id,
                    "admission": admission.digest if admission else None,
                    "peer_id": trust_profile.peer_id,
                    "peer_public_key_hex": signed_request.public_key_hex,
                    "activity_context": trust_profile.activity_context,
                    "evidence_sha256": evidence_sha,
                    "policy_version": self.policy.policy_version,
                    "max_exposure_units": requested_exposure_units,
                    "issued_at": issued_at.isoformat(),
                    "expires_at": expires_at.isoformat(),
                }
            )

        rec = CryptoSessionRecord(
            session_id=session_id,
            peer_id=trust_profile.peer_id,
            peer_public_key_hex=signed_request.public_key_hex,
            activity_context=trust_profile.activity_context,
            state=state,
            truth_passed=truth_ok,
            trust_passed=trust_ok,
            policy_version=self.policy.policy_version,
            evidence_sha256=evidence_sha,
            max_exposure_units=requested_exposure_units,
            adaptive_duration_s=duration_s,
            issued_at=issued_at,
            expires_at=expires_at,
            capability_envelope_json=(
                capability_env.model_dump() if capability_env is not None else None
            ),
        )
        previous = session.get(CryptoSessionRecord, session_id)
        if previous is not None and (
            previous.state != "HeldForEvidence"
            or previous.peer_id != rec.peer_id
            or previous.peer_public_key_hex != rec.peer_public_key_hex
            or previous.activity_context != rec.activity_context
            or previous.max_exposure_units != rec.max_exposure_units
        ):
            raise gate.Held("Conflicting or already used session")
        previous_state = previous.state if previous else "Requested"
        session.merge(rec)
        self._log(
            session,
            session_id=session_id,
            event_type="engagement_evaluated",
            from_state=previous_state,
            to_state=state,
            reason=reason,
            details={
                "sig_ok": sig_ok,
                "truth_ok": truth_ok,
                "trust_ok": trust_ok,
                "adaptive_duration_s": duration_s,
            },
            now=ts,
        )
        session.commit()
        return EngagementDecision(
            session_id=session_id,
            state=state,
            engaged=engaged,
            signature_valid=sig_ok,
            truth_passed=truth_ok,
            trust_passed=trust_ok,
            independent_truth_count=truth_cnt,
            independent_trust_witness_count=trust_cnt,
            adaptive_duration_s=duration_s,
            policy_version=self.policy.policy_version,
            reason=reason,
            capability_envelope=capability_env,
            intent=challenge,
        )

    def evaluate_live_telemetry(
        self,
        *,
        session_id: str,
        telemetry: LiveSessionTelemetry,
        now: datetime | None = None,
    ) -> RevocationCheckOutcome:
        """Automatically revoke or expire an active capability based on evolving defense rules."""
        ts = now or utc_now()
        with self._session_factory() as session:
            rec = session.get(CryptoSessionRecord, session_id)
            if rec is None:
                raise ValueError(f"Crypto session '{session_id}' not found.")
            if rec.state != "Engaged":
                return RevocationCheckOutcome(
                    session_id=session_id,
                    state=cast(EngagementState, rec.state),
                    revoked_or_expired=rec.state in {"Revoked", "Expired"},
                    triggered_rules=[],
                    exposure_window_s=telemetry.elapsed_s,
                )

            triggers: list[str] = []
            if self.policy.revoke_on_receipt_mutation and telemetry.receipt_mutation_detected:
                triggers.append("receipt_mutation_detected")
            if self.policy.revoke_on_new_contradiction and telemetry.new_contradiction_detected:
                triggers.append("new_truth_contradiction")
            if self.policy.revoke_on_shared_origin_burst and telemetry.shared_origin_burst_detected:
                triggers.append("shared_origin_witness_burst")
            if telemetry.probing_requests_per_min > self.policy.max_probing_rate_per_min:
                triggers.append(
                    f"probing_burst({telemetry.probing_requests_per_min}>"
                    f"{self.policy.max_probing_rate_per_min})"
                )
            if telemetry.behavioral_drift_score > self.policy.max_behavioral_drift_score:
                triggers.append(
                    f"behavioral_drift({telemetry.behavioral_drift_score}>"
                    f"{self.policy.max_behavioral_drift_score})"
                )
            if telemetry.evidence_age_s > self.policy.max_evidence_age_s:
                triggers.append("evidence_freshness_expired")

            if triggers:
                if rec.capability_envelope_json and (
                    telemetry.receipt_mutation_detected
                    or telemetry.probing_requests_per_min > self.policy.max_probing_rate_per_min
                    or telemetry.behavioral_drift_score > self.policy.max_behavioral_drift_score
                ):
                    from siri.crypto_gate import constitution as law

                    env = SignedEnvelope.model_validate(rec.capability_envelope_json)
                    if env.payload.get("admission"):
                        law.quarantine(
                            session,
                            rec.peer_public_key_hex,
                            "Device anomaly during authorized session",
                        )
                rec.state = "Revoked"
                rec.revoked_at = ts
                rec.revocation_reason = "; ".join(triggers)
                rec.updated_at = ts
                self._log(
                    session,
                    session_id=session_id,
                    event_type="auto_revoked",
                    from_state="Engaged",
                    to_state="Revoked",
                    reason=rec.revocation_reason,
                    details={"triggers": triggers, "elapsed_s": telemetry.elapsed_s},
                    now=ts,
                )
                session.commit()
                return RevocationCheckOutcome(
                    session_id=session_id,
                    state="Revoked",
                    revoked_or_expired=True,
                    triggered_rules=triggers,
                    exposure_window_s=telemetry.elapsed_s,
                )

            expired = telemetry.elapsed_s >= rec.adaptive_duration_s or (
                rec.expires_at is not None and as_utc(ts) >= as_utc(rec.expires_at)
            )
            if expired:
                rec.state = "Expired"
                rec.updated_at = ts
                self._log(
                    session,
                    session_id=session_id,
                    event_type="capability_expired",
                    from_state="Engaged",
                    to_state="Expired",
                    reason="Adaptive capability duration elapsed.",
                    now=ts,
                )
                session.commit()
                return RevocationCheckOutcome(
                    session_id=session_id,
                    state="Expired",
                    revoked_or_expired=True,
                    triggered_rules=["adaptive_duration_elapsed"],
                    exposure_window_s=min(telemetry.elapsed_s, rec.adaptive_duration_s),
                )

            return RevocationCheckOutcome(
                session_id=session_id,
                state="Engaged",
                revoked_or_expired=False,
                triggered_rules=[],
                exposure_window_s=telemetry.elapsed_s,
            )

    def is_capability_active(self, session_id: str, now: datetime | None = None) -> bool:
        """Return True strictly if session is Engaged, signature verifies, and within duration."""
        ts = now or utc_now()
        with self._session_factory() as session:
            rec = session.get(CryptoSessionRecord, session_id)
            if rec is None or rec.state != "Engaged" or rec.capability_envelope_json is None:
                return False
            if (
                rec.issued_at is None
                or as_utc(ts) < as_utc(rec.issued_at)
                or rec.expires_at is None
                or as_utc(ts) >= as_utc(rec.expires_at)
            ):
                return False
            env = SignedEnvelope.model_validate(rec.capability_envelope_json)
            ref = env.payload.get("admission")
            if (
                not ref
                or env.payload.get("session_id") != session_id
                or env.payload.get("peer_id") != rec.peer_id
                or env.payload.get("peer_public_key_hex") != rec.peer_public_key_hex
                or env.payload.get("activity_context") != rec.activity_context
                or env.payload.get("max_exposure_units") != rec.max_exposure_units
                or env.payload.get("expires_at") != as_utc(rec.expires_at).isoformat()
            ):
                return False
            decision = session.get(Admission, ref)
            if not decision or decision.digest != gate.digest(decision.intent):
                return False
            try:
                gate.revalidate(session, decision)
            except (gate.Held, ValueError):
                return False
            return verify_signed_envelope(
                env, expected_public_key_hex=self.node_keypair.public_key_hex
            )


def check_crypto_engagement_fsm_spec() -> FormalCheckReport:
    """Bounded formal check proving Truth+Trust coexistence, zero key-only bypass & revocation.

    State tuple: (state, sig_valid, truth_ok, trust_ok, was_revoked)
    """
    initial = ("Requested", False, False, False, False)
    events = [
        "verify_sig",
        "verify_truth",
        "verify_trust",
        "attempt_engage",
        "trigger_auto_revoke",
        "adaptive_expire",
        "attempt_reengage_after_revoke",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        st, sig, tr_ok, ts_ok, revoked = state

        if event == "attempt_reengage_after_revoke":
            # Mechanically forbidden: revocation is irreversible for a session
            return None
        if st in {"Revoked", "Expired"}:
            return None

        if st == "Requested":
            if event == "verify_sig" and not sig:
                return ("Requested", True, tr_ok, ts_ok, revoked)
            if event == "verify_truth" and not tr_ok:
                return ("Requested", sig, True, ts_ok, revoked)
            if event == "verify_trust" and not ts_ok:
                return ("Requested", sig, tr_ok, True, revoked)
            if event == "attempt_engage":
                if sig and tr_ok and ts_ok:
                    return ("Engaged", sig, tr_ok, ts_ok, False)
                return None

        if st == "Engaged":
            if event == "trigger_auto_revoke":
                return ("Revoked", sig, tr_ok, ts_ok, True)
            if event == "adaptive_expire":
                return ("Expired", sig, tr_ok, ts_ok, False)

        return None

    return check_bounded_fsm(
        spec_name="siri_truth_trust_crypto_engagement_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "truth_and_trust_coexistence": lambda s: (
                isinstance(s, tuple)
                and (s[0] != "Engaged" or (bool(s[1]) and bool(s[2]) and bool(s[3])))
            ),
            "revocation_is_irreversible": lambda s: (
                isinstance(s, tuple) and (not bool(s[4]) or s[0] == "Revoked")
            ),
        },
        terminal_states={
            ("Revoked", True, True, True, True),
            ("Expired", True, True, True, False),
        },
        max_depth=8,
        assumptions=[
            "Audited Ed25519 signature verification precedes capability issuance.",
            "Neither Truth alone nor Trust alone nor key signature alone can enter Engaged.",
        ],
    )
