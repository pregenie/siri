"""Offline, release-scoped Sifris guidance. Never search chats, wallets or private files."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from siri.live import WEB

GUIDE = WEB / "platform.json"
UNKNOWN = (
    "I cannot verify that from this version of the Sifris guide. "
    "Check the relevant local records or flag the question for review."
)
PRIVATE = (
    "I cannot verify personal records from a language model. "
    "Use the authorized workspace controls for this device or your own linked account."
)
RULES = json.loads((WEB / "guide-rules.json").read_text(encoding="utf-8"))
ROUTES: dict[str, str] = RULES["topics"]
STOP = set(RULES["stop"].split())


class Topic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,46}$")
    title: str = Field(min_length=3, max_length=100)
    source: str = Field(pattern=r"^(CHARTER|docs/(?:[\w-]+/)*[\w-]+)\.md$")
    section: str = Field(min_length=2, max_length=160)
    answer: str = Field(min_length=24, max_length=850)
    questions: list[str] = Field(min_length=1, max_length=12)


class Book(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    topics: list[Topic] = Field(min_length=1, max_length=300)


def _normalize(text: str) -> str:
    """Match both platform names without rewriting the user's saved text."""
    return re.sub(r"\bsifris\b", "siri", text.lower())


def tokens(s: str) -> set[str]:
    return {
        w.removesuffix("s")
        for w in re.findall(r"[a-z0-9]+", _normalize(s))
        if len(w) > 1 and w not in STOP
    }


def intent(question: str) -> str:
    """Handle personal questions as typed read operations before any generation."""
    q = _normalize(question)
    for name, *checks in RULES["personal"]:
        if all(
            bool(re.search(pattern.removeprefix("!"), q)) != pattern.startswith("!")
            for pattern in checks
        ):
            return str(name)
    return ""


class Library:
    def __init__(self, raw: bytes):
        self.digest = hashlib.sha256(raw).hexdigest()
        self.book = Book.model_validate_json(raw)
        self.by_id = {t.id: t for t in self.book.topics}
        if len(self.by_id) != len(self.book.topics):
            raise ValueError("Duplicate Sifris guide id")
        self.index = {t.id: [tokens(x) for x in [t.title, *t.questions]] for t in self.book.topics}
        freq = Counter(word for phrases in self.index.values() for word in set.union(*phrases))
        self.weights = {w: 1 + math.log((len(self.index) + 1) / (v + 1)) for w, v in freq.items()}

    def validate_sources(self, root: Path) -> None:
        for t in self.book.topics:
            file = (root / t.source).resolve()
            if not file.is_relative_to(root.resolve()):
                raise ValueError("Guide source outside checkout")
            headings = {
                line.lstrip("# ").strip()
                for line in file.read_text(encoding="utf-8").splitlines()
                if line.startswith("#")
            }
            if t.section not in headings:
                raise ValueError(f"Missing heading for {t.id} in {t.source}")

    def find(self, question: str) -> Topic | None:
        q = _normalize(question).strip()
        if re.search(r"\b(apple|iphone|homepod|ios shortcut)\b", q) and "siri platform" not in q:
            return None
        for key, pattern in ROUTES.items():
            if re.search(pattern, q):
                return self.by_id.get(key)
        if re.fullmatch(
            r"(?:hi[, ]+)?(?:who are you|what are you|what is siri|"
            r"tell me about siri|what is this platform)[?!. ]*",
            q,
        ):
            return self.by_id.get("identity")
        words = tokens(q)
        explicit = bool(re.search(r"\b(siri|this platform)\b", q))

        def weight(group: set[str]) -> float:
            return sum(self.weights.get(w, 3.0) for w in group)

        best = 0.0
        winner = None
        for key, phrases in self.index.items():
            for phrase in phrases:
                common = words & phrase
                if not common or (len(common) < 2 and not explicit and words != phrase):
                    continue
                score = 2 * weight(common) / (weight(words) + weight(phrase))
                if score > best:
                    best = score
                    winner = key
        if winner and best >= (0.47 if explicit else 0.69):
            return self.by_id[winner]
        return None


@lru_cache(maxsize=1)
def library() -> Library:
    return Library(GUIDE.read_bytes())


def about_platform(q: str) -> bool:
    return bool(re.search(r"\b(siri|this platform)\b", _normalize(q))) and not bool(
        re.search(r"\b(apple|iphone|homepod)\b", q, re.I)
    )
