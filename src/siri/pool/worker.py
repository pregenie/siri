"""Live local PoolWorker and HTTP client for two-owner cooperative compute pools."""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Protocol

import httpx
from pydantic import BaseModel, Field

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.pool.energy import EnergyProbe, UnknownEnergyProbe
from siri.pool.schema import (
    EvidenceVerdict,
    HardwareClass,
    JobStatusSnapshot,
    PoolDeviceView,
    PoolEventView,
    PoolJobExport,
    PoolUnitView,
    StandingPolicy,
    UnitSpec,
    VerificationDecision,
    WorkerPollResponse,
    WorkerTickSummary,
    WorkerWithdrawalReport,
)
from siri.pool.telemetry import PoolJobTelemetry, QuarterEndDecisionSummary

if TYPE_CHECKING:
    from siri.node.schema import DeviceConditionSnapshot


class PoolClientError(RuntimeError):
    """HTTP error raised when communicating with a SIRI pool coordinator."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"Pool coordinator HTTP {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


class UnitMemoryExhausted(Exception):
    """Signal raised by a unit executor when local memory is insufficient for a leased unit."""

    def __init__(
        self,
        observed_required_memory_gb: float,
        split_payloads: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(f"Unit exhausted memory (required >= {observed_required_memory_gb} GB).")
        self.observed_required_memory_gb = observed_required_memory_gb
        self.split_payloads = split_payloads


class UnitInterruptedByWithdrawal(Exception):
    """Signal raised when a device owner withdraws locally mid-unit."""


class WorkerConfig(BaseModel):
    """Local configuration and standing participation constraints for a PoolWorker."""

    device_id: str
    owner_id: str
    hardware_class: HardwareClass = "laptop"
    policy: StandingPolicy = Field(default_factory=StandingPolicy)
    offered_memory_gb: float = Field(default=4.0, gt=0.0)
    max_concurrent_units: int = Field(default=1, ge=0)
    can_verify: bool = True
    require_idle: bool = False
    require_plugged_in: bool = False
    require_wifi: bool = True
    min_free_ram_gb: float = Field(default=1.0, gt=0.0)
    poll_interval_s: float = Field(default=1.0, gt=0.0)
    heartbeat_interval_s: float = Field(default=30.0, gt=0.0)
    verification_batch_limit: int = Field(default=20, ge=0)
    coordinator_url: str = "http://127.0.0.1:8420"
    auth_token: str | None = None


class _HttpResponseLike(Protocol):
    @property
    def status_code(self) -> int: ...

    @property
    def content(self) -> bytes: ...

    @property
    def text(self) -> str: ...

    def json(self) -> Any: ...


class _HttpClientLike(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        content: bytes | None = None,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> _HttpResponseLike: ...

    def close(self) -> None: ...


class PoolCoordinatorClient:
    """Typed HTTP client for SIRI's two-owner cooperative pool protocol."""

    def __init__(
        self,
        coordinator_url: str = "http://127.0.0.1:8420",
        *,
        auth_token: str | None = None,
        timeout_s: float = 15.0,
        client: _HttpClientLike | None = None,
        signer: Ed25519KeyPair | None = None,
    ) -> None:
        self.coordinator_url = coordinator_url.rstrip("/")
        self.auth_token = auth_token
        self.signer = signer
        self._owns_client = client is None
        headers: dict[str, str] = {}
        if auth_token:
            headers["X-SIRI-Phone-Token"] = auth_token
        from siri.node.network import in_process

        self._client: _HttpClientLike = (
            in_process(client)
            if client is not None
            else httpx.Client(
                base_url=self.coordinator_url,
                trust_env=False,
                headers=headers,
                timeout=timeout_s,
            )
        )
        self.total_bytes_sent: int = 0
        self.total_bytes_received: int = 0

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _headers(self) -> dict[str, str]:
        from siri.node.network import external_session

        if self._owns_client:
            return external_session(self.coordinator_url, token=self.auth_token or "")
        if self.auth_token:
            return {"X-SIRI-Phone-Token": self.auth_token}
        return {}

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> Any:
        raw_body = (
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
            if payload is not None
            else b""
        )
        self.total_bytes_sent += len(raw_body)
        headers = self._headers()
        if payload is not None:
            headers["Content-Type"] = "application/json"

        resp = self._client.request(
            method,
            path,
            content=raw_body if payload is not None else None,
            params=params,
            headers=headers,
        )
        self.total_bytes_received += len(resp.content)
        if resp.status_code >= 400:
            detail: str
            try:
                err_json = resp.json()
                detail = str(err_json.get("detail", resp.text))
            except Exception:
                detail = resp.text
            raise PoolClientError(resp.status_code, detail)
        return resp.json()

    def _signed(self, action: str, body: dict[str, Any]) -> dict[str, Any]:
        if self.signer is None:
            return body
        envelope = self.signer.sign_payload({"action": action, "request": body})
        return {**body, "authorization": envelope.model_dump(mode="json")}

    def enroll_device(
        self,
        *,
        device_id: str,
        owner_id: str,
        hardware_class: HardwareClass = "laptop",
        policy: StandingPolicy | None = None,
        available: bool = True,
        offered_memory_gb: float = 4.0,
        max_concurrent_units: int = 1,
        can_verify: bool = True,
    ) -> PoolDeviceView:
        data = self._request_json(
            "POST",
            "/api/pool/devices/enroll",
            payload=self._signed(
                "enroll_device",
                {
                    "device_id": device_id,
                    "owner_id": owner_id,
                    "hardware_class": hardware_class,
                    "policy": (policy or StandingPolicy()).model_dump(),
                    "available": available,
                    "offered_memory_gb": float(offered_memory_gb),
                    "max_concurrent_units": max_concurrent_units,
                    "can_verify": can_verify,
                },
            ),
        )
        return PoolDeviceView.model_validate(data)

    def update_offer(
        self,
        *,
        device_id: str,
        available: bool,
        offered_memory_gb: float | None = None,
        max_concurrent_units: int | None = None,
        can_verify: bool | None = None,
        run_tick: bool = True,
    ) -> PoolDeviceView:
        body: dict[str, Any] = {"available": available, "run_tick": run_tick}
        if offered_memory_gb is not None:
            body["offered_memory_gb"] = offered_memory_gb
        if max_concurrent_units is not None:
            body["max_concurrent_units"] = max_concurrent_units
        if can_verify is not None:
            body["can_verify"] = can_verify
        data = self._request_json("POST", f"/api/pool/devices/{device_id}/offer", payload=body)
        return PoolDeviceView.model_validate(data)

    def withdraw_device(
        self,
        *,
        device_id: str,
        reason: str = "owner_withdrew",
        stop_delay_ms: float = 0.0,
    ) -> list[str]:
        data = self._request_json(
            "POST",
            f"/api/pool/devices/{device_id}/withdraw",
            payload={"reason": reason, "stop_delay_ms": stop_delay_ms},
        )
        return [str(u) for u in data.get("requeued_units", [])]

    def add_evidence(
        self,
        *,
        evidence_id: str,
        workload_version: str,
        origin_source_id: str,
        reporter_id: str,
        verdict: EvidenceVerdict = "approved",
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "evidence_id": evidence_id,
            "workload_version": workload_version,
            "origin_source_id": origin_source_id,
            "reporter_id": reporter_id,
            "verdict": verdict,
        }
        body["expires_at"] = expires_at
        res = self._request_json(
            "POST", "/api/pool/evidence", payload=self._signed("report_evidence", body)
        )
        return dict(res)

    def revoke_evidence(self, *, evidence_id: str, authority: str) -> dict[str, Any]:
        res = self._request_json(
            "POST",
            f"/api/pool/evidence/{evidence_id}/revoke",
            payload={"authority": authority},
        )
        return dict(res)

    def submit_job(
        self,
        *,
        job_id: str,
        submitter_id: str,
        workload_class: str = "public_truth_eval",
        workload_version: str = "v1",
        goal: str | None = None,
        completion_condition: str = "All leaf units independently verified.",
        units: Sequence[str] | None = None,
        unit_specs: Sequence[UnitSpec] | None = None,
        required_memory_gb: float = 4.0,
        required_independent_evidence: int = 0,
        priority: int = 0,
        origin_device_id: str | None = None,
    ) -> JobStatusSnapshot:
        body: dict[str, Any] = {
            "job_id": job_id,
            "submitter_id": submitter_id,
            "origin_device_id": origin_device_id or submitter_id,
            "workload_class": workload_class,
            "workload_version": workload_version,
            "goal": goal or f"Cooperative {workload_class} job",
            "completion_condition": completion_condition,
            "required_memory_gb": required_memory_gb,
            "required_independent_evidence": required_independent_evidence,
            "priority": priority,
        }
        if unit_specs is not None:
            body["unit_specs"] = [u.model_dump() for u in unit_specs]
        elif units is not None:
            body["units"] = list(units)
        data = self._request_json("POST", "/api/pool/submit", payload=body)
        return JobStatusSnapshot.model_validate(data)

    def get_job_status(self, job_id: str) -> JobStatusSnapshot:
        data = self._request_json("GET", f"/api/pool/jobs/{job_id}")
        return JobStatusSnapshot.model_validate(data)

    def list_jobs(self) -> list[JobStatusSnapshot]:
        data = self._request_json("GET", "/api/pool/jobs")
        return [JobStatusSnapshot.model_validate(item) for item in data]

    def list_units(self, job_id: str) -> list[PoolUnitView]:
        data = self._request_json("GET", f"/api/pool/jobs/{job_id}/units")
        return [PoolUnitView.model_validate(item) for item in data]

    def cancel_job(
        self,
        *,
        job_id: str,
        requester_id: str,
        reason: str = "requester_cancelled",
    ) -> JobStatusSnapshot:
        data = self._request_json(
            "POST",
            f"/api/pool/jobs/{job_id}/cancel",
            payload={"requester_id": requester_id, "reason": reason},
        )
        return JobStatusSnapshot.model_validate(data)

    def export_job(self, job_id: str) -> PoolJobExport:
        data = self._request_json("GET", f"/api/pool/jobs/{job_id}/export")
        return PoolJobExport.model_validate(data)

    def get_job_telemetry(
        self,
        job_id: str,
        *,
        bytes_sent: int | None = None,
        bytes_received: int | None = None,
        energy_wh: float | None = None,
        hosting_cost_usd: float | None = None,
        electricity_cost_usd: float | None = None,
    ) -> PoolJobTelemetry:
        params: dict[str, str] = {}
        if bytes_sent is not None:
            params["bytes_sent"] = str(bytes_sent)
        if bytes_received is not None:
            params["bytes_received"] = str(bytes_received)
        if energy_wh is not None:
            params["energy_wh"] = str(energy_wh)
        if hosting_cost_usd is not None:
            params["hosting_cost_usd"] = str(hosting_cost_usd)
        if electricity_cost_usd is not None:
            params["electricity_cost_usd"] = str(electricity_cost_usd)
        data = self._request_json(
            "GET",
            f"/api/pool/jobs/{job_id}/telemetry",
            params=params or None,
        )
        return PoolJobTelemetry.model_validate(data)

    def get_pool_telemetry_summary(self) -> QuarterEndDecisionSummary:
        data = self._request_json("GET", "/api/pool/telemetry/summary")
        return QuarterEndDecisionSummary.model_validate(data)

    def list_devices(self) -> list[PoolDeviceView]:
        data = self._request_json("GET", "/api/pool/devices")
        return [PoolDeviceView.model_validate(item) for item in data]

    def list_events(self, job_id: str | None = None) -> list[PoolEventView]:
        params = {"job_id": job_id} if job_id is not None else None
        data = self._request_json("GET", "/api/pool/events", params=params)
        return [PoolEventView.model_validate(item) for item in data]

    def tick(self) -> list[str]:
        data = self._request_json("POST", "/api/pool/tick", payload={})
        return [str(u) for u in data.get("leased_units", [])]

    def poll_worker(
        self,
        *,
        device_id: str,
        available: bool | None = None,
        offered_memory_gb: float | None = None,
        max_concurrent_units: int | None = None,
        can_verify: bool | None = None,
        verification_limit: int = 20,
    ) -> WorkerPollResponse:
        body: dict[str, Any] = {"verification_limit": verification_limit}
        if available is not None:
            body["available"] = available
        if offered_memory_gb is not None:
            body["offered_memory_gb"] = offered_memory_gb
        if max_concurrent_units is not None:
            body["max_concurrent_units"] = max_concurrent_units
        if can_verify is not None:
            body["can_verify"] = can_verify
        data = self._request_json("POST", f"/api/pool/workers/{device_id}/poll", payload=body)
        return WorkerPollResponse.model_validate(data)

    def start_unit(self, *, unit_id: str, device_id: str, lease_generation: int) -> dict[str, Any]:
        res = self._request_json(
            "POST",
            f"/api/pool/units/{unit_id}/start",
            payload={"device_id": device_id, "lease_generation": lease_generation},
        )
        return dict(res)

    def heartbeat_unit(
        self, *, unit_id: str, device_id: str, lease_generation: int
    ) -> dict[str, Any]:
        res = self._request_json(
            "POST",
            f"/api/pool/units/{unit_id}/heartbeat",
            payload={"device_id": device_id, "lease_generation": lease_generation},
        )
        return dict(res)

    def save_checkpoint(
        self,
        *,
        unit_id: str,
        device_id: str,
        lease_generation: int,
        checkpoint: dict[str, Any],
    ) -> dict[str, Any]:
        res = self._request_json(
            "POST",
            f"/api/pool/units/{unit_id}/checkpoint",
            payload={
                "device_id": device_id,
                "lease_generation": lease_generation,
                "checkpoint": checkpoint,
            },
        )
        return dict(res)

    def report_oom(
        self,
        *,
        unit_id: str,
        device_id: str,
        lease_generation: int,
        observed_required_memory_gb: float,
        split_payloads: Sequence[dict[str, Any]] | None = None,
    ) -> list[str]:
        body: dict[str, Any] = {
            "device_id": device_id,
            "lease_generation": lease_generation,
            "observed_required_memory_gb": observed_required_memory_gb,
        }
        if split_payloads is not None:
            body["split_payloads"] = list(split_payloads)
        res = self._request_json("POST", f"/api/pool/units/{unit_id}/oom", payload=body)
        return [str(u) for u in res.get("created_units", [])]

    def submit_result(
        self,
        *,
        unit_id: str,
        device_id: str,
        lease_generation: int,
        result_payload: dict[str, Any],
    ) -> str:
        res = self._request_json(
            "POST",
            f"/api/pool/units/{unit_id}/submit-result",
            payload={
                "device_id": device_id,
                "lease_generation": lease_generation,
                "result_payload": result_payload,
            },
        )
        return str(res.get("outcome", ""))

    def verify_unit(
        self,
        *,
        unit_id: str,
        verifier_device_id: str,
        accepted: bool,
        observed_payload: dict[str, Any] | None = None,
        notes: str = "",
    ) -> str:
        res = self._request_json(
            "POST",
            f"/api/pool/units/{unit_id}/verify",
            payload={
                "verifier_device_id": verifier_device_id,
                "accepted": accepted,
                "observed_payload": observed_payload,
                "notes": notes,
            },
        )
        return str(res.get("outcome", ""))


