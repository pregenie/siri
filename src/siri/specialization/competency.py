"""Local-only qualification of platform adapters, with a separate ordinary chat path."""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from siri.inference.base import GenerationRequest
from siri.inference.mlx import MLXBackend
from siri.knowledge import GUIDE, Library, intent, library
from siri.node.engines import Engine, capacity, compatible_adapter, mlx_inventory
from siri.provenance import sha256_file, utc_now
from siri.specialization.platform import BENCH, DATA, GROUNDED, SYSTEM, grounded_question

ROOT = Path("artifacts/platform")
WEIGHTS = "adapters.safetensors"
FILES = (WEIGHTS, "adapter_config.json", "adapter_manifest.json")


def key(ref: str) -> str:
    return hashlib.sha256(ref.encode()).hexdigest()


def stamp(folder: Path) -> dict[str, str]:
    return {name: sha256_file(folder / name) for name in FILES}


def usable(report: dict[str, Any]) -> bool:
    """Local smoke gate only. Never authorizes a network release."""
    n = report["cases"]
    return bool(
        n >= 20
        and report.get("revised_exact", 0) == len(report.get("revised_topics", []))
        and report["retrieved"] == n
        and report["candidate"]["recall"] >= report["baseline"]["recall"]
        and report["candidate"]["grounded"] >= report["baseline"]["grounded"]
        and report["candidate"]["grounded"] >= math.ceil(n * 0.90)
        and report["candidate"]["exact"] >= math.ceil(n * 0.80)
        and report["candidate"]["validation_loss"] < report["baseline"]["validation_loss"]
    )


def installed(ref: str, root: Path = ROOT, *, snapshot: Path | None = None) -> Path | None:
    """Trust only the local operator's activation pin, never arbitrary downloaded files."""
    try:
        parent = root / "local" / key(ref)
        pin = (parent / "active").read_text().strip()
        if not re.fullmatch("[0-9a-f]{64}", pin):
            return None
        folder = parent / pin
        cert = folder / "qualification.json"
        if sha256_file(cert) != pin:
            return None
        report = json.loads(cert.read_bytes())
        if (
            report["model"] != ref
            or not re.fullmatch("[0-9a-f]{40}", report["revision"])
            or (snapshot is not None and snapshot.name != report["revision"])
            or report["guide"] != library().digest
            or report["routing"] != sha256_file(GUIDE.with_name("guide-rules.json"))
            or not usable(report)
            or report["files"] != stamp(folder)
        ):
            return None
        return compatible_adapter(ref, folder)
    except (OSError, TypeError, KeyError, ValueError, OverflowError):
        return None


def activate(folder: Path, root: Path = ROOT) -> None:
    report = json.loads((folder / "qualification.json").read_bytes())
    ref = report["model"]
    if (
        not usable(report)
        or not re.fullmatch("[0-9a-f]{40}", report["revision"])
        or report["guide"] != library().digest
        or report["routing"] != sha256_file(GUIDE.with_name("guide-rules.json"))
        or report["files"] != stamp(folder)
        or not compatible_adapter(ref, folder)
    ):
        raise ValueError("Adapter does not pass local qualification")
    parent = root / "local" / key(ref)
    parent.mkdir(parents=True, exist_ok=True)
    pin = sha256_file(folder / "qualification.json")
    target = parent / pin
    if not target.exists():
        target.mkdir()
        for name in (*FILES, "qualification.json"):
            shutil.copyfile(folder / name, target / name)
    if stamp(target) != report["files"] or sha256_file(target / "qualification.json") != pin:
        raise ValueError("Local copy failed integrity check")
    with tempfile.NamedTemporaryFile(dir=parent, delete=False) as f:
        f.write(pin.encode())
    Path(f.name).replace(parent / "active")


def validation_loss(backend: MLXBackend, engine: Engine, valid: Path) -> float:
    """Teacher-forced completion loss, one distinct plain and grounded case per topic."""
    import mlx.core as mx
    import mlx.nn as nn

    model, tok = backend._load(str(engine.path), backend.adapter_path)
    seen: set[tuple[str, str]] = set()
    total = 0.0
    count = 0
    for line in valid.read_text(encoding="utf-8").splitlines():
        messages = json.loads(line)["messages"]
        group = messages[0]["content"], messages[-1]["content"]
        if group in seen:
            continue
        seen.add(group)
        prefix = tok.apply_chat_template(messages[:-1], tokenize=True, add_generation_prompt=True)
        seq = tok.apply_chat_template(messages, tokenize=True, add_generation_prompt=False)
        if seq[: len(prefix)] != prefix:
            raise ValueError("Inconsistent chat template")
        x = mx.array([seq])
        start = len(prefix) - 1
        logits = model(x[:, :-1])[:, start:, :].astype(mx.float32)
        loss: Any = nn.losses.cross_entropy(logits, x[:, start + 1 :], reduction="sum").item()
        total += float(loss)
        count += len(seq) - len(prefix)
    if not count or not math.isfinite(total):
        raise ValueError("Invalid validation loss")
    return round(total / count, 5)


