"""Pluggable hardware watt-meter and host energy probes for cooperative pool telemetry.

Strictly preserves SIRI's epistemic honesty boundary:
- When a real hardware meter or OS energy counter is attached and readable, reports exact Wh
  measured over the unit execution window (`measured=True`).
- When no real meter is available (or a host is plugged in without a wall watt-meter / RAPL),
  honestly returns `energy_wh=None` (`measured=False`, rendered as `"unknown"` in telemetry)
  rather than fabricating synthetic wattage numbers.
"""

from __future__ import annotations

import csv
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, Field

EnergySourceKind = Literal[
    "unknown",
    "linux_rapl",
    "macos_battery",
    "smart_plug_http",
    "csv_meter",
    "static_watt_meter",
]


class EnergyReading(BaseModel):
    """Measured (or honestly unknown) energy consumption over a work-unit execution window."""

    probe_name: str
    source_kind: EnergySourceKind
    energy_wh: float | None = Field(default=None, ge=0.0)
    average_watts: float | None = Field(default=None, ge=0.0)
    duration_seconds: float = Field(ge=0.0)
    measured: bool = False
    notes: str = ""


@dataclass(frozen=True)
class EnergyWindow:
    """Opaque start-of-window capture produced by an EnergyProbe."""

    started_monotonic: float
    started_epoch: float
    start_energy_wh: float | None = None
    start_energy_uj: int | None = None
    start_watts: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class EnergyProbe(Protocol):
    """Protocol implemented by all hardware watt-meter and OS energy probes."""

    probe_name: str
    source_kind: EnergySourceKind

    def start_window(self) -> EnergyWindow:
        """Capture baseline energy counter/power draw at the start of a work unit."""
        ...

    def finish_window(self, window: EnergyWindow) -> EnergyReading:
        """Compute energy consumed between `window` and now (or return unknown if unavailable)."""
        ...


class UnknownEnergyProbe:
    """Honest default probe when no hardware watt-meter or OS counter is attached."""

    probe_name: str = "unknown"
    source_kind: EnergySourceKind = "unknown"

    def start_window(self) -> EnergyWindow:
        return EnergyWindow(started_monotonic=time.monotonic(), started_epoch=time.time())

    def finish_window(self, window: EnergyWindow) -> EnergyReading:
        dt = max(0.0, time.monotonic() - window.started_monotonic)
        return EnergyReading(
            probe_name=self.probe_name,
            source_kind="unknown",
            energy_wh=None,
            average_watts=None,
            duration_seconds=round(dt, 6),
            measured=False,
            notes="No hardware watt-meter attached; energy reported as unknown.",
        )


class StaticWattMeterProbe:
    """Operator-calibrated steady watt-meter probe (e.g., Kill-A-Watt reading entered by owner)."""

    source_kind: EnergySourceKind = "static_watt_meter"

    def __init__(self, watts: float, *, label: str = "calibrated_watt_meter") -> None:
        if watts <= 0.0:
            raise ValueError("StaticWattMeterProbe requires watts > 0.")
        self.watts = float(watts)
        self.probe_name = f"{label}({self.watts:.1f}W)"

    def start_window(self) -> EnergyWindow:
        return EnergyWindow(
            started_monotonic=time.monotonic(),
            started_epoch=time.time(),
            start_watts=self.watts,
        )

    def finish_window(self, window: EnergyWindow) -> EnergyReading:
        dt = max(0.0, time.monotonic() - window.started_monotonic)
        energy_wh = round(self.watts * (dt / 3600.0), 8)
        return EnergyReading(
            probe_name=self.probe_name,
            source_kind="static_watt_meter",
            energy_wh=energy_wh,
            average_watts=round(self.watts, 4),
            duration_seconds=round(dt, 6),
            measured=True,
            notes="Computed from operator-calibrated external watt-meter draw.",
        )