class UnitExecutionContext:
    """Handle passed to a unit executor for cancellation checks, heartbeats, and checkpoints."""

    def __init__(
        self,
        *,
        unit: PoolUnitView,
        client: PoolCoordinatorClient,
        device_id: str,
        withdraw_event: threading.Event,
    ) -> None:
        self.unit = unit
        self._client = client
        self._device_id = device_id
        self._withdraw_event = withdraw_event

    def is_cancelled(self) -> bool:
        """Return True as soon as the device owner withdraws locally."""
        return self._withdraw_event.is_set()

    def check_cancelled(self) -> None:
        """Raise UnitInterruptedByWithdrawal if the owner has withdrawn."""
        if self._withdraw_event.is_set():
            raise UnitInterruptedByWithdrawal("Device owner withdrew locally.")

    def heartbeat(self) -> dict[str, Any]:
        """Renew the unit's active lease on the coordinator if still participating."""
        self.check_cancelled()
        return self._client.heartbeat_unit(
            unit_id=self.unit.unit_id,
            device_id=self._device_id,
            lease_generation=self.unit.lease_generation,
        )

    def save_checkpoint(self, checkpoint: dict[str, Any]) -> None:
        """Persist a resumable checkpoint for this in-flight work unit."""
        self.check_cancelled()
        self._client.save_checkpoint(
            unit_id=self.unit.unit_id,
            device_id=self._device_id,
            lease_generation=self.unit.lease_generation,
            checkpoint=checkpoint,
        )


