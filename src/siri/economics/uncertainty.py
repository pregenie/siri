"""Monte Carlo correlated decision propagation & Expected Value of Sample Information (EVSI)."""

from __future__ import annotations

import math
import random
from collections.abc import Sequence

from pydantic import BaseModel, Field


class RegimeOutcome(BaseModel):
    """One uncertain state of the world with prior probability and build-vs-buy payoff."""

    regime_id: str
    prior_probability: float = Field(gt=0.0, le=1.0)
    build_net_payoff_usd: float
    buy_net_payoff_usd: float = 0.0
    test_accuracy: float = Field(ge=0.5, le=1.0)


class EVSIReport(BaseModel):
    """Marginal price for information: whether a pilot/calibration test is worth buying."""

    prior_best_action: str
    prior_expected_payoff_usd: float
    expected_payoff_with_test_usd: float
    evsi_usd: float
    test_cost_and_delay_usd: float
    net_evsi_after_cost_usd: float
    worth_buying_test: bool
    prob_favorable_signal: float


def compute_binary_evsi(
    *,
    prob_favorable_state: float,
    favorable_build_gain_usd: float,
    unfavorable_build_loss_usd: float,
    test_accuracy_favorable: float,
    test_accuracy_unfavorable: float,
    test_cost_and_delay_usd: float,
) -> EVSIReport:
    """Compute exact Bayesian EVSI for a two-state build-vs-buy decision with noisy pilot test.

    Parameters
    ----------
    prob_favorable_state:
        Prior probability that building outperforms buying.
    favorable_build_gain_usd:
        Net gain (>= 0) of building vs buying in the favorable state.
    unfavorable_build_loss_usd:
        Net loss (>= 0) of building vs buying in the unfavorable state (entered as positive USD).
    test_accuracy_favorable:
        P(signal='favorable' | state='favorable').
    test_accuracy_unfavorable:
        P(signal='unfavorable' | state='unfavorable').
    test_cost_and_delay_usd:
        Total economic cost of running the pilot test including delay.
    """
    p_fav = prob_favorable_state
    p_unfav = 1.0 - p_fav

    ev_build_prior = p_fav * favorable_build_gain_usd - p_unfav * unfavorable_build_loss_usd
    ev_buy_prior = 0.0
    if ev_build_prior > ev_buy_prior:
        prior_action = "build"
        prior_ev = ev_build_prior
    elif ev_build_prior < ev_buy_prior:
        prior_action = "buy"
        prior_ev = ev_buy_prior
    else:
        prior_action = "indifferent"
        prior_ev = 0.0

    # Signal probabilities via Bayes' rule
    p_sig_fav = p_fav * test_accuracy_favorable + p_unfav * (1.0 - test_accuracy_unfavorable)
    p_sig_unfav = 1.0 - p_sig_fav

    ev_given_sig_fav = 0.0
    if p_sig_fav > 0.0:
        post_fav_given_fav = (p_fav * test_accuracy_favorable) / p_sig_fav
        post_unfav_given_fav = 1.0 - post_fav_given_fav
        build_ev_fav = (
            post_fav_given_fav * favorable_build_gain_usd
            - post_unfav_given_fav * unfavorable_build_loss_usd
        )
        ev_given_sig_fav = max(build_ev_fav, 0.0)

    ev_given_sig_unfav = 0.0
    if p_sig_unfav > 0.0:
        post_fav_given_unfav = (p_fav * (1.0 - test_accuracy_favorable)) / p_sig_unfav
        post_unfav_given_unfav = 1.0 - post_fav_given_unfav
        build_ev_unfav = (
            post_fav_given_unfav * favorable_build_gain_usd
            - post_unfav_given_unfav * unfavorable_build_loss_usd
        )
        ev_given_sig_unfav = max(build_ev_unfav, 0.0)

    ev_with_test = p_sig_fav * ev_given_sig_fav + p_sig_unfav * ev_given_sig_unfav
    evsi = ev_with_test - prior_ev
    net_evsi = evsi - test_cost_and_delay_usd

    return EVSIReport(
        prior_best_action=prior_action,
        prior_expected_payoff_usd=round(prior_ev, 2),
        expected_payoff_with_test_usd=round(ev_with_test, 2),
        evsi_usd=round(evsi, 2),
        test_cost_and_delay_usd=round(test_cost_and_delay_usd, 2),
        net_evsi_after_cost_usd=round(net_evsi, 2),
        worth_buying_test=(net_evsi > 0.0),
        prob_favorable_signal=round(p_sig_fav, 4),
    )


