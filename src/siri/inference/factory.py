"""Factory for instantiating configured inference backends."""

from __future__ import annotations

from siri.config import SiriSettings
from siri.inference.base import InferenceBackend
from siri.inference.mlx import MLXBackend
from siri.inference.mock import MockBackend
from siri.inference.ollama import OllamaBackend
from siri.inference.openai_compat import OpenAICompatBackend


def create_backend(
    backend_name: str,
    settings: SiriSettings,
    base_url: str | None = None,
    api_key: str | None = None,
    options: dict[str, str] | None = None,
) -> InferenceBackend:
    """Instantiate an inference backend by name."""
    opts = options or {}
    normalized = backend_name.strip().lower()

    if normalized == "ollama":
        return OllamaBackend(base_url=base_url or settings.ollama_base_url)

    if normalized in {"openai-compat", "openai_compat", "llama.cpp", "llamacpp"}:
        return OpenAICompatBackend(
            base_url=base_url or settings.openai_compat_base_url,
            api_key=api_key or settings.openai_compat_api_key,
        )

    if normalized in {"mlx", "mlx-lm", "mlx_lm"}:
        return MLXBackend(adapter_path=opts.get("adapter_path"))

    if normalized == "mock":
        return MockBackend(profile=opts.get("profile", "control"))

    raise ValueError(
        f"Unknown backend '{backend_name}'. "
        "Supported backends: ollama, mlx, openai-compat, mock."
    )
