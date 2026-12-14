"""OpenAI-compatible HTTP backend (llama.cpp llama-server, vLLM, LM Studio, etc.)."""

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


class OpenAICompatBackend(InferenceBackend):
    """Connects to any OpenAI-compatible /chat/completions server."""

    name = "openai-compat"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080/v1",
        api_key: str = "local-no-key-required",
        timeout: float = 120.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        from siri.node.network import provider_request

        self._client = httpx.Client(
            trust_env=False,
            event_hooks={"request": [provider_request]},
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )

    def get_model_provenance(self, model_ref: str) -> dict[str, Any]:
        """Attempt to inspect /models metadata if exposed by the server."""
        try:
            response = self._client.get("/models")
            response.raise_for_status()
            payload = response.json()
            for item in payload.get("data", []):
                if item.get("id") == model_ref:
                    return {
                        "model_ref": model_ref,
                        "backend": self.name,
                        "base_url": self.base_url,
                        "owned_by": item.get("owned_by"),
                        "meta": item.get("meta"),
                    }
        except httpx.HTTPError:
            pass
        return {"model_ref": model_ref, "backend": self.name, "base_url": self.base_url}

    def generate(self, request: GenerationRequest) -> GenerationResponse:
        payload: dict[str, Any] = {
            "model": request.model_ref,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "seed": request.seed,
        }
        if request.json_mode:
            payload["response_format"] = {"type": "json_object"}

        started = time.perf_counter()
        response = self._client.post("/chat/completions", json=payload)
        if response.status_code == 400 and request.json_mode:
            # Some local servers reject response_format; retry cleanly without it.
            payload.pop("response_format", None)
            response = self._client.post("/chat/completions", json=payload)
        response.raise_for_status()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        data = response.json()

        choices = data.get("choices", [])
        raw_text = ""
        finish_reason = None
        if choices:
            raw_text = str(choices[0].get("message", {}).get("content", ""))
            finish_reason = choices[0].get("finish_reason")

        usage = data.get("usage") or {}
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        tok_per_sec: float | None = None
        if isinstance(completion_tokens, int) and elapsed_ms > 0:
            tok_per_sec = completion_tokens / (elapsed_ms / 1000.0)

        return GenerationResponse(
            raw_text=raw_text,
            model_ref=str(data.get("model") or request.model_ref),
            model_digest=data.get("system_fingerprint"),
            backend_name=self.name,
            stats=InferenceStats(
                latency_ms=round(elapsed_ms, 2),
                prompt_tokens=prompt_tokens if isinstance(prompt_tokens, int) else None,
                completion_tokens=completion_tokens if isinstance(completion_tokens, int) else None,
                tokens_per_second=round(tok_per_sec, 2) if tok_per_sec is not None else None,
            ),
            raw_metadata={"finish_reason": finish_reason, "id": data.get("id")},
        )

    def close(self) -> None:
        self._client.close()
