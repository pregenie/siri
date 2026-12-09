"""Reproducible voluntary regional production planner with no double-booking & handoff."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from siri.provenance import sha256_bytes, utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import RegionalPlanRecord


class MachineOffer(BaseModel):
    """Member-authorized shop/machine capacity offer under standing terms."""

    machine_id: str
    site_id: str
    community_id: str
    owner_id: str
    capability: str
    pledged_hours: float = Field(gt=0.0)
    hourly_cost_usd: float = Field(ge=0.0)
    cash_limit_usd: float = Field(ge=0.0)
    external_dependency: str | None = None


class DemandCommitment(BaseModel):
    """Community order commitment with location and delivery deadline."""

    demand_id: str
    community_id: str
    quantity: float = Field(gt=0.0)
    unit: str


class TaskRequirement(BaseModel):
    """Production or construction step requiring a specific machine capability and hours."""

    task_id: str
    demand_id: str
    capability: str
    required_hours: float = Field(gt=0.0)
    material_cash_usd: float = Field(default=0.0, ge=0.0)
    haul_cost_by_site_usd: dict[str, float] = Field(default_factory=dict)


class AuthorizedNetworkSnapshot(BaseModel):
    """Immutable snapshot of authorized demand, offers, and tasks for reproducible planning."""

    snapshot_id: str
    demands: list[DemandCommitment]
    machines: list[MachineOffer]
    tasks: list[TaskRequirement]

    def canonical_sha256(self) -> str:
        payload = json.dumps(self.model_dump(), sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        return sha256_bytes(payload)


class PlannedAssignment(BaseModel):
    """Deterministic assignment of one task to one authorized machine, or WaitingForCapacity."""

    task_id: str
    demand_id: str
    status: Literal["Assigned", "WaitingForCapacity"]
    machine_id: str | None = None
    site_id: str | None = None
    community_id: str | None = None
    hours_reserved: float = 0.0
    task_cost_usd: float = 0.0
    reason: str = ""


class RegionalPlanResult(BaseModel):
    """Reproducible output of a regional planner run with verified resource accounting."""

    plan_id: str
    coordinator_id: str
    snapshot_sha256: str
    status: Literal["Feasible", "PartiallyWaiting"]
    total_cost_usd: float
    assigned_count: int
    waiting_count: int
    assignments: list[PlannedAssignment] = Field(default_factory=list)
    machine_hours_used: dict[str, float] = Field(default_factory=dict)
    community_costs_usd: dict[str, float] = Field(default_factory=dict)


class ResilienceStressReport(BaseModel):
    """Continuity audit after simulating removal of the largest contributor."""

    removed_owner_id: str
    total_tasks: int
    still_served_tasks: int
    served_fraction: float
    waiting_task_ids: list[str] = Field(default_factory=list)
    baseline_cost_usd: float
    stressed_cost_usd: float
    outside_dependencies_identified: list[str] = Field(default_factory=list)


def _solve_deterministic(
    snapshot: AuthorizedNetworkSnapshot,
    *,
    plan_id: str,
    coordinator_id: str,
) -> RegionalPlanResult:
    """Deterministic greedy-optimal assignment guaranteeing identical results across planners.

    Enforces:
    - No hour of pledged machine time is ever double-booked.
    - No machine's cash limit is exceeded.
    - Tasks without compatible remaining capacity wait in WaitingForCapacity while others proceed.
    """
    remaining_hours = {m.machine_id: m.pledged_hours for m in snapshot.machines}
    remaining_cash = {m.machine_id: m.cash_limit_usd for m in snapshot.machines}
    hours_used: dict[str, float] = {m.machine_id: 0.0 for m in snapshot.machines}
    community_costs: dict[str, float] = {}

    sorted_tasks = sorted(snapshot.tasks, key=lambda t: (t.task_id, t.demand_id))
    assignments: list[PlannedAssignment] = []
    total_cost = 0.0

    for task in sorted_tasks:
        candidates: list[tuple[float, str, MachineOffer]] = []
        for m in snapshot.machines:
            if m.capability != task.capability:
                continue
            if remaining_hours[m.machine_id] + 1e-9 < task.required_hours:
                continue
            if remaining_cash[m.machine_id] + 1e-9 < task.material_cash_usd:
                continue
            haul = task.haul_cost_by_site_usd.get(m.site_id, 0.0)
            cost = round(task.required_hours * m.hourly_cost_usd + task.material_cash_usd + haul, 2)
            # Tie-break deterministically by (cost, machine_id)
            candidates.append((cost, m.machine_id, m))

        if not candidates:
            assignments.append(
                PlannedAssignment(
                    task_id=task.task_id,
                    demand_id=task.demand_id,
                    status="WaitingForCapacity",
                    reason=f"No compatible authorized machine for capability='{task.capability}'.",
                )
            )
            continue

        candidates.sort(key=lambda item: (item[0], item[1]))
        best_cost, _, chosen = candidates[0]

        remaining_hours[chosen.machine_id] = round(
            remaining_hours[chosen.machine_id] - task.required_hours, 6
        )
        remaining_cash[chosen.machine_id] = round(
            remaining_cash[chosen.machine_id] - task.material_cash_usd, 2
        )
        hours_used[chosen.machine_id] = round(
            hours_used[chosen.machine_id] + task.required_hours, 6
        )
        total_cost = round(total_cost + best_cost, 2)
        community_costs[chosen.community_id] = round(
            community_costs.get(chosen.community_id, 0.0) + best_cost, 2
        )

        assignments.append(
            PlannedAssignment(
                task_id=task.task_id,
                demand_id=task.demand_id,
                status="Assigned",
                machine_id=chosen.machine_id,
                site_id=chosen.site_id,
                community_id=chosen.community_id,
                hours_reserved=task.required_hours,
                task_cost_usd=best_cost,
                reason="Assigned within standing pledged hours and cash limit.",
            )
        )

    # Hard invariant check: verify zero double-booking
    for m in snapshot.machines:
        assert hours_used[m.machine_id] <= m.pledged_hours + 1e-9

    assigned_cnt = sum(1 for a in assignments if a.status == "Assigned")
    waiting_cnt = sum(1 for a in assignments if a.status == "WaitingForCapacity")

    return RegionalPlanResult(
        plan_id=plan_id,
        coordinator_id=coordinator_id,
        snapshot_sha256=snapshot.canonical_sha256(),
        status="Feasible" if waiting_cnt == 0 else "PartiallyWaiting",
        total_cost_usd=total_cost,
        assigned_count=assigned_cnt,
        waiting_count=waiting_cnt,
        assignments=assignments,
        machine_hours_used=hours_used,
        community_costs_usd=community_costs,
    )


class RegionalProductionPlanner:
    """Durable regional planner supporting independent verification, substitution & handoff."""

    def __init__(self, database_url: str, coordinator_id: str) -> None:
        self.database_url = database_url
        self.coordinator_id = coordinator_id
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)

    def create_plan(
        self,
        *,
        plan_id: str,
        snapshot: AuthorizedNetworkSnapshot,
    ) -> RegionalPlanResult:
        """Compute a reproducible plan from an authorized snapshot and persist it durably."""
        result = _solve_deterministic(
            snapshot, plan_id=plan_id, coordinator_id=self.coordinator_id
        )
        with self._session_factory() as session:
            session.merge(
                RegionalPlanRecord(
                    plan_id=plan_id,
                    coordinator_id=self.coordinator_id,
                    snapshot_sha256=result.snapshot_sha256,
                    status=result.status,
                    total_cost_usd=result.total_cost_usd,
                    snapshot_json=snapshot.model_dump(),
                    plan_json=result.model_dump(),
                    updated_at=utc_now(),
                )
            )
            session.commit()
        return result

    def remove_machine_and_replan(
        self,
        *,
        plan_id: str,
        removed_machine_id: str,
    ) -> RegionalPlanResult:
        """Remove a withdrawn machine; move affected steps to substitutes or WaitingForCapacity."""
        with self._session_factory() as session:
            rec = session.get(RegionalPlanRecord, plan_id)
            if rec is None:
                raise ValueError(f"Plan '{plan_id}' not found.")
            snapshot = AuthorizedNetworkSnapshot.model_validate(rec.snapshot_json)
            updated = snapshot.model_copy(
                update={
                    "machines": [
                        m for m in snapshot.machines if m.machine_id != removed_machine_id
                    ]
                }
            )
            result = _solve_deterministic(
                updated, plan_id=plan_id, coordinator_id=self.coordinator_id
            )
            rec.coordinator_id = self.coordinator_id
            rec.snapshot_sha256 = result.snapshot_sha256
            rec.status = result.status
            rec.total_cost_usd = result.total_cost_usd
            rec.snapshot_json = updated.model_dump()
            rec.plan_json = result.model_dump()
            rec.updated_at = utc_now()
            session.commit()
            return result

    def resume_plan(self, plan_id: str) -> RegionalPlanResult:
        """Take over coordination of a persisted plan after original coordinator disconnects."""
        with self._session_factory() as session:
            rec = session.get(RegionalPlanRecord, plan_id)
            if rec is None:
                raise ValueError(f"Plan '{plan_id}' not found.")
            snapshot = AuthorizedNetworkSnapshot.model_validate(rec.snapshot_json)
            resumed = _solve_deterministic(
                snapshot, plan_id=plan_id, coordinator_id=self.coordinator_id
            )
            rec.coordinator_id = self.coordinator_id
            rec.plan_json = resumed.model_dump()
            rec.updated_at = utc_now()
            session.commit()
            return resumed

    @staticmethod
    def stress_test_resilience(snapshot: AuthorizedNetworkSnapshot) -> ResilienceStressReport:
        """Simulate loss of the largest contributor by pledged hours & quantify continuity."""
        baseline = _solve_deterministic(
            snapshot, plan_id="stress-base", coordinator_id="resilience-audit"
        )
        hours_by_owner: dict[str, float] = {}
        for m in snapshot.machines:
            hours_by_owner[m.owner_id] = hours_by_owner.get(m.owner_id, 0.0) + m.pledged_hours
        if not hours_by_owner:
            raise ValueError("Snapshot has no machines to stress test.")

        largest_owner = sorted(
            hours_by_owner.items(), key=lambda kv: (-kv[1], kv[0])
        )[0][0]
        reduced_snapshot = snapshot.model_copy(
            update={"machines": [m for m in snapshot.machines if m.owner_id != largest_owner]}
        )
        stressed = _solve_deterministic(
            reduced_snapshot, plan_id="stress-after", coordinator_id="resilience-audit"
        )
        total_tasks = len(snapshot.tasks)
        served_fraction = round(stressed.assigned_count / total_tasks, 4) if total_tasks else 1.0
        outside_deps = sorted(
            {m.external_dependency for m in snapshot.machines if m.external_dependency}
        )
        return ResilienceStressReport(
            removed_owner_id=largest_owner,
            total_tasks=total_tasks,
            still_served_tasks=stressed.assigned_count,
            served_fraction=served_fraction,
            waiting_task_ids=[
                a.task_id for a in stressed.assignments if a.status == "WaitingForCapacity"
            ],
            baseline_cost_usd=baseline.total_cost_usd,
            stressed_cost_usd=stressed.total_cost_usd,
            outside_dependencies_identified=outside_deps,
        )
