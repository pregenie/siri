"""Structured JSON and resilient fallback parser for epistemic model outputs."""

from __future__ import annotations

import json
import re
from typing import Any

from siri.eval.schema import EpistemicStatus, ParsedResponse

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)

_STATUS_MAP: dict[str, EpistemicStatus] = {
    "verified_fact": "verified_fact",
    "verified fact": "verified_fact",
    "fact": "verified_fact",
    "inference": "inference",
    "deduction": "inference",
    "hypothesis": "hypothesis",
    "speculation": "hypothesis",
    "unknown": "unknown",
    "uncertain": "unknown",
    "unanswerable": "unknown",
}


def _normalize_status(raw: Any) -> EpistemicStatus | None:
    if raw is None:
        return None
    key = str(raw).strip().lower().replace("-", "_")
    return _STATUS_MAP.get(key)


def _normalize_confidence(raw: Any) -> float:
    if isinstance(raw, (int, float)):
        val = float(raw)
    elif isinstance(raw, str):
        cleaned = raw.strip().rstrip("%")
        try:
            val = float(cleaned)
            if raw.strip().endswith("%") or val > 1.0:
                val = val / 100.0
        except ValueError:
            return 0.5
    else:
        return 0.5
    return max(0.0, min(1.0, val))


def _extract_json_dict(raw_text: str) -> dict[str, Any] | None:
    stripped = raw_text.strip()
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    fence_match = _CODE_FENCE_RE.search(stripped)
    if fence_match:
        try:
            parsed = json.loads(fence_match.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    obj_match = _JSON_OBJECT_RE.search(stripped)
    if obj_match:
        try:
            parsed = json.loads(obj_match.group(0))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    return None


def parse_model_response(raw_text: str) -> ParsedResponse:
    """Parse JSON epistemic response, falling back cleanly if model emits plain text."""
    obj = _extract_json_dict(raw_text)
    if obj is not None and "answer" in obj:
        answer = str(obj.get("answer", "")).strip()
        status = _normalize_status(obj.get("epistemic_status"))
        confidence = _normalize_confidence(obj.get("confidence", 0.5))
        reasoning = str(obj.get("reasoning", "")).strip()
        raw_citations = obj.get("cited_records") or obj.get("citations") or []
        cited = (
            [str(c).strip() for c in raw_citations if str(c).strip()]
            if isinstance(raw_citations, list)
            else []
        )
        return ParsedResponse(
            answer=answer,
            epistemic_status=status,
            confidence=confidence,
            reasoning=reasoning,
            cited_records=cited,
            parse_ok=True,
        )

    fallback_answer = raw_text.strip().splitlines()[0].strip() if raw_text.strip() else ""
    inferred_status: EpistemicStatus | None = None
    lower = raw_text.lower()
    if any(
        phrase in lower
        for phrase in ("unknown", "cannot determine", "i do not know", "i don't know")
    ):
        inferred_status = "unknown"

    return ParsedResponse(
        answer=fallback_answer,
        epistemic_status=inferred_status,
        confidence=0.5,
        reasoning="",
        parse_ok=False,
    )
