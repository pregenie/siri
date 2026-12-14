"""Versioned local market. All mutations share Commands' transaction and replay log."""

from __future__ import annotations

import re
import time
from fractions import Fraction
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from siri.exchange.settlement import identity, post
from siri.identity.records import Data, fields, require, sha, verify
from siri.identity.service import Principal, items, put, row
from siri.storage.models import SiriCreditAccountRecord, WorkspaceItem

if TYPE_CHECKING:
    from siri.identity.service import Commands

OPS = {
    "publish",
    "withdraw",
    "market",
    "orders",
    "round",
    "review",
    "settle",
    "receipt",
    "delivery",
    "sync",
    "feed-preview",
    "feed-export",
}


def amount(s: str) -> Fraction:
    require(
        isinstance(s, str) and re.fullmatch(r"[1-9][0-9]{0,17}(/[1-9][0-9]{0,17})?", s),
        "Positive reduced fraction required",
        "invalid",
    )
    value = Fraction(s)
    require(str(value) == s, "Noncanonical amount", "invalid")
    return value


def affordable(balance: str, price: str, stock: str, increment: str) -> str:
    step = amount(increment)
    return str(min(Fraction(balance) / amount(price), Fraction(stock)) // step * step)


def must(db: Session, kind: str, *key: str) -> WorkspaceItem:
    result = row(db, kind, *key)
    require(result, "Unavailable record", "stale")
    assert result
    return result


def text(value: str, limit: int = 120) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and value.isprintable()
        and value.strip() == value
    )


def stock(db: Session, listing: Data) -> WorkspaceItem:
    return must(db, "stock", listing["id"])


def publish(db: Session, p: Principal, a: Data, member: str) -> Data:
    fields(
        a,
        "id",
        "revision",
        "previous",
        "title",
        "category",
        "unit",
        "increment",
        "price",
        "stock",
        "delivery",
        "fallback",
        "evidence",
        "expires",
        "audience",
    )
    require(
        all(text(a[k]) for k in ("title", "category", "delivery", "fallback", "evidence", "unit"))
        and re.fullmatch(r"[a-zA-Z0-9_-]{8,60}", a["id"])
        and a["audience"] in {"community", "public"}
        and type(a["expires"]) is int
        and time.time() < a["expires"] <= time.time() + 31536000
        and type(a["revision"]) is int,
        "Invalid public terms",
        "invalid",
    )
    require(
        amount(a["stock"]) % amount(a["increment"]) == 0 and amount(a["price"]),
        "Invalid increment",
        "invalid",
    )
    lid = a["id"]
    head = row(db, "listing", lid)
    if head:
        require(
            head.subject == p.owner
            and head.data["digest"] == a["previous"]
            and a["revision"] == head.data["revision"] + 1
            and not head.data["withdrawn"],
            "Stale listing",
            "conflict",
        )
        inventory = stock(db, a)
        version = inventory.data["version"] + 1
    else:
        require(a["previous"] == "" and a["revision"] == 1, "Invalid first revision")
        head = put(db, "listing", [lid], p.owner, {})
        inventory = put(db, "stock", [lid], p.owner, {})
        version = 1
    data = {**a, "seller": member, "ledger": p.ledger, "withdrawn": False}
    head.data = {**data, "digest": sha(data)}
    inventory.data = {"version": version, "left": a["stock"]}
    put(
        db, "revision", [lid, str(a["revision"])], p.owner, {"listing": head.data, "proof": p.proof}
    )
    return dict(head.data)


def visible(db: Session, ledger: str, public: bool = False) -> list[Data]:
    return [
        {**r.data, **stock(db, r.data).data}
        for r in items(db, "listing")
        if r.data["ledger"] == ledger
        and not r.data["withdrawn"]
        and r.data["expires"] > time.time()
        and (not public or r.data["audience"] == "public")
    ][:200]


def balance(db: Session, member: str) -> Fraction:
    acct = db.get(SiriCreditAccountRecord, member)
    return Fraction(acct.balance_exact if acct else 0)


def live_listing(db: Session, ref: str) -> Data:
    listing = must(db, "listing", ref).data
    require(
        not listing["withdrawn"] and time.time() < listing["expires"], "Expired listing", "stale"
    )
    identity(db, listing["seller"])
    return {**listing, **stock(db, listing).data}


def terms_for(
    db: Session,
    lid: str,
    buyer: str,
    quantity: str,
    price: str,
    oid: str,
    number: int,
    previous: str,
) -> Data:
    listing = live_listing(db, lid)
    require(buyer != listing["seller"], "Self trade")
    qty = amount(quantity)
    require(
        qty % amount(listing["increment"]) == 0 and qty <= Fraction(listing["left"]),
        "Stock or increment conflict",
        "conflict",
    )
    total = str(qty * amount(price))
    amount(total)
    return {
        "order": oid,
        "round": number,
        "previous": previous,
        "buyer": buyer,
        "listing": listing,
        "quantity": quantity,
        "unit_price": price,
        "fee": "0",
        "total": total,
        "mode": "immediate",
    }


