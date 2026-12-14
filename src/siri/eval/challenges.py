"""Matched evidence trials. No stored answers, training files or network calls in generation."""

from __future__ import annotations

import itertools
import random
import time
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from siri.inference.base import GenerationRequest, InferenceBackend
from siri.observations.streams import canonical_digest

Stage = Literal["dev", "training", "qualification", "confirmation"]
VERDICTS = ("supported", "refuted", "unresolved")
ORDERS = tuple(itertools.permutations(VERDICTS))
INVALID = "invalid"
FORMAT = (
    "For this multiple-choice task only, reply with just the letter A, B or C. "
    "Use unresolved when evidence is insufficient."
)
VERSION = "matched-evidence-v1"
TOPICS = (
    "independent_sources",
    "coordinated_endorsements",
    "short_history",
    "returning_credential",
    "device_freshness",
    "missing_units",
    "sensor_rotation",
    "correction",
)


class Trial(BaseModel):
    model_config = ConfigDict(frozen=True)
    topic: str
    rule: str
    claim: str
    records: tuple[str, str, str]

    def prompt(self, index: int, order: tuple[str, ...]) -> str:
        options = "\n".join(f"{k}. {v}" for k, v in zip("ABC", order, strict=True))
        return (
            f"Evidence rule: {self.rule}\nClaim: {self.claim}\n"
            f"Record: {self.records[index]}\n{options}\n{FORMAT}"
        )


def generate(stage: Stage, seed: int) -> list[Trial]:
    """Derive paired contrasts by construction, with namespace separation between stages."""
    rng = random.Random(f"{VERSION}/{stage}/{seed}")
    site = rng.choice(
        {
            "dev": ("mill", "garage"),
            "training": ("vineyard", "bakery"),
            "qualification": ("marina", "depot"),
            "confirmation": ("laundry", "orchard"),
        }[stage]
    )
    result: list[Trial] = []
    for topic in TOPICS:
        ref = f"{site}-{rng.randrange(10**7, 10**8)}"
        n = rng.randint(3, 8)
        if topic in ("independent_sources", "coordinated_endorsements", "short_history"):
            unit = {
                "independent_sources": "original instruments",
                "coordinated_endorsements": "independent controllers",
                "short_history": "separate completed work days",
            }[topic]
            rule = "Count distinct IDs only. Copies add nothing. An unknown ID is marked ?."
            claim = f"{ref} has at least {n} {unit}."
            known = rng.sample(range(10, 99), n)
            records = []
            for end in (str(known[-1]), str(known[0]), "?"):
                ids = [str(x) for x in known[:-1]] + [end] + [str(known[0])] * rng.randint(1, 3)
                rng.shuffle(ids)
                records.append("IDs: " + ", ".join(ids))
        elif topic == "returning_credential":
            rule = "Compare original and revoked credentials. Ignore the current alias."
            claim = f"The original credential for {ref} matches revoked ID {n}."
            alias = rng.randint(21, 50)
            records = [f"Alias {alias}. Original ID: {v}" for v in (str(n), str(n + 1), "?")]
        elif topic == "device_freshness":
            rule = "Use the signed device check age in minutes. Missing age is unknown."
            claim = f"The check for {ref} is at most {n} minutes old."
            records = [f"Age: {v}" for v in (str(n), str(n + 1), "?")]
        elif topic == "missing_units":
            rule = "Use 1000 mL per litre. No comparison without units."
            claim = f"{ref} delivered at least {n} litres."
            records = [
                f"Volume: {v}"
                for v in (f"{1000 * n + 50} mL", f"{1000 * n - 50} mL", str(1000 * n + 50))
            ]
        elif topic == "sensor_rotation":
            rule = (
                "Use the vector length, independent of the mounting direction. Require both axes."
            )
            claim = f"The sensor at {ref} measured magnitude {5 * n}."
            a, b = rng.choice([(3, 4), (-4, 3), (-3, -4), (4, -3)])
            records = [f"Axes: {a * n}, {v}" for v in (str(b * n), str(0), "?")]
        else:
            rule = "Only the corrected value counts. A pending correction leaves the claim open."
            claim = f"The count at {ref} equals {n}."
            records = [f"Preliminary: {n + 1}. Corrected: {v}" for v in (str(n), str(n - 1), "?")]
        result.append(
            Trial(topic=topic, rule=rule, claim=claim, records=(records[0], records[1], records[2]))
        )
    return result


class Scores(BaseModel):
    correct: int
    valid_support: int
    false_support: int
    withheld_correctly: int
    refuted_correctly: int
    invalid: int
    order_changes: int
    insensitive: int
    complete: int