class CorrelatedMonteCarloSpec(BaseModel):
    """Joint uncertainty specification propagating correlated shocks through build vs buy."""

    volume_units: float = Field(gt=0.0)
    build_fixed_cost_usd: float = Field(ge=0.0)
    build_unit_cost_mean_usd: float = Field(ge=0.0)
    build_unit_cost_sd_usd: float = Field(ge=0.0)
    commercial_unit_price_mean_usd: float = Field(ge=0.0)
    commercial_unit_price_sd_usd: float = Field(ge=0.0)
    storm_shock_probability: float = Field(default=0.15, ge=0.0, le=1.0)
    storm_build_cost_penalty_usd: float = Field(default=0.0, ge=0.0)
    storm_delay_days_mean: float = Field(default=0.0, ge=0.0)
    baseline_readiness_days: float = Field(ge=0.0)
    deadline_days: float = Field(gt=0.0)
    observed_max_unit_cost_usd: float | None = None
    draws: int = Field(default=2000, ge=100)
    seed: int = 42


class MonteCarloDecisionReport(BaseModel):
    """Joint Monte Carlo forecast comparing cooperative build vs commercial offer on same draws."""

    draws: int
    prob_build_beats_commercial: float
    prob_meets_deadline: float
    prob_joint_target_met: float
    mean_net_gain_usd: float
    p10_net_gain_usd: float
    p50_net_gain_usd: float
    p90_net_gain_usd: float
    out_of_distribution_fraction: float


def _quantile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(math.floor(q * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


def run_monte_carlo_decision(spec: CorrelatedMonteCarloSpec) -> MonteCarloDecisionReport:
    """Propagate correlated weather/supply/price shocks through build & commercial on same draws."""
    rng = random.Random(spec.seed)
    gains: list[float] = []
    build_wins = 0
    meets_deadline = 0
    joint_met = 0
    ood_count = 0

    for _ in range(spec.draws):
        # Correlated external shock (e.g. storm increases moisture/cost AND delays readiness)
        storm = rng.random() < spec.storm_shock_probability
        common_z = rng.gauss(0.0, 1.0)

        build_unit = max(
            0.0,
            spec.build_unit_cost_mean_usd + spec.build_unit_cost_sd_usd * common_z,
        )
        comm_unit = max(
            0.0,
            spec.commercial_unit_price_mean_usd
            + spec.commercial_unit_price_sd_usd * (0.5 * common_z + 0.866 * rng.gauss(0.0, 1.0)),
        )
        storm_sd = max(0.5, spec.storm_delay_days_mean * 0.25)
        delay_days = spec.baseline_readiness_days + (
            max(0.0, rng.gauss(spec.storm_delay_days_mean, storm_sd)) if storm else 0.0
        )

        build_total = (
            spec.build_fixed_cost_usd
            + spec.volume_units * build_unit
            + (spec.storm_build_cost_penalty_usd if storm else 0.0)
        )
        comm_total = spec.volume_units * comm_unit
        net_gain = comm_total - build_total
        gains.append(net_gain)

        won = net_gain > 0.0
        on_time = delay_days <= spec.deadline_days
        if won:
            build_wins += 1
        if on_time:
            meets_deadline += 1
        if won and on_time:
            joint_met += 1
        if (
            spec.observed_max_unit_cost_usd is not None
            and build_unit > spec.observed_max_unit_cost_usd
        ):
            ood_count += 1

    gains.sort()
    n = spec.draws
    return MonteCarloDecisionReport(
        draws=n,
        prob_build_beats_commercial=round(build_wins / n, 4),
        prob_meets_deadline=round(meets_deadline / n, 4),
        prob_joint_target_met=round(joint_met / n, 4),
        mean_net_gain_usd=round(sum(gains) / n, 2),
        p10_net_gain_usd=round(_quantile(gains, 0.10), 2),
        p50_net_gain_usd=round(_quantile(gains, 0.50), 2),
        p90_net_gain_usd=round(_quantile(gains, 0.90), 2),
        out_of_distribution_fraction=round(ood_count / n, 4),
    )
