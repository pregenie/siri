"""Contracts & schemas for zero-setup node onboarding, platform provisioning & verification."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

NodeState = Literal[
    "Unconfigured",
    "ProbingPlatform",
    "PlanningInstall",
    "ProvisioningRuntime",
    "ProvisioningModel",
    "VerifyingBaseline",
    "Ready",
    "Paused",
    "FailedRecoverable",
    "Withdrawn",
]

NodeRole = Literal["compute_and_verify", "submit_and_verify_only"]

InstallStepKind = Literal[
    "init_storage",
    "generate_ed25519_key",
    "install_runtime",
    "fetch_verified_weights",
    "install_background_service",
    "enroll_standing_policy",
    "run_baseline_verification",
]


class OptInContract(BaseModel):
    """Single user opt-in defining maximum resource caps and participation conditions."""

    owner_id: str
    node_id: str
    max_ram_gb: float = Field(gt=0.0)
    max_disk_gb: float = Field(gt=0.0)
    max_cpu_percent: int = Field(default=50, ge=5, le=100)
    only_when_idle: bool = True
    only_when_plugged_in: bool = True
    only_on_wifi: bool = True
    allow_auto_install: bool = True
    max_stop_delay_ms: float = Field(default=3000.0, gt=0.0)
    allowed_workload_classes: list[str] = Field(
        default_factory=lambda: ["public_truth_eval", "public_trust_eval"]
    )


class PlatformProbe(BaseModel):
    """Measured hardware, OS, accelerator, storage, and runtime snapshot of a host device."""

    os_name: str  # "darwin" | "linux" | "windows" | "ios" | "android"
    arch: str  # "arm64" | "x86_64" | "wasm"
    total_ram_gb: float = Field(ge=0.0)
    # Legacy static probes specify only total RAM. Live probes use zero for unknown.
    available_ram_gb: float | None = Field(default=None, ge=0.0)
    # Local planning input only. Never publish an owner's inventory via /api/probe.
    installed_ollama_ram: dict[str, float] = Field(default_factory=dict, exclude=True)
    installed_ollama_priority: dict[str, tuple[int, float]] = Field(
        default_factory=dict, exclude=True
    )
    free_disk_gb: float = Field(ge=0.0)
    cpu_count: int = Field(default=2, ge=1)
    accelerator: Literal["apple_metal", "nvidia_cuda", "vulkan", "cpu", "webgpu"] = "cpu"
    installed_runtimes: list[str] = Field(default_factory=list)
    is_mobile: bool = False


class DeviceConditionSnapshot(BaseModel):
    """Live device operating conditions checked continuously against OptInContract."""

    is_idle: bool = True
    is_plugged_in: bool = True
    is_on_wifi: bool = True
    available_ram_gb: float = Field(ge=0.0)  # Zero means no memory available to offer.


class ModelTierSpec(BaseModel):
    """Open-weight model tier with explicit RAM/disk bounds and verification digest."""

    model_id: str
    runtime_ref: str
    fallback_runtime_refs: list[str] = Field(default_factory=list)
    min_ram_gb: float = Field(gt=0.0)
    disk_gb: float = Field(gt=0.0)
    weights_sha256: str
    hardware_tier: str


class PlatformSpec(BaseModel):
    """Extensible platform specification defining runtime installers and supported model tiers."""

    platform_id: str
    os_names: list[str]
    architectures: list[str]
    accelerators: list[str] = Field(default_factory=list)
    is_mobile: bool = False
    preferred_runtime: Literal["ollama", "llama_server", "browser_pwa"]
    fallback_runtime: Literal["ollama", "llama_server", "browser_pwa"] | None = None
    runtime_install_command: list[str] = Field(default_factory=list)
    runtime_disk_gb: float = Field(default=0.1, ge=0.0)
    supports_compute_worker: bool = True
    supports_local_lora: bool = False
    lora_trainer: Literal["mlx_lora", "peft_qlora", "none"] = "none"
    supported_models: list[ModelTierSpec] = Field(default_factory=list)


class InstallStepContract(BaseModel):
    """Declarative, idempotent provisioning step planned for the detected platform."""

    step_id: str
    kind: InstallStepKind
    description: str
    command: list[str] = Field(default_factory=list)
    required_disk_gb: float = Field(default=0.0, ge=0.0)
    expected_sha256: str | None = None
    idempotent: bool = True
    skipped_already_present: bool = False


class ProvisioningPlan(BaseModel):
    """Deterministic, SHA-256-hashed installation & enrollment plan for one device."""

    plan_sha256: str
    platform_id: str
    node_role: NodeRole
    selected_runtime: str
    selected_model: ModelTierSpec | None = None
    effective_ram_cap_gb: float
    total_required_disk_gb: float
    fits_user_caps: bool
    cap_violation_reason: str | None = None
    steps: list[InstallStepContract] = Field(default_factory=list)


class SetupCheckMeasurement(BaseModel):
    """Single measurable verification check with explicit numeric bound and pass/fail result."""

    check_id: str
    name: str
    passed: bool
    measured_value: float
    threshold_description: str
    unit: str
    details: str = ""


class ConclusiveSetupReport(BaseModel):
    """Conclusive pass/fail verification report anchored by SHA-256 (never ambiguous)."""

    node_id: str
    platform_id: str
    verdict: Literal["CONCLUSIVE_PASS", "CONCLUSIVE_FAIL"]
    checks_total: int
    checks_passed: int
    failed_check_ids: list[str] = Field(default_factory=list)
    checks: list[SetupCheckMeasurement] = Field(default_factory=list)
    report_sha256: str


class NodeStatusSnapshot(BaseModel):
    """Current durable state and verification summary for UI & CLI inspection."""

    node_id: str
    owner_id: str
    state: NodeState
    platform_id: str | None = None
    node_role: str | None = None
    selected_runtime: str | None = None
    selected_model_id: str | None = None
    resolved_runtime_ref: str | None = None
    public_key_hex: str | None = None
    verification_verdict: str | None = None
    failure_reason: str | None = None
    baseline_run_ids: dict[str, str] = Field(default_factory=dict)
    opt_in: OptInContract | None = None
    plan: ProvisioningPlan | None = None
    verification_report: ConclusiveSetupReport | None = None
