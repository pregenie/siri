"""Conclusive multi-node HTTP P2P synchronization & zero-worker phone submission tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.exchange.signed_commitments import SignedCommitmentStore
from siri.node.p2p import pull_and_sync_from_peer, push_records_to_peer
from siri.node.rehearsal import paired_client
from siri.node.server import create_node_app


def test_two_independent_nodes_http_p2p_sync_and_tamper_rejection(tmp_path: Path) -> None:
    db_a = f"sqlite:///{tmp_path / 'peer_a.db'}"
    db_b = f"sqlite:///{tmp_path / 'peer_b.db'}"
    db_c = f"sqlite:///{tmp_path / 'peer_c.db'}"

    alice = Ed25519KeyPair(key_id="alice")
    bob = Ed25519KeyPair(key_id="bob")
    carol = Ed25519KeyPair(key_id="carol")

    # Node A records a direct commitment + partial delivery receipt offline
    store_a = SignedCommitmentStore(db_a)
    store_a.register_capacity_slot(
        asset_id="shop-cnc-1",
        owner_id="alice",
        asset_kind="cnc_hours",
        unit="hours",
        total_available=100,
    )
    store_a.create_commitment(
        commitment_id="cnc-job-1",
        obligor_keypair=alice,
        beneficiary_keypair=bob,
        obligor_id="alice",
        beneficiary_id="bob",
        quantity=100,
        unit_label="cnc_hr",
        asset_id="shop-cnc-1",
    )
    store_a.record_delivery_receipt(
        receipt_id="rcpt-a1",
        commitment_id="cnc-job-1",
        beneficiary_keypair=bob,
        quantity=25,
    )

    # Simultaneously, Node B creates an independent offline commitment (zero fork on merge!)
    store_b = SignedCommitmentStore(db_b)
    store_b.create_commitment(
        commitment_id="solar-job-2",
        obligor_keypair=carol,
        beneficiary_keypair=bob,
        obligor_id="carol",
        beneficiary_id="bob",
        quantity=40,
        unit_label="kwh",
    )

    app_a = create_node_app(database_url=db_a)
    app_b = create_node_app(database_url=db_b)
    app_c = create_node_app(database_url=db_c)

    # Pull from Node A over HTTP into Node B -> CRDT merge combines both offline histories!
    with paired_client(app_a) as client_a:
        res = pull_and_sync_from_peer(
            local_store=store_b,
            peer_url="http://testserver",
            http_client=client_a,
        )
        assert res.synced_cleanly is True
        assert res.records_fetched == 2
        assert res.new_records_merged == 2
        assert res.local_audit.record_count == 3
        assert res.local_audit.open_obligations_exact == {
            "cnc-job-1": "75",
            "solar-job-2": "40",
        }
        # Push Node B's full merged set back to Node A -> identical state_fingerprint!
        pushed_a = push_records_to_peer(
            local_store=store_b,
            peer_url="http://testserver",
            http_client=client_a,
        )
        assert pushed_a["all_verified"] is True
        assert pushed_a["state_fingerprint"] == res.local_audit.state_fingerprint

        # Selective sovereign export: Alice only sees her own agreement
        alice_only = client_a.get("/api/p2p/records", params={"participant_id": "alice"}).json()
        assert alice_only["record_count"] == 2
        assert all(r["commitment_id"] == "cnc-job-1" for r in alice_only["records"])

    # Push from Node B over HTTP into independent Node C
    with paired_client(app_c) as client_c:
        pushed_c = push_records_to_peer(
            local_store=store_b,
            peer_url="http://testserver",
            http_client=client_c,
        )
        assert pushed_c["all_verified"] is True
        assert pushed_c["state_fingerprint"] == res.local_audit.state_fingerprint

        # Tampered record pushed over HTTP is rejected with HTTP 400!
        exported = [r.model_dump(mode="json") for r in store_a.export_records()]
        exported[0]["quantity_exact"] = "99999"
        bad = client_c.post("/api/p2p/sync", json={"records": exported})
        assert bad.status_code == 400

    # Zero-worker phone job submission persists in WaitingForCapacity
    with paired_client(app_b) as client_b:
        sub = client_b.post(
            "/api/pool/submit",
            json={
                "job_id": "phone-job-01",
                "submitter_id": "philip-iphone",
                "workload_class": "public_truth_eval",
                "units": ["u1", "u2", "u3"],
            },
        )
        assert sub.status_code == 200
        assert sub.json()["state"] == "WaitingForCapacity"
        check = client_b.get("/api/pool/jobs/phone-job-01")
        assert check.status_code == 200
        assert check.json()["total_leaf_units"] == 3


pytestmark = pytest.mark.usefixtures("signed_scenario")
