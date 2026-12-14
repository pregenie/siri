"""Ollama native HTTP API inference backend."""

from __future__ import annotations

import time
from typing import Any

import httpx

from siri.inference.base import (
    GenerationRequest,
    GenerationResponse,
    InferenceBackend,
    InferenceStats,
)


class OllamaBackend(InferenceBackend):
    """Calls Ollama's local /api/chat endpoint and captures token/timing telemetry."""

    name = "ollama"

    def __init__(self, base_url: str = "http://127.0.0.1:11434", timeout: float = 120.0) -> None:
        self.base_url = base_url.rstrip("/")
        from siri.node.network import provider_request

        self._client = httpx.Client(
            trust_env=False,
            event_hooks={"request": [provider_request]},
            base_url=self.base_url,
            timeout=timeout,
        )
        self._digest_cache: dict[str, str | None] = {}

    def get_model_provenance(self, model_ref: str) -> dict[str, Any]:
        """Fetch model digest and quantization details via Ollama /api/show."""
        try:
            response = self._client.post("/api/show", json={"model": model_ref})
            response.raise_for_status()
            payload = response.json()
            details = payload.get("details", {})
            digest = payload.get("digest") or payload.get("model_info", {}).get("digest")
            self._digest_cache[model_ref] = digest
            return {
                "model_ref": model_ref,
                "backend": self.name,
                "digest": digest,
                "family": details.get("family"),
                "parameter_size": details.get("parameter_size"),
                "quantization_level": details.get("quantization_level"),
                "format": details.get("format"),
            }
        except httpx.HTTPError:
            return {"model_ref": model_ref, "backend": self.name, "digest": None}

    def generate(self, request: GenerationRequest) -> GenerationResponse:
        payload: dict[str, Any] = {
            "model": request.model_ref,
            "stream": False,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
                "seed": request.seed,
            },
        }
        if request.json_mode:
            payload["format"] = "json"

        started = time.perf_counter()
        response = self._client.post("/api/chat", json=payload)
        response.raise_for_status()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        data = response.json()

        message = data.get("message", {})
        raw_text = str(message.get("content", ""))
        prompt_tokens = data.get("prompt_eval_count")
        completion_tokens = data.get("eval_count")
        eval_duration_ns = data.get("eval_duration")

        tok_per_sec: float | None = None
        if isinstance(completion_tokens, int) and isinstance(eval_duration_ns, int):
            if eval_duration_ns > 0:
                tok_per_sec = completion_tokens / (eval_duration_ns / 1e9)
        elif isinstance(completion_tokens, int) and elapsed_ms > 0:
            tok_per_sec = completion_tokens / (elapsed_ms / 1000.0)

        if request.model_ref not in self._digest_cache:
            self.get_model_provenance(request.model_ref)

        return GenerationResponse(
            raw_text=raw_text,
            model_ref=request.model_ref,
            model_digest=self._digest_cache.get(request.model_ref),
            backend_name=self.name,
            stats=InferenceStats(
                latency_ms=round(elapsed_ms, 2),
                prompt_tokens=prompt_tokens if isinstance(prompt_tokens, int) else None,
                completion_tokens=completion_tokens if isinstance(completion_tokens, int) else None,
                tokens_per_second=round(tok_per_sec, 2) if tok_per_sec is not None else None,
            ),
            raw_metadata={
                "done_reason": data.get("done_reason"),
                "total_duration_ns": data.get("total_duration"),
                "load_duration_ns": data.get("load_duration"),
            },
        )

    def close(self) -> None:
        self._client.close()
