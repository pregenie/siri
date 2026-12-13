"""Tests for Track 4: EnergyProbe meters, live LLM PoolWorker, and WAN/LAN pilot harness."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from siri.cli import app
from siri.crypto_gate.primitives import Ed25519KeyPair, verify_signed_envelope
from siri.inference.base import (
    GenerationRequest,
    GenerationResponse,
    InferenceBackend,
    InferenceStats,
)
from siri.inference.mock import MockBackend
from siri.node.schema import DeviceConditionSnapshot
from siri.node.server import create_node_app
from siri.pool.energy import (
    CsvWattMeterProbe,
    LinuxRaplEnergyProbe,
    MacOSBatteryEnergyProbe,
    SmartPlugHttpEnergyProbe,
    StaticWattMeterProbe,
    UnknownEnergyProbe,
    create_energy_probe,
)
from siri.pool.llm_executor import make_llm_claim_executor, make_llm_claim_verifier
from siri.pool.pilot_runner import _LockedHttpClient, run_two_owner_http_pilot
from siri.pool.schema import StandingPolicy, UnitSpec
from siri.pool.telemetry import compute_job_telemetry
from siri.pool.wan_pilot import run_remote_wan_pilot
from siri.pool.worker import PoolCoordinatorClient, PoolWorker, WorkerConfig
from siri.provenance import sha256_bytes


class _FakeSmartPlugHttpClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self._idx = 0

    def get(self, url: str, **kwargs: Any) -> Any:
        payload = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1

        class _Resp:
            status_code = 200

            @staticmethod
            def json() -> dict[str, Any]:
                return payload

        return _Resp()


class _FabricatingBackend(InferenceBackend):
    """Adversarial backend that cites a nonexistent record ID to test verifier rejection."""

    name = "mock-adversarial"

    def generate(self, request: GenerationRequest) -> GenerationResponse:
        raw = json.dumps(
            {
                "answer": "supported",
                "epistemic_status": "verified",
                "confidence": 0.99,
                "cited_records": ["NONEXISTENT-REC-999"],
                "reasoning": "Invented citation.",
            }
        )
        return GenerationResponse(
            raw_text=raw,
            model_ref=request.model_ref,
            backend_name=self.name,
            stats=InferenceStats(latency_ms=2.0, prompt_tokens=10, completion_tokens=20),
        )


def _ready_host() -> DeviceConditionSnapshot:
    return DeviceConditionSnapshot(
        is_idle=True,
        is_plugged_in=True,
        is_on_wifi=True,
        available_ram_gb=16.0,
    )


def test_energy_probes_all_hardware_formats_and_honest_unknown(tmp_path: Path) -> None:
    # 1. Honest unknown fallback
    unk = UnknownEnergyProbe()
    w = unk.start_window()
    r = unk.finish_window(w)
    assert r.measured is False
    assert r.energy_wh is None
    assert r.source_kind == "unknown"

    # 2. Linux RAPL counter + wraparound handling
    nl = chr(10)
    uj_path = tmp_path / "energy_uj"
    max_path = tmp_path / "max_energy_range_uj"
    max_path.write_text("1000000000" + nl, encoding="utf-8")
    uj_path.write_text("999000000" + nl, encoding="utf-8")
    rapl = LinuxRaplEnergyProbe(energy_uj_path=uj_path, max_range_uj_path=max_path)
    assert rapl.is_available() is True
    rw = rapl.start_window()
    uj_path.write_text("2600000" + nl, encoding="utf-8")  # Wrapped by 3,600,000 uJ = 0.001 Wh
    rr = rapl.finish_window(rw)
    assert rr.measured is True
    assert rr.energy_wh == 0.001

    # 3. macOS battery discharging vs AC plugged-in (honest unknown on AC)
    discharging_out = nl.join(
        [
            '"ExternalConnected" = No',
            '"Voltage" = 12000',
            '"InstantAmperage" = -2000',  # 24.0 W
        ]
    )
    mac_dc = MacOSBatteryEnergyProbe(ioreg_runner=lambda: discharging_out)
    assert mac_dc.is_available() is True
    mw = mac_dc.start_window()
    time.sleep(0.01)
    mr = mac_dc.finish_window(mw)
    assert mr.measured is True
    assert mr.average_watts == 24.0
    assert mr.energy_wh is not None and mr.energy_wh > 0.0

    ac_out = nl.join(
        [
            '"ExternalConnected" = Yes',
            '"Voltage" = 12400',
            '"InstantAmperage" = 0',
        ]
    )
    mac_ac = MacOSBatteryEnergyProbe(ioreg_runner=lambda: ac_out)
    assert mac_ac.is_available() is False
    mr_ac = mac_ac.finish_window(mac_ac.start_window())
    assert mr_ac.measured is False
    assert mr_ac.energy_wh is None

    # 4. Smart-plug HTTP: Shelly Gen2 cumulative Wh + Tasmota instantaneous power
    shelly = SmartPlugHttpEnergyProbe(
        url="http://plug.local/rpc/Switch.GetStatus",
        client=_FakeSmartPlugHttpClient(
            [
                {"apower": 35.0, "aenergy": {"total": 100.0}},
                {"apower": 35.0, "aenergy": {"total": 100.25}},
            ]
        ),
    )
    sr = shelly.finish_window(shelly.start_window())
    assert sr.measured is True
    assert sr.energy_wh == 0.25

    tasmota = SmartPlugHttpEnergyProbe(
        url="http://tasmota.local/cm?cmnd=Status%208",
        client=_FakeSmartPlugHttpClient(
            [
                {"StatusSNS": {"ENERGY": {"Power": 40.0, "Total": 1.0}}},
                {"StatusSNS": {"ENERGY": {"Power": 44.0, "Total": 1.0}}},
            ]
        ),
    )
    tw = tasmota.start_window()
    time.sleep(0.01)
    tr = tasmota.finish_window(tw)
    assert tr.measured is True
    assert tr.average_watts == 42.0
    assert tr.energy_wh is not None and tr.energy_wh > 0.0

    # 5. CSV watt-meter
    csv_path = tmp_path / "meter.csv"
    csv_path.write_text(f"timestamp,watts{nl}{time.time():.2f},30.0{nl}", encoding="utf-8")
    csv_probe = CsvWattMeterProbe(csv_path=csv_path)
    cw = csv_probe.start_window()
    time.sleep(0.01)
    cr = csv_probe.finish_window(cw)
    assert cr.measured is True
    assert cr.average_watts == 30.0

    # 6. Factory parser
    assert isinstance(create_energy_probe("unknown"), UnknownEnergyProbe)
    assert isinstance(create_energy_probe("fixed:25"), StaticWattMeterProbe)
    assert isinstance(create_energy_probe(f"csv:{csv_path}"), CsvWattMeterProbe)
    assert isinstance(create_energy_probe("http://192.168.1.99/status"), SmartPlugHttpEnergyProbe)


def test_live_llm_pool_worker_reproduction_anti_fabrication_and_energy_aggregation(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'llm_pool.db'}"
    node_app = create_node_app(database_url=db_url, require_pairing_for_remote=False)

    with TestClient(node_app) as tc:
        coord = PoolCoordinatorClient(coordinator_url="http://testserver", client=tc)
        unit_spec = UnitSpec(
            unit_id="claim-live-1",
            payload={
                "item_id": "claim-live-1",
                "prompt": "Evidence [REC-1] confirms output is 1.2 L/min. Is claim supported?",
                "evidence_records": [
                    {
                        "record_id": "REC-1",
                        "origin_source_id": "lab-sensor-origin-1",
                        "content": "Flow meter recorded 1.2 L/min.",
                    }
                ],
            },
            required_memory_gb=2.0,
        )
        coord.submit_job(
            job_id="job-llm-verified",
            submitter_id="alice",
            origin_device_id="phone-alice",
            unit_specs=[unit_spec],
            required_independent_evidence=0,
        )

        w_compute = PoolWorker(
            config=WorkerConfig(
                device_id="llm-compute-1",
                owner_id="owner-a",
                policy=StandingPolicy(require_verified_evidence=False),
                offered_memory_gb=8.0,
                can_verify=False,
            ),
            client=PoolCoordinatorClient(coordinator_url="http://testserver", client=tc),
            unit_executor=make_llm_claim_executor(
                MockBackend(profile="specialized"),
                model_ref="mock-qwen25-1.5b",
            ),
            condition_probe=_ready_host,
            energy_probe=StaticWattMeterProbe(watts=36.0),
        )
        w_verify = PoolWorker(
            config=WorkerConfig(
                device_id="llm-verify-1",
                owner_id="owner-b",
                policy=StandingPolicy(require_verified_evidence=False),
                offered_memory_gb=8.0,
                max_concurrent_units=0,
                can_verify=True,
            ),
            client=PoolCoordinatorClient(coordinator_url="http://testserver", client=tc),
            unit_verifier=make_llm_claim_verifier(
                MockBackend(profile="specialized"),
                model_ref="mock-qwen25-1.5b",
            ),
            condition_probe=_ready_host,
        )
        w_compute.enroll()
        w_verify.enroll()

        t_exec = w_compute.run_once()
        assert t_exec.units_executed == 1
        assert t_exec.energy_wh is not None
        assert w_compute.measured_energy_units == 1

        t_ver = w_verify.run_once()
        assert t_ver.units_verified == 1

        export = coord.export_job("job-llm-verified")
        assert export.status.state == "Completed"
        tel = compute_job_telemetry(export, devices=coord.list_devices())
        assert tel.energy_wh is not None and tel.energy_wh >= 0.0
        assert tel.energy_per_case_wh != "unknown"
        assert "static_watt_meter" in tel.energy_probe_sources

        # Adversarial fabricated citation MUST be rejected -> unit becomes Disputed
        coord.submit_job(
            job_id="job-llm-fab",
            submitter_id="alice",
            origin_device_id="phone-alice",
            unit_specs=[unit_spec.model_copy(update={"unit_id": "claim-fab-1"})],
            required_independent_evidence=0,
        )
        w_bad = PoolWorker(
            config=WorkerConfig(
                device_id="llm-bad-1",
                owner_id="owner-c",
                policy=StandingPolicy(require_verified_evidence=False),
                offered_memory_gb=8.0,
                can_verify=False,
            ),
            client=PoolCoordinatorClient(coordinator_url="http://testserver", client=tc),
            unit_executor=make_llm_claim_executor(
                _FabricatingBackend(),
                model_ref="adversarial-model",
            ),
            condition_probe=_ready_host,
        )
        w_compute.withdraw(reason="switch_to_bad_worker_test")
        w_bad.enroll()
        w_bad.run_once()
        w_verify.run_once()

        fab_units = coord.list_units("job-llm-fab")
        assert fab_units[0].state == "Disputed"


def test_two_owner_pilot_with_live_llm_backend_and_watt_meter(tmp_path: Path) -> None:
    report = run_two_owner_http_pilot(
        benchmarks_dir=Path("benchmarks"),
        suite="truth_evidence_pilot_100",
        max_claims=4,
        worker_counts=[1, 2],
        unit_delay_s=0.0,
        backend="mock",
        model_ref="mock-qwen25-1.5b",
        energy_probe_spec="fixed:28.0",
        database_url=f"sqlite:///{tmp_path / 'pilot_llm.db'}",
        artifacts_dir=tmp_path / "artifacts",
    )
    assert report.executor_backend == "mock"
    assert report.quarter_end_summary.completed_jobs == 3
    assert report.quarter_end_summary.total_per_job_human_approvals == 0
    assert report.quarter_end_summary.total_capacity_only_failures == 0
    for pt in report.scaling_report.points:
        assert pt.telemetry.energy_per_case_wh != "unknown"
        assert "static_watt_meter" in pt.telemetry.energy_probe_sources


@pytest.mark.parametrize("metered", [False, True])
def test_remote_wan_pilot_harness_signed_telemetry_and_manifest(
    tmp_path: Path, metered: bool
) -> None:
    db_url = f"sqlite:///{tmp_path / 'wan_pilot.db'}"
    node_app = create_node_app(database_url=db_url, require_pairing_for_remote=False)

    with TestClient(node_app) as tc:
        locked = _LockedHttpClient(tc)
        stop_workers = threading.Event()

        w_owner_a = PoolWorker(
            config=WorkerConfig(
                device_id="wan-node-a",
                owner_id="owner-a-remote",
                hardware_class="laptop",
                policy=StandingPolicy(
                    allowed_workload_classes=["public_truth_eval"],
                    max_memory_gb=8.0,
                ),
                offered_memory_gb=8.0,
                max_concurrent_units=1,
                can_verify=False,
            ),
            client=PoolCoordinatorClient(coordinator_url="http://testserver", client=locked),
            unit_executor=make_llm_claim_executor(
                MockBackend(profile="specialized"),
                model_ref="mock-gemma3-1b",
            ),
            condition_probe=_ready_host,
            energy_probe=StaticWattMeterProbe(watts=18.5),
        )
        w_owner_b = PoolWorker(
            config=WorkerConfig(
                device_id="wan-node-b",
                owner_id="owner-b-remote",
                hardware_class="old_pc",
                policy=StandingPolicy(
                    allowed_workload_classes=["public_truth_eval"],
                    max_memory_gb=8.0,
                ),
                offered_memory_gb=8.0,
                max_concurrent_units=0,
                can_verify=True,
            ),
            client=PoolCoordinatorClient(coordinator_url="http://testserver", client=locked),
            unit_verifier=make_llm_claim_verifier(
                MockBackend(profile="specialized"),
                model_ref="mock-gemma3-1b",
            ),
            condition_probe=_ready_host,
        )
        w_owner_a.enroll()
        w_owner_b.enroll()

        def _worker_bg(worker: PoolWorker) -> None:
            while not stop_workers.is_set():
                worker.run_once()
                time.sleep(0.005)

        t_a = threading.Thread(target=_worker_bg, args=(w_owner_a,), daemon=True)
        t_b = threading.Thread(target=_worker_bg, args=(w_owner_b,), daemon=True)
        t_a.start()
        t_b.start()

        try:
            signer = Ed25519KeyPair(key_id="wan-operator-test")
            readings = iter([10.0, 12.0, 20.0, 25.0])
            report = run_remote_wan_pilot(
                read_wall_wh=(lambda label, when: next(readings)) if metered else None,
                wall_meter_id="test-meter" if metered else None,
                coordinator_url="http://testserver",
                client=PoolCoordinatorClient(coordinator_url="http://testserver", client=locked),
                benchmarks_dir=Path("benchmarks"),
                suite="truth_evidence_pilot_100",
                max_claims=4,
                stage_labels=["stage_1_remote", "stage_2_remote"],
                min_workers=1,
                require_multi_owner=True,
                wait_for_workers_timeout_s=5.0,
                stage_timeout_s=15.0,
                poll_interval_s=0.01,
                signer_keypair=signer,
                artifacts_dir=tmp_path / "artifacts",
            )
        finally:
            stop_workers.set()
            t_a.join(timeout=2.0)
            t_b.join(timeout=2.0)

    if metered:
        assert [stage.telemetry.energy_wh for stage in report.stages] == [2.0, 5.0]
        signed = report.signed_summary_envelope.payload["stages"]
        assert signed[1]["wall_meter_id"] == "test-meter" and signed[1]["end_wh"] == 25.0
    assert len(report.stages) == 2
    assert report.quarter_end_summary.completed_jobs == 2
    assert report.quarter_end_summary.total_per_job_human_approvals == 0
    assert report.quarter_end_summary.total_capacity_only_failures == 0
    assert report.stages[0].telemetry.energy_per_case_wh != "unknown"
    assert "static_watt_meter" in report.stages[0].telemetry.energy_probe_sources

    # Cryptographic verification of signed Quarter-End summary
    assert verify_signed_envelope(
        report.signed_summary_envelope,
        expected_public_key_hex=report.signer_public_key_hex,
        require_multihash=True,
    )

    # Verify saved artifacts & SHA-256 manifest
    assert report.artifact_dir is not None
    art = Path(report.artifact_dir)
    manifest = json.loads((art / "manifest.json").read_text(encoding="utf-8"))
    for fname, expected_sha in manifest["files"].items():
        actual_sha = sha256_bytes((art / fname).read_bytes())
        assert actual_sha == expected_sha


def test_cli_pool_pilot_llm_and_wan_pilot_help(tmp_path: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "pool",
            "pilot",
            "--max-claims",
            "3",
            "--workers",
            "1",
            "--backend",
            "mock",
            "--model-ref",
            "mock-qwen25",
            "--energy-probe",
            "fixed:22.0",
        ],
        env={"SIRI_ARTIFACTS_DIR": str(tmp_path / "artifacts"), "COLUMNS": "160"},
    )
    assert res.exit_code == 0, res.stdout
    assert "backend=mock" in res.stdout
    assert "calibrated_watt_meter(22.0W)" in res.stdout

    import re as _re

    help_res = runner.invoke(
        app,
        ["pool", "wan-pilot", "--help"],
        env={"NO_COLOR": "1", "COLUMNS": "160"},
    )
    assert help_res.exit_code == 0
    plain_help = _re.sub(r"\x1b\[[0-9;]*m", "", help_res.stdout)
    assert "--coordinator-url" in plain_help
    assert "--energy-wh" in plain_help
