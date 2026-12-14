"""Native Apple Silicon MLX inference backend supporting base models and LoRA adapters."""

from __future__ import annotations

import importlib
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from siri.inference.base import (
    GenerationRequest,
    GenerationResponse,
    InferenceBackend,
    InferenceStats,
)
from siri.provenance import sha256_bytes, sha256_file


def _parse_model_and_adapter(
    model_ref: str,
    default_adapter_path: str | None,
) -> tuple[str, str | None]:
    """Allow specifying an adapter inline via '<base_model>::<adapter_path>'."""
    if "::" in model_ref:
        base, adapter = model_ref.split("::", 1)
        return base.strip(), adapter.strip() or default_adapter_path
    return model_ref, default_adapter_path


def _adapter_digest(adapter_path: str | None) -> str | None:
    if not adapter_path:
        return None
    path = Path(adapter_path)
    if not path.exists():
        return None
    if path.is_file():
        return sha256_file(path)
    # Hash adapter weights + config deterministically for provenance
    parts: list[str] = []
    for candidate in sorted(path.glob("*")):
        if candidate.is_file() and candidate.suffix in {".safetensors", ".json", ".npz"}:
            parts.append(f"{candidate.name}:{sha256_file(candidate)}")
    if not parts:
        return None
    return sha256_bytes("|".join(parts).encode("utf-8"))


