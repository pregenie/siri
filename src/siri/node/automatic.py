"""Resolve local models at a chat boundary or once before a fixed research/worker run."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, nullcontext
from typing import Literal

from siri.config import SiriSettings
from siri.inference.base import InferenceBackend
from siri.inference.factory import create_backend
from siri.inference.mlx import MLXBackend
from siri.live.analysis import Record
from siri.live.generation import StreamFn, local_stream
from siri.node.efficiency import task_for
from siri.node.engines import Engine, discover


class SnapshotBackend(MLXBackend):
    """Use the exact cached revision without putting private paths in worker model IDs."""

    def __init__(self, engine: Engine):
        super().__init__(adapter_path=str(engine.adapter) if engine.adapter else None)
        self.engine = engine

    def _resolve_ref(self, ref: str) -> str:
        if ref == self.engine.ref:
            if not self.engine.path or not self.engine.path.is_dir():
                raise ValueError("Selected local snapshot no longer available")
            return str(self.engine.path)
        return super()._resolve_ref(ref)


def for_run(
    settings: SiriSettings,
    task: Literal["research", "distributed"],
    *,
    preferred: str | None = None,
    ram_limit: float | None = None,
) -> tuple[str, InferenceBackend]:
    """Explicit auto opt-in. Never change the agreed model during a job or evaluation."""
    engine = discover(
        settings.ollama_base_url, task=task, preferred=preferred, ram_limit=ram_limit
    ).active
    if not engine:
        raise ValueError("No compatible installed model fits the requested limits")
    if engine.runtime == "mlx":
        return engine.ref, SnapshotBackend(engine)
    return engine.ref, create_backend(engine.runtime, settings=settings)


def chat_router(
    settings: SiriSettings,
    initial: Engine,
    backend: InferenceBackend,
    shared_lock: AbstractContextManager[object],
    default: StreamFn,
    label: str,
) -> Callable[[str], tuple[str, StreamFn]]:
    """Select one local model before opening the journal stream. Keep sensor inference separate."""

    def route(question: str) -> tuple[str, StreamFn]:
        engine = discover(settings.ollama_base_url, task=task_for(question)).active
        if not engine:
            raise ValueError("No available local engine")
        if (engine.ref, engine.path, engine.adapter, engine.revision) == (
            initial.ref,
            initial.path,
            initial.adapter,
            initial.revision,
        ):
            return label, default

        def alternate(prompt: str, records: list[Record]) -> Iterator[str]:
            assert engine
            with shared_lock:
                if isinstance(backend, MLXBackend):
                    backend.close()
                other = create_backend(
                    engine.runtime,
                    settings=settings,
                    options={"adapter_path": str(engine.adapter)} if engine.adapter else {},
                )
                try:
                    stream = local_stream(
                        other,
                        settings,
                        str(engine.path or engine.ref),
                        nullcontext(),
                        workspace_chat=True,
                        platform_ref=engine.ref,
                    )
                    if stream is None:
                        raise ValueError("Unavailable model")
                    yield from stream(prompt, records)
                finally:
                    other.close()

        return f"{engine.label} ({engine.runtime.upper()})", alternate

    return route
