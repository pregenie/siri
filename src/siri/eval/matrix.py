"""Multi-Attribute Cross-Transfer Evaluation Matrix (SIRI Multi-Attribute Strategy)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, Field

TransferEffect = Literal[
    "primary_target",
    "positive_transfer",
    "negative_transfer",
    "independence",
    "synergy",
]


class MatrixCell(BaseModel):
    """Single (model, attribute) measurement with delta and transfer classification."""

    model_id: str
    attribute: str
    score: float
    baseline_score: float
    delta: float
    effect: TransferEffect


class AttributeMatrixReport(BaseModel):
    """Full cross-attribute evaluation matrix preserving every constituent attribute."""

    baseline_model_id: str
    attributes: list[str]
    model_ids: list[str]
    cells: list[MatrixCell] = Field(default_factory=list)
    positive_transfers: list[str] = Field(default_factory=list)
    negative_transfers: list[str] = Field(default_factory=list)
    synergies: list[str] = Field(default_factory=list)


def build_cross_attribute_matrix(
    *,
    baseline_model_id: str,
    baseline_scores: Mapping[str, float],
    candidate_scores: Mapping[str, Mapping[str, float]],
    primary_attributes: Mapping[str, Sequence[str]],
    tolerance: float = 0.02,
) -> AttributeMatrixReport:
    """Compare baseline, independent specialists, and combined models across all attributes."""
    attributes = sorted(baseline_scores.keys())
    model_ids = sorted(candidate_scores.keys())

    # Track best single-attribute specialist score per attribute to detect synergy
    best_single_specialist: dict[str, float] = dict(baseline_scores)
    for model_id, scores in candidate_scores.items():
        primaries = list(primary_attributes.get(model_id, []))
        if len(primaries) == 1:
            for attr in attributes:
                if attr in scores:
                    best_single_specialist[attr] = max(
                        best_single_specialist.get(attr, 0.0), float(scores[attr])
                    )

    cells: list[MatrixCell] = []
    positive_transfers: list[str] = []
    negative_transfers: list[str] = []
    synergies: list[str] = []

    for model_id in model_ids:
        scores = candidate_scores[model_id]
        primary_set = set(primary_attributes.get(model_id, []))
        is_combined = len(primary_set) > 1

        for attr in attributes:
            if attr not in scores:
                continue
            base_val = float(baseline_scores[attr])
            cand_val = float(scores[attr])
            delta = round(cand_val - base_val, 4)

            if is_combined and cand_val > best_single_specialist[attr] + tolerance:
                effect: TransferEffect = "synergy"
                synergies.append(f"{model_id}:{attr}({delta:+.2%})")
            elif attr in primary_set:
                effect = "primary_target"
            elif delta > tolerance:
                effect = "positive_transfer"
                positive_transfers.append(f"{model_id}->{attr}({delta:+.2%})")
            elif delta < -tolerance:
                effect = "negative_transfer"
                negative_transfers.append(f"{model_id}->{attr}({delta:+.2%})")
            else:
                effect = "independence"

            cells.append(
                MatrixCell(
                    model_id=model_id,
                    attribute=attr,
                    score=round(cand_val, 4),
                    baseline_score=round(base_val, 4),
                    delta=delta,
                    effect=effect,
                )
            )

    return AttributeMatrixReport(
        baseline_model_id=baseline_model_id,
        attributes=attributes,
        model_ids=model_ids,
        cells=cells,
        positive_transfers=positive_transfers,
        negative_transfers=negative_transfers,
        synergies=synergies,
    )