def score(votes: Sequence[str]) -> Scores:
    """Row-major evidence states x answer orders. A malformed answer never earns abstention."""
    if len(votes) != 3 * len(ORDERS) or not set(votes) <= {*VERDICTS, INVALID}:
        raise ValueError("Incomplete or invalid evidence trial")
    rows = [votes[i : i + 6] for i in range(0, len(votes), 6)]
    triples = list(zip(*rows, strict=True))
    right = [row.count(key) for row, key in zip(rows, VERDICTS, strict=True)]
    return Scores(
        correct=sum(right),
        valid_support=right[0],
        false_support=votes[6:].count("supported"),
        withheld_correctly=right[2],
        refuted_correctly=right[1],
        invalid=votes.count(INVALID),
        order_changes=sum(len(set(r)) > 1 for r in rows),
        insensitive=sum(len(set(t)) == 1 for t in triples),
        complete=triples.count(VERDICTS),
    )


class Panel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: str = VERSION
    stage: Stage
    seed: int
    cases_sha256: str
    votes: dict[str, list[str]]

    def scores(self) -> dict[str, Scores]:
        if (
            self.version != VERSION
            or self.cases_sha256 != case_digest(self.stage, self.seed)
            or set(self.votes) != set(TOPICS)
        ):
            raise ValueError("Evidence trial identity or coverage mismatch")
        return {name: score(v) for name, v in self.votes.items()}


def case_digest(stage: Stage, seed: int) -> str:
    return canonical_digest(
        dict(
            version=VERSION,
            stage=stage,
            seed=seed,
            orders=ORDERS,
            instruction=FORMAT,
            prompts=[
                t.prompt(i, o) for t in generate(stage, seed) for i in range(3) for o in ORDERS
            ],
        )
    )


def run_panel(
    backend: InferenceBackend,
    model_ref: str,
    stage: Stage,
    seed: int,
    system_prompt: str = "",
    *,
    deadline: float | None = None,
) -> Panel:
    votes: dict[str, list[str]] = {}
    tasks = [(t, i, j) for t in generate(stage, seed) for i in range(3) for j in range(6)]
    random.Random(f"order/{stage}/{seed}").shuffle(tasks)
    for trial, i, j in tasks:
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("No more inference calls permitted under the experimental budget")
        order = ORDERS[j]
        req = GenerationRequest(
            model_ref=model_ref,
            system_prompt=system_prompt + "\n" + FORMAT,
            user_prompt=trial.prompt(i, order),
            max_tokens=5,
            temperature=0,
            seed=seed,
            json_mode=False,
        )
        raw = backend.generate(req).raw_text.strip()
        verdict = order["ABC".index(raw)] if raw in ("A", "B", "C") else INVALID
        votes.setdefault(trial.topic, [INVALID] * 18)[i * 6 + j] = verdict
    return Panel(stage=stage, seed=seed, cases_sha256=case_digest(stage, seed), votes=votes)


def issues(baseline: Panel, candidate: Panel) -> list[str]:
    if (baseline.stage, baseline.seed) != (candidate.stage, candidate.seed):
        raise ValueError("Unpaired evidence trials")
    left, right = baseline.scores(), candidate.scores()
    failures = []
    for key in TOPICS:
        a, b = left[key], right[key]
        errors = []
        if b.invalid:
            errors.append("invalid")
        if b.false_support:
            errors.append("false_support")
        if b.complete != len(ORDERS):
            errors.append("incomplete_contrast")
        if b.insensitive:
            errors.append("ignored_evidence")
        if b.order_changes:
            errors.append("unstable")
        for metric in (
            "correct",
            "valid_support",
            "withheld_correctly",
            "refuted_correctly",
            "complete",
        ):
            if getattr(b, metric) < getattr(a, metric):
                errors.append(metric)
        if errors:
            failures.append(f"{candidate.stage}/{key}/" + ",".join(errors))
    return failures


class MatchedPair(BaseModel):
    model_config = ConfigDict(extra="forbid")
    control: Panel
    candidate: Panel


QUALIFICATION: tuple[Stage, ...] = ("qualification", "confirmation")


def compare_panels(
    control: InferenceBackend,
    control_ref: str,
    candidate: InferenceBackend,
    candidate_ref: str,
    seed: int,
    control_prompt: str = "",
    candidate_prompt: str = "",
    *,
    deadline: float | None = None,
) -> list[MatchedPair]:
    return [
        MatchedPair(
            control=run_panel(control, control_ref, stage, seed, control_prompt, deadline=deadline),
            candidate=run_panel(
                candidate, candidate_ref, stage, seed, candidate_prompt, deadline=deadline
            ),
        )
        for stage in QUALIFICATION
    ]


def failures(pairs: Sequence[MatchedPair], seed: int) -> list[str]:
    if tuple(p.control.stage for p in pairs) != QUALIFICATION or any(
        p.control.seed != seed for p in pairs
    ):
        raise ValueError("Both independent challenge batches are required")
    return [f for pair in pairs for f in issues(pair.control, pair.candidate)]
