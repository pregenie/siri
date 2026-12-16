"""Start the private packaged workspace. No shell, node enrollment or external URL."""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path


def main() -> None:
    # A frozen executable doubles as the bounded file decoder subprocess.
    if sys.argv[1:3] == ["-m", "siri.workspace.imports"] and len(sys.argv) == 4:
        import runpy
        from contextlib import ExitStack

        with ExitStack() as stack:
            if sys.stdin is None:
                sys.stdin = stack.enter_context(open(0, encoding="utf8", closefd=False))
            if sys.stdout is None:
                sys.stdout = stack.enter_context(open(1, "w", encoding="utf8", closefd=False))
            sys.argv = ["siri.workspace.imports", sys.argv[3]]
            runpy.run_module("siri.workspace.imports", run_name="__main__")
        return
    from urllib.request import ProxyHandler, build_opener

    import uvicorn

    from siri.config import SiriSettings
    from siri.node.desktop import LocalChat, desktop_app

    appdir = Path.home() / ".siri" / "desktop"
    appdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chdir(appdir)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    smoke = sys.argv[1:] == ["--smoke"]
    port = 0 if smoke else 8421
    host = "127.0.0.1"
    listen = socket.socket()
    try:
        listen.bind((host, port))
    except OSError:
        listen.close()
        url = f"http://{host}:{port}/"
        opener = build_opener(ProxyHandler({}))
        with opener.open(url, timeout=4) as response:
            if response.url == url and b'data-desktop="1"' in response.read(64000):
                webbrowser.open(url)
                return
        raise RuntimeError("Another service is using the local SIRI address.") from None
    url = f"http://{host}:{listen.getsockname()[1]}/"
    resources = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "starter"
    chat = LocalChat(SiriSettings(_env_file=None))
    app = desktop_app(chat, starter=resources)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=host,
            port=port,
            access_log=False,
            proxy_headers=False,
            log_config=None,
            loop="asyncio",
            http="h11",
            ws="none",
        )
    )
    app.state.quit_desktop = lambda: setattr(server, "should_exit", True)

    def open_workspace() -> None:
        for _ in range(300):
            if server.started:
                if smoke:
                    (appdir / "test-url").write_text(url)
                else:
                    webbrowser.open(url)
                return
            time.sleep(0.1)

    threading.Thread(target=open_workspace, daemon=True).start()
    server.run(sockets=[listen])


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    main()