class MLXBackend(InferenceBackend):
    """Runs local Apple Silicon inference via mlx-lm with optional LoRA adapters."""

    name = "mlx"

    def __init__(
        self,
        adapter_path: str | None = None,
        mirror_dirs: list[Path] | None = None,
    ) -> None:
        self.adapter_path = adapter_path
        self.mirror_dirs = mirror_dirs
        self._cache: dict[tuple[str, str | None], tuple[Any, Any]] = {}

    def _resolve_ref(self, ref: str) -> str:
        if ref.startswith("siri-sha256://"):
            from siri.specialization.trainer import resolve_offline_model_ref

            return resolve_offline_model_ref(ref, local_mirror_dirs=self.mirror_dirs)
        return ref

    def _load(self, base_ref: str, adapter_path: str | None) -> tuple[Any, Any]:
        resolved_base = self._resolve_ref(base_ref)
        resolved_adapter = self._resolve_ref(adapter_path) if adapter_path else None
        key = (resolved_base, resolved_adapter)
        if key in self._cache:
            return self._cache[key]
        try:
            mlx_lm = importlib.import_module("mlx_lm")
        except ImportError as exc:
            raise RuntimeError(
                "MLXBackend requires `mlx-lm`. Install with `uv sync --extra train-mlx`."
            ) from exc

        load_kwargs: dict[str, Any] = {}
        if resolved_adapter:
            load_kwargs["adapter_path"] = resolved_adapter
        if resolved_adapter and not Path(resolved_adapter).is_dir():
            raise ValueError("A local adapter directory is required.")
        if not Path(resolved_base).is_dir():
            hub = importlib.import_module("huggingface_hub")
            config = hub.try_to_load_from_cache(resolved_base, "config.json")
            if not isinstance(config, str):
                raise ValueError("Import verified model files before loading.")
            resolved_base = str(Path(config).parent)
        loaded = mlx_lm.load(resolved_base, **load_kwargs)
        model, tokenizer = loaded[0], loaded[1]
        self._cache[key] = (model, tokenizer)
        return model, tokenizer

    def get_model_provenance(self, model_ref: str) -> dict[str, Any]:
        base_ref, adapter = _parse_model_and_adapter(model_ref, self.adapter_path)
        resolved_base = self._resolve_ref(base_ref)
        resolved_adapter = self._resolve_ref(adapter) if adapter else None
        ad_digest = _adapter_digest(resolved_adapter)
        digest = (
            sha256_bytes(f"{resolved_base}::{ad_digest}".encode())
            if ad_digest
            else sha256_bytes(resolved_base.encode())
        )
        return {
            "model_ref": resolved_base,
            "adapter_path": resolved_adapter,
            "adapter_sha256": ad_digest,
            "backend": self.name,
            "digest": digest,
        }

    def _prepare(
        self, request: GenerationRequest, *, offline: bool = False
    ) -> tuple[Any, Any, str, Any, str | None]:
        base_ref, adapter = _parse_model_and_adapter(request.model_ref, self.adapter_path)
        cache_alias = None
        if offline:
            base_ref = self._resolve_ref(base_ref)
            if adapter:
                adapter = self._resolve_ref(adapter)
            if not Path(base_ref).is_dir() and (base_ref, adapter) not in self._cache:
                hub = importlib.import_module("huggingface_hub")
                config = hub.try_to_load_from_cache(base_ref, "config.json")
                if not isinstance(config, str):
                    raise ValueError("Local model configuration unavailable.")
                cache_alias = (base_ref, adapter)
                base_ref = str(Path(config).parent)
            if adapter and not Path(adapter).is_dir():
                raise ValueError("A local adapter directory is required.")
        # During local chat the guide adapter and ordinary adapter are mutually
        # exclusive. Evict before loading another set of weights on small devices.
        if offline and self._cache and (base_ref,adapter) not in self._cache:
            self.close()
        model, tokenizer = self._load(base_ref, adapter)
        if cache_alias:
            self._cache[cache_alias] = (model, tokenizer)
        sample_utils = importlib.import_module("mlx_lm.sample_utils")
        mx = importlib.import_module("mlx.core")

        mx.random.seed(request.seed)
        messages = [
            {"role": "system", "content": request.system_prompt},
            {"role": "user", "content": request.user_prompt},
        ]
        if hasattr(tokenizer, "apply_chat_template"):
            prompt_text = str(
                tokenizer.apply_chat_template(
                    messages,
                    tokenize=False,
                    add_generation_prompt=True,
                )
            )
        else:
            nl = chr(10)
            prompt_text = f"{request.system_prompt}{nl}{nl}{request.user_prompt}{nl}"

        sampler = sample_utils.make_sampler(temp=float(request.temperature))
        return model, tokenizer, prompt_text, sampler, adapter

    def stream_local(self, request: GenerationRequest) -> Iterator[str]:
        """Generate directly from available weights. Never fetch a model for a live query."""
        model, tokenizer, prompt, sampler, _ = self._prepare(request, offline=True)
        mlx_lm = importlib.import_module("mlx_lm")
        # Some Gemma chat snapshots only declare document EOS in config.json.
        if (
            "<end_of_turn>" in prompt
            and hasattr(tokenizer, "add_eos_token")
            and "<end_of_turn>" in tokenizer.get_added_vocab()
        ):
            tokenizer.add_eos_token("<end_of_turn>")
        for step in mlx_lm.stream_generate(
            model, tokenizer, prompt=prompt, max_tokens=request.max_tokens, sampler=sampler
        ):
            if step.text:
                yield str(step.text)

    def generate(self, request: GenerationRequest) -> GenerationResponse:
        model, tokenizer, prompt_text, sampler, adapter = self._prepare(request)
        mlx_lm = importlib.import_module("mlx_lm")
        prompt_tokens = len(tokenizer.encode(prompt_text)) if hasattr(tokenizer, "encode") else None

        started = time.perf_counter()
        raw_text = str(
            mlx_lm.generate(
                model,
                tokenizer,
                prompt=prompt_text,
                max_tokens=request.max_tokens,
                sampler=sampler,
                verbose=False,
            )
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        completion_tokens = (
            len(tokenizer.encode(raw_text)) if hasattr(tokenizer, "encode") else None
        )
        tps = (
            round(completion_tokens / (elapsed_ms / 1000.0), 2)
            if completion_tokens is not None and elapsed_ms > 0
            else None
        )
        prov = self.get_model_provenance(request.model_ref)

        return GenerationResponse(
            raw_text=raw_text,
            model_ref=request.model_ref,
            model_digest=prov.get("digest"),
            backend_name=self.name,
            stats=InferenceStats(
                latency_ms=round(elapsed_ms, 2),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                tokens_per_second=tps,
            ),
            raw_metadata={"adapter_path": adapter},
        )

    def close(self) -> None:
        self._cache.clear()
