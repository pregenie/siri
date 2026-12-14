"""A reproducible, unpayable reference task for comparing local compute offers."""

from __future__ import annotations

import hashlib
import time
from typing import Any

import numpy as np

from siri.exchange.value import PROFILES, VERSION
from siri.pool.energy import EnergyProbe, UnknownEnergyProbe

EXPECTED = "44f81bb9095f5deda455cc41e8511d4201ccf9613d5df7cd2487d36cb4b85a20"


def run_reference(
    blocks: int = 100, backend: str = "numpy", probe: EnergyProbe | None = None
) -> dict[str, Any]:
    """Match integer results bit for bit. Timing and energy are informational."""
    if not 1 <= blocks <= 100000 or backend not in {"numpy", "mlx"}:
        raise ValueError("Choose numpy or mlx and 1 to 100000 blocks")
    a = np.arange(128**2, dtype=np.int32).reshape(128, 128)
    left = a * 13 % 127 - 63
    right = (a * 29 + 23) % 113 - 56
    if backend == "mlx":
        import mlx.core as mx

        x, y = mx.array(left, dtype=mx.float32), mx.array(right, dtype=mx.float32)
        mx.eval(x, y)
    meter = probe or UnknownEnergyProbe()
    window = meter.start_window()
    start = time.perf_counter_ns()
    for _ in range(blocks):
        out = np.array(x @ y) if backend == "mlx" else left @ right
        exact = out.astype("<i4")
        if (
            not np.array_equal(out, exact)
            or hashlib.sha256(exact.tobytes()).hexdigest() != EXPECTED
        ):
            raise ValueError("Reference product failed verification")
    duration = (time.perf_counter_ns() - start) / 1e9
    reading = meter.finish_window(window)
    return {
        "policy": VERSION,
        "backend": backend,
        "blocks": blocks,
        "seconds": duration,
        "blocks_per_second": blocks / duration,
        "product_sha256": EXPECTED,
        "profile_equivalents_per_second": {k: blocks / (duration * v) for k, v in PROFILES.items()},
        "host_reading": reading.model_dump(),
        "credits_earned": 0,
        "independent_meter": False,
    }
