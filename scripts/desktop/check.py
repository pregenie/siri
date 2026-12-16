"""Run the bundled launcher using isolated state and its own ephemeral loopback port."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

root = Path(__file__).resolve().parents[2]


def check(executable: Path, browser: bool) -> None:
    opener = build_opener(ProxyHandler({}))
    with tempfile.TemporaryDirectory() as home:
        env = {**os.environ, "HOME": home, "USERPROFILE": home, "HF_HOME": home}
        marker = Path(home) / ".siri" / "desktop" / "test-url"
        with subprocess.Popen([str(executable.resolve()), "--smoke"], env=env) as process:
            try:
                for _ in range(300):
                    if process.poll() is not None:
                        raise RuntimeError("App stopped before opening")
                    if marker.exists() and marker.stat().st_size:
                        break
                    time.sleep(0.1)
                url = marker.read_text()
                assert url.startswith("http://127.0.0.1:")
                with opener.open(url, timeout=10) as response:
                    assert b'data-bundled="1"' in response.read()
                with opener.open(url + "downloads/core/ready.json", timeout=10) as response:
                    assert json.load(response)["bytes"] == 161714588
                headers = {"X-SIRI-Workspace": "1", "Content-Type": "application/octet-stream"}
                req = Request(
                    url + "api/workspace/extract?format=html", b"<p>Quick start</p>", headers
                )
                with opener.open(req, timeout=40) as response:
                    assert "Quick start" in json.load(response)["text"]
                if browser:
                    subprocess.run(
                        ["node", root / "tests/browser/installer.cjs", url], check=True, timeout=190
                    )
                headers["Content-Type"] = "application/json"
                with opener.open(
                    Request(url + "api/desktop/quit", b"{}", headers), timeout=10
                ) as r:
                    assert json.load(r)["stopped"]
                assert process.wait(timeout=20) == 0
                print("Packaged SIRI started, served starter files, read a document and quit.")
            finally:
                if process.poll() is None:
                    process.terminate()


if __name__ == "__main__":
    path = root / "artifacts/desktop/output"
    exe = {"win32": "SIRI/SIRI.exe", "darwin": "SIRI.app/Contents/MacOS/SIRI"}.get(
        sys.platform, "SIRI/SIRI"
    )
    parser = argparse.ArgumentParser()
    parser.add_argument("--executable", type=Path, default=path / exe)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    check(args.executable, args.browser)
