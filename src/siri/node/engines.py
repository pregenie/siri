"""Local chat engine selection. Inspection never downloads, starts a daemon or loads weights."""

from __future__ import annotations

import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import httpx

from siri.provenance import collect_hardware_profile

GIB = 1024**3
DEFAULT_MODEL = "mlx-community/Qwen2.5-1.5B-Instruct-4bit"
SIRI_ADAPTER = Path("artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora")
# Planning estimates for quantized text chat. Include inference buffers and short context.
# Re-check actual installed bytes after a pull. These are not quality benchmarks.
TIERS = (
    ("qwen2.5:14b", 14.0, 13.5, 10.5),
    ("qwen2.5:7b", 7.0, 7.5, 5.5),
    ("qwen2.5:3b", 3.0, 4.5, 2.5),
    ("qwen2.5:1.5b", 1.5, 2.75, 1.5),
    ("qwen2.5:0.5b", 0.5, 1.5, 0.75),
)


@dataclass(frozen=True)
class Capacity:
    total: float
    available: float
    free_disk: float
    accelerator: str
    cores: int
    ram_limit: float | None = None
    disk_limit: float | None = None
    gpu_free: float | None = None

    @property
    def budget(self) -> float:
        return max(
            0,
            min(
                self.total * 0.75,
                self.available - max(1.0, self.total * 0.08),
                self.ram_limit if self.ram_limit is not None else self.total,
            ),
        )

    @property
    def storage(self) -> float:
        return max(
            0,
            min(
                self.free_disk - 2,
                self.disk_limit if self.disk_limit is not None else self.free_disk,
            ),
        )


