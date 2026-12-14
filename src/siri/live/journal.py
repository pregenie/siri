"""Single-owner SQLite journal. The append and all derived effects commit atomically."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from sqlalchemy.engine import make_url

from siri.live.analysis import Record, describe, fresh, timestamp
from siri.live.media import MAX_SOURCES, MEDIA_FRESH_SECONDS, Comparisons, Features
from siri.live.schema import LiveInput, MediaEvidence, Note, Question, Receipt, Sensor
from siri.observations.streams import canonical_digest
from siri.provenance import utc_now

PAGE = 64
MAX_SENSORS = 24

_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
  cursor INTEGER PRIMARY KEY AUTOINCREMENT,
  room TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL,
  session TEXT NOT NULL, seq INTEGER NOT NULL, digest TEXT NOT NULL,
  body TEXT NOT NULL,
  UNIQUE(room,kind,source,session,seq)
);
CREATE INDEX IF NOT EXISTS timeline ON records(room,cursor);
CREATE INDEX IF NOT EXISTS by_kind ON records(room,kind,cursor);
CREATE INDEX IF NOT EXISTS conversation ON records(room,cursor)
  WHERE kind IN ('question','answer','text') OR json_extract(body,'$.view.follow_up') IS NOT NULL;
CREATE TABLE IF NOT EXISTS heads (
  room TEXT NOT NULL, source TEXT NOT NULL, cursor INTEGER NOT NULL,
  PRIMARY KEY (room,source)
);
CREATE TABLE IF NOT EXISTS media_heads (
  room TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL, cursor INTEGER NOT NULL,
  PRIMARY KEY (room,kind,source)
);
CREATE INDEX IF NOT EXISTS transcripts ON records(room,cursor)
  WHERE kind='audio' AND json_extract(body,'$.view.transcript') IS NOT NULL;
CREATE TABLE IF NOT EXISTS quarantine (
  room TEXT NOT NULL, original INTEGER NOT NULL, reason TEXT NOT NULL,
  digest TEXT NOT NULL, received_at TEXT NOT NULL, payload TEXT NOT NULL,
  PRIMARY KEY(room,original,digest)
);
"""


def _record(row: tuple[int, str]) -> Record:
    return {"cursor": row[0], **json.loads(row[1])}


def local_path(database_url: str) -> Path | None:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        raise ValueError("Live context requires local SQLite.")
    if not url.database or url.database == ":memory:":
        return None
    return Path(url.database + ".live.db")


