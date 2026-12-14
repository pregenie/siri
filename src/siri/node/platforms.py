"""Extensible platform specification registry, hardware probe, and provisioning planner."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path

from siri.crypto_gate.primitives import canonical_json_bytes
from siri.node.efficiency import read_trial
from siri.node.engines import Capacity, ollama_inventory
from siri.node.engines import capacity as engine_capacity
from siri.node.schema import (
    InstallStepContract,
    ModelTierSpec,
    NodeRole,
    OptInContract,
    PlatformProbe,
    PlatformSpec,
    ProvisioningPlan,
)
from siri.provenance import collect_hardware_profile, sha256_bytes

# Default verified open-weight candidate tiers matching SIRI Charter
_GEMMA4_E2B = ModelTierSpec(
    model_id="gemma4-e2b-control",
    runtime_ref="gemma4:e2b",
    fallback_runtime_refs=["gemma3:4b", "qwen2.5:3b"],
    min_ram_gb=4.0,
    disk_gb=2.5,
    weights_sha256="sha256-gemma4-e2b-verified-v1",
    hardware_tier="accessibility_baseline",
)
_GEMMA4_12B = ModelTierSpec(
    model_id="gemma4-12b-control",
    runtime_ref="gemma4:12b",
    fallback_runtime_refs=["gemma3:12b", "qwen2.5:7b", "gemma4:e2b", "gemma3:4b"],
    min_ram_gb=14.0,
    disk_gb=8.5,
    weights_sha256="sha256-gemma4-12b-verified-v1",
    hardware_tier="community_research",
)
_QWEN4_35B = ModelTierSpec(
    model_id="qwen4-35b-a3b-control",
    runtime_ref="qwen4:35b-a3b",
    fallback_runtime_refs=["qwen3:30b-a3b", "qwen2.5:14b", "gemma4:e2b"],
    min_ram_gb=24.0,
    disk_gb=20.0,
    weights_sha256="sha256-qwen4-35b-a3b-verified-v1",
    hardware_tier="advanced_reference",
)


def default_platform_specs() -> list[PlatformSpec]:
    """Built-in platform specifications covering phones, retired PCs, laptops & GPUs."""
    return [
        PlatformSpec(
            platform_id="macos_apple_silicon",
            os_names=["darwin"],
            architectures=["arm64", "aarch64"],
            accelerators=["apple_metal"],
            preferred_runtime="ollama",
            fallback_runtime="llama_server",
            runtime_install_command=["brew", "install", "llama.cpp"],
            runtime_disk_gb=0.15,
            supports_compute_worker=True,
            supports_local_lora=True,
            lora_trainer="mlx_lora",
            supported_models=[_QWEN4_35B, _GEMMA4_12B, _GEMMA4_E2B],
        ),
        PlatformSpec(
            platform_id="macos_intel",
            os_names=["darwin"],
            architectures=["x86_64", "amd64"],
            accelerators=["cpu", "apple_metal"],
            preferred_runtime="llama_server",
            fallback_runtime="ollama",
            runtime_install_command=["brew", "install", "llama.cpp"],
            runtime_disk_gb=0.15,
            supports_compute_worker=True,
            supports_local_lora=False,
            lora_trainer="none",
            supported_models=[_GEMMA4_12B, _GEMMA4_E2B],
        ),
        PlatformSpec(
            platform_id="linux_cuda",
            os_names=["linux"],
            architectures=["x86_64", "amd64", "arm64", "aarch64"],
            accelerators=["nvidia_cuda"],
            preferred_runtime="ollama",
            fallback_runtime="llama_server",
            runtime_install_command=["sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"],
            runtime_disk_gb=0.30,
            supports_compute_worker=True,
            supports_local_lora=True,
            lora_trainer="peft_qlora",
            supported_models=[_QWEN4_35B, _GEMMA4_12B, _GEMMA4_E2B],
        ),
        PlatformSpec(
            platform_id="linux_cpu",
            os_names=["linux"],
            architectures=["x86_64", "amd64", "arm64", "aarch64"],
            accelerators=["cpu", "vulkan"],
            preferred_runtime="llama_server",
            fallback_runtime="ollama",
            runtime_install_command=["siri-fetch-binary", "llama-server-linux"],
            runtime_disk_gb=0.12,
            supports_compute_worker=True,
            supports_local_lora=False,
            lora_trainer="none",
            supported_models=[_GEMMA4_12B, _GEMMA4_E2B],
        ),
        PlatformSpec(
            platform_id="windows_x64",
            os_names=["windows"],
            architectures=["x86_64", "amd64"],
            accelerators=["nvidia_cuda", "vulkan", "cpu"],
            preferred_runtime="llama_server",
            fallback_runtime="ollama",
            runtime_install_command=["winget", "install", "--id", "Ollama.Ollama", "-e"],
            runtime_disk_gb=0.25,
            supports_compute_worker=True,
            supports_local_lora=True,
            lora_trainer="peft_qlora",
            supported_models=[_GEMMA4_12B, _GEMMA4_E2B],
        ),
        PlatformSpec(
            platform_id="mobile_pwa",
            os_names=["ios", "android"],
            architectures=["arm64", "aarch64", "wasm"],
            accelerators=["webgpu", "cpu"],
            is_mobile=True,
            preferred_runtime="browser_pwa",
            fallback_runtime=None,
            runtime_install_command=[],
            runtime_disk_gb=0.05,
            supports_compute_worker=False,
            supports_local_lora=False,
            lora_trainer="none",
            supported_models=[],
        ),
    ]


def probe_local_platform(
    disk_path: Path | None = None, *, for_install: bool = False
) -> PlatformProbe:
    """Measure the live host machine's OS, architecture, RAM, free disk, and runtimes."""
    hw = collect_hardware_profile()
    os_name = platform.system().lower()
    arch = platform.machine().lower()
    ram_gb = float(hw.get("memory_gb") or 0.0)

    target_dir = disk_path or Path.cwd()
    usage = shutil.disk_usage(target_dir)
    free_disk_gb = round(usage.free / (1024**3), 2)

    installed: list[str] = []
    online, models = ollama_inventory("http://127.0.0.1:11434") if for_install else (False, [])
    if online or shutil.which("ollama") is not None:
        installed.append("ollama")
    if shutil.which("llama-server") is not None:
        installed.append("llama_server")

    accelerator: str = "cpu"
    if os_name == "darwin" and arch in {"arm64", "aarch64"}:
        accelerator = "apple_metal"
    elif shutil.which("nvidia-smi") is not None:
        try:
            subprocess.check_call(
                ["nvidia-smi"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            accelerator = "nvidia_cuda"
        except (subprocess.SubprocessError, FileNotFoundError):
            accelerator = "cpu"

    # Retain only local comparison order. Never expose the host's model inventory.
    priority: dict[str, tuple[int, float]] = {}
    if models:
        from dataclasses import replace

        from siri.node.efficiency import compare

        host = engine_capacity()
        measured = [replace(m, trial=read_trial(host, m)) for m in models if not m.reason(host)]
        scores, _ = compare(measured, "distributed", host.battery)
        priority = {
            m.ref: (m.trial.evidence, scores[m.ref])
            for m in measured
            if m.trial and m.trial.evidence
        }
    return PlatformProbe(
        installed_ollama_priority=priority,
        os_name=os_name,
        arch=arch,
        total_ram_gb=ram_gb,
        available_ram_gb=float(hw.get("available_memory_gb") or 0.0),
        installed_ollama_ram={m.ref: m.required for m in models if not m.issue},
        free_disk_gb=free_disk_gb,
        cpu_count=os.cpu_count() or 2,
        accelerator=(
            "apple_metal"
            if accelerator == "apple_metal"
            else ("nvidia_cuda" if accelerator == "nvidia_cuda" else "cpu")
        ),
        installed_runtimes=installed,
        is_mobile=False,
    )


class PlatformRegistry:
    """Extensible registry matching any device probe to a PlatformSpec and ProvisioningPlan."""

    def __init__(self, specs: list[PlatformSpec] | None = None) -> None:
        self._specs: dict[str, PlatformSpec] = {}
        for spec in specs if specs is not None else default_platform_specs():
            self._specs[spec.platform_id] = spec

    def register_platform(self, spec: PlatformSpec) -> None:
        """Dynamically expand supported platforms by registering a new PlatformSpec."""
        self._specs[spec.platform_id] = spec

    def list_platforms(self) -> list[PlatformSpec]:
        return list(self._specs.values())

    def match_platform(self, probe: PlatformProbe) -> PlatformSpec:
        """Resolve the highest-specificity PlatformSpec matching a device probe."""
        os_l = probe.os_name.lower()
        arch_l = probe.arch.lower()

        best: tuple[int, PlatformSpec] | None = None
        for spec in self._specs.values():
            if os_l not in [o.lower() for o in spec.os_names]:
                continue
            if arch_l not in [a.lower() for a in spec.architectures]:
                continue
            if spec.is_mobile != probe.is_mobile:
                continue
            score = 1
            if spec.accelerators and probe.accelerator in spec.accelerators:
                score += 10
            if best is None or score > best[0]:
                best = (score, spec)

        if best is None:
            raise LookupError(
                f"No registered PlatformSpec matches os={probe.os_name}, arch={probe.arch}, "
                f"accelerator={probe.accelerator}, is_mobile={probe.is_mobile}."
            )
        return best[1]

    def plan_provisioning(
        self,
        *,
        probe: PlatformProbe,
        opt_in: OptInContract,
    ) -> ProvisioningPlan:
        """Generate a deterministic, cap-respecting ProvisioningPlan for any device."""
        spec = self.match_platform(probe)
        effective_ram = round(min(probe.total_ram_gb, opt_in.max_ram_gb), 2)
        effective_disk = round(min(probe.free_disk_gb, opt_in.max_disk_gb), 2)

        if probe.available_ram_gb is not None:
            capacity = Capacity(
                probe.total_ram_gb,
                probe.available_ram_gb,
                probe.free_disk_gb,
                probe.accelerator,
                probe.cpu_count,
                opt_in.max_ram_gb,
                opt_in.max_disk_gb,
            )
            effective_ram = round(capacity.budget, 2)
            effective_disk = round(capacity.storage, 2)

        # Choose runtime: prefer an already-installed compatible runtime to minimize setup
        selected_runtime: str = spec.preferred_runtime
        if spec.preferred_runtime in probe.installed_runtimes:
            selected_runtime = spec.preferred_runtime
        elif spec.fallback_runtime and spec.fallback_runtime in probe.installed_runtimes:
            selected_runtime = spec.fallback_runtime
        runtime_present = (
            selected_runtime == "browser_pwa" or selected_runtime in probe.installed_runtimes
        )
        runtime_disk = 0.0 if runtime_present else spec.runtime_disk_gb

        # Keep worker controls distinct from personal chat models. Only exact registered
        # references qualify for a zero-download plan. Verification still runs.
        local = probe.installed_ollama_ram if selected_runtime == "ollama" else {}
        selected_model: ModelTierSpec | None = None
        reuse = False
        if spec.supports_compute_worker:

            def priority(m: ModelTierSpec) -> tuple[bool, int, float, float, str]:
                present = m.runtime_ref in local
                reliable, score = (
                    probe.installed_ollama_priority.get(m.runtime_ref, (0, 0.0))
                    if present
                    else (0, 0.0)
                )
                # Start with the least demanding registered tier for a fresh install.
                return (
                    not present,
                    -reliable,
                    -score,
                    max(m.min_ram_gb, local.get(m.runtime_ref, 0.0)),
                    m.model_id,
                )

            for model in sorted(spec.supported_models, key=priority):
                present = model.runtime_ref in local
                required_ram = max(model.min_ram_gb, local.get(model.runtime_ref, 0.0))
                required_disk = (0.0 if present else model.disk_gb) + runtime_disk + 0.05
                if (present or opt_in.allow_auto_install) and (
                    required_ram <= effective_ram and required_disk <= effective_disk
                ):
                    selected_model = model
                    reuse = present
                    break

        node_role: NodeRole = (
            "compute_and_verify" if selected_model is not None else "submit_and_verify_only"
        )
        model_disk = selected_model.disk_gb if selected_model and not reuse else 0.0
        total_disk = round(0.05 + runtime_disk + model_disk, 3)

        fits_caps = True
        violation: str | None = None
        if total_disk > effective_disk:
            fits_caps = False
            violation = (
                f"Required disk {total_disk} GB exceeds available/capped disk {effective_disk} GB."
            )
        elif not runtime_present and not opt_in.allow_auto_install:
            fits_caps = False
            violation = (
                f"Runtime '{selected_runtime}' is not installed and allow_auto_install=False."
            )

        steps: list[InstallStepContract] = [
            InstallStepContract(
                step_id="step-1-storage",
                kind="init_storage",
                description="Initialize local SQLite state & seed verified model registry.",
                required_disk_gb=0.05,
            ),
            InstallStepContract(
                step_id="step-2-identity",
                kind="generate_ed25519_key",
                description="Generate device-local Ed25519 keypair (never leaves device).",
            ),
        ]

        if selected_runtime != "browser_pwa":
            steps.append(
                InstallStepContract(
                    step_id="step-3-runtime",
                    kind="install_runtime",
                    description=f"Ensure local inference runtime '{selected_runtime}' is ready.",
                    command=[] if runtime_present else list(spec.runtime_install_command),
                    required_disk_gb=runtime_disk,
                    skipped_already_present=runtime_present,
                )
            )

        if selected_model is not None:
            pull_cmd = (
                ["ollama", "pull", selected_model.runtime_ref]
                if selected_runtime == "ollama"
                else ["siri-fetch-gguf", selected_model.runtime_ref]
            )
            steps.append(
                InstallStepContract(
                    step_id="step-4-weights",
                    kind="fetch_verified_weights",
                    description=f"Verify installed {selected_model.runtime_ref}."
                    if reuse
                    else (
                        f"Fetch & verify {selected_model.model_id} "
                        f"({selected_model.disk_gb} GB) within {effective_ram} GB RAM cap."
                    ),
                    command=[] if reuse else pull_cmd,
                    skipped_already_present=reuse,
                    required_disk_gb=model_disk,
                    expected_sha256=selected_model.weights_sha256,
                )
            )

        steps.append(
            InstallStepContract(
                step_id="step-5-background-daemon",
                kind="install_background_service",
                description=(
                    f"Generate & register native background service for '{spec.platform_id}'."
                ),
            )
        )
        steps.append(
            InstallStepContract(
                step_id="step-6-enroll",
                kind="enroll_standing_policy",
                description="Enroll device under user's revocable standing contribution policy.",
            )
        )
        steps.append(
            InstallStepContract(
                step_id="step-7-verify",
                kind="run_baseline_verification",
                description="Execute conclusive 7-check device & background daemon verification.",
            )
        )

        plan_body = {
            "platform_id": spec.platform_id,
            "node_role": node_role,
            "selected_runtime": selected_runtime,
            "selected_model": selected_model.model_dump() if selected_model else None,
            "effective_ram_cap_gb": effective_ram,
            "total_required_disk_gb": total_disk,
            "fits_user_caps": fits_caps,
            "steps": [s.model_dump() for s in steps],
        }
        return ProvisioningPlan(
            plan_sha256=sha256_bytes(canonical_json_bytes(plan_body)),
            platform_id=spec.platform_id,
            node_role=node_role,
            selected_runtime=selected_runtime,
            selected_model=selected_model,
            effective_ram_cap_gb=effective_ram,
            total_required_disk_gb=total_disk,
            fits_user_caps=fits_caps,
            cap_violation_reason=violation,
            steps=steps,
        )
