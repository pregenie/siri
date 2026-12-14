"""Installed-first selection, bounded installs and the loopback chat contract."""

from __future__ import annotations

import importlib.util
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from siri.config import SiriSettings
from siri.node import desktop, engines
from siri.node.desktop import LocalChat, desktop_app
from siri.node.engines import GIB, Capacity, Engine, select
from siri.node.installer import resolve_and_pull_ollama_model
from siri.node.platforms import PlatformRegistry
from siri.node.schema import OptInContract, PlatformProbe

MAC = Capacity(24, 12, 100, "Apple Metal", 12)
SMALL = Engine(
    "mlx", "cached", 1.5, 0.81, 2.34, Path("/private/snapshot"), Path("/private/adapter")
)
LARGE = Engine("ollama", "local:7b", 7, 5, 7.5)


def test_installed_before_download_manual_override_and_caps() -> None:
    assert select(MAC, [SMALL, LARGE], ollama=True).active == SMALL
    assert select(MAC, [SMALL, LARGE], ollama=True).upgrade is None
    assert select(MAC, [SMALL, LARGE], ollama=True, preferred=LARGE.ref).active == LARGE
    assert select(MAC, [SMALL, LARGE], ollama=True, preferred="cached").active == SMALL
    pinned = select(MAC, [SMALL, LARGE], ollama=True, preferred="gone")
    assert not pinned.active and not pinned.upgrade
    assert all(m.reason(MAC) for m in pinned.engines)
    limited = select(replace(MAC, disk_limit=0, ram_limit=4), [LARGE, SMALL], ollama=True)
    assert limited.active == SMALL and not limited.upgrade
    assert "private" not in json.dumps(limited.public())
    assert select(MAC, [replace(SMALL, adapter=None), SMALL], ollama=False).active == SMALL
    assert not select(replace(MAC, available=0), [SMALL], ollama=True).active
    assert not select(replace(MAC, total=0), [SMALL], ollama=True).upgrade
    assert select(replace(MAC, available=3), [replace(LARGE, resident=True)], ollama=True).active
    assert not select(
        replace(MAC, ram_limit=3), [replace(LARGE, resident=True)], ollama=True
    ).active


@pytest.mark.parametrize(
    ("hardware", "tag"),
    [
        (MAC, "qwen2.5:1.5b"),
        (replace(MAC, available=19), "qwen2.5:1.5b"),
        (replace(MAC, available=19, accelerator="CPU"), "qwen2.5:1.5b"),
        (replace(MAC, available=19, accelerator="NVIDIA CUDA", gpu_free=16), "qwen2.5:1.5b"),
        (replace(MAC, available=19, accelerator="NVIDIA CUDA", gpu_free=3), "qwen2.5:1.5b"),
        (replace(MAC, accelerator="CPU", cores=2), "qwen2.5:1.5b"),
        (replace(MAC, free_disk=7), "qwen2.5:1.5b"),
        (replace(MAC, disk_limit=1), "qwen2.5:0.5b"),
        (replace(MAC, ram_limit=0), None),
        (replace(MAC, free_disk=2.5), None),
        (replace(MAC, available=1.5), None),
    ],
)
def test_install_budget(hardware: Capacity, tag: str | None) -> None:
    plan = select(hardware, [], ollama=True)
    assert (plan.upgrade.ref if plan.upgrade else None) == tag
    assert select(hardware, [], ollama=False).upgrade is None


