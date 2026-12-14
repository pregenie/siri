"""Acceptance checks for the local observation and response contract."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

from siri.config import SiriSettings
from siri.inference.ollama import OllamaBackend
from siri.live.analysis import Record
from siri.live.generation import StreamFn, _http_chunks, local_stream, prompt, simulate
from siri.live.journal import Journal
from siri.live.schema import Sensor, decode_observation
from siri.node.rehearsal import paired_client
from siri.node.server import create_node_app

API = "/api/live/rig"
IDENTITY = {"session": "boot", "source": "operator", "sequence": 0}
NOTE: Record = {**IDENTITY, "kind": "text", "text": "I opened the second valve."}
ASK = {**IDENTITY, "kind": "question", "text": "What is the current pressure?"}


def reading(seq: int, value: float | None, **overrides: Any) -> Record:
    return {
        "session": "boot",
        "source": "pressure",
        "sequence": seq,
        "unit": "kPa",
        "value": value,
        "kind": "sensor",
        **overrides,
    }


def client(path: Path, fn: StreamFn | None = simulate) -> TestClient:
    return paired_client(
        create_node_app(
            database_url=f"sqlite:///{path / 'local.db'}",
            live_stream_fn=fn,
            active_backend_name="mock",
        )
    )


class Lines(Protocol):
    @property
    def status_code(self) -> int: ...

    def iter_lines(self) -> Iterator[str]: ...


def frames(response: Lines) -> list[Record]:
    return [json.loads(line) for line in response.iter_lines()]


def test_observe_ask_repeat_restart_and_no_answer_feedback(tmp_path: Path) -> None:
    history = []
    with client(tmp_path) as c:
        assert "/live" in c.get("/").text
        assert "Live observations" in c.get("/live").text
        assert c.post(API + "/events", json=reading(0, 42)).json()["status"] == "accepted"
        first = frames(c.post(API + "/ask", json=ASK))
        assert "42 kPa" in first[2]["text"]
        assert first[0]["simulated"]
        assert first[-1]["type"] == "done"
        history.append(first[0]["cursor"])
        for data, status in (
            (reading(0, 42), "duplicate_idempotent"),
            (reading(0, 100), "quarantined_conflict"),
        ):
            assert c.post(API + "/events", json=data).json()["status"] == status
        assert c.post(API + "/ask", json=ASK).json()["status"] == "duplicate_idempotent"
        assert c.get(API + "/state").json()["cursor"] == 3

    def capture(question: str, evidence: list[Record]) -> Iterator[str]:
        assert all(r["input"]["kind"] != "answer" for r in evidence)
        user = prompt(question, evidence)
        assert "42.0 kPa" not in user and '"reading": 31.0' in user
        assert NOTE["text"] in user and "valve.open" in user
        yield from simulate(question, evidence)

    with client(tmp_path, capture) as c:
        receipt = c.post(API + "/events", json=reading(1, 31)).json()
        cursor = receipt["cursor"]
        r = c.get(API + "/state").json()
        assert "42 to 31 kPa" in r["sensors"][0]["view"]["follow_up"]
        note = {**NOTE, "reply_to": cursor}
        assert c.post("/api/live/other/events", json=note).status_code == 422
        assert c.post(API + "/events", json=note).is_success
        event = {**IDENTITY, "kind": "event", "name": "valve.open", "fields": {"id": 2}}
        assert c.post(API + "/events", json=event).is_success
        second = frames(c.post(API + "/ask", json={**ASK, "sequence": 1}))
        assert "31 kPa" in second[2]["text"]
        assert second[0]["evidence"] == [history[0], cursor, cursor + 1, cursor + 2]
        assert second[-1]["type"] == "done"
        assert c.get("/api/live/other/state").json()["cursor"] == 0
        assert (
            c.post(API + "/events", json=reading(0, 42)).json()["status"] == "duplicate_idempotent"
        )


def test_concurrent_generation_freezes_evidence_and_leaves_input_open(tmp_path: Path) -> None:
    started, finish = threading.Event(), threading.Event()

    def generate(question: str, evidence: list[Record]) -> Iterator[str]:
        yield "Seen "
        started.set()
        assert finish.wait(5)
        yield str(evidence[0]["input"]["value"])

    with client(tmp_path, generate) as c, ThreadPoolExecutor(1) as pool:
        c.post(API + "/events", json=reading(0, 42))
        with c.websocket_connect(API + "/stream?after=1") as viewer:
            task = pool.submit(c.post, API + "/ask", json=ASK)
            try:
                assert started.wait(5)
                assert viewer.receive_json()["record"]["input"]["kind"] == "question"
                assert c.post(API + "/ask", json={**ASK, "sequence": 1}).status_code == 429
                c.post(API + "/events", json=reading(1, 31))
                assert viewer.receive_json()["record"]["view"]["follow_up"]
                viewer.send_json(NOTE)
                receipt = viewer.receive_json()
                assert receipt["type"] == "receipt" and receipt["status"] == "accepted"
                assert viewer.receive_json()["record"]["input"]["text"] == NOTE["text"]
            finally:
                finish.set()
            result = frames(task.result(timeout=5))
            assert [r["type"] for r in result] == ["start", "delta", "delta", "done"]
            assert result[2]["text"] == "42.0"
            answer = viewer.receive_json()["record"]
            assert answer["input"]["text"] == "Seen 42.0"
            assert answer["view"]["evidence"] == [1]
            assert (
                answer["view"]["as_of"]
                == c.get(API + "/state").json()["timeline"][1]["received_at"]
            )
        with c.websocket_connect(API + "/stream?after=3") as viewer:
            assert [viewer.receive_json()["record"]["cursor"] for _ in range(2)] == [4, 5]
            viewer.send_json(ASK)
            assert viewer.receive_json()["type"] == "error"


def test_learning_continuity_missing_late_and_reboot(tmp_path: Path) -> None:
    j = Journal(tmp_path / "series.db")

    def send(data: Record) -> str:
        return j.accept("rig", Sensor.model_validate(data))[0].status

    def latest() -> Record:
        result: Record = j.snapshot("rig")["sensors"][0]["view"]
        return result

    try:
        for i in range(5):
            assert send(reading(i, 10 + i)) == "accepted"
        assert latest()["comparisons"] == 3
        assert latest()["trend_error"] == 0
        assert latest()["method"] == "trend" and latest()["forecast"] == 15
        assert send(reading(5, 14)) == "accepted"
        assert latest()["absolute_error"] == 1
        send(reading(7, 1))
        assert latest()["comparisons"] == 0 and "follow_up" not in latest()
        assert send(reading(6, 20)) == "quarantined_late"
        send(reading(8, None, quality="missing"))
        assert not latest()["usable"] and "forecast" not in latest()
        send(reading(9, 42))
        assert "delta" not in latest()
        send(reading(0, 20, session="new"))
        assert "previous" not in latest()
        assert send(reading(10, 43)) == "quarantined_late"
        with pytest.raises(ValueError, match="units"):
            send(reading(1, 4, unit="Pa", session="new"))
        assert latest()["forecast"] == 20
    finally:
        j.close()


def test_causality_age_and_related_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr("siri.live.journal.utc_now", lambda: now)
    j = Journal(None)

    def ingest(data: Record) -> Record:
        assert j.accept("test", Sensor.model_validate(data))[0].status == "accepted"
        return j.since("test", j.snapshot("test")["cursor"] - 1)[0]

    try:
        with pytest.raises(ValueError, match="future"):
            ingest(reading(0, 1, at=now + timedelta(seconds=2)))
        old = ingest(reading(0, 2, at=now - timedelta(minutes=3)))
        assert not old["view"]["usable"]
        ingest(reading(1, 42, at=now - timedelta(seconds=2)))
        ingest(reading(0, 1, source="vibration", unit="g", at=now - timedelta(seconds=1)))
        ingest(reading(1, 1.1, source="vibration", unit="g"))
        view = ingest(reading(2, 31, at=now - timedelta(milliseconds=1)))["view"]
        assert "absolute_error" not in view
        assert "Vibration" not in view["follow_up"]
        now += timedelta(seconds=1)
        assert "follow_up" not in ingest(reading(3, 18))["view"]
        now += timedelta(seconds=61)
        assert all(not r["fresh"] for r in j.snapshot("test")["sensors"])
        assert "previous" not in ingest(reading(4, 42))["view"]
        ingest(reading(2, 1.2, source="vibration", unit="g"))
        now += timedelta(seconds=1)
        ingest(reading(3, 1.3, source="vibration", unit="g"))
        combined = ingest(reading(5, 31))["view"]
        assert "Vibration also changed" in combined["follow_up"]
    finally:
        j.close()


def test_boundaries_and_validation(tmp_path: Path) -> None:
    with client(tmp_path, None) as c:
        assert c.post(API + "/ask", json=ASK).status_code == 503
        for h in (
            {"Origin": "https://other.test"},
            {"X-SIRI-Remote-Client": "1"},
            {"Host": "not-local.test"},
            {"X-Forwarded-For": "127.0.0.1"},
        ):
            assert c.get(API + "/state", headers=h).status_code == 403
            assert c.post(API + "/events", headers=h, json=NOTE).status_code == 403
            with (
                pytest.raises(WebSocketDisconnect),
                c.websocket_connect(API + "/stream", headers=h),
            ):
                pytest.fail("Remote socket opened")
        assert c.post(API + "/events", json={**NOTE, "text": "x" * 20000}).status_code == 413
        assert c.post(API + "/events", json=ASK).status_code == 422
        for token in ("NaN", "Infinity", "-Infinity"):
            response = c.post(
                API + "/events",
                headers={"content-type": "application/json"},
                content=json.dumps(reading(1, 12345)).replace("12345", token),
            )
            assert response.status_code == 422
        assert c.post(API + "/events", json=NOTE).status_code == 200
        assert c.get(API + "/state").json()["cursor"] == 1
        for data in [
            reading(1, None),
            reading(1, True),
            reading(1, 1, unit="mystery"),
            reading(1, 1, at="2026-01-01T00:00:00"),
            reading(-1, 0),
            {**NOTE, "text": "  "},
            {**NOTE, "extra": "field"},
        ]:
            assert c.post(API + "/events", json=data).status_code == 422
    with pytest.raises(ValidationError):
        decode_observation.validate_python(reading(1, float("nan")))


def test_interrupted_model_and_recovery(tmp_path: Path) -> None:
    def failing(question: str, evidence: list[Record]) -> Iterator[str]:
        yield "unfinished"
        raise RuntimeError("private provider detail")

    with client(tmp_path, failing) as c:
        result = frames(c.post(API + "/ask", json=ASK))
        assert result[-1]["type"] == "error" and "private" not in str(result)
        last = c.get(API + "/state").json()["timeline"][-1]
        assert last["input"]["text"] is None and last["view"]["status"] == "interrupted"
        assert frames(c.post(API + "/ask", json={**ASK, "sequence": 1}))[-1]["type"] == "error"


def test_same_slot_concurrent_and_dense_stream(tmp_path: Path) -> None:
    j = Journal(tmp_path / "local.db")
    try:
        item = Sensor.model_validate(reading(0, 10))
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda _: j.accept("r", item)[0].status, range(24)))
        assert results.count("accepted") == 1 and results.count("duplicate_idempotent") == 23
        j.accept("r", decode_observation.validate_python(NOTE))
        for i in range(1, 80):
            j.accept("r", Sensor.model_validate(reading(i, 10)))
        assert len(j.since("r", 0)) == 64 and len(j.since("r", 64)) == 17
        snapshot = j.snapshot("r")
        assert snapshot["conversation"][0]["input"]["text"] == NOTE["text"]
        assert len(snapshot["timeline"]) == 50
    finally:
        j.close()


def test_http_stream_parsing_and_provider_scope() -> None:
    def response(body: str) -> httpx.Response:
        return httpx.Response(200, request=httpx.Request("POST", "http://localhost"), text=body)

    native = '{"message":{"content":"yes"}}\n{"done":true}\n'
    compat = 'data: {"choices":[{"delta":{"content":"yes"}}]}\n\ndata: [DONE]\n'
    assert list(_http_chunks(response(native), True)) == ["yes"]
    assert list(_http_chunks(response(compat), False)) == ["yes"]
    with pytest.raises(RuntimeError, match="interrupted"):
        list(_http_chunks(response('{"message":{"content":"partial"}}'), True))
    backend = OllamaBackend()
    try:
        settings = SiriSettings(ollama_base_url="https://example.com")
        assert local_stream(backend, settings, "local", threading.Lock()) is None
    finally:
        backend.close()


def test_signal_block_adapter_honors_lineage_quality_and_integrity() -> None:
    from siri.live.feed import from_block
    from siri.observations.streams import SignalBlock

    now = datetime.now(UTC)
    raw = SignalBlock(
        record_id="p0",
        stream_id="pressure",
        emitter_id="sensor",
        owner_id="owner",
        sample_rate_hz=1,
        unit="kPa",
        sequence=0,
        sample_start=now,
        sample_end=now,
        available_at=now,
        origin_root_ids=["p0"],
        values=[[42]],
    )
    sensor = from_block(raw)
    assert (
        sensor.value == 42 and sensor.block_ref and sensor.block_ref.digest == raw.compute_digest()
    )
    assert from_block(raw.model_copy(update={"valid_mask": [False]})).quality == "degraded"
    assert from_block(raw.model_copy(update={"values": [[None]]})).quality == "missing"
    with pytest.raises(ValueError, match="digest"):
        from_block(raw.model_copy(update={"content_digest": "false"}))
    with pytest.raises(ValueError, match="scalar"):
        from_block(raw.model_copy(update={"values": [[1, 2]]}))


def test_workspace_general_chat_is_separate_from_measurements(tmp_path: Path) -> None:
    calls: list[str] = []

    def general(question: str, evidence: list[Record]) -> Iterator[str]:
        assert evidence == []
        calls.append(question)
        yield "General answer"

    app = create_node_app(
        database_url=f"sqlite:///{tmp_path / 'chat.db'}",
        live_stream_fn=simulate,
        workspace_chat_fn=general,
        chat_router=lambda question: ("selected for " + question, general),
        active_backend_name="mlx",
    )
    from network_fixtures import verify_fixture

    from siri.identity import vault
    from siri.identity.records import READ
    from siri.identity.service import signed_request

    with paired_client(app) as c:
        assert c.get("/api/ask/status").json()["workspace_stream"]
        ledger = c.get("/api/v2/status").json()["ledger"]
        profile = vault.create("Fixture", ledger)
        device = vault.key(profile["device"]).public_key_hex
        profile = vault.advance(
            profile, {device: vault.grant("Chat", READ + ["inputs.send"], ledger)}
        )
        headers = {"X-SIRI-Workspace": "1"}
        sid = c.post(
            "/api/v2/command", json=signed_request(profile, ledger, "unlock", {}), headers=headers
        ).json()["session"]
        question = {**ASK, "source": "workspace-chat", "text": "What is a planet?"}
        assert c.post(API + "/ask", json=question).status_code == 403

        def chat(seq: int) -> Lines:
            data = {"room": "rig", "item": {**question, "sequence": seq}}
            response: Lines = c.post(
                "/api/v2/ask",
                headers=headers,
                json=signed_request(profile, ledger, "node-chat", data, sid=sid),
            )
            return response

        assert chat(0).status_code == 403
        verify_fixture(f"sqlite:///{tmp_path / 'chat.db'}", "workspace", ledger, device)
        answer = frames(chat(0))
        assert answer[0]["evidence"] == []
        assert answer[0]["model"] == "selected for " + str(question["text"])
        assert answer[1]["text"] == "General answer"
        assert c.post(API + "/events", json=reading(0, 42)).is_success
        current = frames(c.post(API + "/ask", json=ASK))
        assert "42 kPa" in "".join(frame.get("text", "") for frame in current)
        again = frames(chat(1))
        assert again[0]["evidence"] == []
        assert calls == [question["text"], question["text"]]
    with client(tmp_path) as observation_only:
        assert observation_only.get("/api/ask/status").status_code == 200
        assert observation_only.post(API + "/ask", json=question).status_code == 403