def assess(
    engine: Engine, folder: Path | None, cases: list[dict[str, Any]], loss: float
) -> dict[str, Any]:
    backend = MLXBackend(adapter_path=str(folder) if folder else None)
    rows = []
    for case in cases:
        question = case["prompt"]
        topic = library().find(question)
        if not topic or topic.id != case["topic"] or intent(question):
            raise ValueError(f"Retrieval failed for {case['id']}")

        def run(system: str, prompt: str) -> str:
            req = GenerationRequest(
                model_ref=str(engine.path),
                system_prompt=system,
                user_prompt=prompt,
                max_tokens=128,
                json_mode=False,
            )
            return "".join(backend.stream_local(req)).strip()

        raw = run(SYSTEM, question)
        grounded = run(GROUNDED, grounded_question(question, topic.answer))

        def hits(answer: str, patterns: list[str] = case["criteria"]) -> bool:
            return all(re.search(p, answer, re.I) for p in patterns)

        rows.append(
            dict(
                id=case["id"],
                raw=raw,
                with_guide=grounded,
                recall=hits(raw),
                grounded=hits(grounded),
                exact=grounded == topic.answer,
            )
        )
    backend.close()
    return dict(
        validation_loss=loss,
        answers=rows,
        **{k: sum(r[k] for r in rows) for k in ("recall", "grounded", "exact")},
    )


def changed_passages(previous: Path, expected: str, current: Library) -> list[str]:
    """Permit fresh evaluation after text-only corrections outside validation topics."""
    from siri.specialization.platform import VALID_TOPICS

    old = Library(previous.read_bytes())
    if (
        old.digest != expected
        or old.by_id.keys() != current.by_id.keys()
        or tuple(map(int, old.book.version.split(".")))
        >= tuple(map(int, current.book.version.split(".")))
    ):
        raise ValueError("Expected the exact earlier training guide")
    changes = []
    for key, entry in current.by_id.items():
        before = old.by_id[key]
        if before != entry:
            if key in VALID_TOPICS or before.model_copy(update={"answer": entry.answer}) != entry:
                raise ValueError("Changed validation or routing requires a fresh dataset")
            changes.append(key)
    return changes


def qualify(
    source: Path, output: Path, *, dataset: Path = DATA, previous_guide: Path | None = None
) -> dict[str, Any]:
    """Evaluate a fresh local run. Report raw outputs separately from source fallback."""
    manifest = json.loads((source / "adapter_manifest.json").read_bytes())
    ref = manifest["base_model_ref"]
    meta = manifest["platform"]
    valid = dataset / "valid.jsonl"
    changed = changed_passages(previous_guide, meta["guide"], library()) if previous_guide else []
    if (
        manifest["attribute"] != "platform"
        or not compatible_adapter(ref, source)
        or (meta["guide"] != library().digest and not changed)
        or meta["bench"] != sha256_file(BENCH)
        or meta["valid_sha256"] != sha256_file(valid)
        or meta["train_sha256"] != sha256_file(dataset / "train.jsonl")
    ):
        raise ValueError("Incompatible platform inputs")
    hw = capacity()
    engine = next((e for e in mlx_inventory(hw) if e.ref == ref and not e.reason(hw)), None)
    if not engine or not engine.path or not re.fullmatch("[0-9a-f]{40}", engine.path.name):
        raise ValueError("Matching revision of the offline model unavailable")
    output.mkdir(parents=True, exist_ok=False)
    for name in FILES[1:]:
        shutil.copyfile(source / name, output / name)

    def measure(adapter: Path | None) -> float:
        backend = MLXBackend(adapter_path=str(adapter) if adapter else None)
        try:
            return validation_loss(backend, engine, valid)
        finally:
            backend.close()

    base_loss = measure(engine.adapter)
    losses = {}
    for path in [*sorted(source.glob("[0-9]*_adapters.safetensors")), source / WEIGHTS]:
        shutil.copyfile(path, output / WEIGHTS)
        losses[path.name] = measure(output)
        print(ref, path.name, losses[path.name], flush=True)
    winner = min(losses, key=lambda name: losses[name])
    shutil.copyfile(source / winner, output / WEIGHTS)
    cases = [json.loads(row) for row in BENCH.read_text(encoding="utf-8").splitlines()]
    baseline = assess(engine, engine.adapter, cases, base_loss)
    candidate = assess(engine, output, cases, losses[winner])
    revisions = [
        {"id": k, "topic": k, "prompt": library().by_id[k].questions[0], "criteria": []}
        for k in changed
    ]
    checked = assess(engine, output, revisions, losses[winner]) if revisions else None
    report: dict[str, Any] = dict(
        training_guide=meta["guide"],
        revised_topics=changed,
        revised_exact=checked["exact"] if checked else 0,
        scope="local-guide-v1",
        timestamp=utc_now().isoformat(),
        model=ref,
        revision=engine.path.name,
        baseline_adapter=stamp(engine.adapter) if engine.adapter else None,
        guide=library().digest,
        routing=sha256_file(GUIDE.with_name("guide-rules.json")),
        bench=sha256_file(BENCH),
        cases=len(cases),
        retrieved=len(cases),
        baseline=baseline,
        candidate=candidate,
        checkpoint=winner,
        validation=losses,
        files=stamp(output),
    )
    report["passed"] = usable(report)
    (output / "qualification.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return report
