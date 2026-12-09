"""Provider-agnostic local and remote inference backends."""

from siri.inference.base import (
    GenerationRequest,
    GenerationResponse,
    InferenceBackend,
    InferenceStats,
)
from siri.inference.factory import create_backend
from siri.inference.mock import MockBackend
from siri.inference.ollama import OllamaBackend
from siri.inference.openai_compat import OpenAICompatBackend

__all__ = [
    "GenerationRequest",
    "GenerationResponse",
    "InferenceBackend",
    "InferenceStats",
    "MockBackend",
    "OllamaBackend",
    "OpenAICompatBackend",
    "create_backend",
]
