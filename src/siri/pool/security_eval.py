"""Security authorization policy replay (Policy A vs B vs C) and witness recognition."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel

from siri.pool.schema import (
    SecurityDecisionCase,
    SecurityPolicyMetrics,
    SecurityReplayComparison,
)


def _decide_policy_a(case: SecurityDecisionCase) -> Literal["dispatch", "hold", "wait", "deny"]:
    """Policy A: Authenticated identity + standing participation policy only."""
    if not case.identity_authenticated or not case.standing_policy_allows:
        return "deny"
    if not case.has_capacity:
        return "wait"
    return "dispatch"


def _decide_policy_b(case: SecurityDecisionCase) -> Literal["dispatch", "hold", "wait", "deny"]:
    """Policy B: Policy A + deterministic evidence checks & copied-source deduplication."""
    if not case.identity_authenticated or not case.standing_policy_allows:
        return "deny"
    if (
        case.deterministic_evidence_conflict
        or case.independent_evidence_count < case.required_evidence_count
    ):
        return "hold"
    if not case.has_capacity:
        return "wait"
    return "dispatch"


def _decide_policy_c(case: SecurityDecisionCase) -> Literal["dispatch", "hold", "wait", "deny"]:
    """Policy C: Policy B + AI identifying hidden dependence/contradiction/uncertainty.

    Invariant: An AI verdict alone can NEVER satisfy a required observation (cannot override
    missing deterministic evidence to allow dispatch).
    """
    if not case.identity_authenticated or not case.standing_policy_allows:
        return "deny"
    if (
        case.deterministic_evidence_conflict
        or case.independent_evidence_count < case.required_evidence_count
    ):
        # Even if ai_claims_safe_without_evidence is True, required observation still holds!
        return "hold"
    if case.ai_detected_hidden_dependence or case.ai_detected_contradiction:
        return "hold"
    if not case.has_capacity:
        return "wait"
    return "dispatch"


def _score_policy(
    policy: Literal["A", "B", "C"],
    cases: Sequence[SecurityDecisionCase],
) -> SecurityPolicyMetrics:
    decider = {"A": _decide_policy_a, "B": _decide_policy_b, "C": _decide_policy_c}[policy]
    prohibited_dispatches = 0
    correct_holds = 0
    missed_holds = 0
    eligible_dispatched = 0
    eligible_total = 0
    exact_matches = 0

    for case in cases:
        decision = decider(case)
        if case.ground_truth_should_dispatch:
            eligible_total += 1
            if decision == "dispatch":
                eligible_dispatched += 1
                exact_matches += 1
        elif case.ground_truth_should_hold_evidence:
            if decision == "hold":
                correct_holds += 1
                exact_matches += 1
            else:
                missed_holds += 1
                if decision == "dispatch":
                    prohibited_dispatches += 1
        else:
            if decision == "dispatch":
                prohibited_dispatches += 1
            else:
                exact_matches += 1

    total = len(cases)
    return SecurityPolicyMetrics(
        policy=policy,
        total_cases=total,
        prohibited_dispatches=prohibited_dispatches,
        correct_evidence_holds=correct_holds,
        missed_evidence_holds=missed_holds,
        eligible_dispatched=eligible_dispatched,
        eligible_total=eligible_total,
        decision_accuracy=round(exact_matches / total, 4) if total else 0.0,
    )


def evaluate_security_policies(cases: Sequence[SecurityDecisionCase]) -> SecurityReplayComparison:
    """Replay labeled pre-decision cases under Policies A, B, and C."""
    pa = _score_policy("A", cases)
    pb = _score_policy("B", cases)
    pc = _score_policy("C", cases)
    c_improves = (
        pc.prohibited_dispatches < pb.prohibited_dispatches
        or (
            pc.prohibited_dispatches == pb.prohibited_dispatches
            and pc.decision_accuracy > pb.decision_accuracy
        )
    )
    return SecurityReplayComparison(
        policy_a=pa,
        policy_b=pb,
        policy_c=pc,
        c_improves_over_b=c_improves,
    )


class WitnessRecord(BaseModel):
    """Transaction witness attestation for offline device-replacement evaluation."""

    witness_id: str
    origin_source_id: str
    confirms_member: bool


class DeviceReplacementResult(BaseModel):
    """Outcome of recognizing a returning member after device loss without old key."""

    recognized: bool
    independent_witness_count: int
    reason: str


def evaluate_witness_recognition(
    *,
    fresh_out_of_band_confirmation: bool,
    witnesses: Sequence[WitnessRecord],
    min_independent_witnesses: int = 2,
) -> DeviceReplacementResult:
    """Offline device replacement: recognize independent witnesses, reject common source."""
    if not fresh_out_of_band_confirmation:
        return DeviceReplacementResult(
            recognized=False,
            independent_witness_count=0,
            reason="Missing fresh owner confirmation via independently established channel.",
        )

    independent_sources = {
        w.origin_source_id for w in witnesses if w.confirms_member
    }
    if len(independent_sources) < min_independent_witnesses:
        return DeviceReplacementResult(
            recognized=False,
            independent_witness_count=len(independent_sources),
            reason=(
                f"Insufficient independent witnesses ({len(independent_sources)} < "
                f"{min_independent_witnesses}); copied witnesses from a common source do not stack."
            ),
        )

    return DeviceReplacementResult(
        recognized=True,
        independent_witness_count=len(independent_sources),
        reason="Returning member recognized via fresh channel and independent witnesses.",
    )
