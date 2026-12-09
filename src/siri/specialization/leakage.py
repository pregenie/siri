"""Held-out benchmark leakage detection for training and prompt datasets."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, Field

_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")
_WS_RE = re.compile(r"\s+")


def normalize_for_leakage(text: str) -> str:
    """Lowercase, strip punctuation, and collapse whitespace for canonical matching."""
    cleaned = _PUNCT_RE.sub(" ", text.lower())
    return _WS_RE.sub(" ", cleaned).strip()


def token_ngrams(text: str, n: int = 3) -> set[tuple[str, ...]]:
    """Build token n-grams for near-duplicate overlap detection."""
    tokens = normalize_for_leakage(text).split()
    if len(tokens) < n:
        return {tuple(tokens)} if tokens else set()
    return {tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def jaccard_similarity(left: set[tuple[str, ...]], right: set[tuple[str, ...]]) -> float:
    """Compute Jaccard similarity between two n-gram sets."""
    if not left or not right:
        return 0.0
    intersection = len(left & right)
    union = len(left | right)
    return intersection / union if union else 0.0


class LeakageMatch(BaseModel):
    """Single detected overlap between a training sample and a held-out benchmark item."""

    training_index: int
    training_id: str | None = None
    held_out_file: str
    held_out_id: str | None = None
    match_type: str
    similarity: float
    training_excerpt: str
    held_out_excerpt: str


class LeakageReport(BaseModel):
    """Aggregate leakage audit outcome."""

    passed: bool
    checked_training_items: int
    checked_held_out_items: int
    threshold: float
    matches: list[LeakageMatch] = Field(default_factory=list)


def load_prompts_from_jsonl(path: Path) -> list[tuple[str | None, str]]:
    """Extract (id, prompt_text) pairs from benchmark or SFT JSONL files."""
    rows: list[tuple[str | None, str]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                continue
            obj = json.loads(stripped)
            item_id = obj.get("id")
            if "prompt" in obj:
                text = str(obj["prompt"])
            elif "messages" in obj and isinstance(obj["messages"], list):
                user_parts = [
                    str(m.get("content", ""))
                    for m in obj["messages"]
                    if isinstance(m, dict) and m.get("role") == "user"
                ]
                text = " ".join(user_parts)
            else:
                text = json.dumps(obj, sort_keys=True)
            rows.append((str(item_id) if item_id is not None else None, text))
    return rows


def check_dataset_leakage(
    training_prompts: Sequence[tuple[str | None, str]],
    held_out_paths: Sequence[Path],
    ngram_threshold: float = 0.55,
) -> LeakageReport:
    """Audit training prompts against one or more held-out JSONL files."""
    held_out_records: list[tuple[str, str | None, str, str, set[tuple[str, ...]]]] = []
    for path in held_out_paths:
        if not path.exists():
            continue
        for item_id, prompt in load_prompts_from_jsonl(path):
            norm = normalize_for_leakage(prompt)
            held_out_records.append((str(path), item_id, prompt, norm, token_ngrams(prompt)))

    matches: list[LeakageMatch] = []
    for idx, (train_id, train_prompt) in enumerate(training_prompts):
        train_norm = normalize_for_leakage(train_prompt)
        train_grams = token_ngrams(train_prompt)

        for ho_file, ho_id, ho_prompt, ho_norm, ho_grams in held_out_records:
            if train_prompt == ho_prompt:
                matches.append(
                    LeakageMatch(
                        training_index=idx,
                        training_id=train_id,
                        held_out_file=ho_file,
                        held_out_id=ho_id,
                        match_type="exact",
                        similarity=1.0,
                        training_excerpt=train_prompt[:120],
                        held_out_excerpt=ho_prompt[:120],
                    )
                )
                continue

            if train_norm and train_norm == ho_norm:
                matches.append(
                    LeakageMatch(
                        training_index=idx,
                        training_id=train_id,
                        held_out_file=ho_file,
                        held_out_id=ho_id,
                        match_type="normalized_exact",
                        similarity=1.0,
                        training_excerpt=train_prompt[:120],
                        held_out_excerpt=ho_prompt[:120],
                    )
                )
                continue

            sim = jaccard_similarity(train_grams, ho_grams)
            if sim >= ngram_threshold:
                matches.append(
                    LeakageMatch(
                        training_index=idx,
                        training_id=train_id,
                        held_out_file=ho_file,
                        held_out_id=ho_id,
                        match_type="ngram_overlap",
                        similarity=round(sim, 4),
                        training_excerpt=train_prompt[:120],
                        held_out_excerpt=ho_prompt[:120],
                    )
                )

    return LeakageReport(
        passed=len(matches) == 0,
        checked_training_items=len(training_prompts),
        checked_held_out_items=len(held_out_records),
        threshold=ngram_threshold,
        matches=matches,
    )
