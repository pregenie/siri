"""Local-only live node routes. The journal is the queue for reconnecting viewers."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable

from anyio import CancelScope
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.requests import HTTPConnection

from siri.live import WEB
from siri.live.analysis import Record
from siri.live.generation import StreamFn
from siri.live.journal import PAGE, Journal, StorageFull, local_path
from siri.live.media import Features, MediaAnalyzer
from siri.live.schema import LiveInput, MediaPacket, Name, Question, Receipt, decode_observation
from siri.live.setup_media import capabilities

MAX_MESSAGE = 16_384
MAX_MEDIA = 940_000
_UI = WEB / "index.html"
_LOG = logging.getLogger(__name__)


def local_only(conn: HTTPConnection) -> bool:
    headers = conn.headers
    if (
        not conn.client
        or conn.client.host not in {"127.0.0.1", "::1", "testclient"}
        or any(k in headers for k in ("x-siri-remote-client", "forwarded", "x-forwarded-for"))
    ):
        return False
    allowed = {"127.0.0.1", "::1", "localhost"}
    if conn.client.host == "testclient":
        allowed.add("testserver")
    if conn.url.hostname not in allowed:
        return False
    origin = headers.get("origin")
    scheme = "https" if conn.url.scheme in {"https", "wss"} else "http"
    return origin is None or origin == f"{scheme}://{headers.get('host')}"


def gate(request: Request) -> Response | None:
    """Check the local boundary before FastAPI reads the request body."""
    if not local_only(request):
        return JSONResponse({"detail": "Local node only."}, status_code=403)
    if request.method == "POST":
        length = request.headers.get("content-length", "")
        bound = MAX_MEDIA if request.url.path.endswith("/media") else MAX_MESSAGE
        if request.url.path == "/api/desktop/answer":
            bound = 65536  # UTF-8 context and four bounded turns
        if (
            not length.isdecimal()
            or len(length) > 6
            or int(length) > bound
            or "transfer-encoding" in request.headers
        ):
            return JSONResponse({"detail": "Send one bounded observation."}, status_code=413)
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return JSONResponse({"detail": "Expected JSON."}, status_code=415)
    return None


def _line(**data: object) -> bytes:
    return (json.dumps(data, ensure_ascii=False) + "\n").encode()


class LiveService:
    def __init__(
        self, database_url: str, stream: StreamFn | None, label: str, simulated: bool
    ) -> None:
        self.database_url = database_url
        self.stream = stream
        self.workspace_chat: StreamFn | None = None
        self.chat_router: Callable[[str], tuple[str, StreamFn]] | None = None
        self.label = label
        self.simulated = simulated
        self._journal: Journal | None = None
        self.listeners: dict[str, set[asyncio.Event]] = {}
        self.job: asyncio.Task[None] | None = None
        self.busy = False
        self.analyzer = MediaAnalyzer()
        self.media_locks = {"audio": asyncio.Lock(), "video": asyncio.Lock()}

    @property
    def journal(self) -> Journal:
        if self._journal is None:
            self._journal = Journal(local_path(self.database_url))
        return self._journal

    async def close(self) -> None:
        if self.job:
            await self.job
        if self._journal:
            self._journal.close()
            self._journal = None

    def notify(self, room: str) -> None:
        for event in self.listeners.get(room, ()):
            event.set()

    async def submit(
        self, room: str, item: LiveInput | Question | Features
    ) -> tuple[Receipt, list[Record]]:
        receipt, evidence = await asyncio.to_thread(self.journal.accept, room, item)
        if receipt.status == "accepted":
            self.notify(room)
        return receipt, evidence

    async def socket(self, ws: WebSocket, room: str, after: int) -> None:
        from siri.node import network

        protocols = ws.scope.get("subprotocols", [])
        token = ws.headers.get("x-siri-phone-token")
        if not token and len(protocols) == 2 and protocols[0] == "siri.live":
            token = protocols[1]

        def authorized() -> bool:
            if not token:
                return False
            pair = ws.app.state.pairing.verify_token(token, required_scope="node:status")
            return bool(
                pair
                and "node:control" in pair.allowed_scopes
                and network.trusted(
                    "device",
                    pair.pairing_id,
                    network.fingerprint(token),
                    ws.app.state.trust_database,
                )
            )

        if not local_only(ws) or not await asyncio.to_thread(authorized):
            await ws.close(code=1008)
            return
        await ws.accept(subprotocol="siri.live" if "siri.live" in protocols else None)
        changed = asyncio.Event()
        listeners = self.listeners.setdefault(room, set())
        listeners.add(changed)
        changed.set()
        reader = asyncio.create_task(ws.receive())
        wake = asyncio.create_task(changed.wait())
        try:
            while True:
                # Only handle work already ready at the authorization boundary.
                # A new frame arriving during verification needs its own check.
                ready, _ = await asyncio.wait(
                    [reader, wake], timeout=10, return_when=asyncio.FIRST_COMPLETED
                )
                if not await asyncio.to_thread(authorized):
                    await ws.close(code=1008)
                    break
                if reader in ready:
                    frame = reader.result()
                    if frame["type"] == "websocket.disconnect":
                        break
                    raw = frame.get("text")
                    if not isinstance(raw, str) or len(raw.encode()) > MAX_MESSAGE:
                        await ws.close(code=1009)
                        break
                    try:
                        item = decode_observation.validate_json(raw)
                        receipt, _ = await self.submit(room, item)
                        await ws.send_json({"type": "receipt", **receipt.model_dump()})
                    except StorageFull as exc:
                        await ws.send_json({"type": "error", "detail": str(exc)})
                    except ValueError:
                        await ws.send_json({"type": "error", "detail": "Invalid observation."})
                    reader = asyncio.create_task(ws.receive())
                if wake in ready:
                    changed.clear()
                    page = await asyncio.to_thread(self.journal.since, room, after)
                    for row in page:
                        await asyncio.wait_for(ws.send_json({"type": "record", "record": row}), 5)
                        after = row["cursor"]
                    if len(page) == PAGE:
                        changed.set()
                    wake = asyncio.create_task(changed.wait())
        except WebSocketDisconnect:
            pass
        except TimeoutError:
            await ws.close(code=1013)
        finally:
            listeners.discard(changed)
            if not listeners:
                self.listeners.pop(room, None)
            reader.cancel()
            wake.cancel()
            with CancelScope(shield=True):
                await asyncio.gather(reader, wake, return_exceptions=True)

    async def ask(self, room: str, item: Question) -> Response:
        # Keep a general question independent of the observation-only generation contract.
        chat = item.source == "workspace-chat"
        stream = self.workspace_chat if chat else self.stream
        if not stream:
            raise HTTPException(503, "A supported local model is required.")
        if self.busy:
            raise HTTPException(429, "A response is already in progress.")
        self.busy = True
        label = self.label
        try:
            if chat and self.chat_router:
                try:
                    label, stream = await asyncio.to_thread(self.chat_router, item.text)
                except (ValueError, OSError) as exc:
                    raise HTTPException(503, "No available local chat model.") from exc
            receipt, evidence = await self.submit(room, item)
        except BaseException:
            self.busy = False
            raise
        if receipt.status != "accepted":
            self.busy = False
            return JSONResponse(receipt.model_dump())
        # One bounded generation belongs to the journal even if its viewer disconnects.
        # Model iteration stays on one thread. No database lock is held during inference.
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=515)
        queue.put_nowait(
            _line(
                type="start",
                cursor=receipt.cursor,
                model=label,
                simulated=self.simulated,
                evidence=[r["cursor"] for r in evidence],
            )
        )

        def generate() -> str:
            assert stream is not None
            result = ""
            for i, chunk in enumerate(stream(item.text, evidence)):
                if i >= 512 or len(result) + len(chunk) > 8192:
                    raise RuntimeError("Response too long.")
                result += chunk
                loop.call_soon_threadsafe(queue.put_nowait, _line(type="delta", text=chunk))
            if not result.strip():
                raise RuntimeError("Empty answer.")
            return result

        async def run() -> None:
            try:
                try:
                    answer = await asyncio.to_thread(generate)
                except Exception as exc:
                    _LOG.warning("Local generation interrupted (%s)", type(exc).__name__)
                    answer = None
                cursor = await asyncio.to_thread(
                    self.journal.finish,
                    room,
                    item,
                    receipt.cursor,
                    answer,
                    label,
                    self.simulated,
                )
                self.notify(room)
                queue.put_nowait(_line(type="done" if answer else "error", cursor=cursor))
            except Exception as exc:
                _LOG.error("Could not record local answer (%s)", type(exc).__name__)
                queue.put_nowait(_line(type="error"))
            finally:
                queue.put_nowait(None)
                self.busy = False

        self.job = asyncio.create_task(run())

        async def chunks() -> AsyncIterator[bytes]:
            while (frame := await queue.get()) is not None:
                yield frame

        return StreamingResponse(
            chunks(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )


def install(
    app: FastAPI, database_url: str, stream: StreamFn | None, label: str, simulated: bool
) -> LiveService | None:
    try:
        local_path(database_url)
    except ValueError:
        return None
    service = LiveService(database_url, stream, label, simulated)

    @app.exception_handler(StorageFull)
    async def full(request: Request, exc: StorageFull) -> Response:
        return JSONResponse({"detail": str(exc)}, status_code=507)

    @app.exception_handler(RequestValidationError)
    async def validation_failure(request: Request, exc: RequestValidationError) -> Response:
        if not request.url.path.startswith("/api/live/"):
            return await request_validation_exception_handler(request, exc)
        # Echoing an invalid sample can leak private data and NaN cannot be JSON encoded.
        errors = [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.get("/live", include_in_schema=False)
    async def console() -> HTMLResponse:
        return HTMLResponse(
            _UI.read_text(encoding="utf-8")
            .replace('<script src="./device.js"></script>', "")
            .replace('src="./discovery.js"', 'src="/live/discovery.js"')
            .replace('src="./capabilities.js"', 'src="/live/capabilities.js"')
            .replace('src="./capture.js"', 'src="/api/live/capture.js"')
            .replace('src="./sensors.js"', 'src="/api/live/sensors.js"')
            .replace('href="./assets.json"', 'href="/live/assets.json"')
            .replace('href="../manifest.json"', 'href="/manifest.json"'),
            headers={
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; "
                "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
                "Permissions-Policy": "camera=(self), microphone=(self)",
            },
        )

    @app.get("/api/live/capture.js", include_in_schema=False)
    @app.get("/api/live/sensors.js", include_in_schema=False)
    @app.get("/api/live/audio-worklet.js", include_in_schema=False)
    async def media_script(request: Request) -> Response:
        script = _UI.with_name(request.url.path.rsplit("/", 1)[1])
        return Response(
            script.read_bytes(), media_type="text/javascript", headers={"Cache-Control": "no-store"}
        )

    @app.post("/api/live/{room}/media")
    async def media(room: Name, packet: MediaPacket) -> Receipt:
        lock = service.media_locks[packet.kind]
        if lock.locked():
            raise HTTPException(429, "Media analyzer is busy. Retry this sample or mark a gap.")
        async with lock:
            try:
                result = await asyncio.to_thread(service.analyzer.analyze, packet)
                receipt, _ = await service.submit(room, result)
                return receipt
            except ValueError as exc:
                raise HTTPException(422, "Invalid media packet, clock or source.") from exc

    @app.get("/api/live/{room}/state")
    async def state(room: Name) -> JSONResponse:
        snapshot = await asyncio.to_thread(service.journal.snapshot, room)
        return JSONResponse(
            {
                **snapshot,
                "model": label,
                "streaming": bool(stream),
                "simulated": simulated,
                "recognizers": capabilities(),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/live/{room}/events")
    async def submit(room: Name, item: LiveInput) -> Receipt:
        try:
            receipt, _ = await service.submit(room, item)
            return receipt
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.websocket("/api/live/{room}/stream")
    async def subscribe(
        ws: WebSocket, room: Name, after: int = Query(0, ge=0, le=2**63 - 1)
    ) -> None:
        await service.socket(ws, room, after)

    @app.post("/api/live/{room}/ask", response_class=StreamingResponse)
    async def ask(room: Name, item: Question) -> Response:
        if item.source == "workspace-chat":
            return JSONResponse({"detail": "Use signed workspace chat."}, 403)
        return await service.ask(room, item)

    return service
