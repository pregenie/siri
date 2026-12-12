"""Reproducibility provenance helpers: hashing, git state, and hardware metadata."""

from __future__ import annotations

import hashlib
import os
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(tz=UTC)


def sha256_bytes(data: bytes) -> str:
    """Return hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """Return hex SHA-256 digest of a file."""
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def get_git_provenance(repo_root: Path | None = None) -> dict[str, Any]:
    """Capture current git commit SHA and working tree cleanliness if in a git repo."""
    cwd = str(repo_root) if repo_root else None
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=cwd,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        status = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=cwd,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return {"git_sha": sha, "git_dirty": bool(status)}
    except (subprocess.SubprocessError, FileNotFoundError):
        return {"git_sha": None, "git_dirty": None}


def _detect_memory_bytes() -> int | None:
    """Best-effort total physical memory detection across macOS and Linux."""
    system = platform.system()
    if system == "Darwin":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "hw.memsize"],
                stderr=subprocess.DEVNULL,
                text=True,
            ).strip()
            return int(out)
        except (subprocess.SubprocessError, ValueError, FileNotFoundError):
            return None
    if system == "Linux":
        try:
            with Path("/proc/meminfo").open("r", encoding="utf-8") as handle:
                for line in handle:
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        return kb * 1024
        except (OSError, ValueError):
            return None
    return None


def _detect_available_memory_bytes() -> int | None:
    """Detect real currently available/reclaimable RAM (distinct from total installed RAM)."""
    system = platform.system()
    if system == "Linux":
        try:
            with Path("/proc/meminfo").open("r", encoding="utf-8") as handle:
                for line in handle:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) * 1024
        except (OSError, ValueError):
            return None
    if system == "Darwin":
        try:
            page_size = int(
                subprocess.check_output(
                    ["sysctl", "-n", "hw.pagesize"],
                    stderr=subprocess.DEVNULL,
                    text=True,
                ).strip()
            )
            vm_out = subprocess.check_output(
                ["vm_stat"], stderr=subprocess.DEVNULL, text=True, timeout=2
            )
            avail_pages = 0
            for line in vm_out.splitlines():
                if any(
                    line.startswith(k)
                    for k in ("Pages free:", "Pages inactive:", "Pages speculative:")
                ):
                    val_str = line.split(":", 1)[1].strip().rstrip(".")
                    if val_str.isdigit():
                        avail_pages += int(val_str)
            return avail_pages * page_size if avail_pages > 0 else None
        except (subprocess.SubprocessError, ValueError, FileNotFoundError):
            return None
    return None


def _detect_cpu_brand() -> str:
    """Best-effort CPU model name."""
    if platform.system() == "Darwin":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                stderr=subprocess.DEVNULL,
                text=True,
            ).strip()
            if out:
                return out
        except (subprocess.SubprocessError, FileNotFoundError):
            pass
    return platform.processor() or platform.machine()


def collect_hardware_profile() -> dict[str, Any]:
    """Capture host hardware and runtime metadata (installed AND available RAM separately)."""
    mem_bytes = _detect_memory_bytes()
    avail_bytes = _detect_available_memory_bytes()
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "machine": platform.machine(),
        "cpu": _detect_cpu_brand(),
        "cpu_count": os.cpu_count(),
        "memory_gb": round(mem_bytes / (1024**3), 2) if mem_bytes else None,
        "available_memory_gb": round(avail_bytes / (1024**3), 2) if avail_bytes else None,
        "python_version": platform.python_version(),
    }
