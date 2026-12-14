"""Consent-filtered offline delta bundles. The index has no authority to settle."""

import re
import time

from sqlalchemy.orm import Session

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.exchange.workspace import amount
from siri.identity.records import Data, fields, require, sha, verify
from siri.identity.service import Principal, items, put, row


def validate(update: Data, ledger: str, origins: dict[str, str]) -> tuple[Data, Data]:
    fields(update, "listing", "stock")
    signed = update["listing"]
    terms = verify(signed, purpose="siri.discovery.v1")
    fields(
        terms,
        "purpose",
        "origin",
        "seller",
        "id",
        "revision",
        "previous",
        "audience",
        "category",
        "unit",
        "price",
        "capacity",
        "withdrawn",
        "expires",
        "terms_hash",
    )
    origin = terms["origin"]
    require(
        origin in origins
        and terms["audience"] in {"public", ledger}
        and terms["seller"] == signed["public"],
        "Unapproved origin or audience",
    )
    stock = verify(update["stock"], origins[origin], "siri.stock.v1")
    fields(stock, "purpose", "version", "terms", "left", "expires")
    require(
        stock["terms"] == sha(signed)
        and type(stock["version"]) is int
        and stock["version"] >= 1
        and type(terms["revision"]) is int
        and terms["revision"] >= 1
        and type(terms["withdrawn"]) is bool
        and type(stock["expires"]) is int
        and type(terms["expires"]) is int
        and time.time() < stock["expires"] <= min(terms["expires"], time.time() + 86400)
        and re.fullmatch("[a-zA-Z0-9_-]{8,64}", terms["id"])
        and re.fullmatch("[a-f0-9]{64}", terms["terms_hash"])
        and re.fullmatch("[A-Za-z0-9 /_-]{1,32}", terms["unit"])
        and terms["category"] in {"repair", "food", "energy", "compute", "equipment", "service"}
        and amount(terms["price"])
        and (stock["left"] == "0" or amount(stock["left"]) <= amount(terms["capacity"])),
        "Unsigned, invalid or stale inventory",
    )
    amount(terms["capacity"])
    return terms, stock


def ingest(db: Session, p: Principal, a: Data, origins: dict[str, str]) -> Data:
    fields(a, "updates")
    require(isinstance(a["updates"], list) and len(a["updates"]) <= 50, "Batch limit", "invalid")
    result = {"accepted": 0, "conflicts": 0, "ignored": 0}
    for update in a["updates"]:
        t, s = validate(update, p.ledger, origins)
        key = [p.ledger, t["origin"], t["seller"], t["id"], t["audience"]]
        r = row(db, "feed", *key)
        if r:
            old = r.data
            if (
                old["conflict"]
                or s["version"] < old["stock"]["version"]
                or t["revision"] < old["terms"]["revision"]
                or update == old["update"]
            ):
                result["ignored"] += 1
                continue
            changed = t != old["terms"]
            if s["version"] == old["stock"]["version"] or (
                changed
                and (
                    old["terms"]["withdrawn"]
                    or t["revision"] != old["terms"]["revision"] + 1
                    or t["previous"] != old["stock"]["terms"]
                )
            ):
                r.data = {**old, "conflict": True, "other": update}
                result["conflicts"] += 1
                continue
        else:
            require(t["revision"] == 1 and not t["previous"], "Unknown predecessor", "stale")
            r = put(db, "feed", key, p.ledger, {})
        r.data = {
            "terms": t,
            "stock": s,
            "update": update,
            "conflict": False,
            "seen": int(time.time()),
        }
        result["accepted"] += 1
    return result


def discovery(
    db: Session, ledger: str, origins: dict[str, str], public: bool = False
) -> list[Data]:
    result = []
    for r in items(db, "feed", ledger):
        d = r.data
        t = d["terms"]
        if (
            d["conflict"]
            or (public and t["audience"] != "public")
            or t["withdrawn"]
            or t["origin"] not in origins
            or d["update"]["stock"]["public"] != origins[t["origin"]]
        ):
            continue
        result.append(
            {
                **t,
                "left": d["stock"]["left"],
                "seen": d["seen"],
                "discovery_only": True,
                "stale": time.time() >= d["stock"]["expires"],
            }
        )
    return result[:200]


def outbound(db: Session, p: Principal, op: str, a: Data, signer: Ed25519KeyPair | None) -> Data:
    """Build only the consented projection, then countersign current stock under the node lock."""
    from siri.exchange.workspace import must, stock
    from siri.identity.records import sign

    p.scope("market.list")
    member = p.member(db)
    require(signer, "No inventory signing key configured")
    assert signer
    if op == "feed-preview":
        fields(a, "id", "audience")
    else:
        fields(a, "id", "audience", "signature")
    listing = must(db, "listing", a["id"])
    t = listing.data
    require(
        listing.subject == p.owner and member == t["seller"] and t["ledger"] == p.ledger,
        "Seller only",
    )
    audience = a["audience"]
    require(
        (audience == "public" and t["audience"] == "public")
        or re.fullmatch("[a-f0-9]{32}", audience),
        "Name one target ledger or approve a public listing",
    )
    key = [p.ledger, t["id"], audience]
    history = row(db, "sent", *key)
    previous = history.data["update"] if history else None
    prior = previous["listing"]["body"] if previous else None
    require(not prior or prior["seller"] == p.device, "Use the original listing signer")
    if prior and prior["terms_hash"] == t["digest"]:
        body = prior
    else:
        body = {
            "purpose": "siri.discovery.v1",
            "origin": p.ledger,
            "seller": p.device,
            "id": t["id"],
            "revision": prior["revision"] + 1 if prior else 1,
            "previous": sha(previous["listing"]) if previous else "",
            "audience": audience,
            "category": t["category"],
            "unit": t["unit"],
            "price": t["price"],
            "capacity": t["stock"],
            "withdrawn": t["withdrawn"],
            "expires": t["expires"],
            "terms_hash": t["digest"],
        }
    left = "0" if t["withdrawn"] else stock(db, t).data["left"]
    if op == "feed-preview":
        return {"body": body, "left": left, "origin_key": signer.public_key_hex}
    signature = a["signature"]
    require(
        sha(verify(signature, p.device, "siri.discovery.v1")) == sha(body),
        "Listing changed. Review again",
        "stale",
    )
    version = previous["stock"]["body"]["version"] + 1 if previous else 1
    signed = sign(
        signer,
        {
            "purpose": "siri.stock.v1",
            "terms": sha(signature),
            "left": left,
            "expires": min(int(time.time()) + 3600, body["expires"]),
            "version": version,
        },
    )
    update = {"listing": signature, "stock": signed}
    validate(update, audience, {p.ledger: signer.public_key_hex})
    if not history:
        history = put(db, "sent", key, p.owner, {})
    history.data = {"update": update}
    put(db, "sent-revision", [*key, str(version)], p.owner, update)
    return {"updates": [update]}
