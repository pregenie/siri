"""Autonomous Background Research Loop (Protocol 001 + PoolScheduler + ReleaseController).

Runs safely during idle pool capacity with strict real-evidence gating:
- Never fabricates device hours or measured gain on an empty pool or without a live runner.
- Inspects real enrolled active/available devices from PoolScheduler before allocating work.
- Separates proposed -> running -> measured -> reproduced states, requires an experiment_id,
  input_sha256, worker_receipt_id, measured spend, baseline, candidate, and per-case outcomes
  before scaling, and deduplicates replayed worker receipts so each receipt counts once.
- Checks PoolScheduler active user workloads first (never steals capacity from active jobs).
- Evaluates post-release stratified network impact and triggers automatic local rollback on
  ReleaseController if any subgroup regresses or live 1-minute SLA drops below threshold.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from siri.eval import challenges
from siri.feasibility import Study
from siri.observations.streams import canonical_digest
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
from siri.self_improve.lessons import SPECIALISTS
from siri.storage.repository import SiriRepository

ExperimentLifecycleStage = Literal["proposed", "running", "measured", "reproduced"]


class ExperimentEvidenceReceipt(BaseModel):
    """Verifiable evidence receipt required before increasing an experiment's allocation."""

    experiment_id: str
    decision_id: str
    input_sha256: str
    output_sha256: str | None = None
    worker_receipt_id: str
    spent_hours: float = Field(ge=0.0)
    baseline_version: str
    candidate_version: str
    baseline_accuracy: float = Field(ge=0.0, le=1.0)
    candidate_accuracy: float = Field(ge=0.0, le=1.0)
    per_case_outcomes: list[dict[str, Any]] = Field(default_factory=list)
    independently_reproduced: bool = False
    reproducer_id: str | None = None
    decisive_negative: bool = False

    @property
    def measured_gain(self) -> float:
        return round(self.candidate_accuracy - self.baseline_accuracy, 4)


def evidence_input(decision: ResearchDecisionRecord, baseline: str, candidate: str) -> str:
    seed = int(canonical_digest(decision.decision_id)[:7], 16)
    return canonical_digest(
        dict(
            decision=decision.decision_id,
            baseline=baseline,
            candidate=candidate,
            cases=[challenges.case_digest(stage, seed) for stage in challenges.QUALIFICATION],
        )
    )


def evidence_result(
    decision: ResearchDecisionRecord, rows: list[dict[str, Any]]
) -> tuple[float, float, bool]:
    """Recompute evidence metrics on receipt. One worker cannot attest to reproduction."""
    pairs = [challenges.MatchedPair.model_validate(row) for row in rows]
    trial_seed = int(canonical_digest(decision.decision_id)[:7], 16)
    failed = challenges.failures(pairs, trial_seed)

    def accuracy(arms: list[challenges.Panel]) -> float:
        correct = sum(s.correct for p in arms for s in p.scores().values())
        return correct / (len(arms) * len(challenges.TOPICS) * 3 * len(challenges.ORDERS))

    return (
        accuracy([p.control for p in pairs]),
        accuracy([p.candidate for p in pairs]),
        bool(failed),
    )


class ResearchTickOutcome(BaseModel):
    """Auditable telemetry from one autonomous background research tick."""

    tick_number: int
    skipped_busy_pool: bool = False
    pending_no_capacity: bool = False
    pending_no_runner: bool = False
    active_user_jobs: int = 0
    enrolled_available_devices: int = 0
    decisions_allocated: int = 0
    decisions_completed_or_stopped: int = 0
    unused_hours_returned: float = 0.0
    rollback_triggered: bool = False
    rollback_reason: str | None = None
    decision_ids: list[str] = Field(default_factory=list)
    stage_counts: dict[str, int] = Field(default_factory=dict)
    summary: str = ""


