"""Local comparisons only. No credit issuance, uploads or network release authority."""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import sys
import tempfile
import time
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from siri.knowledge import GUIDE, about_platform, library
from siri.live import WEB
from siri.provenance import sha256_file

if TYPE_CHECKING:
    from siri.node.engines import Capacity, Engine

POLICY_FILE = WEB / "engine-policy.json"
POLICY = json.loads(POLICY_FILE.read_bytes())
Task = Literal["general", "platform", "reasoning", "research", "distributed"]
METRICS = ("accuracy", "platform", "reliability", "speed", "memory", "energy", "storage")
TASKS: tuple[Task, ...] = ("general", "platform", "reasoning", "research", "distributed")
ROOT = Path("artifacts/local/model-comparisons")
TTL = 30 * 86400
# Include the test protocol itself in the identity, alongside the test items.
PROTOCOL = "local-comparison-v2"


def task_for(question: str) -> Task:
    if library().find(question) or about_platform(question):
        return "platform"
    if re.search(POLICY["reasoning"], question, re.I):
        return "reasoning"
    return "general"


def on_battery() -> bool:
    """Power source is independent of whether an energy counter is available."""
    try:
        if sys.platform == "darwin":
            from siri.pool.energy import MacOSBatteryEnergyProbe

            return MacOSBatteryEnergyProbe().is_available()
        if sys.platform == "win32":
            import ctypes

            status = ctypes.create_string_buffer(12)
            return bool(ctypes.windll.kernel32.GetSystemPowerStatus(status) and status.raw[0] == 0)
        return any(
            p.read_text().strip() == "Discharging"
            for p in Path("/sys/class/power_supply").glob("BAT*/status")
        )
    except (OSError, AttributeError, ValueError):
        return False


