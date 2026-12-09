"""Schemas for unit economics, full opportunity costing, and technical vs economic decisions."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ProcessCostSpec(BaseModel):
    """Per-start manufacturing inputs, labor, energy, yield, and local fulfillment."""

    materials_per_start_usd: float = Field(ge=0.0)
    labor_hours_per_start: float = Field(ge=0.0)
    labor_rate_usd_per_hour: float = Field(default=24.0, ge=0.0)
    process_energy_and_supplies_usd: float = Field(default=0.0, ge=0.0)
    yield_rate: float = Field(gt=0.0, le=1.0)
    local_fulfillment_usd: float = Field(default=0.0, ge=0.0)


class ProductionOptionSpec(BaseModel):
    """Complete technical, time, cash, and economic specification for one supply route."""

    option_id: str
    route_type: Literal["commercial", "local_existing", "cooperative", "hybrid"]
    unit_of_useful_work: str
    quote_date: str
    effectiveness_rate: float = Field(ge=0.0, le=1.0)
    min_acceptable_effectiveness: float = Field(default=0.90, ge=0.0, le=1.0)
    days_to_first_accepted_lot: float = Field(ge=0.0)
    repeat_units_per_week: float = Field(gt=0.0)
    upfront_cash_usd: float = Field(ge=0.0)
    contributed_hours: float = Field(default=0.0, ge=0.0)
    opportunity_labor_rate_usd: float = Field(default=24.0, ge=0.0)
    delivered_price_usd: float = Field(ge=0.0)
    extra_operating_cost_per_unit_usd: float = Field(default=0.0, ge=0.0)
    process_cost: ProcessCostSpec | None = None
    available_cash_limit_usd: float | None = Field(default=None, ge=0.0)


class EconomicComparisonReport(BaseModel):
    """Separates technical qualification from economic adoption with full break-even math."""

    candidate_id: str
    alternative_id: str
    unit_of_useful_work: str
    target_volume: int
    technical_qualified: bool
    cash_feasible: bool
    expected_unit_production_cost_usd: float | None = None
    candidate_full_fixed_economic_cost_usd: float
    alternative_full_fixed_economic_cost_usd: float
    incremental_fixed_and_delay_to_recover_usd: float
    marginal_effectiveness_value_per_unit_usd: float
    marginal_price_saving_per_unit_usd: float
    net_marginal_gain_per_unit_usd: float
    break_even_volume_units: int | None = None
    competing_tie_price_at_target_usd: float
    net_community_gain_at_target_usd: float
    economic_decision: Literal[
        "adopt_candidate",
        "use_alternative_retain_research",
        "technically_unqualified",
        "cash_constrained_queue_or_buy",
    ]
    decision_rationale: str
