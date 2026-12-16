"""Explicitly authorized background experiments. All outputs remain candidates."""

from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import Field

from siri.config import get_settings
from siri.inference.factory import create_backend
from siri.self_improve.loop import SelfImprovementEngine
from siri.specialization.protocols import load_protocol
from siri.specialization.trainer import load_training_config, run_training
from siri.storage.repository import SiriRepository

from .library import active
from .scheduler import training_examples
from .store import Store, Strict, check, digest, now, uid


class Plan(Strict):
    parent: str
    model: str
    protocol: str
    minimum_examples: int = Field(default=12, ge=2)
    interval_hours: int = Field(default=24, ge=1, le=720)
    until: int
    # Optional fixed, previously reviewed training config. Pin its hash as well as its path.
    recipe: str = ""
    recipe_sha256: str = ""


def evaluate(store: Store, plan: Plan, seed: Path) -> str:
    settings = get_settings()
    repo = SiriRepository(settings.resolved_database_url())
    parent = repo.get_model(plan.parent)
    check(parent and parent.base_model == plan.model, "Check the registered parent")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    engine = SelfImprovementEngine(
        repository=repo,
        benchmarks_dir=settings.benchmarks_dir,
        artifacts_dir=settings.artifacts_dir,
    )
    backend = create_backend("mlx", settings=settings)
    try:
        result = engine.run_cycle(
            parent_model_id=plan.parent,
            eval_backend=backend,
            eval_model_ref=plan.model,
            researcher_backend=backend,
            researcher_model_ref=plan.model,
            base_protocol=load_protocol(Path(plan.protocol)),
            suite="truth_v1",
            strategy="hybrid",
            seed_training_path=seed,
            auto_evolve_on_verified_proof=False,
        )
    finally:
        backend.close()
    if (
        plan.recipe
        and result.dataset_dir
        and result.promotion_status == "queued_for_human_approval"
    ):
        path = Path(plan.recipe)
        check(
            now() < plan.until and digest(path.read_bytes()) == plan.recipe_sha256,
            "Training permission expired or recipe changed",
        )
        recipe = load_training_config(path)
        check(
            recipe.base_model_ref == plan.model and recipe.base_model_id == plan.parent,
            "Training recipe targets another model",
        )
        # Existing leakage, feasibility, capacity and fresh-output requirements still apply.
        recipe.dataset_dir = Path(result.dataset_dir)
        run_training(recipe, execute=True)
    return result.cycle_id + " " + result.promotion_status


def run_once(store: Store, plan: Plan) -> str:
    check(not store.cfg.trial and now() < plan.until, "Training permission unavailable")
    versions = sorted(h for _, h in active(store).values())
    identity = digest(json.dumps([versions, plan.model_dump()]).encode())
    task = "experiment:" + plan.parent
    lease = now() + 86400
    with store.db() as db:
        db.execute("INSERT OR IGNORE INTO jobs VALUES(?,0,0,'')", (task,))
        busy = db.execute("SELECT 1 FROM orders WHERE state='running' LIMIT 1").fetchone()
        if (
            busy
            or not db.execute(
                """UPDATE jobs SET lease=? WHERE name=? AND lease=0
               AND due<=? AND note NOT LIKE ?""",
                (lease, task, now(), identity + "%"),
            ).rowcount
        ):
            return "Waiting for new evidence, capacity or the next scheduled run"
    note = "Experiment interrupted. Review before retrying."
    try:
        folder = store.cfg.root / "experiments" / uid()
        folder.mkdir(parents=True)
        seed = folder / "approved.jsonl"
        if training_examples(store, seed) < plan.minimum_examples:
            note = "Waiting for sufficient released examples"
            return note
        check(
            versions == sorted(h for _, h in active(store).values()),
            "Release changed during preparation",
        )
        note = identity + " " + evaluate(store, plan, seed)
        return note
    finally:
        with store.db() as db:
            db.execute(
                "UPDATE jobs SET due=?,lease=0,note=? WHERE name=? AND lease=?",
                (now() + plan.interval_hours * 3600, note, task, lease),
            )