def test_mlx_rejects_partial_download_and_wrong_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda _: object())
    folder = tmp_path / "models--mlx-community--test-3B" / "snapshots" / "abc"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text('{"model_type":"qwen2"}')
    (folder / "tokenizer_config.json").write_text('{"chat_template":"..." }')
    (folder / "tokenizer.json").write_text("{}")
    idx = folder / "model.safetensors.index.json"
    idx.write_text('{"weight_map":{"a":"one.safetensors","b":"two.safetensors"}}')
    header = b'{"x":{"data_offsets":[0,4]}}'
    sample = len(header).to_bytes(8, "little") + header + b"1234"
    (folder / "one.safetensors").write_bytes(sample)
    assert engines.mlx_inventory(MAC, tmp_path)[0].issue
    (folder / "two.safetensors").write_bytes(sample[:-1])
    assert engines.mlx_inventory(MAC, tmp_path)[0].issue
    (folder / "two.safetensors").write_bytes(sample)
    model = engines.mlx_inventory(MAC, tmp_path)[0]
    assert not model.issue and model.path == folder.resolve()
    assert engines.mlx_inventory(replace(MAC, accelerator="CPU"), tmp_path)[0].issue
    (folder / "adapter_config.json").write_text(json.dumps({"model": model.ref}))
    (folder / "adapters.safetensors").write_bytes(sample)
    (folder / "adapter_manifest.json").write_text(
        json.dumps({"base_model_ref": model.ref, "status": "completed"})
    )
    assert engines.compatible_adapter("different", folder) is None
    assert engines.compatible_adapter(model.ref, folder) == folder.resolve()


def test_only_local_generation_models(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": n,
                            "size": GIB,
                            "details": {"family": "qwen", "parameter_size": "1.5B"},
                        }
                        for n in ("chat:1b", "embed:2b", "big:cloud", "remote:1b", "vector:1b")
                    ]
                },
            )
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "chat:1b", "size": GIB}]})
        name = json.loads(request.content)["model"]
        return httpx.Response(
            200,
            json={
                "capabilities": ["embedding" if name == "vector:1b" else "completion"],
                "remote_host": "other" if name == "remote:1b" else "",
            },
        )

    original = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(handle), **kw)
    )
    for url in (
        "https://example.com",
        "http://localhost:11434/proxy",
        "http://user@localhost",
        "http://127.0.0.1:bad",
    ):
        assert engines.ollama_inventory(url) == (False, [])
    assert not calls
    online, models = engines.ollama_inventory("http://127.0.0.1:11434")
    assert online and [m.ref for m in models if not m.issue] == ["chat:1b"] and models[0].resident


def test_workspace_is_local_and_does_not_install_on_open(monkeypatch: pytest.MonkeyPatch) -> None:
    chat = LocalChat(SiriSettings())
    plan = select(MAC, [SMALL], ollama=True)
    monkeypatch.setattr(chat, "inspect", lambda: plan)
    pulls: list[str] = []

    def pull(name: str, **kwargs: Any) -> bool:
        pulls.append(name)
        return False

    monkeypatch.setattr(desktop, "stream_ollama_pull", pull)
    headers = {"X-SIRI-Workspace": "1"}
    path = "/api/desktop/"
    with TestClient(desktop_app(chat)) as c:
        assert 'data-desktop="1"' in c.get("/").text
        assert c.get(path + "engines").json() == plan.public()
        for bad in (
            {"Host": "other.test"},
            {"Origin": "https://example.org"},
            {"Forwarded": "anything"},
        ):
            assert c.get(path + "engines", headers=bad).status_code == 403
        assert c.get("/api/v2/status").status_code == 404
        for action in ("install", "answer", "compare"):
            assert c.post(path + action, json={}).status_code == 403
            assert c.post(path + action, json={}, headers=headers).status_code == 400
        data = {"model": "unknown", "question": "hello"}
        assert c.post(path + "answer", json=data, headers=headers).status_code == 409
        assert (
            c.post(
                path + "answer", json={**data, "question": "a" * 3001}, headers=headers
            ).status_code
            == 400
        )
        assert (
            c.post(path + "install", json={"model": "cached"}, headers=headers).status_code == 200
        )
        assert c.post(path + "install", json={"model": "other"}, headers=headers).status_code == 409
        assert not pulls
        data = {"model": "qwen2.5:3b"}
        assert c.post(path + "install", json=data, headers=headers).status_code == 401
        assert not pulls

        received = []

        def model(*args: Any) -> str:
            received.append(args[4:])
            return "answer"

        monkeypatch.setattr(chat, "answer", model)
        query = {"model": "cached", "question": "What's next?"}
        turn = {"question": "q" * 500, "answer": "a" * 700}
        invalid: list[dict[str, Any]] = [
            {"history": [turn] * 5},
            {"context": "t" * 4001},
            {"history": [{**turn, "extra": 1}]},
            {"history": [{**turn, "question": "q" * 501}]},
            {"history": [{**turn, "answer": "a" * 701}]},
            {"history": "private"},
            {"context": {}},
            {"node": True},
        ]
        for bad_input in invalid:
            assert (
                c.post(path + "answer", json={**query, **bad_input}, headers=headers).status_code
                == 400
            )
        assert c.post(path + "answer", json=query, headers=headers).is_success
        complete = {**query, "history": [turn] * 4, "context": "木" * 4000}
        assert c.post(path + "answer", json=complete, headers=headers).is_success
        assert received == [(None, ""), ([turn] * 4, "木" * 4000)]


