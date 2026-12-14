"""A loopback-only personal workspace. No account, journals or network participation."""

from __future__ import annotations

import asyncio
import json
import tempfile
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from siri.config import SiriSettings
from siri.inference.base import InferenceBackend
from siri.inference.factory import create_backend
from siri.live.api import gate
from siri.live.generation import local_stream
from siri.node.engines import Engine, Selection, discover
from siri.node.export_pwa import export_github_pages_pwa
from siri.node.installer import stream_ollama_pull


class LocalChat:
    """Hold at most one backend and serialize model changes against active generation."""

    def __init__(
        self,
        settings: SiriSettings,
        model: str | None = None,
        ram_limit: float | None = None,
        disk_limit: float | None = None,
    ):
        self.settings = settings
        self.preferred = model
        self.ram_limit = ram_limit
        self.disk_limit = disk_limit
        self.loaded: Engine | None = None
        self.backend: InferenceBackend | None = None
        self.lock = threading.Lock()

    def inspect(self) -> Selection:
        return discover(
            self.settings.ollama_base_url,
            preferred=self.preferred,
            ram_limit=self.ram_limit,
            disk_limit=self.disk_limit,
            loaded=self.loaded,
        )

    def close(self) -> None:
        if self.backend:
            self.backend.close()
        self.backend = None
        self.loaded = None

    def install(self, model: str, progress: Callable[[str], None] | None = None) -> str:
        """Re-evaluate under the same lock as generation. Never pull an arbitrary tag."""
        if not self.lock.acquire(blocking=False):
            raise BlockingIOError
        try:
            plan = self.inspect()
            if any(m.ref == model for m in plan.engines):
                return "Already installed. No download was needed."
            if not plan.upgrade or plan.upgrade.ref != model:
                raise ValueError(
                    "Recommendation changed. Check installed models and capacity again."
                )
            if not stream_ollama_pull(
                model, base_url=self.settings.ollama_base_url, progress_callback=progress
            ):
                raise RuntimeError("The download failed. Check Ollama and free space.")
            after = self.inspect()
            found = next((m for m in after.engines if m.ref == model), None)
            if not found or found.reason(after.hardware):
                raise RuntimeError("Model downloaded but not ready. Check capacity and Ollama.")
            return model + " is installed. Select it to use it here."
        finally:
            self.lock.release()

    def answer(self, model: str, question: str) -> str:
        if not self.lock.acquire(blocking=False):
            raise BlockingIOError
        try:
            choice = self.inspect()
            engine = next(
                (m for m in choice.engines if m.ref == model and not m.reason(choice.hardware)),
                None,
            )
            if not engine or (self.preferred and self.preferred != model):
                raise LookupError("Model unavailable")
            if self.loaded and (
                self.loaded.ref,
                self.loaded.runtime,
                self.loaded.path,
                self.loaded.adapter,
            ) != (engine.ref, engine.runtime, engine.path, engine.adapter):
                self.close()
            if self.backend is None:
                self.backend = create_backend(
                    engine.runtime,
                    settings=self.settings,
                    options={"adapter_path": str(engine.adapter)} if engine.adapter else {},
                )
            stream = local_stream(
                self.backend,
                self.settings,
                str(engine.path) if engine.path else engine.ref,
                threading.Lock(),
                workspace_chat=True,
            )
            if not stream:
                raise RuntimeError("Unsupported local runtime")
            answer = "".join(stream(question, [])).strip()
            if not answer:
                raise RuntimeError("No output")
            self.loaded = engine
            return answer[:16000]
        except Exception:
            self.close()
            raise
        finally:
            self.lock.release()


def desktop_app(chat: LocalChat) -> FastAPI:
    directory = tempfile.TemporaryDirectory(prefix="siri-desktop-")
    root = Path(directory.name)
    export_github_pages_pwa(root)
    index = root / "index.html"
    index.write_text(
        index.read_text(encoding="utf-8").replace("<body>", '<body data-desktop="1">'),
        encoding="utf-8",
    )

    @asynccontextmanager
    async def lifetime(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            chat.close()
            directory.cleanup()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifetime)

    @app.middleware("http")
    async def local(request: Request, call_next: Any) -> Response:
        denied = gate(request)
        if denied is not None:
            return denied
        response: Response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/desktop/engines")
    async def engines() -> JSONResponse:
        return JSONResponse((await asyncio.to_thread(chat.inspect)).public())

    @app.post("/api/desktop/install")
    async def install(request: Request) -> JSONResponse:
        if request.headers.get("x-siri-workspace") != "1":
            return JSONResponse({"detail": "Use this device's workspace."}, 403)
        try:
            body = json.loads(await request.body())
            if (
                not isinstance(body, dict)
                or set(body) != {"model"}
                or not isinstance(body["model"], str)
            ):
                raise ValueError
        except (ValueError, RecursionError):
            return JSONResponse({"detail": "Select an upgrade."}, 400)
        try:
            result = await asyncio.to_thread(chat.install, body["model"])
        except BlockingIOError:
            return JSONResponse({"detail": "The local engine is busy."}, 429)
        except ValueError:
            return JSONResponse({"detail": "The recommendation changed. Check again."}, 409)
        except RuntimeError as err:
            return JSONResponse({"detail": str(err)}, 503)
        return JSONResponse({"message": result})

    @app.post("/api/desktop/answer")
    async def answer(request: Request) -> JSONResponse:
        if request.headers.get("x-siri-workspace") != "1":
            return JSONResponse({"detail": "Use this device's workspace."}, 403)
        try:
            body = json.loads(await request.body())
            if (
                not isinstance(body, dict)
                or set(body) != {"model", "question"}
                or not isinstance(body["question"], str)
                or not body["question"].strip()
                or len(body["question"]) > 3000
                or not isinstance(body["model"], str)
                or len(body["model"]) > 200
            ):
                raise ValueError
        except (ValueError, RecursionError):
            return JSONResponse({"detail": "Send a short question and an installed model ID."}, 400)
        try:
            reply = await asyncio.to_thread(chat.answer, body["model"], body["question"])
        except BlockingIOError:
            return JSONResponse({"detail": "The local engine is busy."}, 429)
        except LookupError:
            return JSONResponse(
                {"detail": "Capacity or installed models changed. Check engines again."}, 409
            )
        except Exception:
            return JSONResponse(
                {"detail": "Local generation failed. Check or change the model."},
                503,
            )
        return JSONResponse({"model": body["model"], "answer": reply})

    app.mount("/", StaticFiles(directory=root, html=True), name="workspace")
    return app
