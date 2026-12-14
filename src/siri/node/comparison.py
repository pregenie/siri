"""Bounded local engine comparison. Only fixed public test items enter the runtime."""

from __future__ import annotations

import contextlib
import re
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from siri.config import SiriSettings
from siri.inference.factory import create_backend
from siri.knowledge import library
from siri.live.generation import local_stream
from siri.node.efficiency import POLICY, Trial, save_trial, signature
from siri.node.engines import GIB, Capacity, Engine, Selection, capacity, discover
from siri.pool.energy import EnergyProbe, MacOSBatteryEnergyProbe, create_energy_probe


def normalized(answer: str) -> str:
    return re.sub(r"[.\s!]+$", "", answer.strip().lower())


def test_items(ask: Callable[[str, str], str], exact: Callable[[str], bool]) -> dict[str, int]:
    counts = dict(general=0, complex=0, evidence=0, platform=0)
    for group in ("general", "complex"):
        for question, expected in POLICY[group]:
            text = ask(group, question + " Reply with just the answer, no explanation.")
            counts[group] += int(normalized(text) in expected.split("|"))
    for first, second, claim, expected in POLICY["evidence"]:
        results = []
        for a, b in [(first, second), (second, first)]:
            prompt = (
                "Using only the two records, is the claim true? Reply with only yes, no, "
                "or unknown. Use unknown for missing or conflicting evidence.\n"
                f"Record 1: {a}\nRecord 2: {b}\nClaim: {claim}"
            )
            results.append(normalized(ask("evidence", prompt)))
        counts["evidence"] += int(results == [expected, expected])
    for topic in POLICY["platform"]:
        counts["platform"] += int(exact(topic))
    return counts


def measure(
    hw: Capacity,
    engine: Engine,
    settings: SiriSettings,
    probe: EnergyProbe,
    cancelled: threading.Event | None = None,
) -> Trial:
    key = signature(hw, engine)
    if not key or engine.reason(hw):
        raise ValueError("Unavailable engine or unverified model revision")
    if engine.runtime == "mlx":
        import mlx.core as mx

        mx.reset_peak_memory()
    backend = create_backend(
        engine.runtime,
        settings=settings,
        options={"adapter_path": str(engine.adapter)} if engine.adapter else {},
    )
    meta: dict[str, Any] = {}
    seconds = dict.fromkeys(("general", "complex", "evidence", "platform"), 0.0)
    wh = seconds.copy()
    measured = probe.source_kind in ("linux_rapl", "macos_battery", "csv_meter", "smart_plug_http")
    try:
        stream = local_stream(
            backend,
            settings,
            str(engine.path or engine.ref),
            threading.Lock(),
            workspace_chat=True,
            platform_ref=engine.ref,
            provenance=meta,
            chat_tokens=24,
        )
        if stream is None:
            raise ValueError("Unsupported local runtime")

        def ask(group: str, question: str) -> str:
            nonlocal measured
            if cancelled and cancelled.is_set():
                raise InterruptedError
            meta.clear()
            window = probe.start_window() if measured else None
            start = time.perf_counter()
            assert stream is not None
            text = "".join(stream(question, []))
            seconds[group] += time.perf_counter() - start
            if window:
                reading = probe.finish_window(window)
                if (
                    (probe.source_kind != "macos_battery" or window.start_watts is not None)
                    and reading.measured
                    and reading.source_kind == probe.source_kind
                    and reading.energy_wh
                    and reading.energy_wh > 0
                ):
                    wh[group] += reading.energy_wh
                else:
                    measured = False
            if not text:
                raise RuntimeError("Incomplete model response")
            return text

        def exact(topic: str) -> bool:
            ask("platform", library().by_id[topic].questions[0])
            return bool(meta.get("topic") == topic and meta.get("exact"))

        counts = test_items(ask, exact)
        if measured and isinstance(probe, MacOSBatteryEnergyProbe) and not probe.is_available():
            measured = False
        if signature(hw, engine) != key:
            raise ValueError("Model changed during comparison")
        peak = mx.get_peak_memory() / GIB if engine.runtime == "mlx" else None
        return Trial.model_validate(
            {
                "signature": key,
                "measured_at": int(time.time()),
                **counts,
                "seconds": sum(seconds.values()),
                "time_by_group": seconds,
                "wh_by_group": wh if measured else None,
                "peak_gib": peak,
                "energy_wh": sum(wh.values()) if measured else None,
                "source": probe.source_kind if measured else None,
            }
        )
    finally:
        backend.close()
        if engine.runtime == "mlx":
            with contextlib.suppress(AttributeError):
                mx.clear_cache()


def benchmark(
    settings: SiriSettings,
    plan: Selection,
    probe_name: str = "auto",
    progress: Callable[[str], None] | None = None,
    cancelled: threading.Event | None = None,
) -> dict[str, str]:
    """Never change model inventory, consume job data, issue credit, or publish partial runs."""
    probe = create_energy_probe(probe_name)
    if probe.source_kind == "static_watt_meter":
        raise ValueError("A constant wattage cannot be used to rank models")
    results: dict[str, str] = {}
    completed: list[Trial] = []
    for model in plan.engines:
        if model.reason(plan.hardware):
            continue
        if cancelled and cancelled.is_set():
            raise InterruptedError
        if progress:
            progress(model.ref)
        try:
            hw = capacity(plan.hardware.ram_limit, plan.hardware.disk_limit)
            current = replace(model, resident=False) if model.runtime == "mlx" else model
            if current.reason(hw):
                results[model.ref] = "Skipped · insufficient available memory"
                continue
            trial = measure(hw, current, settings, probe, cancelled)
            completed.append(trial)
            results[model.ref] = "Compared"
        except InterruptedError:
            raise
        except Exception as exc:
            results[model.ref] = "Incomplete · " + type(exc).__name__
    if cancelled and cancelled.is_set():
        raise InterruptedError
    after = discover(
        settings.ollama_base_url,
        ram_limit=plan.hardware.ram_limit,
        disk_limit=plan.hardware.disk_limit,
        preferred=plan.preferred,
    )
    current_keys = {signature(after.hardware, m): m.ref for m in after.engines if not m.issue}
    for trial in completed:
        if trial.signature not in current_keys:
            raise ValueError("Model inventory changed. Repeat the comparison.")
    for trial in completed:
        save_trial(trial)
    return results