def test_install_rechecks_capacity_and_verifies_result(monkeypatch: pytest.MonkeyPatch) -> None:
    chat = LocalChat(SiriSettings())
    target = "qwen2.5:1.5b"
    pulls: list[str] = []

    def pull(name: str, **kwargs: Any) -> bool:
        pulls.append(name)
        return True

    monkeypatch.setattr(desktop, "stream_ollama_pull", pull)
    before = select(MAC, [], ollama=True)
    after = select(MAC, [replace(LARGE, ref=target)], ollama=True)
    plans = iter(
        [select(replace(MAC, free_disk=2), [], ollama=True), before, before, before, after, after]
    )
    monkeypatch.setattr(chat, "inspect", lambda: next(plans))
    with pytest.raises(ValueError):
        chat.install(target)
    assert not pulls
    with pytest.raises(RuntimeError):
        chat.install(target)
    assert target in chat.install(target)
    assert "Already" in chat.install(target)
    assert pulls == [target, target]


def test_worker_reuse_does_not_charge_twice_or_redownload() -> None:
    registry = PlatformRegistry()
    probe = PlatformProbe(
        os_name="darwin",
        arch="arm64",
        accelerator="apple_metal",
        total_ram_gb=32,
        available_ram_gb=24,
        free_disk_gb=100,
        installed_runtimes=["ollama"],
        installed_ollama_ram={"gemma4:e2b": 5},
    )
    opts = OptInContract(owner_id="user", node_id="local", max_ram_gb=32, max_disk_gb=70)
    for opt_in in (opts, opts.model_copy(update={"allow_auto_install": False, "max_disk_gb": 0.1})):
        plan = registry.plan_provisioning(probe=probe, opt_in=opt_in)
        assert plan.fits_user_caps and plan.selected_model
        assert plan.selected_model.runtime_ref == "gemma4:e2b"
        assert plan.total_required_disk_gb == 0.05
        weights = next(s for s in plan.steps if s.kind == "fetch_verified_weights")
        assert not weights.command and weights.skipped_already_present
        assert any(s.kind == "run_baseline_verification" for s in plan.steps)
    assert "installed_ollama_ram" not in probe.model_dump()
    compared = probe.model_copy(
        update={
            "installed_ollama_ram": {"gemma4:e2b": 5, "gemma4:12b": 14},
            "installed_ollama_priority": {"gemma4:e2b": (3, 81.0), "gemma4:12b": (6, 78.0)},
        }
    )
    assert "installed_ollama_priority" not in compared.model_dump()
    preferred = registry.plan_provisioning(probe=compared, opt_in=opts)
    assert preferred.selected_model and preferred.selected_model.runtime_ref == "gemma4:12b"
    limited = registry.plan_provisioning(
        probe=compared, opt_in=opts.model_copy(update={"max_ram_gb": 6})
    )
    assert limited.selected_model and limited.selected_model.runtime_ref == "gemma4:e2b"
    busy = registry.plan_provisioning(
        probe=probe.model_copy(update={"available_ram_gb": 1}), opt_in=opts
    )
    assert busy.selected_model is None and busy.node_role == "submit_and_verify_only"
    with pytest.raises(RuntimeError, match="no longer available"):
        resolve_and_pull_ollama_model(
            primary_ref="gemma4:e2b",
            installed_models=[],
            allow_pull=False,
            pull_runner=lambda _: pytest.fail("unexpected download"),
        )


def test_smaller_engine_can_be_offered_if_installation_exceeds_ram_limit() -> None:
    plan = select(replace(MAC, ram_limit=5), [LARGE], ollama=True)
    assert not plan.active and plan.upgrade and plan.upgrade.ref == "qwen2.5:1.5b"
