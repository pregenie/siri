"""Protocol 001 autonomous problem queue, marginal-benefit allocator & decision ledger."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from siri.feasibility import Review, assess
from siri.provenance import sha256_bytes
from siri.research.schema import (
    AllocationPlan,
    AllocatorComparisonReport,
    CheckpointVerdict,
    ProblemProposal,
    ProcessingLevel,
    ResearchDecisionRecord,
    ResourceAllocationCeiling,
    ResourcePoolKind,
    ResourcePoolLedger,
)
from siri.storage.database import create_session_factory
from siri.storage.models import ResearchDecisionRow

_TIER_RANK = {
    "1_restore_requirement": 0,
    "2_enable_decision": 1,
    "3_marginal_benefit": 2,
    "4_probe_blind_spot": 3,
}


def _screen(p: ProblemProposal, review: Review | None) -> ProblemProposal:
    """Unmeasured proposals can earn a diagnostic, never a commitment to change weights."""
    if review and review.action in {"suspend", "close_route"}:
        return p.model_copy(update={"awaiting_external_observation": True})
    if p.intervention_type == "diagnostic_probe":
        return p
    if review is None and p.intervention_type != "weights":
        # Preserve owner budgets for existing instrumentation and incident investigations.
        return p.model_copy(
            update={
                "intervention_type": "diagnostic_probe",
                "current_level": min(p.current_level, 1),
                "objective": f"Measure current failures and isolate the cause. {p.objective}",
            }
        )
    if review and review.action == "pilot":
        if review.maximum_gain is not None:
            cap = review.maximum_gain
            return p.model_copy(
                update={
                    "abs_gain_if_transfers": min(cap, p.abs_gain_if_transfers),
                    "gain_uncertainty_low": min(cap, p.gain_uncertainty_low),
                    "gain_uncertainty_high": min(cap, p.gain_uncertainty_high),
                }
            )
        return p
    reason = review.reason if review else "Measure a baseline and isolate the cause."
    # Replication competes for diagnostic capacity on the size of the observed gain.
    replication_gain = (
        review.demonstrated_gain
        if review and review.action == "verify_alternative" and review.demonstrated_gain
        else 0.0
    )
    return p.model_copy(
        update={
            "intervention_type": "diagnostic_probe",
            "current_level": 1,
            "estimated_next_increment_hours": min(0.1, p.estimated_next_increment_hours),
            "objective": f"Diagnostic only. {reason} No training or deployment.",
            "abs_gain_if_transfers": replication_gain,
            "gain_uncertainty_low": 0.0,
            "gain_uncertainty_high": replication_gain,
        }
    )


def rank_problem_queue(proposals: Sequence[ProblemProposal]) -> list[ProblemProposal]:
    """Rank autonomous research proposals strictly by Protocol 001 Section 1 priority order."""

    def _sort_key(p: ProblemProposal) -> tuple[int, int, float, float, int, str]:
        tier = _TIER_RANK[p.priority_tier]
        # Waiting proposals yield idle capacity until unblocked
        waiting_penalty = 1 if p.awaiting_external_observation else 0
        if p.priority_tier == "4_probe_blind_spot":
            # Protocol 001: least-observed blind spot first (ascending coverage),
            # breaking ties by higher expected return per scarce hour.
            return (
                tier,
                waiting_penalty,
                float(p.historical_coverage_count),
                -p.expected_return_per_hour,
                -p.downstream_cycles_affected,
                p.problem_id,
            )
        if p.priority_tier == "2_enable_decision":
            # Smallest missing diagnostic that unblocks the most downstream decisions
            score = -float(len(p.blocked_decisions)) / max(0.01, p.estimated_next_increment_hours)
            return (
                tier,
                waiting_penalty,
                score,
                -p.expected_return_per_hour,
                -p.downstream_cycles_affected,
                p.problem_id,
            )
        return (
            tier,
            waiting_penalty,
            -p.expected_return_per_hour,
            float(p.historical_coverage_count),
            -p.downstream_cycles_affected,
            p.problem_id,
        )

    return sorted(proposals, key=_sort_key)


def detect_uncertainty_ranking_reversal(
    ranked_same_pool: Sequence[ProblemProposal],
) -> tuple[bool, str | None]:
    """Check if plausible uncertainty ranges reverse the top-2 Tier-3 marginal-benefit ranking."""
    tier3 = [
        p
        for p in ranked_same_pool
        if p.priority_tier == "3_marginal_benefit" and not p.awaiting_external_observation
    ]
    if len(tier3) < 2:
        return False, None
    first, second = tier3[0], tier3[1]
    if second.optimistic_return_per_hour > first.pessimistic_return_per_hour and (
        first.gain_uncertainty_high > first.gain_uncertainty_low
        or second.gain_uncertainty_high > second.gain_uncertainty_low
    ):
        cheaper = (
            first
            if first.estimated_next_increment_hours <= second.estimated_next_increment_hours
            else second
        )
        return (
            True,
            f"Plausible uncertainty ranges reverse ranking between '{first.problem_id}' "
            f"([{first.pessimistic_return_per_hour}, {first.optimistic_return_per_hour}]/hr) and "
            f"'{second.problem_id}' ([{second.pessimistic_return_per_hour}, "
            f"{second.optimistic_return_per_hour}]/hr); fund cheapest diagnostic on "
            f"'{cheaper.problem_id}' ({cheaper.estimated_next_increment_hours}h) first.",
        )
    return False, None


def _clamp_level(level: int) -> ProcessingLevel:
    if level <= 0:
        return 0
    if level == 1:
        return 1
    if level == 2:
        return 2
    if level == 3:
        return 3
    return 4


def evaluate_halfway_checkpoint(
    *,
    authorized_hours: float,
    spent_hours: float,
    observed_gain: float,
    min_useful_gain: float,
    decisive_negative: bool = False,
    problem_solved: bool = False,
    awaiting_observation: bool = False,
    current_level: ProcessingLevel = 2,
) -> tuple[CheckpointVerdict, ProcessingLevel, float, str]:
    """Deliberate Protocol 001 Section 3 stopping/scaling rule returning unused hours cleanly."""
    unused = round(max(0.0, authorized_hours - spent_hours), 4)
    if problem_solved:
        return (
            "stop_solved",
            current_level,
            unused,
            f"Problem solved at {spent_hours}h; returning {unused}h unused capacity.",
        )
    if decisive_negative:
        return (
            "stop_negative",
            current_level,
            unused,
            f"Decisive negative signal at {spent_hours}h; stopping early and returning {unused}h.",
        )
    if awaiting_observation:
        return (
            "park_waiting",
            current_level,
            unused,
            f"Parked awaiting delayed observation; releasing {unused}h idle capacity.",
        )
    if spent_hours >= authorized_hours:
        return (
            "stop_cap",
            current_level,
            0.0,
            f"Authorized cap ({authorized_hours}h) exhausted; fresh decision required to extend.",
        )
    if observed_gain < min_useful_gain * 0.25 and spent_hours >= authorized_hours * 0.5:
        return (
            "stop_diminishing",
            current_level,
            unused,
            f"Halfway gain ({observed_gain:+.4f}) below diminishing-return floor; "
            f"returning {unused}h.",
        )
    if observed_gain >= min_useful_gain and current_level < 4:
        next_level = _clamp_level(current_level + 1)
        return (
            "scale",
            next_level,
            0.0,
            f"Observed gain ({observed_gain:+.4f}) justifies escalating Level "
            f"{current_level} -> {next_level}.",
        )
    return (
        "continue",
        current_level,
        0.0,
        f"Continuing within {authorized_hours}h cap ({unused}h remaining).",
    )


class ResearchAllocatorController:
    """Protocol 001 autonomous research allocator with SQLite/PostgreSQL decision persistence."""

    def __init__(
        self,
        database_url: str,
        *,
        policy_version: str = "protocol-001-v0.5",
    ) -> None:
        self.database_url = database_url
        self.policy_version = policy_version
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)

    def allocate_checkpoint(
        self,
        *,
        proposals: Sequence[ProblemProposal],
        ledgers: Sequence[ResourcePoolLedger],
        verifier_id: str = "independent-network-verifier",
        persist: bool = True,
    ) -> AllocationPlan:
        """Allocate across separate CPU/accelerator ledgers while reserving verification hours."""
        if len({p.problem_id for p in proposals}) != len(proposals):
            raise ValueError("Duplicate research problem")
        reviews = {p.problem_id: assess(p.study) for p in proposals if p.study}
        needs_evidence = {
            p.problem_id
            for p in proposals
            if p.intervention_type != "diagnostic_probe" and not p.study
        }
        screened = [_screen(p, reviews.get(p.problem_id)) for p in proposals]
        keys: dict[str, str] = {}
        for prop in screened:
            review = reviews.get(prop.problem_id)
            if review or prop.problem_id in needs_evidence:
                fingerprint = review.evidence_sha256 if review else "missing"
                keys[prop.problem_id] = "review-" + sha256_bytes(
                    f"{prop.problem_id}/{prop.intervention_type}/{fingerprint}".encode()
                )
            else:
                keys[prop.problem_id] = f"rdec-{uuid.uuid4().hex[:10]}"
        # Suppress repeat attempts before ranking. A settled priority job should
        # not indefinitely starve unrelated work in the same pool.
        previous: set[str] = set()
        if persist and keys:
            with self._session_factory() as session:
                previous = set(
                    session.scalars(
                        select(ResearchDecisionRow.decision_id).where(
                            ResearchDecisionRow.decision_id.in_(list(keys.values()))
                        )
                    )
                )
        ranked = rank_problem_queue([p for p in screened if keys[p.problem_id] not in previous])
        remaining_by_pool: dict[ResourcePoolKind, float] = {
            lg.pool_kind: lg.allocatable_experiment_hours for lg in ledgers
        }
        ver_frac_by_pool: dict[ResourcePoolKind, float] = {
            lg.pool_kind: lg.verification_reserve_fraction for lg in ledgers
        }

        selected: list[ResearchDecisionRecord] = []
        deferred = [p.problem_id for p in screened if keys[p.problem_id] in previous]
        pools_used: list[ResourcePoolKind] = []
        reversal_triggered = False
        reversal_note: str | None = None

        # Check ranking reversals per scarce resource pool before committing large Tier-3 bets
        for pool_kind in ("cpu_hours", "accelerator_hours"):
            same_pool = [p for p in ranked if p.scarce_pool == pool_kind]
            rev, note = detect_uncertainty_ranking_reversal(same_pool)
            if rev and not reversal_triggered:
                reversal_triggered = True
                reversal_note = note

        # If a broken requirement exists, pause proposals in the same pool that are lower tier
        has_broken_req_pools = {
            p.scarce_pool
            for p in ranked
            if p.priority_tier == "1_restore_requirement" and not p.awaiting_external_observation
        }

        for idx, prop in enumerate(ranked):
            review = reviews.get(prop.problem_id)
            key = keys[prop.problem_id]
            if prop.awaiting_external_observation:
                deferred.append(prop.problem_id)
                if review and persist and review.action in {"close_route", "suspend"}:
                    self._reserve(
                        ResearchDecisionRecord(
                            decision_id=key,
                            problem_id=prop.problem_id,
                            objective=prop.objective,
                            why_now=review.reason,
                            best_alternative_passed_over="idle_reserve",
                            evidence_and_uncertainty=review.mode,
                            priority_tier=prop.priority_tier,
                            intervention_type=prop.intervention_type,
                            processing_level=0,
                            resource_ceilings=ResourceAllocationCeiling(
                                resource_pool=prop.scarce_pool,
                                max_device_hours=0,
                                reserved_verification_hours=0,
                            ),
                            next_checkpoint=review.reopen_when,
                            stop_condition=review.reason,
                            verifier_id=verifier_id,
                            feasibility=review,
                            verdict="stop_limit"
                            if review.action == "close_route"
                            else "park_waiting",
                            outcome_summary="Deferred before allocation. No hours authorized.",
                            policy_version=self.policy_version,
                        )
                    )
                continue

            pool = prop.scarce_pool
            avail = remaining_by_pool.get(pool, 0.0)
            if pool in has_broken_req_pools and prop.priority_tier != "1_restore_requirement":
                deferred.append(prop.problem_id)
                continue

            if prop.estimated_next_increment_hours > avail:
                deferred.append(prop.problem_id)
                continue

            # Identify the best alternative passed over in the same resource pool
            alternatives = [
                other.problem_id
                for other in ranked[idx + 1 :]
                if other.scarce_pool == pool and not other.awaiting_external_observation
            ]
            passed_over = alternatives[0] if alternatives else "idle_reserve"

            # Escalation discipline: new proposals start at Level 0 or 1 unless prior evidence
            assigned_level: ProcessingLevel = prop.current_level
            if reversal_triggered and prop.priority_tier == "3_marginal_benefit":
                assigned_level = _clamp_level(min(1, prop.current_level))

            ver_reserve = round(
                prop.estimated_next_increment_hours * ver_frac_by_pool.get(pool, 0.25),
                4,
            )
            ceilings = ResourceAllocationCeiling(
                device_class=prop.device_class,
                resource_pool=pool,
                max_concurrent_workers=1 if assigned_level <= 1 else 2,
                max_memory_gb_per_worker=8.0 if pool == "cpu_hours" else 16.0,
                max_device_hours=prop.estimated_next_increment_hours,
                reserved_verification_hours=ver_reserve,
                max_elapsed_seconds=max(600.0, prop.estimated_next_increment_hours * 3600.0),
                checkpoint_interval_seconds=max(
                    300.0, prop.estimated_next_increment_hours * 1800.0
                ),
                max_stop_delay_ms=5000.0,
            )

            why_now = (
                f"Tier={prop.priority_tier}; expected_return={prop.expected_return_per_hour}/hr "
                f"({prop.expected_additional_verified_successes} verified successes over horizon) "
                f"on pool={pool}; downstream_cycles={prop.downstream_cycles_affected}."
            )
            if prop.broken_requirement_detail:
                why_now = f"Broken requirement takes precedence: {prop.broken_requirement_detail}"

            evidence_note = (
                f"eligible_cases={prop.eligible_cases}, P(transfer)={prop.prob_transfer:.2f}, "
                f"abs_gain={prop.abs_gain_if_transfers:.3f} "
                f"(uncertainty=[{prop.gain_uncertainty_low:.3f}, {prop.gain_uncertainty_high:.3f}])"
            )

            decision = ResearchDecisionRecord(
                decision_id=key,
                feasibility=review,
                problem_id=prop.problem_id,
                objective=prop.objective,
                why_now=why_now,
                best_alternative_passed_over=passed_over,
                evidence_and_uncertainty=evidence_note,
                priority_tier=prop.priority_tier,
                intervention_type=prop.intervention_type,
                processing_level=assigned_level,
                resource_ceilings=ceilings,
                next_checkpoint=f"Halfway at {prop.estimated_next_increment_hours * 0.5:.2f}h",
                stop_condition=(
                    "Stop early and return unused hours on decisive negative signal, solved "
                    "problem, exhausted cap, or diminishing return."
                ),
                verifier_id=verifier_id,
                forecast_gain=prop.abs_gain_if_transfers,
                verdict="continue",
                outcome_summary="Allocated under Protocol 001 checkpoint.",
                policy_version=self.policy_version,
                mission_impact=prop.mission_impact,
            )
            if persist and not self._reserve(decision):
                deferred.append(prop.problem_id)
                continue
            selected.append(decision)
            remaining_by_pool[pool] = round(avail - prop.estimated_next_increment_hours, 4)
            if pool not in pools_used:
                pools_used.append(pool)

        return AllocationPlan(
            policy_version=self.policy_version,
            feasibility=reviews,
            selected_decisions=selected,
            concurrent_pools_used=pools_used,
            ranking_reversal_diagnostic_triggered=reversal_triggered,
            ranking_reversal_note=reversal_note,
            deferred_problem_ids=deferred,
            next_reallocation_trigger=(
                "Reallocate at halfway checkpoint, material resource change, or new Tier-1 failure."
            ),
        )

    def _reserve(self, record: ResearchDecisionRecord) -> bool:
        try:
            self.record_decision(record, create_only=True)
        except IntegrityError:
            with self._session_factory() as session:
                if session.get(ResearchDecisionRow, record.decision_id) is None:
                    raise
            return False
        return True

    def record_decision(
        self, record: ResearchDecisionRecord, *, create_only: bool = False
    ) -> ResearchDecisionRecord:
        """Persist or update a ResearchDecisionRecord in SQLite/PostgreSQL."""
        with self._session_factory() as session:
            existing = None if create_only else session.get(ResearchDecisionRow, record.decision_id)
            total_spend = round(
                record.actual_spend_hours + record.failed_and_verification_spend_hours,
                4,
            )
            if existing is None:
                row = ResearchDecisionRow(
                    decision_id=record.decision_id,
                    problem_id=record.problem_id,
                    parent_experiment_id=record.parent_experiment_id,
                    policy_version=record.policy_version,
                    priority_tier=record.priority_tier,
                    intervention_type=record.intervention_type,
                    processing_level=int(record.processing_level),
                    verdict=record.verdict,
                    forecast_gain=record.forecast_gain,
                    measured_gain=record.measured_gain,
                    actual_spend_units=total_spend,
                    payload_json=record.model_dump(),
                )
                session.add(row)
            else:
                existing.verdict = record.verdict
                existing.processing_level = int(record.processing_level)
                existing.measured_gain = record.measured_gain
                existing.actual_spend_units = total_spend
                existing.payload_json = record.model_dump()
            session.commit()
        return record

    def list_decisions(self, *, limit: int = 50) -> list[ResearchDecisionRecord]:
        with self._session_factory() as session:
            rows = (
                session.execute(
                    select(ResearchDecisionRow)
                    .order_by(ResearchDecisionRow.created_at.desc())
                    .limit(limit)
                )
                .scalars()
                .all()
            )
            return [ResearchDecisionRecord.model_validate(r.payload_json) for r in rows]


def compare_allocator_vs_equal_split(
    *,
    proposals: Sequence[ProblemProposal],
    total_budget_hours: float,
    horizon_label: str = "30-day_frozen_horizon",
    is_simulation: bool = True,
) -> AllocatorComparisonReport:
    """Protocol 001 Section 5 supporting test: Protocol 001 allocator vs naive equal-split."""
    screened = [_screen(p, assess(p.study) if p.study else None) for p in proposals]
    eligible = [p for p in screened if not p.awaiting_external_observation]
    if not eligible:
        raise ValueError("Cannot compare allocators on an empty eligible proposal queue.")

    # Policy A: Protocol 001 marginal-return ranking within budget
    ranked = rank_problem_queue(eligible)
    rem_p1 = total_budget_hours
    p1_successes = 0.0
    p1_ids: list[str] = []
    for prop in ranked:
        if prop.estimated_next_increment_hours <= rem_p1:
            rem_p1 -= prop.estimated_next_increment_hours
            p1_successes += prop.expected_additional_verified_successes
            p1_ids.append(prop.problem_id)

    # Policy B: Equal-split baseline across model (weights) vs programming interventions
    half_budget = total_budget_hours / 2.0
    model_props = [p for p in eligible if p.intervention_type == "weights"]
    prog_props = [p for p in eligible if p.intervention_type != "weights"]

    def _fill_bucket(bucket: list[ProblemProposal], cap: float) -> tuple[float, list[str]]:
        if not bucket:
            return 0.0, []
        rem = cap
        total = 0.0
        chosen: list[str] = []
        for prop in bucket:
            if prop.estimated_next_increment_hours <= rem:
                rem -= prop.estimated_next_increment_hours
                total += prop.expected_additional_verified_successes
                chosen.append(prop.problem_id)
            elif rem > 0.0:
                # Fractional pilot credit under equal-split only if partial run yields linear share
                frac = rem / prop.estimated_next_increment_hours
                total += prop.expected_additional_verified_successes * frac
                chosen.append(f"{prop.problem_id}(partial:{frac:.2f})")
                rem = 0.0
                break
        return total, chosen

    m_tot, m_ids = _fill_bucket(model_props, half_budget)
    c_tot, c_ids = _fill_bucket(prog_props, half_budget)
    eq_successes = round(m_tot + c_tot, 4)
    p1_successes = round(p1_successes, 4)
    net_gain = round(p1_successes - eq_successes, 4)
    outperforms = net_gain > 0.0

    sim_tag = (
        " [SIMULATION — schedule prospective matched trial before adoption]"
        if is_simulation
        else ""
    )
    note = (
        f"Protocol 001 allocator ({p1_successes:.2f} expected verified successes) "
        f"{'outperformed' if outperforms else 'did not outperform'} equal-split baseline "
        f"({eq_successes:.2f}) by {net_gain:+.2f} on {horizon_label}{sim_tag}."
    )
    return AllocatorComparisonReport(
        horizon_label=horizon_label,
        is_simulation=is_simulation,
        total_budget_hours=total_budget_hours,
        protocol_001_expected_verified_successes=p1_successes,
        equal_split_expected_verified_successes=eq_successes,
        net_verified_success_gain=net_gain,
        protocol_001_selected_ids=p1_ids,
        equal_split_selected_ids=m_ids + c_ids,
        protocol_001_outperforms_baseline=outperforms,
        verdict_note=note,
    )
