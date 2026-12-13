"""Cycle history may flow only through verified contiguous source counters."""

from dataclasses import replace
from random import Random

import pytest

from siri.observations.cycle_order import CycleRef, order_cycles


def _ref(i: int) -> CycleRef:
    return CycleRef(f"cycle-{i}", "rig", "session-a", f"digest-{i}", sequence=i, trusted=True)


def test_late_cycles_and_retries_are_ordered_before_filtering() -> None:
    ordered = [_ref(i) for i in range(12)]
    alias = replace(ordered[5], cycle_id="retry")
    rng = Random(2026)
    for _ in range(100):
        batch = [*ordered, ordered[4], alias]
        rng.shuffle(batch)
        plan = order_cycles(batch)
        assert plan.runs == (tuple(ordered),)
        scores = {ref.cycle_id: i for i, ref in enumerate(plan.runs[0])}
        assert plan.restore(scores) == [ref.sequence for ref in batch]


def test_gaps_sessions_and_streams_start_fresh_runs() -> None:
    a, b, c = _ref(0), _ref(1), _ref(3)
    restarted = replace(a, cycle_id="restart", session_id="session-b")
    other = replace(a, cycle_id="new-stream", stream_id="rig-2")
    plan = order_cycles([other, c, restarted, b, a])
    assert plan.runs == ((a, b), (c,), (restarted,), (other,))


def test_unknown_order_is_always_independent_and_does_not_merge_equal_values() -> None:
    a = CycleRef("a", "rig", "session", "same", 0)
    b = replace(a, cycle_id="b", sequence=1)
    c = replace(a, cycle_id="c", sequence=None, trusted=True)
    plan = order_cycles([c, b, a, a])
    assert plan.runs == ((a,), (b,), (c,))
    assert plan.restore({"a": 1, "b": 2, "c": 3}) == [3, 2, 1, 1]


def test_conflicting_id_or_trusted_slot_is_rejected() -> None:
    ref = _ref(0)
    with pytest.raises(ValueError, match="Conflicting cycle ID"):
        order_cycles([ref, replace(ref, sequence=1)])
    with pytest.raises(ValueError, match="Conflicting payloads"):
        order_cycles([ref, replace(ref, cycle_id="copy", payload_digest="changed")])


def test_invalid_metadata_and_unmatched_results_fail_closed() -> None:
    with pytest.raises(ValueError, match="sequence"):
        replace(_ref(0), sequence=-1)
    with pytest.raises(ValueError, match="sequence"):
        replace(_ref(0), sequence=True)
    with pytest.raises(ValueError, match="digest"):
        replace(_ref(0), payload_digest=" ")
    with pytest.raises(ValueError, match="canonical"):
        order_cycles([_ref(1)]).restore({"cycle-2": 0})
    assert order_cycles([]).restore({}) == []


def test_history_changes_only_with_verified_continuity() -> None:
    from siri.observations.cycle_order import filter_cycle_batch
    from siri.observations.state import MarkovTransitionModel

    m = MarkovTransitionModel(
        state_names=["no", "yes"], prior=[0.5, 0.5], transition_matrix=[[0.99, 0.01], [0.01, 0.99]]
    )
    first = (_ref(0), (0.99, 0.01))
    second = (_ref(1), (0.1, 0.9))
    ref = filter_cycle_batch(m, [first, second])
    assert ref[1][1] < 0.5
    assert filter_cycle_batch(m, [second, first, second]) == [ref[1], ref[0], ref[1]]
    for other in (replace(_ref(1), trusted=False), _ref(3), replace(_ref(1), session_id="next")):
        assert filter_cycle_batch(m, [first, (other, second[1])])[1][1] == pytest.approx(0.9)
    with pytest.raises(ValueError, match="Conflicting"):
        filter_cycle_batch(m, [first, (_ref(0), (0.1, 0.9))])
    with pytest.raises(ValueError, match="finite"):
        filter_cycle_batch(m, [(_ref(0), (float("nan"), 0.2))])
