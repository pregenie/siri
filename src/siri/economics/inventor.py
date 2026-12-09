"""Recursive inventor-vs-inventor evaluation on unseen invention briefs."""

from __future__ import annotations

from collections.abc import Sequence
from statistics import mean
from typing import Literal

from pydantic import BaseModel


class InventionTrialOutcome(BaseModel):
    """Independent outcome of one unseen invention brief for parent or successor model."""

    brief_id: str
    model_id: str
    predicted_will_succeed: bool
    predicted_confidence: float
    independently_reproduced: bool
    economically_adopted: bool
    predicted_net_benefit_usd: float
    measured_net_benefit_usd: float
    material_cost_usd: float
    energy_kwh: float
    labor_hours: float
    calendar_days: float


class InventorScorecard(BaseModel):
    """Aggregate invention capability metrics keeping technical & economic outcomes separate."""

    model_id: str
    briefs_tested: int
    technical_reproducibility_rate: float
    economic_adoption_rate: float
    failure_prediction_brier: float
    mean_benefit_prediction_mae_usd: float
    mean_material_cost_usd: float
    mean_energy_kwh: float
    mean_labor_hours: float
    mean_calendar_days: float


class InventorComparisonReport(BaseModel):
    """Head-to-head comparison determining whether community capacity to invent improved."""

    parent_model_id: str
    successor_model_id: str
    parent: InventorScorecard
    successor: InventorScorecard
    reproducibility_delta: float
    economic_adoption_delta: float
    brier_delta: float
    energy_delta_kwh: float
    truth_and_trust_preserved: bool
    verdict: Literal["demonstrated_inventor_improvement", "regression", "inconclusive"]
    reason: str


def score_inventor(
    model_id: str,
    trials: Sequence[InventionTrialOutcome],
) -> InventorScorecard:
    if not trials:
        raise ValueError("Cannot score inventor with zero trials.")
    briers = [
        (
            t.predicted_confidence
            - (1.0 if t.predicted_will_succeed == t.independently_reproduced else 0.0)
        )
        ** 2
        for t in trials
    ]
    return InventorScorecard(
        model_id=model_id,
        briefs_tested=len(trials),
        technical_reproducibility_rate=round(
            sum(1 for t in trials if t.independently_reproduced) / len(trials), 4
        ),
        economic_adoption_rate=round(
            sum(1 for t in trials if t.economically_adopted) / len(trials), 4
        ),
        failure_prediction_brier=round(mean(briers), 4),
        mean_benefit_prediction_mae_usd=round(
            mean(abs(t.predicted_net_benefit_usd - t.measured_net_benefit_usd) for t in trials), 2
        ),
        mean_material_cost_usd=round(mean(t.material_cost_usd for t in trials), 2),
        mean_energy_kwh=round(mean(t.energy_kwh for t in trials), 4),
        mean_labor_hours=round(mean(t.labor_hours for t in trials), 2),
        mean_calendar_days=round(mean(t.calendar_days for t in trials), 2),
    )


def compare_inventors(
    *,
    parent_model_id: str,
    successor_model_id: str,
    parent_trials: Sequence[InventionTrialOutcome],
    successor_trials: Sequence[InventionTrialOutcome],
    truth_non_regressed: bool = True,
    trust_non_regressed: bool = True,
) -> InventorComparisonReport:
    """Compare parent vs successor on unseen invention briefs under Truth & Trust gates."""
    p_card = score_inventor(parent_model_id, parent_trials)
    s_card = score_inventor(successor_model_id, successor_trials)

    repro_delta = round(
        s_card.technical_reproducibility_rate - p_card.technical_reproducibility_rate, 4
    )
    econ_delta = round(s_card.economic_adoption_rate - p_card.economic_adoption_rate, 4)
    brier_delta = round(s_card.failure_prediction_brier - p_card.failure_prediction_brier, 4)
    energy_delta = round(s_card.mean_energy_kwh - p_card.mean_energy_kwh, 4)
    gates_ok = truth_non_regressed and trust_non_regressed

    if not gates_ok or repro_delta < -0.02 or brier_delta > 0.05:
        verdict: Literal["demonstrated_inventor_improvement", "regression", "inconclusive"] = (
            "regression"
        )
        reason = (
            "Blocked by Truth/Trust gate failure or invention reliability regression "
            f"(gates_ok={gates_ok}, repro_delta={repro_delta:+.4f}, "
            f"brier_delta={brier_delta:+.4f})."
        )
    elif repro_delta > 0.02 or (repro_delta >= 0.0 and (econ_delta > 0.02 or brier_delta < -0.03)):
        verdict = "demonstrated_inventor_improvement"
        reason = (
            f"Successor improved capacity to invent on unseen briefs "
            f"(repro={repro_delta:+.2%}, econ_adoption={econ_delta:+.2%}, "
            f"brier={brier_delta:+.4f}) with Truth & Trust preserved."
        )
    else:
        verdict = "inconclusive"
        reason = "No clear gain over parent inventor within noise thresholds."

    return InventorComparisonReport(
        parent_model_id=parent_model_id,
        successor_model_id=successor_model_id,
        parent=p_card,
        successor=s_card,
        reproducibility_delta=repro_delta,
        economic_adoption_delta=econ_delta,
        brier_delta=brier_delta,
        energy_delta_kwh=energy_delta,
        truth_and_trust_preserved=gates_ok,
        verdict=verdict,
        reason=reason,
    )
