"""Tests for EVSI, Monte Carlo propagation, bounded FSM checker, Kaplan-Meier & policy search."""

from __future__ import annotations

from collections.abc import Hashable

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.economics.uncertainty import (
    CorrelatedMonteCarloSpec,
    compute_binary_evsi,
    run_monte_carlo_decision,
)
from siri.pool.verification import (
    WaitObservation,
    check_bounded_fsm,
    check_pool_unit_exclusivity_spec,
    forecast_queue_wait,
    markov_acquisition_probability,
)
from siri.self_improve.policy_search import (
    DispatchLoad,
    DispatchSite,
    deadline_and_small_community_aware_policy,
    fifo_lowest_cost_policy,
    run_policy_search,
)


def test_evsi_exact_worked_grain_pilot_and_monte_carlo() -> None:
    # Exact worked case from SIRI_COMMUNITY_INVENTION_PROGRAM.md:
    # 50/50 +/- $19,200, 80% test accuracy in each state -> EVSI=$5,760, cost=$2,000 -> net=$3,760
    evsi = compute_binary_evsi(
        prob_favorable_state=0.50,
        favorable_build_gain_usd=19200.0,
        unfavorable_build_loss_usd=19200.0,
        test_accuracy_favorable=0.80,
        test_accuracy_unfavorable=0.80,
        test_cost_and_delay_usd=2000.0,
    )
    assert evsi.prior_best_action == "indifferent"
    assert evsi.evsi_usd == pytest.approx(5760.0)
    assert evsi.net_evsi_after_cost_usd == pytest.approx(3760.0)
    assert evsi.worth_buying_test is True

    # If pilot costs $6,000 > $5,760 EVSI, do NOT buy test
    expensive = compute_binary_evsi(
        prob_favorable_state=0.50,
        favorable_build_gain_usd=19200.0,
        unfavorable_build_loss_usd=19200.0,
        test_accuracy_favorable=0.80,
        test_accuracy_unfavorable=0.80,
        test_cost_and_delay_usd=6000.0,
    )
    assert expensive.worth_buying_test is False

    # Seeded Monte Carlo is deterministic and propagates correlated storm shocks
    spec = CorrelatedMonteCarloSpec(
        volume_units=480000.0,
        build_fixed_cost_usd=72000.0,
        build_unit_cost_mean_usd=0.29,
        build_unit_cost_sd_usd=0.03,
        commercial_unit_price_mean_usd=0.50,
        commercial_unit_price_sd_usd=0.04,
        storm_shock_probability=0.20,
        storm_build_cost_penalty_usd=5000.0,
        storm_delay_days_mean=10.0,
        baseline_readiness_days=98.0,
        deadline_days=112.0,
        observed_max_unit_cost_usd=0.35,
        draws=500,
        seed=42,
    )
    r1 = run_monte_carlo_decision(spec)
    r2 = run_monte_carlo_decision(spec)
    assert r1 == r2
    assert r1.p10_net_gain_usd <= r1.p50_net_gain_usd <= r1.p90_net_gain_usd
    assert 0.0 <= r1.prob_joint_target_met <= r1.prob_build_beats_commercial


def test_bounded_formal_checker_catches_defect_and_verifies_exclusivity() -> None:
    report = check_pool_unit_exclusivity_spec()
    assert report.all_invariants_hold is True
    assert report.deadlock_free is True
    assert report.states_explored >= 6

    # Deliberately buggy state machine allowing double verification -> caught with trace!
    def _buggy_step(state: Hashable, ev: str) -> Hashable | None:
        assert isinstance(state, int)
        return state + 1 if ev == "verify" else None

    bad = check_bounded_fsm(
        spec_name="buggy_double_verify",
        initial_state=0,
        events=["verify"],
        transition_fn=_buggy_step,
        invariants={"at_most_one": lambda s: isinstance(s, int) and s <= 1},
        max_depth=5,
    )
    assert bad.all_invariants_hold is False
    assert bad.violated_property == "invariant:at_most_one"
    assert len(bad.counterexample_trace) >= 2


def test_markov_and_right_censored_kaplan_meier_queue_forecast() -> None:
    # Exact worked case from SIRI_STATE_MACHINE_ARCHITECTURE.md:
    # 20% daily chance over 5 days -> ~67.2% (0.6723)
    assert markov_acquisition_probability(0.20, 5.0) == pytest.approx(0.6723)

    forecast = forecast_queue_wait(
        observations=[
            WaitObservation(job_id="j1", wait_days=1.0, status="acquired"),
            WaitObservation(job_id="j2", wait_days=2.0, status="withdrawn"),
            WaitObservation(job_id="j3", wait_days=3.0, status="acquired"),
            WaitObservation(job_id="j4", wait_days=4.0, status="right_censored"),
        ],
        horizon_days=5.0,
        markov_daily_offer_prob=0.20,
    )
    assert forecast.markov_prob_acquired_by_horizon == pytest.approx(0.6723)
    # At t=1: d=1/4 -> S=0.75; at t=3 (j2 withdrawn at 2): n=2, d=1 -> S=0.375 -> F=0.625
    assert forecast.kaplan_meier_prob_acquired_by_horizon == pytest.approx(0.625)
    assert forecast.right_censored_count == 1
    assert forecast.withdrawn_count == 1


def test_evolutionary_policy_search_and_new_cli_commands() -> None:
    sites = [
        DispatchSite(site_id="shared-yard", available_hours=16.0, operating_cost_per_hour_usd=20.0),
    ]
    loads = [
        DispatchLoad(
            load_id="L-large-1",
            community_id="big-town",
            community_size_tier="large",
            age_hours=10.0,
            deadline_hours=24.0,
            processing_hours=6.0,
            haul_cost_by_site_usd={"shared-yard": 40.0},
            energy_kwh_by_site={"shared-yard": 15.0},
        ),
        DispatchLoad(
            load_id="L-large-2",
            community_id="big-town",
            community_size_tier="large",
            age_hours=9.0,
            deadline_hours=24.0,
            processing_hours=6.0,
            haul_cost_by_site_usd={"shared-yard": 45.0},
            energy_kwh_by_site={"shared-yard": 15.0},
        ),
        DispatchLoad(
            load_id="L-small-urgent",
            community_id="small-village",
            community_size_tier="small",
            age_hours=6.0,
            deadline_hours=8.0,
            processing_hours=4.0,
            haul_cost_by_site_usd={"shared-yard": 30.0},
            energy_kwh_by_site={"shared-yard": 10.0},
        ),
    ]

    summary = run_policy_search(
        baseline_name="fifo_lowest_cost",
        baseline_fn=fifo_lowest_cost_policy,
        candidates=[("deadline_small_aware", deadline_and_small_community_aware_policy)],
        hidden_loads=loads,
        hidden_sites=sites,
        max_small_community_wait_limit_hours=12.0,
    )
    assert summary.baseline_policy.passed_all_guards is False
    assert summary.software_improvement_found is True
    assert summary.best_policy.policy_name == "deadline_small_aware"
    assert summary.best_policy.passed_all_guards is True
    assert summary.best_policy.on_time_loads == 3
    assert summary.baseline_policy.on_time_loads == 2

    runner = CliRunner()
    assert runner.invoke(app, ["economics", "evsi-demo"]).exit_code == 0
    assert runner.invoke(app, ["pool", "check-spec"]).exit_code == 0
    assert runner.invoke(app, ["improve", "search-policy"]).exit_code == 0
