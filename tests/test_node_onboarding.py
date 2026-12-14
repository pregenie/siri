"""Conclusive cross-platform tests for zero-setup node onboarding, extensibility & PWA API."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.inference.mock import MockBackend
from siri.node.installer import resolve_and_pull_ollama_model
from siri.node.platforms import PlatformRegistry
from siri.node.rehearsal import paired_client
from siri.node.schema import (
    DeviceConditionSnapshot,
    ModelTierSpec,
    OptInContract,
    PlatformProbe,
    PlatformSpec,
)
from siri.node.server import create_node_app
from siri.node.state_machine import NodeOnboardingMachine, check_node_onboarding_fsm_spec


def test_ollama_model_pull_fallback_and_reuse() -> None:
    # Already installed primary -> zero pull needed
    ref, pulled, attempted = resolve_and_pull_ollama_model(
        primary_ref="gemma4:e2b",
        fallback_refs=["gemma3:4b"],
        installed_models=["gemma4:e2b"],
    )
    assert ref == "gemma4:e2b" and pulled is False and attempted == ["gemma4:e2b"]

    # Primary unavailable in registry -> cleanly pulls first working fallback
    ref2, pulled2, attempted2 = resolve_and_pull_ollama_model(
        primary_ref="gemma4:e2b",
        fallback_refs=["gemma3:4b", "qwen2.5:3b"],
        installed_models=[],
        pull_runner=lambda m: m == "gemma3:4b",
    )
    assert ref2 == "gemma3:4b" and pulled2 is True
    assert attempted2 == ["gemma4:e2b", "gemma3:4b"]


def test_formal_onboarding_fsm_proves_all_invariants() -> None:
    formal = check_node_onboarding_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True
    assert formal.states_explored >= 7


@pytest.mark.parametrize(
    ("platform_name", "probe", "max_ram", "max_disk", "expected_role", "expected_model"),
    [
        (
            "macos_apple_silicon",
            PlatformProbe(
                os_name="darwin",
                arch="arm64",
                total_ram_gb=24.0,
                free_disk_gb=80.0,
                accelerator="apple_metal",
                installed_runtimes=["ollama"],
            ),
            16.0,
            20.0,
            "compute_and_verify",
            "gemma4-e2b-control",
        ),
        (
            "macos_intel",
            PlatformProbe(
                os_name="darwin",
                arch="x86_64",
                total_ram_gb=8.0,
                free_disk_gb=40.0,
                accelerator="cpu",
                installed_runtimes=[],
            ),
            6.0,
            10.0,
            "compute_and_verify",
            "gemma4-e2b-control",
        ),
        (
            "linux_cuda",
            PlatformProbe(
                os_name="linux",
                arch="x86_64",
                total_ram_gb=32.0,
                free_disk_gb=120.0,
                accelerator="nvidia_cuda",
                installed_runtimes=[],
            ),
            24.0,
            30.0,
            "compute_and_verify",
            "gemma4-e2b-control",
        ),
        (
            "linux_cpu",
            PlatformProbe(
                os_name="linux",
                arch="arm64",
                total_ram_gb=4.0,
                free_disk_gb=16.0,
                accelerator="cpu",
                installed_runtimes=[],
            ),
            4.0,
            8.0,
            "compute_and_verify",
            "gemma4-e2b-control",
        ),
        (
            "windows_x64",
            PlatformProbe(
                os_name="windows",
                arch="x86_64",
                total_ram_gb=16.0,
                free_disk_gb=60.0,
                accelerator="vulkan",
                installed_runtimes=[],
            ),
            8.0,
            12.0,
            "compute_and_verify",
            "gemma4-e2b-control",
        ),
        (
            "mobile_pwa",
            PlatformProbe(
                os_name="ios",
                arch="arm64",
                total_ram_gb=4.0,
                free_disk_gb=8.0,
                accelerator="webgpu",
                is_mobile=True,
            ),
            1.0,
            1.0,
            "submit_and_verify_only",
            None,
        ),
    ],
)
def test_conclusive_zero_setup_across_all_supported_platforms(
    tmp_path: Path,
    platform_name: str,
    probe: PlatformProbe,
    max_ram: float,
    max_disk: float,
    expected_role: str,
    expected_model: str | None,
) -> None:
    machine = NodeOnboardingMachine(database_url=f"sqlite:///{tmp_path / f'{platform_name}.db'}")
    snap = machine.opt_in_and_setup(
        opt_in=OptInContract(
            owner_id=f"owner-{platform_name}",
            node_id=f"node-{platform_name}",
            max_ram_gb=max_ram,
            max_disk_gb=max_disk,
            allow_auto_install=True,
        ),
        probe=probe,
    )
    assert snap.state == "Ready"
    assert snap.platform_id == platform_name
    assert snap.node_role == expected_role
    assert snap.selected_model_id == expected_model
    assert snap.verification_verdict == "CONCLUSIVE_PASS"
    assert snap.verification_report is not None
    assert snap.verification_report.failed_check_ids == []
    assert snap.public_key_hex is not None and len(snap.public_key_hex) == 64


def test_extensible_platform_spec_and_conclusive_failure_enforcement(tmp_path: Path) -> None:
    # Dynamically register a brand-new hardware platform without changing core code
    reg = PlatformRegistry()
    reg.register_platform(
        PlatformSpec(
            platform_id="riscv_edge_npu",
            os_names=["linux"],
            architectures=["riscv64"],
            accelerators=["cpu"],
            preferred_runtime="llama_server",
            runtime_install_command=["siri-fetch-binary", "llama-server-riscv64"],
            runtime_disk_gb=0.10,
            supports_compute_worker=True,
            supported_models=[
                ModelTierSpec(
                    model_id="gemma4-e2b-control",
                    runtime_ref="gemma4:e2b",
                    min_ram_gb=4.0,
                    disk_gb=2.5,
                    weights_sha256="sha256-riscv-e2b",
                    hardware_tier="edge_riscv",
                )
            ],
        )
    )
    machine = NodeOnboardingMachine(
        database_url=f"sqlite:///{tmp_path / 'riscv.db'}",
        registry=reg,
    )
    riscv_probe = PlatformProbe(
        os_name="linux",
        arch="riscv64",
        total_ram_gb=8.0,
        free_disk_gb=20.0,
        accelerator="cpu",
    )
    ok = machine.opt_in_and_setup(
        opt_in=OptInContract(
            owner_id="edge-owner", node_id="riscv-1", max_ram_gb=6.0, max_disk_gb=10.0
        ),
        probe=riscv_probe,
    )
    assert ok.state == "Ready"
    assert ok.platform_id == "riscv_edge_npu"
    assert ok.verification_verdict == "CONCLUSIVE_PASS"

    # Broken runtime inference MUST yield CONCLUSIVE_FAIL and enter FailedRecoverable (NEVER Ready!)
    broken_backend = MockBackend(responder=lambda _req: "garbled non-json output")
    failed = machine.opt_in_and_setup(
        opt_in=OptInContract(
            owner_id="edge-owner", node_id="riscv-broken", max_ram_gb=6.0, max_disk_gb=10.0
        ),
        probe=riscv_probe,
        inference_backend=broken_backend,
    )
    assert failed.state == "FailedRecoverable"
    assert failed.verification_verdict == "CONCLUSIVE_FAIL"
    assert failed.verification_report is not None
    assert "check_runtime_inference" in failed.verification_report.failed_check_ids

    # Auto-install disallowed when runtime missing -> fails caps cleanly in FailedRecoverable
    no_auto = machine.opt_in_and_setup(
        opt_in=OptInContract(
            owner_id="edge-owner",
            node_id="riscv-no-auto",
            max_ram_gb=6.0,
            max_disk_gb=10.0,
            allow_auto_install=False,
        ),
        probe=riscv_probe,
    )
    assert no_auto.state == "FailedRecoverable"
    assert (
        no_auto.failure_reason is not None and "allow_auto_install=False" in no_auto.failure_reason
    )


def test_condition_gating_pause_withdraw_fastapi_and_cli(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'node_api.db'}"
    machine = NodeOnboardingMachine(database_url=db_url)
    snap = machine.opt_in_and_setup(
        opt_in=OptInContract(
            owner_id="alice",
            node_id="alice-mac",
            max_ram_gb=8.0,
            max_disk_gb=10.0,
            only_when_idle=True,
            only_when_plugged_in=True,
            only_on_wifi=True,
        ),
        probe=PlatformProbe(
            os_name="darwin",
            arch="arm64",
            total_ram_gb=24.0,
            free_disk_gb=100.0,
            accelerator="apple_metal",
            installed_runtimes=["ollama"],
        ),
    )
    assert snap.state == "Ready"

    # Unplugged -> auto-Paused; plugged back in -> Ready; Withdraw -> Withdrawn
    paused = machine.evaluate_conditions(
        node_id="alice-mac",
        conditions=DeviceConditionSnapshot(
            is_idle=True, is_plugged_in=False, is_on_wifi=True, available_ram_gb=12.0
        ),
    )
    assert paused.state == "Paused"

    no_memory = machine.evaluate_conditions(
        node_id="alice-mac",
        conditions=DeviceConditionSnapshot(
            is_idle=True, is_plugged_in=True, is_on_wifi=True, available_ram_gb=0.0
        ),
    )
    assert no_memory.state == "Paused"

    resumed = machine.evaluate_conditions(
        node_id="alice-mac",
        conditions=DeviceConditionSnapshot(
            is_idle=True, is_plugged_in=True, is_on_wifi=True, available_ram_gb=12.0
        ),
    )
    assert resumed.state == "Ready"

    withdrawn = machine.withdraw("alice-mac")
    assert withdrawn.state == "Withdrawn"

    # FastAPI local node & mobile-ready Opt-In PWA endpoints
    web_app = create_node_app(database_url=db_url)
    client = paired_client(web_app)
    assert client.get("/").status_code == 200
    fav = client.get("/favicon.ico")
    assert fav.status_code == 200 and fav.headers["content-type"] == "image/png"
    logo = client.get("/logo.jpeg")
    assert logo.status_code == 200 and logo.headers["content-type"] == "image/jpeg"
    assert '<img class="logo" src="/logo.jpeg"' in client.get("/classic.html").text
    assert client.get("/manifest.json").status_code == 200
    assert client.get("/api/probe").status_code == 200
    assert len(client.get("/api/platforms").json()) == 6

    opt_res = client.post(
        "/api/opt-in",
        json={
            "owner_id": "web-user",
            "node_id": "web-node-1",
            "max_ram_gb": 8.0,
            "max_disk_gb": 10.0,
        },
    )
    assert opt_res.status_code == 200
    assert opt_res.json()["state"] == "Ready"
    assert opt_res.json()["verification_verdict"] == "CONCLUSIVE_PASS"
    assert client.post("/api/pause/web-node-1").json()["state"] == "Paused"
    assert client.post("/api/resume/web-node-1").json()["state"] == "Ready"
    assert client.post("/api/withdraw/web-node-1").json()["state"] == "Withdrawn"

    # CLI smoke tests
    runner = CliRunner()
    env = {"SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_node.db'}", "COLUMNS": "160"}
    assert runner.invoke(app, ["node", "check-spec"], env=env).exit_code == 0
    assert runner.invoke(app, ["node", "platforms"], env=env).exit_code == 0
    setup_res = runner.invoke(
        app,
        ["node", "setup", "--owner-id", "philip", "--node-id", "mbp-1"],
        env=env,
    )
    assert setup_res.exit_code == 0, setup_res.stdout
    assert "state=Ready" in setup_res.stdout
    assert "verdict=CONCLUSIVE_PASS" in setup_res.stdout
