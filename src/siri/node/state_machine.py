"""Durable Zero-Setup Node Onboarding State Machine + Bounded Formal Model Check."""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Callable, Hashable, Sequence
from pathlib import Path
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.eval.dataset import load_benchmark
from siri.eval.runner import EvalRunner
from siri.inference.base import InferenceBackend
from siri.inference.mock import MockBackend
from siri.inference.ollama import OllamaBackend
from siri.inference.openai_compat import OpenAICompatBackend
from siri.node.installer import ensure_ollama_running, resolve_and_pull_ollama_model
from siri.node.platforms import PlatformRegistry, probe_local_platform
from siri.node.schema import (
    ConclusiveSetupReport,
    DeviceConditionSnapshot,
    NodeState,
    NodeStatusSnapshot,
    OptInContract,
    PlatformProbe,
    ProvisioningPlan,
)
from siri.node.verifier import DeviceSetupVerifier
from siri.pool.state_machine import PoolScheduler
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import utc_now
from siri.specialization.protocols import load_protocol
from siri.storage.database import create_session_factory
from siri.storage.models import NodeEventRecord, NodeInstanceRecord
from siri.storage.repository import SiriRepository

DEFAULT_BASELINE_SUITES: tuple[str, ...] = (
    "truth_v1",
    "truth_evidence_v1",
    "trust_v1",
    "physical_obs_v1",
    "economics_v1",
)


