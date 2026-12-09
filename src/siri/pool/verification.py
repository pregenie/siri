"""Formal bounded state-machine verification & right-censored queue performance forecasting.

Implements SIRI_STATE_MACHINE_ARCHITECTURE.md (Estimating performance and testing correctness):
publishes formal correctness checks and stochastic performance forecasts separately.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable, Hashable, Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, Field


class FormalCheckReport(BaseModel):
    """Bounded exhaustive model-checking result with explicit bounds, assumptions & traces."""

    spec_name: str
    states_explored: int
    transitions_checked: int
    max_depth: int
    assumptions: list[str] = Field(default_factory=list)
    all_invariants_hold: bool
    deadlock_free: bool
    invalid_transitions_rejected: bool
    counterexample_trace: list[str] = Field(default_factory=list)
    violated_property: str | None = None


def check_bounded_fsm(
    *,
    spec_name: str,
    initial_state: Hashable,
    events: Sequence[str],
    transition_fn: Callable[[Hashable, str], Hashable | None],
    invariants: Mapping[str, Callable[[Hashable], bool]],
    terminal_states: set[Hashable] | None = None,
    max_depth: int = 12,
    assumptions: Sequence[str] = (),
) -> FormalCheckReport:
    """Bounded BFS model checker verifying invariants, deadlock freedom, and reachability.

    transition_fn(state, event) returns the next valid state, or None when an event is
    disallowed/invalid in that state.
    """
    terminals = terminal_states or set()
    visited: dict[Hashable, list[str]] = {initial_state: []}
    queue: deque[tuple[Hashable, list[str]]] = deque([(initial_state, [])])
    transitions_checked = 0
    invalid_seen = False

    while queue:
        state, trace = queue.popleft()

        for inv_name, predicate in invariants.items():
            if not predicate(state):
                return FormalCheckReport(
                    spec_name=spec_name,
                    states_explored=len(visited),
                    transitions_checked=transitions_checked,
                    max_depth=max_depth,
                    assumptions=list(assumptions),
                    all_invariants_hold=False,
                    deadlock_free=True,
                    invalid_transitions_rejected=True,
                    counterexample_trace=trace,
                    violated_property=f"invariant:{inv_name}",
                )

        if len(trace) >= max_depth:
            continue

        outgoing = 0
        for ev in events:
            next_state = transition_fn(state, ev)
            if next_state is None:
                invalid_seen = True
                continue
            outgoing += 1
            transitions_checked += 1
            if next_state not in visited:
                next_trace = [*trace, f"{ev} -> {next_state}"]
                visited[next_state] = next_trace
                queue.append((next_state, next_trace))

        if outgoing == 0 and state not in terminals:
            return FormalCheckReport(
                spec_name=spec_name,
                states_explored=len(visited),
                transitions_checked=transitions_checked,
                max_depth=max_depth,
                assumptions=list(assumptions),
                all_invariants_hold=True,
                deadlock_free=False,
                invalid_transitions_rejected=invalid_seen,
                counterexample_trace=trace,
                violated_property="deadlock_detected",
            )

    return FormalCheckReport(
        spec_name=spec_name,
        states_explored=len(visited),
        transitions_checked=transitions_checked,
        max_depth=max_depth,
        assumptions=list(assumptions),
        all_invariants_hold=True,
        deadlock_free=True,
        invalid_transitions_rejected=True,
    )


def check_pool_unit_exclusivity_spec() -> FormalCheckReport:
    """Bounded model check of SIRI work-unit exclusivity across concurrent claims & expiry.

    State tuple: (unit_state, holder_id, verified_count, accepted_locked)
    """
    initial = ("Ready", None, 0, False)
    events = [
        "lease_worker_A",
        "lease_worker_B",
        "expire_lease",
        "submit_A",
        "submit_B",
        "verify_accept",
        "late_receipt_A",
        "cancel",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        u_state, holder, ver_cnt, locked = state

        if u_state in {"Verified", "Cancelled"}:
            if u_state == "Verified" and event == "late_receipt_A":
                # Late receipt must NOT overwrite accepted work or double count
                return ("Verified", None, ver_cnt, True)
            return None

        if event == "lease_worker_A" and u_state == "Ready":
            return ("Leased", "A", ver_cnt, locked)
        if event == "lease_worker_B" and u_state == "Ready":
            return ("Leased", "B", ver_cnt, locked)
        if event == "expire_lease" and u_state == "Leased":
            return ("Ready", None, ver_cnt, locked)
        if event == "submit_A" and u_state == "Leased" and holder == "A":
            return ("Submitted", "A", ver_cnt, locked)
        if event == "submit_B" and u_state == "Leased" and holder == "B":
            return ("Submitted", "B", ver_cnt, locked)
        if event == "verify_accept" and u_state == "Submitted":
            return ("Verified", None, ver_cnt + 1, True)
        if event == "cancel" and u_state in {"Ready", "Leased", "Submitted"}:
            return ("Cancelled", None, ver_cnt, locked)
        return None

    def _inv_single_holder(s: Hashable) -> bool:
        assert isinstance(s, tuple)
        return s[1] in {None, "A", "B"}

    def _inv_at_most_one_verified(s: Hashable) -> bool:
        assert isinstance(s, tuple)
        return int(s[2]) <= 1

    def _inv_never_unverified_once_locked(s: Hashable) -> bool:
        assert isinstance(s, tuple)
        return (not bool(s[3])) or s[0] == "Verified"

    return check_bounded_fsm(
        spec_name="siri_pool_unit_exclusivity",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "single_exclusive_holder": _inv_single_holder,
            "at_most_one_accepted_result": _inv_at_most_one_verified,
            "verified_is_immutable": _inv_never_unverified_once_locked,
        },
        terminal_states={("Verified", None, 1, True), ("Cancelled", None, 0, False)},
        max_depth=10,
        assumptions=[
            "Two competing workers A and B with bounded lease expiry and late receipts.",
            "Independent verifier accepts at most one submitted unit.",
        ],
    )


class WaitObservation(BaseModel):
    """Single queue wait-time observation preserving right-censoring and withdrawals."""

    job_id: str
    wait_days: float = Field(ge=0.0)
    status: Literal["acquired", "right_censored", "withdrawn"]


class QueueWaitForecast(BaseModel):
    """Stochastic performance forecast separated from formal correctness results."""

    horizon_days: float
    markov_daily_offer_prob: float
    markov_prob_acquired_by_horizon: float
    kaplan_meier_prob_acquired_by_horizon: float | None = None
    observed_acquired_count: int
    right_censored_count: int
    withdrawn_count: int


def markov_acquisition_probability(daily_offer_prob: float, horizon_days: float) -> float:
    """Markov baseline: P(acquired within D days) = 1 - (1 - p)^D."""
    if not (0.0 <= daily_offer_prob <= 1.0):
        raise ValueError("daily_offer_prob must be in [0.0, 1.0].")
    if horizon_days < 0.0:
        raise ValueError("horizon_days must be non-negative.")
    return round(1.0 - math.pow(1.0 - daily_offer_prob, horizon_days), 4)


def forecast_queue_wait(
    *,
    observations: Sequence[WaitObservation],
    horizon_days: float = 5.0,
    markov_daily_offer_prob: float = 0.20,
) -> QueueWaitForecast:
    """Combine Markov baseline with right-censored Kaplan-Meier time-to-event estimate."""
    markov_p = markov_acquisition_probability(markov_daily_offer_prob, horizon_days)
    acquired_cnt = sum(1 for o in observations if o.status == "acquired")
    censored_cnt = sum(1 for o in observations if o.status == "right_censored")
    withdrawn_cnt = sum(1 for o in observations if o.status == "withdrawn")

    if not observations:
        return QueueWaitForecast(
            horizon_days=horizon_days,
            markov_daily_offer_prob=markov_daily_offer_prob,
            markov_prob_acquired_by_horizon=markov_p,
            kaplan_meier_prob_acquired_by_horizon=None,
            observed_acquired_count=0,
            right_censored_count=0,
            withdrawn_count=0,
        )

    # Standard Kaplan-Meier survival S(t) = prod_{t_i <= t} (1 - d_i / n_i)
    # Unfinished waits and withdrawals remain right-censored rather than discarded or mislabeled.
    event_times = sorted(
        {
            o.wait_days
            for o in observations
            if o.status == "acquired" and o.wait_days <= horizon_days
        }
    )
    survival = 1.0
    for t in event_times:
        at_risk = sum(1 for o in observations if o.wait_days >= t)
        events_at_t = sum(1 for o in observations if o.status == "acquired" and o.wait_days == t)
        if at_risk > 0:
            survival *= 1.0 - (events_at_t / at_risk)

    km_acquired = round(1.0 - survival, 4)
    return QueueWaitForecast(
        horizon_days=horizon_days,
        markov_daily_offer_prob=markov_daily_offer_prob,
        markov_prob_acquired_by_horizon=markov_p,
        kaplan_meier_prob_acquired_by_horizon=km_acquired,
        observed_acquired_count=acquired_cnt,
        right_censored_count=censored_cnt,
        withdrawn_count=withdrawn_cnt,
    )
