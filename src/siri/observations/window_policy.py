"""Explainable adaptive window selector (`observations/window_policy.py`).

Implements Step 3 & Step 4 of Section 3 and Section 8 (`WindowDecision`, `select()`):
- Ranks admissible candidate window policies minimizing expected horizon loss + resource costs
  (delay, energy, transfer, missed-answer, and switching costs).
- Records plain-English rationale, measured timescales, competing alternatives, fallback, and
  explicit `reconsider_on` triggers so the AI can always explain why a duration was chosen.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from siri.observations.timescales import TimescaleDescriptor


class WindowCandidateCost(BaseModel):
    """Validated loss and operational cost for one candidate window policy at a given horizon."""

    window_s: float = Field(gt=0.0)
    hop_s: float = Field(gt=0.0)
    estimated_horizon_loss: float = Field(ge=0.0)
    delay_cost: float = Field(default=0.0, ge=0.0)
    energy_cost: float = Field(default=0.0, ge=0.0)
    transfer_cost: float = Field(default=0.0, ge=0.0)
    missed_cost: float = Field(default=0.0, ge=0.0)
    switch_cost: float = Field(default=0.0, ge=0.0)
    supported_by_prefix: bool = True


class WindowSelectionBudget(BaseModel):
    """Declared cost weights and retention / latency ceilings."""

    max_window_s: float = Field(default=3600.0, gt=0.0)
    lambda_delay: float = Field(default=1.0, ge=0.0)
    lambda_energy: float = Field(default=1.0, ge=0.0)
    lambda_transfer: float = Field(default=1.0, ge=0.0)
    lambda_missed: float = Field(default=1.0, ge=0.0)
    lambda_switch: float = Field(default=1.0, ge=0.0)


class WindowDecision(BaseModel):
    """Immutable, explainable window selection record bound to manifest, task, and horizon."""

    schema_version: int = 1
    policy_version: str
    task_id: str
    horizon_s: float
    selected_window_s: float | None = None
    selected_hop_s: float | None = None
    selected_total_cost: float | None = None
    cycle_window_s: float | None = None
    memory_window_s: float | None = None
    alternatives_s: list[float] = Field(default_factory=list)
    decision: Literal["selected", "abstain_fallback"]
    reason: str
    fallback: str = "use supported features only and request more history"
    reconsider_on: list[str] = Field(
        default_factory=lambda: [
            "speed_change",
            "changed_decay",
            "quality_drop",
            "matured_score",
        ]
    )


def select(
    descriptors: TimescaleDescriptor,
    *,
    task_id: str,
    horizon_s: float,
    candidates: Sequence[WindowCandidateCost],
    budget: WindowSelectionBudget | None = None,
    policy_version: str = "window-policy-v1",
) -> WindowDecision:
    """Rank admissible window candidates under Section 3 Step 3 cost objective."""
    b = budget or WindowSelectionBudget()
    admissible = [c for c in candidates if c.supported_by_prefix and c.window_s <= b.max_window_s]
    all_alts = sorted({c.window_s for c in candidates})

    if not admissible:
        return WindowDecision(
            policy_version=policy_version,
            task_id=task_id,
            horizon_s=horizon_s,
            cycle_window_s=descriptors.cycle_window_s,
            memory_window_s=descriptors.memory_window_s,
            alternatives_s=all_alts,
            decision="abstain_fallback",
            reason=(
                f"No admissible candidate within max_window_s={b.max_window_s} "
                f"(timescale status={descriptors.uncertainty_status})."
            ),
        )

    def _obj(c: WindowCandidateCost) -> tuple[float, float]:
        total = (
            c.estimated_horizon_loss
            + b.lambda_delay * c.delay_cost
            + b.lambda_energy * c.energy_cost
            + b.lambda_transfer * c.transfer_cost
            + b.lambda_missed * c.missed_cost
            + b.lambda_switch * c.switch_cost
        )
        return (round(total, 9), c.window_s)

    best = min(admissible, key=_obj)
    best_cost = _obj(best)[0]
    return WindowDecision(
        policy_version=policy_version,
        task_id=task_id,
        horizon_s=horizon_s,
        selected_window_s=best.window_s,
        selected_hop_s=best.hop_s,
        selected_total_cost=best_cost,
        cycle_window_s=descriptors.cycle_window_s,
        memory_window_s=descriptors.memory_window_s,
        alternatives_s=all_alts,
        decision="selected",
        reason=(
            f"Selected window={best.window_s}s (hop={best.hop_s}s) minimizing total cost "
            f"{best_cost:.6f} across {len(admissible)} admissible candidates for horizon "
            f"{horizon_s}s."
        ),
    )
