"""Local comparisons, hard resource limits and selection across task boundaries."""

import json
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from siri.config import SiriSettings
from siri.node import automatic, comparison, desktop, efficiency
from siri.node.efficiency import Trial, compare, task_for
from siri.node.engines import DEFAULT_MODEL, Capacity, Engine, choose, select

HOST = Capacity(24, 14, 50, "Apple Metal", 10)
REF = Engine("mlx", DEFAULT_MODEL, 1.5, 0.8, 2.3)
SMALL = Engine("ollama", "small", 1, 0.6, 1.9, revision="123")
BIG = Engine("ollama", "big", 7, 4.5, 7, revision="456")


def trial(
    general: int = 6,
    complex: int = 5,
    evidence: int = 5,
    platform: int = 6,
    seconds: float = 1.0,
    wh: float | None = 0.1,
    **kwargs: Any,
) -> Trial:
    groups = ("general", "complex", "evidence", "platform")
    return Trial(
        signature="a" * 64,
        measured_at=int(time.time()),
        general=general,
        complex=complex,
        evidence=evidence,
        platform=platform,
        seconds=seconds * 4,
        time_by_group=dict.fromkeys(groups, seconds),
        energy_wh=wh * 4 if wh else None,
        wh_by_group=dict.fromkeys(groups, wh) if wh else None,
        source="macos_battery" if wh else None,
        **kwargs,
    )


def test_reference_reuse_and_hardware_caps() -> None:
    assert select(HOST, [BIG, SMALL, REF], ollama=False).active == REF
    assert select(HOST, [BIG, SMALL], ollama=False).active == SMALL
    assert select(HOST, [REF, SMALL], ollama=True, preferred="missing").active is None
    assert select(replace(HOST, ram_limit=4), [BIG], ollama=True, preferred=BIG.ref).active is None
    assert select(replace(HOST, available=3), [REF], ollama=True).active is None
    assert select(replace(HOST, disk_limit=0), [REF], ollama=True).active == REF
    for hw in (
        replace(HOST, free_disk=5.124),
        replace(HOST, disk_limit=3.124),
        replace(HOST, ram_limit=4.49),
    ):
        assert select(hw, [REF], ollama=True).upgrade is None
    upgrade = select(replace(HOST, free_disk=5.125, ram_limit=4.5), [REF], ollama=True).upgrade
    assert upgrade and upgrade.ref == "qwen2.5:3b"


def test_task_selection_and_reliability_priority() -> None:
    slow = replace(BIG, trial=trial(general=8, complex=10, evidence=5, seconds=2, wh=0.2))
    efficient = replace(REF, trial=trial(general=5, complex=2, evidence=6))
    engines = [slow, efficient, SMALL]
    assert choose(HOST, engines, "reasoning")[0] == slow
    rates = select(HOST, engines, ollama=False).decision("reasoning")["rates"]
    assert rates[slow.ref] == {"passed": 10, "seconds": 2, "wh": 0.2, "per_second": 5, "per_wh": 50}
    assert trial(wh=None).rates("general")["per_wh"] is None
    for task in ("platform", "distributed", "research"):
        assert choose(HOST, engines, task)[0] == efficient
    assert choose(HOST, engines, "reasoning", SMALL.ref)[0] == SMALL
    assert choose(HOST, [replace(BIG, trial=trial(complex=0)), REF], "reasoning")[0] == REF
    assert choose(HOST, [replace(BIG, trial=trial(0, 0, 0, 0)), REF], "general")[0] == REF
    assert task_for("How does SIRI choose a model?") == "platform"
    assert task_for("Calculate 12 + 19") == "reasoning"
    assert task_for("What is an orange?") == "general"


def test_comparable_cost_per_success_and_missing_energy() -> None:
    a = replace(SMALL, trial=trial(peak_gib=1.0))
    b = replace(BIG, trial=trial(peak_gib=2.0))
    scores, w = compare([a, b], "general", False)
    assert list(w.values()) == [0.30, 0.20, 0.15, 0.10, 0.10, 0.10, 0.05]
    assert scores[a.ref] > scores[b.ref]
    _, w = compare([a, b], "general", True)
    assert w["energy"] == 2 * w["memory"]
    for t in (trial(wh=None), trial().model_copy(update={"source": "linux_rapl"})):
        _, w = compare([a, replace(BIG, trial=t)], "general", True)
        assert w["energy"] == 0 and sum(w.values()) == pytest.approx(1.0)
    cheap = replace(a, ref="cheap", trial=trial(2, 2, 0, 0, seconds=0.5, wh=0.05, peak_gib=1.0))
    scores, _ = compare([a, cheap], "general", False)
    assert scores[a.ref] > scores[cheap.ref]
    equal = replace(a, ref="another")
    assert choose(HOST, [a, equal], "general")[0] == choose(HOST, [equal, a], "general")[0]


