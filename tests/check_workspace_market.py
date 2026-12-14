"""Browser and terminal acceptance using disposable fixtures only."""

import json
import os
import socket
import subprocess
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

import uvicorn
from test_workspace_exchange import Market
from typer.testing import CliRunner

from siri.cli import app
from siri.identity import vault
from siri.identity.records import Data
from siri.node.server import create_node_app

PASSWORD = "test ledger browser passphrase"


def run(tmp: Path) -> None:
    market = Market(tmp)
    market.admit_devices()
    for member in ("marcus", "devon"):
        vault.write(
            tmp / member / "device.json", vault.seal(market.users[member], PASSWORD, "device")
        )

    def statement() -> Data:
        with (
            patch.dict(os.environ, {"SIRI_DATABASE_URL": market.url}),
            patch("siri.identity.cli.getpass", return_value=PASSWORD),
        ):
            result = CliRunner().invoke(app, ["credits", "show", "--home", str(tmp / "devon")])
            assert result.exit_code == 0, result.output
            return dict(json.loads(result.output))

    before = statement()
    assert (before["available"], before["pending"], before["personal_escrow"]) == ("18", "2", "0")
    assert {(x["resource"], x["delta"]) for x in before["lines"]} == {
        ("compute", "12"),
        ("storage", "6"),
    }
    # Only this in-memory test app has a checkout-enabled command service.
    with patch("siri.identity.service.Commands", return_value=market.c):
        node = create_node_app(database_url=market.url)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
        server = uvicorn.Server(uvicorn.Config(node, access_log=False, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(120):
                if server.started:
                    break
                thread.join(0.1)
            assert server.started
            subprocess.run(
                ["node", "tests/workspace/market.cjs"],
                env={
                    **os.environ,
                    "SIRI_TEMPORARY_DB": "yes",
                    "SIRI_TEST_ORIGIN": url,
                    "SIRI_ENCRYPTED_FIXTURES": str(tmp),
                },
                check=True,
                timeout=120,
            )
        finally:
            server.should_exit = True
            thread.join(10)
    after = statement()
    assert after["available"] == "3" and after["pending"] == "2"
    assert market.run("marcus", "statement")["available"] == "15"
    assert market.run("marcus", "market")["listings"][0]["left"] == "4"
    audit = market.t.ledger.audit_conservation()
    assert audit.strict_conservation_holds and audit.total_escrow_balances_exact == "82"
    print("CLI, HTTP, browser, stock and conservation agree")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory))
