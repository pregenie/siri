"""Dedicated HTTPS personal coordinator. Exposes no local file, AI, relay or market APIs."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

import typer
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, Response

from siri.identity.service import Commands, install
from siri.live import WEB
from siri.node.export_pwa import workspace_manifest
from siri.node.network import secure_origin
from siri.node.server import get_pwa_html, workspace_assets


def private_app(database_url: str, origin: str) -> FastAPI:
    if not (
        origin.startswith("https://")
        and secure_origin(origin)
        and origin == "https://" + urlsplit(origin).netloc
    ):
        raise ValueError("Specify an HTTPS origin without credentials, path or query.")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    install(app, Commands(database_url), private_origin=origin)
    workspace_assets(app)

    @app.get("/")
    def index() -> HTMLResponse:
        html = get_pwa_html().replace("<body>", '<body data-personal="1">')
        return HTMLResponse(html, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})

    @app.get("/manifest.json")
    def manifest() -> dict[str, object]:
        return workspace_manifest()

    @app.get("/{asset}")
    def static(asset: str) -> Response:
        if asset not in {"sw.js", "logo.jpeg"}:
            return Response(status_code=404)
        return FileResponse(WEB.parent / asset, headers={"X-Content-Type-Options": "nosniff"})

    return app


def serve_personal(
    origin: Annotated[str, typer.Option(help="HTTPS origin including any nonstandard port.")],
    cert: Annotated[
        Path, typer.Option(exists=True, dir_okay=False, help="Trusted TLS certificate chain.")
    ],
    key: Annotated[Path, typer.Option(exists=True, dir_okay=False, help="TLS private key file.")],
    host: Annotated[
        str, typer.Option(help="Address to bind on your private network.")
    ] = "127.0.0.1",
) -> None:
    """Run the personal scheduler and browser workspace using this node's ledger."""
    import uvicorn

    from siri.config import get_settings

    origin = origin.rstrip("/")
    app = private_app(get_settings().resolved_database_url(), origin)
    uvicorn.run(
        app,
        host=host,
        port=urlsplit(origin).port or 443,
        ssl_certfile=str(cert),
        ssl_keyfile=str(key),
        proxy_headers=False,
    )
