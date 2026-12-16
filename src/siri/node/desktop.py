"""A loopback-only personal workspace. No account, journals or network participation."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from siri.config import SiriSettings
from siri.inference.base import InferenceBackend
from siri.inference.factory import create_backend
from siri.knowledge import intent, library
from siri.live.api import gate
from siri.live.generation import local_stream
from siri.node.comparison import benchmark
from siri.node.efficiency import Task, task_for
from siri.node.engines import Engine, Selection, choose, discover
from siri.node.export_pwa import export_github_pages_pwa
from siri.node.installer import stream_ollama_pull
from siri.node.sensor_inventory import SensorInventory


class LocalChat:
    """Hold at most one backend and serialize model changes against active generation."""

    def __init__(
        self,
        settings: SiriSettings,
        model: str | None = None,
        ram_limit: float | None = None,
        disk_limit: float | None = None,
        task: Task | None = None,
    ):
        self.settings = settings
        self.preferred = model
        self.task = task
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
            task=self.task or "general",
        )

    def compare_models(
        self, probe: str = "auto", cancelled: threading.Event | None = None
    ) -> dict[str, str]:
        if not self.lock.acquire(blocking=False):
            raise BlockingIOError
        try:
            self.close()
            return benchmark(self.settings, self.inspect(), probe, cancelled=cancelled)
        finally:
            self.lock.release()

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

    def answer(
        self,
        model: str,
        question: str,
        provenance: dict[str, Any] | None = None,
        decision: dict[str, Any] | None = None,
        history: list[dict[str, str]] | None = None,
        context: str = "",
        *,
        hosted_revision: str = "",
        release_track: str = "",
        release_version: str = "",
        release_store: Any = None,
        output_tokens: int = 256,
    ) -> str:
        if not self.lock.acquire(blocking=False):
            raise BlockingIOError
        try:
            choice = self.inspect()
            task = self.task or task_for(question)
            engine, reason, scores, _ = choose(
                choice.hardware, choice.engines, task, self.preferred if model == "auto" else model
            )
            if engine and decision is not None:
                decision.update(
                    model=engine.ref,
                    label=engine.label,
                    task=task,
                    reason=reason if model == "auto" else "Selected manually",
                    score=scores.get(engine.ref),
                )
            if not engine or (self.preferred and self.preferred != engine.ref):
                raise LookupError("Model unavailable")
            if hosted_revision:
                if (engine.path.name if engine.path else engine.revision) != hosted_revision:
                    raise LookupError("Hosted revision changed")
                # Never inherit adapters installed by a personal workspace.
                engine = replace(engine, adapter=None)
            elif os.getenv("SIRI_ACCEPTED_LIBRARY"):
                release_track = os.getenv("SIRI_ACCEPTED_ADAPTER_TRACK", "")
                if release_track:
                    from siri.hosted.store import Settings, Store

                    path = Path(os.environ["SIRI_ACCEPTED_LIBRARY"])
                    release_store = Store(Settings.model_validate_json(path.read_bytes()))
            if release_track:
                from siri.hosted.library import signed_adapter

                if not engine.path or engine.runtime != "mlx" or not release_store:
                    raise LookupError("A pinned MLX snapshot is required")
                adapter = signed_adapter(
                    release_store, release_track, engine.ref, engine.path.name, release_version
                )
                engine = replace(engine, adapter=adapter)
            if hosted_revision and intent(question) == "engine":
                return "You are using Sifris Public with " + engine.ref + "."
            if intent(question) == "engine":
                hw = choice.hardware
                upgrade = choice.upgrade
                return (
                    f"Selected {engine.label} via {engine.runtime.upper()}. "
                    f"{hw.available:g} GiB of {hw.total:g} GiB RAM available, "
                    f"{hw.free_disk:g} GiB disk free. "
                    + (
                        f"{upgrade.label} may fit. Review installation in the model picker."
                        if upgrade
                        else "No larger model is recommended under current limits."
                    )
                )
            if self.loaded and (
                self.loaded.ref,
                self.loaded.runtime,
                self.loaded.path,
                self.loaded.adapter,
                self.loaded.revision,
            ) != (engine.ref, engine.runtime, engine.path, engine.adapter, engine.revision):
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
                platform_ref=None if hosted_revision or release_track else engine.ref,
                chat_tokens=output_tokens,
                provenance=provenance,
                history=history,
                context=context,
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


def desktop_app(chat: LocalChat, *, starter: Path | None = None) -> FastAPI:
    directory = tempfile.TemporaryDirectory(prefix="siri-desktop-")
    root = Path(directory.name)
    export_github_pages_pwa(root)
    inventory = SensorInventory()
    tag = '<body data-desktop="1"' + (' data-bundled="1"' if starter else "") + ">"
    for index in (root / "index.html", root / "live" / "index.html"):
        index.write_text(
            index.read_text(encoding="utf-8").replace("<body>", tag),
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

    from siri.workspace import imports

    imports.routes(app)

    @app.middleware("http")
    async def local(request: Request, call_next: Any) -> Response:
        denied = None if request.url.path == imports.PATH else gate(request)
        if denied is not None:
            return denied
        response: Response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/desktop/sensors")
    async def sensors(request: Request) -> JSONResponse:
        if request.headers.get("X-SIRI-Workspace") != "1":
            return JSONResponse({"detail": "Open the local workspace."}, 403)
        return JSONResponse({"detected": await asyncio.to_thread(inventory.detected)})

    @app.get("/api/desktop/engines")
    async def engines() -> JSONResponse:
        return JSONResponse((await asyncio.to_thread(chat.inspect)).public())

    @app.get("/api/desktop/guide")
    async def guide_status() -> JSONResponse:
        from siri.specialization.competency import installed

        book = library()
        plan = await asyncio.to_thread(chat.inspect)
        return JSONResponse(
            {
                "version": book.book.version,
                "digest": book.digest,
                "topics": len(book.book.topics),
                "models": [
                    m.ref
                    for m in plan.engines
                    if m.runtime == "mlx"
                    and not m.issue
                    and m.path
                    and installed(m.ref, snapshot=m.path)
                ],
            }
        )

    @app.post("/api/desktop/compare")
    async def compare(request: Request) -> JSONResponse:
        if request.headers.get("x-siri-workspace") != "1":
            return JSONResponse({"detail": "Use this device's workspace."}, 403)
        try:
            body = json.loads(await request.body())
            if body != {"scope": "installed"}:
                raise ValueError
        except (ValueError, RecursionError):
            return JSONResponse(
                {"detail": "Only the fixed installed-model comparison is available."}, 400
            )
        cancelled = threading.Event()
        job = asyncio.create_task(asyncio.to_thread(chat.compare_models, "auto", cancelled))
        try:
            while not job.done():
                await asyncio.wait({job}, timeout=0.4)
                if await request.is_disconnected():
                    cancelled.set()
            return JSONResponse({"results": await job})
        except BlockingIOError:
            return JSONResponse({"detail": "The local engine is busy."}, 429)
        except (InterruptedError, ValueError, OSError):
            return JSONResponse(
                {"detail": "Comparison interrupted. Check the models and retry."}, 409
            )
        finally:
            cancelled.set()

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
            # The personal workspace never carries a network identity.
            plan = await asyncio.to_thread(chat.inspect)
            if plan.upgrade and body["model"] == plan.upgrade.ref:
                return JSONResponse({"detail": "Sign in to a verified node for downloads."}, 401)
            if not any(m.ref == body["model"] for m in plan.engines):
                raise ValueError
            result = "Already installed. No download was needed."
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
                or not {"model", "question"}
                <= set(body)
                <= {"model", "question", "history", "context"}
                or not isinstance(body.get("context", ""), str)
                or len(body.get("context", "")) > 4000
                or not isinstance(body.get("history", []), list)
                or len(body.get("history", [])) > 4
                or any(
                    not isinstance(turn, dict)
                    or set(turn) != {"question", "answer"}
                    or any(
                        not isinstance(turn[key], str) or len(turn[key]) > limit
                        for key, limit in (("question", 500), ("answer", 700))
                    )
                    for turn in body.get("history", [])
                )
                or not isinstance(body["question"], str)
                or not body["question"].strip()
                or len(body["question"]) > 3000
                or not isinstance(body["model"], str)
                or not body["model"].strip()
                or len(body["model"]) > 200
            ):
                raise ValueError
        except (ValueError, RecursionError):
            return JSONResponse({"detail": "Send a short question and an installed model ID."}, 400)
        try:
            details: dict[str, Any] = {}
            decision: dict[str, Any] = {}
            from siri.hosted.library import desktop_sources

            sources = await asyncio.to_thread(desktop_sources, body["question"])
            context = body.get("context", "")
            if sources:
                decision["sources"] = sources
                context += "\nReviewed evidence. Refuted claims are false.\n" + json.dumps(sources)
            reply = await asyncio.to_thread(
                chat.answer,
                body["model"],
                body["question"],
                details,
                decision,
                body.get("history"),
                context,
            )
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
        return JSONResponse({**decision, "answer": reply, "guide": details or None})

    if starter:
        sw = root / "sw.js"
        sw.write_text(
            sw.read_text(encoding="utf8").replace(
                'const shell = prefix + "', 'const shell = prefix + "packaged-'
            ),
            encoding="utf8",
        )
        app.mount("/downloads/core", StaticFiles(directory=starter))

        @app.post("/api/desktop/quit")
        async def stop_workspace(request: Request) -> JSONResponse:
            if request.headers.get("x-siri-workspace") != "1":
                return JSONResponse({"detail": "Use the installed app."}, 403)
            app.state.quit_desktop()
            return JSONResponse({"stopped": True})

    app.mount("/", StaticFiles(directory=root, html=True), name="workspace")
    return app