class LinuxRaplEnergyProbe:
    """Reads Linux Intel/AMD RAPL sysfs microjoule counters with wraparound handling."""

    probe_name: str = "linux_rapl"
    source_kind: EnergySourceKind = "linux_rapl"

    def __init__(
        self,
        energy_uj_path: Path = Path("/sys/class/powercap/intel-rapl:0/energy_uj"),
        max_range_uj_path: Path = Path("/sys/class/powercap/intel-rapl:0/max_energy_range_uj"),
    ) -> None:
        self.energy_uj_path = energy_uj_path
        self.max_range_uj_path = max_range_uj_path

    def is_available(self) -> bool:
        try:
            return self.energy_uj_path.exists() and self._read_energy_uj() is not None
        except OSError:
            return False

    def _read_energy_uj(self) -> int | None:
        try:
            raw = self.energy_uj_path.read_text(encoding="utf-8").strip()
            return int(raw)
        except (OSError, ValueError):
            return None

    def _read_max_range_uj(self) -> int | None:
        try:
            raw = self.max_range_uj_path.read_text(encoding="utf-8").strip()
            return int(raw)
        except (OSError, ValueError):
            return None

    def start_window(self) -> EnergyWindow:
        return EnergyWindow(
            started_monotonic=time.monotonic(),
            started_epoch=time.time(),
            start_energy_uj=self._read_energy_uj(),
        )

    def finish_window(self, window: EnergyWindow) -> EnergyReading:
        dt = max(0.0, time.monotonic() - window.started_monotonic)
        end_uj = self._read_energy_uj()
        if window.start_energy_uj is None or end_uj is None:
            return EnergyReading(
                probe_name=self.probe_name,
                source_kind="linux_rapl",
                energy_wh=None,
                average_watts=None,
                duration_seconds=round(dt, 6),
                measured=False,
                notes="Linux RAPL energy_uj counter unavailable or unreadable.",
            )

        delta_uj = end_uj - window.start_energy_uj
        if delta_uj < 0:
            max_range = self._read_max_range_uj()
            if max_range is None or max_range <= 0:
                return EnergyReading(
                    probe_name=self.probe_name,
                    source_kind="linux_rapl",
                    energy_wh=None,
                    average_watts=None,
                    duration_seconds=round(dt, 6),
                    measured=False,
                    notes="RAPL counter wrapped without readable max_energy_range_uj.",
                )
            delta_uj += max_range

        energy_wh = round(delta_uj / 3_600_000_000.0, 8)
        avg_w = round((delta_uj / 1_000_000.0) / dt, 4) if dt > 0 else 0.0
        return EnergyReading(
            probe_name=self.probe_name,
            source_kind="linux_rapl",
            energy_wh=energy_wh,
            average_watts=avg_w,
            duration_seconds=round(dt, 6),
            measured=True,
            notes=f"Measured via RAPL counter ({delta_uj} uJ).",
        )


def _parse_ioreg_battery_watts(output: str) -> tuple[float | None, bool]:
    """Extract instantaneous discharge watts & AC state from `ioreg -rn AppleSmartBattery`.

    Returns `(watts, is_discharging)`. When on AC power without wall meter data, returns
    `(None, False)` so wall draw is never guessed.
    """
    ext_match = re.search(r'"ExternalConnected"\s*=\s*(Yes|No)', output)
    is_external = ext_match is not None and ext_match.group(1) == "Yes"

    volt_match = re.search(r'"Voltage"\s*=\s*(\d+)', output)
    amp_match = re.search(r'"InstantAmperage"\s*=\s*(-?\d+)', output)
    if volt_match is None or amp_match is None:
        return None, False

    voltage_mv = int(volt_match.group(1))
    raw_amp = int(amp_match.group(1))
    # macOS ioreg may emit signed 64-bit two's complement unsigned integers for negative mA
    if raw_amp > (1 << 63):
        raw_amp -= 1 << 64

    if is_external or raw_amp >= 0:
        return None, False

    watts = abs(raw_amp) * voltage_mv / 1_000_000.0
    return round(watts, 4), True


