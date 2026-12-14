"""Live runtime provisioning helpers (auto-start Ollama, streaming model pull with fallbacks)."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Callable, Sequence

import httpx

from siri.node.network import service_access


def query_ollama_models(
    base_url: str = "http://127.0.0.1:11434", timeout_s: float = 3.0
) -> list[str] | None:
    """Return installed Ollama model tags if server is reachable, else None."""
    url = f"{base_url.rstrip('/')}/api/tags"
    try:
        service_access(url)
        resp = httpx.get(url, timeout=timeout_s, trust_env=False, follow_redirects=False)
        resp.raise_for_status()
        data = resp.json()
        return [str(m.get("name", "")) for m in data.get("models", []) if m.get("name")]
    except (httpx.HTTPError, ValueError):
        return None


def ensure_ollama_running(
    *,
    base_url: str = "http://127.0.0.1:11434",
    startup_timeout_s: float = 20.0,
) -> tuple[bool, list[str]]:
    """Ensure local Ollama server is listening, launching `ollama serve` if needed."""
    models = query_ollama_models(base_url=base_url)
    if models is not None:
        return True, models

    ollama_bin = shutil.which("ollama")
    if ollama_bin is None:
        return False, []

    subprocess.Popen(
        [ollama_bin, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + startup_timeout_s
    while time.monotonic() < deadline:
        models = query_ollama_models(base_url=base_url, timeout_s=2.0)
        if models is not None:
            return True, models
        time.sleep(0.5)
    return False, []


def stream_ollama_pull(
    model_ref: str,
    *,
    base_url: str = "http://127.0.0.1:11434",
    progress_callback: Callable[[str], None] | None = None,
) -> bool:
    """Pull a model via Ollama's streaming HTTP API, emitting periodic progress updates."""
    url = f"{base_url.rstrip('/')}/api/pull"
    last_pct = -10
    try:
        service_access(url)
        service_access("https://registry.ollama.ai")
        with httpx.stream(
            "POST",
            url,
            json={"name": model_ref, "stream": True},
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(connect=15.0, read=600.0, write=30.0, pool=30.0),
        ) as resp:
            if resp.status_code != 200:
                return False
            for line in resp.iter_lines():
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("error"):
                    if progress_callback:
                        progress_callback(f"pull {model_ref}: error={msg['error']}")
                    return False
                status = str(msg.get("status", ""))
                total = int(msg.get("total", 0) or 0)
                completed = int(msg.get("completed", 0) or 0)
                if total > 0:
                    pct = int((completed * 100) / total)
                    if pct >= last_pct + 10 or pct == 100:
                        last_pct = pct
                        if progress_callback:
                            mb_done = completed / (1024 * 1024)
                            mb_tot = total / (1024 * 1024)
                            progress_callback(
                                f"pull {model_ref}: {status} {pct}% ({mb_done:.0f}/{mb_tot:.0f} MB)"
                            )
                elif status and progress_callback:
                    progress_callback(f"pull {model_ref}: {status}")
                if status == "success":
                    return True
    except httpx.HTTPError as exc:
        if progress_callback:
            progress_callback(f"pull {model_ref}: http_error={exc}")
        return False
    return False


def resolve_and_pull_ollama_model(
    *,
    primary_ref: str,
    fallback_refs: Sequence[str] = (),
    base_url: str = "http://127.0.0.1:11434",
    installed_models: Sequence[str] | None = None,
    pull_runner: Callable[[str], bool] | None = None,
    allow_pull: bool = True,
    progress_callback: Callable[[str], None] | None = None,
) -> tuple[str, bool, list[str]]:
    """Reuse an already-pulled candidate or pull primary/fallback open-weight model tags.

    Returns (resolved_model_ref, pulled_now, attempted_refs).
    """
    candidates = [primary_ref, *[r for r in fallback_refs if r != primary_ref]]
    existing = (
        list(installed_models)
        if installed_models is not None
        else query_ollama_models(base_url=base_url)
    )
    if existing is None:
        raise RuntimeError("Could not check installed Ollama models.")
    existing_norm = {m.lower() for m in existing}

    for cand in candidates if allow_pull else [primary_ref]:
        c_low = cand.lower()
        if c_low in existing_norm or f"{c_low}:latest" in existing_norm:
            if progress_callback:
                progress_callback(f"reusing already-installed model: {cand}")
            return cand, False, [cand]

    if not allow_pull:
        raise RuntimeError("Installed weights no longer available. Recheck the installation plan.")
    runner = pull_runner or (
        lambda ref: stream_ollama_pull(ref, base_url=base_url, progress_callback=progress_callback)
    )
    attempted: list[str] = []
    for cand in candidates:
        attempted.append(cand)
        if progress_callback:
            progress_callback(f"pulling open-weight model: {cand} ...")
        if runner(cand):
            return cand, True, attempted

    raise RuntimeError(
        f"Failed to pull any open-weight candidate from Ollama registry: {attempted}"
    )
