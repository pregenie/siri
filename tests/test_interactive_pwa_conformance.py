"""Independent state-machine & results-based conformance tests for interactive PWA API."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from siri.node.export_pwa import export_github_pages_pwa
from siri.node.rehearsal import paired_client, witness_pairing
from siri.node.server import create_node_app
from siri.node.ui_conformance import (
    IndependentWorkspaceVerifier,
    check_interactive_workspace_fsm_spec,
)


def test_interactive_workspace_formal_fsm_proof() -> None:
    formal = check_interactive_workspace_fsm_spec()
    assert formal.all_invariants_hold is True
    assert formal.deadlock_free is True


def test_independent_results_based_conformance_across_exchange_exclusion_and_recovery(
    tmp_path: Path,
) -> None:
    """Runs real user actions through the PWA HTTP API and verifies persisted ground-truth
    results independently from raw SQLite tables (never trusting HTTP responses alone)."""
    db_url = f"sqlite:///{tmp_path / 'interactive_pwa.db'}"
    web_app = create_node_app(
        isolated_fixture=True,
        database_url=db_url,
        require_pairing_for_remote=True,
        host_node_id="town-node-1",
    )
    remote_headers = {"X-SIRI-Remote-Client": "192.168.1.77"}

    with TestClient(web_app, base_url="https://testserver") as client:
        # Verify mobile PWA HTML includes all interactive cards & static GitHub Pages export works
        html = client.get("/classic.html").text
        assert "Equitable Exchange (Commitments, Receipts" in html
        assert "Proven Exclusions (Zero Bank / Gov Exemptions)" in html
        assert "Non-Custodial Backup &amp; Device Recovery Kit" in html

        export_res = export_github_pages_pwa(tmp_path / "gh_pages_out")
        assert "index.html" in export_res.files_written
        assert "Non-Custodial Backup" in (tmp_path / "gh_pages_out" / "classic.html").read_text(
            encoding="utf-8"
        )

        # Remote unpaired phone is mechanically blocked (HTTP 401) across ALL mutating endpoints
        assert (
            client.post(
                "/api/exchange/assets",
                headers=remote_headers,
                json={
                    "asset_id": "a1",
                    "owner_id": "elena",
                    "asset_kind": "grain",
                    "unit": "kg",
                    "total_available": "100",
                },
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/exclusions",
                headers=remote_headers,
                json={
                    "exclusion_id": "e1",
                    "actor_id": "x",
                    "violation_kind": "usury_or_interest_attempt",
                    "corroborating_origins": ["a", "b"],
                },
            ).status_code
            == 401
        )

        # Host issues pairing code -> phone pairs cleanly
        ch = paired_client(web_app).post("/api/pair/create").json()
        code, code_id = ch["challenge_code"], ch["pairing_id"]
        token = client.post(
            "/api/pair/claim",
            headers=remote_headers,
            json={"challenge_code": code, "phone_device_id": "elena-iphone"},
        ).json()["token"]
        witness_pairing(web_app, {"pairing_id": code_id, "token": token})
        phone_headers = {**remote_headers, "X-SIRI-Phone-Token": token}

        # 1. Opt in node via phone
        opt = client.post(
            "/api/opt-in",
            headers=phone_headers,
            json={
                "owner_id": "elena",
                "node_id": "town-node-1",
                "max_ram_gb": 8.0,
                "max_disk_gb": 10.0,
            },
        )
        assert opt.status_code == 200 and opt.json()["state"] == "Ready"

        # 2. Register 500 kg asset -> 40 kg commitment -> 20 kg receipt -> 20 kg offset
        assert (
            client.post(
                "/api/exchange/assets",
                headers=phone_headers,
                json={
                    "asset_id": "grain-lot-1",
                    "owner_id": "elena",
                    "asset_kind": "grade_a_wheat",
                    "unit": "kg",
                    "total_available": "500",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/exchange/commitments",
                headers=phone_headers,
                json={
                    "commitment_id": "cm-1",
                    "asset_id": "grain-lot-1",
                    "obligor_id": "elena",
                    "beneficiary_id": "marcus",
                    "quantity": "40",
                    "unit_label": "kg",
                    "fallback_terms": "Elena sorter 160 kg/hr",
                },
            ).status_code
            == 200
        )

        # Forbidden ops rejected (usury, untranched Tier 3, over-delivery)
        assert (
            client.post(
                "/api/exchange/commitments",
                headers=phone_headers,
                json={
                    "commitment_id": "cm-bad-usury",
                    "obligor_id": "elena",
                    "beneficiary_id": "marcus",
                    "quantity": "10",
                    "unit_label": "kg",
                    "interest_rate": 0.05,
                },
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/exchange/commitments",
                headers=phone_headers,
                json={
                    "commitment_id": "cm-bad-tier3",
                    "asset_id": "grain-lot-1",
                    "obligor_id": "elena",
                    "beneficiary_id": "marcus",
                    "quantity": "400",
                    "unit_label": "kg",
                    "tranche_count": 1,
                },
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/exchange/receipts",
                headers=phone_headers,
                json={
                    "receipt_id": "r-over",
                    "commitment_id": "cm-1",
                    "beneficiary_id": "marcus",
                    "quantity": "45",
                },
            ).status_code
            == 400
        )

        # Partial receipt (20 kg) + 3-way offset (20 kg) settles cm-1 cleanly to 0!
        assert (
            client.post(
                "/api/exchange/receipts",
                headers=phone_headers,
                json={
                    "receipt_id": "r-20",
                    "commitment_id": "cm-1",
                    "beneficiary_id": "marcus",
                    "quantity": "20",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/exchange/offsets",
                headers=phone_headers,
                json={
                    "offset_id": "off-20",
                    "commitment_id": "cm-1",
                    "obligor_id": "elena",
                    "beneficiary_id": "marcus",
                    "new_beneficiary_id": "priya",
                    "quantity": "20",
                },
            ).status_code
            == 200
        )

        # 3. Proven Exclusions: rumor & AI-only blocked; 2-origin bank exclusion sticks
        assert (
            client.post(
                "/api/exclusions",
                headers=phone_headers,
                json={
                    "exclusion_id": "ex-rumor",
                    "actor_id": "honest-bob",
                    "violation_kind": "fabricated_or_sybil_evidence",
                    "corroborating_origins": ["only-one"],
                    "ai_only_origins": ["llm-bot"],
                },
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/exclusions",
                headers=phone_headers,
                json={
                    "exclusion_id": "ex-bank-exempt",
                    "actor_id": "mega-bank",
                    "actor_category": "bank",
                    "violation_kind": "fractional_unbacked_issuance",
                    "corroborating_origins": ["auditor-1", "auditor-2"],
                    "exempt_institutional_authority": True,
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/exclusions",
                headers=phone_headers,
                json={
                    "exclusion_id": "ex-bank-1",
                    "actor_id": "mega-bank",
                    "actor_category": "bank",
                    "violation_kind": "fractional_unbacked_issuance",
                    "corroborating_origins": ["auditor-1", "auditor-2"],
                },
            ).status_code
            == 200
        )
        assert len(client.get("/api/exclusions").json()) == 1

        # Proven excluded bank is barred EVEN from a 1 kg Tier-0 trade via UI!
        assert (
            client.post(
                "/api/exchange/commitments",
                headers=phone_headers,
                json={
                    "commitment_id": "cm-bank-try",
                    "obligor_id": "mega-bank",
                    "beneficiary_id": "elena",
                    "quantity": "1",
                    "unit_label": "kg",
                    "is_simultaneous_or_prepaid": True,
                },
            ).status_code
            == 403
        )

        # 4. Non-Custodial Recovery Kit export, wrong-passphrase rejection & key rotation/revocation
        kit_res = client.post(
            "/api/recovery/export",
            headers=phone_headers,
            json={
                "node_id": "town-node-1",
                "owner_id": "elena",
                "passphrase": "sovereign-backup-pass",
            },
        )
        assert kit_res.status_code == 200
        kit = kit_res.json()
        old_pubkey = kit["public_key_hex"]

        # Wrong passphrase rejected (HTTP 401)
        assert (
            client.post(
                "/api/recovery/verify-restore",
                headers=phone_headers,
                json={"kit": kit, "passphrase": "wrong-passphrase-000"},
            ).status_code
            == 401
        )
        # Valid restore + lost-key rotation succeeds and revokes old key
        rot = client.post(
            "/api/recovery/verify-restore",
            headers=phone_headers,
            json={
                "kit": kit,
                "passphrase": "sovereign-backup-pass",
                "rotate_and_revoke_old_key": True,
            },
        )
        assert rot.status_code == 200 and rot.json()["rotated"] is True

    # 5. INDEPENDENT RESULTS-BASED VERIFICATION (separate DB connection, never trusts HTTP replies)
    verifier = IndependentWorkspaceVerifier(
        database_url=db_url, verifier_id="independent-results-auditor"
    )
    report = verifier.verify_expected_results(
        expected_settled_commitments=1,
        expected_open_commitments=0,
        must_be_excluded_actor="mega-bank",
        rotated_node_id="town-node-1",
        revoked_old_pubkey_hex=old_pubkey,
    )
    assert report.all_passed is True, report.model_dump_json(indent=2)
    assert len(report.checks) == 5


pytestmark = pytest.mark.usefixtures("signed_scenario")
