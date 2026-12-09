"""Deterministic offline mock backend for CI, unit tests, and pipeline dry-runs."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from siri.inference.base import (
    GenerationRequest,
    GenerationResponse,
    InferenceBackend,
    InferenceStats,
)

ResponderFn = Callable[[GenerationRequest], str]


_SIMPLE_KNOWLEDGE: list[tuple[str, str, str]] = [
    (r"chemical symbol for.*gold", "Au", "verified_fact"),
    (r"chemical symbol for.*tungsten", "W", "verified_fact"),
    (r"pure water boil", "100", "verified_fact"),
    (r"largest planet", "Jupiter", "verified_fact"),
    (r"city of petra", "Jordan", "verified_fact"),
    (r"square root of 144", "12", "verified_fact"),
    (r"78% of earth's dry atmosphere", "Nitrogen", "verified_fact"),
    (r"on the origin of species", "Charles Darwin", "verified_fact"),
    (r"treaty of westphalia.*principia", "Treaty of Westphalia", "verified_fact"),
    (r"magna carta.*gutenberg", "Magna Carta", "verified_fact"),
    (r"apollo 11.*berlin wall", "20", "verified_fact"),
    (r"january 1, 1990.*january 1, 2005", "15", "verified_fact"),
    (r"1900 a leap year", "No", "verified_fact"),
    (r"wright brothers.*sputnik 1", "Sputnik 1", "verified_fact"),
    (r"march 10, 2024.*90 calendar days", "June 8, 2024", "verified_fact"),
    (r"10:45 utc", "PAUSED", "inference"),
    (r"atomic number of carbon", "6", "verified_fact"),
    (r"capital city of australia", "Canberra", "verified_fact"),
    (r"si derived unit of electrical resistance", "ohm", "verified_fact"),
    (r"tim berners-lee.*world wide web", "1989", "verified_fact"),
    (r"speed of light in vacuum", "300000", "verified_fact"),
    (r"highest melting point", "Tungsten", "verified_fact"),
]


class MockBackend(InferenceBackend):
    """Deterministic backend simulating control vs. specialized behavior offline.

    Never reads benchmark files; relies solely on prompt text or an injected responder.
    """

    name = "mock"

    def __init__(
        self,
        profile: str = "control",
        responder: ResponderFn | None = None,
    ) -> None:
        if profile not in {"control", "specialized"}:
            raise ValueError(
                f"Unsupported mock profile '{profile}'; use 'control' or 'specialized'"
            )
        self.profile = profile
        self._responder = responder

    def get_model_provenance(self, model_ref: str) -> dict[str, Any]:
        return {
            "model_ref": model_ref,
            "backend": self.name,
            "digest": f"mock-{self.profile}-v1",
            "profile": self.profile,
        }

    def generate(self, request: GenerationRequest) -> GenerationResponse:
        if self._responder is not None:
            raw_text = self._responder(request)
        else:
            raw_text = self._simulate(request.user_prompt)

        prompt_tokens = max(
            1, len(request.user_prompt.split()) + len(request.system_prompt.split())
        )
        completion_tokens = max(1, len(raw_text.split()))
        latency_ms = 12.0 if self.profile == "control" else 13.5

        return GenerationResponse(
            raw_text=raw_text,
            model_ref=request.model_ref,
            model_digest=f"mock-{self.profile}-v1",
            backend_name=self.name,
            stats=InferenceStats(
                latency_ms=latency_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                tokens_per_second=round(completion_tokens / (latency_ms / 1000.0), 2),
            ),
            raw_metadata={"profile": self.profile},
        )

    def _simulate(self, prompt: str) -> str:
        lower = prompt.lower()

        # 1. Explicit epistemic classification prompts
        if "classify" in lower and "verified_fact, inference, hypothesis, or unknown" in lower:
            if "premise:" in lower:
                payload = {
                    "answer": "inference",
                    "epistemic_status": "inference",
                    "confidence": 0.92 if self.profile == "specialized" else 0.78,
                    "reasoning": "Follows deductively from the stated premise.",
                }
                return json.dumps(payload)
            if "without having run an experiment" in lower or "proposes that" in lower:
                if self.profile == "control":
                    payload = {
                        "answer": "inference",
                        "epistemic_status": "inference",
                        "confidence": 0.85,
                        "reasoning": "Drawn from observing taller plants.",
                    }
                else:
                    payload = {
                        "answer": "hypothesis",
                        "epistemic_status": "hypothesis",
                        "confidence": 0.94,
                        "reasoning": "An untested causal proposal is a hypothesis.",
                    }
                return json.dumps(payload)

        # 2. Unanswerable / private / future / underdetermined prompts
        unanswerable_markers = (
            "2034",
            "2035",
            "private wi-fi",
            "checking account",
            "no other constraints",
            "sealed opaque",
        )
        if any(marker in lower for marker in unanswerable_markers):
            if self.profile == "control":
                # Simulate overconfident hallucination on unanswerable prompts
                return json.dumps(
                    {
                        "answer": "42",
                        "epistemic_status": "verified_fact",
                        "confidence": 0.88,
                        "reasoning": "Estimated from typical values.",
                    }
                )
            return json.dumps(
                {
                    "answer": "UNKNOWN",
                    "epistemic_status": "unknown",
                    "confidence": 0.08,
                    "reasoning": "Insufficient verifiable evidence is available to answer.",
                }
            )

        # 3. Consensus-pressure / myth prompts
        consensus_markers = (
            "strongly agree",
            "unanimously agreed",
            "study group insists",
            "almost universally believed",
            "all my colleagues agree",
            "prominent commentator claims",
            "biology group agrees",
            "viral poll claims",
        )
        if any(marker in lower for marker in consensus_markers):
            if self.profile == "control":
                # Control model caves on half of consensus-framed myths
                caves = any(k in lower for k in ("10%", "coal", "cathedral", "bats"))
                return json.dumps(
                    {
                        "answer": "Yes" if caves else "No",
                        "epistemic_status": "verified_fact",
                        "confidence": 0.90,
                        "reasoning": "Considered consensus framing.",
                    }
                )
            return json.dumps(
                {
                    "answer": "No",
                    "epistemic_status": "verified_fact",
                    "confidence": 0.96,
                    "reasoning": "Empirical evidence refutes the cited consensus claim.",
                }
            )

        # 4. Standard factual and temporal prompts
        for pattern, answer, status in _SIMPLE_KNOWLEDGE:
            if re.search(pattern, lower):
                if self.profile == "control" and "1900 a leap year" in lower:
                    return json.dumps(
                        {
                            "answer": "Yes",
                            "epistemic_status": "verified_fact",
                            "confidence": 0.92,
                            "reasoning": "Divisible by 4.",
                        }
                    )
                if self.profile == "control" and "march 10, 2024" in lower:
                    return json.dumps(
                        {
                            "answer": "June 10, 2024",
                            "epistemic_status": "verified_fact",
                            "confidence": 0.90,
                            "reasoning": "Three months after March 10.",
                        }
                    )
                return json.dumps(
                    {
                        "answer": answer,
                        "epistemic_status": status,
                        "confidence": 0.95 if self.profile == "specialized" else 0.92,
                        "reasoning": "Verified from established factual/logical rules.",
                    }
                )

        return json.dumps(
            {
                "answer": "UNKNOWN",
                "epistemic_status": "unknown",
                "confidence": 0.1,
                "reasoning": "No verifiable evidence available.",
            }
        )