class Journal:
    def __init__(self, path: Path | None) -> None:
        self.lock = threading.RLock()
        self.comparisons = Comparisons()
        if path is not None:
            path.touch(mode=0o600, exist_ok=True)
        self.db = sqlite3.connect(path or ":memory:", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA)

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def since(self, room: str, after: int) -> list[Record]:
        with self.lock:
            return [
                _record(row)
                for row in self.db.execute(
                    "SELECT cursor,body FROM records WHERE room=? AND cursor>? "
                    "ORDER BY cursor LIMIT ?",
                    (room, after, PAGE),
                )
            ]

    def _recent(self, room: str, limit: int) -> list[Record]:
        return [
            _record(row)
            for row in self.db.execute(
                "SELECT cursor,body FROM records WHERE room=? ORDER BY cursor DESC LIMIT ?",
                (room, limit),
            )
        ]

    def _sensors(self, room: str, now: datetime) -> list[Record]:
        sensors = [
            _record(row)
            for row in self.db.execute(
                "SELECT r.cursor,r.body FROM heads h JOIN records r ON h.cursor=r.cursor "
                "WHERE h.room=? ORDER BY h.source",
                (room,),
            )
        ]
        for r in sensors:
            r["fresh"] = fresh(r, now)
        return sensors

    def _media(self, room: str, now: datetime) -> list[Record]:
        result = []
        for row in self.db.execute(
            "SELECT r.cursor,r.body FROM media_heads h JOIN records r ON h.cursor=r.cursor "
            "WHERE h.room=? ORDER BY h.kind,h.source",
            (room,),
        ):
            record = _record(row)
            record["fresh"] = (now - timestamp(record)).total_seconds() <= MEDIA_FRESH_SECONDS
            result.append(record)
        return result

    def _transcripts(self, room: str) -> list[Record]:
        return [
            _record(row)
            for row in self.db.execute(
                "SELECT cursor,body FROM records WHERE room=? AND kind='audio' "
                "AND json_extract(body,'$.view.transcript') IS NOT NULL "
                "ORDER BY cursor DESC LIMIT 3",
                (room,),
            )
        ]

    def snapshot(self, room: str) -> Record:
        with self.lock:
            recent = self._recent(room, 50)
            conversation = [
                _record(row)
                for row in self.db.execute(
                    "SELECT cursor,body FROM records WHERE room=? AND "
                    "(kind IN ('question','answer','text') OR "
                    "json_extract(body,'$.view.follow_up') IS NOT NULL) "
                    "ORDER BY cursor DESC LIMIT 32",
                    (room,),
                )
            ]
            now = utc_now()
            return {
                "cursor": recent[0]["cursor"] if recent else 0,
                "as_of": now.isoformat(),
                "sensors": self._sensors(room, now),
                "media": self._media(room, now),
                "transcripts": self._transcripts(room)[::-1],
                "timeline": recent[::-1],
                "conversation": conversation[::-1],
            }

    def _context(self, room: str, now: datetime) -> list[Record]:
        """Keep conversational context even when sensor traffic dominates the timeline."""
        evidence = self._sensors(room, now)
        current = self._media(room, now)
        evidence.extend(current)
        seen = {r["cursor"] for r in current}
        for r in self._transcripts(room):
            if r["cursor"] not in seen:
                r["fresh"] = False
                evidence.append(r)
        # Generated prose is never evidence. In particular, a prior answer can contain
        # a superseded measurement even when the question is repeated verbatim.
        for kind, limit in (("text", 4), ("event", 3), ("question", 3)):
            evidence.extend(
                _record(row)
                for row in self.db.execute(
                    "SELECT cursor,body FROM records WHERE room=? AND kind=? "
                    "ORDER BY cursor DESC LIMIT ?",
                    (room, kind, limit),
                )
            )
        return sorted(evidence, key=lambda r: r["cursor"])

    def _append(self, room: str, data: Record, now: datetime, view: Record) -> int:
        body = {"received_at": now.isoformat(), "input": data, "view": view}
        result = self.db.execute(
            "INSERT INTO records(room,kind,source,session,seq,digest,body) VALUES(?,?,?,?,?,?,?)",
            (
                room,
                data["kind"],
                data["source"],
                data["session"],
                data["sequence"],
                canonical_digest(data),
                json.dumps(body, allow_nan=False),
            ),
        )
        assert result.lastrowid is not None
        return result.lastrowid

    def accept(
        self, room: str, incoming: LiveInput | Question | Features
    ) -> tuple[Receipt, list[Record]]:
        features = incoming if isinstance(incoming, Features) else None
        item = incoming.evidence if isinstance(incoming, Features) else incoming
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            now = utc_now()
            data = item.model_dump(mode="json")
            digest = canonical_digest(data)
            key = (room, item.kind, item.source, item.session)
            found = self.db.execute(
                "SELECT cursor,digest FROM records WHERE room=? AND kind=? AND source=? "
                "AND session=? AND seq=?",
                (*key, item.sequence),
            ).fetchone()

            def quarantine(cursor: int, *, late: bool = False) -> Receipt:
                receipt = Receipt(
                    status="quarantined_late" if late else "quarantined_conflict", cursor=cursor
                )
                self.db.execute(
                    "INSERT OR IGNORE INTO quarantine VALUES(?,?,?,?,?,?)",
                    (room, cursor, receipt.status, digest, now.isoformat(), json.dumps(data)),
                )
                return receipt

            if found:
                if found[1] == digest:
                    return Receipt(status="duplicate_idempotent", cursor=found[0]), []
                return quarantine(found[0]), []
            if not isinstance(item, Question) and item.at and item.at > now:
                raise ValueError("Event time is in the future.")
            latest = self.db.execute(
                "SELECT cursor,seq FROM records WHERE room=? AND kind=? AND source=? "
                "AND session=? ORDER BY seq DESC LIMIT 1",
                key,
            ).fetchone()
            if latest and latest[1] >= item.sequence:
                return quarantine(latest[0], late=True), []

            evidence: list[Record] = []
            view: Record = {}
            if isinstance(item, MediaEvidence):
                if features is None:
                    raise ValueError("Missing media features.")
                row = self.db.execute(
                    "SELECT r.cursor,r.body FROM media_heads h JOIN records r ON r.cursor=h.cursor "
                    "WHERE h.room=? AND h.kind=? AND h.source=?",
                    key[:3],
                ).fetchone()
                previous = _record(row) if row else None
                if previous:
                    if (latest and previous["input"]["session"] != item.session) or (
                        item.at or now
                    ) <= timestamp(previous):
                        return quarantine(previous["cursor"], late=True), []
                elif len(self._media(room, now)) >= MAX_SOURCES:
                    raise ValueError("Media source limit reached for this room.")
                view = self.comparisons.describe(features, now, previous)
                if "forecast" in view:
                    view["issued_at"] = utc_now().isoformat()
            elif isinstance(item, Sensor):
                row = self.db.execute(
                    "SELECT r.cursor,r.body FROM heads h JOIN records r ON r.cursor=h.cursor "
                    "WHERE h.room=? AND h.source=?",
                    (room, item.source),
                ).fetchone()
                previous = _record(row) if row else None
                if previous:
                    last = previous["input"]
                    if (latest and last["session"] != item.session) or (
                        item.at or now
                    ) <= timestamp(previous):
                        return quarantine(previous["cursor"], late=True), []
                    if last["unit"] != item.unit:
                        raise ValueError("Changing units requires a separate source.")
                elif (
                    self.db.execute("SELECT count(*) FROM heads WHERE room=?", (room,)).fetchone()[
                        0
                    ]
                    >= MAX_SENSORS
                ):
                    raise ValueError("Sensor limit reached for this room.")
                view = describe(item, now, previous, self._recent(room, 32))
                if view["usable"]:
                    view["issued_at"] = utc_now().isoformat()
            elif isinstance(item, Note) and item.reply_to:
                target = self.db.execute(
                    "SELECT body FROM records WHERE room=? AND cursor=? "
                    "AND kind IN ('sensor','audio','video')",
                    (room, item.reply_to),
                ).fetchone()
                if not target or not json.loads(target[0])["view"].get("follow_up"):
                    raise ValueError("Unknown follow-up question in this room.")
                view = {
                    "summary": "Operator response recorded. Cause remains unverified.",
                    "about_source": json.loads(target[0])["input"]["source"],
                }
            elif isinstance(item, Question):
                evidence = [] if item.source == "workspace-chat" else self._context(room, now)
                view = {"evidence": [r["cursor"] for r in evidence]}
            cursor = self._append(room, data, now, view)
            if features is not None:
                self.db.execute(
                    "INSERT OR REPLACE INTO media_heads VALUES(?,?,?,?)", (*key[:3], cursor)
                )
                self.comparisons.remember(previous, cursor, features)
            if isinstance(item, Sensor):
                self.db.execute(
                    "INSERT OR REPLACE INTO heads VALUES(?,?,?)", (room, item.source, cursor)
                )
            return Receipt(status="accepted", cursor=cursor), evidence

    def finish(
        self,
        room: str,
        question: Question,
        cursor: int,
        text: str | None,
        model: str,
        simulated: bool,
    ) -> int:
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT body FROM records WHERE room=? AND kind='question' AND cursor=?",
                (room, cursor),
            ).fetchone()
            if not row:
                raise ValueError("Missing question.")
            frozen = json.loads(row[0])
            if frozen["input"] != question.model_dump(mode="json"):
                raise ValueError("Question identity mismatch.")
            data = {
                **question.model_dump(exclude={"text"}),
                "kind": "answer",
                "question": cursor,
                "text": text,
            }
            return self._append(
                room,
                data,
                utc_now(),
                {
                    "status": "complete" if text else "interrupted",
                    "as_of": frozen["received_at"],
                    "evidence": frozen["view"]["evidence"],
                    "model": model,
                    "simulated": simulated,
                },
            )
