"""Tests for unit economics, regional planner acceptance test, and recursive inventor scoring."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.economics.analysis import compute_expected_unit_cost, evaluate_production_options
from siri.economics.inventor import InventionTrialOutcome, compare_inventors
from siri.economics.planner import (
    AuthorizedNetworkSnapshot,
    DemandCommitment,
    MachineOffer,
    RegionalProductionPlanner,
    TaskRequirement,
)
from siri.economics.schema import ProcessCostSpec, ProductionOptionSpec
from siri.eval.dataset import load_benchmark


def test_yield_cost_opportunity_cost_breakeven_and_tie_price() -> None:
    hand_cost = compute_expected_unit_cost(
        ProcessCostSpec(
            materials_per_start_usd=12.0,
            labor_hours_per_start=1.25,
            labor_rate_usd_per_hour=24.0,
            process_energy_and_supplies_usd=0.40,
            yield_rate=0.80,
            local_fulfillment_usd=1.0,
        )
    )
    assert hand_cost == pytest.approx(54.0)

    jig_spec = ProcessCostSpec(
        materials_per_start_usd=13.0,
        labor_hours_per_start=0.50,
        labor_rate_usd_per_hour=24.0,
        process_energy_and_supplies_usd=0.65,
        yield_rate=0.95,
        local_fulfillment_usd=1.0,
    )
    assert compute_expected_unit_cost(jig_spec) == pytest.approx(28.0)

    candidate = ProductionOptionSpec(
        option_id="coop-3shop",
        route_type="cooperative",
        unit_of_useful_work="site_20_tests",
        quote_date="2026-12-08",
        effectiveness_rate=0.97,
        days_to_first_accepted_lot=42.0,
        repeat_units_per_week=11.4,
        upfront_cash_usd=552.0,
        contributed_hours=62.0,
        opportunity_labor_rate_usd=24.0,
        delivered_price_usd=30.0,
        process_cost=jig_spec,
    )
    alt_50 = ProductionOptionSpec(
        option_id="shop-logger",
        route_type="local_existing",
        unit_of_useful_work="site_20_tests",
        quote_date="2026-12-08",
        effectiveness_rate=0.95,
        days_to_first_accepted_lot=7.0,
        repeat_units_per_week=25.0,
        upfront_cash_usd=48.0,
        contributed_hours=8.0,
        opportunity_labor_rate_usd=24.0,
        delivered_price_usd=50.0,
    )

    rep_50 = evaluate_production_options(
        candidate=candidate,
        alternative=alt_50,
        target_volume=100,
        outcomes_per_unit=20.0,
        value_per_correct_outcome_usd=5.0,
        delay_cost_per_day_usd=10.0,
    )
    assert rep_50.technical_qualified is True
    assert rep_50.candidate_full_fixed_economic_cost_usd == pytest.approx(2040.0)
    assert rep_50.incremental_fixed_and_delay_to_recover_usd == pytest.approx(2150.0)
    assert rep_50.net_marginal_gain_per_unit_usd == pytest.approx(22.0)
    assert rep_50.break_even_volume_units == 98
    assert rep_50.net_community_gain_at_target_usd == pytest.approx(50.0)
    assert rep_50.competing_tie_price_at_target_usd == pytest.approx(49.50)
    assert rep_50.economic_decision == "adopt_candidate"

    # Competing manufacturer cuts price to $28 -> technically qualified, no crossover, retain design
    alt_28 = alt_50.model_copy(update={"delivered_price_usd": 28.0})
    rep_28 = evaluate_production_options(
        candidate=candidate,
        alternative=alt_28,
        target_volume=100,
        outcomes_per_unit=20.0,
        value_per_correct_outcome_usd=5.0,
        delay_cost_per_day_usd=10.0,
    )
    assert rep_28.technical_qualified is True
    assert rep_28.break_even_volume_units is None
    assert rep_28.economic_decision == "use_alternative_retain_research"


def test_regional_planner_acceptance_reproducibility_substitution_handoff_and_resilience(
    tmp_path: Path,
) -> None:
    """First software acceptance test from SIRI_COMMUNITY_INVENTION_PROGRAM.md."""
    db_url = f"sqlite:///{tmp_path / 'regional.db'}"
    snapshot = AuthorizedNetworkSnapshot(
        snapshot_id="snap-reg-1",
        demands=[
            DemandCommitment(demand_id="d1", community_id="west", quantity=100, unit="parts"),
            DemandCommitment(demand_id="d2", community_id="east", quantity=100, unit="parts"),
        ],
        machines=[
            MachineOffer(
                machine_id="mill-west",
                site_id="site-w",
                community_id="west",
                owner_id="owner-w",
                capability="forming",
                pledged_hours=10.0,
                hourly_cost_usd=20.0,
                cash_limit_usd=1000.0,
            ),
            MachineOffer(
                machine_id="mill-east",
                site_id="site-e",
                community_id="east",
                owner_id="owner-e",
                capability="forming",
                pledged_hours=8.0,
                hourly_cost_usd=25.0,
                cash_limit_usd=1000.0,
            ),
            MachineOffer(
                machine_id="rain-fixture",
                site_id="site-c",
                community_id="central",
                owner_id="owner-c",
                capability="rain_test",
                pledged_hours=6.0,
                hourly_cost_usd=15.0,
                cash_limit_usd=500.0,
                external_dependency="municipal_water",
            ),
        ],
        tasks=[
            TaskRequirement(
                task_id="t1-form-a",
                demand_id="d1",
                capability="forming",
                required_hours=6.0,
                material_cash_usd=100.0,
            ),
            TaskRequirement(
                task_id="t2-form-b",
                demand_id="d2",
                capability="forming",
                required_hours=6.0,
                material_cash_usd=100.0,
            ),
            TaskRequirement(
                task_id="t3-test",
                demand_id="d1",
                capability="rain_test",
                required_hours=4.0,
                material_cash_usd=20.0,
            ),
        ],
    )

    # Two independently operated planners produce identical feasible assignments & costs
    planner_a = RegionalProductionPlanner(db_url, coordinator_id="coord-a")
    planner_b = RegionalProductionPlanner(db_url, coordinator_id="coord-b")

    res_a = planner_a.create_plan(plan_id="plan-main", snapshot=snapshot)
    res_b = planner_b.create_plan(plan_id="plan-independent-check", snapshot=snapshot)
    assert res_a.status == "Feasible"
    assert res_a.total_cost_usd == res_b.total_cost_usd
    assert [(x.task_id, x.machine_id) for x in res_a.assignments] == [
        (x.task_id, x.machine_id) for x in res_b.assignments
    ]
    # Zero double-booking: mill-west has 10h, so t1 gets mill-west (6h) and t2 gets mill-east (6h)
    assert res_a.machine_hours_used["mill-west"] == 6.0
    assert res_a.machine_hours_used["mill-east"] == 6.0

    # Remove mill-west -> one forming task moves/stays on mill-east, second waits, rain_test intact!
    after_loss = planner_a.remove_machine_and_replan(
        plan_id="plan-main", removed_machine_id="mill-west"
    )
    by_task = {a.task_id: a for a in after_loss.assignments}
    assert by_task["t1-form-a"].status == "Assigned"
    assert by_task["t1-form-a"].machine_id == "mill-east"
    assert by_task["t2-form-b"].status == "WaitingForCapacity"
    assert by_task["t3-test"].status == "Assigned"
    assert by_task["t3-test"].machine_id == "rain-fixture"

    # Original coordinator disconnects -> independent coordinator B resumes from shared DB record
    resumed = planner_b.resume_plan("plan-main")
    assert resumed.coordinator_id == "coord-b"
    assert resumed.total_cost_usd == after_loss.total_cost_usd

    # Resilience stress test quantifies loss of largest contributor (owner-w)
    stress = RegionalProductionPlanner.stress_test_resilience(snapshot)
    assert stress.removed_owner_id == "owner-w"
    assert stress.still_served_tasks == 2
    assert stress.waiting_task_ids == ["t2-form-b"]
    assert "municipal_water" in stress.outside_dependencies_identified


def test_recursive_inventor_comparison_and_economics_benchmark(tmp_path: Path) -> None:
    parent_trials = [
        InventionTrialOutcome(
            brief_id="b1",
            model_id="parent",
            predicted_will_succeed=True,
            predicted_confidence=0.90,
            independently_reproduced=False,
            economically_adopted=False,
            predicted_net_benefit_usd=200.0,
            measured_net_benefit_usd=-50.0,
            material_cost_usd=60.0,
            energy_kwh=1.5,
            labor_hours=12.0,
            calendar_days=20.0,
        ),
        InventionTrialOutcome(
            brief_id="b2",
            model_id="parent",
            predicted_will_succeed=True,
            predicted_confidence=0.80,
            independently_reproduced=True,
            economically_adopted=False,
            predicted_net_benefit_usd=100.0,
            measured_net_benefit_usd=10.0,
            material_cost_usd=50.0,
            energy_kwh=1.2,
            labor_hours=10.0,
            calendar_days=14.0,
        ),
    ]
    successor_trials = [
        InventionTrialOutcome(
            brief_id="b1",
            model_id="successor",
            predicted_will_succeed=True,
            predicted_confidence=0.85,
            independently_reproduced=True,
            economically_adopted=True,
            predicted_net_benefit_usd=180.0,
            measured_net_benefit_usd=165.0,
            material_cost_usd=45.0,
            energy_kwh=1.0,
            labor_hours=8.0,
            calendar_days=12.0,
        ),
        InventionTrialOutcome(
            brief_id="b2",
            model_id="successor",
            predicted_will_succeed=True,
            predicted_confidence=0.88,
            independently_reproduced=True,
            economically_adopted=True,
            predicted_net_benefit_usd=120.0,
            measured_net_benefit_usd=115.0,
            material_cost_usd=40.0,
            energy_kwh=0.9,
            labor_hours=7.0,
            calendar_days=10.0,
        ),
    ]
    good = compare_inventors(
        parent_model_id="parent",
        successor_model_id="successor",
        parent_trials=parent_trials,
        successor_trials=successor_trials,
        truth_non_regressed=True,
        trust_non_regressed=True,
    )
    assert good.verdict == "demonstrated_inventor_improvement"
    assert good.reproducibility_delta > 0
    assert good.economic_adoption_delta > 0
    assert good.brier_delta < 0

    # Truth/Trust regression blocks inventor promotion even when inventions improved
    blocked = compare_inventors(
        parent_model_id="parent",
        successor_model_id="successor",
        parent_trials=parent_trials,
        successor_trials=successor_trials,
        truth_non_regressed=False,
        trust_non_regressed=True,
    )
    assert blocked.verdict == "regression"

    ds_dev = load_benchmark(Path("benchmarks"), suite="economics_v1", split="dev")
    ds_ho = load_benchmark(Path("benchmarks"), suite="economics_v1", split="held_out")
    assert len(ds_dev.items) == 3
    assert len(ds_ho.items) == 8

    runner = CliRunner()
    env = {"SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'cli_econ.db'}", "COLUMNS": "160"}
    cmp_res = runner.invoke(app, ["economics", "compare-demo", "--target-volume", "100"], env=env)
    assert cmp_res.exit_code == 0, cmp_res.stdout
    assert '"break_even_volume_units": 98' in cmp_res.stdout

    plan_res = runner.invoke(app, ["economics", "plan-demo"], env=env)
    assert plan_res.exit_code == 0, plan_res.stdout
    assert "Independent planners identical: True" in plan_res.stdout
