"""Discrete-state Markov filtering, rolling vs incremental window policies & transition learning.

Implements Section 4 & Section 8 (`observations/state.py`) of SIRI Temporal Spec 1.0:
- Separates physical state (`no_delivery`, `starting`, `steady_delivery`, `reduced_delivery` or
  `idle`/`flowing`) from instrument health (`usable`, `drifting`, `clipped`, `missing`).
- Fits Dirichlet/Laplace smoothed transition matrices with prohibited-edge masking.
- Supports BOTH rolling-window recomputation (Appendix A: rebuild from declared prior each window)
  AND incremental filtering with strict `observation_id` deduplication + multi-step gap
  propagation P^m so overlapping windows NEVER double-count evidence (T06).
- Computes log-space updates, Shannon entropy, and dwell-time estimates.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

from siri.pool.evidence import as_utc
from siri.provenance import utc_now

InstrumentHealth = Literal["usable", "drifting", "clipped", "missing"]
SnapshotKind = Literal["filtered", "predicted", "smoothed"]


class MarkovTransitionModel(BaseModel):
    """Validated discrete-state Markov transition model with provenance."""

    model_version: str = "markov-v1"
    state_names: list[str]
    prior: list[float]
    transition_matrix: list[list[float]]
    support_counts: list[list[int]] = Field(default_factory=list)

    def validate_stochastic(self) -> None:
        k = len(self.state_names)
        if len(self.prior) != k or len(self.transition_matrix) != k:
            raise ValueError(
                "Dimension mismatch between state_names, prior, and transition_matrix."
            )
        if abs(sum(self.prior) - 1.0) > 1e-6 or any(p < 0.0 for p in self.prior):
            raise ValueError("prior must be a valid probability simplex.")
        for row in self.transition_matrix:
            if len(row) != k or any(v < 0.0 for v in row) or abs(sum(row) - 1.0) > 1e-6:
                raise ValueError("Each row of transition_matrix must be nonnegative and sum to 1.")


class StateSnapshot(BaseModel):
    """Immutable point-in-time state belief vector with entropy, health, and policy digest."""

    schema_version: int = 1
    snapshot_id: str
    kind: SnapshotKind = "filtered"
    estimator_version: str
    window_decision_id: str = "default"
    manifest_id: str = "default"
    as_of: datetime = Field(default_factory=utc_now)
    state_names: list[str]
    belief: list[float]
    most_likely_state: str
    entropy_nats: float
    dwell_steps: int = 0
    instrument_health: InstrumentHealth = "usable"
    accumulated_value: float = 0.0
    accumulated_unit: str = "L"
    ingested_packet_ids: list[str] = Field(default_factory=list)


def fit_markov_transitions(
    *,
    state_names: Sequence[str],
    sequences: Sequence[Sequence[int]],
    allowed_edges: Sequence[Sequence[bool]] | None = None,
    alpha: float = 1.0,
    model_version: str = "markov-v1",
) -> MarkovTransitionModel:
    """Fit P_ij = (C_ij + alpha) / sum_{r in A_i} (C_ir + alpha) on training-only sequences."""
    k = len(state_names)
    counts = [[0 for _ in range(k)] for _ in range(k)]
    state_counts = [0 for _ in range(k)]

    for seq in sequences:
        for s in seq:
            state_counts[s] += 1
        for a, b in zip(seq[:-1], seq[1:], strict=False):
            counts[a][b] += 1

    tot_s = sum(state_counts)
    prior = [(state_counts[i] / tot_s) if tot_s > 0 else (1.0 / k) for i in range(k)]

    mat: list[list[float]] = []
    for i in range(k):
        row_allowed = (
            list(allowed_edges[i]) if allowed_edges is not None else [True for _ in range(k)]
        )
        num = [(counts[i][j] + alpha) if row_allowed[j] else 0.0 for j in range(k)]
        denom = sum(num)
        if denom <= 0.0:
            raise ValueError(f"State row {i} has zero permissible successors.")
        mat.append([v / denom for v in num])

    mdl = MarkovTransitionModel(
        model_version=model_version,
        state_names=list(state_names),
        prior=prior,
        transition_matrix=mat,
        support_counts=counts,
    )
    mdl.validate_stochastic()
    return mdl


def shannon_entropy(belief: Sequence[float]) -> float:
    return round(-sum(p * math.log(p) for p in belief if p > 0.0), 8)


def predict_belief(
    belief: Sequence[float],
    transition_matrix: Sequence[Sequence[float]],
    steps: int = 1,
) -> list[float]:
    """Propagate belief row vector through P^steps exactly once."""
    if steps < 0:
        raise ValueError("steps must be >= 0.")
    b = np.asarray(belief, dtype=np.float64)
    if steps == 0:
        return [float(x) for x in b]
    p_mat = np.asarray(transition_matrix, dtype=np.float64)
    p_pow = np.linalg.matrix_power(p_mat, steps)
    out = b @ p_pow
    s = float(np.sum(out))
    if s <= 0.0:
        raise ValueError("Degenerate belief propagation.")
    return [float(x / s) for x in out]


def bayes_update_logspace(
    predicted_belief: Sequence[float],
    likelihoods: Sequence[float],
) -> list[float]:
    """Compute b_k(j) = L_k(j) * b_tilde(j) / Z in log space to prevent underflow."""
    if len(predicted_belief) != len(likelihoods):
        raise ValueError("Belief and likelihood vector lengths must match.")
    log_terms: list[float] = []
    for b_i, l_i in zip(predicted_belief, likelihoods, strict=True):
        if b_i < 0.0 or l_i < 0.0:
            raise ValueError("Probabilities and likelihoods must be non-negative.")
        if b_i == 0.0 or l_i == 0.0:
            log_terms.append(-math.inf)
        else:
            log_terms.append(math.log(b_i) + math.log(l_i))
    m = max(log_terms)
    if not math.isfinite(m):
        raise ValueError("Observation outside model support (zero normalizer).")
    weights = [math.exp(lt - m) if math.isfinite(lt) else 0.0 for lt in log_terms]
    z = sum(weights)
    if z <= 0.0:
        raise ValueError("Observation outside model support (zero normalizer).")
    return [w / z for w in weights]


def filter_rolling_window(
    *,
    model: MarkovTransitionModel,
    window_likelihoods: Sequence[Sequence[float]],
    snapshot_id: str,
    as_of: datetime | None = None,
    manifest_id: str = "rolling",
    window_decision_id: str = "rolling",
    instrument_health: InstrumentHealth = "usable",
) -> StateSnapshot:
    """Rolling recomputation policy (Appendix A): restart from model.prior at window left edge."""
    model.validate_stochastic()
    b = list(model.prior)
    for idx, lik in enumerate(window_likelihoods):
        if idx > 0:
            b = predict_belief(b, model.transition_matrix, steps=1)
        b = bayes_update_logspace(b, lik)

    best_idx = max(range(len(b)), key=lambda i: b[i])
    return StateSnapshot(
        snapshot_id=snapshot_id,
        kind="filtered",
        estimator_version=model.model_version,
        window_decision_id=window_decision_id,
        manifest_id=manifest_id,
        as_of=as_utc(as_of) if as_of else utc_now(),
        state_names=list(model.state_names),
        belief=[round(x, 12) for x in b],
        most_likely_state=model.state_names[best_idx],
        entropy_nats=shannon_entropy(b),
        dwell_steps=len(window_likelihoods),
        instrument_health=instrument_health,
    )


class IncrementalMarkovFilter:
    """Incremental stateful filter preventing overlapping-window double counting (T06)."""

    def __init__(self, model: MarkovTransitionModel) -> None:
        model.validate_stochastic()
        self.model = model
        self.belief: list[float] = list(model.prior)
        self.ingested_packet_ids: set[str] = set()
        self.last_step_index: int | None = None
        self.current_state_idx: int = max(range(len(self.belief)), key=lambda i: self.belief[i])
        self.dwell_steps: int = 0

    def ingest_step(
        self,
        *,
        packet_id: str,
        step_index: int,
        likelihoods: Sequence[float] | None,
        snapshot_id: str,
        as_of: datetime | None = None,
        instrument_health: InstrumentHealth = "usable",
    ) -> StateSnapshot:
        """Process one new observation packet exactly once; advance P^delta for elapsed steps."""
        if packet_id in self.ingested_packet_ids:
            # Duplicate packet / overlapping window -> idempotent NO-OP (never double-count!)
            return self.snapshot(
                snapshot_id=snapshot_id, as_of=as_of, instrument_health=instrument_health
            )

        if self.last_step_index is not None:
            delta = step_index - self.last_step_index
            if delta < 0:
                raise ValueError(
                    f"Out-of-order incremental step_index {step_index} < {self.last_step_index}."
                )
            if delta > 0:
                self.belief = predict_belief(self.belief, self.model.transition_matrix, steps=delta)

        if likelihoods is not None and instrument_health == "usable":
            self.belief = bayes_update_logspace(self.belief, likelihoods)

        self.ingested_packet_ids.add(packet_id)
        self.last_step_index = step_index
        new_best = max(range(len(self.belief)), key=lambda i: self.belief[i])
        if new_best == self.current_state_idx:
            self.dwell_steps += 1
        else:
            self.current_state_idx = new_best
            self.dwell_steps = 1

        return self.snapshot(
            snapshot_id=snapshot_id,
            as_of=as_of,
            instrument_health=instrument_health,
        )

    def snapshot(
        self,
        *,
        snapshot_id: str,
        as_of: datetime | None = None,
        instrument_health: InstrumentHealth = "usable",
    ) -> StateSnapshot:
        best_idx = max(range(len(self.belief)), key=lambda i: self.belief[i])
        return StateSnapshot(
            snapshot_id=snapshot_id,
            kind="filtered",
            estimator_version=self.model.model_version,
            as_of=as_utc(as_of) if as_of else utc_now(),
            state_names=list(self.model.state_names),
            belief=[round(x, 12) for x in self.belief],
            most_likely_state=self.model.state_names[best_idx],
            entropy_nats=shannon_entropy(self.belief),
            dwell_steps=self.dwell_steps,
            instrument_health=instrument_health,
            ingested_packet_ids=sorted(self.ingested_packet_ids),
        )
