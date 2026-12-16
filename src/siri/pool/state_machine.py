"""Durable, replayable Community Compute Pool & Job State Machine."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, sessionmaker

from siri.pool.evidence import as_utc, evaluate_workload_evidence
from siri.pool.schema import (
    DeviceStatus,
    EvidenceVerdict,
    HardwareClass,
    JobState,
    JobStatusSnapshot,
    PoolDeviceView,
    PoolEventView,
    PoolJobExport,
    PoolUnitView,
    StandingPolicy,
    UnitSpec,
    UnitState,
    WorkerPollResponse,
)
from siri.provenance import sha256_bytes, utc_now
from siri.storage.database import create_session_factory
from siri.storage.models import (
    CreditOrderRecord,
    PoolDeviceRecord,
    PoolEventRecord,
    PoolEvidenceRecord,
    PoolJobRecord,
    PoolUnitRecord,
)


class PoolScheduler:
    """Executable specification of SIRI's cooperative job and work-unit state machine.

    Backed by SQLite/PostgreSQL so every job, lease, standing policy, and event persists
    across restarts and supports full deterministic replay.
    """

    def __init__(self, database_url: str, lease_ttl_seconds: int = 300) -> None:
        self.database_url = database_url
        self.lease_ttl_seconds = lease_ttl_seconds
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)
        from siri.pool.capability_router import RoutingPolicyParams

        self.routing_policy: RoutingPolicyParams = RoutingPolicyParams()
        self._previous_routing_policy: RoutingPolicyParams | None = None

    def update_routing_policy(self, new_policy: Any) -> None:
        """Promote a proof-gated RoutingPolicyParams while retaining instant local rollback."""
        from siri.pool.capability_router import RoutingPolicyParams

        validated = RoutingPolicyParams.model_validate(new_policy)
        self._previous_routing_policy = self.routing_policy
        self.routing_policy = validated

    def rollback_routing_policy(self) -> bool:
        """One-step local rollback to the prior accepted RoutingPolicyParams."""
        if self._previous_routing_policy is None:
            return False
        self.routing_policy = self._previous_routing_policy
        self._previous_routing_policy = None
        return True

    @staticmethod
    def _log(
        session: Session,
        *,
        event_type: str,
        authority: str,
        now: datetime,
        job_id: str | None = None,
        unit_id: str | None = None,
        device_id: str | None = None,
        from_state: str | None = None,
        to_state: str | None = None,
        policy_version: str | None = None,
        reason: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        session.add(
            PoolEventRecord(
                event_id=f"evt-{uuid.uuid4().hex[:12]}",
                job_id=job_id,
                unit_id=unit_id,
                device_id=device_id,
                event_type=event_type,
                from_state=from_state,
                to_state=to_state,
                authority=authority,
                policy_version=policy_version,
                reason=reason,
                details_json=details or {},
                created_at=now,
            )
        )

    def enroll_device(
        self,
        *,
        device_id: str,
        owner_id: str,
        hardware_class: HardwareClass,
        policy: StandingPolicy | None = None,
        available: bool = False,
        offered_memory_gb: float = 4.0,
        max_concurrent_units: int = 1,
        can_verify: bool = True,
        admission: Callable[[Session], None] | None = None,
        now: datetime | None = None,
    ) -> PoolDeviceRecord:
        """Enroll a community device once under a revocable standing contribution policy."""
        ts = now or utc_now()
        pol = policy or StandingPolicy()
        with self._session_factory() as session:
            if admission:
                admission(session)
            existing = session.get(PoolDeviceRecord, device_id)
            if existing is None:
                device = PoolDeviceRecord(
                    device_id=device_id,
                    owner_id=owner_id,
                    hardware_class=hardware_class,
                    status="enrolled",
                    policy_version=pol.policy_version,
                    policy_json=pol.model_dump(),
                    available=available,
                    offered_memory_gb=offered_memory_gb,
                    max_concurrent_units=max_concurrent_units,
                    can_verify=can_verify and pol.allow_verification_role,
                    updated_at=ts,
                )
                session.add(device)
            else:
                if existing.owner_id != owner_id:
                    raise ValueError("Device already belongs to another owner")
                existing.hardware_class = hardware_class
                existing.status = "enrolled"
                existing.policy_version = pol.policy_version
                existing.policy_json = pol.model_dump()
                existing.available = available
                existing.offered_memory_gb = offered_memory_gb
                existing.max_concurrent_units = max_concurrent_units
                existing.can_verify = can_verify and pol.allow_verification_role
                existing.updated_at = ts
                device = existing

            self._log(
                session,
                event_type="device_enrolled",
                authority=f"owner:{owner_id}",
                device_id=device_id,
                to_state="enrolled",
                policy_version=pol.policy_version,
                reason="Standing contribution policy accepted once by device owner.",
                details={"available": available, "memory_gb": offered_memory_gb},
                now=ts,
            )
            session.commit()
            session.refresh(device)
            return device

    def update_offer(
        self,
        *,
        device_id: str,
        available: bool,
        offered_memory_gb: float | None = None,
        max_concurrent_units: int | None = None,
        can_verify: bool | None = None,
        now: datetime | None = None,
    ) -> PoolDeviceRecord:
        """Update live advertised availability under the device's standing policy."""
        with self._session_factory() as session:
            device = self.offer_in(
                session,
                device_id,
                available,
                offered_memory_gb,
                max_concurrent_units,
                can_verify,
                now or utc_now(),
            )
            session.commit()
            session.refresh(device)
            return device

    @staticmethod
    def offer_in(
        session: Session,
        device_id: str,
        available: bool,
        offered_memory_gb: float | None,
        max_concurrent_units: int | None,
        can_verify: bool | None,
        ts: datetime,
    ) -> PoolDeviceRecord:
        device = session.get(PoolDeviceRecord, device_id)
        if device is None:
            raise ValueError(f"Device '{device_id}' is not enrolled.")
        if device.status == "withdrawn":
            raise ValueError(f"Device '{device_id}' is withdrawn; re-enroll to offer capacity.")

        device.available = available
        if offered_memory_gb is not None:
            device.offered_memory_gb = offered_memory_gb
        if max_concurrent_units is not None:
            device.max_concurrent_units = max_concurrent_units
        if can_verify is not None:
            device.can_verify = can_verify
        device.updated_at = ts

        PoolScheduler._log(
            session,
            event_type="offer_updated",
            authority=f"worker:{device_id}",
            device_id=device_id,
            policy_version=device.policy_version,
            details={
                "available": device.available,
                "memory_gb": device.offered_memory_gb,
                "can_verify": device.can_verify,
            },
            now=ts,
        )
        return device

    def withdraw_device(
        self,
        *,
        device_id: str,
        reason: str = "owner_withdrew",
        stop_delay_ms: float = 120.0,
        now: datetime | None = None,
    ) -> list[str]:
        """Locally enforce withdrawal: stop active leases, block new dispatches, requeue units."""
        with self._session_factory.begin() as session:
            return self.withdraw_in(session, device_id, reason, stop_delay_ms, now or utc_now())

    @staticmethod
    def withdraw_in(
        session: Session, device_id: str, reason: str, stop_delay_ms: float | None, ts: datetime
    ) -> list[str]:
        requeued: list[str] = []
        device = session.get(PoolDeviceRecord, device_id)
        if device is None:
            raise ValueError(f"Device '{device_id}' is not enrolled.")

        prev = device.status
        device.status = "withdrawn"
        device.available = False
        device.stop_delay_ms = stop_delay_ms
        device.updated_at = ts

        stmt = select(PoolUnitRecord).where(
            PoolUnitRecord.leased_device_id == device_id,
            PoolUnitRecord.state.in_(["Leased", "Running"]),
        )
        for unit in session.scalars(stmt).all():
            old_state = unit.state
            unit.state = "Ready"
            unit.leased_device_id = None
            unit.leased_owner_id = None
            unit.lease_expires_at = None
            unit.updated_at = ts
            requeued.append(unit.unit_id)
            PoolScheduler._log(
                session,
                event_type="unit_requeued_on_withdrawal",
                authority=f"owner:{device.owner_id}",
                job_id=unit.job_id,
                unit_id=unit.unit_id,
                device_id=device_id,
                from_state=old_state,
                to_state="Ready",
                policy_version=device.policy_version,
                reason=reason,
                details={"stop_delay_ms": stop_delay_ms},
                now=ts,
            )

        PoolScheduler._log(
            session,
            event_type="device_withdrawn",
            authority=f"owner:{device.owner_id}",
            device_id=device_id,
            from_state=prev,
            to_state="withdrawn",
            policy_version=device.policy_version,
            reason=reason,
            details={"requeued_units": requeued, "stop_delay_ms": stop_delay_ms},
            now=ts,
        )
        return requeued

    def add_evidence(
        self,
        *,
        evidence_id: str,
        workload_version: str,
        origin_source_id: str,
        reporter_id: str,
        verdict: EvidenceVerdict = "approved",
        expires_at: datetime | None = None,
        admission: Callable[[Session], None] | None = None,
        now: datetime | None = None,
    ) -> PoolEvidenceRecord:
        """Record an evidence observation for a workload version."""
        ts = now or utc_now()
        with self._session_factory() as session:
            if admission:
                admission(session)
                if session.get(PoolEvidenceRecord, evidence_id):
                    raise PermissionError("Evidence cannot be overwritten")
            rec = PoolEvidenceRecord(
                evidence_id=evidence_id,
                workload_version=workload_version,
                origin_source_id=origin_source_id,
                reporter_id=reporter_id,
                verdict=verdict,
                revoked=False,
                expires_at=expires_at,
                created_at=ts,
            )
            session.merge(rec)
            self._log(
                session,
                event_type="evidence_recorded",
                authority=f"reporter:{reporter_id}",
                reason=f"workload={workload_version} origin={origin_source_id} verdict={verdict}",
                now=ts,
            )
            session.commit()
            return rec

    def revoke_evidence(
        self, *, evidence_id: str, authority: str, now: datetime | None = None
    ) -> None:
        """Revoke previously recorded workload evidence, triggering hold on next tick."""
        ts = now or utc_now()
        with self._session_factory() as session:
            rec = session.get(PoolEvidenceRecord, evidence_id)
            if rec is None:
                raise ValueError(f"Evidence '{evidence_id}' not found.")
            rec.revoked = True
            self._log(
                session,
                event_type="evidence_revoked",
                authority=authority,
                reason=f"Revoked evidence {evidence_id} for {rec.workload_version}",
                now=ts,
            )
            session.commit()

    def submit_job(
        self,
        *,
        job_id: str,
        requester_id: str,
        origin_device_id: str,
        workload_class: str,
        workload_version: str,
        goal: str,
        completion_condition: str,
        units: Sequence[UnitSpec],
        required_independent_evidence: int = 1,
        priority: int = 0,
        now: datetime | None = None,
    ) -> JobStatusSnapshot:
        """Persist a cooperative job and its work units even when zero workers are online."""
        if not units:
            raise ValueError("A cooperative job must contain at least one work unit.")
        ts = now or utc_now()

        with self._session_factory() as session:
            from siri.exchange import settlement
            from siri.exchange.value import digest

            settlement.serialize(session)
            for spec in units:
                contract = session.scalar(
                    select(CreditOrderRecord).where(CreditOrderRecord.unit_id == spec.unit_id)
                )
                if contract:
                    order = settlement.get_quote(contract).order
                    task = digest(
                        {
                            "workload_class": workload_class,
                            "workload_version": workload_version,
                            "payload": spec.payload,
                        }
                    )
                    if (
                        contract.state != "funded"
                        or job_id != order.job_id
                        or requester_id != order.sponsor
                        or task != order.task_sha256
                        or spec.splittable
                    ):
                        raise ValueError("Pool task differs from funded indivisible work")
                    settlement.verify_action(
                        session,
                        "submit_paid_work",
                        f"credits/{order.service}/{order.purpose}",
                        {order.provider, order.beneficiary, order.reviewer, order.sponsor},
                        {
                            "order": order.model_dump(),
                            "task": task,
                            "job": job_id,
                            "unit": spec.unit_id,
                            "origin": origin_device_id,
                            "goal": goal,
                            "completion": completion_condition,
                            "required_evidence": required_independent_evidence,
                            "priority": priority,
                        },
                    )
            job = PoolJobRecord(
                job_id=job_id,
                requester_id=requester_id,
                origin_device_id=origin_device_id,
                workload_class=workload_class,
                workload_version=workload_version,
                goal=goal,
                completion_condition=completion_condition,
                state="Submitted",
                required_independent_evidence=required_independent_evidence,
                per_job_human_approvals=0,
                priority=priority,
                created_at=ts,
                updated_at=ts,
            )
            session.add(job)
            for idx, spec in enumerate(units):
                session.add(
                    PoolUnitRecord(
                        unit_id=spec.unit_id,
                        job_id=job_id,
                        payload_json=spec.payload,
                        required_memory_gb=spec.required_memory_gb,
                        splittable=spec.splittable,
                        state="Ready",
                        priority=spec.priority or priority,
                        # Preserve deterministic FIFO order within same-millisecond submission
                        created_at=ts + timedelta(microseconds=idx),
                        updated_at=ts,
                    )
                )
            self._log(
                session,
                event_type="job_submitted",
                authority=f"requester:{requester_id}",
                job_id=job_id,
                device_id=origin_device_id,
                to_state="Submitted",
                reason=f"Persisted {len(units)} unit(s) for {workload_version}",
                now=ts,
            )
            session.commit()

        self.tick(now=ts)
        return self.get_job_status(job_id)

    def tick(self, now: datetime | None = None) -> list[str]:
        """Run one deterministic scheduler cycle: expire leases, check evidence, dispatch FIFO."""
        ts = now or utc_now()
        leased_unit_ids: list[str] = []

        with self._session_factory() as session:
            # 1. Expire stale leases -> return unfinished units to Ready (never terminal!)
            stale_stmt = select(PoolUnitRecord).where(
                PoolUnitRecord.state.in_(["Leased", "Running"]),
                PoolUnitRecord.lease_expires_at.is_not(None),
            )
            for unit in session.scalars(stale_stmt).all():
                if (
                    unit.lease_expires_at is not None
                    and as_utc(unit.lease_expires_at) <= as_utc(ts)
                ):
                    old_state = unit.state
                    old_dev = unit.leased_device_id
                    unit.state = "Ready"
                    unit.leased_device_id = None
                    unit.leased_owner_id = None
                    unit.lease_expires_at = None
                    unit.updated_at = ts
                    self._log(
                        session,
                        event_type="lease_expired",
                        authority="scheduler",
                        job_id=unit.job_id,
                        unit_id=unit.unit_id,
                        device_id=old_dev,
                        from_state=old_state,
                        to_state="Ready",
                        reason="Lease expired; unfinished unit returned to fair queue.",
                        now=ts,
                    )

            all_evidence = list(session.scalars(select(PoolEvidenceRecord)).all())
            devices = list(session.scalars(select(PoolDeviceRecord)).all())
            active_jobs = list(
                session.scalars(
                    select(PoolJobRecord)
                    .options(joinedload(PoolJobRecord.units))
                    .where(
                        PoolJobRecord.state.not_in(["Completed", "Cancelled", "InvalidWorkload"])
                    )
                )
                .unique()
                .all()
            )

            # 2. Enforce evidence holds / release holds when independent evidence arrives
            evidence_by_job: dict[str, tuple[int, bool]] = {}
            for job in active_jobs:
                ev_summary = evaluate_workload_evidence(all_evidence, job.workload_version, ts)
                evidence_by_job[job.job_id] = (
                    ev_summary.independent_approved_sources,
                    ev_summary.has_conflict,
                )
                evidence_ok = (
                    not ev_summary.has_conflict
                    and ev_summary.independent_approved_sources
                    >= job.required_independent_evidence
                )
                for unit in job.units:
                    if not evidence_ok and unit.state == "Ready":
                        unit.state = "HeldForEvidence"
                        unit.updated_at = ts
                        self._log(
                            session,
                            event_type="unit_held_for_evidence",
                            authority="scheduler",
                            job_id=job.job_id,
                            unit_id=unit.unit_id,
                            from_state="Ready",
                            to_state="HeldForEvidence",
                            reason=(
                                "conflicting_evidence"
                                if ev_summary.has_conflict
                                else "insufficient_independent_evidence"
                            ),
                            details=ev_summary.model_dump(),
                            now=ts,
                        )
                    elif evidence_ok and unit.state == "HeldForEvidence":
                        unit.state = "Ready"
                        unit.updated_at = ts
                        self._log(
                            session,
                            event_type="unit_released_from_evidence_hold",
                            authority="scheduler",
                            job_id=job.job_id,
                            unit_id=unit.unit_id,
                            from_state="HeldForEvidence",
                            to_state="Ready",
                            reason="Independent workload evidence satisfied.",
                            now=ts,
                        )

            # 3. Compute live active lease counts per device
            active_leases: dict[str, int] = {}
            leased_stmt = select(PoolUnitRecord).where(
                PoolUnitRecord.state.in_(["Leased", "Running"]),
                PoolUnitRecord.leased_device_id.is_not(None),
            )
            for u in session.scalars(leased_stmt).all():
                if u.leased_device_id:
                    active_leases[u.leased_device_id] = active_leases.get(u.leased_device_id, 0) + 1

            # 4. Fair FIFO dispatch across all Ready units of eligible jobs
            ready_units: list[tuple[PoolJobRecord, PoolUnitRecord]] = []
            for job in active_jobs:
                for unit in job.units:
                    if unit.state == "Ready":
                        ready_units.append((job, unit))

            ready_units.sort(
                key=lambda pair: (-pair[1].priority, as_utc(pair[1].created_at), pair[1].unit_id)
            )

            from siri.pool.capability_router import (
                TrainingJobCapabilitySpec,
                estimate_device_efficiency,
            )

            eligible_devices = [
                d for d in devices if d.status == "enrolled" and d.available
            ]
            eligible_devices.sort(key=lambda d: (d.offered_memory_gb, d.device_id))
            device_views = {d.device_id: self._device_to_view(d) for d in eligible_devices}

            from siri.exchange.settlement import get_quote

            paid_providers = (
                {
                    row.unit_id: get_quote(row).order.provider
                    for row in session.scalars(
                        select(CreditOrderRecord).where(
                            CreditOrderRecord.unit_id.is_not(None),
                            CreditOrderRecord.state == "funded",
                        )
                    )
                }
                if ready_units
                else {}
            )
            for job, unit in ready_units:
                approved_cnt, has_conflict = evidence_by_job[job.job_id]
                raw_cap = (
                    unit.payload_json.get("capability_requirements")
                    if isinstance(unit.payload_json, dict)
                    else None
                )
                cap_spec = (
                    TrainingJobCapabilitySpec.model_validate(raw_cap)
                    if isinstance(raw_cap, dict)
                    else None
                )

                candidate_order = eligible_devices
                if cap_spec is not None:
                    scored: list[tuple[float, str, PoolDeviceRecord]] = []
                    for dev in eligible_devices:
                        est = estimate_device_efficiency(
                            device_views[dev.device_id],
                            cap_spec,
                            self.routing_policy,
                        )
                        if est.eligible:
                            scored.append((-est.effective_throughput_score, dev.device_id, dev))
                    scored.sort(key=lambda t: (t[0], t[1]))
                    candidate_order = [t[2] for t in scored]

                for dev in candidate_order:
                    if paid_providers.get(unit.unit_id,dev.owner_id)!=dev.owner_id:
                        continue
                    pol = StandingPolicy.model_validate(dev.policy_json)
                    used = active_leases.get(dev.device_id, 0)
                    if used >= dev.max_concurrent_units:
                        continue
                    if job.workload_class not in pol.allowed_workload_classes:
                        continue
                    if min(dev.offered_memory_gb, pol.max_memory_gb) < unit.required_memory_gb:
                        continue
                    if pol.require_verified_evidence and (
                        has_conflict or approved_cnt < pol.min_independent_evidence
                    ):
                        continue

                    unit.state = "Leased"
                    unit.attempt += 1
                    unit.lease_generation += 1
                    unit.leased_device_id = dev.device_id
                    unit.leased_owner_id = dev.owner_id
                    unit.lease_expires_at = ts + timedelta(seconds=self.lease_ttl_seconds)
                    unit.updated_at = ts
                    active_leases[dev.device_id] = used + 1
                    leased_unit_ids.append(unit.unit_id)
                    self._log(
                        session,
                        event_type="unit_leased",
                        authority="scheduler",
                        job_id=job.job_id,
                        unit_id=unit.unit_id,
                        device_id=dev.device_id,
                        from_state="Ready",
                        to_state="Leased",
                        policy_version=dev.policy_version,
                        reason="Matched automatically under standing contribution policy.",
                        details={
                            "attempt": unit.attempt,
                            "lease_generation": unit.lease_generation,
                            "routing_policy_version": self.routing_policy.policy_version,
                        },
                        now=ts,
                    )
                    break

            # 5. Recompute job-level states (capacity loss NEVER terminates a job)
            for job in active_jobs:
                leaf_units = [u for u in job.units if u.state != "Split"]
                old_job_state = job.state
                unmet: str | None = None

                if leaf_units and all(u.state == "Verified" for u in leaf_units):
                    new_state = "Completed"
                elif any(u.state in {"Leased", "Running"} for u in leaf_units):
                    new_state = "Running"
                elif any(u.state == "Submitted" for u in leaf_units):
                    # Check whether at least one independent verifier is available
                    submitted_units = [u for u in leaf_units if u.state == "Submitted"]
                    has_verifier = any(
                        any(
                            d.status == "enrolled"
                            and d.available
                            and d.can_verify
                            and d.owner_id != su.submitted_by_owner_id
                            for d in devices
                        )
                        for su in submitted_units
                    )
                    if has_verifier:
                        new_state = "Running"
                    else:
                        new_state = "WaitingForCapacity"
                        unmet = "independent_verifier_unavailable"
                elif any(u.state == "HeldForEvidence" for u in leaf_units):
                    new_state = "HeldForEvidence"
                    _, has_conflict = evidence_by_job[job.job_id]
                    unmet = (
                        "conflicting_evidence"
                        if has_conflict
                        else "missing_independent_evidence"
                    )
                elif any(u.state == "Ready" for u in leaf_units):
                    new_state = "WaitingForCapacity"
                    ready_leafs = [u for u in leaf_units if u.state == "Ready"]
                    max_mem = max(u.required_memory_gb for u in ready_leafs)
                    cap_reqs: list[dict[str, Any]] = []
                    for u in ready_leafs:
                        if isinstance(u.payload_json, dict):
                            raw_cr = u.payload_json.get("capability_requirements")
                            if isinstance(raw_cr, dict):
                                cap_reqs.append(raw_cr)
                    if cap_reqs:
                        accels = cap_reqs[0].get("required_accelerators") or ["any"]
                        dclass = cap_reqs[0].get("data_class", "public")
                        req_org = cap_reqs[0].get("required_organization_id")
                        req_site = cap_reqs[0].get("required_site_id")
                        if dclass == "site_private":
                            unmet = (
                                f"authorized_site_boundary(org={req_org},site={req_site},"
                                f"accel={'|'.join(accels)},memory_gb>={max_mem})"
                            )
                        else:
                            unmet = (
                                f"compatible_training_worker(accel={'|'.join(accels)},"
                                f"memory_gb>={max_mem})"
                            )
                    else:
                        unmet = f"compatible_compute_worker(memory_gb>={max_mem})"
                elif any(u.state == "Disputed" for u in leaf_units):
                    new_state = "HeldForEvidence"
                    unmet = "disputed_verification_result"
                else:
                    new_state = "WaitingForCapacity"
                    unmet = "pending_work"

                job.state = new_state
                job.unmet_requirement = unmet
                job.updated_at = ts
                if new_state != old_job_state:
                    self._log(
                        session,
                        event_type="job_state_changed",
                        authority="scheduler",
                        job_id=job.job_id,
                        from_state=old_job_state,
                        to_state=new_state,
                        reason=unmet or "state_reconciled",
                        now=ts,
                    )

            session.commit()
        return leased_unit_ids

    def start_unit(
        self,
        *,
        unit_id: str,
        device_id: str,
        lease_generation: int,
        now: datetime | None = None,
    ) -> PoolUnitRecord:
        """Worker-side final policy check serialized with local withdrawal before running."""
        ts = now or utc_now()
        with self._session_factory() as session:
            unit = session.get(PoolUnitRecord, unit_id)
            device = session.get(PoolDeviceRecord, device_id)
            if unit is None or device is None:
                raise ValueError("Unknown unit_id or device_id.")
            if device.status != "enrolled" or not device.available:
                raise PermissionError(f"Device '{device_id}' is not participating; start blocked.")
            if (
                unit.state != "Leased"
                or unit.leased_device_id != device_id
                or unit.lease_generation != lease_generation
            ):
                raise ValueError("Stale or mismatched lease generation.")

            unit.state = "Running"
            unit.updated_at = ts
            self._log(
                session,
                event_type="unit_started",
                authority=f"worker:{device_id}",
                job_id=unit.job_id,
                unit_id=unit_id,
                device_id=device_id,
                from_state="Leased",
                to_state="Running",
                policy_version=device.policy_version,
                now=ts,
            )
            session.commit()
            session.refresh(unit)
            return unit

    def save_checkpoint(
        self,
        *,
        unit_id: str,
        device_id: str,
        lease_generation: int,
        checkpoint: dict[str, Any],
        now: datetime | None = None,
    ) -> None:
        """Persist a resumable checkpoint for an in-flight unit."""
        ts = now or utc_now()
        with self._session_factory() as session:
            unit = session.get(PoolUnitRecord, unit_id)
            if (
                unit is None
                or unit.leased_device_id != device_id
                or unit.lease_generation != lease_generation
                or unit.state != "Running"
            ):
                raise ValueError("Cannot checkpoint unit without an active matching running lease.")
            unit.checkpoint_json = checkpoint
            unit.updated_at = ts
            self._log(
                session,
                event_type="unit_checkpointed",
                authority=f"worker:{device_id}",
                job_id=unit.job_id,
                unit_id=unit_id,
                device_id=device_id,
                details={"checkpoint": checkpoint},
                now=ts,
            )
            session.commit()

    def report_memory_exhaustion(
        self,
        *,
        unit_id: str,
        device_id: str,
        lease_generation: int,
        observed_required_memory_gb: float,
        split_payloads: Sequence[dict[str, Any]] | None = None,
        now: datetime | None = None,
    ) -> list[str]:
        """Raise required memory or split a splittable unit when a worker runs out of memory."""
        ts = now or utc_now()
        created_units: list[str] = []
        with self._session_factory() as session:
            unit = session.get(PoolUnitRecord, unit_id)
            if (
                unit is None
                or unit.leased_device_id != device_id
                or unit.lease_generation != lease_generation
            ):
                raise ValueError("Stale or mismatched lease on memory exhaustion report.")

            old_state = unit.state
            unit.leased_device_id = None
            unit.leased_owner_id = None
            unit.lease_expires_at = None
            unit.updated_at = ts

            is_training = bool(
                isinstance(unit.payload_json, dict)
                and isinstance(unit.payload_json.get("capability_requirements"), dict)
                and unit.payload_json["capability_requirements"].get("is_training_unit", False)
            )
            if unit.splittable and not is_training and split_payloads and len(split_payloads) > 1:
                unit.state = "Split"
                sub_mem = max(1.0, round(observed_required_memory_gb / len(split_payloads), 2))
                for idx, sub_payload in enumerate(split_payloads):
                    sub_id = f"{unit.unit_id}-part{idx + 1}"
                    created_units.append(sub_id)
                    session.add(
                        PoolUnitRecord(
                            unit_id=sub_id,
                            job_id=unit.job_id,
                            parent_unit_id=unit.unit_id,
                            payload_json=sub_payload,
                            required_memory_gb=sub_mem,
                            splittable=False,
                            state="Ready",
                            priority=unit.priority,
                            # Retain parent age for fair FIFO scheduling
                            created_at=as_utc(unit.created_at) + timedelta(microseconds=idx),
                            updated_at=ts,
                        )
                    )
                self._log(
                    session,
                    event_type="unit_split_on_oom",
                    authority="scheduler",
                    job_id=unit.job_id,
                    unit_id=unit_id,
                    device_id=device_id,
                    from_state=old_state,
                    to_state="Split",
                    reason=f"Split into {len(created_units)} smaller unit(s) after OOM.",
                    details={"children": created_units, "child_memory_gb": sub_mem},
                    now=ts,
                )
            else:
                unit.state = "Ready"
                unit.required_memory_gb = max(unit.required_memory_gb, observed_required_memory_gb)
                self._log(
                    session,
                    event_type="unit_memory_raised_on_oom",
                    authority="scheduler",
                    job_id=unit.job_id,
                    unit_id=unit_id,
                    device_id=device_id,
                    from_state=old_state,
                    to_state="Ready",
                    reason=f"Raised required_memory_gb to {unit.required_memory_gb}.",
                    now=ts,
                )

            session.commit()

        self.tick(now=ts)
        return created_units

    def submit_result(
        self,
        *,
        unit_id: str,
        device_id: str,
        lease_generation: int,
        result_payload: dict[str, Any],
        now: datetime | None = None,
    ) -> str:
        """Accept worker completion receipt; late receipts never overwrite Verified units."""
        ts = now or utc_now()
        with self._session_factory() as session:
            unit = session.get(PoolUnitRecord, unit_id)
            if unit is None:
                raise ValueError(f"Unit '{unit_id}' not found.")

            if unit.state == "Verified":
                self._log(
                    session,
                    event_type="late_receipt_ignored",
                    authority=f"worker:{device_id}",
                    job_id=unit.job_id,
                    unit_id=unit_id,
                    device_id=device_id,
                    from_state="Verified",
                    to_state="Verified",
                    reason="At most one accepted result per unit_id; late receipt ignored.",
                    details={"lease_generation": lease_generation},
                    now=ts,
                )
                session.commit()
                return "ignored_already_verified"

            if unit.state == "Cancelled":
                return "ignored_cancelled"

            if (
                unit.leased_device_id != device_id
                or unit.lease_generation != lease_generation
                or unit.state not in {"Leased", "Running"}
            ):
                self._log(
                    session,
                    event_type="stale_receipt_ignored",
                    authority=f"worker:{device_id}",
                    job_id=unit.job_id,
                    unit_id=unit_id,
                    device_id=device_id,
                    reason="Stale lease generation receipt ignored.",
                    details={"lease_generation": lease_generation},
                    now=ts,
                )
                session.commit()
                return "ignored_stale_lease"

            old_state = unit.state
            unit.state = "Submitted"
            unit.submitted_result_json = result_payload
            unit.submitted_by_device_id = device_id
            unit.submitted_by_owner_id = unit.leased_owner_id
            unit.leased_device_id = None
            unit.leased_owner_id = None
            unit.lease_expires_at = None
            unit.updated_at = ts

            self._log(
                session,
                event_type="unit_submitted",
                authority=f"worker:{device_id}",
                job_id=unit.job_id,
                unit_id=unit_id,
                device_id=device_id,
                from_state=old_state,
                to_state="Submitted",
                reason="Worker submitted completion receipt awaiting independent verification.",
                now=ts,
            )
            session.commit()

        self.tick(now=ts)
        return "submitted"

    def verify_unit(
        self,
        *,
        unit_id: str,
        verifier_device_id: str,
        accepted: bool,
        observed_payload: dict[str, Any] | None = None,
        notes: str = "",
        now: datetime | None = None,
    ) -> str:
        """Independently verify a submitted unit; preserves disputes & blocks self-verification."""
        ts = now or utc_now()
        from siri.exchange import settlement
        from siri.exchange.value import Acceptance

        with self._session_factory() as session:
            settlement.serialize(session)
            unit = session.get(PoolUnitRecord, unit_id)
            verifier = session.get(PoolDeviceRecord, verifier_device_id)
            if unit is None or verifier is None:
                raise ValueError("Unknown unit_id or verifier_device_id.")
            if verifier.status != "enrolled" or not verifier.available or not verifier.can_verify:
                raise PermissionError(f"Verifier '{verifier_device_id}' is not available.")
            if verifier.owner_id == unit.submitted_by_owner_id:
                raise PermissionError(
                    "Independent verification required: verifier owner must differ from worker."
                )

            contract = session.scalar(
                select(CreditOrderRecord).where(CreditOrderRecord.unit_id == unit_id)
            )
            if contract and settlement.get_quote(contract).order.reviewer != verifier.owner_id:
                raise PermissionError("This unit requires the agreed reviewer")
            if unit.state == "Verified":
                if contract and accepted:
                    duplicate = Acceptance.model_validate((observed_payload or {}).get("credit"))
                    if contract.receipt != duplicate.model_dump():
                        raise ValueError("Conflicting paid verification")
                # Enforce at most one accepted result per unit_id; retain conflicting evidence
                if not accepted:
                    disputes = list(unit.disputes_json)
                    disputes.append(
                        {
                            "verifier_device_id": verifier_device_id,
                            "verifier_owner_id": verifier.owner_id,
                            "observed_payload": observed_payload,
                            "notes": notes,
                            "late_conflict": True,
                            "recorded_at": ts.isoformat(),
                        }
                    )
                    unit.disputes_json = disputes
                self._log(
                    session,
                    event_type="duplicate_verification_ignored",
                    authority=f"verifier:{verifier_device_id}",
                    job_id=unit.job_id,
                    unit_id=unit_id,
                    device_id=verifier_device_id,
                    from_state="Verified",
                    to_state="Verified",
                    reason="Unit already verified; accepted result preserved without overwrite.",
                    now=ts,
                )
                session.commit()
                return "already_verified"

            if unit.state != "Submitted" and not (
                contract and unit.state == "Disputed" and accepted
            ):
                raise ValueError(f"Unit '{unit_id}' is in state '{unit.state}', not 'Submitted'.")

            if accepted:
                unit.state = "Verified"
                unit.accepted_result_json = unit.submitted_result_json
                unit.verified_by_device_id = verifier_device_id
                unit.verified_by_owner_id = verifier.owner_id
                unit.updated_at = ts
                self._log(
                    session,
                    event_type="unit_verified",
                    authority=f"verifier:{verifier_device_id}",
                    job_id=unit.job_id,
                    unit_id=unit_id,
                    device_id=verifier_device_id,
                    from_state="Submitted",
                    to_state="Verified",
                    reason=notes or "Independently verified and accepted.",
                    now=ts,
                )
                if contract:
                    signed = Acceptance.model_validate((observed_payload or {}).get("credit"))
                    settlement.settle(session, contract, signed, unit)
                outcome = "verified"
            else:
                disputes = list(unit.disputes_json)
                disputes.append(
                    {
                        "worker_device_id": unit.submitted_by_device_id,
                        "worker_result": unit.submitted_result_json,
                        "verifier_device_id": verifier_device_id,
                        "verifier_owner_id": verifier.owner_id,
                        "observed_payload": observed_payload,
                        "notes": notes,
                        "recorded_at": ts.isoformat(),
                    }
                )
                unit.disputes_json = disputes
                unit.state = "Disputed"
                unit.updated_at = ts
                self._log(
                    session,
                    event_type="unit_disputed",
                    authority=f"verifier:{verifier_device_id}",
                    job_id=unit.job_id,
                    unit_id=unit_id,
                    device_id=verifier_device_id,
                    from_state="Submitted",
                    to_state="Disputed",
                    reason=notes or "Substantive disagreement; kept out of accepted results.",
                    now=ts,
                )
                outcome = "disputed"

            session.commit()

        self.tick(now=ts)
        return outcome

    def cancel_job(
        self,
        *,
        job_id: str,
        requester_id: str,
        reason: str = "requester_cancelled",
        now: datetime | None = None,
    ) -> JobStatusSnapshot:
        """Explicit requester cancellation stops the entire job across the pool."""
        ts = now or utc_now()
        from siri.exchange import settlement

        with self._session_factory() as session:
            settlement.serialize(session)
            job = (
                session.scalars(
                    select(PoolJobRecord)
                    .options(joinedload(PoolJobRecord.units))
                    .where(PoolJobRecord.job_id == job_id)
                )
                .unique()
                .first()
            )
            if job is None:
                raise ValueError(f"Job '{job_id}' not found.")
            if job.requester_id != requester_id:
                raise PermissionError(
                    f"Only job requester '{job.requester_id}' may cancel job '{job_id}'."
                )

            old_state = job.state
            job.state = "Cancelled"
            job.unmet_requirement = reason
            job.updated_at = ts

            for unit in job.units:
                if unit.state not in {"Verified", "Split", "Cancelled"}:
                    paid = session.scalar(
                        select(CreditOrderRecord).where(CreditOrderRecord.unit_id == unit.unit_id)
                    )
                    if paid and paid.state == "funded":
                        if unit.state in {"Submitted", "Disputed"}:
                            raise PermissionError("Resolve submitted paid work before cancellation")
                        settlement.refund(
                            session,
                            paid,
                            {"cancelled_job": job_id, "requester": requester_id, "reason": reason},
                        )
                    u_old = unit.state
                    unit.state = "Cancelled"
                    unit.leased_device_id = None
                    unit.leased_owner_id = None
                    unit.lease_expires_at = None
                    unit.updated_at = ts
                    self._log(
                        session,
                        event_type="unit_cancelled",
                        authority=f"requester:{requester_id}",
                        job_id=job_id,
                        unit_id=unit.unit_id,
                        from_state=u_old,
                        to_state="Cancelled",
                        reason=reason,
                        now=ts,
                    )

            self._log(
                session,
                event_type="job_cancelled",
                authority=f"requester:{requester_id}",
                job_id=job_id,
                from_state=old_state,
                to_state="Cancelled",
                reason=reason,
                now=ts,
            )
            session.commit()
        return self.get_job_status(job_id)

    def get_job_status(self, job_id: str) -> JobStatusSnapshot:
        with self._session_factory() as session:
            job = session.scalars(
                select(PoolJobRecord)
                .options(joinedload(PoolJobRecord.units))
                .where(PoolJobRecord.job_id == job_id)
            ).unique().first()
            if job is None:
                raise ValueError(f"Job '{job_id}' not found.")

            leaf = [u for u in job.units if u.state != "Split"]
            return JobStatusSnapshot(
                job_id=job.job_id,
                state=cast(JobState, job.state),
                unmet_requirement=job.unmet_requirement,
                per_job_human_approvals=job.per_job_human_approvals,
                total_leaf_units=len(leaf),
                ready_units=sum(1 for u in leaf if u.state == "Ready"),
                leased_or_running_units=sum(1 for u in leaf if u.state in {"Leased", "Running"}),
                submitted_units=sum(1 for u in leaf if u.state == "Submitted"),
                verified_units=sum(1 for u in leaf if u.state == "Verified"),
                disputed_units=sum(1 for u in leaf if u.state == "Disputed"),
                held_units=sum(1 for u in leaf if u.state == "HeldForEvidence"),
            )

    def list_units(self, job_id: str) -> list[PoolUnitRecord]:
        with self._session_factory() as session:
            stmt = (
                select(PoolUnitRecord)
                .where(PoolUnitRecord.job_id == job_id)
                .order_by(PoolUnitRecord.created_at.asc(), PoolUnitRecord.unit_id.asc())
            )
            return list(session.scalars(stmt).all())

    def list_events(self, job_id: str | None = None) -> list[PoolEventRecord]:
        with self._session_factory() as session:
            stmt = select(PoolEventRecord).order_by(PoolEventRecord.id.asc())
            if job_id is not None:
                stmt = stmt.where(PoolEventRecord.job_id == job_id)
            return list(session.scalars(stmt).all())

    def renew_lease(
        self,
        *,
        unit_id: str,
        device_id: str,
        lease_generation: int,
        now: datetime | None = None,
    ) -> PoolUnitRecord:
        """Renew an active lease automatically if the worker is still enrolled and participating."""
        ts = now or utc_now()
        with self._session_factory() as session:
            unit = session.get(PoolUnitRecord, unit_id)
            device = session.get(PoolDeviceRecord, device_id)
            if unit is None or device is None:
                raise ValueError("Unknown unit_id or device_id.")
            if device.status != "enrolled" or not device.available:
                raise PermissionError(
                    f"Device '{device_id}' is not currently participating; lease renewal refused."
                )
            if (
                unit.state not in {"Leased", "Running"}
                or unit.leased_device_id != device_id
                or unit.lease_generation != lease_generation
            ):
                raise ValueError("Stale or mismatched lease generation.")
            if unit.lease_expires_at is not None and as_utc(unit.lease_expires_at) <= as_utc(ts):
                raise ValueError("Lease has already expired.")

            new_expiry = ts + timedelta(seconds=self.lease_ttl_seconds)
            unit.lease_expires_at = new_expiry
            unit.updated_at = ts
            self._log(
                session,
                event_type="lease_renewed",
                authority=f"worker:{device_id}",
                job_id=unit.job_id,
                unit_id=unit_id,
                device_id=device_id,
                from_state=unit.state,
                to_state=unit.state,
                policy_version=device.policy_version,
                details={
                    "lease_generation": lease_generation,
                    "lease_expires_at": new_expiry.isoformat(),
                },
                now=ts,
            )
            session.commit()
            session.refresh(unit)
            return unit

    @staticmethod
    def _device_to_view(device: PoolDeviceRecord) -> PoolDeviceView:
        return PoolDeviceView(
            device_id=device.device_id,
            owner_id=device.owner_id,
            hardware_class=cast(HardwareClass, device.hardware_class),
            status=cast(DeviceStatus, device.status),
            policy_version=device.policy_version,
            policy=StandingPolicy.model_validate(device.policy_json),
            available=device.available,
            offered_memory_gb=device.offered_memory_gb,
            max_concurrent_units=device.max_concurrent_units,
            can_verify=device.can_verify,
            stop_delay_ms=device.stop_delay_ms,
            updated_at=as_utc(device.updated_at).isoformat(),
        )

    @staticmethod
    def _unit_to_view(unit: PoolUnitRecord, job: PoolJobRecord) -> PoolUnitView:
        return PoolUnitView(
            unit_id=unit.unit_id,
            job_id=unit.job_id,
            parent_unit_id=unit.parent_unit_id,
            workload_class=job.workload_class,
            workload_version=job.workload_version,
            state=cast(UnitState, unit.state),
            required_memory_gb=unit.required_memory_gb,
            splittable=unit.splittable,
            priority=unit.priority,
            attempt=unit.attempt,
            lease_generation=unit.lease_generation,
            leased_device_id=unit.leased_device_id,
            leased_owner_id=unit.leased_owner_id,
            lease_expires_at=(
                as_utc(unit.lease_expires_at).isoformat()
                if unit.lease_expires_at is not None
                else None
            ),
            payload=dict(unit.payload_json),
            checkpoint=dict(unit.checkpoint_json) if unit.checkpoint_json is not None else None,
            submitted_result=(
                dict(unit.submitted_result_json)
                if unit.submitted_result_json is not None
                else None
            ),
            submitted_by_device_id=unit.submitted_by_device_id,
            submitted_by_owner_id=unit.submitted_by_owner_id,
            accepted_result=(
                dict(unit.accepted_result_json) if unit.accepted_result_json is not None else None
            ),
            verified_by_device_id=unit.verified_by_device_id,
            verified_by_owner_id=unit.verified_by_owner_id,
            disputes=list(unit.disputes_json),
            created_at=as_utc(unit.created_at).isoformat(),
            updated_at=as_utc(unit.updated_at).isoformat(),
        )

    @staticmethod
    def _event_to_view(event: PoolEventRecord) -> PoolEventView:
        return PoolEventView(
            id=event.id,
            event_id=event.event_id,
            job_id=event.job_id,
            unit_id=event.unit_id,
            device_id=event.device_id,
            event_type=event.event_type,
            from_state=event.from_state,
            to_state=event.to_state,
            authority=event.authority,
            policy_version=event.policy_version,
            reason=event.reason,
            details=dict(event.details_json),
            created_at=as_utc(event.created_at).isoformat(),
        )

    def poll_worker(
        self,
        *,
        device_id: str,
        available: bool | None = None,
        offered_memory_gb: float | None = None,
        max_concurrent_units: int | None = None,
        can_verify: bool | None = None,
        verification_limit: int = 20,
        now: datetime | None = None,
    ) -> WorkerPollResponse:
        """Update live offer if participating, reconcile scheduler, and return assigned work."""
        ts = now or utc_now()
        with self._session_factory() as session:
            device = session.get(PoolDeviceRecord, device_id)
            if device is None:
                raise ValueError(f"Device '{device_id}' is not enrolled.")
            if device.status == "withdrawn":
                return WorkerPollResponse(
                    device_id=device.device_id,
                    owner_id=device.owner_id,
                    available=False,
                    leased_units=[],
                    verifiable_units=[],
                    server_time=as_utc(ts).isoformat(),
                )

        if (
            available is not None
            or offered_memory_gb is not None
            or max_concurrent_units is not None
            or can_verify is not None
        ):
            with self._session_factory() as session:
                dev = session.get(PoolDeviceRecord, device_id)
                if dev is not None and dev.status == "enrolled":
                    self.update_offer(
                        device_id=device_id,
                        available=dev.available if available is None else available,
                        offered_memory_gb=offered_memory_gb,
                        max_concurrent_units=max_concurrent_units,
                        can_verify=can_verify,
                        now=ts,
                    )

        self.tick(now=ts)

        with self._session_factory() as session:
            device = session.get(PoolDeviceRecord, device_id)
            if device is None or device.status != "enrolled" or not device.available:
                owner = device.owner_id if device is not None else ""
                return WorkerPollResponse(
                    device_id=device_id,
                    owner_id=owner,
                    available=False,
                    leased_units=[],
                    verifiable_units=[],
                    server_time=as_utc(ts).isoformat(),
                )

            pol = StandingPolicy.model_validate(device.policy_json)

            leased_stmt = (
                select(PoolUnitRecord)
                .options(joinedload(PoolUnitRecord.job))
                .where(
                    PoolUnitRecord.leased_device_id == device_id,
                    PoolUnitRecord.state == "Leased",
                )
                .order_by(
                    PoolUnitRecord.priority.desc(),
                    PoolUnitRecord.created_at.asc(),
                    PoolUnitRecord.unit_id.asc(),
                )
            )
            leased_units = [
                self._unit_to_view(u, u.job)
                for u in session.scalars(leased_stmt).unique().all()
            ]

            verifiable_units: list[PoolUnitView] = []
            if device.can_verify and pol.allow_verification_role and verification_limit > 0:
                sub_stmt = (
                    select(PoolUnitRecord)
                    .options(joinedload(PoolUnitRecord.job))
                    .where(PoolUnitRecord.state == "Submitted")
                    .order_by(
                        PoolUnitRecord.priority.desc(),
                        PoolUnitRecord.created_at.asc(),
                        PoolUnitRecord.unit_id.asc(),
                    )
                )
                from siri.exchange.settlement import get_quote

                assigned = {
                    row.unit_id: get_quote(row).order.reviewer
                    for row in session.scalars(
                        select(CreditOrderRecord).where(
                            CreditOrderRecord.unit_id.is_not(None),
                            CreditOrderRecord.state == "funded",
                        )
                    )
                }
                for u in session.scalars(sub_stmt).unique().all():
                    if assigned.get(u.unit_id, device.owner_id) != device.owner_id:
                        continue
                    if u.submitted_by_owner_id == device.owner_id:
                        continue
                    if u.job.workload_class not in pol.allowed_workload_classes:
                        continue
                    verifiable_units.append(self._unit_to_view(u, u.job))
                    if len(verifiable_units) >= verification_limit:
                        break

            return WorkerPollResponse(
                device_id=device.device_id,
                owner_id=device.owner_id,
                available=device.available,
                leased_units=leased_units,
                verifiable_units=verifiable_units,
                server_time=as_utc(ts).isoformat(),
            )

    def list_jobs(self) -> list[JobStatusSnapshot]:
        """List status snapshots for all persisted cooperative jobs."""
        with self._session_factory() as session:
            jobs = list(
                session.scalars(
                    select(PoolJobRecord)
                    .options(joinedload(PoolJobRecord.units))
                    .order_by(PoolJobRecord.created_at.desc(), PoolJobRecord.job_id.asc())
                )
                .unique()
                .all()
            )
            snapshots: list[JobStatusSnapshot] = []
            for job in jobs:
                leaf = [u for u in job.units if u.state != "Split"]
                snapshots.append(
                    JobStatusSnapshot(
                        job_id=job.job_id,
                        state=cast(JobState, job.state),
                        unmet_requirement=job.unmet_requirement,
                        per_job_human_approvals=job.per_job_human_approvals,
                        total_leaf_units=len(leaf),
                        ready_units=sum(1 for u in leaf if u.state == "Ready"),
                        leased_or_running_units=sum(
                            1 for u in leaf if u.state in {"Leased", "Running"}
                        ),
                        submitted_units=sum(1 for u in leaf if u.state == "Submitted"),
                        verified_units=sum(1 for u in leaf if u.state == "Verified"),
                        disputed_units=sum(1 for u in leaf if u.state == "Disputed"),
                        held_units=sum(1 for u in leaf if u.state == "HeldForEvidence"),
                    )
                )
            return snapshots

    def list_devices(self) -> list[PoolDeviceView]:
        """List all enrolled and withdrawn devices in the pool."""
        with self._session_factory() as session:
            devices = list(
                session.scalars(
                    select(PoolDeviceRecord).order_by(PoolDeviceRecord.device_id.asc())
                ).all()
            )
            return [self._device_to_view(d) for d in devices]

    def list_unit_views(self, job_id: str) -> list[PoolUnitView]:
        """List serializable unit snapshots for a job."""
        with self._session_factory() as session:
            job = session.get(PoolJobRecord, job_id)
            if job is None:
                raise ValueError(f"Job '{job_id}' not found.")
            stmt = (
                select(PoolUnitRecord)
                .where(PoolUnitRecord.job_id == job_id)
                .order_by(PoolUnitRecord.created_at.asc(), PoolUnitRecord.unit_id.asc())
            )
            return [self._unit_to_view(u, job) for u in session.scalars(stmt).all()]

    def list_event_views(self, job_id: str | None = None) -> list[PoolEventView]:
        """List serializable immutable audit events for deterministic replay."""
        return [self._event_to_view(e) for e in self.list_events(job_id=job_id)]

    def export_job_record(self, job_id: str) -> PoolJobExport:
        """Build a deterministic, SHA-256-fingerprinted export bundle for a job."""
        with self._session_factory() as session:
            job = (
                session.scalars(
                    select(PoolJobRecord)
                    .options(joinedload(PoolJobRecord.units))
                    .where(PoolJobRecord.job_id == job_id)
                )
                .unique()
                .first()
            )
            if job is None:
                raise ValueError(f"Job '{job_id}' not found.")

            leaf = [u for u in job.units if u.state != "Split"]
            status = JobStatusSnapshot(
                job_id=job.job_id,
                state=cast(JobState, job.state),
                unmet_requirement=job.unmet_requirement,
                per_job_human_approvals=job.per_job_human_approvals,
                total_leaf_units=len(leaf),
                ready_units=sum(1 for u in leaf if u.state == "Ready"),
                leased_or_running_units=sum(
                    1 for u in leaf if u.state in {"Leased", "Running"}
                ),
                submitted_units=sum(1 for u in leaf if u.state == "Submitted"),
                verified_units=sum(1 for u in leaf if u.state == "Verified"),
                disputed_units=sum(1 for u in leaf if u.state == "Disputed"),
                held_units=sum(1 for u in leaf if u.state == "HeldForEvidence"),
            )
            sorted_units = sorted(
                job.units, key=lambda u: (as_utc(u.created_at), u.unit_id)
            )
            unit_views = [self._unit_to_view(u, job) for u in sorted_units]
            event_stmt = (
                select(PoolEventRecord)
                .where(PoolEventRecord.job_id == job_id)
                .order_by(PoolEventRecord.id.asc())
            )
            event_views = [self._event_to_view(e) for e in session.scalars(event_stmt).all()]

            body: dict[str, Any] = {
                "job_id": job.job_id,
                "requester_id": job.requester_id,
                "origin_device_id": job.origin_device_id,
                "workload_class": job.workload_class,
                "workload_version": job.workload_version,
                "goal": job.goal,
                "completion_condition": job.completion_condition,
                "required_independent_evidence": job.required_independent_evidence,
                "status": status.model_dump(),
                "created_at": as_utc(job.created_at).isoformat(),
                "updated_at": as_utc(job.updated_at).isoformat(),
                "units": [u.model_dump() for u in unit_views],
                "events": [e.model_dump() for e in event_views],
            }
            canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
            digest = sha256_bytes(canonical)
            return PoolJobExport(
                job_id=job.job_id,
                requester_id=job.requester_id,
                origin_device_id=job.origin_device_id,
                workload_class=job.workload_class,
                workload_version=job.workload_version,
                goal=job.goal,
                completion_condition=job.completion_condition,
                required_independent_evidence=job.required_independent_evidence,
                status=status,
                created_at=as_utc(job.created_at).isoformat(),
                updated_at=as_utc(job.updated_at).isoformat(),
                units=unit_views,
                events=event_views,
                export_sha256=digest,
            )
