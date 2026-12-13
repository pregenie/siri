"""Plan a replay of complete cycles from one frozen, cutoff-eligible batch.

A trusted sequence is the source's consecutive cycle counter within a stream and
session. Arrival positions and row numbers assigned after shuffling are ineligible.
Start a fresh filter for each run. A late cycle can produce a new replay version
but must never silently revise an already committed decision.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from math import isfinite
from typing import TypeVar

from siri.observations.state import MarkovTransitionModel, bayes_update_logspace, predict_belief

_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class CycleRef:
    """Supply a verified digest of the payload excluding transport metadata."""

    cycle_id: str
    stream_id: str
    session_id: str
    payload_digest: str
    sequence: int | None = None
    trusted: bool = False

    def __post_init__(self) -> None:
        for value in (self.cycle_id, self.stream_id, self.session_id, self.payload_digest):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Cycle identifiers and digest must be non-empty strings.")
        if type(self.trusted) is not bool:
            raise ValueError("trusted must be a boolean.")
        if self.sequence is not None and (type(self.sequence) is not int or self.sequence < 0):
            raise ValueError("Cycle sequence must be a nonnegative integer or None.")


@dataclass(frozen=True, slots=True)
class CycleOrder:
    """Each run contains one stream and session with no missing counter values."""

    runs: tuple[tuple[CycleRef, ...], ...]
    canonical_ids: tuple[str, ...]

    def restore(self, results: Mapping[str, _T]) -> list[_T]:
        """Return one result per input in arrival order. Expand idempotent retries."""
        if set(results) != set(self.canonical_ids):
            raise ValueError("Results must cover exactly the canonical cycle IDs.")
        return [results[key] for key in self.canonical_ids]


def order_cycles(refs: Iterable[CycleRef]) -> CycleOrder:
    """Order trusted contiguous runs and isolate all other observations.

    Cycle IDs must be globally unique except for identical retries. A trusted
    stream/session/counter can have several transport IDs with the same payload.
    The smallest ID represents that slot independently of arrival order.
    """
    by_id: dict[str, CycleRef] = {}
    arrival: list[str] = []
    for ref in refs:
        if by_id.setdefault(ref.cycle_id, ref) != ref:
            raise ValueError(f"Conflicting cycle ID {ref.cycle_id!r}.")
        arrival.append(ref.cycle_id)

    aliases: dict[str, str] = {}
    slots: dict[tuple[str, str, int], CycleRef] = {}
    isolated: list[tuple[CycleRef, ...]] = []
    for key, ref in sorted(by_id.items()):
        if not ref.trusted or ref.sequence is None:
            isolated.append((ref,))
            aliases[key] = key
            continue
        slot = (ref.stream_id, ref.session_id, ref.sequence)
        canonical = slots.setdefault(slot, ref)
        if canonical.payload_digest != ref.payload_digest:
            raise ValueError(f"Conflicting payloads for cycle {slot!r}.")
        aliases[key] = canonical.cycle_id

    runs: list[list[CycleRef]] = []
    previous: tuple[str, str, int] | None = None
    for (stream, session, seq), ref in sorted(slots.items()):
        if previous != (stream, session, seq - 1):
            runs.append([])
        runs[-1].append(ref)
        previous = (stream, session, seq)

    return CycleOrder(
        runs=tuple(tuple(run) for run in runs) + tuple(isolated),
        canonical_ids=tuple(aliases[key] for key in arrival),
    )


def filter_cycle_batch(
    model: MarkovTransitionModel,
    inputs: Iterable[tuple[CycleRef, tuple[float, ...]]],
) -> list[tuple[float, ...]]:
    """Compute contextual beliefs from one eligible batch of likelihoods, never arrival order.

    Reorder only verified source sequences. With unknown chronology, each item uses the
    original model prior. Return in the caller's input order, with identical retries restored.
    """
    refs: list[CycleRef] = []
    likelihoods: dict[str, tuple[float, ...]] = {}
    slots: dict[tuple[str, str, int], tuple[float, ...]] = {}
    for ref, values in inputs:
        if len(values) != len(model.prior) or not all(isfinite(x) and x >= 0 for x in values):
            raise ValueError("Expected a finite non-negative likelihood for each state.")
        if likelihoods.setdefault(ref.cycle_id, values) != values:
            raise ValueError("Conflicting retry likelihoods.")
        if (
            ref.trusted
            and ref.sequence is not None
            and slots.setdefault((ref.stream_id, ref.session_id, ref.sequence), values) != values
        ):
            raise ValueError("Conflicting same-slot likelihoods.")
        refs.append(ref)
    plan = order_cycles(refs)
    model.validate_stochastic()
    scores: dict[str, tuple[float, ...]] = {}
    for run in plan.runs:
        belief = model.prior
        for i, ref in enumerate(run):
            if i:
                belief = predict_belief(belief, model.transition_matrix)
            belief = bayes_update_logspace(belief, likelihoods[ref.cycle_id])
            scores[ref.cycle_id] = tuple(belief)
    return plan.restore(scores)