class MacOSBatteryEnergyProbe:
    """Measures real battery discharge power via `ioreg -rn AppleSmartBattery` (no sudo required).

    When the laptop is plugged into AC power (where battery discharge is zero and wall draw is
    unobserved without an external smart plug), honestly returns `measured=False` (`unknown`).
    """

    probe_name: str = "macos_battery"
    source_kind: EnergySourceKind = "macos_battery"

    def __init__(self, *, ioreg_runner: Callable[[], str] | None = None) -> None:
        self._ioreg_runner = ioreg_runner or self._default_ioreg_runner

    @staticmethod
    def _default_ioreg_runner() -> str:
        if sys.platform != "darwin":
            return ""
        try:
            proc = subprocess.run(
                ["ioreg", "-rn", "AppleSmartBattery"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            return proc.stdout if proc.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""

    def _sample_watts(self) -> float | None:
        raw = self._ioreg_runner()
        if not raw:
            return None
        watts, discharging = _parse_ioreg_battery_watts(raw)
        return watts if discharging else None

    def is_available(self) -> bool:
        return self._sample_watts() is not None

    def start_window(self) -> EnergyWindow:
        return EnergyWindow(
            started_monotonic=time.monotonic(),
            started_epoch=time.time(),
            start_watts=self._sample_watts(),
        )

    def finish_window(self, window: EnergyWindow) -> EnergyReading:
        dt = max(0.0, time.monotonic() - window.started_monotonic)
        end_watts = self._sample_watts()
        samples = [w for w in (window.start_watts, end_watts) if w is not None]
        if not samples:
            return EnergyReading(
                probe_name=self.probe_name,
                source_kind="macos_battery",
                energy_wh=None,
                average_watts=None,
                duration_seconds=round(dt, 6),
                measured=False,
                notes="Host on AC power or AppleSmartBattery telemetry unavailable.",
            )
        avg_w = sum(samples) / len(samples)
        energy_wh = round(avg_w * (dt / 3600.0), 8)
        return EnergyReading(
            probe_name=self.probe_name,
            source_kind="macos_battery",
            energy_wh=energy_wh,
            average_watts=round(avg_w, 4),
            duration_seconds=round(dt, 6),
            measured=True,
            notes="Measured via macOS AppleSmartBattery discharge telemetry.",
        )


def _extract_smart_plug_metrics(payload: Any) -> tuple[float | None, float | None]:
    """Parse `(watts, cumulative_energy_wh)` from Shelly, Tasmota, or generic JSON watt-meters."""
    if not isinstance(payload, dict):
        return None, None

    # 1. Generic SIRI / Home Assistant / custom meter format
    for w_key in ("watts", "power_w", "apower", "power"):
        val = payload.get(w_key)
        if isinstance(val, (int, float)):
            cum_wh: float | None = None
            raw_wh = payload.get("energy_wh")
            if isinstance(raw_wh, (int, float)):
                cum_wh = float(raw_wh)
            elif isinstance(payload.get("aenergy"), dict):
                tot = payload["aenergy"].get("total")
                if isinstance(tot, (int, float)):
                    cum_wh = float(tot)
            return float(val), cum_wh

    # 2. Shelly Gen1 `/status` -> {"meters": [{"power": ..., "total": watt-minutes}]}
    meters = payload.get("meters")
    if isinstance(meters, list) and meters and isinstance(meters[0], dict):
        m0 = meters[0]
        p = m0.get("power")
        t_wm = m0.get("total")
        watts = float(p) if isinstance(p, (int, float)) else None
        cum_wh = (float(t_wm) / 60.0) if isinstance(t_wm, (int, float)) else None
        if watts is not None or cum_wh is not None:
            return watts, cum_wh

    # 3. Tasmota `/cm?cmnd=Status%208` -> {"StatusSNS": {"ENERGY": {"Power": W, "Total": kWh}}}
    sns = payload.get("StatusSNS")
    if isinstance(sns, dict) and isinstance(sns.get("ENERGY"), dict):
        en = sns["ENERGY"]
        p = en.get("Power")
        tot_kwh = en.get("Total")
        watts = float(p) if isinstance(p, (int, float)) else None
        cum_wh = (float(tot_kwh) * 1000.0) if isinstance(tot_kwh, (int, float)) else None
        if watts is not None or cum_wh is not None:
            return watts, cum_wh

    return None, None


class SmartPlugHttpEnergyProbe:
    """Polls a local HTTP smart-plug / inline watt-meter (Shelly, Tasmota, or generic JSON)."""

    source_kind: EnergySourceKind = "smart_plug_http"

    def __init__(
        self,
        url: str,
        *,
        timeout_s: float = 2.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.url = url
        self.probe_name = f"smart_plug_http({url})"
        self._timeout_s = timeout_s
        from siri.node.network import in_process

        self._client = in_process(client) if client is not None else None

    def _poll(self) -> tuple[float | None, float | None]:
        try:
            if self._client is not None:
                resp = self._client.get(self.url, timeout=self._timeout_s)
            else:
                from siri.node.network import service_access

                service_access(self.url)
                resp = httpx.get(self.url, timeout=self._timeout_s, trust_env=False)
            if getattr(resp, "status_code", 500) >= 400:
                return None, None
            return _extract_smart_plug_metrics(resp.json())
        except Exception:
            return None, None

    def start_window(self) -> EnergyWindow:
        watts, cum_wh = self._poll()
        return EnergyWindow(
            started_monotonic=time.monotonic(),
            started_epoch=time.time(),
            start_energy_wh=cum_wh,
            start_watts=watts,
        )

    def finish_window(self, window: EnergyWindow) -> EnergyReading:
        dt = max(0.0, time.monotonic() - window.started_monotonic)
        end_watts, end_cum_wh = self._poll()

        # Prefer exact cumulative meter counter delta when monotonically non-decreasing & positive
        if (
            window.start_energy_wh is not None
            and end_cum_wh is not None
            and end_cum_wh > window.start_energy_wh
        ):
            delta_wh = round(end_cum_wh - window.start_energy_wh, 8)
            avg_w = round(delta_wh / (dt / 3600.0), 4) if dt > 0 else 0.0
            return EnergyReading(
                probe_name=self.probe_name,
                source_kind="smart_plug_http",
                energy_wh=delta_wh,
                average_watts=avg_w,
                duration_seconds=round(dt, 6),
                measured=True,
                notes="Measured from smart-plug cumulative Wh counter.",
            )

        samples = [w for w in (window.start_watts, end_watts) if w is not None and w >= 0.0]
        if samples:
            avg_w = sum(samples) / len(samples)
            energy_wh = round(avg_w * (dt / 3600.0), 8)
            return EnergyReading(
                probe_name=self.probe_name,
                source_kind="smart_plug_http",
                energy_wh=energy_wh,
                average_watts=round(avg_w, 4),
                duration_seconds=round(dt, 6),
                measured=True,
                notes="Integrated from smart-plug instantaneous watts.",
            )

        return EnergyReading(
            probe_name=self.probe_name,
            source_kind="smart_plug_http",
            energy_wh=None,
            average_watts=None,
            duration_seconds=round(dt, 6),
            measured=False,
            notes="Smart-plug endpoint unreachable or returned unrecognized payload.",
        )


class CsvWattMeterProbe:
    """Reads real watt-meter readings from a CSV log (`timestamp,watts` or `watts`)."""

    source_kind: EnergySourceKind = "csv_meter"

    def __init__(self, csv_path: Path) -> None:
        self.csv_path = csv_path
        self.probe_name = f"csv_meter({csv_path.name})"

    def _read_rows(self) -> list[dict[str, str]]:
        if not self.csv_path.exists():
            return []
        try:
            with self.csv_path.open("r", encoding="utf-8", newline="") as fh:
                return list(csv.DictReader(fh))
        except OSError:
            return []

    def start_window(self) -> EnergyWindow:
        return EnergyWindow(started_monotonic=time.monotonic(), started_epoch=time.time())

    def finish_window(self, window: EnergyWindow) -> EnergyReading:
        end_epoch = time.time()
        dt = max(0.0, time.monotonic() - window.started_monotonic)
        rows = self._read_rows()
        if not rows:
            return EnergyReading(
                probe_name=self.probe_name,
                source_kind="csv_meter",
                energy_wh=None,
                average_watts=None,
                duration_seconds=round(dt, 6),
                measured=False,
                notes=f"CSV watt-meter file '{self.csv_path}' missing or empty.",
            )

        window_watts: list[float] = []
        all_watts: list[float] = []
        for row in rows:
            raw_w = row.get("watts") or row.get("power_w") or row.get("W")
            if raw_w is None:
                continue
            try:
                w = float(raw_w)
            except ValueError:
                continue
            if w < 0.0:
                continue
            all_watts.append(w)
            raw_ts = row.get("timestamp") or row.get("epoch")
            if raw_ts is not None:
                try:
                    ts = float(raw_ts)
                    if window.started_epoch - 1.0 <= ts <= end_epoch + 1.0:
                        window_watts.append(w)
                except ValueError:
                    pass

        chosen = window_watts or all_watts
        if not chosen:
            return EnergyReading(
                probe_name=self.probe_name,
                source_kind="csv_meter",
                energy_wh=None,
                average_watts=None,
                duration_seconds=round(dt, 6),
                measured=False,
                notes="CSV watt-meter contained no valid numeric watt samples.",
            )

        avg_w = sum(chosen) / len(chosen)
        energy_wh = round(avg_w * (dt / 3600.0), 8)
        return EnergyReading(
            probe_name=self.probe_name,
            source_kind="csv_meter",
            energy_wh=energy_wh,
            average_watts=round(avg_w, 4),
            duration_seconds=round(dt, 6),
            measured=True,
            notes=f"Integrated from {len(chosen)} CSV watt-meter sample(s).",
        )


def create_energy_probe(spec: str = "unknown") -> EnergyProbe:
    """Instantiate an EnergyProbe from a CLI/config specification string.

    Supported specs:
    - `unknown` | `none` -> UnknownEnergyProbe (honest unknown fallback)
    - `auto` -> Linux RAPL if readable, else macOS battery if discharging, else unknown
    - `rapl` | `linux_rapl` -> LinuxRaplEnergyProbe
    - `macos_battery` -> MacOSBatteryEnergyProbe
    - `http://...` | `https://...` -> SmartPlugHttpEnergyProbe
    - `csv:<path>` -> CsvWattMeterProbe
    - `fixed:<watts>` -> StaticWattMeterProbe
    """
    cleaned = spec.strip()
    lower = cleaned.lower()

    if lower in {"", "unknown", "none"}:
        return UnknownEnergyProbe()
    if lower in {"rapl", "linux_rapl"}:
        return LinuxRaplEnergyProbe()
    if lower == "macos_battery":
        return MacOSBatteryEnergyProbe()
    if lower == "auto":
        rapl = LinuxRaplEnergyProbe()
        if rapl.is_available():
            return rapl
        mac = MacOSBatteryEnergyProbe()
        if mac.is_available():
            return mac
        return UnknownEnergyProbe()
    if lower.startswith("http://") or lower.startswith("https://"):
        return SmartPlugHttpEnergyProbe(url=cleaned)
    if lower.startswith("csv:"):
        return CsvWattMeterProbe(csv_path=Path(cleaned[4:]))
    if lower.startswith("fixed:"):
        watts = float(cleaned[6:])
        return StaticWattMeterProbe(watts=watts)

    raise ValueError(
        f"Unsupported energy probe spec '{spec}'. Use: unknown, auto, rapl, macos_battery, "
        "http(s)://<smart-plug-url>, csv:<path>, or fixed:<watts>."
    )
