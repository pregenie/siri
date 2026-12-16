"""Bounded local media analysis. No media payload enters storage or language generation."""

from __future__ import annotations

import base64
import hashlib
import importlib
import json
import math
import subprocess
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
from numpy.typing import NDArray

from siri.live.analysis import QUIET_SECONDS, Record, compare_forecasts, timestamp
from siri.live.schema import Audio, MediaEvidence, MediaPacket, Video
from siri.live.setup_media import (
    LABELS,
    OBJECTS,
    SPEECH,
    VISION_FILES,
    WHISPER_SHA256,
    capabilities,
    vision_backend,
    vision_path,
)
from siri.provenance import sha256_file

MEDIA_FRESH_SECONDS = 12
MAX_SOURCES = 8


@dataclass
class Features:
    evidence: MediaEvidence
    view: Record
    tiles: NDArray[np.float32] | None = None


def _level(amplitude: float) -> float:
    return round(20 * math.log10(max(amplitude, 0.00001)), 1)


class MediaAnalyzer:
    """The service serializes recognition per modality, separately from the language model."""

    def __init__(self) -> None:
        self._speech: Any = None
        self._classifier: Any = None
        self._labels: list[str] = []

    def _portable(self, image: NDArray[np.uint8]) -> Record:
        if self._classifier is None:
            if any(sha256_file(p) != digest for p, _, digest, _ in VISION_FILES):
                raise ValueError("Unexpected vision weights.")
            ort = importlib.import_module("onnxruntime")
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            self._labels = LABELS.read_text(encoding="utf-8").splitlines()
            self._classifier = ort.InferenceSession(
                str(OBJECTS), sess_options=opts, providers=["CPUExecutionProvider"]
            )
        h, w = image.shape[:2]
        # Center crop for ImageNet classification. OCR uses the entire RGB frame.
        length = min(h, w)
        indices = ((np.arange(224) + 0.5) * length / 224).astype(int)
        rgb = image[(h - length) // 2 + indices[:, None], (w - length) // 2 + indices]
        normalized = (rgb / 255.0 - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
        inputs = normalized.transpose(2, 0, 1)[None].astype(np.float32)
        key = self._classifier.get_inputs()[0].name
        logits = self._classifier.run(None, {key: inputs})[0].ravel()
        scores = np.exp(logits - logits.max())
        scores /= scores.sum()
        labels = [
            self._labels[i].split(" ", 1)[1].split(",")[0][:80]
            for i in np.argsort(-scores)[:4]
            if scores[i] >= 0.12
        ]
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "11", "tsv"],
            input=f"P6\n{w} {h}\n255\n".encode() + image.tobytes(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=True,
        )
        words = [
            row[11]
            for line in result.stdout.decode().splitlines()[1:]
            if len(row := line.split("\t")) == 12 and float(row[10]) >= 55
        ]
        return {"labels": labels, "visible_text": " ".join(words)[:512]}

    def _transcribe(self, samples: NDArray[np.float32]) -> str:
        if self._speech is None:
            if sha256_file(SPEECH) != WHISPER_SHA256:
                raise ValueError("Unexpected speech weights.")
            model = importlib.import_module("pywhispercpp.model").Model
            self._speech = model(
                str(SPEECH),
                language="en",
                n_threads=4,
                no_context=True,
                print_progress=False,
                print_timestamps=False,
                print_realtime=False,
                context_params={"use_gpu": False},
                temperature_inc=0.0,
                suppress_blank=True,
                suppress_nst=True,
            )
        parts = self._speech.transcribe(samples)
        return " ".join(segment.text.strip() for segment in parts).strip()[:1024]

    def analyze(self, packet: MediaPacket) -> Features:
        raw = base64.b64decode(
            packet.pcm16 if isinstance(packet, Audio) else packet.rgb24, validate=True
        )
        if isinstance(packet, Audio):
            if len(raw) % 2 or not 4000 <= len(raw) <= 192000:
                raise ValueError("Expected 0.125 to 6 seconds of mono PCM16.")
            format_name = f"pcm16le/16000/mono/{len(raw) // 2}"
            requested = packet.transcribe
        else:
            if len(raw) != packet.width * packet.height * 3:
                raise ValueError("RGB byte count differs from the frame dimensions.")
            format_name = f"rgb24/{packet.width}x{packet.height}"
            requested = packet.recognize
        evidence = MediaEvidence(
            kind=packet.kind,
            source=packet.source,
            session=packet.session,
            sequence=packet.sequence,
            at=packet.at,
            format=format_name,
            sha256=hashlib.sha256(raw).hexdigest(),
            recognition_requested=requested,
        )
        if isinstance(packet, Audio):
            return Features(evidence, self.audio_window(raw, packet.transcribe))
        return self._video(evidence, raw, packet)

    def audio_window(self, raw: bytes, transcribe: bool) -> Record:
        """Analyze at most six seconds of 16 kHz PCM, including a short file tail."""
        if not raw or len(raw) % 2 or len(raw) > 192000:
            raise ValueError("Invalid PCM window.")
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        rms = _level(float(np.sqrt(np.mean(samples * samples))))
        peak = _level(float(np.max(np.abs(samples))))
        clipped = float(np.mean(np.abs(samples) >= 0.999)) >= 0.01
        summary = f"Sound level {rms:g} dBFS. Peak {peak:g} dBFS."
        view: Record = {
            "rms_dbfs": rms,
            "peak_dbfs": peak,
            "clipped": clipped,
            "seconds": len(samples) / 16000,
            "summary": summary + (" Clipping." if clipped else ""),
            "recognition": "off",
        }
        if rms > -60:
            spectrum = np.abs(np.fft.rfft((samples - samples.mean()) * np.hanning(len(samples))))
            if spectrum.max() > 0.0:
                view["peak_hz"] = round(int(spectrum.argmax()) * 16000 / len(samples), 1)
        if transcribe:
            if not capabilities()["speech"]:
                view["recognition"] = "unavailable"
            elif rms < -55 or len(samples) < 8000 or clipped:
                view["recognition"] = "skipped"
            else:
                try:
                    text = self._transcribe(samples)
                    view["recognition"] = "whisper-tiny.en"
                    if text:
                        view["transcript"] = text
                except Exception:
                    view["recognition"] = "failed"
        return view

    def _video(self, evidence: MediaEvidence, raw: bytes, packet: Video) -> Features:
        w, h = packet.width, packet.height
        image = np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 3)
        gray = image @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        # Retain only a small luminance grid in memory for the next contiguous comparison.
        tiles = (
            gray[: h // 12 * 12, : w // 16 * 16].reshape(12, h // 12, 16, w // 16).mean(axis=(1, 3))
        )
        brightness = round(100 * float(gray.mean()) / 255, 1)
        view: Record = {
            "brightness_pct": brightness,
            "summary": f"Brightness {brightness:g}%.",
            "recognition": "off",
        }
        if packet.recognize:
            backend = vision_backend()
            if not backend:
                view["recognition"] = "unavailable"
            elif gray.std() < 3:
                view["recognition"] = "skipped"
            elif backend == "tesseract-mobilenet":
                try:
                    view.update(self._portable(image), recognition=backend)
                except Exception:
                    view["recognition"] = "failed"
            else:
                try:
                    result = subprocess.run(
                        [str(vision_path()), str(w), str(h)],
                        input=raw,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        check=True,
                    )
                    decoded = json.loads(result.stdout)
                    view.update(
                        labels=[str(s)[:80] for s in decoded["labels"][:4]],
                        visible_text=str(decoded["visible_text"])[:512],
                        recognition="apple-vision",
                    )
                except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
                    view["recognition"] = "failed"
        return Features(evidence, view, tiles.astype(np.float32))


class Comparisons:
    """Keep one volatile grid per recent source, keyed to its exact journal cursor."""

    def __init__(self) -> None:
        self.grids: OrderedDict[int, NDArray[np.float32]] = OrderedDict()

    def remember(self, previous: Record | None, cursor: int, features: Features) -> None:
        if previous:
            self.grids.pop(previous["cursor"], None)
        if features.tiles is not None:
            self.grids[cursor] = features.tiles
            if len(self.grids) > 32:
                self.grids.popitem(last=False)

    def describe(self, features: Features, now: datetime, previous: Record | None) -> Record:
        item = features.evidence
        view = features.view.copy()
        at = item.at or now
        metric = "rms_dbfs" if item.kind == "audio" else "brightness_pct"
        bounds = (-100.0, 0.0) if item.kind == "audio" else (0.0, 100.0)
        if (now - at).total_seconds() > MEDIA_FRESH_SECONDS:
            return view
        if not view.get("clipped"):
            view.update(
                forecast=view[metric],
                forecast_metric=metric,
                method="hold",
                comparisons=0,
                hold_error=0.0,
                trend_error=0.0,
            )
        if not previous:
            return view
        last = previous["input"]
        before = previous["view"]
        if (
            last["session"] != item.session
            or last["sequence"] + 1 != item.sequence
            or (now - timestamp(previous)).total_seconds() > MEDIA_FRESH_SECONDS
        ):
            return view
        question = None
        if item.kind == "audio":
            delta = round(view["rms_dbfs"] - before["rms_dbfs"], 1)
            view["delta_db"] = delta
            if delta >= 12 and view["rms_dbfs"] >= -45:
                question = f"The sound level rose by {delta:g} dB. What changed nearby?"
                if before["rms_dbfs"] <= -99:
                    question = "Sound rose above the quiet baseline. What changed nearby?"
        else:
            prior = self.grids.get(previous["cursor"])
            if prior is None or last["format"] != item.format or features.tiles is None:
                return view
            change = features.tiles - prior
            # Remove a uniform lighting shift before computing spatial change.
            moved = round(100 * float(np.mean(np.abs(change - np.median(change)) >= 20)), 1)
            light = round(view["brightness_pct"] - before["brightness_pct"], 1)
            view.update(changed_pct=moved, brightness_delta=light)
            view["summary"] += f" {moved:g}% of image regions changed."
            if moved >= 15:
                question = f"{moved:g}% of image regions changed. What moved or changed in view?"
            elif abs(light) >= 25:
                question = "The camera brightness changed substantially. Did the lighting change?"
        view["previous"] = previous["cursor"]
        if "forecast" in view and "forecast" in before:
            compare_forecasts(view, view[metric], at, previous, before[metric], bounds)
        recent = before.get("asked_at")
        if recent and (now - datetime.fromisoformat(recent)).total_seconds() < QUIET_SECONDS:
            view["asked_at"] = recent
        elif question:
            view.update(follow_up=question, asked_at=now.isoformat(), evidence=[previous["cursor"]])
        return view
