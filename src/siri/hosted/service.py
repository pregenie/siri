"""Dedicated one-origin public service. Never mount local node or ledger APIs here."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from siri.identity.records import Denied
from siri.live import WEB
from siri.node.export_pwa import export_github_pages_pwa, website_manifest
from siri.node.server import get_pwa_html
from siri.workspace import imports, research

from . import billing, identity, library, scheduler
from .router import Confirm, Question, Router
from .store import PREVIEW_DAILY, Data, Settings, Store, Strict, account, allowance, check, now, uid

User = Annotated[str, Depends(identity.signed)]
Member = Annotated[str, Depends(identity.authorized)]
ChatUser = Annotated[str, Depends(identity.chat_user)]
PREVIEW_PATHS = {
    "/api/public/" + path
    for path in ("challenge", "login", "status", "quote", "confirm", "logout", "archive", "history")
}


class Archive(Strict):
    version: int = Field(ge=0, le=2**40)
    box: dict[str, str] | None


class Limit(Strict):
    units: int = Field(ge=0, le=1000000)


class Interest(Strict):
    kind: Literal["compute", "review", "both", "withdraw"]


class Offer(Strict):
    model: str
    hours: int = Field(ge=0, le=24)


class Search(Strict):
    kind: str
    query: str
    approved: bool


class Proposal(Strict):
    topic: str = Field(min_length=3, max_length=140)
    evidence: str = Field(min_length=12, max_length=4000)
    consent: bool


class Reference(Strict):
    id: str = Field(min_length=1, max_length=128)


def create_app(cfg: Settings) -> FastAPI:
    store = Store(cfg)
    router = Router(store)
    tmp = tempfile.TemporaryDirectory(prefix="siri-site-")
    root = Path(tmp.name)
    export_github_pages_pwa(root)
    (root / "index.html").rename(root / "app.html")
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps(website_manifest()))
    site = WEB.parent / "site"
    app_html = (
        get_pwa_html()
        .replace(
            '<link rel="manifest" href="./manifest.json" />',
            '<link rel="stylesheet" href="./site/public.css" />'
            '<script defer src="./site/public.js"></script>',
        )
        .replace("<body>", '<body data-hosted="1">')
        .replace("Sifris · Personal workspace", "Sifris Public · AI We Own")
    )
    if cfg.trial:
        app_html = app_html.replace('data-hosted="1"', 'data-hosted="1" data-trial="1"')
    if cfg.preview:
        app_html = app_html.replace('data-hosted="1"', 'data-hosted="1" data-preview="1"')
    lock = asyncio.Lock()

    @asynccontextmanager
    async def lifetime(app: FastAPI) -> AsyncIterator[None]:
        stop = asyncio.Event()
        work = asyncio.create_task(scheduler.run(store, stop))
        try:
            yield
        finally:
            stop.set()
            await work
            for engine in router.engines.values():
                engine.close()
            tmp.cleanup()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifetime)
    app.state.store = store
    app.state.router = router
    hits: dict[tuple[str, int], int] = {}

    @app.middleware("http")
    async def protect(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        h = request.headers
        if cfg.preview and request.method == "GET" and request.url.path == "/health":
            if h.get("host") in {urlsplit(cfg.origin).netloc, "healthcheck.railway.app"}:
                return await call_next(request)
            return Response(status_code=403)
        if h.get("host") != urlsplit(cfg.origin).netloc or (
            cfg.trial
            and (
                not request.client
                or request.client.host not in {"127.0.0.1", "::1", "testclient"}
                or "x-forwarded-for" in h
                or "forwarded" in h
            )
        ):
            return Response(status_code=403)
        if request.method == "POST":
            if cfg.preview and request.url.path not in PREVIEW_PATHS:
                return JSONResponse({"detail": "Unavailable in the free preview."}, 403)
            stripe = request.url.path == "/api/public/stripe"
            if not stripe and (h.get("origin") != cfg.origin or h.get("x-siri-workspace") != "1"):
                return Response(status_code=403)
            size = h.get("content-length", "")
            max_size = 9000000 if request.url.path.endswith("/archive") else 2200000
            if cfg.preview:
                max_size = 1000000 if request.url.path.endswith("/archive") else 32000
            if (
                len(size) > 8
                or not size.isdigit()
                or int(size) > max_size
                or "transfer-encoding" in h
            ):
                return JSONResponse({"detail": "Request too large or missing length"}, 413)
            minute = now() // 60
            for k in list(hits):
                if k[1] != minute:
                    hits.pop(k)
            key = (request.client.host if request.client else "", minute)
            hits[key] = hits.get(key, 0) + 1
            if hits[key] > 240 and not stripe:
                return JSONResponse({"detail": "Too many requests. Try again in one minute."}, 429)
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            }
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> Response:
        return JSONResponse({"detail": "Invalid request. Check input and limits."}, 422)

    @app.exception_handler(httpx.HTTPError)
    async def unavailable(request: Request, exc: httpx.HTTPError) -> Response:
        return JSONResponse({"detail": "External service unavailable or unapproved."}, 503)

    if cfg.preview:

        @app.get("/health")
        def ready() -> Response:
            model = cfg.models[0]
            try:
                with httpx.Client(timeout=3, trust_env=False) as client:
                    response = client.get(model.origin + "/v1/models")
                    response.raise_for_status()
                    if not any(m["id"] == model.model for m in response.json()["data"]):
                        return Response(status_code=503)
            except (httpx.HTTPError, ValueError, TypeError, KeyError):
                return Response(status_code=503)
            if not router.available("", {}):
                return Response(status_code=503)
            return JSONResponse({"service": "sifris-public", "mode": "preview", "ready": True})

    @app.get("/")
    def home() -> Response:
        if cfg.preview:
            return RedirectResponse("/public.html")
        html = (WEB.parent / "index.html").read_text(encoding="utf8")
        html = html.replace(
            '<body id="overview">',
            '<body id="overview" data-service="' + ("trial" if cfg.trial else "public") + '">',
        )
        if downloads:
            if (files / "core" / "ready.json").is_file():
                html = html.replace('<body id="overview"', '<body id="overview" data-starter="1"')
            if (files / "catalog.json").is_file():
                html = html.replace('<body id="overview"', '<body id="overview" data-downloads')
        return HTMLResponse(html)

    @app.get("/public.html")
    def public() -> HTMLResponse:
        return HTMLResponse(app_html)

    @app.post("/api/public/challenge")
    def challenge(data: identity.Name) -> Data:
        return identity.challenge(store, data.name)

    @app.post("/api/public/login")
    def login(proof: identity.Login) -> Data:
        return identity.login(store, proof)

    @app.post("/api/public/logout")
    def logout(owner: User, request: Request) -> Data:
        with store.db() as db:
            db.execute("DELETE FROM sessions WHERE id=?", (request.state.sid,))
        return {}

    @app.post("/api/public/status")
    def status(owner: User) -> Data:
        approved = identity.admitted(store, owner)
        items = library.active(store) if approved else {}
        models = (
            [router.card(m) for m in router.available(owner, items)]
            if approved or cfg.preview
            else []
        )
        with store.db() as db:

            def rows(sql: str) -> list[Data]:
                return [dict(r) for r in db.execute(sql, (owner,))]

            totals = db.execute(
                "SELECT earnings FROM work WHERE owner=? AND settlement IS NOT NULL", (owner,)
            )
            earned = sum((Fraction(r[0]) for r in totals), Fraction(0))
            return dict(
                account(db, owner),
                earnings=str(earned),
                linked=approved and not cfg.trial and bool(cfg.members.get(owner)),
                interests=rows("SELECT kind,expires FROM interests WHERE owner=?"),
                owner=owner,
                trial=cfg.trial,
                preview=cfg.preview,
                daily=PREVIEW_DAILY if cfg.preview else None,
                remaining=allowance(db, owner) if cfg.preview else None,
                approved=approved,
                models=models,
                research=cfg.research,
                files=cfg.files,
                card=cfg.checkout_cents
                if os.getenv("SIRI_STRIPE_KEY") and os.getenv("SIRI_STRIPE_WEBHOOK")
                else 0,
                treasury=cfg.treasury,
                rate=cfg.units_per_credit,
                entries=rows("SELECT * FROM entries WHERE owner=? ORDER BY rowid DESC LIMIT 40"),
                submissions=rows("SELECT id,topic,state,release FROM proposals WHERE owner=?"),
                offers=rows("SELECT * FROM offers WHERE owner=?"),
                work=rows("SELECT * FROM work WHERE owner=? ORDER BY rowid DESC LIMIT 50"),
                resources=[
                    router.card(m)
                    for m in cfg.models
                    if m.owner == owner and m.kind in {"community", "personal"}
                ],
                releases=[
                    {"track": track, "version": item.version, "id": h}
                    for track, (item, h) in items.items()
                ],
            )

    @app.post("/api/public/history")
    def history(owner: User) -> Data:
        with store.db() as db:
            row = db.execute(
                "SELECT version,archive FROM accounts WHERE owner=?", (owner,)
            ).fetchone()
            return {"version": row[0], "box": json.loads(row[1]) if row[1] else None}

    @app.post("/api/public/archive")
    def archive(owner: User, data: Archive) -> Data:
        if data.box is not None:
            check(
                data.box.get("kind") == "public-history"
                and bool(re.fullmatch("[0-9a-f]{32,8800000}", data.box.get("ciphertext", ""))),
                "Only sealed archives can sync",
            )
        with store.db() as db:
            check(
                db.execute(
                    """UPDATE accounts SET archive=?,version=version+1
                    WHERE owner=? AND version=?""",
                    (json.dumps(data.box) if data.box else None, owner, data.version),
                ).rowcount,
                "Another device changed your archive. Export before reopening.",
                409,
            )
        return {"version": data.version + 1}

    @app.post("/api/public/limit")
    def limit(owner: User, data: Limit) -> Data:
        with store.db() as db:
            db.execute("UPDATE accounts SET cap=? WHERE owner=?", (data.units, owner))
        return {"cap": data.units}

    @app.post("/api/public/quote")
    def quote(owner: ChatUser, q: Question) -> Data:
        return router.quote(owner, q)

    @app.post("/api/public/confirm")
    def confirm(owner: ChatUser, q: Confirm) -> Data:
        return router.confirm(owner, q)

    @app.post("/api/public/interest")
    def interest(owner: User, data: Interest) -> Data:
        if data.kind != "withdraw":
            check(identity.admitted(store, owner), "Approval required", 403)
        with store.db() as db:
            db.execute("DELETE FROM interests WHERE owner=?", (owner,))
            if data.kind != "withdraw":
                at = now()
                db.execute(
                    "INSERT INTO interests VALUES(?,?,?,?)", (owner, data.kind, at, at + 30 * 86400)
                )
        return {}

    @app.post("/api/public/offer")
    def offer(owner: User, data: Offer) -> Data:
        check(
            any(
                m.owner == owner and m.name == data.model and m.kind in {"personal", "community"}
                for m in cfg.models
            ),
            "Unknown resource",
            403,
        )
        check(not data.hours or identity.admitted(store, owner), "Approval required", 403)
        with store.db() as db:
            db.execute(
                "INSERT OR REPLACE INTO offers VALUES(?,?,?)",
                (owner, data.model, now() + data.hours * 3600),
            )
        return {}

    @app.post("/api/public/checkout")
    def checkout(owner: Member) -> Data:
        return billing.checkout(store, owner)

    @app.post("/api/public/stripe")
    async def stripe(request: Request) -> Data:
        await run_in_threadpool(
            billing.webhook,
            store,
            await request.body(),
            request.headers.get("stripe-signature", ""),
        )
        return {}

    @app.post("/api/public/redeem")
    def redeem(owner: Member, receipt: Reference) -> Data:
        billing.redeem(store, owner, receipt.id)
        return {}

    @app.post("/api/public/extract")
    async def extract(request: Request, owner: Member) -> Response:
        check(cfg.files, "Document processing not enabled", 403)
        return await imports.decode_request(request, lock)

    @app.post("/api/public/search")
    def search(owner: Member, data: Search) -> Data:
        check(cfg.research and data.approved, "Approve one search", 403)
        try:
            return research.investigate(data.kind, data.query)
        except Denied as exc:
            raise HTTPException(403, str(exc)) from exc

    @app.post("/api/public/propose")
    def propose(owner: Member, data: Proposal) -> Data:
        check(data.consent, "Review and approve sharing", 403)
        proposal = uid()
        with store.db() as db:
            db.execute(
                "INSERT INTO proposals VALUES(?,?,?,?,'pending',?,NULL,NULL)",
                (proposal, owner, data.topic, data.evidence, now()),
            )
        return {"id": proposal}

    @app.post("/api/public/withdraw")
    def withdraw(owner: User, data: Reference) -> Data:
        with store.db() as db:
            check(
                db.execute(
                    """DELETE FROM proposals WHERE id=? AND owner=?
                               AND state IN ('pending','review')""",
                    (data.id, owner),
                ).rowcount,
                "Already released or unavailable",
                409,
            )
        return {}

    @app.post("/api/public/download")
    def download(owner: Member, data: Reference) -> FileResponse:
        check(data.id in {h for _, h in library.active(store).values()}, "Release unavailable", 404)
        return FileResponse(
            cfg.root / "releases" / data.id / "download.zip",
            filename="siri-" + data.id[:12] + ".zip",
        )

    downloads = os.getenv("SIRI_PUBLIC_DOWNLOADS")
    if downloads:
        # Only the staged release directory belongs here. Never expose the service state.
        files = Path(downloads).resolve()
        if files == cfg.root or files in cfg.root.parents or cfg.root in files.parents:
            raise ValueError("Use a separate directory for distribution files")
        if (files / "core" / "ready.json").is_file():
            local = root / "app.html"
            local.write_text(
                local.read_text(encoding="utf8").replace("<body>", '<body data-starter="1">'),
                encoding="utf8",
            )
        app.mount("/downloads", StaticFiles(directory=files))
    app.mount("/site", StaticFiles(directory=site))
    app.mount("/", StaticFiles(directory=root, html=True))
    return app
