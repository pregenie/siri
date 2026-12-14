"""Local audio and sampled video ingestion, retention and evidence isolation."""

from __future__ import annotations

import base64
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from siri.live.analysis import Record
from siri.live.generation import prompt, simulate
from siri.live.journal import Journal
from siri.live.media import Features, MediaAnalyzer
from siri.live.schema import MediaPacket, Question, decode_media
from siri.node.rehearsal import paired_client
from siri.node.server import create_node_app

API = "/api/live/workshop"
SOURCE = {"session": "session-1", "sequence": 0}
QUESTION = {**SOURCE, "kind": "question", "source": "operator", "text": "What changed?"}


def client(tmp: Path) -> TestClient:
    return paired_client(
        create_node_app(
            database_url=f"sqlite:///{tmp / 'live.db'}",
            live_stream_fn=simulate,
            active_backend_name="mock",
        )
    )


def tone(level: float = 0.5, **overrides: object) -> Record:
    values = (32767 * level * np.sin(2 * np.pi * 440 * np.arange(16000) / 16000)).astype("<i2")
    return {
        **SOURCE,
        "kind": "audio",
        "source": "mic",
        "sample_rate": 16000,
        "pcm16": base64.b64encode(values.tobytes()).decode(),
        **overrides,
    }


def frame(value: int = 25, changed: bool = False, **overrides: object) -> Record:
    data = np.full((240, 320, 3), value, dtype=np.uint8)
    if changed:
        data[:, :100, :] = 250
    return {
        **SOURCE,
        "kind": "video",
        "source": "camera",
        "width": 320,
        "height": 240,
        "rgb24": base64.b64encode(data.tobytes()).decode(),
        **overrides,
    }


def test_capture_audio_video_change_questions_and_replay(tmp_path: Path) -> None:
    audio = tone(0.01)
    video = frame()
    with client(tmp_path) as c:
        with c.websocket_connect(API + "/stream") as ws:
            for packet in [audio, video, tone(sequence=1), frame(changed=True, sequence=1)]:
                response = c.post(API + "/media", json=packet)
                assert response.json()["status"] == "accepted"
                record = ws.receive_json()["record"]
                assert record["cursor"] == response.json()["cursor"]
                assert "rgb24" not in record["input"] and "pcm16" not in record["input"]
                assert len(record["input"]["sha256"]) == 64
            state = c.get(API + "/state").json()
            a, v = state["media"]
            assert a["view"]["rms_dbfs"] == pytest.approx(-9, abs=0.2)
            assert a["view"]["peak_hz"] == 440
            assert a["view"]["recognition"] == "off"
            assert v["view"]["changed_pct"] >= 25
            assert "changed" in v["view"]["follow_up"]
            assert "sound" in a["view"]["follow_up"]
            assert "pcm16" not in a["input"] and "rgb24" not in v["input"]
            reply = {
                **SOURCE,
                "kind": "text",
                "source": "me",
                "text": "I moved the camera.",
                "reply_to": 4,
            }
            assert c.post(API + "/events", json=reply).is_success
            ws.receive_json()
            result = c.post(API + "/ask", json=QUESTION)
            assert json.loads(result.text.splitlines()[0])["evidence"] == [3, 4, 5]
            assert "dBFS" in result.text and "Brightness" in result.text
            ws.receive_json()
            ws.receive_json()
        assert c.post(API + "/media", json=audio).json()["status"] == "duplicate_idempotent"
        assert c.post(API + "/media", json=tone(0.9)).json()["status"] == "quarantined_conflict"
        assert not c.get("/api/live/other/state").json()["media"]
    stored = (tmp_path / "live.db.live.db").read_bytes()
    for sample in (audio["pcm16"], video["rgb24"], tone(0.9)["pcm16"]):
        assert sample[:128].encode() not in stored
        assert base64.b64decode(sample)[:128] not in stored
    with client(tmp_path) as c:
        restored = c.get(API + "/state").json()
        assert len(restored["media"]) == 2
        assert restored["conversation"][-1]["view"]["evidence"] == [3, 4, 5]
        assert c.post(API + "/media", json=frame(sequence=2)).is_success
        assert "changed_pct" not in c.get(API + "/state").json()["media"][1]["view"]


