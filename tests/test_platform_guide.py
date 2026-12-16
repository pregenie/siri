"""Offline release contents, capability boundaries, qualification and independent corrections."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from scripts.workspace_bundle import export_guide_adapter
from siri import guide_cli
from siri.config import SiriSettings
from siri.identity.records import Denied, strict
from siri.inference.base import GenerationRequest
from siri.inference.mlx import MLXBackend
from siri.knowledge import GUIDE, PRIVATE, UNKNOWN, Library, intent, library
from siri.live.generation import local_stream
from siri.node.export_pwa import export_github_pages_pwa
from siri.provenance import sha256_file
from siri.specialization import competency as gate
from siri.specialization.leakage import load_prompts_from_jsonl, normalize_for_leakage
from siri.specialization.platform import BENCH, VALID_TOPICS, prepare
from siri.specialization.trainer import load_training_config, run_training


def test_release_contents_and_leakage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    guide_cli.check(Path("."))
    export_github_pages_pwa(tmp_path)
    for name in (
        "guide.js",
        "platform.json",
        "guide-rules.json",
        "efficiency.js",
        "engine-policy.json",
    ):
        assert sha256_file(tmp_path / "live" / name) == sha256_file(GUIDE.with_name(name))
        assert name in (tmp_path / "sw.js").read_text()
    report = prepare(tmp_path)
    assert report == prepare(tmp_path)
    assert report["train"] >= 2000 and report["valid"] == 240 and report["held_out"] >= 20
    assert set(report["validation_topics"]) == VALID_TOPICS

    def prompts(path: Path) -> set[str]:
        return {normalize_for_leakage(s) for _, s in load_prompts_from_jsonl(path)}

    train = prompts(tmp_path / "train.jsonl")
    valid = prompts(tmp_path / "valid.jsonl")
    assert not (train & valid or (train | valid) & prompts(BENCH))
    assert len(train) == report["train"] and len(valid) == report["valid"]
    cfg = load_training_config(Path("configs/training/platform_gemma1.yaml"))
    cfg.output_dir = tmp_path / "out"
    cfg.dataset_dir = tmp_path
    assert run_training(cfg).status == "planned"
    monkeypatch.setattr("siri.node.engines.mlx_inventory", lambda hw: [])
    with pytest.raises(RuntimeError, match="compatible local"):
        run_training(cfg, execute=True)
    marker = cfg.output_dir / gate.WEIGHTS
    marker.write_bytes(b"existing")
    before = (cfg.output_dir / "adapter_manifest.json").read_bytes()
    planned = run_training(cfg)
    assert Path(planned.output_dir) != cfg.output_dir
    assert json.loads(Path(planned.adapter_manifest_path).read_bytes())["status"] == "planned"
    with pytest.raises(RuntimeError, match="Keep the trained"):
        run_training(cfg, execute=True)
    assert before == (cfg.output_dir / "adapter_manifest.json").read_bytes()
    (tmp_path / "valid.jsonl").write_bytes((tmp_path / "train.jsonl").read_bytes())
    with pytest.raises(RuntimeError, match="overlap"):
        run_training(cfg)
    (tmp_path / "valid.jsonl").write_text('{"prompt":"different"}\n')
    with pytest.raises(RuntimeError, match="changed"):
        run_training(cfg)


@pytest.mark.parametrize(
    ("q", "view"),
    [
        ("What AI am I currently running?", "engine"),
        ("Can my computer support a better model?", "engine"),
        ("What can I do to improve my installation?", "engine"),
        ("How much processing capacity am I contributing?", "resources"),
        ("How much have I earned this month?", "statement"),
        ("What research is my computer participating in?", "jobs"),
        ("Is any of my information leaving my computer?", "privacy"),
    ],
)
def test_personal_intents_do_not_go_to_the_model(q: str, view: str) -> None:
    assert intent(q) == view
    stream = local_stream(
        MLXBackend(), SiriSettings(), "no weights", threading.Lock(), workspace_chat=True
    )
    assert stream and "".join(stream(q, [])) == PRIVATE


def test_unsupported_claim_and_copy_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[GenerationRequest] = []

    def fake(req: GenerationRequest) -> list[str]:
        calls.append(req)
        return ["Invented answer"]

    monkeypatch.setattr(MLXBackend, "stream_local", staticmethod(fake))
    meta: dict[str, Any] = {}
    stream = local_stream(
        MLXBackend(),
        SiriSettings(),
        "mock-local",
        threading.Lock(),
        workspace_chat=True,
        provenance=meta,
    )
    assert stream
    question = "What does Sifris stand for?"
    text = "".join(stream(question, []))
    assert text == library().by_id["identity"].answer and not meta["exact"]
    assert "Sovereign Intelligence for Real-World Inquiry and Solutions" in calls[0].user_prompt
    assert "".join(stream("What is the SIRI lunar colony schedule?", [])) == UNKNOWN
    assert len(calls) == 1
    assert "".join(stream("What is a triangle?", [])) == "Invented answer"
    assert calls[-1].user_prompt == "What is a triangle?"
    assert library().find("How do I use Apple Siri on iPhone?") is None
    assert library().find("What is SIFRIS?") == library().by_id["identity"]
    assert library().find("What is SIRI?") == library().by_id["identity"]
    assert intent("What is my Sifris balance?") == "statement"
    assert intent("What is my SIRI balance?") == "statement"


def test_qualification_requires_pinned_base_weights_and_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "candidate"
    folder.mkdir()
    ref = "mlx-community/stub"
    (folder / "adapter_config.json").write_text(
        json.dumps(
            {
                "model": ref,
                "adapter_path": "sensitive-training-directory",
                "fine_tune_type": "lora",
                "num_layers": 12,
                "lora_parameters": {"rank": 8, "dropout": 0.0, "scale": 20.0},
            }
        )
    )
    (folder / "adapter_manifest.json").write_text(
        json.dumps({"base_model_ref": ref, "status": "completed"})
    )
    header = b'{"x":{"data_offsets":[0,1]}}'
    (folder / gate.WEIGHTS).write_bytes(len(header).to_bytes(8, "little") + header + b"x")
    result = {
        "model": ref,
        "revision": "a" * 40,
        "scope": "local-guide-v1",
        "bench": "c" * 64,
        "guide": library().digest,
        "routing": sha256_file(GUIDE.with_name("guide-rules.json")),
        "cases": 24,
        "retrieved": 24,
        "baseline": {
            "recall": 12,
            "grounded": 22,
            "exact": 0,
            "validation_loss": 3.0,
            "answers": ["sensitive-response"],
        },
        "candidate": {"recall": 11, "grounded": 24, "exact": 24, "validation_loss": 1.0},
        "files": gate.stamp(folder),
    }
    cert = folder / "qualification.json"
    cert.write_text(json.dumps(result))
    with pytest.raises(ValueError, match="qualification"):
        gate.activate(folder, tmp_path)
    result["candidate"] = {"recall": 13, "grounded": 24, "exact": 24, "validation_loss": 1.0}
    cert.write_text(json.dumps(result))
    gate.activate(folder, tmp_path)
    active = gate.installed(ref, tmp_path)
    assert active and not gate.installed("other", tmp_path)
    assert gate.installed(ref, tmp_path, snapshot=Path("a" * 40)) == active
    assert not gate.installed(ref, tmp_path, snapshot=Path("b" * 40))
    gate.activate(folder)
    exports = export_guide_adapter(ref)
    assert len(exports) == 5
    for name, data in exports.items():
        assert b"sensitive" not in data
        path = tmp_path / "extracted" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    assert gate.installed(ref, tmp_path / "extracted" / gate.ROOT)
    with pytest.raises(ValueError, match="qualified"):
        export_guide_adapter("mlx-community/wrong")
    (active / gate.WEIGHTS).write_bytes(b"tampered")
    assert not gate.installed(ref, tmp_path)


def test_review_edit_two_pinned_signers_only(tmp_path: Path) -> None:
    author = tmp_path / "author.key"
    reviewer = tmp_path / "review.key"
    for path in (author, reviewer):
        guide_cli.review_key(path)
    gap = tmp_path / "gap.json"
    t = library().by_id["identity"]
    gap.write_text(
        json.dumps(
            dict(
                kind="siri.guide.proposal.v1",
                version=library().book.version,
                question=t.questions[0],
                proposal=t.answer + " You may leave at any time.",
                source=t.source,
                section=t.section,
            )
        )
    )
    proposed = tmp_path / "proposed.json"
    guide_cli.propose(gap, author, proposed, t.id, t.title, edit=True)
    a = strict(proposed.read_bytes())["public"]
    approval = tmp_path / "approval.json"
    reason = "Checked the stated right of voluntary exit against the charter."
    with pytest.raises(Denied):
        guide_cli.approve(proposed, author, a, approval, reason)
    guide_cli.approve(proposed, reviewer, a, approval, reason)
    data = strict(approval.read_bytes())
    b = data["public"]
    out = tmp_path / "next.json"
    guide_cli.stage_release(approval, a, b, out)
    new = Library(out.read_bytes())
    assert new.digest != library().digest and new.by_id["identity"].answer.endswith("any time.")
    with pytest.raises(Denied):
        guide_cli.reviewed(data, a, b, Path.cwd(), new)
    with pytest.raises(Denied):
        guide_cli.reviewed(data, b, a, Path.cwd(), library())
    data["body"]["reason"] = "Changed"
    with pytest.raises(Denied):
        guide_cli.reviewed(data, a, b, Path.cwd(), library())


def test_question_routing_in_ordinary_language() -> None:
    for prompt, expected in [
        ("What does this platform do?", "identity"),
        ("Can I earn credits by helping others?", "production"),
        ("Do I earn credits for teaching someone?", "knowledge"),
        ("Can I get paid for helping someone improve their health?", "health"),
        ("What is a SIRI credit based on?", "credit"),
        ("Do I have to share my computer?", "control"),
        ("What is the point of SIRI?", "identity"),
        ("Why would I join SIRI?", "welcome"),
    ]:
        assert not intent(prompt)
        assert library().find(prompt) == library().by_id[expected]
    assert intent("What model are you running?") == "engine"
    assert intent("Which AI model is installed on this Mac?") == "engine"
    assert intent("How many credits did I earn this month?") == "statement"
    assert intent("How can I tell if anything has been shared?") == "privacy"
    stream = local_stream(
        MLXBackend(), SiriSettings(), "none", threading.Lock(), workspace_chat=True
    )
    assert stream
    assert "Choose Correct" in "".join(stream("How do I give feedback?", []))
    assert "knowledge prepare" in "".join(stream("How can I train SIRI about the platform?", []))


def test_text_revision_requires_original_guide_and_fresh_validation(tmp_path: Path) -> None:
    data = json.loads(GUIDE.read_bytes())
    data["version"] = "1.0.0"
    old = tmp_path / "older.json"
    passage = next(t for t in data["topics"] if t["id"] == "selection")
    passage["answer"] += " Old wording."
    old.write_text(json.dumps(data))
    assert gate.changed_passages(old, sha256_file(old), library()) == ["selection"]
    with pytest.raises(ValueError, match="exact earlier"):
        gate.changed_passages(old, "a" * 64, library())
    passage["questions"][0] += " Previously?"
    old.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="fresh dataset"):
        gate.changed_passages(old, sha256_file(old), library())
    prepare(tmp_path)
    with pytest.raises(ValueError, match="fresh output directory"):
        prepare(tmp_path, guide=old)
