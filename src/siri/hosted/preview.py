"""Single-process Sifris Public preview with a private, supervised inference server."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import signal
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import uvicorn

from .service import create_app
from .store import PREVIEW_ENGINE, Model, Settings

WEIGHTS = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
ALIAS = "qwen2.5-1.5b"


def settings(origin: str, directory: Path) -> Settings:
    return Settings(
        origin=origin,
        directory=str(directory),
        preview=True,
        max_parallel=1,
        models=[
            Model(
                name=ALIAS,
                model=ALIAS,
                label="Qwen2.5 1.5B Instruct",
                revision="91cad51170dc · Q4_K_M",
                license="Apache-2.0",
                kind="hosted",
                engine="compatible",
                origin=PREVIEW_ENGINE,
                price=0,
                output_tokens=256,
            )
        ],
    )


async def serve(cfg: Settings, binary: Path, weights: Path, port: int, host: str) -> None:
    with weights.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != WEIGHTS:
            raise ValueError("Unexpected preview model checksum")
    app = create_app(cfg)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=host,
            port=port,
            proxy_headers=False,
            access_log=False,
            server_header=False,
            timeout_graceful_shutdown=95,
        )
    )
    # Never send a question to a process already occupying the private port.
    engine_port = urlsplit(PREVIEW_ENGINE).port
    assert engine_port is not None
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", engine_port))
    # Uvicorn restores and re-raises the termination signal after graceful shutdown.
    # Let the finally block reap the private engine, including during warm-up.
    signal.signal(signal.SIGTERM, lambda *_: setattr(server, "should_exit", True))
    process = subprocess.Popen(
        [
            str(binary.resolve()),
            "--model",
            str(weights.resolve()),
            "--alias",
            ALIAS,
            "--host",
            "127.0.0.1",
            "--port",
            str(engine_port),
            "--offline",
            "--no-webui",
            "--no-agent",
            "--no-cache-prompt",
            "--no-cache-idle-slots",
            "--no-slots",
            "--log-disable",
            "--parallel",
            "1",
            "--ctx-size",
            "4096",
            "--threads",
            "2",
            "--threads-batch",
            "2",
            "-ngl",
            "0",
        ],
        env={k: os.environ[k] for k in ("PATH", "HOME", "LD_LIBRARY_PATH") if k in os.environ},
    )
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=2) as client:
            for _ in range(120):
                await asyncio.sleep(0.5)
                if server.should_exit:
                    return
                if process.poll() is not None:
                    raise RuntimeError("Could not start the private model")
                try:
                    if (await client.get(PREVIEW_ENGINE + "/health")).is_success:
                        break
                except httpx.HTTPError:
                    pass
            else:
                raise RuntimeError("Private model did not become ready")
        task = asyncio.create_task(server.serve())
        while not task.done():
            if process.poll() is not None:
                server.should_exit = True
                await task
                raise RuntimeError("Private model exited")
            await asyncio.sleep(0.5)
        await task
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", type=Path, help="State directory for a loopback-only rehearsal")
    parser.add_argument("--binary", type=Path, default=Path("/opt/llama/llama-server"))
    parser.add_argument("--weights", type=Path, default=Path("/opt/models/qwen.gguf"))
    args = parser.parse_args()
    if args.local:
        cfg = settings("http://127.0.0.1:18770", args.local)
        host, port = "127.0.0.1", 18770
    else:
        directory = Path("/data")
        if os.getenv("RAILWAY_VOLUME_MOUNT_PATH") != str(directory) or not directory.is_mount():
            raise ValueError("Mount a persistent Railway volume at /data before opening sign-up")
        cfg = settings("https://" + os.environ["RAILWAY_PUBLIC_DOMAIN"], directory)
        host, port = "0.0.0.0", int(os.environ.get("PORT", "8080"))
    asyncio.run(serve(cfg, args.binary, args.weights, port, host))


if __name__ == "__main__":
    main()