class AutonomousResearchDaemon:
    """Protocol 001 idle-capacity autonomous research controller with strict evidence gating."""

    def __init__(
        self,
        *,
        database_url: str,
        pool_scheduler: PoolScheduler | None = None,
        release_controller: ReleaseController | None = None,
        proposal_provider: Callable[[], Sequence[ProblemProposal]] | None = None,
        ledger_provider: Callable[[], Sequence[ResourcePoolLedger]] | None = None,
        subgroup_monitor: Callable[[], Sequence[SubgroupOutcome]] | None = None,
        experiment_runner: Callable[
            [ResearchDecisionRecord],
            ExperimentEvidenceReceipt | tuple[float, float, bool] | None,
        ]
        | None = None,
        poll_interval_s: float = 30.0,
    ) -> None:
        self.database_url = database_url
        self.pool_scheduler = pool_scheduler or PoolScheduler(database_url=database_url)
        self.release_controller = release_controller or ReleaseController(database_url=database_url)
        self.allocator = ResearchAllocatorController(database_url=database_url)
        self._repository = SiriRepository(database_url)
        self._matured: tuple[str, int] | None = None
        self._proposal_provider = proposal_provider
        self._ledger_provider = ledger_provider
        self._subgroup_monitor = subgroup_monitor
        self._experiment_runner = experiment_runner
        self.poll_interval_s = poll_interval_s
        self.tick_count = 0
        self.last_outcome: ResearchTickOutcome | None = None
        self.last_network_impact: StratifiedNetworkImpact | None = None
        self._seen_receipt_ids: set[str] = set()
        self._experiment_stages: dict[str, ExperimentLifecycleStage] = {}
        self._task: asyncio.Task[None] | None = None

    def _active_pool_jobs(self) -> int:
        jobs = self.pool_scheduler.list_jobs()
        return sum(
            1 for j in jobs if j.state not in {"Completed", "Failed", "Cancelled", "Retired"}
        )

    def _live_available_devices_and_ledgers(self) -> tuple[int, list[ResourcePoolLedger]]:
        """Derive real spare capacity strictly from enrolled active/available devices."""
        devices = self.pool_scheduler.list_devices()
        active_avail = [
            d
            for d in devices
            if d.status == "enrolled" and d.available and d.offered_memory_gb > 0.0
        ]
        if not active_avail:
            return 0, []

        cpu_hours = 0.0
        accel_hours = 0.0
        for dev in active_avail:
            # 4-hour daily spare horizon per available enrolled slot (after reserves -> 1.5h)
            slots = float(max(1, dev.max_concurrent_units)) * 4.0
            has_accel = (
                dev.policy.accelerator_kind != "none" or dev.hardware_class == "gpu_workstation"
            )
            if has_accel:
                accel_hours += slots
            else:
                cpu_hours += slots

        ledgers: list[ResourcePoolLedger] = []
        if cpu_hours > 0.0:
            ledgers.append(
                ResourcePoolLedger(
                    pool_kind="cpu_hours",
                    total_device_hours=cpu_hours,
                    owner_reserve_hours=round(cpu_hours * 0.25, 4),
                    live_serving_and_fallback_hours=round(cpu_hours * 0.25, 4),
                    verification_reserve_fraction=0.25,
                )
            )
        if accel_hours > 0.0:
            ledgers.append(
                ResourcePoolLedger(
                    pool_kind="accelerator_hours",
                    total_device_hours=accel_hours,
                    owner_reserve_hours=round(accel_hours * 0.25, 4),
                    live_serving_and_fallback_hours=round(accel_hours * 0.25, 4),
                    verification_reserve_fraction=0.25,
                )
            )
        return len(active_avail), ledgers

    def _discovered_problems(self) -> list[ProblemProposal]:
        # Send only categories and counts to workers, never prompts or participant records.
        problems = []
        seen = set()
        done = {
            d.problem_id
            for d in self.allocator.list_decisions(limit=256)
            if d.measured_gain is not None or d.verdict == "stop_cap"
        }
        for record in self._repository.list_proposals(limit=50):
            if not record.leakage_passed or record.parent_model_id in seen:
                continue
            diagnosis = record.payload_json.get("diagnosis", {})
            if "challenge_failures" not in diagnosis:
                continue
            seen.add(record.parent_model_id)
            topics = sorted(set(diagnosis["challenge_failures"]) & SPECIALISTS.keys())
            key = f"evidence-{record.cycle_id}"
            if topics and key not in done:
                problems.append(
                    ProblemProposal(
                        problem_id=key,
                        title="Reproduce failures on fresh paired evidence",
                        objective="Compare evidence handling for "
                        + ", ".join(topics)
                        + ". Check false support, lost valid answers and missing evidence.",
                        pillars=["Truth", "Trust", "Evaluation"],
                        priority_tier="1_restore_requirement",
                        intervention_type="diagnostic_probe",
                        study=Study.model_validate(record.payload_json["evidence_study"])
                        if record.payload_json.get("evidence_study")
                        else None,
                        current_level=1,
                        eligible_cases=3 * len(topics),
                        broken_requirement_detail=f"{len(topics)} failing development families",
                        estimated_next_increment_hours=0.1,
                    )
                )
        if self._matured:
            identity, count = self._matured
            key = "outcome-" + identity
            if key not in done:
                problems.append(
                    ProblemProposal(
                        problem_id=key,
                        title="Investigate resolved high-loss forecasts",
                        objective="Check calibration and horizon on a new time period.",
                        pillars=["Evaluation", "Truth"],
                        priority_tier="1_restore_requirement",
                        intervention_type="diagnostic_probe",
                        current_level=1,
                        eligible_cases=count,
                        broken_requirement_detail=f"{count} high-loss verified outcomes",
                        estimated_next_increment_hours=0.1,
                    )
                )
        return problems

    def _default_proposals(self) -> list[ProblemProposal]:
        return self._discovered_problems() + [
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

    def record_experiment_receipt(
        self,
        decision: ResearchDecisionRecord,
        receipt: ExperimentEvidenceReceipt,
    ) -> tuple[bool, ResearchDecisionRecord]:
        """Record a verifiable experiment receipt once (idempotent on worker_receipt_id)."""
        if receipt.worker_receipt_id in self._seen_receipt_ids:
            return False, decision
        if receipt.decision_id != decision.decision_id:
            raise ValueError("Receipt does not match the allocated decision")
        if decision.resource_ceilings.max_device_hours <= 0:
            raise ValueError("A deferred decision cannot receive experiment results")
        if not receipt.per_case_outcomes:
            raise ValueError(
                "ExperimentEvidenceReceipt requires non-empty per_case_outcomes before scaling."
            )
        if decision.problem_id.startswith("evidence-"):
            baseline, candidate, negative = evidence_result(decision, receipt.per_case_outcomes)
            if (
                receipt.input_sha256
                != evidence_input(decision, receipt.baseline_version, receipt.candidate_version)
                or receipt.output_sha256 != canonical_digest(receipt.per_case_outcomes)
                or receipt.experiment_id != decision.problem_id
                or receipt.baseline_accuracy != baseline
                or receipt.candidate_accuracy != candidate
                or receipt.decisive_negative != negative
                or receipt.independently_reproduced
            ):
                raise ValueError("Unverified evidence receipt summary")
        self._seen_receipt_ids.add(receipt.worker_receipt_id)

        observed_gain = receipt.measured_gain
        verdict, next_lvl, returned_h, note = evaluate_halfway_checkpoint(
            authorized_hours=decision.resource_ceilings.max_device_hours,
            spent_hours=receipt.spent_hours,
            observed_gain=observed_gain,
            min_useful_gain=(
                decision.feasibility.checkpoint_gain or decision.feasibility.minimum_gain
            )
            if decision.feasibility
            else 0.03,
            decisive_negative=receipt.decisive_negative,
            current_level=decision.processing_level,
        )
        # Do not advance above Level 2 without independent reproduction
        if verdict == "scale" and next_lvl > 2 and not receipt.independently_reproduced:
            next_lvl = 2
            verdict = "continue"
            note = (
                f"Measured gain {observed_gain:+.4f} via {receipt.worker_receipt_id}; "
                "holding at Level 2 until independent reproduction receipt arrives."
            )

        stage: ExperimentLifecycleStage = (
            "reproduced" if receipt.independently_reproduced else "measured"
        )
        self._experiment_stages[receipt.experiment_id] = stage

        updated = decision.model_copy(
            update={
                "processing_level": next_lvl,
                "actual_spend_hours": receipt.spent_hours,
                "returned_unused_hours": returned_h,
                "measured_gain": observed_gain,
                "verdict": verdict,
                "outcome_summary": (
                    f"[{stage}] exp={receipt.experiment_id} receipt={receipt.worker_receipt_id} "
                    f"in_sha={receipt.input_sha256[:12]} {note}"
                ),
            }
        )
        self.allocator.record_decision(updated)
        return True, updated

    def _stage_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {"proposed": 0, "running": 0, "measured": 0, "reproduced": 0}
        for st in self._experiment_stages.values():
            counts[st] = counts.get(st, 0) + 1
        return counts

    def run_tick(self) -> ResearchTickOutcome:
        """Run one Protocol 001 tick: post-release monitor -> idle & real-device check -> run."""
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
                stage_counts=self._stage_counts(),
                summary=(
                    f"Deferred autonomous research on tick {self.tick_count}: "
                    f"{active_jobs} active user pool job(s) hold priority."
                ),
            )
            self.last_outcome = outcome
            return outcome

        # 3. Verify REAL available capacity (never fabricate device hours on an empty pool!)
        if self._ledger_provider is not None:
            ledgers = list(self._ledger_provider())
            avail_devices = len(ledgers)
        else:
            avail_devices, ledgers = self._live_available_devices_and_ledgers()

        total_researchable = sum(lg.allocatable_experiment_hours for lg in ledgers)
        if not ledgers or total_researchable <= 0.0:
            outcome = ResearchTickOutcome(
                tick_number=self.tick_count,
                pending_no_capacity=True,
                enrolled_available_devices=avail_devices,
                rollback_triggered=rollback_triggered,
                rollback_reason=rollback_reason,
                stage_counts=self._stage_counts(),
                summary=(
                    f"Research pending on tick {self.tick_count}: 0 available enrolled compute "
                    "devices (no spend or gain recorded)."
                ),
            )
            self.last_outcome = outcome
            return outcome

        # 4. Require a real experiment runner — NEVER substitute forecast values as measured gain!
        if self._experiment_runner is None:
            outcome = ResearchTickOutcome(
                tick_number=self.tick_count,
                pending_no_runner=True,
                enrolled_available_devices=avail_devices,
                rollback_triggered=rollback_triggered,
                rollback_reason=rollback_reason,
                stage_counts=self._stage_counts(),
                summary=(
                    f"Research pending on tick {self.tick_count}: no live experiment runner "
                    "attached (refusing to substitute forecast values as measured gain)."
                ),
            )
            self.last_outcome = outcome
            return outcome

        proposals = (
            list(self._proposal_provider())
            if self._proposal_provider is not None
            else self._default_proposals()
        )
        plan = self.allocator.allocate_checkpoint(
            proposals=proposals,
            ledgers=ledgers,
            persist=True,
        )

        total_returned = 0.0
        settled = 0
        for dec in plan.selected_decisions:
            self._experiment_stages[dec.decision_id] = "running"
            try:
                raw_res = self._experiment_runner(dec)
            except TimeoutError:
                self.allocator.record_decision(
                    dec.model_copy(
                        update={
                            "verdict": "stop_cap",
                            "outcome_summary": "Worker deadline expired. No gain recorded.",
                        }
                    )
                )
                self._experiment_stages.pop(dec.decision_id, None)
                settled += 1
                continue
            if raw_res is None:
                # Worker went offline or job still running: leave measurement empty & resumable
                continue
            if dec.problem_id.startswith("evidence-") and not isinstance(
                raw_res, ExperimentEvidenceReceipt
            ):
                raise ValueError("Evidence challenges require a complete measured receipt")
            if isinstance(raw_res, ExperimentEvidenceReceipt):
                accepted, updated = self.record_experiment_receipt(dec, raw_res)
                if accepted:
                    total_returned = round(total_returned + updated.returned_unused_hours, 4)
                    settled += 1
            else:
                spent_h, observed_gain, decisive_neg = raw_res
                verdict, next_lvl, returned_h, note = evaluate_halfway_checkpoint(
                    authorized_hours=dec.resource_ceilings.max_device_hours,
                    spent_hours=spent_h,
                    observed_gain=observed_gain,
                    min_useful_gain=(
                        dec.feasibility.checkpoint_gain or dec.feasibility.minimum_gain
                    )
                    if dec.feasibility
                    else 0.03,
                    decisive_negative=decisive_neg,
                    current_level=dec.processing_level,
                )
                if verdict == "scale":
                    verdict = "continue"
                    next_lvl = dec.processing_level
                    note = "A summary alone cannot justify scaling. Supply paired outcomes."
                self._experiment_stages[dec.decision_id] = "measured"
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
            enrolled_available_devices=avail_devices,
            decisions_allocated=len(plan.selected_decisions),
            decisions_completed_or_stopped=settled,
            unused_hours_returned=total_returned,
            rollback_triggered=rollback_triggered,
            rollback_reason=rollback_reason,
            decision_ids=[d.decision_id for d in plan.selected_decisions],
            stage_counts=self._stage_counts(),
            summary=(
                f"Tick {self.tick_count}: devices={avail_devices}, "
                f"allocated={len(plan.selected_decisions)}, settled={settled}, "
                f"returned_unused={total_returned:.2f}h, rollback={rollback_triggered}."
            ),
        )
        self.last_outcome = outcome
        return outcome

    def sync_matured_outcomes(
        self,
        claim_ledger: Any,
        outcome_loop: Any,
        *,
        candidate_operators: Sequence[str] = (
            "evidence_sensor_selection",
            "window_policy_search",
            "calibration_and_threshold",
        ),
    ) -> dict[str, Any]:
        """Pull matured high-loss outcomes from TemporalClaimLedger into OutcomeLearningLoop."""
        ingested = int(outcome_loop.ingest_matured_outcomes(claim_ledger))
        events = sorted(
            str(item["score_event_id"]) for item in outcome_loop.matured_failure_summaries
        )
        self._matured = (canonical_digest(events)[:24], len(events)) if events else None
        rec = outcome_loop.recommend_next_operator(candidate_operators=candidate_operators)
        return {
            "newly_ingested_failures": ingested,
            "recommended_operator": rec.recommended_operator,
            "expected_transfer_rate": rec.expected_transfer_rate,
            "rationale": rec.rationale,
        }

    def status_dict(self) -> dict[str, Any]:
        return {
            "pending_discoveries": len(self._discovered_problems()),
            "running": self._task is not None and not self._task.done(),
            "tick_count": self.tick_count,
            "poll_interval_s": self.poll_interval_s,
            "stage_counts": self._stage_counts(),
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
                    await asyncio.to_thread(self.run_tick)
                await asyncio.sleep(self.poll_interval_s)

        self._task = asyncio.create_task(_loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
