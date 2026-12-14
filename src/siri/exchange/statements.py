"""Account-scoped immutable statement views, bound to one membership and ledger."""

from __future__ import annotations

import csv
import io
from datetime import UTC, date
from fractions import Fraction
from typing import TYPE_CHECKING

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from siri.exchange.settlement import get_quote
from siri.identity.records import Data, fields, require, sha
from siri.storage.models import CreditOrderRecord, SiriCreditAccountRecord, SiriCreditEntryRecord

if TYPE_CHECKING:
    from siri.identity.service import Principal


def jobs(db: Session, member: str) -> list[Data]:
    result = []
    for order in db.scalars(select(CreditOrderRecord)):
        q = get_quote(order)
        if member in {q.order.provider, q.order.sponsor, q.order.beneficiary, q.order.reviewer}:
            result.append({"job": order.order_id, "state": order.state, "service": order.service})
    return result


def snapshot(db: Session, p: Principal, member: str) -> Data:
    from siri.exchange.siri_credits import SiriCreditsLedger

    activity = SiriCreditsLedger.activity_in(db, member)
    e = SiriCreditEntryRecord
    entries = db.scalars(
        select(e)
        .where(or_(e.from_account_id == member, e.to_account_id == member))
        .order_by(e.created_at, e.entry_id)
    )
    account = db.get(SiriCreditAccountRecord, member)
    balance = Fraction(account.balance_exact if account else 0)
    earned, spent, closing, pending, escrow = [Fraction() for _ in range(5)]
    lines = []
    for entry in entries:
        delta = Fraction(entry.credits_exact) * (1 if entry.to_account_id == member else -1)
        closing += delta
        if entry.entry_kind == "VerifiedWorkEarnings":
            earned += delta
        if delta < 0:
            spent -= delta
        lines.append(
            {
                "at": entry.created_at.isoformat(),
                "id": entry.entry_id,
                "kind": entry.entry_kind,
                "resource": entry.resource_kind,
                "units": entry.work_units_exact,
                "delta": str(delta),
                "balance": str(closing),
                "receipt": entry.receipt_sha256,
                "order": entry.job_id or "",
                "backing": entry.asset_id or "",
                "counterparty": (entry.to_account_id if delta < 0 else entry.from_account_id)
                or "Reserve",
                "verifier": entry.verifier_id,
            }
        )
    require(balance == closing and closing >= 0, "Statement does not reconcile", "conflict")
    for order in db.scalars(select(CreditOrderRecord).where(CreditOrderRecord.state == "funded")):
        q = get_quote(order)
        if q.order.provider == member:
            pending += Fraction(q.reward)
        if q.order.reviewer == member:
            pending += Fraction(q.review)
        if q.order.sponsor == member:
            held = db.get(SiriCreditAccountRecord, "escrow:" + order.order_id)
            escrow += Fraction(held.balance_exact if held else 0)
    return {
        "ledger": p.ledger,
        "member": member,
        "available": str(balance),
        "opening": "0",
        "pending": str(pending),
        "personal_escrow": str(escrow),
        "activity": activity,
        "earned": str(earned),
        "outflow": str(spent),
        "net": str(earned - spent),
        "lines": lines,
    }


def export_csv(lines: list[Data]) -> str:
    stream = io.StringIO(newline="")
    out = csv.writer(stream, quoting=csv.QUOTE_ALL)
    keys = ["at", "id", "kind", "resource", "units", "delta", "balance", "receipt"]
    out.writerow(keys)
    for line in lines:
        out.writerow(
            [
                "'" + x
                if x.lstrip()[:1] in ("=", "+", "-", "@") or x.startswith(("\t", "\n", "\r"))
                else x
                for x in [str(line[key]) for key in keys]
            ]
        )
    return stream.getvalue()


def statement(db: Session, p: Principal, args: Data) -> Data:
    from siri.identity.service import put, row

    member = p.member(db)
    if not args or set(args) == {"start", "end", "kind"}:
        data = snapshot(db, p, member)
        start, end, kind = (args.get(k, "") for k in ("start", "end", "kind"))
        require(
            all(isinstance(x, str) for x in [start, end, kind]) and len(kind) < 64,
            "Invalid filters",
            "invalid",
        )
        for day in (start, end):
            if day:
                require(date.fromisoformat(day).isoformat() == day, "Invalid date", "invalid")
        require(not (start and end and start > end), "End precedes start", "invalid")
        opening = Fraction()
        other = Fraction()
        lines = []
        closing = Fraction()
        for entry in data["lines"]:
            day = entry["at"][:10]
            if end and day > end:
                break
            closing = Fraction(entry["balance"])
            if start and day < start:
                opening = closing
            elif kind and entry["kind"] != kind:
                other += Fraction(entry["delta"])
            else:
                lines.append(entry)
        data.update(
            opening=str(opening),
            closing=str(closing),
            lines=lines,
            other_delta=str(other),
            filters={"start": start, "end": end, "kind": kind},
        )
        token = sha(data)
        if row(db, "statement", p.owner, token) is None:
            put(db, "statement", [p.owner, token], p.owner, data)
        offset = 0
    else:
        fields(args, "snapshot", "offset", "format")
        token, offset = args["snapshot"], args["offset"]
        view = row(db, "statement", p.owner, token)
        require(
            view and view.data["member"] == member and view.data["ledger"] == p.ledger,
            "Snapshot unavailable",
            "stale",
        )
        assert view
        data = view.data
        require(
            type(offset) is int and 0 <= offset <= len(data["lines"]) and offset % 20 == 0,
            "Invalid cursor",
            "invalid",
        )
        if args["format"] == "csv":
            return {"csv": export_csv(data["lines"]), "snapshot": token}
        require(args["format"] == "json", "Unknown format", "invalid")
    frozen = row(db, "statement", p.owner, token)
    assert frozen
    count = len(data["lines"])
    return {
        **data,
        "lines": data["lines"][offset : offset + 20],
        "snapshot": token,
        "as_of": frozen.created_at.replace(tzinfo=UTC).isoformat(),
        "offset": offset,
        "count": count,
        "next": offset + 20 if offset + 20 < count else None,
    }
