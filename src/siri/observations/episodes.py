"""Binary classification of independent episodes with any number of comparable segments.

One episode is one prediction target. The adapter defines the measurements, units,
time alignment and eligible segments. Each eligible training segment gets the binary
label of its episode. All transforms fit on supported training data only.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]


@dataclass(frozen=True)
class EpisodeBatch:
    """Tensor [episode, segment, feature] plus an input-only validity mask and schema.

    For a single observation use one segment. Pad ragged episodes with finite
    placeholders and mark the padding unsupported. An empty episode cannot be scored.
    Include units and measurement source in the ordered feature names.
    """

    values: FloatArray
    supported: BoolArray
    feature_names: tuple[str, ...]

    def take(self, indices: NDArray[np.int64]) -> EpisodeBatch:
        return EpisodeBatch(self.values[indices], self.supported[indices], self.feature_names)


def _validate(stages: EpisodeBatch) -> None:
    x, mask, names = stages.values, stages.supported, stages.feature_names
    if (
        x.ndim != 3
        or min(x.shape) < 1
        or x.shape[2] != len(names)
        or len(set(names)) != len(names)
        or any(not k.strip() for k in names)
        or not np.isfinite(x).all()
        or mask.shape != x.shape[:2]
        or mask.dtype != np.bool_
    ):
        raise ValueError("Invalid episode features, names or support mask.")
    if np.any(~mask.any(axis=1)):
        raise ValueError("No comparable segment. Withhold the estimate and review the episode.")


def _sigmoid(x: FloatArray) -> FloatArray:
    return np.asarray(np.exp(-np.logaddexp(0.0, -x)), dtype=np.float64)


@dataclass(frozen=True)
class EpisodeClassifier:
    """Standardized logistic fit using training stages only, with an unpenalized intercept."""

    feature_names: tuple[str, ...]
    center: FloatArray
    scale: FloatArray
    weights: FloatArray

    @classmethod
    def fit(
        cls,
        stages: EpisodeBatch,
        labels: NDArray[np.int64],
        *,
        required_features: tuple[str, ...],
        l2: float = 1.0,
    ) -> EpisodeClassifier:
        if stages.feature_names != required_features:
            raise ValueError(
                "Complete frozen feature manifest required. Missing, extra or reordered input."
            )
        _validate(stages)
        if labels.shape != (len(stages.values),) or not np.isin(labels, [0, 1]).all():
            raise ValueError("Expected one binary label per training episode.")
        rows = stages.values[stages.supported]
        y = (labels > 0).repeat(stages.supported.sum(1)).astype(float)
        if np.unique(y).size != 2:
            raise ValueError("Training needs both binary classes.")
        center, scale = rows.mean(0), rows.std(0)
        scale[scale < 1e-12] = 1.0
        design = np.column_stack((np.ones(len(y)), (rows - center) / scale))
        # Keep the historical unit penalty unless an experiment explicitly changes it.
        if not np.isfinite(l2) or l2 <= 0:
            raise ValueError("Regularization must be positive and finite.")
        reg = np.eye(design.shape[1]) * l2
        reg[0, 0] = 0.0
        weights = np.zeros(design.shape[1])
        for _ in range(80):
            p = _sigmoid(design @ weights)
            grad = design.T @ (p - y) + reg @ weights
            hess = design.T @ ((p * (1 - p))[:, None] * design) + reg
            delta = np.linalg.solve(hess, grad)
            weights -= delta
            if np.max(np.abs(delta)) < 1e-9:
                return cls(stages.feature_names, center, scale, weights)
        raise ValueError("Episode classifier fit did not converge.")

    def predict(self, stages: EpisodeBatch) -> FloatArray:
        """Average eligible segment scores for each episode independently of arrival order."""
        _validate(stages)
        if self.feature_names != stages.feature_names:
            raise ValueError("Feature names, units and order must match the fitted model.")
        z = (stages.values - self.center) / self.scale
        p = _sigmoid(np.sum(z * self.weights[1:], axis=2) + self.weights[0])
        result = np.where(stages.supported, p, 0.0).sum(axis=1) / stages.supported.sum(axis=1)
        if not np.isfinite(result).all():
            raise ValueError("Non-finite episode score.")
        return np.asarray(result, dtype=np.float64)


@dataclass(frozen=True)
class RepresentationChoice:
    """Development scores from leave-one-group-out comparisons and the refitted winner."""

    selected: str
    mean_group_brier: dict[str, float]
    classifier: EpisodeClassifier
    training_groups: int

    @property
    def status(self) -> str:
        # Holding one group out of two leaves just one environment per development fit.
        if self.training_groups < 3:
            return "insufficient_group_diversity"
        return "research_only"

    def candidate_for_replication(self) -> EpisodeClassifier:
        """Permit further testing only. Even a supported choice cannot self-promote."""
        if self.status != "research_only":
            raise ValueError("Every inner training fit must include multiple groups.")
        return self.classifier


def select_representation(
    candidates: dict[str, EpisodeBatch],
    labels: NDArray[np.int64],
    groups: NDArray[np.int64],
    *,
    required_features: tuple[str, ...],
) -> RepresentationChoice:
    """Rank proposals using only training groups. All rows must refer to the same episodes.

    Generic example for exchangeable groups. Forecasting requires forward splits instead.
    Reserve the final test data outside this function. Input transforms must be per episode
    or fitted inside each training split.
    """
    if not candidates or groups.ndim != 1 or labels.shape != groups.shape:
        raise ValueError("Expected aligned candidates, training labels and group IDs.")
    if any(batch.feature_names != required_features for batch in candidates.values()):
        raise ValueError("Every candidate must preserve the complete frozen feature manifest.")
    unit_ids = np.unique(groups)
    if len(unit_ids) < 2:
        raise ValueError("At least two training groups are required.")
    losses: dict[str, float] = {}
    for name, batch in sorted(candidates.items()):
        _validate(batch)
        if batch.values.shape[0] != len(labels):
            raise ValueError("All candidates must cover the same training episodes.")
        group_loss: list[float] = []
        for unit in unit_ids:
            train = np.flatnonzero(groups != unit)
            val = np.flatnonzero(groups == unit)
            model = EpisodeClassifier.fit(
                batch.take(train), labels[train], required_features=required_features
            )
            err = model.predict(batch.take(val)) - labels[val]
            group_loss.append(float(np.mean(err**2)))
        losses[name] = float(np.mean(group_loss))
    best = min(losses, key=lambda k: (losses[k], k))
    return RepresentationChoice(
        best,
        losses,
        EpisodeClassifier.fit(candidates[best], labels, required_features=required_features),
        len(unit_ids),
    )