class NodeOnboardingMachine:
    """State-machine controller driving zero-setup opt-in, provisioning, verification & pause."""

    def __init__(
        self,
        *,
        database_url: str,
        registry: PlatformRegistry | None = None,
        models_yaml_path: Path = Path("configs/models.yaml"),
    ) -> None:
        self.database_url = database_url
        self.registry = registry or PlatformRegistry()
        self.models_yaml_path = models_yaml_path
        self._session_factory: sessionmaker[Session] = create_session_factory(database_url)
        self._verifier = DeviceSetupVerifier()

    def _log(
        self,
        session: Session,
        *,
        node_id: str,
        event_type: str,
        from_state: str | None,
        to_state: NodeState,
        reason: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        session.add(
            NodeEventRecord(
                event_id=f"nev-{uuid.uuid4().hex[:12]}",
                node_id=node_id,
                event_type=event_type,
                from_state=from_state,
                to_state=to_state,
                reason=reason,
                details_json=details or {},
                created_at=utc_now(),
            )
        )

    def _set_state(
        self,
        session: Session,
        rec: NodeInstanceRecord,
        *,
        to_state: NodeState,
        event_type: str,
        reason: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        prev = rec.state
        rec.state = to_state
        rec.updated_at = utc_now()
        self._log(
            session,
            node_id=rec.node_id,
            event_type=event_type,
            from_state=prev,
            to_state=to_state,
            reason=reason,
            details=details,
        )

    def opt_in_and_setup(
        self,
        *,
        opt_in: OptInContract,
        probe: PlatformProbe | None = None,
        execute_install_commands: bool = False,
        inference_backend: InferenceBackend | None = None,
        run_live_baselines: bool = False,
        baseline_suites: Sequence[str] = DEFAULT_BASELINE_SUITES,
        benchmarks_dir: Path = Path("benchmarks"),
        artifacts_dir: Path = Path("artifacts"),
        protocol_path: Path = Path("configs/protocols/control.yaml"),
        progress_callback: Callable[[str], None] | None = None,
    ) -> NodeStatusSnapshot:
        """Execute full deterministic zero-setup onboarding from explicit user opt-in to Ready."""
        # Step 0: Record explicit opt-in (Unconfigured -> ProbingPlatform)
        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, opt_in.node_id)
            if rec is None:
                rec = NodeInstanceRecord(
                    node_id=opt_in.node_id,
                    owner_id=opt_in.owner_id,
                    state="Unconfigured",
                )
                session.add(rec)
                session.flush()
            rec.owner_id = opt_in.owner_id
            rec.opt_in_json = opt_in.model_dump()
            rec.failure_reason = None
            self._set_state(
                session,
                rec,
                to_state="ProbingPlatform",
                event_type="user_opted_in",
                reason="User accepted standing opt-in resource caps and conditions.",
            )
            session.commit()

        # Step 1: Probe platform -> PlanningInstall
        actual_probe = probe or probe_local_platform(for_install=True)
        try:
            plan = self.registry.plan_provisioning(probe=actual_probe, opt_in=opt_in)
        except LookupError as exc:
            with self._session_factory() as session:
                rec = session.get(NodeInstanceRecord, opt_in.node_id)
                assert rec is not None
                rec.probe_json = actual_probe.model_dump()
                rec.failure_reason = str(exc)
                self._set_state(
                    session,
                    rec,
                    to_state="FailedRecoverable",
                    event_type="platform_match_failed",
                    reason=str(exc),
                )
                session.commit()
            return self.get_status(opt_in.node_id)

        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, opt_in.node_id)
            assert rec is not None
            rec.platform_id = plan.platform_id
            rec.probe_json = actual_probe.model_dump()
            rec.plan_json = plan.model_dump()
            self._set_state(
                session,
                rec,
                to_state="PlanningInstall",
                event_type="plan_generated",
                reason=f"Platform={plan.platform_id}, role={plan.node_role}",
                details={"plan_sha256": plan.plan_sha256},
            )
            if not plan.fits_user_caps:
                rec.failure_reason = plan.cap_violation_reason
                self._set_state(
                    session,
                    rec,
                    to_state="FailedRecoverable",
                    event_type="caps_violated",
                    reason=plan.cap_violation_reason or "Resource caps exceeded.",
                )
                session.commit()
                return self.get_status(opt_in.node_id)
            session.commit()

        # Step 2: Provision storage, local Ed25519 identity & runtime -> ProvisioningRuntime
        repo = SiriRepository(self.database_url)
        if self.models_yaml_path.exists():
            repo.seed_models_from_yaml(self.models_yaml_path)
        keypair = Ed25519KeyPair(key_id=opt_in.node_id)

        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, opt_in.node_id)
            assert rec is not None
            rec.public_key_hex = keypair.public_key_hex
            self._set_state(
                session,
                rec,
                to_state="ProvisioningRuntime",
                event_type="provisioning_runtime",
                reason=f"Runtime={plan.selected_runtime}",
            )
            session.commit()

        def needs_import(reason: str) -> NodeStatusSnapshot:
            with self._session_factory.begin() as session:
                record = session.get(NodeInstanceRecord, opt_in.node_id)
                assert record is not None
                record.failure_reason = reason
                self._set_state(
                    session,
                    record,
                    to_state="FailedRecoverable",
                    event_type="verified_import_required",
                    reason=reason,
                )
            return self.get_status(opt_in.node_id)

        if execute_install_commands:
            for step in plan.steps:
                if (
                    step.kind == "install_runtime"
                    and step.command
                    and not step.skipped_already_present
                ):
                    return needs_import("Install the verified runtime locally before setup.")
            if plan.selected_runtime == "ollama":
                ollama_up, _ = ensure_ollama_running()
                if not ollama_up:
                    with self._session_factory() as session:
                        rec = session.get(NodeInstanceRecord, opt_in.node_id)
                        assert rec is not None
                        rec.failure_reason = "Ollama runtime failed to start on 127.0.0.1:11434."
                        self._set_state(
                            session,
                            rec,
                            to_state="FailedRecoverable",
                            event_type="runtime_start_failed",
                            reason=rec.failure_reason,
                        )
                        session.commit()
                    return self.get_status(opt_in.node_id)

        # Step 3: Provision verified open-weight model -> ProvisioningModel
        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, opt_in.node_id)
            assert rec is not None
            self._set_state(
                session,
                rec,
                to_state="ProvisioningModel",
                event_type="provisioning_model",
                reason=(
                    f"Model={plan.selected_model.model_id}"
                    if plan.selected_model
                    else "submit_and_verify_only"
                ),
            )
            session.commit()

        resolved_runtime_ref: str | None = (
            plan.selected_model.runtime_ref if plan.selected_model is not None else None
        )
        if execute_install_commands and plan.selected_model is not None:
            if plan.selected_runtime == "ollama":
                try:
                    resolved_runtime_ref, _, _ = resolve_and_pull_ollama_model(
                        primary_ref=plan.selected_model.runtime_ref,
                        fallback_refs=plan.selected_model.fallback_runtime_refs,
                        allow_pull=opt_in.allow_auto_install
                        and not any(
                            step.kind == "fetch_verified_weights" and step.skipped_already_present
                            for step in plan.steps
                        ),
                        progress_callback=progress_callback,
                    )
                except RuntimeError as exc:
                    with self._session_factory() as session:
                        rec = session.get(NodeInstanceRecord, opt_in.node_id)
                        assert rec is not None
                        rec.failure_reason = str(exc)
                        self._set_state(
                            session,
                            rec,
                            to_state="FailedRecoverable",
                            event_type="model_pull_failed",
                            reason=str(exc),
                        )
                        session.commit()
                    return self.get_status(opt_in.node_id)
            else:
                for step in plan.steps:
                    if (
                        step.kind == "fetch_verified_weights"
                        and step.command
                        and not step.skipped_already_present
                    ):
                        return needs_import("Import verified weights locally before setup.")

        # Step 4: Conclusive 7-check verification -> VerifyingBaseline -> Ready | FailedRecoverable
        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, opt_in.node_id)
            assert rec is not None
            self._set_state(
                session,
                rec,
                to_state="VerifyingBaseline",
                event_type="verifying_setup",
                reason="Running conclusive 7-check device verification suite.",
            )
            session.commit()

        backend_to_use = inference_backend
        owned_backend = False
        if backend_to_use is None and plan.node_role == "compute_and_verify":
            if execute_install_commands and plan.selected_runtime == "ollama":
                backend_to_use = OllamaBackend()
                owned_backend = True
            elif execute_install_commands and plan.selected_runtime == "llama_server":
                backend_to_use = OpenAICompatBackend()
                owned_backend = True
            else:
                backend_to_use = MockBackend(profile="specialized")

        formal = check_node_onboarding_fsm_spec()
        matched_spec = self.registry.match_platform(actual_probe)
        baseline_run_ids: dict[str, str] = {}
        try:
            if progress_callback:
                progress_callback(
                    f"verifying setup (7 conclusive checks, model={resolved_runtime_ref})..."
                )
            report = self._verifier.run_conclusive_checks(
                opt_in=opt_in,
                probe=actual_probe,
                plan=plan,
                keypair=keypair,
                database_url=self.database_url,
                formal_check=formal,
                platform_spec=matched_spec,
                inference_backend=backend_to_use,
                resolved_runtime_ref=resolved_runtime_ref,
            )
            if (
                run_live_baselines
                and report.verdict == "CONCLUSIVE_PASS"
                and backend_to_use is not None
                and plan.selected_model is not None
                and resolved_runtime_ref is not None
            ):
                runner = EvalRunner(repository=repo, artifacts_dir=artifacts_dir)
                ctrl_proto = load_protocol(protocol_path)
                for suite_name in baseline_suites:
                    suite_file = benchmarks_dir / suite_name / "held_out.jsonl"
                    if not suite_file.exists():
                        continue
                    ds = load_benchmark(benchmarks_dir, suite=suite_name, split="held_out")
                    if progress_callback:
                        progress_callback(
                            f"running baseline {suite_name}/held_out ({len(ds.items)} items)..."
                        )
                    out = runner.run(
                        model_id=plan.selected_model.model_id,
                        model_ref=resolved_runtime_ref,
                        backend=backend_to_use,
                        dataset=ds,
                        protocol=ctrl_proto,
                        temperature=0.0,
                        seed=42,
                    )
                    baseline_run_ids[suite_name] = out.run_id
                    if progress_callback:
                        progress_callback(
                            f"completed {suite_name}: acc={out.summary.overall_accuracy:.3f}, "
                            f"brier={out.summary.brier_score:.3f}, "
                            f"parse_ok={out.summary.parse_rate:.3f}, run_id={out.run_id}"
                        )
        finally:
            if owned_backend and backend_to_use is not None:
                backend_to_use.close()

        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, opt_in.node_id)
            assert rec is not None
            rec.verification_report_json = report.model_dump()
            if report.verdict == "CONCLUSIVE_PASS":
                rec.failure_reason = None
                self._set_state(
                    session,
                    rec,
                    to_state="Ready",
                    event_type="setup_conclusively_verified",
                    reason=f"All {report.checks_total} measurable checks passed.",
                    details={
                        "report_sha256": report.report_sha256,
                        "resolved_runtime_ref": resolved_runtime_ref,
                        "baseline_run_ids": baseline_run_ids,
                    },
                )
            else:
                rec.failure_reason = f"Failed checks: {', '.join(report.failed_check_ids)}"
                self._set_state(
                    session,
                    rec,
                    to_state="FailedRecoverable",
                    event_type="setup_verification_failed",
                    reason=rec.failure_reason,
                    details={"failed_checks": report.failed_check_ids},
                )
            session.commit()

        snap = self.get_status(opt_in.node_id)
        return snap.model_copy(
            update={
                "resolved_runtime_ref": resolved_runtime_ref,
                "baseline_run_ids": baseline_run_ids,
            }
        )

    def evaluate_conditions(
        self,
        *,
        node_id: str,
        conditions: DeviceConditionSnapshot,
    ) -> NodeStatusSnapshot:
        """Automatically pause or resume participation based on live idle/power/Wi-Fi state."""
        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, node_id)
            if rec is None or rec.opt_in_json is None:
                raise ValueError(f"Node '{node_id}' is not configured.")
            if rec.state not in {"Ready", "Paused"}:
                return self.get_status(node_id)

            opt_in = OptInContract.model_validate(rec.opt_in_json)
            unmet: list[str] = []
            if conditions.available_ram_gb <= 0:
                unmet.append("memory_unavailable")
            if opt_in.only_when_idle and not conditions.is_idle:
                unmet.append("device_in_use")
            if opt_in.only_when_plugged_in and not conditions.is_plugged_in:
                unmet.append("on_battery")
            if opt_in.only_on_wifi and not conditions.is_on_wifi:
                unmet.append("not_on_wifi")

            sched = PoolScheduler(self.database_url)
            if unmet and rec.state == "Ready":
                sched.update_offer(device_id=node_id, available=False)
                self._set_state(
                    session,
                    rec,
                    to_state="Paused",
                    event_type="auto_paused_conditions",
                    reason="; ".join(unmet),
                )
                session.commit()
            elif not unmet and rec.state == "Paused":
                sched.update_offer(
                    device_id=node_id,
                    available=True,
                    offered_memory_gb=min(opt_in.max_ram_gb, conditions.available_ram_gb),
                )
                self._set_state(
                    session,
                    rec,
                    to_state="Ready",
                    event_type="auto_resumed_conditions",
                    reason="Standing participation conditions satisfied.",
                )
                session.commit()
        return self.get_status(node_id)

    def evaluate_all_active_nodes(self, conditions: DeviceConditionSnapshot) -> int:
        """Evaluate live host conditions across all Ready/Paused nodes in this local DB."""
        with self._session_factory() as session:
            node_ids = list(
                session.scalars(
                    select(NodeInstanceRecord.node_id).where(
                        NodeInstanceRecord.state.in_(["Ready", "Paused"])
                    )
                ).all()
            )
        for nid in node_ids:
            self.evaluate_conditions(node_id=nid, conditions=conditions)
        return len(node_ids)

    def pause(self, node_id: str, reason: str = "user_paused") -> NodeStatusSnapshot:
        """Manually pause node participation while preserving enrollment & setup."""
        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, node_id)
            if rec is None:
                raise ValueError(f"Node '{node_id}' not found.")
            if rec.state == "Ready":
                PoolScheduler(self.database_url).update_offer(device_id=node_id, available=False)
                self._set_state(
                    session, rec, to_state="Paused", event_type="user_paused", reason=reason
                )
                session.commit()
        return self.get_status(node_id)

    def resume(self, node_id: str) -> NodeStatusSnapshot:
        """Resume a paused node back into Ready state."""
        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, node_id)
            if rec is None:
                raise ValueError(f"Node '{node_id}' not found.")
            if rec.state == "Paused":
                PoolScheduler(self.database_url).update_offer(device_id=node_id, available=True)
                self._set_state(
                    session,
                    rec,
                    to_state="Ready",
                    event_type="user_resumed",
                    reason="User resumed standing participation.",
                )
                session.commit()
        return self.get_status(node_id)

    def withdraw(self, node_id: str, reason: str = "user_withdrew") -> NodeStatusSnapshot:
        """Immediately halt participation, withdraw pool leases, and enter Withdrawn state."""
        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, node_id)
            if rec is None:
                raise ValueError(f"Node '{node_id}' not found.")
            with contextlib.suppress(ValueError):
                PoolScheduler(self.database_url).withdraw_device(device_id=node_id, reason=reason)
            self._set_state(
                session, rec, to_state="Withdrawn", event_type="user_withdrew", reason=reason
            )
            session.commit()
        return self.get_status(node_id)

    def get_status(self, node_id: str) -> NodeStatusSnapshot:
        with self._session_factory() as session:
            rec = session.get(NodeInstanceRecord, node_id)
            if rec is None:
                raise ValueError(f"Node '{node_id}' not found.")
            opt_in = OptInContract.model_validate(rec.opt_in_json) if rec.opt_in_json else None
            plan = ProvisioningPlan.model_validate(rec.plan_json) if rec.plan_json else None
            rep = (
                ConclusiveSetupReport.model_validate(rec.verification_report_json)
                if rec.verification_report_json
                else None
            )
            return NodeStatusSnapshot(
                node_id=rec.node_id,
                owner_id=rec.owner_id,
                state=cast(NodeState, rec.state),
                platform_id=rec.platform_id,
                node_role=plan.node_role if plan else None,
                selected_runtime=plan.selected_runtime if plan else None,
                selected_model_id=(
                    plan.selected_model.model_id if (plan and plan.selected_model) else None
                ),
                public_key_hex=rec.public_key_hex,
                verification_verdict=rep.verdict if rep else None,
                failure_reason=rec.failure_reason,
                opt_in=opt_in,
                plan=plan,
                verification_report=rep,
            )


