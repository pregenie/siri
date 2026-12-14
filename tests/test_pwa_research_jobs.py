"""Tests for Phone PWA Research Job Controls, Offline Queue UI, and JSON/CSV Exports."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from siri.node.export_pwa import export_github_pages_pwa
from siri.node.rehearsal import paired_client, witness_pairing
from siri.node.schema import DeviceConditionSnapshot
from siri.node.server import create_node_app
from siri.pool.schema import StandingPolicy, VerificationDecision
from siri.pool.worker import PoolCoordinatorClient, PoolWorker, WorkerConfig


def test_pwa_html_and_github_pages_bundle_include_research_job_and_offline_queue_controls(
    tmp_path: Path,
) -> None:
    """Verify both live server HTML and static GitHub Pages PWA include all phone job controls."""
    app = create_node_app(database_url=f"sqlite:///{tmp_path / 'pwa_jobs.db'}")
    with paired_client(app) as client:
        html = client.get("/classic.html").text

    required_markers = [
        "Research Jobs &amp; Offline Queue",
        'id="offlineQueueBadge"',
        'id="offlineQueueBox"',
        'id="poolJobId"',
        'id="poolWorkload"',
        'id="poolGoal"',
        'id="poolUnits"',
        'id="poolAutoPoll"',
        'id="poolJobsList"',
        "submitResearchJob()",
        "flushOfflineQueue()",
        "clearOfflineQueue()",
        "refreshPoolJobs()",
        "togglePoolAutoPoll()",
        "inspectPoolJob(",
        "cancelPoolJob(",
        "exportPoolJobJson(",
        "exportPoolJobCsv(",
        "siri_offline_jobs",
        "window.addEventListener('online', flushOfflineQueue)",
    ]
    for marker in required_markers:
        assert marker in html, f"Missing marker in live PWA HTML: {marker}"

    exported = export_github_pages_pwa(tmp_path / "gh_pages")
    static_html = (tmp_path / "gh_pages" / "classic.html").read_text(encoding="utf-8")
    assert "index.html" in exported.files_written
    for marker in required_markers:
        assert marker in static_html, f"Missing marker in static GitHub Pages HTML: {marker}"


def test_phone_end_to_end_submit_status_cancel_json_and_csv_export(tmp_path: Path) -> None:
    """Quarter-End Decision #1: submission, status, cancellation, results, JSON & CSV export."""
    db_url = f"sqlite:///{tmp_path / 'phone_q1.db'}"
    app = create_node_app(
        database_url=db_url,
        require_pairing_for_remote=True,
        host_node_id="home-host-1",
    )
    remote = {"X-SIRI-Remote-Client": "10.0.0.42"}

    with paired_client(app) as tc:
        # Pair phone via 6-char code
        ch = tc.post("/api/pair/create").json()
        code = ch["challenge_code"]
        tok = tc.post(
            "/api/pair/claim",
            headers=remote,
            json={"challenge_code": code, "phone_device_id": "iphone-devon"},
        ).json()["token"]
        witness_pairing(app, {"pairing_id": ch["pairing_id"], "token": tok})
        phone_headers = {**remote, "X-SIRI-Phone-Token": tok}

        # 1. Phone submits Job 1 with zero workers online
        sub1 = tc.post(
            "/api/pool/submit",
            headers=phone_headers,
            json={
                "job_id": "phone-pilot-1",
                "submitter_id": "devon",
                "origin_device_id": "iphone-devon",
                "workload_class": "public_truth_eval",
                "goal": "Verify 2 claims from phone",
                "units": ["c1", "c2"],
                "required_memory_gb": 2.0,
            },
        )
        assert sub1.status_code == 200
        assert sub1.json()["state"] == "WaitingForCapacity"

        # 2. Phone submits Job 2 and explicitly cancels it
        sub2 = tc.post(
            "/api/pool/submit",
            headers=phone_headers,
            json={
                "job_id": "phone-cancel-me",
                "submitter_id": "devon",
                "origin_device_id": "iphone-devon",
                "units": ["x1"],
            },
        )
        assert sub2.status_code == 200
        canc = tc.post(
            "/api/pool/jobs/phone-cancel-me/cancel",
            headers=phone_headers,
            json={"requester_id": "devon", "reason": "phone_user_cancelled"},
        )
        assert canc.status_code == 200
        assert canc.json()["state"] == "Cancelled"

        # 3. Two independent owners complete & verify Job 1
        def healthy() -> DeviceConditionSnapshot:
            return DeviceConditionSnapshot(
                is_idle=True, is_plugged_in=True, is_on_wifi=True, available_ram_gb=16.0
            )

        w1 = PoolWorker(
            config=WorkerConfig(
                device_id="peer-a",
                owner_id="owner-a",
                policy=StandingPolicy(require_verified_evidence=False),
                offered_memory_gb=8.0,
                max_concurrent_units=2,
                can_verify=False,
            ),
            client=PoolCoordinatorClient(
                coordinator_url="http://testserver", client=paired_client(app)
            ),
            unit_executor=lambda u, ctx: {"verdict": "supported", "unit": u.unit_id},
            condition_probe=healthy,
        )
        w2 = PoolWorker(
            config=WorkerConfig(
                device_id="peer-b",
                owner_id="owner-b",
                policy=StandingPolicy(require_verified_evidence=False),
                offered_memory_gb=4.0,
                max_concurrent_units=0,
                can_verify=True,
            ),
            client=PoolCoordinatorClient(
                coordinator_url="http://testserver", client=paired_client(app)
            ),
            unit_verifier=lambda u: VerificationDecision(
                accepted=True, observed_payload=u.submitted_result
            ),
            condition_probe=healthy,
        )
        w1.enroll()
        w2.enroll()
        w1.run_once()
        w2.run_once()

        # 4. Phone checks live jobs list, JSON export, and RFC 4180 CSV export
        jobs = tc.get("/api/pool/jobs", headers=phone_headers).json()
        states = {j["job_id"]: j["state"] for j in jobs}
        assert states["phone-pilot-1"] == "Completed"
        assert states["phone-cancel-me"] == "Cancelled"

        exp_json = tc.get("/api/pool/jobs/phone-pilot-1/export", headers=phone_headers).json()
        assert exp_json["status"]["verified_units"] == 2
        sha = exp_json["export_sha256"]

        exp_csv = tc.get("/api/pool/jobs/phone-pilot-1/export.csv", headers=phone_headers)
        assert exp_csv.status_code == 200
        assert "text/csv" in exp_csv.headers["content-type"]
        assert 'filename="siri-job-phone-pilot-1.csv"' in exp_csv.headers["content-disposition"]

        rows = list(csv.DictReader(io.StringIO(exp_csv.text)))
        assert len(rows) == 2
        assert all(r["state"] == "Verified" for r in rows)
        assert all(r["verified_by_owner_id"] == "owner-b" for r in rows)
        assert all(r["export_sha256"] == sha for r in rows)
        parsed = json.loads(rows[0]["accepted_result_json"])
        assert parsed["verdict"] == "supported"

        # 404 for unknown job CSV export
        assert tc.get("/api/pool/jobs/does-not-exist/export.csv").status_code == 404
