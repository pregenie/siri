"""Unit-economics, yield-adjusted costing, break-even crossover, and tie-price analysis."""

from __future__ import annotations

import math
from typing import Literal

from siri.economics.schema import (
    EconomicComparisonReport,
    ProcessCostSpec,
    ProductionOptionSpec,
)


def compute_expected_unit_cost(spec: ProcessCostSpec) -> float:
    """Compute yield-adjusted production & fulfillment cost per accepted unit."""
    start_cost = (
        spec.materials_per_start_usd
        + spec.labor_hours_per_start * spec.labor_rate_usd_per_hour
        + spec.process_energy_and_supplies_usd
    )
    return round((start_cost / spec.yield_rate) + spec.local_fulfillment_usd, 4)


def full_fixed_economic_cost(option: ProductionOptionSpec) -> float:
    """Value upfront cash PLUS donated/volunteered setup hours at full opportunity cost."""
    return round(
        option.upfront_cash_usd + option.contributed_hours * option.opportunity_labor_rate_usd,
        2,
    )


def evaluate_production_options(
    *,
    candidate: ProductionOptionSpec,
    alternative: ProductionOptionSpec,
    target_volume: int,
    outcomes_per_unit: float = 1.0,
    value_per_correct_outcome_usd: float = 0.0,
    delay_cost_per_day_usd: float = 0.0,
) -> EconomicComparisonReport:
    """Compare cooperative/hybrid invention vs best dated alternative at equal work & volume.

    Strictly separates technical qualification from economic adoption so validated research
    is retained even when buying an alternative wins the current production decision.
    """
    if target_volume <= 0:
        raise ValueError("target_volume must be positive.")

    technical_qualified = candidate.effectiveness_rate >= candidate.min_acceptable_effectiveness
    cash_feasible = (
        candidate.available_cash_limit_usd is None
        or candidate.upfront_cash_usd <= candidate.available_cash_limit_usd
    )

    unit_prod_cost = (
        compute_expected_unit_cost(candidate.process_cost)
        if candidate.process_cost is not None
        else None
    )

    cand_fixed = full_fixed_economic_cost(candidate)
    alt_fixed = full_fixed_economic_cost(alternative)
    extra_fixed = cand_fixed - alt_fixed
    extra_delay_days = max(
        0.0, candidate.days_to_first_accepted_lot - alternative.days_to_first_accepted_lot
    )
    extra_delay_cost = extra_delay_days * delay_cost_per_day_usd
    to_recover = round(extra_fixed + extra_delay_cost, 2)

    marginal_eff_val = round(
        (candidate.effectiveness_rate - alternative.effectiveness_rate)
        * outcomes_per_unit
        * value_per_correct_outcome_usd,
        4,
    )
    marginal_price_saving = round(
        alternative.delivered_price_usd - candidate.delivered_price_usd, 4
    )
    extra_opex = round(
        candidate.extra_operating_cost_per_unit_usd
        - alternative.extra_operating_cost_per_unit_usd,
        4,
    )
    net_marginal_gain = round(marginal_eff_val + marginal_price_saving - extra_opex, 4)

    break_even: int | None
    if to_recover <= 0.0 and net_marginal_gain > 0.0:
        break_even = 1
    elif net_marginal_gain <= 0.0:
        break_even = None
    else:
        break_even = math.ceil(to_recover / net_marginal_gain)

    tie_price = round(
        candidate.delivered_price_usd
        - marginal_eff_val
        + extra_opex
        + (to_recover / target_volume),
        4,
    )
    net_gain_target = round(target_volume * net_marginal_gain - to_recover, 2)

    decision: Literal[
        "adopt_candidate",
        "use_alternative_retain_research",
        "technically_unqualified",
        "cash_constrained_queue_or_buy",
    ]
    if not technical_qualified:
        decision = "technically_unqualified"
        rationale = (
            f"Effectiveness {candidate.effectiveness_rate:.2%} below minimum "
            f"{candidate.min_acceptable_effectiveness:.2%}."
        )
    elif not cash_feasible:
        decision = "cash_constrained_queue_or_buy"
        rationale = (
            f"Upfront cash ${candidate.upfront_cash_usd:.2f} exceeds member cash limit "
            f"${candidate.available_cash_limit_usd:.2f}; retain design and pool additional cash "
            "or use alternative."
        )
    elif net_gain_target > 0.0:
        decision = "adopt_candidate"
        rationale = (
            f"Technically qualified and yields +${net_gain_target:.2f} net community gain at "
            f"{target_volume} units (break-even={break_even}, competing tie=${tie_price:.2f})."
        )
    else:
        decision = "use_alternative_retain_research"
        rationale = (
            f"Technically qualified, but alternative wins at {target_volume} units "
            f"(net={net_gain_target:+.2f}, break-even={break_even}, tie=${tie_price:.2f}). "
            "Retain verified design for future volume or price changes."
        )

    return EconomicComparisonReport(
        candidate_id=candidate.option_id,
        alternative_id=alternative.option_id,
        unit_of_useful_work=candidate.unit_of_useful_work,
        target_volume=target_volume,
        technical_qualified=technical_qualified,
        cash_feasible=cash_feasible,
        expected_unit_production_cost_usd=unit_prod_cost,
        candidate_full_fixed_economic_cost_usd=cand_fixed,
        alternative_full_fixed_economic_cost_usd=alt_fixed,
        incremental_fixed_and_delay_to_recover_usd=to_recover,
        marginal_effectiveness_value_per_unit_usd=marginal_eff_val,
        marginal_price_saving_per_unit_usd=marginal_price_saving,
        net_marginal_gain_per_unit_usd=net_marginal_gain,
        break_even_volume_units=break_even,
        competing_tie_price_at_target_usd=tie_price,
        net_community_gain_at_target_usd=net_gain_target,
        economic_decision=decision,
        decision_rationale=rationale,
    )
