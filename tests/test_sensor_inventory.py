"""Passive desktop discovery is local and returns only coarse capability hints."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from siri.config import SiriSettings
from siri.node import sensor_inventory as inventory
from siri.node.desktop import LocalChat, desktop_app


def test_mac_inventory(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def read(*args: str) -> str:
        calls.append(args[0])
        if args[0].endswith("hidutil"):
            return "1 2 3 32 138 private\n1 2 3 32 118 gyro\n1 2 3 1 115 other"
        return (
            '{"SPCameraDataType":[{"_name":"private"}],'
            '"SPAudioDataType":[{"_items":[{"coreaudio_device_input":1}]}]}'
        )

    monkeypatch.setattr(inventory, "_read", read)
    monkeypatch.setattr(sys, "platform", "darwin")
    cache = inventory.SensorInventory()
    assert cache.detected() == ["camera", "mic", "rotation"]
    assert cache.detected() == ["camera", "mic", "rotation"]
    assert len(calls) == 2
    monkeypatch.setattr(inventory, "_read", lambda *args: "")
    assert inventory._mac() == set()


def test_linux_channel_names_only(tmp_path: Path) -> None:
    folder = tmp_path / "bus/iio/devices/iio:device0"
    folder.mkdir(parents=True)
    for channel in ("in_accel_x_raw", "in_accel_y_raw", "in_pressure_raw", "in_unknown"):
        (folder / channel).mkdir()
    assert inventory._linux(tmp_path) == {"acceleration", "barometer"}


def test_only_same_origin_desktop_can_read_inventory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inventory.SensorInventory, "detected", lambda self: ["mic"])
    with TestClient(desktop_app(LocalChat(SiriSettings()))) as client:
        url = "/api/desktop/sensors"
        headers = {"X-SIRI-Workspace": "1"}
        assert client.get(url).status_code == 403
        for bad in ({"Origin": "https://example.org"}, {"Forwarded": "anything"}):
            assert client.get(url, headers=headers | bad).status_code == 403
        response = client.get(url, headers=headers)
        assert response.json() == {"detected": ["mic"]}
        assert response.headers["cache-control"] == "no-store"
        assert 'data-desktop="1"' in client.get("/live/").text
        assert client.get("/live/discovery.js").is_success
