"""Complete Mandatory Acceptance Test Suite T01 through T25 (SIRI Temporal Spec 1.0, Section 11).

Also explicitly verifies closure of all 3 reproduced SQLite PhysicalTrialController defects
from Section 2 (future availability rejected before commit, explicit 0.0 confidence preserved,
and 1.15 +/- 0.03 mL converted to 0.00115 +/- 0.00003 L against 1.0 L -> not_met).
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.eval.temporal import (
    empirical_crps,
    evaluate_temporal_cohort,
    multistate_brier_unhalved,
)
from siri.observations.claims import (
    ClaimVersion,
    ReferenceVersion,
    Target,
    TemporalClaimLedger,
)
from siri.observations.features import (
    adjudicate_causal_hypotheses,
    decompose_fast_slow_detail,
    diagnose_lag_correlation,
    estimate_rotation_geometry,
    fuse_independent_sensor_groups,
    run_deviation_timed_boost,
)
from siri.observations.forecast import (
    exact_cumulative_delivery_forecast,
    merge_simulation_ranges,
    simulate_markov_delivery_range,
)
from siri.observations.schema import (
    PhysicalObservation,
    PhysicalOutcomeReading,
    PreCommittedPrediction,
)
from siri.observations.state import (
    IncrementalMarkovFilter,
    MarkovTransitionModel,
    filter_rolling_window,
    fit_markov_transitions,
)
from siri.observations.streams import SignalBlock, StreamIngestionStore
from siri.observations.timescales import describe
from siri.observations.trials import PhysicalTrialController
from siri.observations.units import evaluate_conservative_threshold
from siri.observations.window_policy import WindowSelectionBudget, select
from siri.release.temporal import (
    MANDATORY_TEMPORAL_CASE_IDS,
    TemporalCandidateReport,
    TemporalReleaseContract,
    assess,
    trigger_post_release_rollback,
)
from siri.research.window_search import (
    WindowPolicyBank,
    WindowSearchProposal,
    compute_optimizer_net_benefit,
    policy_brier_loss,
    search_window_policy,
)


def _utc(sec: float = 0.0) -> datetime:
    return datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC) + timedelta(seconds=sec)


def _make_obs(
    obs_id: str,
    *,
    avail_s: float = 29.0,
    end_s: float = 28.0,
    start_s: float = 0.0,
    timing_unc_s: float = 0.0,
    contributor: str = "sensor-node",
    origin: str = "root-1",
    derived_from: list[str] | None = None,
) -> PhysicalObservation:
    return PhysicalObservation(
        observation_id=obs_id,
        subject="pump-1",
        quantity="pressure",
        value=2.0,
        unit="bar",
        instrument_id="p-gauge-1",
        instrument_method="transducer",
        sample_start=_utc(start_s),
        sample_end=_utc(end_s),
        available_at=_utc(avail_s),
        timing_uncertainty_s=timing_unc_s,
        origin_source_id=origin,
        contributor_id=contributor,
        derived_from_ids=derived_from or [],
    )


def test_t01_chronology_timezone_clock_uncertainty_and_prereveal(tmp_path: Path) -> None:
    """T01: Reject future sample/availability, handle TZ conversion & clock uncertainty, block pr"""
    ctrl = PhysicalTrialController(f"sqlite:///{tmp_path / 't01.db'}")
    # Defect 1 reproduction: committed at 30.0 s citing available_at 30.5 s MUST be rejected!
    with pytest.raises(ValueError, match="Chronology violation"):
        ctrl.commit_prediction(
            trial_id="t01-future",
            site_id="site-a",
            question=">= 1 L?",
            threshold_value=1.0,
            threshold_unit="L",
            observations=[_make_obs("obs-future", end_s=29.0, avail_s=30.5)],
            prediction=PreCommittedPrediction(
                model_id="m1",
                meets_threshold=True,
                confidence=0.85,
                cited_observation_ids=["obs-future"],
                committed_at=_utc(30.0),
            ),
        )

    # Timezone conversion + equal boundary accepted; ambiguous clock uncertainty deferred/rejected!
    plus2 = timezone(timedelta(hours=2))
    obs_tz = _make_obs("obs-tz", end_s=29.0, avail_s=30.0)
    obs_tz = obs_tz.model_copy(update={"available_at": _utc(30.0).astimezone(plus2)})
    ctrl.commit_prediction(
        trial_id="t01-tz-ok",
        site_id="site-a",
        question=">= 1 L?",
        threshold_value=1.0,
        threshold_unit="L",
        observations=[obs_tz],
        prediction=PreCommittedPrediction(
            model_id="m1",
            meets_threshold=True,
            confidence=0.80,
            cited_observation_ids=["obs-tz"],
            committed_at=_utc(30.0),
        ),
    )

    # Ambiguous clock uncertainty (available_at=29.8 +/- 0.5s > cutoff 30.0s) rejected!
    with pytest.raises(ValueError, match="Chronology violation"):
        ctrl.commit_prediction(
            trial_id="t01-unc",
            site_id="site-a",
            question=">= 1 L?",
            threshold_value=1.0,
            threshold_unit="L",
            observations=[_make_obs("obs-unc", end_s=29.0, avail_s=29.8, timing_unc_s=0.5)],
            prediction=PreCommittedPrediction(
                model_id="m1",
                meets_threshold=True,
                confidence=0.80,
                committed_at=_utc(30.0),
            ),
        )

    # Pre-reveal before committed_at rejected!
    with pytest.raises(ValueError, match="Pre-commitment violation"):
        ctrl.reveal_outcome(
            trial_id="t01-tz-ok",
            outcome=PhysicalOutcomeReading(
                measured_value=1.5,
                uncertainty=0.05,
                unit="L",
                instrument_id="jug-1",
                contributor_id="indep-verifier",
                revealed_at=_utc(25.0),
            ),
        )


def test_t02_unit_conversion_dimension_mismatch_and_touching_bound(tmp_path: Path) -> None:
    """T02: 1.15 +/- 0.03 mL vs 1 L resolves not_met; incompatible units rejected; touching -> un"""
    ctrl = PhysicalTrialController(f"sqlite:///{tmp_path / 't02.db'}")
    ctrl.commit_prediction(
        trial_id="t02-ml",
        site_id="site-a",
        question=">= 1 L?",
        threshold_value=1.0,
        threshold_unit="L",
        observations=[_make_obs("obs-1")],
        prediction=PreCommittedPrediction(
            model_id="m1",
            meets_threshold=True,
            confidence=0.90,
            cited_observation_ids=["obs-1"],
            committed_at=_utc(30.0),
        ),
    )
    # Defect 3 reproduction: 1.15 +/- 0.03 mL -> 0.00115 +/- 0.00003 L < 1.0 L -> not_met!
    ev = ctrl.reveal_outcome(
        trial_id="t02-ml",
        outcome=PhysicalOutcomeReading(
            measured_value=1.15,
            uncertainty=0.03,
            unit="mL",
            instrument_id="pipette",
            contributor_id="indep-b",
            revealed_at=_utc(35.0),
        ),
    )
    assert ev.outcome_status == "not_met"
    assert ev.is_correct is False
    assert ev.brier_score == pytest.approx(0.81, abs=1e-6)

    # Incompatible dimension rejected
    with pytest.raises(ValueError, match="dimension mismatch"):
        evaluate_conservative_threshold(
            measured_value=25.0,
            uncertainty=0.5,
            measured_unit="C",
            threshold_value=1.0,
            threshold_unit="L",
        )

    # Bound touching threshold (1.02 +/- 0.02 -> L == 1.00) -> unresolved in v1!
    st_touch, _, _ = evaluate_conservative_threshold(
        measured_value=1.02,
        uncertainty=0.02,
        measured_unit="L",
        threshold_value=1.0,
        threshold_unit="L",
    )
    assert st_touch == "unresolved"


def test_t03_confidence_zero_one_nan_and_negative_label_mapping(tmp_path: Path) -> None:
    """T03: Preserve explicit 0.0 & 1.0 confidence (never 0.0->0.5), reject NaN/out-of-range, map"""
    ctrl = PhysicalTrialController(f"sqlite:///{tmp_path / 't03.db'}")
    # Defect 2 reproduction: positive prediction with confidence=0.0 when event occurs -> Brier 1.0!
    ctrl.commit_prediction(
        trial_id="t03-zero",
        site_id="site-a",
        question=">= 1 L?",
        threshold_value=1.0,
        threshold_unit="L",
        observations=[_make_obs("obs-1")],
        prediction=PreCommittedPrediction(
            model_id="m1",
            meets_threshold=True,
            confidence=0.0,
            committed_at=_utc(30.0),
        ),
    )
    ev0 = ctrl.reveal_outcome(
        trial_id="t03-zero",
        outcome=PhysicalOutcomeReading(
            measured_value=1.50,
            uncertainty=0.02,
            unit="L",
            instrument_id="jug",
            contributor_id="indep-b",
            revealed_at=_utc(35.0),
        ),
    )
    assert ev0.predicted_confidence == 0.0
    assert ev0.brier_score == 1.0

    # Negative prediction with confidence=0.8 -> p_event = 1 - 0.8 = 0.2; event met -> (0.2 - 1)^2
    ctrl.commit_prediction(
        trial_id="t03-neg",
        site_id="site-a",
        question=">= 1 L?",
        threshold_value=1.0,
        threshold_unit="L",
        observations=[_make_obs("obs-2")],
        prediction=PreCommittedPrediction(
            model_id="m1",
            meets_threshold=False,
            confidence=0.8,
            committed_at=_utc(30.0),
        ),
    )
    ev_neg = ctrl.reveal_outcome(
        trial_id="t03-neg",
        outcome=PhysicalOutcomeReading(
            measured_value=1.50,
            uncertainty=0.02,
            unit="L",
            instrument_id="jug",
            contributor_id="indep-b",
            revealed_at=_utc(35.0),
        ),
    )
    assert ev_neg.brier_score == pytest.approx(0.64, abs=1e-6)

    # NaN confidence rejected
    with pytest.raises(ValueError, match="Invalid prediction confidence"):
        ctrl.commit_prediction(
            trial_id="t03-nan",
            site_id="site-a",
            question=">= 1 L?",
            threshold_value=1.0,
            threshold_unit="L",
            observations=[_make_obs("obs-3")],
            prediction=PreCommittedPrediction.model_construct(
                model_id="m1",
                meets_threshold=True,
                confidence=float("nan"),
                cited_observation_ids=[],
                reasoning="",
                committed_at=_utc(30.0),
            ),
        )


def test_t04_rotation_geometry_signed_frequency_and_nyquist_aliases() -> None:
    """T04: +/-5 & +/-20 Hz keep unit magnitude & recover signed freq; +120 & -80 Hz alias at 200"""
    fs = 200.0
    t = np.arange(400) / fs
    for freq in (5.0, -5.0, 20.0, -20.0):
        xy = np.column_stack([np.cos(2 * np.pi * freq * t), np.sin(2 * np.pi * freq * t)])
        est = estimate_rotation_geometry(xy, sample_rate_hz=fs)
        assert est.mean_squared_magnitude == pytest.approx(1.0, abs=1e-6)
        assert est.signed_frequency_hz == pytest.approx(freq, abs=1e-5)

    # +120 Hz and -80 Hz produce identical samples at 200 Hz and both report alias equivalence!
    xy_120 = np.column_stack([np.cos(2 * np.pi * 120.0 * t), np.sin(2 * np.pi * 120.0 * t)])
    xy_m80 = np.column_stack([np.cos(2 * np.pi * (-80.0) * t), np.sin(2 * np.pi * (-80.0) * t)])
    e1 = estimate_rotation_geometry(xy_120, sample_rate_hz=fs)
    e2 = estimate_rotation_geometry(xy_m80, sample_rate_hz=fs)
    assert e1.signed_frequency_hz == pytest.approx(e2.signed_frequency_hz, abs=1e-6)
    assert 120.0 in [round(a, 1) for a in e1.alias_frequencies_hz]


def test_t05_timescales_same_freq_diff_decay_and_flat_abstention() -> None:
    """T05: Exact Appendix B damped oscillators + flat-input abstention."""
    fs = 400
    cases = [
        (50.0, 0.2, 0.16, 0.60),
        (50.0, 4.0, 0.16, 12.00),
        (5.0, 4.0, 1.60, 12.00),
    ]
    for f, tau, exp_8cyc, exp_3tau in cases:
        x = [math.exp(-i / (fs * tau)) * math.sin(2 * math.pi * i * f / fs) for i in range(fs * 15)]
        d = describe(x, sample_rate_hz=fs)
        assert d.uncertainty_status == "estimated"
        assert d.frequency_hz == pytest.approx(f, abs=1e-6)
        assert d.decay_time_s == pytest.approx(tau, abs=1e-6)
        assert d.cycle_window_s == pytest.approx(exp_8cyc, abs=1e-6)
        assert d.memory_window_s == pytest.approx(exp_3tau, abs=1e-6)

    flat = describe([0.0] * 1000, sample_rate_hz=fs)
    assert flat.uncertainty_status == "unsupported_signal"
    assert flat.frequency_hz is None
    wd = select(flat, task_id="pump", horizon_s=30.0, candidates=[], budget=WindowSelectionBudget())
    assert wd.decision == "abstain_fallback"


def test_t06_t07_t08_t14_streams_no_double_counting_masking_and_prefix_invariance() -> None:
    """T06/T07/T08/T14: No double-count on duplicate packets, gap masking, future-mutation invari"""
    # T06: Incremental filter deduplicates duplicate packets & propagates P^delta once
    mdl = MarkovTransitionModel(
        state_names=["idle", "flowing"],
        prior=[0.5, 0.5],
        transition_matrix=[[0.70, 0.30], [0.20, 0.80]],
    )
    inc = IncrementalMarkovFilter(mdl)
    s1 = inc.ingest_step(packet_id="pkt-1", step_index=0, likelihoods=[0.2, 0.8], snapshot_id="s1")
    s1_dup = inc.ingest_step(
        packet_id="pkt-1", step_index=0, likelihoods=[0.2, 0.8], snapshot_id="s1d"
    )
    assert s1.belief == s1_dup.belief == [0.2, 0.8]
    # Skip 2 steps (gap -> P^2 propagated without fabricating likelihood!)
    s3 = inc.ingest_step(
        packet_id="pkt-3",
        step_index=2,
        likelihoods=None,
        snapshot_id="s3",
        instrument_health="missing",
    )
    assert s3.belief[1] == pytest.approx(0.65, abs=1e-6)

    # T07 & T08 & T14: Store with masked gap, future block mutation invariance, and shared root tr
    store = StreamIngestionStore()
    b0 = SignalBlock(
        record_id="blk-0",
        stream_id="audio",
        sequence=0,
        emitter_id="pi-1",
        owner_id="owner-a",
        sample_start=_utc(0),
        sample_end=_utc(5),
        available_at=_utc(5),
        sample_rate_hz=10.0,
        unit="dB",
        origin_root_ids=["mic-raw-1"],
        values=[[40.0], [None], [42.0]],
        quality_flags=["gap"],
    )
    assert store.ingest(b0).status == "accepted"
    # T07: duplicate sequence with conflicting digest quarantined!
    b0_tamper = b0.model_copy(update={"values": [[99.0], [99.0], [99.0]], "content_digest": ""})
    assert store.ingest(b0_tamper).status == "quarantined_conflict"

    # T14: Second owner copying / deriving from same raw root traces to 1 unique root!
    b_copy = SignalBlock(
        record_id="blk-copy",
        stream_id="audio-mirror",
        sequence=0,
        emitter_id="pi-2",
        owner_id="owner-b",
        sample_start=_utc(0),
        sample_end=_utc(5),
        available_at=_utc(6),
        sample_rate_hz=10.0,
        unit="dB",
        origin_root_ids=["mic-raw-1"],
        derived_from_block_ids=["blk-0"],
        values=[[40.0]],
    )
    store.ingest(b_copy)
    assert store.trace_unique_roots(["blk-0", "blk-copy"]) == {"mic-raw-1"}

    # T08: Manifest frozen at cutoff=10s is 100% invariant to mutating/adding blocks after cutoff!
    m_before = store.build_prefix_manifest(
        manifest_id="m-10",
        stream_ids=["audio"],
        event_boundary=_utc(10),
        information_cutoff=_utc(10),
        committed_at=_utc(10),
    )
    assert m_before.has_quality_degradation is True
    b_future = SignalBlock(
        record_id="blk-future",
        stream_id="audio",
        sequence=1,
        emitter_id="pi-1",
        owner_id="owner-a",
        sample_start=_utc(11),
        sample_end=_utc(15),
        available_at=_utc(15),
        sample_rate_hz=10.0,
        unit="dB",
        origin_root_ids=["mic-raw-1"],
        values=[[999.0]],
    )
    store.ingest(b_future)
    m_after = store.build_prefix_manifest(
        manifest_id="m-10",
        stream_ids=["audio"],
        event_boundary=_utc(10),
        information_cutoff=_utc(10),
        committed_at=_utc(10),
    )
    assert m_before.content_digest == m_after.content_digest
    assert m_before.block_ids == m_after.block_ids == ["blk-0"]


def test_t09_t10_t15_pump_fixture_exact_vs_mc_and_distributed_range_merge() -> None:
    """T09/T10/T15: Exact Section 7 pump fixture, seeded MC agreement, live revision 0.86 & range"""
    mdl = MarkovTransitionModel(
        state_names=["idle", "flowing"],
        prior=[0.5, 0.5],
        transition_matrix=[[0.70, 0.30], [0.20, 0.80]],
    )
    snap = filter_rolling_window(
        model=mdl,
        window_likelihoods=[[0.20, 0.80]],
        snapshot_id="pump-0",
    )
    assert snap.belief == [0.2, 0.8]

    # T09: Exact DP masses [0.147, 0.179, 0.226, 0.448], expected 0.9875 L, event 0.674, terminal
    ex = exact_cumulative_delivery_forecast(
        snapshot=snap,
        model=mdl,
        steps=3,
        step_delivery_by_state=[0.0, 0.5],
        threshold_value=1.0,
    )
    assert ex.terminal_state_belief[1] == pytest.approx(0.625, abs=1e-12)
    assert ex.expected_total == pytest.approx(0.9875, abs=1e-12)
    assert ex.p_event == pytest.approx(0.674, abs=1e-12)
    assert ex.mass_grid == pytest.approx([0.147, 0.179, 0.226, 0.448], abs=1e-12)
    assert round((1.0 - ex.p_event) ** 2, 6) == 0.106276

    # Live revision after 1 flowing block (0.5 L already delivered, state=flowing) -> exact 0.86!
    snap_rev = snap.model_copy(update={"belief": [0.0, 1.0], "accumulated_value": 0.5})
    ex_rev = exact_cumulative_delivery_forecast(
        snapshot=snap_rev,
        model=mdl,
        steps=2,
        step_delivery_by_state=[0.0, 0.5],
        threshold_value=1.0,
        already_accumulated=0.5,
    )
    assert ex_rev.p_event == pytest.approx(0.86, abs=1e-12)

    # T10 & T15: Distributed range execution, duplicate replay ignored, conflict flagged, incomple
    r1 = simulate_markov_delivery_range(
        forecast_digest="dig-pump",
        snapshot=snap,
        model=mdl,
        steps=3,
        step_delivery_by_state=[0.0, 0.5],
        threshold_value=1.0,
        start_path=0,
        stop_path=5000,
        master_seed=42,
        worker_id="w-1",
    )
    # Identical retry after withdrawal reproduces bit-for-bit identical hits & checksum!
    r1_retry = simulate_markov_delivery_range(
        forecast_digest="dig-pump",
        snapshot=snap,
        model=mdl,
        steps=3,
        step_delivery_by_state=[0.0, 0.5],
        threshold_value=1.0,
        start_path=0,
        stop_path=5000,
        master_seed=42,
        worker_id="w-2",
    )
    assert r1.hits == r1_retry.hits and r1.result_checksum == r1_retry.result_checksum
    r2 = simulate_markov_delivery_range(
        forecast_digest="dig-pump",
        snapshot=snap,
        model=mdl,
        steps=3,
        step_delivery_by_state=[0.0, 0.5],
        threshold_value=1.0,
        start_path=5000,
        stop_path=10000,
        master_seed=42,
        worker_id="w-3",
    )
    merged = merge_simulation_ranges(
        forecast_digest="dig-pump",
        requested_paths=10_000,
        contributions=[r1, r1_retry, r2],
    )
    assert merged.is_complete is True
    assert merged.completed_unique_paths == 10_000
    assert merged.duplicate_ranges_ignored == 1
    assert merged.p_event is not None and abs(merged.p_event - 0.674) < 0.015

    # Tampered conflicting replica flagged and excluded!
    r2_bad = r2.model_copy(update={"hits": r2.hits + 100, "result_checksum": "tampered"})
    merged_bad = merge_simulation_ranges(
        forecast_digest="dig-pump",
        requested_paths=10_000,
        contributions=[r1, r2, r2_bad],
    )
    assert merged_bad.is_complete is False
    assert (5000, 10000) in merged_bad.conflicting_ranges


def test_t11_t25_causal_ambiguity_intervention_mixed_and_instrument_dispute() -> None:
    """T11 & T25: Identical observational worlds -> unresolved; intervention discriminates; dispu"""
    ambig = adjudicate_causal_hypotheses(
        mechanism_predictions={"local": 130.09, "external": 130.14},
        observed_reference=130.0,
    )
    assert ambig.status == "unresolved" and ambig.selected_mechanism is None

    # Discriminating intervention (X=0, U=1) predicts local=100.09 vs external=130.14 (Appendix G)
    loc = adjudicate_causal_hypotheses(
        mechanism_predictions={"local": 100.09, "external": 130.14},
        observed_reference=100.10,
    )
    ext = adjudicate_causal_hypotheses(
        mechanism_predictions={"local": 100.09, "external": 130.14},
        observed_reference=129.98,
    )
    mix = adjudicate_causal_hypotheses(
        mechanism_predictions={"local": 100.09, "external": 130.14},
        observed_reference=115.18,
    )
    dispute = adjudicate_causal_hypotheses(
        mechanism_predictions={"local": 100.09, "external": 130.14},
        observed_reference=130.0,
        primary_sensor_reading=130.0,
        independent_reference_reading=100.0,
    )
    assert loc.selected_mechanism == "local"
    assert ext.selected_mechanism == "external"
    assert mix.status == "unresolved"
    assert dispute.status == "instrument_review"


def test_t12_t13_t20_claim_versions_corrections_censoring_and_crash_recovery(
    tmp_path: Path,
) -> None:
    """T12/T13/T20: Six revisions preserved, correction supersedes cleanly, censoring tracked, re"""
    journal = tmp_path / "claims.jsonl"
    ledger = TemporalClaimLedger(journal_path=journal)
    ledger.register_target(
        Target(
            target_id="occ-1632",
            subject="room-A",
            quantity="occupancy",
            site_id="site-1",
            target_start=_utc(1800),
            target_end=_utc(1800),
            canonical_unit="count",
            threshold_value=0.5,
        )
    )
    # T12: 6 forecasts at leads 30, 25, 20, 15, 10, 5 min for ONE target!
    probs = [0.0791, 0.0683, 0.5855, 0.8359, 0.8863, 0.9407]
    for idx, p in enumerate(probs):
        lead = float((6 - idx) * 300)
        ledger.commit(
            ClaimVersion(
                claim_version_id=f"cv-{idx}",
                claim_id="cl-occ",
                target_id="occ-1632",
                predecessor_version_id=f"cv-{idx - 1}" if idx > 0 else None,
                kind="forecast",
                model_version="hmm-v1",
                policy_version="pol-1",
                origin_at=_utc(idx * 300),
                cutoff_at=_utc(idx * 300),
                committed_at=_utc(idx * 300),
                lead_seconds=lead,
                p_event=p,
                manifest_digest=f"md-{idx}",
                snapshot_id=f"sn-{idx}",
                window_decision_id="wd-1",
            )
        )
    assert len(ledger.target_history("occ-1632")) == 6

    # Resolve with ref-v1, then supersede with corrected ref-v2!
    ledger.resolve(
        ReferenceVersion(
            reference_version_id="ref-v1",
            target_id="occ-1632",
            instrument_id="cam-1",
            contributor_id="indep-human",
            origin_root_id="photo-1",
            measured_at=_utc(1800),
            revealed_at=_utc(1860),
            measured_value=0.0,
            uncertainty=0.01,
            unit="count",
        )
    )
    ledger.resolve(
        ReferenceVersion(
            reference_version_id="ref-v2",
            target_id="occ-1632",
            instrument_id="cam-1",
            contributor_id="indep-human",
            origin_root_id="photo-1-corrected",
            measured_at=_utc(1800),
            revealed_at=_utc(1900),
            measured_value=1.0,
            uncertainty=0.01,
            unit="count",
            supersedes_reference_id="ref-v1",
            correction_reason="timestamp offset fixed",
        )
    )
    active = ledger.active_scores(target_id="occ-1632")
    assert len(active) == 6
    assert all(ev.reference_version_id == "ref-v2" and ev.actual_event == 1 for ev in active)

    # T13: Missing/censored/scenario_changed targets preserve denominators!
    for tid, override in [
        ("t-miss", "missing"),
        ("t-cens", "censored"),
        ("t-scen", "scenario_changed"),
    ]:
        ledger.register_target(
            Target(
                target_id=tid,
                subject="pump-1",
                quantity="volume",
                site_id="site-1",
                target_start=_utc(0),
                target_end=_utc(30),
                canonical_unit="L",
                threshold_value=1.0,
            )
        )
        ledger.commit(
            ClaimVersion(
                claim_version_id=f"cv-{tid}",
                claim_id=f"cl-{tid}",
                target_id=tid,
                kind="forecast",
                model_version="hmm-v1",
                policy_version="pol-1",
                origin_at=_utc(0),
                cutoff_at=_utc(0),
                committed_at=_utc(0),
                lead_seconds=30.0,
                p_event=0.7,
                manifest_digest="md",
                snapshot_id="sn",
                window_decision_id="wd",
            )
        )
        ledger.resolve(
            ReferenceVersion(
                reference_version_id=f"ref-{tid}",
                target_id=tid,
                instrument_id="jug",
                contributor_id="indep",
                origin_root_id="r",
                measured_at=_utc(30),
                revealed_at=_utc(40),
                status_override=override,  # type: ignore[arg-type]
            )
        )

    # T20: Crash & restart from journal recovers exact active scores without duplication!
    restarted = TemporalClaimLedger(journal_path=journal)
    assert len(restarted.active_scores(target_id="occ-1632")) == 6
    cohort = evaluate_temporal_cohort(
        model_version="hmm-v1", score_events=restarted.active_scores()
    )
    assert cohort.unique_targets == 4
    assert cohort.overall_coverage < 1.0  # missing/censored/scenario_changed stay in denominator!
    assert multistate_brier_unhalved([0.2, 0.8], 1) == pytest.approx(0.08, abs=1e-6)
    assert empirical_crps([0.9, 1.0, 1.1], 1.0) >= 0.0

    # T20 rollback check
    rb = trigger_post_release_rollback(
        active_version="cand-v2",
        previous_baseline="base-v1",
        reason="post-release Brier drift exceeded bound",
    )
    assert rb.decision == "rollback" and rb.active_version == "base-v1"


def test_t16_t17_t18_t19_window_search_and_temporal_release_gates() -> None:
    """T16/T17/T18/T19: Dev winner losing later retained, missing T01-T25 blocked, optimizer net"""
    # T18: Invalid proposal weight 1.6 rejected before spending compute!
    with pytest.raises(ValueError, match="blend weights"):
        WindowSearchProposal(
            rounds=2, beam=3, lookbacks=[2, 4], blends=[0.25, 1.6]
        ).validate_bounds()

    # T17: Run bounded search on synthetic binary series (dev vs shifted later period)
    rng = np.random.default_rng(2026)
    dev_y = [int(rng.random() < 0.25) for _ in range(180)]
    dev_x = [y if rng.random() < 0.92 else 1 - y for y in dev_y]
    bank = WindowPolicyBank(
        dev_x, prior=0.25, trans=(0.15, 0.75), bright=(0.08, 0.92), warmup_index=59
    )
    seed_p, best_p, count, d0, d1 = search_window_policy(
        bank,
        dev_y,
        horizon=5,
        proposal=WindowSearchProposal(rounds=2, beam=3, lookbacks=[2, 4, 8], blends=[0.25, 0.75]),
    )
    assert count > 10 and d1 <= d0
    assert policy_brier_loss(bank.issue(seed_p, 5), dev_y, 5) == pytest.approx(d0, abs=1e-6)
    assert best_p.slow >= 1

    contract = TemporalReleaseContract()
    # T16: Aggregate gain but stratum regression or low coverage -> retain_incumbent!
    r_t16 = assess(
        TemporalCandidateReport(
            candidate_id="cand-1",
            incumbent_id="inc-0",
            passed_case_ids=list(MANDATORY_TEMPORAL_CASE_IDS),
            dev_gain=0.02,
            prospective_gain=0.01,
            gain_lower_bound=0.005,
            independent_group_count=5,
            candidate_coverage_rate=0.72,
            stratum_regressions={"low_flow": 0.03},
            independent_reproducer_id="repro-b",
            reproduction_matched=True,
        ),
        contract,
    )
    assert r_t16.decision == "retain_incumbent"

    # T17: Won dev search, lost prospective evaluation -> retain_incumbent!
    r_t17 = assess(
        TemporalCandidateReport(
            candidate_id="cand-dev-overfit",
            incumbent_id="inc-0",
            passed_case_ids=list(MANDATORY_TEMPORAL_CASE_IDS),
            dev_gain=0.001368,
            prospective_gain=-0.000403,
            gain_lower_bound=-0.001,
            independent_group_count=5,
            candidate_coverage_rate=1.0,
            independent_reproducer_id="repro-b",
            reproduction_matched=True,
        ),
        contract,
    )
    assert r_t17.decision == "retain_incumbent"

    # T18: Missing mandatory case IDs or integrity violation -> retain_incumbent!
    r_t18 = assess(
        TemporalCandidateReport(
            candidate_id="cand-incomplete",
            incumbent_id="inc-0",
            passed_case_ids=list(MANDATORY_TEMPORAL_CASE_IDS[:-2]),
            dev_gain=0.02,
            prospective_gain=0.02,
            gain_lower_bound=0.01,
            independent_group_count=5,
            candidate_coverage_rate=1.0,
            independent_reproducer_id="repro-b",
            reproduction_matched=True,
        ),
        contract,
    )
    assert r_t18.decision == "retain_incumbent"
    assert r_t18.missing_mandatory_cases == list(MANDATORY_TEMPORAL_CASE_IDS[-2:])

    # T19: Optimizer net benefit G(A) accounting for search + verification costs
    g_a = compute_optimizer_net_benefit(
        task_weights=[0.5, 0.5],
        expected_uses=[1000.0, 1000.0],
        parent_losses=[0.06, 0.08],
        challenger_losses=[0.04, 0.06],
        search_cost=5.0,
        verification_cost=3.0,
    )
    assert g_a == pytest.approx(12.0, abs=1e-6)


def test_t21_t22_t23_t24_detail_timed_boost_sensor_fusion_and_lag_and_cli() -> None:
    """T21/T22/T23/T24: Moving-avg null & spike reconstruction, timed boost, median fusion, lag 7"""
    # T21: 10 Hz tone at 100 Hz vanishes in 10-sample mean; pulse falls to 0.1; m+d reconstructs <
    tone = [math.sin(2 * math.pi * 10 * i / 100) for i in range(200)]
    pulse = [float(i == 90) for i in range(200)]
    d_tone = decompose_fast_slow_detail(tone, window_samples=10)
    d_pulse = decompose_fast_slow_detail(pulse, window_samples=10)
    assert max(abs(v) for v in d_tone.slow_mean) < 1e-12
    assert max(abs(v) for v in d_pulse.slow_mean) == pytest.approx(0.1, abs=1e-12)
    assert d_tone.max_reconstruction_error < 1e-12
    assert d_pulse.max_reconstruction_error < 1e-12

    # T22: Abrupt shift triggers instant boost, clipping & gaps flagged cleanly!
    raw: list[float | None] = [*([10.0] * 16), 50.0, 50.0, 50.0, 9999.0, None, 10.0]
    slow = [0.1] * len(raw)
    fast = [0.1] * 16 + [0.95, 0.95, 0.95, 0.95, 0.1, 0.1]
    tr = run_deviation_timed_boost(
        raw_series=raw,
        slow_probs=slow,
        fast_probs=fast,
        clip_abs_limit=1000.0,
    )
    assert tr.trigger_count >= 1
    assert tr.steps[16].instant_trigger is True
    assert tr.steps[16].blended_probability == pytest.approx(0.95, abs=1e-6)
    assert tr.steps[19].fault_flag == "clipped"
    assert tr.steps[20].fault_flag == "missing_or_gap"

    # T23: Dominant sensor shifts (light collapses) -> median of 5 independent groups rescues accu
    labels = [0, 0, 1, 1, 1, 1]
    fusion = fuse_independent_sensor_groups(
        group_predictions={
            "light": [
                0.01,
                0.01,
                0.01,
                0.01,
                0.01,
                0.01,
            ],  # shifted shortcut fails on all 4 positives!
            "temperature": [0.10, 0.15, 0.60, 0.70, 0.65, 0.75],
            "sound": [0.05, 0.08, 0.95, 0.92, 0.96, 0.91],
            "CO2": [0.08, 0.10, 0.85, 0.88, 0.90, 0.86],
            "motion": [0.02, 0.04, 0.98, 0.97, 0.99, 0.96],
        },
        labels=labels,
    )
    assert "light" in fusion.shifted_groups
    assert fusion.median_fusion_brier < fusion.group_brier["light"] * 0.1

    # T24: Recover exact 7-step delay in controlled noise; withhold lag claim if transitions < 5!
    rng = np.random.default_rng(2026)
    x = rng.normal(size=3000)
    y = np.r_[np.zeros(7), x[:-7]] + rng.normal(scale=0.5, size=len(x))
    lag_ok = diagnose_lag_correlation(
        x.tolist(), y.tolist(), max_lag=20, independent_transitions=20
    )
    assert lag_ok.status == "identified_lag" and lag_ok.peak_lag_steps == 7
    assert lag_ok.peak_correlation is not None and lag_ok.peak_correlation > 0.85
    lag_few = diagnose_lag_correlation(
        x.tolist(), y.tolist(), max_lag=20, independent_transitions=2
    )
    assert lag_few.status == "insufficient_transitions" and lag_few.peak_lag_steps is None

    # Fit transitions sanity & CLI command check
    fit_m = fit_markov_transitions(state_names=["idle", "flow"], sequences=[[0, 0, 1, 1, 1, 0]])
    assert len(fit_m.transition_matrix) == 2
    runner = CliRunner()
    res = runner.invoke(app, ["observe", "temporal-verify"], env={"COLUMNS": "160"})
    assert res.exit_code == 0, res.stdout
    assert "Temporal Verification PASS" in res.stdout
