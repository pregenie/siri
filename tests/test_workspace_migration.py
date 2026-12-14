"""Legacy records retain their original account and signatures across repeated upgrades."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_workspace_exchange import Market

from siri.identity.records import Denied
from siri.storage.models import HistoricalCreditAccount, HistoricalCreditEntry


def test_upgrade_twice_no_alias_claim_and_checkpoint_rejection(tmp_path: Path) -> None:
    m = Market(tmp_path)
    with m.c.factory.begin() as db:
        for who in ("devon", "unproven"):
            db.add(
                HistoricalCreditAccount(
                    account_id=who, account_kind="member_savings", balance_exact="9"
                )
            )
            db.add(
                HistoricalCreditEntry(
                    entry_id=who,
                    entry_kind="LockRealBacking",
                    to_account_id=who,
                    resource_kind="storage",
                    credits_exact="9",
                    verifier_id="archive",
                    receipt_sha256="0" * 64,
                    signed_receipt_json={"opaque": "verbatim"},
                )
            )
    checkpoint = tmp_path / "checkpoint.db"
    tool = [
        sys.executable,
        "scripts/workspace_audit.py",
        str(tmp_path / "test.db"),
        str(checkpoint),
    ]
    baseline = json.loads(subprocess.check_output(tool))
    assert baseline["upgrade_passes"] == 2 and baseline["failed_ddl_rolled_back"]
    assert baseline["before"] == baseline["after"]
    assert json.loads(subprocess.check_output([*tool, "--compare"]))["checkpoint_matches"]
    assert m.run("devon", "statement")["available"] == "18"
    with pytest.raises(Denied):
        m.run("devon", "link", member="unproven")
    with pytest.raises(Denied):
        m.run("devon", "statement", member="unproven")
    m.c.execute(m.prepare())
    result = subprocess.run([*tool, "--compare"], check=False, capture_output=True)
    assert result.returncode == 5
    status = json.loads(result.stdout)
    assert status["retain_current"] and status["mode"] == "read-only"
    assert not status["checkpoint_matches"]
    with m.c.factory() as db:
        account = db.get(HistoricalCreditAccount, "unproven")
        entry = db.get(HistoricalCreditEntry, "devon")
        assert account is not None and account.balance_exact == "9"
        assert entry is not None and entry.signed_receipt_json == {"opaque": "verbatim"}
    assert m.run("devon", "statement")["available"] == "3"
