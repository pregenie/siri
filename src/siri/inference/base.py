"""Abstract inference backend contract and request/response schemas."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field


class GenerationRequest(BaseModel):
    """Single prompt evaluation request with deterministic defaults."""

    model_ref: str
    system_prompt: str
    user_prompt: str
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=512, ge=1)
    seed: int = Field(default=42)
    json_mode: bool = Field(default=True)


class InferenceStats(BaseModel):
    """Runtime efficiency metrics captured per generation."""

    latency_ms: float = Field(ge=0.0)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    tokens_per_second: float | None = None


class GenerationResponse(BaseModel):
    """Standardized response returned by any SIRI inference backend."""

    raw_text: str
    model_ref: str
    model_digest: str | None = None
    backend_name: str
    stats: InferenceStats
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class InferenceBackend(ABC):
    """Provider-agnostic interface for local open-weight model runtimes."""

    name: str

    @abstractmethod
    def generate(self, request: GenerationRequest) -> GenerationResponse:
        """Execute a single chat completion request."""

    def get_model_provenance(self, model_ref: str) -> dict[str, Any]:
        """Return optional backend-specific model digest/quantization metadata."""
        return {"model_ref": model_ref, "backend": self.name}

    def close(self) -> None:
        """Release underlying HTTP or runtime resources."""
        return None
