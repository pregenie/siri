"""Run the real HTTP pilot with two local MLX processes and disposable coordinator state.

Both roles are on this machine. Logical worker IDs are only for protocol testing.
No existing enrollment, active baseline or phone service is used.
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import uvicorn

from siri.node.server import create_node_app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--claims", type=int, default=4, choices=range(1, 101))
    parser.add_argument("--adapter", type=Path)
    args = parser.parse_args()
    cli = str(Path(sys.executable).parent / "siri")
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        db = f"sqlite:///{tmp}/pilot.db"
        app = create_node_app(database_url=db, host_node_id="local-rehearsal", bind_port=port)
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        env = dict(
            os.environ,
            SIRI_DATABASE_URL=db,
            HF_HUB_OFFLINE="1",
            SIRI_ARTIFACTS_DIR=str(Path("artifacts/qualification").resolve()),
        )
        processes: list[subprocess.Popen[bytes]] = []
        try:
            for role in ("compute", "verifier"):
                worker = [
                    cli,
                    "pool",
                    "worker",
                    "--coordinator-url",
                    url,
                    "--backend",
                    "mlx",
                    "--owner-id",
                    "local-test-" + role,
                    "--device-id",
                    "same-host-" + role,
                    "--role",
                    role,
                    "--no-enforce-idle",
                    "--poll-interval-s",
                    "0.1",
                ]
                if args.adapter:
                    worker.extend(["--adapter-path", str(args.adapter)])
                processes.append(subprocess.Popen(worker, env=env))
            subprocess.run(
                [
                    cli,
                    "pool",
                    "wan-pilot",
                    "--coordinator-url",
                    url,
                    "--max-claims",
                    str(args.claims),
                    "--single-machine",
                    "--stages",
                    "local_mlx",
                    "--signer-id",
                    "single-host-rehearsal",
                    "--stage-timeout-s",
                    "180",
                ],
                env=env,
                check=True,
                timeout=260,
            )
        finally:
            for proc in processes:
                proc.terminate()
                proc.wait(timeout=10)
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == "__main__":
    main()