def test_invalid_payload_size_origin_and_dimensions(tmp_path: Path) -> None:
    with client(tmp_path) as c:
        for packet in (
            tone(sample_rate=48000),
            tone(pcm16="!!!"),
            tone(pcm16="AA=="),
            frame(height=32),
            frame(width=True),
            frame(recognize="yes"),
            frame(rgb24="!!!!"),
            {**tone(), "raw": "private"},
            QUESTION,
        ):
            response = c.post(API + "/media", json=packet)
            assert response.status_code == 422
            assert len(response.content) < 2048
        assert c.post(API + "/media", json=frame(rgb24="x" * 950000)).status_code == 413
        assert c.post(API + "/events", json=frame()).status_code == 413
        assert (
            c.post(
                API + "/media", json=tone(), headers={"origin": "https://other.test"}
            ).status_code
            == 403
        )
        assert c.get(API + "/state").json()["cursor"] == 0
        for asset in ("audio-worklet.js", "capture.js"):
            assert c.get("/api/live/" + asset).status_code == 200


def test_derived_text_survives_silence_and_stale_frames_are_excluded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    monkeypatch.setattr("siri.live.journal.utc_now", lambda: now)
    monkeypatch.setattr("siri.live.media.capabilities", lambda: {"speech": True, "vision": False})
    monkeypatch.setattr(MediaAnalyzer, "_transcribe", lambda *_: "Open the second valve.")
    analyzer = MediaAnalyzer()
    j = Journal(tmp_path / "journal.db")
    try:

        def accept(data: Record) -> str:
            packet = decode_media.validate_python(data)
            features = analyzer.analyze(packet)
            if packet.kind == "video":
                features.view.update(visible_text="Panel A", labels=["screen"])
            return j.accept("room", features)[0].status

        assert accept(tone(transcribe=True)) == "accepted"
        now += timedelta(seconds=1)
        assert accept(tone(0, sequence=1, transcribe=True)) == "accepted"
        assert accept(frame()) == "accepted"
        q = Question.model_validate(QUESTION)
        _, evidence = j.accept("room", q)
        text = prompt(q.text, evidence)
        assert "Open the second valve." in text and "Panel A" in text and "screen" in text
        assert len(j.snapshot("room")["transcripts"]) == 1
        now += timedelta(seconds=13)
        _, later = j.accept("room", q.model_copy(update={"sequence": 1}))
        assert "Panel A" not in prompt(q.text, later)
        assert "Open the second valve." in prompt(q.text, later)
        assert accept(frame(changed=True, sequence=3)) == "accepted"
        assert "follow_up" not in j.snapshot("room")["media"][1]["view"]
        assert accept(frame(sequence=2)) == "quarantined_late"
        now += timedelta(seconds=1)
        assert accept(frame(session="new")) == "accepted"
        assert accept(frame(sequence=4)) == "quarantined_late"
    finally:
        j.close()


def test_backpressure_and_unavailable_recognizers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("siri.live.media.capabilities", lambda: {"speech": False, "vision": False})
    monkeypatch.setattr("siri.live.media.vision_backend", lambda: None)
    begin, release = threading.Event(), threading.Event()
    original = MediaAnalyzer.analyze

    def slow(self: MediaAnalyzer, packet: MediaPacket) -> Features:
        if packet.kind == "audio":
            begin.set()
            assert release.wait(5)
        return original(self, packet)

    monkeypatch.setattr(MediaAnalyzer, "analyze", slow)
    with client(tmp_path) as c, ThreadPoolExecutor(1) as pool:
        job = pool.submit(c.post, API + "/media", json=tone(transcribe=True))
        try:
            assert begin.wait(5)
            assert c.post(API + "/media", json=tone(sequence=1)).status_code == 429
            assert c.post(API + "/media", json=frame(recognize=True)).is_success
            assert c.post(
                API + "/events", json={**SOURCE, "source": "me", "kind": "text", "text": "note"}
            ).is_success
        finally:
            release.set()
        assert job.result(timeout=5).is_success
        state = c.get(API + "/state").json()
        assert all(m["view"]["recognition"] == "unavailable" for m in state["media"])
        assert state["cursor"] == 3


def test_next_media_sample_learning_and_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(UTC)
    monkeypatch.setattr("siri.live.journal.utc_now", lambda: now)
    j = Journal(None)
    analyzer = MediaAnalyzer()
    try:
        for i in range(6):
            now += timedelta(seconds=1)
            for data in (frame(100 + i * 30, sequence=i), tone(0.01 * 2**i, sequence=i)):
                features = analyzer.analyze(decode_media.validate_python(data))
                j.accept("room", features)
        audio, video = j.snapshot("room")["media"]
        for reading in (audio, video):
            view = reading["view"]
            assert view["comparisons"] == 4
            assert view["method"] == "trend"
            assert view["trend_error"] < view["hold_error"]
        assert video["view"]["forecast"] == 100.0
        now += timedelta(seconds=1)
        j.accept("room", analyzer.analyze(decode_media.validate_python(frame(40, sequence=9))))
        restarted = j.snapshot("room")["media"][1]["view"]
        assert restarted["method"] == "hold" and "absolute_error" not in restarted
    finally:
        j.close()
