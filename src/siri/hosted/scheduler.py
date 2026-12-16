"""Resumable review and safety checks. No unpublished feedback enters a training job."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
from pathlib import Path

from .library import active
from .store import Store, now, post


def audit(store: Store) -> None:
    at = now()
    with store.db() as db:
        db.execute("DELETE FROM challenges WHERE expiry<=?", (at,))
        db.execute("DELETE FROM interests WHERE expires<=?", (at,))
        db.execute("DELETE FROM orders WHERE state='quoted' AND created<?", (at - 180,))
        db.execute(
            "DELETE FROM proposals WHERE state!='released' AND created<?",
            (at - store.cfg.feedback_days * 86400,),
        )
        db.execute("UPDATE proposals SET state='review' WHERE state='pending'")
        for row in db.execute(
            "SELECT * FROM orders WHERE state='running' AND updated<?", (at - 900,)
        ).fetchall():
            post(
                db, row["owner"], row["price"], "Interrupted order refunded", "refund:" + row["id"]
            )
            db.execute(
                "UPDATE orders SET state='interrupted',updated=? WHERE id=?", (at, row["id"])
            )
        for m in store.cfg.models:
            resume = db.execute(
                "SELECT reason FROM flags WHERE model=? AND held=0", (m.name,)
            ).fetchone()
            since = max(at - 3600, int(resume[0]) + 1 if resume else 0)
            rows = db.execute(
                """SELECT state FROM orders WHERE model=? AND
                     state IN ('failed','paid','interrupted') AND updated>=?
                     ORDER BY updated DESC,rowid DESC LIMIT 5""",
                (m.name, since),
            ).fetchall()
            if len(rows) == 5 and all(r[0] != "paid" for r in rows):
                db.execute(
                    "INSERT OR REPLACE INTO flags VALUES(?,1,?)",
                    (m.name, "Five consecutive unsuccessful requests"),
                )
        db.execute("INSERT OR IGNORE INTO jobs VALUES('priorities',0,0,'')")
        if db.execute("SELECT due FROM jobs WHERE name='priorities'").fetchone()[0] <= at:
            groups = [
                dict(r)
                for r in db.execute(
                    """SELECT model,task,count(*) failures
                 FROM orders WHERE state IN ('failed','interrupted') AND updated>=?
                 GROUP BY model,task ORDER BY failures DESC""",
                    (at - 86400,),
                )
            ]
            db.execute(
                "UPDATE jobs SET due=?,note=? WHERE name='priorities'",
                (at + 86400, json.dumps(groups)),
            )


async def run(store: Store, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.to_thread(audit, store)
        except sqlite3.Error:
            logging.exception("Review pass failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), 60)


def training_examples(store: Store, output: Path) -> int:
    examples = []
    for item, h in active(store).values():
        for i, lesson in enumerate(item.lessons):
            examples.append(
                {
                    "id": f"{h}-{i}",
                    "attribute": "truth",
                    "prompt": lesson.match,
                    "answer": ("Refuted: " if lesson.refuted else "") + lesson.finding,
                    "epistemic_status": "verified_fact",
                    "confidence": 0.99,
                    "reasoning": lesson.source,
                }
            )
    with output.open("x") as f:
        for example in examples:
            f.write(json.dumps(example) + "\n")
    return len(examples)