UnitExecutor = Callable[[PoolUnitView, UnitExecutionContext], dict[str, Any]]
UnitVerifier = Callable[[PoolUnitView], VerificationDecision]


class PoolWorker:
    """Local device worker enforcing standing policy, lease heartbeats, and bounded withdrawal.

    Only this worker may start a leased unit on its device, and it serializes the final
    standing-policy check and start transition with local withdrawal via `_control_lock`.
    """

    def __init__(
        self,
        *,
        config: WorkerConfig,
        client: PoolCoordinatorClient | None = None,
        unit_executor: UnitExecutor | None = None,
        unit_verifier: UnitVerifier | None = None,
        condition_probe: Callable[[], DeviceConditionSnapshot] | None = None,
        energy_probe: EnergyProbe | None = None,
    ) -> None:
        self.config = config
        self.client = client or PoolCoordinatorClient(
            coordinator_url=config.coordinator_url,
            auth_token=config.auth_token,
        )
        self.unit_executor = unit_executor
        self.unit_verifier = unit_verifier
        self.energy_probe: EnergyProbe = energy_probe or UnknownEnergyProbe()
        if condition_probe is None:
            from siri.node.daemon import probe_live_host_conditions

            self.condition_probe: Callable[[], DeviceConditionSnapshot] = probe_live_host_conditions
        else:
            self.condition_probe = condition_probe

        self._control_lock = threading.Lock()
        self._withdraw_event = threading.Event()
        self._unit_idle_event = threading.Event()
        self._unit_idle_event.set()
        self._withdrawn = False
        self._paused = False
        self._running_loop = False
        self._bg_task: asyncio.Task[None] | None = None

        self.total_units_executed = 0
        self.total_units_verified = 0
        self.total_measured_energy_wh: float = 0.0
        self.measured_energy_units: int = 0
        self.last_stop_delay_ms: float | None = None

    @property
    def is_withdrawn(self) -> bool:
        return self._withdrawn

    @property
    def is_paused(self) -> bool:
        return self._paused

    def check_local_conditions(self) -> tuple[bool, DeviceConditionSnapshot]:
        """Evaluate current host AC power, Wi-Fi, idle, and RAM against local standing terms."""
        snap = self.condition_probe()
        ok = True
        if self.config.require_idle and not snap.is_idle:
            ok = False
        if self.config.require_plugged_in and not snap.is_plugged_in:
            ok = False
        if self.config.require_wifi and not snap.is_on_wifi:
            ok = False
        if snap.available_ram_gb < self.config.min_free_ram_gb:
            ok = False
        return ok, snap

    def _effective_memory_gb(self, snap: DeviceConditionSnapshot) -> float:
        return min(
            self.config.offered_memory_gb,
            self.config.policy.max_memory_gb,
            snap.available_ram_gb,
        )

    def enroll(self) -> PoolDeviceView:
        """Enroll (or re-enroll) this device once under its standing contribution policy."""
        with self._control_lock:
            self._withdrawn = False
            self._withdraw_event.clear()
            cond_ok, snap = self.check_local_conditions()
            available = cond_ok and not self._paused
            return self.client.enroll_device(
                device_id=self.config.device_id,
                owner_id=self.config.owner_id,
                hardware_class=self.config.hardware_class,
                policy=self.config.policy,
                available=available,
                offered_memory_gb=self._effective_memory_gb(snap),
                max_concurrent_units=self.config.max_concurrent_units,
                can_verify=self.config.can_verify and self.config.policy.allow_verification_role,
            )

    def pause(self) -> PoolDeviceView | None:
        """Temporarily stop advertising availability without revoking standing enrollment."""
        with self._control_lock:
            self._paused = True
            if self._withdrawn:
                return None
            return self.client.update_offer(
                device_id=self.config.device_id,
                available=False,
                run_tick=False,
            )

    def resume(self) -> PoolDeviceView | None:
        """Resume advertising availability when local conditions are satisfied."""
        with self._control_lock:
            self._paused = False
            if self._withdrawn:
                return None
            cond_ok, snap = self.check_local_conditions()
            return self.client.update_offer(
                device_id=self.config.device_id,
                available=cond_ok,
                offered_memory_gb=self._effective_memory_gb(snap),
                run_tick=True,
            )

    def withdraw(
        self,
        *,
        reason: str = "owner_withdrew",
        timeout_s: float | None = None,
    ) -> WorkerWithdrawalReport:
        """Locally enforce withdrawal: halt dispatch, stop in-flight work, measure stop delay."""
        t0 = time.monotonic()
        with self._control_lock:
            self._withdrawn = True
            self._withdraw_event.set()

        wait_limit = (
            timeout_s if timeout_s is not None else self.config.policy.max_stop_delay_ms / 1000.0
        )
        self._unit_idle_event.wait(timeout=max(0.05, wait_limit))
        stop_delay_ms = round((time.monotonic() - t0) * 1000.0, 3)
        self.last_stop_delay_ms = stop_delay_ms

        requeued = self.client.withdraw_device(
            device_id=self.config.device_id,
            reason=reason,
            stop_delay_ms=stop_delay_ms,
        )
        return WorkerWithdrawalReport(
            device_id=self.config.device_id,
            owner_id=self.config.owner_id,
            stop_delay_ms=stop_delay_ms,
            within_policy_bound=stop_delay_ms <= self.config.policy.max_stop_delay_ms,
            requeued_units=requeued,
            reason=reason,
        )

    def _can_locally_start_unit(self, unit: PoolUnitView, snap: DeviceConditionSnapshot) -> bool:
        if self._withdrawn or self._paused:
            return False
        if unit.workload_class not in self.config.policy.allowed_workload_classes:
            return False
        return unit.required_memory_gb <= self._effective_memory_gb(snap)

    def _execute_leased_unit(self, unit: PoolUnitView) -> str:
        """Serialize final policy check and start with withdrawal, then run with heartbeats."""
        if self.unit_executor is None:
            return "skipped_no_executor"

        with self._control_lock:
            cond_ok, snap = self.check_local_conditions()
            if not cond_ok or not self._can_locally_start_unit(unit, snap):
                return "blocked_local_policy"
            try:
                self.client.start_unit(
                    unit_id=unit.unit_id,
                    device_id=self.config.device_id,
                    lease_generation=unit.lease_generation,
                )
            except PoolClientError:
                return "start_rejected"
            self._unit_idle_event.clear()

        ctx = UnitExecutionContext(
            unit=unit,
            client=self.client,
            device_id=self.config.device_id,
            withdraw_event=self._withdraw_event,
        )
        unit_done = threading.Event()

        def _heartbeat_loop() -> None:
            while not unit_done.wait(timeout=self.config.heartbeat_interval_s):
                if self._withdraw_event.is_set():
                    return
                with contextlib.suppress(PoolClientError, UnitInterruptedByWithdrawal):
                    ctx.heartbeat()

        hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
        hb_thread.start()
        energy_window = self.energy_probe.start_window()

        try:
            raw_result = self.unit_executor(unit, ctx)
            energy_reading = self.energy_probe.finish_window(energy_window)
            if self._withdraw_event.is_set():
                return "interrupted"
            result_payload = dict(raw_result)
            result_payload.setdefault("energy_measurement", energy_reading.model_dump())
            if energy_reading.measured and energy_reading.energy_wh is not None:
                self.total_measured_energy_wh = round(
                    self.total_measured_energy_wh + energy_reading.energy_wh, 8
                )
                self.measured_energy_units += 1
            self.client.submit_result(
                unit_id=unit.unit_id,
                device_id=self.config.device_id,
                lease_generation=unit.lease_generation,
                result_payload=result_payload,
            )
            self.total_units_executed += 1
            return "executed"
        except UnitInterruptedByWithdrawal:
            return "interrupted"
        except UnitMemoryExhausted as exc:
            self.client.report_oom(
                unit_id=unit.unit_id,
                device_id=self.config.device_id,
                lease_generation=unit.lease_generation,
                observed_required_memory_gb=exc.observed_required_memory_gb,
                split_payloads=exc.split_payloads,
            )
            return "oom"
        finally:
            unit_done.set()
            hb_thread.join(timeout=1.0)
            self._unit_idle_event.set()

    def run_once(self) -> WorkerTickSummary:
        """Execute one deterministic poll -> execute -> verify cycle under standing policy."""
        sent_before = self.client.total_bytes_sent
        recv_before = self.client.total_bytes_received
        energy_before = self.total_measured_energy_wh
        energy_units_before = self.measured_energy_units

        if self._withdrawn:
            return WorkerTickSummary(
                device_id=self.config.device_id,
                available=False,
                conditions_satisfied=False,
                bytes_sent=0,
                bytes_received=0,
                energy_wh=None,
            )

        cond_ok, snap = self.check_local_conditions()
        available = cond_ok and not self._paused

        poll = self.client.poll_worker(
            device_id=self.config.device_id,
            available=available,
            offered_memory_gb=self._effective_memory_gb(snap),
            max_concurrent_units=self.config.max_concurrent_units,
            can_verify=self.config.can_verify and self.config.policy.allow_verification_role,
            verification_limit=(
                self.config.verification_batch_limit
                if (available and self.unit_verifier is not None)
                else 0
            ),
        )

        executed = 0
        verified = 0
        oom_count = 0
        interrupted = 0

        if poll.available and not self._withdrawn:
            for unit in poll.leased_units:
                if self._withdrawn or self._paused:
                    break
                outcome = self._execute_leased_unit(unit)
                if outcome == "executed":
                    executed += 1
                elif outcome == "oom":
                    oom_count += 1
                elif outcome == "interrupted":
                    interrupted += 1

            if (
                self.unit_verifier is not None
                and self.config.can_verify
                and self.config.policy.allow_verification_role
            ):
                for vunit in poll.verifiable_units:
                    if self._withdrawn or self._paused:
                        break
                    # Enforce owner-independence locally as well as on the coordinator
                    if vunit.submitted_by_owner_id == self.config.owner_id:
                        continue
                    decision = self.unit_verifier(vunit)
                    if self._withdraw_event.is_set():
                        break
                    self.client.verify_unit(
                        unit_id=vunit.unit_id,
                        verifier_device_id=self.config.device_id,
                        accepted=decision.accepted,
                        observed_payload=decision.observed_payload,
                        notes=decision.notes,
                    )
                    verified += 1
                    self.total_units_verified += 1

        tick_energy_wh: float | None = None
        if self.measured_energy_units > energy_units_before:
            tick_energy_wh = round(max(0.0, self.total_measured_energy_wh - energy_before), 8)

        return WorkerTickSummary(
            device_id=self.config.device_id,
            available=poll.available,
            conditions_satisfied=cond_ok,
            units_executed=executed,
            units_verified=verified,
            units_oom=oom_count,
            units_interrupted=interrupted,
            bytes_sent=self.client.total_bytes_sent - sent_before,
            bytes_received=self.client.total_bytes_received - recv_before,
            energy_wh=tick_energy_wh,
        )

    async def start_background(self) -> None:
        """Start an async polling loop executing work whenever standing conditions allow."""
        if self._running_loop:
            return
        self._running_loop = True
        self._bg_task = asyncio.create_task(self._bg_loop())

    async def _bg_loop(self) -> None:
        while self._running_loop and not self._withdrawn:
            await asyncio.to_thread(self.run_once)
            await asyncio.sleep(self.config.poll_interval_s)

    async def stop_background(self) -> None:
        """Stop the background polling loop cleanly."""
        self._running_loop = False
        if self._bg_task is not None:
            self._bg_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._bg_task
            self._bg_task = None