def _cuda_free() -> float | None:
    executable = shutil.which("nvidia-smi")
    if not executable:
        return None
    try:
        output = subprocess.check_output(
            [executable, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        )
        # Use one device, avoiding an assumption about multi-GPU sharding.
        return round(max(int(n) for n in output.splitlines()) / 1024, 2)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def capacity(ram_limit: float | None = None, disk_limit: float | None = None) -> Capacity:
    hw = collect_hardware_profile()
    volume = (
        Path(os.getenv("OLLAMA_MODELS") or Path.home() / ".ollama/models").expanduser().absolute()
    )
    while not volume.exists() and volume.parent != volume:
        volume = volume.parent
    try:
        disk = shutil.disk_usage(volume).free / GIB
    except OSError:
        disk = 0.0
    metal = hw["os"] == "Darwin" and hw["machine"] in {"arm64", "aarch64"}
    gpu = None if metal else _cuda_free()
    return Capacity(
        float(hw["memory_gb"] or 0),
        float(hw["available_memory_gb"] or 0),
        round(disk, 2),
        "Apple Metal" if metal else ("NVIDIA CUDA" if gpu is not None else "CPU"),
        int(hw["cpu_count"] or 1),
        ram_limit,
        disk_limit,
        gpu,
    )


@dataclass(frozen=True)
class Engine:
    runtime: str
    ref: str
    parameters: float
    weights: float
    required: float
    path: Path | None = None
    adapter: Path | None = None
    resident: bool = False
    issue: str = ""

    @property
    def label(self) -> str:
        model = self.ref.removeprefix("mlx-community/").removesuffix("-Instruct-4bit")
        return ("SIRI · " if self.adapter else "") + model

    def reason(self, hw: Capacity) -> str:
        if self.issue:
            return self.issue
        if hw.available <= 0 or hw.total <= 0:
            return "Cannot verify available memory"
        if self.required > min(
            hw.total * 0.75, hw.ram_limit if hw.ram_limit is not None else hw.total
        ):
            return "Over memory limit"
        if (0.75 if self.resident else self.required) > hw.budget:
            return "Not enough available memory"
        return ""

    def describe(self, hw: Capacity) -> dict[str, Any]:
        return dict(
            runtime=self.runtime,
            model=self.ref,
            label=self.label,
            gb=self.weights,
            ram=self.required,
            resident=self.resident,
            issue=self.reason(hw),
        )


@dataclass(frozen=True)
class Selection:
    hardware: Capacity
    engines: list[Engine]
    active: Engine | None
    upgrade: Engine | None
    ollama: bool

    def public(self) -> dict[str, Any]:
        hw = self.hardware
        return {
            "hardware": {
                **asdict(hw),
                "budget": round(hw.budget, 2),
                "storage": round(hw.storage, 2),
            },
            "active": self.active.describe(hw) if self.active else None,
            "installed": [e.describe(hw) for e in self.engines],
            "upgrade": self.upgrade.describe(hw) if self.upgrade else None,
            "ollama": self.ollama,
        }


def select(
    hw: Capacity, engines: list[Engine], *, ollama: bool, preferred: str | None = None
) -> Selection:
    if preferred:
        engines = [
            m if m.ref == preferred else replace(m, issue="Another model was specified at launch")
            for m in engines
        ]
    candidates = [m for m in engines if not m.reason(hw)]

    # Prefer larger local chat models within the safe budget. Break close ties
    # with the matching SIRI adapter, acceleration and already-resident weights.
    def rank(m: Engine) -> tuple[float, bool, bool, bool, str]:
        return (m.parameters, bool(m.adapter), m.resident, m.runtime == "mlx", m.ref)

    active = max(candidates, key=rank, default=None)
    upgrade = None
    if ollama and not preferred:
        for ref, params, ram, disk in TIERS:
            if any(e.ref.casefold() == ref for e in engines):
                continue
            if active and params <= active.parameters * 1.05:
                continue
            accelerated = hw.accelerator == "Apple Metal" or (hw.gpu_free or 0) >= ram + 0.5
            if not accelerated and (params > 7 or (hw.cores < 4 and params > 1.5)):
                continue
            if ram <= hw.budget and disk * 1.25 <= hw.storage:
                upgrade = Engine("ollama", ref, params, disk, ram)
                break
    return Selection(hw, engines, active, upgrade, ollama)


def _read(path: Path) -> dict[str, Any]:
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Unexpected model metadata size")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("Invalid model metadata")
    return value


def _tensor_size(path: Path) -> int:
    size = path.stat().st_size
    with path.open("rb") as stream:
        header = int.from_bytes(stream.read(8), "little")
        if not 2 <= header <= min(32 * 1024 * 1024, size - 9):
            raise ValueError("Invalid tensor file")
        tensors = json.loads(stream.read(header))
    if not isinstance(tensors, dict):
        raise ValueError("Invalid tensor index")
    end = max(int(v["data_offsets"][1]) for k, v in tensors.items() if k != "__metadata__")
    if header + 8 + end != size:
        raise ValueError("Incomplete tensor data")
    return size


def compatible_adapter(base: str, folder: Path = SIRI_ADAPTER) -> Path | None:
    try:
        if _read(folder / "adapter_config.json")["model"] != base:
            return None
        manifest = _read(folder / "adapter_manifest.json")
        if manifest["base_model_ref"] != base or manifest["status"] != "completed":
            return None
        _tensor_size(folder / "adapters.safetensors")
        return folder.resolve()
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError):
        return None


