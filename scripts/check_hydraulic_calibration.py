"""Replay known injected FS1 gain/clock errors against the immutable historical rig.

The calibration events are synthetic. This checks recovery of a known measurement
error, not the frequency or identifiability of real physical faults.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from siri.eval.hydraulic import ARCHIVE, BLOCKS, metrics, read_panel
from siri.observations.calibration import CalibrationEvidence, ReferencePair, fit_calibration
from siri.observations.episodes import EpisodeClassifier
from siri.observations.hydraulic import CHANNELS, summarize_cycle
from siri.observations.streams import SignalBlock


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    panel, profile = read_panel(args.archive)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    delay = timedelta(seconds=1)
    view = fit_calibration(
        CalibrationEvidence(
            channel="FS1",
            unit="L/min",
            source_root="sensor",
            reference_root="fixture",
            instrument="FS1",
            reference_instrument="fixture-meter",
            reference_certificate="simulation",
            known_state="gain-injection",
            verified_healthy=True,
            verified_by="fixture",
            issued_at=start - timedelta(minutes=1),
            expires_at=start + timedelta(days=2),
            time_tolerance_s=0.001,
            value_tolerance=0.001,
            pairs=tuple(
                ReferencePair(
                    observed_at=start - timedelta(minutes=i) - delay,
                    reference_at=start - timedelta(minutes=i),
                    reading=0.99 * x,
                    reference=x,
                )
                for i, x in ((5, 0.0), (4, 10.0), (3, 20.0), (2, 30.0))
            ),
        )
    )
    index = CHANNELS.index("FS1")
    shifted = panel.copy()
    shifted[:, :, index] *= 0.99
    restored = shifted.copy()
    for i in range(len(panel)):
        t = start + timedelta(minutes=i)
        b = SignalBlock(
            record_id=str(i),
            stream_id="FS1",
            sequence=i,
            emitter_id="FS1",
            owner_id="rig",
            sample_start=t - delay,
            sample_end=t + timedelta(seconds=59),
            available_at=t + timedelta(seconds=61),
            sample_rate_hz=1,
            unit="L/min",
            origin_root_ids=["sensor"],
            values=shifted[i, :, index, None].tolist(),
        )
        corrected = view.apply(b, state="gain-injection", known_fault_free_reference=True)
        if corrected.sample_start != t or corrected.sample_end != t + timedelta(minutes=1):
            raise ValueError("Clock recovery failed.")
        restored[i, :, index] = np.asarray(corrected.values).ravel()
    baseline = summarize_cycle(panel, CHANNELS)[0]
    codes = profile[:, 2]
    results: dict[str, object] = {
        "source": ARCHIVE,
        "scope": "historical_rig_synthetic_reference",
        "calibration": view.model_dump(mode="json"),
    }
    for key, x in (("raw", panel), ("injected", shifted), ("corrected", restored)):
        p = np.full(len(codes), np.nan)
        batch = summarize_cycle(x, CHANNELS)[0]
        for a, bound in BLOCKS.values():
            test = np.arange(a, bound)
            train = np.setdiff1d(np.arange(len(codes)), test)
            model = EpisodeClassifier.fit(
                baseline.take(train),
                (codes[train] > 0).astype(np.int64),
                required_features=CHANNELS,
            )
            p[test] = model.predict(batch.take(test))
        results[key] = metrics(codes, p)
        print(key, results[key])
    with args.report.open("x") as f:
        json.dump(results, f, indent=2, allow_nan=False)


if __name__ == "__main__":
    main()
