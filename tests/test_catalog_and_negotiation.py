"""Tests for Published Catalog, Guided Negotiation FSM, Value Dashboard & 4-Tab PWA."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from siri.crypto_gate.exclusion import ProvenExclusionRegistry
from siri.crypto_gate.schema import TruthObservation
from siri.exchange.catalog import check_negotiation_fsm_spec
from siri.node.server import create_node_app


def test_guided_negotiation_fsm_formal_proof() -> None:
    formal = check_negotiation_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True


def test_member_value_dashboard_catalog_guided_negotiation_and_exclusions(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'catalog_neg.db'}"
    web_app = create_node_app(database_url=db_url)

    with TestClient(web_app) as client:
        # 1. Clean 4-tab plain-language PWA HTML check
        html = client.get("/").text
        assert "My Value" in html
        assert "Use My Credits" in html
        assert "Negotiate &amp; Agree" in html
        assert "My Device" in html
        assert "Technical Proof" in html

        # 2. Seed town catalog (Marcus weld 15/job, Elena wheat 1/kg, Priya solar 1/2 per kWh)
        assert client.post("/api/catalog/seed-demo").status_code == 200

        # 3. Marcus locks 100 shop credits, funds job escrow, Devon earns 18 SIRI Credits
        assert (
            client.post(
                "/api/exchange/assets",
                json={
                    "asset_id": "shop-1",
                    "owner_id": "marcus",
                    "asset_kind": "shop",
                    "unit": "pc",
                    "total_available": "100",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/credits/lock-backing",
                json={
                    "entry_id": "lb-1",
                    "asset_id": "shop-1",
                    "member_id": "marcus",
                    "credits": "100",
                    "verifier_id": "sam",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/credits/fund-escrow",
                json={
                    "entry_id": "fe-1",
                    "job_id": "j-town",
                    "requester_id": "marcus",
                    "credits": "30",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/credits/record-work",
                json={
                    "entry_id": "cpu-12",
                    "job_id": "j-town",
                    "worker_owner_id": "devon",
                    "resource_kind": "cpu_hours",
                    "work_units": "12",
                    "credits_per_work_unit": "1",
                    "verifier_id": "sam",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/credits/record-work",
                json={
                    "entry_id": "sto-6",
                    "job_id": "j-town",
                    "worker_owner_id": "devon",
                    "resource_kind": "storage_gb_hours",
                    "work_units": "6",
                    "credits_per_work_unit": "1",
                    "verifier_id": "rosa",
                },
            ).status_code
            == 200
        )

        # 4. Devon immediately sees value created AND exact affordable local offers!
        dash = client.get("/api/value/dashboard/devon").json()
        assert dash["savings_balance_display"] == "18"
        assert dash["earned_compute_display"] == "12"
        assert dash["earned_storage_display"] == "6"
        assert len(dash["affordable_offers"]) == 3
        solar = next(o for o in dash["affordable_offers"] if o["offer_id"] == "offer-priya-solar")
        assert solar["max_affordable_units_display"] == "36"

        # 5. Guided Negotiation: Devon proposes 12 -> Marcus counters 15 (cannot self-accept)
        # -> Devon accepts & pays cleanly from savings (0% interest, conserved 1:1)!
        assert (
            client.post(
                "/api/negotiations",
                json={
                    "negotiation_id": "neg-weld-1",
                    "offer_id": "offer-marcus-weld",
                    "buyer_id": "devon",
                    "provider_id": "marcus",
                    "physical_unit_label": "repair job",
                    "physical_units": "1",
                    "credits_total": "12",
                    "interest_rate": 0.05,
                },
            ).status_code
            == 400
        )
        prop = client.post(
            "/api/negotiations",
            json={
                "negotiation_id": "neg-weld-1",
                "offer_id": "offer-marcus-weld",
                "buyer_id": "devon",
                "provider_id": "marcus",
                "physical_unit_label": "repair job",
                "physical_units": "1",
                "credits_total": "12",
                "message": "Can we weld my bike frame for 12 Credits?",
            },
        )
        assert prop.status_code == 200 and prop.json()["state"] == "Proposed"

        cnt = client.post(
            "/api/negotiations/neg-weld-1/counter",
            json={
                "actor_id": "marcus",
                "physical_units": "1",
                "credits_total": "15",
                "message": "15 Credits covers weld rod and wheel alignment.",
            },
        )
        assert cnt.status_code == 200
        assert cnt.json()["state"] == "Countered"
        assert "0% interest" in cnt.json()["plain_english_summary"]

        # Unilateral self-acceptance mechanically blocked!
        assert (
            client.post(
                "/api/negotiations/neg-weld-1/accept",
                json={"accepting_actor_id": "marcus", "settlement_mode": "spend_credits"},
            ).status_code
            == 400
        )

        # Devon accepts -> atomically pays 15 Credits, decrements catalog stock 5 -> 4!
        acc = client.post(
            "/api/negotiations/neg-weld-1/accept",
            json={"accepting_actor_id": "devon", "settlement_mode": "spend_credits"},
        )
        assert acc.status_code == 200 and acc.json()["state"] == "Settled"

        dash_after = client.get("/api/value/dashboard/devon").json()
        assert dash_after["savings_balance_display"] == "3"
        weld = next(o for o in dash_after["all_offers"] if o["offer_id"] == "offer-marcus-weld")
        assert weld["available_units_display"] == "4"
        assert weld["can_afford_now"] is False
        assert client.get("/api/credits/audit").json()["strict_conservation_holds"] is True

        # 6. Proven excluded bank CANNOT publish offers or start negotiations (HTTP 403)
        t0 = datetime.now(tz=UTC)
        ProvenExclusionRegistry(db_url).record_proven_exclusion(
            exclusion_id="ex-bank-cat",
            actor_id="mega-bank",
            actor_category="bank",
            violation_kind="fractional_unbacked_issuance",
            corroborating_observations=[
                TruthObservation(
                    observation_id="o1",
                    origin_source_id="a1",
                    observed_at=t0 - timedelta(seconds=5),
                    supports_claim=True,
                ),
                TruthObservation(
                    observation_id="o2",
                    origin_source_id="a2",
                    observed_at=t0 - timedelta(seconds=5),
                    supports_claim=True,
                ),
            ],
        )
        assert (
            client.post(
                "/api/catalog/offers",
                json={
                    "offer_id": "bad-bank-off",
                    "provider_id": "mega-bank",
                    "title": "Loan",
                    "physical_unit_label": "usd",
                    "credits_per_unit": "1",
                    "available_units": "100",
                },
            ).status_code
            == 403
        )
