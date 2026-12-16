"""Passive, local inventory hints. Never open an input or return OS device identifiers."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from threading import Lock

# USB HID Usage Tables, Sensors page (0x20). Device orientation is not an accelerometer.
_HID = {
    0x3B: "proximity",
    0x41: "light",
    0x73: "acceleration",
    0x76: "rotation",
    0x79: "acceleration",
    0x7A: "rotation",
    0x7B: "gravity",
    0x7C: "linear",
    0xC2: "magnetic",
}
_IIO = {
    "accel": "acceleration",
    "anglvel": "rotation",
    "illuminance": "light",
    "magn": "magnetic",
    "pressure": "barometer",
    "proximity": "proximity",
}


def _read(*args: str) -> str:
    try:
        return subprocess.run(
            args, capture_output=True, check=True, timeout=2, text=True, errors="replace"
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _mac() -> set[str]:
    result: set[str] = set()
    listing = _read("/usr/bin/hidutil", "list", "--matching", '{"PrimaryUsagePage":32}')
    for line in listing.splitlines():
        # VendorID ProductID LocationID UsagePage Usage ...
        columns = line.split(maxsplit=5)
        if len(columns) >= 5 and columns[3] == "32" and columns[4].isdigit():
            name = _HID.get(int(columns[4]))
            if name:
                result.add(name)
    try:
        data = json.loads(
            _read("/usr/sbin/system_profiler", "SPAudioDataType", "SPCameraDataType", "-json")
        )
        if data.get("SPCameraDataType"):
            result.add("camera")
        for group in data.get("SPAudioDataType", []):
            if any("coreaudio_device_input" in device for device in group.get("_items", [])):
                result.add("mic")
    except (AttributeError, TypeError, ValueError):
        pass
    return result


def _linux(root: Path) -> set[str]:
    # Check channel metadata only. Opening raw attributes can power up hardware.
    return {
        _IIO[key]
        for entry in root.glob("bus/iio/devices/iio:device*/in_*")
        if (key := entry.name.split("_")[1]) in _IIO
    }


class SensorInventory:
    """Coalesce simultaneous requests and keep only category names for a short time."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._expires = 0.0
        self._detected: list[str] = []

    def detected(self) -> list[str]:
        with self._lock:
            if time.monotonic() >= self._expires:
                names: set[str] = set()
                if sys.platform == "darwin":
                    names = _mac()
                elif sys.platform == "linux":
                    names = _linux(Path("/sys"))
                self._detected = sorted(names)
                self._expires = time.monotonic() + 2
            return self._detected
