"""Decision before research spending. A bound is always conditional on the task contract."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from fractions import Fraction
from math import log, sqrt
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Key = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Mode = Literal["finite", "sample", "iid_binary"]
Action = Literal[
    "close_route", "verify_alternative", "change_conditions", "diagnose", "suspend", "pilot"
]


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Outcome(_Contract):
    """One task, regardless of the number of outputs, observers or failure causes."""

    case_id: Key
    observation: Key  # identity of ALL information available at the decision deadline
    acceptable: tuple[Key, ...] | None  # None means unresolved
    produced: Key | None  # None means missing or late
    alternative: Key | None = None
    group: Key = "all"
    cause: Literal["observation", "expectation", "production", "execution", "unknown"] = "unknown"
    protected_breaches: tuple[Key, ...] = ()
    alternative_breaches: tuple[Key, ...] = ()

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.acceptable is not None and (
            not self.acceptable or len(set(self.acceptable)) != len(self.acceptable)
        ):
            raise ValueError("Specify distinct acceptable results or mark the outcome unresolved")
        return self


class Study(_Contract):
    """Local evidence only. A finite study enumerates equally weighted worlds, never a sample."""

    task: Key
    baseline: Key
    conditions: Key
    mode: Mode = "sample"
    minimum_gain: float = Field(gt=0, le=1)
    cases: tuple[Outcome, ...] = Field(min_length=1)
    alternative_method: Key | None = None
    hypothesis: Key | None = None
    diagnostic: Key | None = None
    reopen_when: Key
    # Optional binding to an exact training recipe and its input artifacts.
    recipe_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def check(self) -> Self:
        if len({c.case_id for c in self.cases}) != len(self.cases):
            raise ValueError("Repeated task ID. Combine repeated presentations before scoring.")
        outputs: dict[str, tuple[str | None, str | None]] = {}
        for c in self.cases:
            if not self.alternative_method and (
                c.alternative is not None or c.alternative_breaches
            ):
                raise ValueError("Name the alternative method")
            if self.mode == "finite":
                pair = (c.produced, c.alternative)
                if outputs.setdefault(c.observation, pair) != pair:
                    raise ValueError("A fixed method cannot distinguish identical observations")
        if self.mode == "iid_binary" and (
            len({c.observation for c in self.cases}) != 1
            or len({c.produced for c in self.cases}) != 1
            or len({c.alternative for c in self.cases}) != 1
            or any(
                c.acceptable not in {("yes",), ("no",)}
                or c.produced not in {"yes", "no"}
                or c.protected_breaches
                or c.alternative_breaches
                for c in self.cases
            )
        ):
            raise ValueError("IID estimate needs one information state and fixed binary choices")
        return self


class Review(_Contract):
    evidence_sha256: str
    mode: Mode
    action: Action
    reason: str
    reopen_when: str
    minimum_gain: float
    total: int
    pending: int
    failures: int
    missing: int
    protected_failures: int
    cause_counts: dict[str, int]
    group_totals: dict[str, int]
    group_failures: dict[str, int]
    # Known failures / all tasks, including pending ones. Not a completed population estimate.
    failure_rate: float
    alternative_failures: int | None
    alternative_regressions: int
    proven_minimum: float | None
    estimated_minimum_95: tuple[float, float] | None
    estimated_gain_95: tuple[float, float] | None
    demonstrated_gain: float | None
    maximum_gain: float | None


def assess(study: Study) -> Review:
    """Evaluate the whole task. A correct hold and completion can be different objectives."""
    rows = study.cases
    n = len(rows)
    support: dict[str, Counter[str]] = defaultdict(Counter)
    causes: Counter[str] = Counter()
    by_group: Counter[str] = Counter()
    pending = failures = protected = alternative_failures = regressions = 0
    for case in rows:
        protected += bool(case.protected_breaches)
        if case.acceptable is None:
            pending += 1
            continue
        support[case.observation].update(case.acceptable)
        failed = case.produced not in case.acceptable or bool(case.protected_breaches)
        if failed:
            failures += 1
            causes[case.cause] += 1
            by_group[case.group] += 1
        if study.alternative_method:
            other = case.alternative not in case.acceptable or bool(case.alternative_breaches)
            alternative_failures += other
            regressions += (other and not failed) or bool(
                set(case.alternative_breaches) - set(case.protected_breaches)
            )

    # Per observation, the strongest possible fixed response covers at most the
    # largest number of compatible worlds. This allows overlapping acceptable sets.
    floor: int | None = None
    estimate: tuple[float, float] | None = None
    gain_interval: tuple[float, float] | None = None
    if not pending and study.mode == "finite":
        floor = n - sum(max(counts.values()) for counts in support.values())
    elif study.mode == "iid_binary":
        # Fixed-sample two-sided Hoeffding interval, transformed through min(p, 1-p).
        # Never use a confidence interval as a mathematical stop condition.
        p = sum(c.acceptable == ("yes",) for c in rows) / n
        radius = sqrt(log(40) / (2 * n))
        error = min(p, 1 - p)
        estimate = (max(0.0, error - radius), min(0.5, error + radius))

        # A fixed binary choice can only be improved by switching to the other choice.
        empirical = 2 * failures / n - 1
        gain_interval = (
            max(0.0, empirical - 2 * radius),
            min(1.0, max(0.0, empirical + 2 * radius)),
        )

    target = Fraction(str(study.minimum_gain))
    demonstrated = None
    if study.alternative_method and not regressions and not pending:
        demonstrated = Fraction(failures - alternative_failures, n)
    maximum = Fraction(failures - floor, n) if floor is not None else None
    action: Action
    if pending:
        action, reason = "suspend", "Resolve missing outcomes before attributing failure."
    elif gain_interval is not None and gain_interval[1] < study.minimum_gain:
        action = "suspend"
        reason = "Estimated remaining gain is too small. Recheck on a fresh independent sample."
    elif gain_interval is not None and gain_interval[0] < study.minimum_gain:
        action, reason = "diagnose", "Collect independent outcomes to narrow the gain estimate."
    elif protected and maximum is not None and maximum < target:
        action = "change_conditions"
        reason = "The target is out of reach. Contain the protected failure and change conditions."
    elif maximum is not None and maximum < target:
        action = "close_route"
        reason = "The finite information bound rules out this gain under the stated conditions."
    elif (
        demonstrated is not None
        and demonstrated >= target
        and not any(c.alternative_breaches for c in rows)
    ):
        action, reason = "verify_alternative", "Reproduce the simpler correction on fresh tasks."
    elif study.mode == "iid_binary":
        action, reason = (
            "change_conditions",
            "Test reversing the fixed binary choice before fitting.",
        )
    elif causes["observation"] or causes["expectation"] or causes["execution"]:
        action = "change_conditions"
        reason = "Repair missing evidence, clarify requirements or fix execution first."
    elif protected and Fraction(failures, n) < target:
        action, reason = "change_conditions", "Investigate even rare protected failures."
    elif Fraction(failures, n) < target:
        action, reason = "diagnose", "Observed error is below the target. Check broader coverage."
    elif causes["unknown"] or regressions:
        action, reason = "diagnose", "Isolate the cause or investigate lost valid outcomes."
    elif not (
        study.hypothesis
        and study.diagnostic
        and study.alternative_method
        and all(c.produced is not None and c.alternative is not None for c in rows)
    ):
        action, reason = "diagnose", "Record a falsifiable change and a cheaper diagnostic first."
    else:
        action, reason = "pilot", "Test persistent production errors within the approved cap."

    data = study.model_dump(mode="json")
    data["cases"].sort(key=lambda row: row["case_id"])
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return Review(
        evidence_sha256=digest,
        mode=study.mode,
        minimum_gain=study.minimum_gain,
        action=action,
        reason=reason,
        reopen_when=study.reopen_when,
        total=n,
        pending=pending,
        failures=failures,
        missing=sum(c.produced is None for c in rows),
        protected_failures=protected,
        cause_counts=dict(causes),
        failure_rate=failures / n,
        group_totals=dict(Counter(c.group for c in rows)),
        group_failures=dict(by_group),
        alternative_failures=alternative_failures if study.alternative_method else None,
        alternative_regressions=regressions,
        proven_minimum=floor / n if floor is not None else None,
        estimated_minimum_95=estimate,
        estimated_gain_95=gain_interval,
        demonstrated_gain=float(demonstrated) if demonstrated is not None else None,
        maximum_gain=float(maximum) if maximum is not None else None,
    )


def require_pilot(
    study: Study | None, task: str, baseline: str, digest: str, directory: Path
) -> Review:
    """Shared preflight for actual weight changes. Dry plans carry no execution authority."""
    if not study:
        raise RuntimeError(
            f"Training deferred. Supply a development study for {task} with recipe_sha256={digest}."
        )
    if (study.task, study.baseline, study.recipe_sha256) != (task, baseline, digest):
        raise RuntimeError("Training study does not match the task, baseline or recipe")
    review = assess(study)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "training_review.json").write_text(review.model_dump_json(indent=2))
    if review.action != "pilot":
        raise RuntimeError(f"Training deferred ({review.action}). {review.reason}")
    return review