def test_cache_tied_to_runtime_revision_host_and_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(efficiency, "ROOT", tmp_path)
    key = efficiency.signature(HOST, SMALL)
    assert key
    entry = trial().model_copy(update={"signature": key})
    efficiency.save_trial(entry)
    assert efficiency.read_trial(HOST, SMALL) == entry
    assert efficiency.read_trial(replace(HOST, cores=20), SMALL) is None
    assert efficiency.read_trial(HOST, replace(SMALL, revision="different")) is None
    for change in (
        {"measured_at": 1},
        {"measured_at": int(time.time()) + 300},
        {"general": 99},
        {"energy_wh": None},
        {"seconds": 2.0},
    ):
        efficiency.save_trial(entry.model_copy(update=change))
        assert efficiency.read_trial(HOST, SMALL) is None
    efficiency.save_trial(entry)
    path = tmp_path / (key + ".json")
    data = json.loads(path.read_bytes())
    for invalid in (
        "bad",
        json.dumps(dict(data, checksum="bad")),
        json.dumps({"trial": {"seconds": float("nan")}}),
    ):
        path.write_text(invalid)
        assert efficiency.read_trial(HOST, SMALL) is None


def test_evidence_requires_correct_answers_in_both_orders() -> None:
    calls: list[str] = []

    def ask(group: str, q: str) -> str:
        calls.append(q)
        if group == "evidence":
            for first, _, claim, expected in efficiency.POLICY[group]:
                if q.endswith(claim) and "Record 1: " + first in q:
                    return str(expected)
        return "invalid"

    def check_topic(t: str) -> bool:
        calls.append(t)
        return True

    counts = comparison.test_items(ask, check_topic)
    assert len(calls) == 40 and counts == dict(general=0, complex=0, evidence=0, platform=6)


def test_compare_api_scope_busy_cancel_and_pinned_auto(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = select(HOST, [SMALL, REF], preferred=SMALL.ref, ollama=True)
    chat = desktop.LocalChat(SiriSettings(), model=SMALL.ref)
    monkeypatch.setattr(chat, "inspect", lambda: plan)
    assert "small" in chat.answer("auto", "What model are you running?")
    with pytest.raises(LookupError):
        chat.answer(REF.ref, "What model are you running?")
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(InterruptedError):
        chat.compare_models("unknown", cancelled)
    monkeypatch.setattr(desktop, "benchmark", lambda *a, **kw: {SMALL.ref: "Compared"})
    with TestClient(desktop.desktop_app(chat)) as client:
        path = "/api/desktop/compare"
        headers = {"X-SIRI-Workspace": "1"}
        body = {"scope": "installed"}
        assert (
            client.post(path, json={**body, "prompt": "secret"}, headers=headers).status_code == 400
        )
        with chat.lock:
            assert client.post(path, json=body, headers=headers).status_code == 429
        assert client.post(path, json=body, headers=headers).json() == {
            "results": {"small": "Compared"}
        }


def test_explicit_worker_auto_pins_local_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = replace(REF, path=tmp_path)

    def discover(url: str, **kwargs: Any) -> Any:
        assert kwargs["task"] == "distributed"
        return select(replace(HOST, ram_limit=kwargs["ram_limit"]), [engine], ollama=False)

    monkeypatch.setattr(automatic, "discover", discover)
    name, backend = automatic.for_run(SiriSettings(), "distributed", ram_limit=4)
    assert name == DEFAULT_MODEL and isinstance(backend, automatic.SnapshotBackend)
    assert backend._resolve_ref(name) == str(tmp_path)
    with pytest.raises(ValueError, match="fits"):
        automatic.for_run(SiriSettings(), "distributed", ram_limit=1)
