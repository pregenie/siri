"""Autonomous Background Research Loop (Protocol 001 + PoolScheduler + ReleaseController).

Runs safely during idle pool capacity with zero manual CLI triggers:
- Checks PoolScheduler active user workloads first (never steals capacity from active jobs).
- Deducts owner reserves, live serving commitments & pre-reserved verification share.
- Allocates Level 0->4 experiments via ResearchAllocatorController and enforces deliberate
  halfway stopping (returning unused hours cleanly on decisive negatives or solved problems).
- Evaluates post-release stratified network impact and triggers automatic local rollback on
  ReleaseController if any subgroup regresses or live 1-minute SLA drops below threshold.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Sequence
from typing import Any

from pydantic import BaseModel, Field

from siri.pool.state_machine import PoolScheduler
from siri.release.state_machine import ReleaseController
from siri.research.allocator import (
    ResearchAllocatorController,
    evaluate_halfway_checkpoint,
)
from siri.research.network_impact import compute_stratified_network_impact
from siri.research.schema import (
    ProblemProposal,
    ResearchDecisionRecord,
    ResourcePoolLedger,
    StratifiedNetworkImpact,
    SubgroupOutcome,
)


class ResearchTickOutcome(BaseModel):
    """Auditable telemetry from one autonomous background research tick."""

    tick_number: int
    skipped_busy_pool: bool = False
    active_user_jobs: int = 0
    decisions_allocated: int = 0
    decisions_completed_or_stopped: int = 0
    unused_hours_returned: float = 0.0
    rollback_triggered: bool = False
    rollback_reason: str | None = None
    decision_ids: list[str] = Field(default_factory=list)
    summary: str = ""


class AutonomousResearchDaemon:
    """Protocol 001 idle-capacity autonomous research controller with post-release rollback."""

    def __init__(
        self,
        *,
        database_url: str,
        pool_scheduler: PoolScheduler | None = None,
        release_controller: ReleaseController | None = None,
        proposal_provider: Callable[[], Sequence[ProblemProposal]] | None = None,
        ledger_provider: Callable[[], Sequence[ResourcePoolLedger]] | None = None,
        subgroup_monitor: Callable[[], Sequence[SubgroupOutcome]] | None = None,
        experiment_runner: Callable[[ResearchDecisionRecord], tuple[float, float, bool]]
        | None = None,
        poll_interval_s: float = 30.0,
    ) -> None:
        self.database_url = database_url
        self.pool_scheduler = pool_scheduler or PoolScheduler(database_url=database_url)
        self.release_controller = release_controller or ReleaseController(database_url=database_url)
        self.allocator = ResearchAllocatorController(database_url=database_url)
        self._proposal_provider = proposal_provider
        self._ledger_provider = ledger_provider
        self._subgroup_monitor = subgroup_monitor
        self._experiment_runner = experiment_runner
        self.poll_interval_s = poll_interval_s
        self.tick_count = 0
        self.last_outcome: ResearchTickOutcome | None = None
        self.last_network_impact: StratifiedNetworkImpact | None = None
        self._task: asyncio.Task[None] | None = None

    def _active_pool_jobs(self) -> int:
        jobs = self.pool_scheduler.list_jobs()
        return sum(
            1
            for j in jobs
            if j.state not in {"Completed", "Failed", "Cancelled", "Retired"}
        )

    def _default_proposals(self) -> list[ProblemProposal]:
        return [
            ProblemProposal(
                problem_id="auto-provenance-probe",
                title="Autonomous Level-1 provenance & blind-spot probe",
                objective="Verify origin independence and detect regressions during idle capacity.",
                pillars=["Truth", "Evaluation"],
                priority_tier="4_probe_blind_spot",
                intervention_type="diagnostic_probe",
                current_level=1,
                scarce_pool="cpu_hours",
                device_class="laptop",
                eligible_cases=1000,
                prob_transfer=0.6,
                abs_gain_if_transfers=0.05,
                estimated_next_increment_hours=1.0,
                historical_coverage_count=0,
            )
        ]

    def _default_ledgers(self) -> list[ResourcePoolLedger]:
        return [
            ResourcePoolLedger(
                pool_kind="cpu_hours",
                total_device_hours=8.0,
                owner_reserve_hours=2.0,
                live_serving_and_fallback_hours=2.0,
                verification_reserve_fraction=0.25,
            ),
            ResourcePoolLedger(
                pool_kind="accelerator_hours",
                total_device_hours=8.0,
                owner_reserve_hours=2.0,
                live_serving_and_fallback_hours=2.0,
                verification_reserve_fraction=0.25,
            ),
        ]

    def run_tick(self) -> ResearchTickOutcome:
        """Run one Protocol 001 tick: post-release monitor -> idle check -> allocate -> stop."""
        self.tick_count += 1
        rollback_triggered = False
        rollback_reason: str | None = None

        # 1. Post-release stratified network impact check (runs even if pool is busy!)
        if self._subgroup_monitor is not None:
            subgroups = list(self._subgroup_monitor())
            if subgroups:
                base = self.release_controller.get_accepted_baseline()
                cand_ver = base.current_version if base is not None else "active-candidate"
                prev_ver = (
                    base.previous_version
                    if (base is not None and base.previous_version)
                    else "prior-baseline"
                )
                impact = compute_stratified_network_impact(
                    candidate_version=cand_ver,
                    baseline_version=prev_ver,
                    subgroups=subgroups,
                    controller=self.release_controller,
                )
                self.last_network_impact = impact
                rollback_triggered = impact.rollback_triggered
                rollback_reason = impact.rollback_reason

        # 2. Never steal capacity when active user pool jobs are running
        active_jobs = self._active_pool_jobs()
        if active_jobs > 0:
            outcome = ResearchTickOutcome(
                tick_number=self.tick_count,
                skipped_busy_pool=True,
                active_user_jobs=active_jobs,
                rollback_triggered=rollback_triggered,
                rollback_reason=rollback_reason,
                summary=(
                    f"Deferred autonomous research on tick {self.tick_count}: "
                    f"{active_jobs} active user pool job(s) hold priority."
                ),
            )
            self.last_outcome = outcome
            return outcome

        # 3. Allocate from idle capacity after deducting reserves & verification share
        proposals = (
            list(self._proposal_provider())
            if self._proposal_provider is not None
            else self._default_proposals()
        )
        ledgers = (
            list(self._ledger_provider())
            if self._ledger_provider is not None
            else self._default_ledgers()
        )
        plan = self.allocator.allocate_checkpoint(
            proposals=proposals,
            ledgers=ledgers,
            persist=True,
        )

        total_returned = 0.0
        settled = 0
        for dec in plan.selected_decisions:
            if self._experiment_runner is not None:
                spent_h, observed_gain, decisive_neg = self._experiment_runner(dec)
            else:
                # Default lightweight Level-1 halfway check
                spent_h = round(dec.resource_ceilings.max_device_hours * 0.5, 4)
                observed_gain = dec.forecast_gain or 0.04
                decisive_neg = False

            verdict, next_lvl, returned_h, note = evaluate_halfway_checkpoint(
                authorized_hours=dec.resource_ceilings.max_device_hours,
                spent_hours=spent_h,
                observed_gain=observed_gain,
                min_useful_gain=0.03,
                decisive_negative=decisive_neg,
                current_level=dec.processing_level,
            )
            updated = dec.model_copy(
                update={
                    "processing_level": next_lvl,
                    "actual_spend_hours": spent_h,
                    "returned_unused_hours": returned_h,
                    "measured_gain": observed_gain,
                    "verdict": verdict,
                    "outcome_summary": note,
                }
            )
            self.allocator.record_decision(updated)
            total_returned = round(total_returned + returned_h, 4)
            settled += 1

        outcome = ResearchTickOutcome(
            tick_number=self.tick_count,
            skipped_busy_pool=False,
            active_user_jobs=0,
            decisions_allocated=len(plan.selected_decisions),
            decisions_completed_or_stopped=settled,
            unused_hours_returned=total_returned,
            rollback_triggered=rollback_triggered,
            rollback_reason=rollback_reason,
            decision_ids=[d.decision_id for d in plan.selected_decisions],
            summary=(
                f"Tick {self.tick_count}: allocated={len(plan.selected_decisions)}, "
                f"returned_unused={total_returned:.2f}h, rollback={rollback_triggered}."
            ),
        )
        self.last_outcome = outcome
        return outcome

    def status_dict(self) -> dict[str, Any]:
        return {
            "running": self._task is not None and not self._task.done(),
            "tick_count": self.tick_count,
            "poll_interval_s": self.poll_interval_s,
            "last_outcome": self.last_outcome.model_dump() if self.last_outcome else None,
            "last_network_impact": (
                self.last_network_impact.model_dump() if self.last_network_impact else None
            ),
            "recent_decision_count": len(self.allocator.list_decisions(limit=100)),
        }

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return

        async def _loop() -> None:
            while True:
                with contextlib.suppress(Exception):
                    self.run_tick()
                await asyncio.sleep(self.poll_interval_s)

        self._task = asyncio.create_task(_loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
