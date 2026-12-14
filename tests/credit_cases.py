"""Synthetic signed community receipts used only in temporary test nodes."""

import time
from datetime import UTC, datetime
from unittest.mock import patch

from fastapi.testclient import TestClient

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.exchange.siri_credits import SiriCreditsLedger
from siri.exchange.value import (
    Acceptance,
    Attestation,
    Backing,
    Delivery,
    Fund,
    Order,
    Quote,
    Usage,
    digest,
)


class Town:
    def __init__(self, url: str) -> None:
        self.ledger = SiriCreditsLedger(url)
        self.keys = {
            m: Ed25519KeyPair(key_id=m)
            for m in ("marcus", "devon", "sam", "rosa", "learner", "meter")
        }
        for m, k in self.keys.items():
            self.ledger.pin(
                m,
                k.public_key_hex,
                "health_reviewer"
                if m == "rosa"
                else "reviewer"
                if m == "sam"
                else "meter"
                if m == "meter"
                else "member",
            )

    def backing(self, unit: str = "kWh", qty: str = "100", entry: str = "issue") -> Attestation:
        b = Backing(
            action="lock",
            entry_id=entry,
            asset_id="solar",
            member_id="marcus",
            reviewer="sam",
            asset_kind="electricity",
            unit=unit,
            quantity=qty,
            evidence_sha256=digest({"reading": entry}),
        )
        return self.sign_backing(b)

    def sign_backing(self, b: Backing) -> Attestation:
        return Attestation(
            backing=b,
            signatures=[
                self.keys[m].sign_payload(b.model_dump()) for m in (b.member_id, b.reviewer)
            ],
        )

    def start(self, unit: str = "kWh", qty: str = "100") -> None:
        self.ledger.register_backing_capacity(
            asset_id="solar",
            owner_id="marcus",
            asset_kind="electricity",
            unit=unit,
            total_available=qty,
        )
        self.ledger.apply_backing(self.backing(unit, qty))

    def order(
        self, tag: str = "one", service: str = "community", purpose: str = "knowledge", qty: int = 1
    ) -> Order:
        return Order(
            order_id=tag,
            sponsor="marcus",
            provider="devon",
            reviewer="sam",
            beneficiary="learner",
            purpose=purpose,
            service=service,
            quantity=qty,
            need_sha256=digest({"need": tag}),
            acceptance_sha256=digest({"test": tag}),
        )

    def terms(self, q: Quote) -> Fund:
        o = q.order
        return Fund(
            quote=q,
            signatures=[
                self.keys[m].sign_payload(q.model_dump())
                for m in sorted({o.provider, o.sponsor, o.beneficiary})
            ],
        )

    def delivery(self, q: Quote) -> Delivery:
        o = q.order
        community = o.service == "community"
        return Delivery(
            action="accept",
            quote_sha256=digest(q.model_dump()),
            metric=q.metric,
            quantity=o.quantity,
            output_sha256=digest({"output": o.order_id}),
            evidence_sha256=digest({"test result": o.order_id}),
            ai_assistance_sha256=digest({"trace": o.order_id}) if community else None,
            before=0 if community else None,
            after=1 if community else None,
        )

    def accept(self, q: Quote, d: Delivery) -> Acceptance:
        o = q.order
        return Acceptance(
            delivery=d,
            signatures=[
                self.keys[m].sign_payload(d.model_dump())
                for m in [o.provider, o.reviewer, o.beneficiary] + (["meter"] if d.meter else [])
            ],
        )

    def earn(self, client: TestClient) -> None:
        assert (
            client.post(
                "/api/exchange/assets",
                json={
                    "asset_id": "solar",
                    "owner_id": "marcus",
                    "asset_kind": "electricity",
                    "unit": "kWh",
                    "total_available": "100",
                },
            ).status_code
            == 200
        )
        assert (
            client.post("/api/credits/lock-backing", json=self.backing().model_dump()).status_code
            == 200
        )
        for order in [self.order(), self.order("files", "storage", qty=6000)]:
            q = Quote.model_validate(
                client.post("/api/credits/quote", json=order.model_dump()).json()
            )
            t = int(time.time() * 1000) - 3601000
            with patch(
                "siri.exchange.settlement.utc_now",
                return_value=datetime.fromtimestamp(t / 1000, UTC),
            ):
                assert (
                    client.post(
                        "/api/credits/fund-escrow", json=self.terms(q).model_dump()
                    ).status_code
                    == 200
                )
            d = self.delivery(q)
            if order.service == "storage":
                d = d.model_copy(
                    update={
                        "usage": Usage(
                            started_ms=t, ended_ms=t + 3600000, bytes_served=6000 * 10**9
                        )
                    }
                )
            r = client.post(
                f"/api/credits/orders/{order.order_id}/accept", json=self.accept(q, d).model_dump()
            )
            assert r.status_code == 200, r.text
