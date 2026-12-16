"""Extract time-located observations with the same local recognition packs as Live."""

from __future__ import annotations

import base64
import math
from io import BytesIO
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from siri.live.media import MediaAnalyzer
from siri.live.schema import Video

IMAGES = {"jpeg", "jpg", "png", "webp", "gif", "tif", "tiff", "heic", "heif"}
CONTAINERS = {
    "mp4": "mov",
    "mov": "mov",
    "avi": "avi",
    "webm": "matroska",
    "mkv": "matroska",
    "wav": "wav",
    "mp3": "mp3",
    "m4a": "mov",
    "aac": "aac",
    "flac": "flac",
    "ogg": "ogg",
    "opus": "ogg",
}
MAX_PIXELS = 32_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


def frame_text(image: Image.Image, engine: MediaAnalyzer | None = None) -> tuple[str, Any]:
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("Image too large.")
    im = ImageOps.exif_transpose(image).convert("RGB")
    im.thumbnail((640, 360))
    if min(im.size) < 16:
        im = ImageOps.pad(im, (max(16, im.width), max(16, im.height)))
    packet = Video(
        kind="video",
        width=im.width,
        height=im.height,
        rgb24=base64.b64encode(im.tobytes()).decode(),
        recognize=True,
        source="attachment",
        session="local",
        sequence=0,
    )
    result = (engine or MediaAnalyzer()).analyze(packet)
    v = result.view
    parts = [f"{image.width} × {image.height}", v["summary"]]
    if v.get("visible_text"):
        parts.append("Possible text: " + v["visible_text"])
    if v.get("labels"):
        parts.append("Possible scene or objects: " + ", ".join(v["labels"]))
    if v["recognition"] in {"failed", "unavailable", "skipped"}:
        parts.append("Object and text recognition " + v["recognition"] + ".")
    elif not v.get("visible_text") and not v.get("labels"):
        parts.append("No confident text or object label.")
    return " ".join(parts), result.tiles


def _sample(engine: MediaAnalyzer, picture: Image.Image, previous: Any) -> tuple[str, Any]:
    info, grid = frame_text(picture, engine)
    if previous is not None:
        change = 100 * float(np.abs(grid - previous).mean()) / 255
        info += f" Mean visual change since preceding sample: {change:.1f}%."
    return info, grid


def _images(data: bytes, ext: str) -> str:
    if ext in {"heic", "heif"}:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    engine = MediaAnalyzer()
    with Image.open(
        BytesIO(data),
        formats=["JPEG", "PNG", "WEBP", "GIF", "TIFF", "HEIF"]
        if ext.startswith("hei")
        else ["JPEG", "PNG", "WEBP", "GIF", "TIFF"],
    ) as im:
        frames = getattr(im, "n_frames", 1)
        if frames > 2000:
            raise ValueError("Too many frames.")
        step = max(1, math.ceil(frames / 24))
        rows = []
        previous = None
        for i in sorted(set(range(0, frames, step)) | {frames - 1}):
            im.seek(i)
            text, previous = _sample(engine, im.copy(), previous)
            rows.append(f"Frame {i + 1} of {frames} · {text}")
        return "\n".join(rows)


def _recording(data: bytes, ext: str) -> str:
    import av

    engine = MediaAnalyzer()
    rows: list[tuple[float, str]] = []
    # Force a media demuxer. Never allow a playlist or linked resource to open a URL.
    with av.open(
        BytesIO(data), mode="r", format=CONTAINERS[ext], options={"protocol_whitelist": "none"}
    ) as container:
        video = next(iter(container.streams.video), None)
        audio = next(iter(container.streams.audio), None)
        duration = (container.duration or 0) / av.time_base
        step = max(0.5, duration / 24)
        if not video and not audio:
            raise ValueError("No readable media stream.")
        if duration > 600:
            raise ValueError("Choose up to ten minutes of media.")
        if video and video.codec_context.width * video.codec_context.height > MAX_PIXELS:
            raise ValueError("Video too large.")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        buf = bytearray()
        start = 0.0

        def flush() -> None:
            nonlocal start
            while buf:
                chunk = bytes(buf[:160000])
                del buf[: len(chunk)]
                view = engine.audio_window(chunk, True)
                end = start + len(chunk) / 32000
                line = f"Audio {start:.2f}–{end:.2f} s · {view['summary']}"
                if "peak_hz" in view:
                    line += f" Strongest frequency {view['peak_hz']} Hz."
                if view.get("transcript"):
                    line += " Speech estimate: " + view["transcript"]
                else:
                    line += " Speech recognition " + view["recognition"] + "."
                rows.append((start, line))
                start = end
                if len(buf) < 160000:
                    break

        previous = None
        next_at = 0.0
        count = 0
        offset = (container.start_time or 0) / av.time_base
        for frame in container.decode(*[stream for stream in (video, audio) if stream is not None]):
            if not isinstance(frame, (av.VideoFrame, av.AudioFrame)):
                continue
            stamp = max(0.0, float(frame.time or 0.0) - offset)
            if stamp > 601 or start > 601:
                raise ValueError("Recording exceeds ten minutes.")
            if isinstance(frame, av.VideoFrame):
                if frame.width * frame.height > MAX_PIXELS:
                    raise ValueError("Video too large.")
                if stamp < next_at:
                    continue
                if count >= 32:
                    raise ValueError("Recording lacks a reliable duration. Use a shorter clip.")
                text, previous = _sample(engine, frame.to_image(), previous)
                rows.append((stamp, f"Video {stamp:.2f} s · {text}"))
                next_at = stamp + step
                count += 1
            elif isinstance(frame, av.AudioFrame):
                if not buf:
                    start = stamp
                for block in resampler.resample(frame):
                    buf.extend(block.to_ndarray().tobytes())
                    if len(buf) >= 160000:
                        flush()
        if audio:
            for block in resampler.resample(None):
                buf.extend(block.to_ndarray().tobytes())
        while buf:
            flush()
    if not rows:
        raise ValueError("No readable audio or frames.")
    return "\n".join(line for _, line in sorted(rows))


def media(data: bytes, ext: str) -> str:
    return _images(data, ext) if ext in IMAGES else _recording(data, ext)
