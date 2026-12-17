"""Durable accounts, integer service units and one-use, price-bound orders."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from siri.node.efficiency import Task
from siri.node.network import secure_origin

Data = dict[str, Any]
HEX = r"^[0-9a-f]{64}$"
PREVIEW_DAILY = 20
PREVIEW_SHARED = 500
PREVIEW_ACCOUNTS = 500
PREVIEW_ENGINE = "http://127.0.0.1:18771"


def check(condition: object, reason: str, status: int = 400) -> None:
    if not condition:
        raise HTTPException(status, reason)


def now() -> int:
    return int(time.time())


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def uid() -> str:
    return secrets.token_hex(32)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Model(Strict):
    name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,62}$")
    label: str = Field(min_length=1, max_length=100)
    kind: Literal["hosted", "commercial", "community", "personal", "experimental"]
    engine: Literal["installed", "ollama", "compatible"]
    model: str = Field(min_length=1, max_length=256)
    revision: str = Field(min_length=1, max_length=256)
    license: str = Field(min_length=1)
    origin: str = ""
    key_env: str = ""
    owner: str = ""
    price: int = Field(ge=0, le=1_000_000)
    scores: dict[Task, int] = Field(default_factory=dict)
    output_tokens: int = Field(default=512, ge=16, le=8192)
    # A promoted, signed deployment can select a compatible, preloaded adapter.
    track: str = ""
    base: str = ""

    @model_validator(mode="after")
    def validate_endpoint(self) -> Model:
        import re

        if self.name.lower() in {"auto", "evidence"} or any(
            not 0 <= s <= 100 for s in self.scores.values()
        ):
            raise ValueError("Reserved name or invalid evaluation score")
        if self.key_env and not re.fullmatch("SIRI_PROVIDER_[A-Z0-9_]+", self.key_env):
            raise ValueError("Use a dedicated provider secret")
        if self.engine == "installed":
            if self.origin or self.kind != "hosted" or self.model == "auto":
                raise ValueError("Pin an operator-installed model")
        elif not secure_origin(self.origin) or self.origin.endswith("/"):
            raise ValueError("Use a fixed HTTPS origin or operator loopback address")
        if self.kind in {"community", "personal"} and not re.fullmatch(HEX, self.owner):
            raise ValueError("A contributing owner must be named")
        if self.track and not self.base:
            raise ValueError("Pin the base revision for managed deployments")
        return self


class Settings(Strict):
    origin: str
    directory: str
    models: list[Model]
    trial: bool = False
    preview: bool = False
    treasury: str = ""
    members: dict[str, str] = Field(default_factory=dict)
    units_per_credit: int = Field(default=0, ge=0, le=1_000_000)
    checkout_cents: int = Field(default=0, ge=0, le=100_000)
    research: bool = False
    files: bool = False
    reviewers: dict[str, str] = Field(default_factory=dict)
    max_parallel: int = Field(default=2, ge=1, le=64)
    experimenters: list[str] = Field(default_factory=list)
    feedback_days: int = Field(default=30, ge=1, le=365)

    @model_validator(mode="after")
    def validate_service(self) -> Settings:
        if not secure_origin(self.origin) or self.origin.endswith("/") or not self.directory:
            raise ValueError("Set the exact public origin and private state directory")
        if len({m.name for m in self.models}) != len(self.models):
            raise ValueError("Duplicate model ID")
        if self.preview:
            if (
                self.trial
                or self.checkout_cents
                or self.treasury
                or self.units_per_credit
                or self.members
                or self.reviewers
                or self.experimenters
                or self.research
                or self.files
                or self.max_parallel != 1
                or len(self.models) != 1
            ):
                raise ValueError("Preview only permits single-model free chat")
            model = self.models[0]
            if (
                model.kind != "hosted"
                or model.engine != "compatible"
                or model.price
                or model.key_env
                or model.track
                or model.owner
                or model.origin != PREVIEW_ENGINE
                or model.output_tokens > 256
            ):
                raise ValueError("Preview requires a free, private loopback model")
        if self.trial and any(m.key_env for m in self.models):
            raise ValueError("Trial cannot use provider credentials")
        if self.trial and (
            urlsplit(self.origin).hostname not in {"127.0.0.1", "::1"}
            or self.checkout_cents
            or self.treasury
            or self.research
            or any(
                m.origin and urlsplit(m.origin).hostname not in {"127.0.0.1", "::1"}
                for m in self.models
            )
        ):
            raise ValueError("Trial is loopback only, without live money or external providers")
        return self

    @property
    def root(self) -> Path:
        return Path(self.directory).resolve()


SCHEMA = """
CREATE TABLE IF NOT EXISTS site(id INTEGER PRIMARY KEY,origin TEXT,trial INTEGER);
CREATE TABLE IF NOT EXISTS accounts(
 owner TEXT PRIMARY KEY, name TEXT UNIQUE, box TEXT, balance INTEGER DEFAULT 0,
 cap INTEGER DEFAULT 0, version INTEGER DEFAULT 0, archive TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS challenges(nonce TEXT PRIMARY KEY, name TEXT, expiry INTEGER);
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,owner TEXT,expiry INTEGER);
CREATE TABLE IF NOT EXISTS interests(
 owner TEXT PRIMARY KEY, kind TEXT, created INTEGER, expires INTEGER);