def check_node_onboarding_fsm_spec() -> FormalCheckReport:
    """Bounded formal proof of zero-setup onboarding invariants.

    State tuple: (node_state, opted_in, verified_pass, pool_offer_active)
    """
    initial = ("Unconfigured", False, False, False)
    events = [
        "user_opt_in",
        "probe_and_plan_ok",
        "plan_caps_fail",
        "provision_done",
        "verify_pass",
        "verify_fail",
        "conditions_unmet",
        "conditions_met",
        "user_withdraw",
        "retry_from_failure",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        st, opted, ver_ok, active = state

        if st == "Unconfigured":
            if event == "user_opt_in":
                return ("ProbingPlatform", True, False, False)
            return None
        if st == "ProbingPlatform":
            if event == "probe_and_plan_ok":
                return ("ProvisioningRuntime", opted, False, False)
            if event == "plan_caps_fail":
                return ("FailedRecoverable", opted, False, False)
            if event == "user_withdraw":
                return ("Withdrawn", False, False, False)
            return None
        if st == "ProvisioningRuntime":
            if event == "provision_done":
                return ("VerifyingBaseline", opted, False, False)
            if event == "user_withdraw":
                return ("Withdrawn", False, False, False)
            return None
        if st == "VerifyingBaseline":
            if event == "verify_pass":
                return ("Ready", opted, True, True)
            if event == "verify_fail":
                return ("FailedRecoverable", opted, False, False)
            if event == "user_withdraw":
                return ("Withdrawn", False, False, False)
            return None
        if st == "Ready":
            if event == "conditions_unmet":
                return ("Paused", opted, ver_ok, False)
            if event == "user_withdraw":
                return ("Withdrawn", False, ver_ok, False)
            return None
        if st == "Paused":
            if event == "conditions_met":
                return ("Ready", opted, ver_ok, True)
            if event == "user_withdraw":
                return ("Withdrawn", False, ver_ok, False)
            return None
        if st == "FailedRecoverable":
            if event == "retry_from_failure":
                return ("ProbingPlatform", opted, False, False)
            if event == "user_withdraw":
                return ("Withdrawn", False, False, False)
            return None
        if st == "Withdrawn":
            if event == "user_opt_in":
                return ("ProbingPlatform", True, False, False)
            return None
        return None

    return check_bounded_fsm(
        spec_name="siri_zero_setup_node_onboarding_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "never_provisions_before_opt_in": lambda s: (
                isinstance(s, tuple) and (s[0] in {"Unconfigured", "Withdrawn"} or bool(s[1]))
            ),
            "never_ready_without_conclusive_verification": lambda s: (
                isinstance(s, tuple) and (s[0] != "Ready" or bool(s[2]))
            ),
            "withdrawn_halts_participation": lambda s: (
                isinstance(s, tuple) and (s[0] != "Withdrawn" or not bool(s[3]))
            ),
            "paused_halts_participation": lambda s: (
                isinstance(s, tuple) and (s[0] != "Paused" or not bool(s[3]))
            ),
        },
        terminal_states=set(),
        max_depth=10,
        assumptions=[
            "Provisioning requires explicit user opt-in.",
            "Pool participation activates strictly after CONCLUSIVE_PASS verification.",
            "Pause and Withdraw immediately set active pool offer to False.",
        ],
    )
