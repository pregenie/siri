"""Manual live check using fixed public examples, disposable signed accounts and test approvals."""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from network_fixtures import verify_fixture

from siri.crypto_gate.rehearsal import Simulation
from siri.identity import vault
from siri.identity.records import READ, Denied
from siri.identity.service import Commands, signed_request
from siri.node.network import fingerprint
from siri.workspace.research import ENGINES

EXAMPLES = (
    ("wiby", "astronomy"),
    ("web", "USDA FoodData Central foods"),
    ("wiki", "class scheduling"),
    ("url", "https://fdc.nal.usda.gov/api-guide/"),
    ("food", "oats"),
    ("papers", "oat fiber"),
    ("crossref", "classroom scheduling methods"),
)


def run(home: Path) -> None:
    url = f"sqlite:///{home}/disposable.db"
    c = Commands(url)
    sim = Simulation()
    a = vault.create("Research test", c.ledger)
    key = vault.key(a["device"]).public_key_hex
    scopes = READ + ["inputs.send", "research.read"]
    a = vault.advance(a, {key: vault.grant("Test", scopes, c.ledger)})
    verify_fixture(url, "workspace", c.ledger, key, sim)
    sid = c.execute(signed_request(a, c.ledger, "unlock", {}), via_node=True)["session"]
    location = home / "sessions"
    os.environ["SIRI_NETWORK_SESSIONS"] = str(location)
    os.environ["SIRI_NETWORK_TRUST_DB"] = url
    os.environ.pop("SIRI_FDC_KEY", None)
    passed = set()
    try:
        for kind, query in EXAMPLES:
            origin = "https://" + str(urlsplit(ENGINES.get(kind, query)).hostname)
            secret = secrets.token_hex(32)
            verify_fixture(url, "service", origin, fingerprint(secret), sim)
            location.write_text(
                json.dumps({origin: {"service": secret, "expires": int(time.time()) + 60}})
            )
            location.chmod(0o600)
            args = {"kind": kind, "query": query}
            try:
                result = c.execute(
                    signed_request(a, c.ledger, "investigate", args, sid=sid), via_node=True
                )
            except Denied as e:
                print(kind, str(e), flush=True)
                continue
            rows = result["results"]
            assert all(r["url"].startswith("https://") and r["title"] for r in rows)
            assert result["retrieved"] and any(r["text"].strip() for r in rows)
            dated = sum(bool(r["published"]) for r in rows)
            if kind in {"papers", "crossref", "food"}:
                assert dated
            if kind == "food":
                assert any("Protein" in r["text"] for r in rows)
            print(kind, len(rows), "records,", dated, "publication dates", flush=True)
            passed.add(kind)
    finally:
        c.execute(signed_request(a, c.ledger, "lock", {}, sid=sid), via_node=True)
    assert {"url", "food"} <= passed
    assert {"wiby", "web"} & passed
    assert {"papers", "crossref"} & passed


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp))
