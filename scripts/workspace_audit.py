"""Offline SQLite preflight. Never migrate the source or display account identifiers."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from siri.storage.database import init_db


def journal_fingerprint(connection: sqlite3.Connection) -> str:
    """Include signatures, actual balances, membership and authority heads, never emit raw rows."""
    names = {x[0] for x in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    digest = hashlib.sha256()
    for table in (
        "siri_credit_entries",
        "siri_credit_accounts",
        "community_credit_entries_v1",
        "community_credit_accounts_v1",
        "credit_orders",
        "credit_identities",
        "capacity_slots",
        "negotiation_sessions",
        "catalog_offers",
        "workspace_items",
    ):
        if table not in names:
            continue
        order = "1,2" if table == "workspace_items" else "1"
        for row in connection.execute(f"SELECT * FROM {table} ORDER BY {order}"):
            digest.update(repr((table, row)).encode("utf-8"))
    return digest.hexdigest()


def check_checkpoint(source: Path, backup: Path) -> dict[str, Any]:
    """Compare snapshots without performing a restore. Newer economic state always wins."""
    with (
        sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as db,
        sqlite3.connect(backup.resolve().as_uri() + "?mode=ro", uri=True) as snapshot,
    ):
        for conn in (db, snapshot):
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Integrity failure")
        same = journal_fingerprint(db) == journal_fingerprint(snapshot)
        return {
            "checkpoint_matches": same,
            "mode": "read-only",
            "retain_current": True,
            "current": inventory(db),
        }


def inventory(connection: sqlite3.Connection) -> dict[str, Any]:
    tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    result: dict[str, Any] = {}
    for name in (
        "catalog_offers",
        "signed_exchange_records",
        "negotiation_sessions",
        "credit_orders",
        "credit_identities",
        "phone_pairings",
        "node_instances",
        "capacity_slots",
        "workspace_items",
    ):
        if name in tables:
            result[name] = connection.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
    for accounts, entries in (
        ("siri_credit_accounts", "siri_credit_entries"),
        ("community_credit_accounts_v1", "community_credit_entries_v1"),
    ):
        if accounts not in tables or entries not in tables:
            continue
        balances = [
            Fraction(r[0]) for r in connection.execute(f"SELECT balance_exact FROM {accounts}")
        ]
        amounts = list(connection.execute(f"SELECT entry_kind,credits_exact FROM {entries}"))
        net = sum(
            (
                Fraction(q) * {"LockRealBacking": 1, "RedeemAndRetire": -1}.get(kind, 0)
                for kind, q in amounts
            ),
            Fraction(),
        )
        result[entries] = {
            "entries": len(amounts),
            "accounts": len(balances),
            "net_locked": str(net),
            "circulation": str(sum(balances)),
            "balances_reconcile": sum(balances) == net and all(x >= 0 for x in balances),
        }
    return result


def rehearsal(source: Path, backup: Path) -> dict[str, Any]:
    if not source.is_file():
        raise ValueError("Existing source required")
    backup.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with (
        sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as src,
        sqlite3.connect(backup) as dst,
    ):
        src.backup(dst)
        old = inventory(dst)
        original = journal_fingerprint(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Snapshot integrity failure")
    with TemporaryDirectory() as td:
        work = Path(td) / "work.db"
        work.write_bytes(backup.read_bytes())
        with sqlite3.connect(work) as db:
            db.execute("BEGIN")
            db.execute("CREATE TABLE failed_upgrade (value INTEGER)")
            db.rollback()
            if (
                inventory(db) != old
                or db.execute("SELECT 1 FROM sqlite_master WHERE name='failed_upgrade'").fetchone()
            ):
                raise ValueError("Failed-upgrade rehearsal changed inventory")
        for _ in range(2):
            init_db(f"sqlite:///{work}").dispose()
        with sqlite3.connect(work) as db:
            new = inventory(db)
            if journal_fingerprint(db) != original or any(new.get(k) != v for k, v in old.items()):
                raise ValueError("Upgrade altered earlier inventory")
        with sqlite3.connect(backup) as db:
            if inventory(db) != old:
                raise ValueError("Snapshot changed")
    return {
        "source_opened_read_only": True,
        "upgrade_passes": 2,
        "journal_sha256": original,
        "backup_sha256": hashlib.sha256(backup.read_bytes()).hexdigest(),
        "before": old,
        "after": new,
        "failed_ddl_rolled_back": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("backup", type=Path)
    parser.add_argument(
        "--compare", action="store_true", help="Check an existing checkpoint without restoring it"
    )
    args = parser.parse_args()
    if args.compare:
        result = check_checkpoint(args.source, args.backup)
        print(json.dumps(result, indent=2))
        if not result["checkpoint_matches"]:
            raise SystemExit(5)
    else:
        print(json.dumps(rehearsal(args.source, args.backup), indent=2))
