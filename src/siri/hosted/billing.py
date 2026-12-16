"""Prepayment in thousandths of a US dollar, kept separate from the SIRI savings ledger."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from siri.config import get_settings
from siri.exchange.settlement import check_evidence
from siri.node.network import service_access
from siri.storage.database import create_session_factory
from siri.storage.models import SiriCreditEntryRecord

from .store import Data, Store, check, now, post, uid


def redeem(store: Store, owner: str, receipt: str) -> None:
    cfg = store.cfg
    check(cfg.treasury and cfg.units_per_credit and not cfg.trial, "Credit transfer disabled", 403)
    with create_session_factory(get_settings().resolved_database_url())() as session:
        row = session.get(SiriCreditEntryRecord, receipt)
        if (
            row is None
            or row.entry_kind != "SpendSavings"
            or row.resource_kind != "transfer"
            or row.to_account_id != cfg.treasury
            or row.notes != "siri-public:" + cfg.origin + ":" + owner
            or not check_evidence(session, row)
        ):
            check(False, "A verified transfer to this service and account is required", 403)
            return
        amount = Fraction(row.credits_exact) * cfg.units_per_credit
        check(
            amount > 0 and amount.denominator == 1, "Transfer must convert into whole service units"
        )
        with store.db() as db:
            post(db, owner, int(amount), "SIRI credit transfer", "ledger:" + receipt)


def checkout(store: Store, owner: str) -> Data:
    cfg = store.cfg
    secret = os.getenv("SIRI_STRIPE_KEY", "")
    check(
        cfg.checkout_cents and secret and os.getenv("SIRI_STRIPE_WEBHOOK") and not cfg.trial,
        "Card payments disabled",
        403,
    )
    payment = uid()
    url = "https://api.stripe.com/v1/checkout/sessions"
    service_access(url)
    with store.db() as db:
        db.execute(
            "INSERT INTO payments VALUES(?,?,?,NULL,'opening')",
            (payment, owner, cfg.checkout_cents),
        )
    response = (
        httpx.post(
            url,
            headers={"Authorization": "Bearer " + secret, "Idempotency-Key": payment},
            data={
                "mode": "payment",
                "payment_method_types[0]": "card",
                "line_items[0][price_data][currency]": "usd",
                "line_items[0][price_data][unit_amount]": str(cfg.checkout_cents),
                "line_items[0][price_data][product_data][name]": "Sifris Public prepaid usage",
                "line_items[0][quantity]": "1",
                "client_reference_id": payment,
                "success_url": cfg.origin + "/public.html",
                "cancel_url": cfg.origin + "/public.html",
            },
            timeout=20,
            trust_env=False,
        )
        .raise_for_status()
        .json()
    )
    target = urlsplit(response["url"])
    check(
        target.scheme == "https" and target.netloc == "checkout.stripe.com",
        "Unexpected payment destination",
        502,
    )
    with store.db() as db:
        db.execute(
            "UPDATE payments SET external=?,state='pending' WHERE id=?", (response["id"], payment)
        )
    return {"url": response["url"]}


def webhook(store: Store, raw: bytes, signature: str) -> None:
    secret = os.getenv("SIRI_STRIPE_WEBHOOK", "")
    check(secret and store.cfg.checkout_cents and not store.cfg.trial, "Disabled", 403)
    fields = [part.strip().partition("=") for part in signature.split(",")]
    stamp = next((v for k, _, v in fields if k == "t"), "")
    check(
        stamp.isascii() and stamp.isdigit() and len(stamp) <= 12 and abs(now() - int(stamp)) <= 300,
        "Expired payment event",
    )
    expected = hmac.new(secret.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    check(
        any(k == "v1" and hmac.compare_digest(v, expected) for k, _, v in fields),
        "Invalid payment event",
        403,
    )
    event = json.loads(raw)
    if event["type"] != "checkout.session.completed":
        return
    obj = event["data"]["object"]
    live = os.environ.get("SIRI_STRIPE_KEY", "").startswith(("sk_live_", "rk_live_"))
    check(
        event.get("livemode") is live
        and obj.get("livemode") is live
        and obj["mode"] == "payment"
        and obj["payment_status"] == "paid"
        and obj["currency"] == "usd",
        "Unconfirmed payment",
    )
    with store.db() as db:
        order = db.execute(
            "SELECT * FROM payments WHERE id=? AND external=?",
            (obj["client_reference_id"], obj["id"]),
        ).fetchone()
        check(order and order["cents"] == obj["amount_total"], "Payment mismatch", 409)
        if order["state"] == "paid":
            return
        check(order["state"] == "pending", "Order unavailable", 409)
        post(db, order["owner"], order["cents"] * 10, "Prepaid usage", "card:" + order["id"])
        db.execute("UPDATE payments SET state='paid' WHERE id=?", (order["id"],))


def recognize(store: Store, work_id: str, order_id: str, signed: Path) -> str:
    """Pay only from pre-funded SIRI escrow under the original signed acceptance test."""
    from siri.exchange.siri_credits import SiriCreditsLedger
    from siri.exchange.value import Acceptance, Fund

    from .identity import admitted
    from .library import active

    cfg = store.cfg
    check(not cfg.trial, "No real rewards in trial")
    with store.db() as db:
        work = db.execute("SELECT * FROM work WHERE id=?", (work_id,)).fetchone()
        check(work and not work["settlement"], "Already settled or unknown delivery", 409)
    member = cfg.members.get(work["owner"])
    check(member and admitted(store, work["owner"]), "Member verification required", 403)
    if work["kind"] == "knowledge":
        check(work["output"] in {h for _, h in active(store).values()}, "Release withdrawn")
    ledger = SiriCreditsLedger(get_settings().resolved_database_url())
    terms = Fund.model_validate(ledger.receipt(order_id)["terms"])
    proof = Acceptance.model_validate_json(signed.read_bytes())
    check(
        terms.quote.order.provider == member and proof.delivery.output_sha256 == work["output"],
        "Signed delivery must match this contributor and result",
        403,
    )
    with store.db() as db:
        check(
            db.execute(
                "UPDATE work SET settlement=?,earnings=? WHERE id=? AND settlement IS NULL",
                (order_id, terms.quote.reward, work_id),
            ).rowcount,
            "Already paid",
            409,
        )
        # If a previous commit was interrupted, reconcile the same independently signed receipt.
        receipt = ledger.receipt(order_id)["receipt"]
        if not receipt:
            ledger.accept(order_id, proof)
        with create_session_factory(get_settings().resolved_database_url())() as session:
            row = session.get(SiriCreditEntryRecord, "pay:" + order_id)
            check(
                row
                and row.to_account_id == member
                and row.entry_kind == "VerifiedWorkEarnings"
                and row.signed_receipt_json == proof.model_dump()
                and check_evidence(session, row),
                "No verified settlement",
                409,
            )
    return str(terms.quote.reward)