class Trial(BaseModel):
    """One complete pass over fixed items. No questions or generated text stored."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False, frozen=True)
    signature: str = Field(pattern=r"^[a-f0-9]{64}$")
    measured_at: int = Field(gt=0)
    general: int = Field(ge=0, le=len(POLICY["general"]))
    complex: int = Field(ge=0, le=len(POLICY["complex"]))
    evidence: int = Field(ge=0, le=len(POLICY["evidence"]))
    platform: int = Field(ge=0, le=len(POLICY["platform"]))
    seconds: float = Field(gt=0, le=86400)
    time_by_group: dict[str, float]
    wh_by_group: dict[str, float] | None = None
    peak_gib: float | None = Field(default=None, gt=0)
    energy_wh: float | None = Field(default=None, gt=0)
    source: Literal["macos_battery", "linux_rapl", "csv_meter", "smart_plug_http"] | None = None

    @model_validator(mode="after")
    def consistent(self) -> Trial:
        if (self.source is None) != (self.energy_wh is None):
            raise ValueError("Missing energy reading or source")
        for buckets, total in (
            (self.time_by_group, self.seconds),
            (self.wh_by_group, self.energy_wh),
        ):
            if total is None and buckets is None:
                continue
            if (
                not buckets
                or total is None
                or set(buckets) != {"general", "complex", "evidence", "platform"}
                or any(not 1e-10 < v < 1e6 for v in buckets.values())
                or not math.isclose(sum(buckets.values()), total)
            ):
                raise ValueError("Incomplete or inconsistent measurement")
        return self

    def cost(self, task: Task) -> tuple[int, float, float | None]:
        group = {"reasoning": "complex", "distributed": "evidence", "platform": "platform"}.get(
            task
        )
        if group:
            return (
                int(getattr(self, group)),
                self.time_by_group[group],
                self.wh_by_group[group] if self.wh_by_group else None,
            )
        return self.useful, self.seconds, self.energy_wh

    def rates(self, task: Task) -> dict[str, float | int | None]:
        passed, seconds, wh = self.cost(task)
        return {
            "passed": passed,
            "seconds": seconds,
            "wh": wh,
            "per_second": round(passed / seconds, 2),
            "per_wh": round(passed / wh, 2) if wh else None,
        }

    @property
    def useful(self) -> int:
        # One credit-free test point per case. Both orderings must pass for evidence.
        return self.general + self.complex + self.evidence + self.platform

    def summary(self) -> dict[str, Any]:
        return {
            **self.model_dump(exclude={"signature"}),
            "useful": self.useful,
            "total": sum(len(POLICY[k]) for k in ("general", "complex", "evidence", "platform")),
            "per_wh": round(self.useful / self.energy_wh, 2) if self.energy_wh else None,
        }


def digest(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


@lru_cache(maxsize=4)
def runtime_version(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:
        return "unknown"


def signature(hw: Capacity, engine: Engine) -> str | None:
    """Invalidate on model, runtime, adapter, guide, suite or machine changes."""
    try:
        identity: list[Any] = [
            PROTOCOL,
            POLICY,
            library().digest,
            sha256_file(GUIDE.with_name("guide-rules.json")),
            platform.system(),
            platform.machine(),
            platform.release(),
            platform.node(),
            hw.accelerator,
            hw.total,
            hw.cores,
            engine.runtime,
            engine.ref,
            engine.weights,
            engine.revision,
        ]
        if engine.runtime == "mlx" and engine.path:
            from siri.specialization.competency import installed

            identity.extend([engine.path.name, runtime_version("mlx"), runtime_version("mlx-lm")])
            # Snapshots are content-addressed. Detect local file replacement without reading
            # gigabytes on every inspection. This cache is not a signature of model origin.
            for p in sorted(engine.path.iterdir()):
                if p.suffix in {".safetensors", ".json"}:
                    stat = p.stat()
                    identity.append(
                        (p.name, p.resolve().name, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                    )
            guide = installed(engine.ref, snapshot=engine.path)
            identity.append(guide.name if guide else None)
            if engine.adapter:
                from siri.specialization.competency import stamp

                identity.append(stamp(engine.adapter))
        elif engine.runtime != "ollama" or not engine.revision:
            return None
        return digest(identity)
    except (OSError, ValueError, TypeError):
        return None


def read_trial(hw: Capacity, engine: Engine) -> Trial | None:
    if engine.issue or not ROOT.is_dir():
        return None
    key = signature(hw, engine)
    if not key:
        return None
    try:
        path = ROOT / (key + ".json")
        if path.stat().st_size > 8192:
            return None
        data = json.loads(path.read_bytes())
        trial = Trial.model_validate(data["trial"])
        if (
            data["checksum"] != digest(data["trial"])
            or trial.signature != key
            or not 0 <= time.time() - trial.measured_at < TTL
        ):
            return None
        return trial
    except (OSError, KeyError, ValueError, TypeError, OverflowError, RecursionError):
        return None


def save_trial(trial: Trial) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    data = trial.model_dump()
    with tempfile.NamedTemporaryFile("w", dir=ROOT, delete=False, encoding="utf-8") as f:
        json.dump({"trial": data, "checksum": digest(data)}, f, allow_nan=False)
    os.replace(f.name, ROOT / (trial.signature + ".json"))


def weights(task: Task, battery: bool, energy: bool) -> dict[str, float]:
    raw = dict(zip(METRICS, POLICY["weights"][task], strict=True))
    if not energy:
        raw["energy"] = 0
    elif battery:
        raw["energy"] *= 2
    total = sum(raw.values())
    return {k: v / total for k, v in raw.items()}


def compare(
    engines: list[Engine], task: Task, battery: bool
) -> tuple[dict[str, float], dict[str, float]]:
    """Compare only completed runs. Missing energy is excluded for the whole cohort."""
    runs = {e.ref: e.trial for e in engines if e.trial is not None}
    sources = {t.source for t in runs.values()}
    energy = len(sources) == 1 and None not in sources
    measured_memory = all(t.peak_gib is not None for t in runs.values())
    w = weights(task, battery, energy)
    costs: dict[str, dict[str, float]] = {}
    for m in engines:
        t = runs.get(m.ref)
        if t and t.useful:
            useful, seconds, wh = t.cost(task)
            if not useful:
                continue
            costs[m.ref] = {
                "speed": seconds / useful,
                "memory": t.peak_gib if measured_memory and t.peak_gib else m.required,
                "energy": wh / useful if energy and wh else 1.0,
                "storage": max(0.001, m.weights),
            }
    scores: dict[str, float] = {}
    for ref, t in runs.items():
        if ref not in costs:
            scores[ref] = 0
            continue
        metrics = {k: min(c[k] for c in costs.values()) / v for k, v in costs[ref].items()}
        accuracy = (
            t.complex / len(POLICY["complex"])
            if task in ("reasoning", "research")
            else (t.general + t.complex) / (len(POLICY["general"]) + len(POLICY["complex"]))
        )
        metrics.update(
            accuracy=accuracy,
            platform=t.platform / len(POLICY["platform"]),
            reliability=t.evidence / len(POLICY["evidence"]),
        )
        scores[ref] = round(100 * math.fsum(w[k] * v for k, v in metrics.items()), 3)
    return scores, w
