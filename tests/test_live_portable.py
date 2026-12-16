"""Device-only and node entry points have different trust and persistence boundaries."""

from __future__ import annotations

import json
import platform
import re
import shutil
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from siri import provenance
from siri.live import WEB, setup_media
from siri.live.schema import Sensor
from siri.node.daemon import probe_live_host_conditions
from siri.node.export_pwa import export_github_pages_pwa
from siri.node.server import create_node_app
from siri.observations.units import convert_measurement


def test_windows_memory_and_unavailable_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    if platform.system() == "Windows":
        measured = provenance._windows_memory()
        assert measured is not None and 0 < measured[1] <= measured[0]
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(provenance, "_windows_memory", lambda: (16 * 2**30, 3 * 2**30))
    assert provenance.collect_hardware_profile()["memory_gb"] == 16
    assert probe_live_host_conditions().available_ram_gb == 3
    monkeypatch.setattr(provenance, "_windows_memory", lambda: None)
    assert probe_live_host_conditions().available_ram_gb == 0


def test_export_matches_published_assets(tmp_path: Path) -> None:
    result = export_github_pages_pwa(tmp_path)
    assert 'href="./live/"' in (tmp_path / "index.html").read_text(encoding="utf-8")
    assert (tmp_path / "sw.js").read_bytes() == (WEB.parent / "sw.js").read_bytes()
    for name in (
        "index.html",
        "audio-worklet.js",
        "capture.js",
        "sensors.js",
        "discovery.js",
        "device.js",
        "models.js",
        "assets.json",
    ):
        assert "live/" + name in result.files_written
        assert (tmp_path / "live" / name).read_bytes() == (WEB / name).read_bytes()
    manifest = json.loads((tmp_path / "live" / "assets.json").read_bytes())
    assert {f["group"] for f in manifest.values()} == {"vision", "speech", "language", "runtime"}
    for path, file in manifest.items():
        assert ".." not in path and not path.startswith("/")
        assert file["url"].startswith(("https://huggingface.co/", "https://cdn.jsdelivr.net/"))
        assert re.fullmatch("[a-f0-9]{64}", file["sha256"])
        assert file["size"] > 0


def test_server_uses_local_journal_and_no_device_storage_script(tmp_path: Path) -> None:
    with TestClient(create_node_app(database_url=f"sqlite:///{tmp_path / 'test.db'}")) as c:
        page = c.get("/live").text
        assert '<script src="./device.js">' not in page
        assert '<script src="/api/live/sensors.js">' in page
        assert c.get("/api/live/sensors.js").is_success
        assert '<script src="/live/discovery.js">' in page
        assert c.get("/live/discovery.js").is_success
        assert c.get("/api/desktop/sensors").status_code != 200
        assert "function init" in c.get("/api/live/capture.js").text
        assert c.get("/api/live/device.js").status_code == 401
        assert '<script src="./device.js">' in c.get("/live/").text
        assert c.get("/live/device.js").is_success
        assert c.get("/live", headers={"origin": "https://other.example"}).status_code == 403


def test_portable_recognition_needs_both_files_and_both_engines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = [(tmp_path / "weights", "", "", 1), (tmp_path / "labels", "", "", 1)]
    monkeypatch.setattr(setup_media, "VISION_FILES", items)
    monkeypatch.setattr(setup_media, "vision_path", lambda: tmp_path / "absent")
    monkeypatch.setattr(setup_media, "find_spec", Mock(return_value=True))
    monkeypatch.setattr(shutil, "which", Mock(return_value="tesseract"))
    items[0][0].touch()
    assert setup_media.vision_backend() is None
    items[1][0].touch()
    assert setup_media.vision_backend() == "tesseract-mobilenet"
    monkeypatch.setattr(setup_media, "find_spec", Mock(return_value=None))
    assert setup_media.vision_backend() is None


def test_device_units_preserve_physical_dimensions() -> None:
    for unit in ("m", "m/s", "deg", "deg/s", "rad/s", "uT", "lux", "%", "bpm", "cm", "hPa"):
        Sensor(kind="sensor", source="probe.x", session="run", sequence=0, value=1.0, unit=unit)
    assert convert_measurement(value=90, uncertainty=3, from_unit="bpm", to_unit="Hz") == (
        1.5,
        0.05,
    )
    with pytest.raises(ValueError):
        convert_measurement(value=1, uncertainty=0, from_unit="deg", to_unit="deg/s")