CREATE TABLE IF NOT EXISTS offers(owner TEXT,model TEXT,until INTEGER,PRIMARY KEY(owner,model));
CREATE TABLE IF NOT EXISTS orders(
 id TEXT PRIMARY KEY, owner TEXT, model TEXT, price INTEGER, task TEXT, stamp TEXT,
 state TEXT, created INTEGER, updated INTEGER, latency INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS by_owner ON orders(owner,created);
CREATE INDEX IF NOT EXISTS by_updated ON orders(updated);
CREATE TABLE IF NOT EXISTS entries(
 receipt TEXT PRIMARY KEY,owner TEXT, units INTEGER, reason TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS work(id TEXT PRIMARY KEY,owner TEXT,output TEXT,
 kind TEXT,settlement TEXT UNIQUE,earnings TEXT);
CREATE TABLE IF NOT EXISTS payments(
 id TEXT PRIMARY KEY, owner TEXT, cents INTEGER, external TEXT UNIQUE, state TEXT);
CREATE TABLE IF NOT EXISTS proposals(
 id TEXT PRIMARY KEY, owner TEXT, topic TEXT, evidence TEXT, state TEXT,
 created INTEGER, reviewed INTEGER, release TEXT);
CREATE TABLE IF NOT EXISTS jobs(
 name TEXT PRIMARY KEY, due INTEGER, lease INTEGER DEFAULT 0, note TEXT);
CREATE TABLE IF NOT EXISTS publications(
 track TEXT, version TEXT, bundle TEXT UNIQUE, artifact TEXT, created INTEGER,
 PRIMARY KEY(track,version));
CREATE TABLE IF NOT EXISTS flags(model TEXT PRIMARY KEY, held INTEGER, reason TEXT);
"""


class Store:
    def __init__(self, cfg: Settings) -> None:
        self.cfg = cfg
        cfg.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.path = cfg.root / ("preview.sqlite3" if cfg.preview else "public.sqlite3")
        self.path.touch(mode=0o600, exist_ok=True)
        with self.db() as db:
            db.executescript(SCHEMA)
            db.execute("INSERT OR IGNORE INTO site VALUES(1,?,?)", (cfg.origin, cfg.trial))
            if tuple(db.execute("SELECT origin,trial FROM site").fetchone()) != (
                cfg.origin,
                cfg.trial,
            ):
                raise ValueError("Use separate state for each trust domain and trial")

    @contextmanager
    def db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def finish(
        self, order: str, ok: bool, latency: int = 0, contributor: str = "", output: str = ""
    ) -> None:
        with self.db() as db:
            row = db.execute(
                "SELECT * FROM orders WHERE id=? AND state='running'", (order,)
            ).fetchone()
            check(row, "Order is no longer running. Check your receipts.", 409)
            if ok and contributor and not self.cfg.trial:
                db.execute(
                    "INSERT INTO work VALUES(?,?,?,'inference',NULL,NULL)",
                    (order, contributor, output),
                )
            if not ok:
                post(db, row["owner"], row["price"], "Failed answer refunded", "refund:" + order)
            db.execute(
                "UPDATE orders SET state=?,updated=?,latency=? WHERE id=?",
                ("paid" if ok else "failed", now(), latency, order),
            )


def allowance(db: sqlite3.Connection, owner: str) -> int:
    """Count reservations and successes together, under the order transaction."""
    at = now()
    total, personal = db.execute(
        """SELECT count(*),count(CASE WHEN owner=? THEN 1 END) FROM orders
        WHERE updated>=? AND state IN ('running','paid')""",
        (owner, at - at % 86400),
    ).fetchone()
    return max(0, min(PREVIEW_DAILY - int(personal), PREVIEW_SHARED - int(total)))


def post(db: sqlite3.Connection, owner: str, amount: int, reason: str, receipt: str) -> None:
    check(abs(amount) <= 1_000_000_000, "Amount out of range")
    check(
        not db.execute("SELECT 1 FROM entries WHERE receipt=?", (receipt,)).fetchone(),
        "Receipt already applied",
        409,
    )
    changed = db.execute(
        "UPDATE accounts SET balance=balance+? WHERE owner=? AND balance+?>=0",
        (amount, owner, amount),
    ).rowcount
    check(changed == 1, "Insufficient balance or unknown account", 402)
    db.execute("INSERT INTO entries VALUES(?,?,?,?,?)", (receipt, owner, amount, reason, now()))


def account(db: sqlite3.Connection, owner: str) -> Data:
    row = db.execute(
        "SELECT name,balance,cap,version FROM accounts WHERE owner=?", (owner,)
    ).fetchone()
    return dict(row)


def canonical(value: Data) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
