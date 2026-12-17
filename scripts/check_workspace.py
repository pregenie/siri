"""Launch isolated browser tests against a disposable node and an exported static bundle."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uvicorn

from siri.node.export_pwa import export_github_pages_pwa
from siri.node.server import create_node_app


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def run(directory: Path, script: str, offline: bool) -> None:
    loopback = "127.0.0.1"
    with socket.socket() as sock:
        if offline:
            folder = directory / "public"
            export_github_pages_pwa(folder)
            http = ThreadingHTTPServer((loopback, 0), partial(Quiet, directory=str(folder)))
            port = http.server_port
            thread = threading.Thread(target=http.serve_forever, daemon=True)
        else:
            sock.bind((loopback, 0))
            port = sock.getsockname()[1]
            app = create_node_app(database_url=f"sqlite:///{directory}/fixture.db")
            server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            if not offline:
                for _ in range(150):
                    if server.started:
                        break
                    if not thread.is_alive():
                        raise RuntimeError("Node failed before startup")
                    thread.join(0.1)
                if not server.started:
                    raise RuntimeError("Node startup timed out")
            env = {
                **os.environ,
                "SIRI_TEMPORARY_DB": "yes",
                "SIRI_FIXTURE_ROOT": str(directory),
                "SIRI_TEST_PYTHON": sys.executable,
                "SIRI_TEST_ORIGIN": f"http://{loopback}:{port}/",
                "SIRI_TEST_OFFLINE": "1" if offline else "",
            }
            engines = (
                ["chromium", "firefox", "webkit"]
                if script == "browser" and not env.get("BROWSER") and not offline
                else [env.get("BROWSER", "")]
            )
            for engine in engines:
                if not offline and script in {"browser", "pairing", "messages"}:
                    # Prepare synthetic witnesses only for requests explicitly approved
                    # by this disposable browser test. No test API is added to the node.
                    import json
                    import time

                    from siri.crypto_gate import participation as gate
                    from siri.crypto_gate.primitives import Ed25519KeyPair
                    from siri.crypto_gate.rehearsal import Simulation
                    from siri.node.network import admit, connection_terms

                    if not hasattr(app.state, "fixture_sim"):
                        app.state.fixture_sim = Simulation()
                        with app.state.pairing._session_factory.begin() as db:
                            app.state.fixture_sim.bootstrap(db)
                    marker = directory / "verify.json"
                    if marker.exists():
                        marker.unlink()
                    process = subprocess.Popen(
                        ["node", f"tests/workspace/{script}.cjs"], env={**env, "BROWSER": engine}
                    )
                    try:
                        deadline = time.monotonic() + 300
                        while process.poll() is None and time.monotonic() < deadline:
                            if marker.exists():
                                ledger, device = json.loads(marker.read_text())
                                actor = "demo-" + device[:12]
                                with app.state.pairing._session_factory.begin() as db:
                                    sim = app.state.fixture_sim
                                    sim.join(db, actor, Ed25519KeyPair(actor))
                                    terms = connection_terms("workspace", ledger, device)
                                    sim.supply(
                                        db,
                                        gate.intent_for(
                                            db, "connect", "network/workspace", {actor: None}, terms
                                        ),
                                    )
                                    admit(db, actor, terms)
                                marker.unlink()
                            time.sleep(0.05)
                        if process.wait(timeout=2):
                            raise RuntimeError("Browser verification failed")
                    finally:
                        if process.poll() is None:
                            process.terminate()
                            process.wait(timeout=10)
                else:
                    subprocess.run(
                        ["node", f"tests/workspace/{script}.cjs"], env=env, check=True, timeout=300
                    )
        finally:
            if offline:
                http.shutdown()
                http.server_close()
            else:
                server.should_exit = True
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("Test server did not stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["node", "offline", "both"], default="both")
    parser.add_argument(
        "--script",
        choices=[
            "browser",
            "lifecycle",
            "pairing",
            "ai",
            "guide",
            "local",
            "messages",
            "capabilities",
            "followup",
            "investigations",
            "journeys",
        ],
        default="browser",
    )
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        if options.mode != "offline":
            run(Path(temp), options.script, False)
        if options.mode != "node":
            run(Path(temp), options.script, True)