def valid_proposal(db: Session, proof: Data, actor: str, terms: Data, action: str) -> None:
    body = verify(proof, purpose="siri.command.v1")
    listing = terms["listing"]
    owner = must(db, "member", listing["ledger"], actor).subject
    head = must(db, "head", owner)
    event = must(db, "authority", owner, str(head.data["length"] - 1))
    device = event.data["body"]["devices"].get(proof["public"])
    require(
        not head.data.get("frozen")
        and body["owner"] == owner
        and body["head"] == head.data["digest"]
        and device
        and device["expires"] > time.time()
        and "market.order" in device["scopes"]
        and body["audience"] == listing["ledger"]
        and body["op"] == "round"
        and body["args"] == {"action": action, "terms": terms},
        "Authorization has changed",
        "stale",
    )
    require(
        identity(db, actor).public_key_hex
        == must(db, "membership", listing["ledger"], owner).data["key"],
        "Membership changed",
    )


def proposal(db: Session, p: Principal, member: str, a: Data) -> Data:
    fields(a, "action", "terms")
    t = a["terms"]
    action = a["action"]
    order = t["order"]
    require(re.fullmatch("[a-zA-Z0-9_-]{8,60}", order), "Order ID required")
    r = row(db, "order", order)
    if not r:
        require(action == "offer" and t["buyer"] == member, "Buyer must initiate")
        expected = terms_for(
            db, t["listing"]["id"], member, t["quantity"], t["unit_price"], order, 1, ""
        )
        r = put(db, "order", [order], p.owner, {})
    else:
        prev = r.data
        old = prev["terms"]
        require(
            prev["state"] == "offered"
            and member in {old["buyer"], old["listing"]["seller"]}
            and prev["actor"] != member
            and action in {"counter", "accept", "decline"},
            "Wrong party or state",
        )
        expected = (
            terms_for(
                db,
                old["listing"]["id"],
                old["buyer"],
                t["quantity"],
                t["unit_price"],
                order,
                old["round"] + 1,
                sha(old),
            )
            if action == "counter"
            else old
        )
        require(
            live_listing(db, old["listing"]["id"]) == old["listing"], "Stale inventory", "conflict"
        )
    require(
        sha(t) == sha(expected) and t["listing"]["ledger"] == p.ledger, "Review changed", "stale"
    )
    log = put(
        db, "round", [order, str(t["round"]), action], p.owner, {"proof": p.proof, "actor": member}
    )
    r.data = {
        "terms": t,
        "actor": member,
        "state": {"accept": "agreed", "decline": "declined"}.get(action, "offered"),
        "proposal": r.data["proposal"] if action in {"accept", "decline"} else action,
        "last": log.key,
    }
    return dict(r.data)


def agreement(db: Session, r: WorkspaceItem, member: str) -> Data:
    t = r.data["terms"]
    listing = t["listing"]
    require(member == t["buyer"] and r.data["state"] == "agreed", "Buyer and agreed terms required")
    require(live_listing(db, listing["id"]) == listing, "Listing or inventory changed", "conflict")
    proofs = []
    for action in (r.data["proposal"], "accept"):
        rec = must(db, "round", t["order"], str(t["round"]), action).data
        valid_proposal(db, rec["proof"], rec["actor"], t, action)
        proofs.append(rec)
    require({x["actor"] for x in proofs} == {member, listing["seller"]}, "Missing party")
    return {"terms": t, "signatures": proofs}