def _mlx_snapshot(ref: str, folder: Path, runtime: bool) -> Engine:
    match = re.search(r"(\d+(?:\.\d+)?)b(?:-|$)", ref, re.I)
    params = float(match[1]) if match else 0.0
    try:
        cfg = _read(folder / "config.json")
        if cfg.get("model_type") not in {
            "qwen2",
            "qwen3",
            "gemma3_text",
            "llama",
            "mistral",
        } or cfg.get("auto_map"):
            raise ValueError("Unsupported architecture")
        tokenizer = _read(folder / "tokenizer_config.json")
        if (
            not (folder / "tokenizer.json").stat().st_size
            or tokenizer.get("auto_map")
            or not tokenizer.get("chat_template")
        ):
            raise ValueError("Missing chat tokenizer")
        index = folder / "model.safetensors.index.json"
        if index.exists():
            meta = _read(index)
            names = set(meta["weight_map"].values())
            if not names or not all(re.fullmatch(r"[\w.-]+\.safetensors", name) for name in names):
                raise ValueError("Invalid tensor names")
        else:
            names = {"model.safetensors"}
        size = sum(_tensor_size(folder / name) for name in names)
        if index.exists() and size < int(meta.get("metadata", {}).get("total_size", 0)):
            raise ValueError("Missing weights")
        gb = size / GIB
        return Engine(
            "mlx",
            ref,
            params or round(gb, 1),
            round(gb, 2),
            round(gb * 1.35 + 1.25, 2),
            folder.resolve(),
            compatible_adapter(ref),
            issue="" if runtime else "MLX requires Apple silicon and mlx-lm",
        )
    except (OSError, KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
        return Engine("mlx", ref, params, 0, 0, issue="Incomplete or unsupported chat model")


def mlx_inventory(hw: Capacity, hub: Path | None = None) -> list[Engine]:
    home = Path(os.getenv("HF_HOME") or Path.home() / ".cache/huggingface")
    hub = hub or Path(os.getenv("HF_HUB_CACHE") or home / "hub")
    runtime = hw.accelerator == "Apple Metal" and importlib.util.find_spec("mlx_lm") is not None
    result = []
    for repo in sorted(hub.glob("models--mlx-community--*")):
        ref = repo.name[8:].replace("--", "/", 1)
        if not re.fullmatch(r"mlx-community/[\w.-]+", ref):
            continue
        snapshots = repo / "snapshots"
        try:
            revision = (repo / "refs/main").read_text().strip()
        except (OSError, UnicodeError):
            revision = ""
        folders = sorted(
            (p for p in snapshots.glob("*") if p.is_dir()),
            key=lambda p: (p.name != revision, p.name),
        )
        for folder in folders:
            candidate = _mlx_snapshot(ref, folder, runtime)
            if not candidate.issue:
                break
        if folders:
            result.append(candidate)
    return result


def local_ollama(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, ValueError):
        return False
    return (
        parsed.scheme in {"http", "https"}
        and parsed.host in {"localhost", "127.0.0.1", "::1"}
        and not parsed.userinfo
        and not parsed.query
        and not parsed.fragment
        and parsed.path == "/"
    )


def ollama_inventory(url: str) -> tuple[bool, list[Engine]]:
    if not local_ollama(url):
        return False, []
    try:
        with httpx.Client(
            base_url=url, timeout=1.5, trust_env=False, follow_redirects=False
        ) as client:
            tags = client.get("/api/tags").raise_for_status().json()["models"]
            if not isinstance(tags, list):
                return False, []
            try:
                running = client.get("/api/ps").raise_for_status().json()["models"]
                loaded = {e["name"] for e in running if e.get("size", 0) > 0}
            except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError):
                loaded = set()
            return True, _ollama_models(client, tags, loaded)
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        return False, []


def _ollama_models(client: httpx.Client, tags: list[Any], loaded: set[str]) -> list[Engine]:
    result = []
    for m in tags:
        try:
            name = m["name"]
            detail = m["details"]
            size = int(m["size"]) / GIB
            if (
                not re.fullmatch(r"[\w./-]+:[\w.-]+", name)
                or re.search(r"(embed|rerank|cloud)", name, re.I)
                or m.get("remote_host")
                or m.get("remote_model")
                or size <= 0
                or not detail.get("family")
            ):
                continue
            found = re.fullmatch(r"([\d.]+)\s*([BM])", str(detail.get("parameter_size", "")), re.I)
            if not found:
                continue
            params = float(found[1]) / (1000 if found[2].lower() == "m" else 1)
            if not math.isfinite(params) or params <= 0:
                continue
            try:
                info = client.post("/api/show", json={"model": name}).raise_for_status().json()
                valid = (
                    isinstance(info, dict)
                    and not info.get("remote_host")
                    and not info.get("remote_model")
                    and isinstance(info.get("capabilities"), list)
                    and "completion" in info["capabilities"]
                )
            except (httpx.HTTPError, ValueError):
                valid = False
            result.append(
                Engine(
                    "ollama",
                    name,
                    params,
                    round(size, 2),
                    round(size * 1.35 + 1.25, 2),
                    resident=name in loaded,
                    issue="" if valid else "Cannot confirm local text generation",
                )
            )
        except (AttributeError, KeyError, ValueError, TypeError, OverflowError):
            continue
    return result


def discover(
    url: str,
    *,
    preferred: str | None = None,
    ram_limit: float | None = None,
    disk_limit: float | None = None,
    loaded: Engine | None = None,
) -> Selection:
    hw = capacity(ram_limit, disk_limit)
    online, local = ollama_inventory(url)
    models = mlx_inventory(hw)
    if loaded is not None and loaded.runtime == "mlx":
        models = [
            replace(m, resident=True)
            if (m.ref, m.path, m.adapter) == (loaded.ref, loaded.path, loaded.adapter)
            else m
            for m in models
        ]
    return select(hw, models + local, ollama=online, preferred=preferred)
