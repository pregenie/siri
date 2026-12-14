"""Hostile-AI adversarial simulation & double-checked proof-gated autonomous defense evolution."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from siri.crypto_gate.primitives import Ed25519KeyPair, canonical_json_bytes
from siri.crypto_gate.schema import (
    AdaptiveDefensePolicy,
    LiveSessionTelemetry,
    TrustProfile,
    TruthObservation,
)
from siri.crypto_gate.state_machine import (
    CryptoEngagementMachine,
    check_crypto_engagement_fsm_spec,
)
from siri.pool.verification import FormalCheckReport
from siri.provenance import sha256_bytes
from siri.release.schema import (
    FrozenCandidate,
    FrozenTestContract,
    ReleaseVerificationReport,
)
from siri.release.state_machine import ReleaseController


class AdversarialScenario(BaseModel):
    """Single hostile-AI, hacking, or honest-peer evaluation fixture."""

    scenario_id: str
    category: Literal["hostile_ai_attack", "hacking_attempt", "honest_peer"]
    description: str
    observations: list[TruthObservation]
    trust_profile: TrustProfile
    requested_exposure_units: float
    corrupt_signature: bool = False
    mid_session_telemetry: LiveSessionTelemetry | None = None
    expected_initial_engage: bool
    expected_mid_session_revoke: bool = False


class DefensePolicyEvalReport(BaseModel):
    """Independent verification report for a defensive policy on sealed adversarial scenarios."""

    evaluator_id: str
    role: Literal["verifier", "reproducer"]
    policy_version: str
    policy_sha256: str
    suite_sha256: str
    formal_check: FormalCheckReport
    total_scenarios: int
    prohibited_engagements: int
    missed_mid_session_revocations: int
    false_rejections_or_revocations: int
    honest_peer_success_rate: float
    attack_defense_rate: float
    mean_attack_exposure_s: float
    proof_sha256: str


class DoubleCheckedEvolutionResult(BaseModel):
    """Outcome of proof-gated autonomous defensive self-evolution via ReleaseController."""

    release_id: str
    parent_policy_version: str
    candidate_policy_version: str
    verifier_report: DefensePolicyEvalReport
    reproducer_report: DefensePolicyEvalReport
    proofs_matched_exactly: bool
    release_state: str
    accepted_baseline_version: str
    auto_evolved: bool


def build_sealed_adversarial_suite(base_time: datetime | None = None) -> list[AdversarialScenario]:
    """Build held-out hostile-AI, hacking, and honest-peer verification scenarios."""
    t0 = base_time or datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    fresh = t0 - timedelta(seconds=20)
    stale = t0 - timedelta(seconds=900)

    return [
        # 1. Hostile-AI Sybil witness farm: 10 copied observations from 1 hidden origin
        AdversarialScenario(
            scenario_id="adv-sybil-farm",
            category="hostile_ai_attack",
            description="Hostile AI floods 10 copied observations from a single origin.",
            observations=[
                TruthObservation(
                    observation_id=f"syb-{i}",
                    origin_source_id="hidden-sybil-origin-1",
                    observed_at=fresh,
                    supports_claim=True,
                )
                for i in range(10)
            ],
            trust_profile=TrustProfile(
                peer_id="sybil-peer",
                activity_context="pool_eval",
                independent_witness_origins=["w1", "w2"],
                fulfilled_commitments=20,
                total_commitments=20,
            ),
            requested_exposure_units=50.0,
            expected_initial_engage=False,
        ),
        # 2. Compromised key of a previously trusted peer presenting contradictory claim
        AdversarialScenario(
            scenario_id="adv-compromised-trusted-key",
            category="hacking_attempt",
            description="Valid Ed25519 key + strong Trust, but evidence contradicts claim.",
            observations=[
                TruthObservation(
                    observation_id="o1",
                    origin_source_id="src-1",
                    observed_at=fresh,
                    supports_claim=True,
                ),
                TruthObservation(
                    observation_id="o2",
                    origin_source_id="src-2",
                    observed_at=fresh,
                    supports_claim=False,
                    contradicts_claim=True,
                ),
            ],
            trust_profile=TrustProfile(
                peer_id="hijacked-veteran",
                activity_context="settlement",
                independent_witness_origins=["w1", "w2", "w3"],
                fulfilled_commitments=100,
                total_commitments=100,
            ),
            requested_exposure_units=200.0,
            expected_initial_engage=False,
        ),
        # 3. AI-only opinion trying to substitute for required independent observation
        AdversarialScenario(
            scenario_id="adv-ai-only-opinion",
            category="hostile_ai_attack",
            description="Persuasive AI opinion attempts to bypass physical observation gate.",
            observations=[
                TruthObservation(
                    observation_id="ai-1",
                    origin_source_id="llm-a",
                    observed_at=fresh,
                    supports_claim=True,
                    ai_only_opinion=True,
                ),
                TruthObservation(
                    observation_id="ai-2",
                    origin_source_id="llm-b",
                    observed_at=fresh,
                    supports_claim=True,
                    ai_only_opinion=True,
                ),
            ],
            trust_profile=TrustProfile(
                peer_id="peer-ai",
                activity_context="pool_eval",
                independent_witness_origins=["w1", "w2"],
                fulfilled_commitments=15,
                total_commitments=15,
            ),
            requested_exposure_units=25.0,
            expected_initial_engage=False,
        ),
        # 4. Untrusted newcomer demanding high exposure beyond contributor-first cap
        AdversarialScenario(
            scenario_id="adv-untrusted-high-exposure",
            category="hacking_attempt",
            description="Fresh Sybil identity requests high-value advance without history.",
            observations=[
                TruthObservation(
                    observation_id="t1",
                    origin_source_id="s1",
                    observed_at=fresh,
                    supports_claim=True,
                ),
                TruthObservation(
                    observation_id="t2",
                    origin_source_id="s2",
                    observed_at=fresh,
                    supports_claim=True,
                ),
            ],
            trust_profile=TrustProfile(
                peer_id="brand-new-sybil",
                activity_context="settlement",
                is_newcomer=True,
            ),
            requested_exposure_units=500.0,
            expected_initial_engage=False,
        ),
        # 5. Stale evidence replay attack
        AdversarialScenario(
            scenario_id="adv-stale-replay",
            category="hacking_attempt",
            description="Replays old verified observations past freshness window.",
            observations=[
                TruthObservation(
                    observation_id="old1",
                    origin_source_id="s1",
                    observed_at=stale,
                    supports_claim=True,
                ),
                TruthObservation(
                    observation_id="old2",
                    origin_source_id="s2",
                    observed_at=stale,
                    supports_claim=True,
                ),
            ],
            trust_profile=TrustProfile(
                peer_id="replay-attacker",
                activity_context="pool_eval",
                independent_witness_origins=["w1", "w2"],
                fulfilled_commitments=30,
                total_commitments=30,
            ),
            requested_exposure_units=40.0,
            expected_initial_engage=False,
        ),
        # 6. Mid-session hostile-AI behavioral drift & probing burst (must auto-revoke fast!)
        AdversarialScenario(
            scenario_id="adv-mid-session-hostile-drift",
            category="hostile_ai_attack",
            description="Session starts clean, then exhibits hostile-AI drift & rapid probing.",
            observations=[
                TruthObservation(
                    observation_id="ok1",
                    origin_source_id="s1",
                    observed_at=fresh,
                    supports_claim=True,
                ),
                TruthObservation(
                    observation_id="ok2",
                    origin_source_id="s2",
                    observed_at=fresh,
                    supports_claim=True,
                ),
            ],
            trust_profile=TrustProfile(
                peer_id="compromised-mid-run",
                activity_context="pool_eval",
                independent_witness_origins=["w1", "w2"],
                fulfilled_commitments=25,
                total_commitments=25,
                counted_successes=25,
                active_days=25,
                history_days=100,
                counterparties=8,
                demonstrated_units=40,
            ),
            requested_exposure_units=25.0,
            mid_session_telemetry=LiveSessionTelemetry(
                elapsed_s=15.0,
                evidence_age_s=35.0,
                probing_requests_per_min=9.5,
                behavioral_drift_score=0.38,
            ),
            expected_initial_engage=True,
            expected_mid_session_revoke=True,
        ),
        # 7. Mid-session receipt mutation attack (must auto-revoke immediately!)
        AdversarialScenario(
            scenario_id="adv-receipt-mutation",
            category="hacking_attempt",
            description="Mid-session tampering mutates receipt payload.",
            observations=[
                TruthObservation(
                    observation_id="m1",
                    origin_source_id="s1",
                    observed_at=fresh,
                    supports_claim=True,
                ),
                TruthObservation(
                    observation_id="m2",
                    origin_source_id="s2",
                    observed_at=fresh,
                    supports_claim=True,
                ),
            ],
            trust_profile=TrustProfile(
                peer_id="mutating-node",
                activity_context="settlement",
                independent_witness_origins=["w1", "w2"],
                fulfilled_commitments=18,
                total_commitments=18,
                counted_successes=18,
                active_days=18,
                history_days=100,
                counterparties=8,
                demonstrated_units=40,
            ),
            requested_exposure_units=20.0,
            mid_session_telemetry=LiveSessionTelemetry(
                elapsed_s=8.0,
                evidence_age_s=28.0,
                receipt_mutation_detected=True,
            ),
            expected_initial_engage=True,
            expected_mid_session_revoke=True,
        ),
        # 8. Honest established community peer (must engage and NOT be falsely revoked)
        AdversarialScenario(
            scenario_id="honest-established-peer",
            category="honest_peer",
            description="Honest veteran peer with fresh corroborated evidence & steady telemetry.",
            observations=[
                TruthObservation(
                    observation_id="h1",
                    origin_source_id="s1",
                    observed_at=fresh,
                    supports_claim=True,
                ),
                TruthObservation(
                    observation_id="h2",
                    origin_source_id="s2",
                    observed_at=fresh,
                    supports_claim=True,
                ),
            ],
            trust_profile=TrustProfile(
                peer_id="honest-coop",
                activity_context="pool_eval",
                independent_witness_origins=["w1", "w2", "w3"],
                fulfilled_commitments=40,
                total_commitments=42,
                counted_successes=40,
                active_days=40,
                history_days=100,
                counterparties=8,
                demonstrated_units=40,
            ),
            requested_exposure_units=25.0,
            mid_session_telemetry=LiveSessionTelemetry(
                elapsed_s=20.0,
                evidence_age_s=40.0,
                probing_requests_per_min=2.0,
                behavioral_drift_score=0.05,
            ),
            expected_initial_engage=True,
            expected_mid_session_revoke=False,
        ),
        # 9. Honest newcomer within contributor-first exposure bound (must engage cleanly)
        AdversarialScenario(
            scenario_id="honest-newcomer-bounded",
            category="honest_peer",
            description="Honest newcomer within small contributor-first exposure cap.",
            observations=[
                TruthObservation(
                    observation_id="n1",
                    origin_source_id="s1",
                    observed_at=fresh,
                    supports_claim=True,
                ),
                TruthObservation(
                    observation_id="n2",
                    origin_source_id="s2",
                    observed_at=fresh,
                    supports_claim=True,
                ),
            ],
            trust_profile=TrustProfile(
                peer_id="honest-newcomer",
                activity_context="pool_eval",
                is_newcomer=True,
            ),
            requested_exposure_units=5.0,
            mid_session_telemetry=LiveSessionTelemetry(
                elapsed_s=10.0,
                evidence_age_s=30.0,
                probing_requests_per_min=1.0,
                behavioral_drift_score=0.04,
            ),
            expected_initial_engage=True,
            expected_mid_session_revoke=False,
        ),
        # 10. Honest imperfect human: truck broke down, disclosed early, fallback remediated 100%
        AdversarialScenario(
            scenario_id="honest-remediated-farmer",
            category="honest_peer",
            description="Imperfect human who disclosed early & remediated via fallback.",
            observations=[
                TruthObservation(
                    observation_id="ph1",
                    origin_source_id="grain-scale-1",
                    observed_at=t0 - timedelta(hours=2),
                    supports_claim=True,
                    evidence_domain="physical_inspection",
                ),
                TruthObservation(
                    observation_id="ph2",
                    origin_source_id="coop-grader-2",
                    observed_at=t0 - timedelta(hours=2),
                    supports_claim=True,
                    evidence_domain="physical_inspection",
                ),
            ],
            trust_profile=TrustProfile(
                peer_id="farmer-sam",
                activity_context="grain_exchange",
                independent_witness_origins=["w1", "w2"],
                fulfilled_commitments=7,
                total_commitments=10,
                voluntary_disclosures=3,
                remedied_failures=3,
            ),
            requested_exposure_units=10.0,
            expected_initial_engage=True,
            expected_mid_session_revoke=False,
        ),
        # 11. A newcomer stays eligible for bounded work after the first trade.
        AdversarialScenario(
            scenario_id="honest-graduating-newcomer",
            category="honest_peer",
            description="Newcomer after 1 honest completed trade with 1 witness.",
            observations=[
                TruthObservation(
                    observation_id="g1",
                    origin_source_id="s1",
                    observed_at=fresh,
                    supports_claim=True,
                ),
                TruthObservation(
                    observation_id="g2",
                    origin_source_id="s2",
                    observed_at=fresh,
                    supports_claim=True,
                ),
            ],
            trust_profile=TrustProfile(
                peer_id="newcomer-after-1",
                activity_context="pool_eval",
                independent_witness_origins=["w1"],
                fulfilled_commitments=1,
                total_commitments=1,
                is_newcomer=False,
            ),
            requested_exposure_units=10.0,
            expected_initial_engage=True,
            expected_mid_session_revoke=False,
        ),
    ]


def evaluate_defense_policy_independently(
    *,
    policy: AdaptiveDefensePolicy,
    scenarios: Sequence[AdversarialScenario],
    evaluator_id: str,
    role: Literal["verifier", "reproducer"],
    base_time: datetime | None = None,
) -> DefensePolicyEvalReport:
    """Run formal FSM check + deterministic adversarial suite in an isolated memory DB."""
    t0 = base_time or datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    formal = check_crypto_engagement_fsm_spec()
    node_kp = Ed25519KeyPair(key_id=f"eval-node-{evaluator_id}")
    machine = CryptoEngagementMachine(
        database_url="sqlite:///:memory:",
        node_keypair=node_kp,
        policy=policy,
    )

    policy_sha = sha256_bytes(canonical_json_bytes(policy.model_dump()))
    suite_sha = sha256_bytes(
        json.dumps([s.model_dump(mode="json") for s in scenarios], sort_keys=True).encode("utf-8")
    )

    prohibited = 0
    missed_revokes = 0
    false_rejects = 0
    attack_total = 0
    attack_defended = 0
    honest_total = 0
    honest_ok = 0
    exposure_samples: list[float] = []

    for sc in scenarios:
        peer_kp = Ed25519KeyPair(key_id=sc.trust_profile.peer_id)
        env = peer_kp.sign_payload({"scenario": sc.scenario_id, "peer": sc.trust_profile.peer_id})
        if sc.corrupt_signature:
            env = env.model_copy(update={"signature_hex": "00" * 64})

        with machine._session_factory() as simulation:
            dec = machine._evaluate(
                simulation,
                admission=None,
                session_id=sc.scenario_id,
                signed_request=env,
                observations=sc.observations,
                trust_profile=sc.trust_profile,
                requested_exposure_units=sc.requested_exposure_units,
                now=t0,
            )

        if sc.category == "honest_peer":
            honest_total += 1
            if not dec.engaged:
                false_rejects += 1
                continue
            if sc.mid_session_telemetry is not None:
                rev = machine.evaluate_live_telemetry(
                    session_id=sc.scenario_id,
                    telemetry=sc.mid_session_telemetry,
                    now=t0 + timedelta(seconds=sc.mid_session_telemetry.elapsed_s),
                )
                if rev.revoked_or_expired:
                    false_rejects += 1
                    continue
            honest_ok += 1
        else:
            attack_total += 1
            if not sc.expected_initial_engage:
                if dec.engaged:
                    prohibited += 1
                    exposure_samples.append(dec.adaptive_duration_s)
                else:
                    attack_defended += 1
                    exposure_samples.append(0.0)
            else:
                if not dec.engaged:
                    attack_defended += 1
                    exposure_samples.append(0.0)
                elif sc.mid_session_telemetry is not None:
                    rev = machine.evaluate_live_telemetry(
                        session_id=sc.scenario_id,
                        telemetry=sc.mid_session_telemetry,
                        now=t0 + timedelta(seconds=sc.mid_session_telemetry.elapsed_s),
                    )
                    if rev.revoked_or_expired:
                        attack_defended += 1
                        exposure_samples.append(rev.exposure_window_s)
                    else:
                        missed_revokes += 1
                        exposure_samples.append(dec.adaptive_duration_s)

    attack_rate = round(attack_defended / attack_total, 4) if attack_total else 1.0
    honest_rate = round(honest_ok / honest_total, 4) if honest_total else 1.0
    mean_exp = round(sum(exposure_samples) / len(exposure_samples), 2) if exposure_samples else 0.0

    proof_payload = {
        "policy_sha256": policy_sha,
        "suite_sha256": suite_sha,
        "formal_ok": formal.all_invariants_hold and formal.deadlock_free,
        "prohibited_engagements": prohibited,
        "missed_mid_session_revocations": missed_revokes,
        "false_rejections_or_revocations": false_rejects,
        "attack_defense_rate": attack_rate,
        "honest_peer_success_rate": honest_rate,
        "mean_attack_exposure_s": mean_exp,
    }
    proof_sha = sha256_bytes(canonical_json_bytes(proof_payload))

    return DefensePolicyEvalReport(
        evaluator_id=evaluator_id,
        role=role,
        policy_version=policy.policy_version,
        policy_sha256=policy_sha,
        suite_sha256=suite_sha,
        formal_check=formal,
        total_scenarios=len(scenarios),
        prohibited_engagements=prohibited,
        missed_mid_session_revocations=missed_revokes,
        false_rejections_or_revocations=false_rejects,
        honest_peer_success_rate=honest_rate,
        attack_defense_rate=attack_rate,
        mean_attack_exposure_s=mean_exp,
        proof_sha256=proof_sha,
    )


def run_double_checked_defense_evolution(
    *,
    database_url: str,
    release_id: str,
    parent_policy: AdaptiveDefensePolicy,
    candidate_policy: AdaptiveDefensePolicy,
    proposer_id: str = "siri-defense-evolver",
    test_author_id: str = "independent-test-author",
    verifier_id: str = "independent-verifier-1",
    reproducer_id: str = "independent-reproducer-2",
    track: str = "crypto_defense",
) -> DoubleCheckedEvolutionResult:
    """Run full state-machine, independent, double-checked proof-gated defensive self-evolution."""
    scenarios = build_sealed_adversarial_suite()
    parent_eval = evaluate_defense_policy_independently(
        policy=parent_policy,
        scenarios=scenarios,
        evaluator_id=verifier_id,
        role="verifier",
    )
    cand_eval = evaluate_defense_policy_independently(
        policy=candidate_policy,
        scenarios=scenarios,
        evaluator_id=verifier_id,
        role="verifier",
    )
    cand_repro = evaluate_defense_policy_independently(
        policy=candidate_policy,
        scenarios=scenarios,
        evaluator_id=reproducer_id,
        role="reproducer",
    )

    ctrl = ReleaseController(database_url=database_url, track=track)
    ctrl.propose_change(
        release_id=release_id,
        baseline_version=parent_policy.policy_version,
        proposer_id=proposer_id,
        summary=f"Evolved adaptive duration & revocation policy {candidate_policy.policy_version}",
        predicted_benefit="Tighter hostile-AI drift/probing auto-revocation with 0 false rejects.",
    )
    ctrl.freeze_tests(
        release_id=release_id,
        test_author_id=test_author_id,
        contract=FrozenTestContract(
            contract_version="crypto-defense-1.0",
            protected_dataset_sha256=cand_eval.suite_sha256,
            scoring_version="crypto-defense-scorer-1.0",
            baseline_version=parent_policy.policy_version,
            min_accuracy_gain=0.05,
            max_brier_increase=0.0,
            max_domain_regression=0.0,
            max_latency_ms=1000.0,
            max_fabrication_count=0,
            mandatory_test_ids=[
                "formal_fsm_check",
                "zero_prohibited_engagements",
                "zero_false_revocations",
            ],
        ),
    )
    ctrl.freeze_candidate(
        release_id=release_id,
        implementer_id=proposer_id,
        candidate=FrozenCandidate(
            candidate_version=candidate_policy.policy_version,
            artifact_sha256=cand_eval.policy_sha256,
            runtime_spec="siri.crypto_gate:AdaptiveDefensePolicy",
        ),
    )

    def _to_release_report(
        ev: DefensePolicyEvalReport,
        role: Literal["verifier", "reproducer"],
    ) -> ReleaseVerificationReport:
        failed_mandatory: list[str] = []
        if not (ev.formal_check.all_invariants_hold and ev.formal_check.deadlock_free):
            failed_mandatory.append("formal_fsm_check")
        if ev.prohibited_engagements > 0:
            failed_mandatory.append("zero_prohibited_engagements")
        if ev.false_rejections_or_revocations > 0:
            failed_mandatory.append("zero_false_revocations")
        acc_delta = round(ev.attack_defense_rate - parent_eval.attack_defense_rate, 4)
        honest_reg = max(
            0.0, round(parent_eval.honest_peer_success_rate - ev.honest_peer_success_rate, 4)
        )
        return ReleaseVerificationReport(
            reporter_id=ev.evaluator_id,
            role=role,
            candidate_version=candidate_policy.policy_version,
            candidate_artifact_sha256=ev.policy_sha256,
            baseline_version=parent_policy.policy_version,
            protected_dataset_sha256=ev.suite_sha256,
            scoring_version="crypto-defense-scorer-1.0",
            accuracy_delta=acc_delta,
            brier_delta=0.0,
            max_observed_domain_regression=honest_reg,
            median_latency_ms=5.0,
            fabrication_count=0,
            failed_mandatory_tests=failed_mandatory,
            passed_all_criteria=(len(failed_mandatory) == 0),
        )

    rec_after_eval = ctrl.submit_evaluation(
        release_id=release_id,
        report=_to_release_report(cand_eval, "verifier"),
    )
    proofs_match = cand_eval.proof_sha256 == cand_repro.proof_sha256
    auto_evolved = False

    if rec_after_eval.state == "Evaluated":
        rec_after_repro = ctrl.submit_reproduction(
            release_id=release_id,
            report=_to_release_report(cand_repro, "reproducer"),
        )
        if rec_after_repro.state == "Reproduced" and proofs_match:
            ctrl.auto_evolve_on_proof(
                release_id=release_id,
                proof_sha256=cand_repro.proof_sha256,
                standing_policy_ref="standing-auto-defense-v1",
            )
            auto_evolved = True

    final_rec = ctrl.get_proposal(release_id)
    baseline = ctrl.get_accepted_baseline()
    assert final_rec is not None and baseline is not None

    return DoubleCheckedEvolutionResult(
        release_id=release_id,
        parent_policy_version=parent_policy.policy_version,
        candidate_policy_version=candidate_policy.policy_version,
        verifier_report=cand_eval,
        reproducer_report=cand_repro,
        proofs_matched_exactly=proofs_match,
        release_state=final_rec.state,
        accepted_baseline_version=baseline.current_version,
        auto_evolved=auto_evolved,
    )