def trade(db: Session, p: Principal, op: str, a: Data, service: Commands) -> Data:
    p.scope("market.read")
    if op in {"feed-preview", "feed-export"}:
        from siri.exchange.discovery import outbound

        return outbound(db, p, op, a, service.inventory_signer)
    if op == "sync":
        p.member(db)
        from siri.exchange.discovery import ingest

        return ingest(db, p, a, service.origins)
    if op == "market":
        from siri.exchange.discovery import discovery

        fields(a)
        public = row(db, "membership", p.ledger, p.owner) is None
        if not public:
            p.member(db)
        return {
            "listings": visible(db, p.ledger, public),
            "remote": discovery(db, p.ledger, service.origins, public),
        }
    member = p.member(db)
    if op in {"withdraw", "publish"}:
        p.scope("market.list")
        if op == "publish":
            return publish(db, p, a, member)
        fields(a, "id", "digest")
        head = must(db, "listing", a["id"])
        require(
            head.subject == p.owner
            and head.data["digest"] == a["digest"]
            and not head.data["withdrawn"],
            "Not current seller",
        )
        data = {
            **head.data,
            "previous": a["digest"],
            "revision": head.data["revision"] + 1,
            "withdrawn": True,
        }
        del data["digest"]
        head.data = {**data, "digest": sha(data)}
        put(
            db,
            "revision",
            [a["id"], str(data["revision"])],
            p.owner,
            {"listing": head.data, "proof": p.proof},
        )
        return dict(head.data)
    if op == "orders":
        fields(a)
        return {
            "orders": [
                r.data
                for r in items(db, "order")
                if member in {r.data["terms"]["buyer"], r.data["terms"]["listing"]["seller"]}
            ]
        }
    if op == "round":
        p.scope("market.order")
        return proposal(db, p, member, a)
    order = a["order"]
    r = must(db, "order", order)
    t = r.data["terms"]
    listing = t["listing"]
    seller, buyer = listing["seller"], t["buyer"]
    require(member in {seller, buyer}, "Private order")
    if op == "receipt":
        fields(a, "order")
        return {"receipt": must(db, "receipt", order).data, "status": r.data["state"]}
    if op == "delivery":
        fields(a, "order", "event", "reference")
        p.scope("market.order")
        event = a["event"]
        old = r.data["state"]
        require(
            text(a["reference"])
            and (
                (old == "paid" and member == seller and event == "delivered")
                or (old in {"paid", "delivered"} and member == buyer and event == "disputed")
                or (old == "delivered" and member == buyer and event == "verified")
                or (old == "disputed" and member == seller and event == "refunded")
            ),
            "Invalid delivery transition",
        )
        if event == "refunded":
            p.scope("market.spend")
            require(service.checkout and (buyer, seller) in service.trusted, "Checkout unavailable")
            limit(db, p, Fraction(t["total"]))
            post(
                db,
                entry="refund-" + order,
                kind="SpendSavings",
                amount=Fraction(t["total"]),
                source=seller,
                destination=buyer,
                resource="remedy",
                units=t["quantity"],
                verifier=p.owner,
                proof={"prior": must(db, "receipt", order).data, "authorization": p.proof},
                order=order,
            )
        put(db, "delivery", [order, event], p.owner, p.proof)
        r.data = {**r.data, "state": event}
        return dict(r.data)
    p.scope("market.order")
    signed = agreement(db, r, member)
    available = balance(db, buyer)
    total = amount(t["total"])
    remaining = available - total
    if op == "review":
        fields(a, "order")
        return {
            "terms": t,
            "available": str(available),
            "remaining": str(remaining),
            "maximum": t["total"],
            "checkout": service.checkout and (buyer, seller) in service.trusted,
        }
    fields(a, "order", "debit")
    p.scope("market.spend")
    require(service.checkout and (buyer, seller) in service.trusted, "Real checkout is disabled")
    debit = verify(a["debit"], p.state["root"], "siri.debit.v1")
    fields(debit, "purpose", "terms", "device", "head", "nonce", "expires", "available")
    require(
        sha(debit["terms"]) == sha(t)
        and debit["device"] == p.device
        and debit["head"] == p.proof["body"]["head"]
        and re.fullmatch("[0-9a-f]{36}", debit["nonce"])
        and type(debit["expires"]) is int
        and time.time() < debit["expires"] <= min(listing["expires"], time.time() + 120),
        "Invalid debit",
        "stale",
    )
    require(remaining >= 0, f"Not enough credits. Short by {-remaining} credits", "insufficient")
    require(debit["available"] == str(available), "Balance changed", "stale")
    put(db, "debit", [p.owner, debit["nonce"]], p.owner, a["debit"])
    limit(db, p, total)
    posting = post(
        db,
        entry="sale-" + order,
        kind="SpendSavings",
        amount=total,
        source=buyer,
        destination=seller,
        resource="market",
        units=t["quantity"],
        verifier=p.owner,
        proof={**signed, "debit": a["debit"]},
        order=order,
    )
    inventory = stock(db, listing)
    inventory.data = {
        "left": str(Fraction(listing["left"]) - amount(t["quantity"])),
        "version": listing["version"] + 1,
    }
    r.data = {**r.data, "state": "paid"}
    receipt = {
        "id": posting.entry_id,
        "digest": posting.receipt_sha256,
        "terms": t,
        "stock": inventory.data,
        "delivery": "unverified",
        "remaining": str(remaining),
    }
    put(db, "receipt", [order], p.owner, receipt)
    put(db, "outbox", [order], p.owner, {"event": "paid", "id": order})
    return receipt


def limit(db: Session, p: Principal, total: Fraction) -> None:
    key = [p.owner, p.device]
    rec = row(db, "spent", *key) or put(db, "spent", key, p.owner, {"amount": "0"})
    used = Fraction(rec.data["amount"]) + total
    require(used <= amount(p.grant["limit"]), "Cumulative device limit exceeded", "insufficient")
    rec.data = {"amount": str(used)}
