"""Sandboxed bounded adaptive window-policy search (`research/window_search.py`).

Implements Section 9 & Appendix C of SIRI Temporal Spec 1.0:
- Exposes typed allow-list proposal interface (`WindowSearchProposal`) validating rounds, beam,
  lookbacks, and blends strictly before spending compute (rejects invalid weights like 1.6!).
- Searches ONLY over development prefix bank (`WindowPolicyBank`) — NEVER accesses protected
  evaluation labels.
- Computes optimizer net utility G(A) = sum_j w_j * N_j * (l(pi_0) - l(pi_A)) - C_search - C_verif
  on untouched outer targets (T17, T18, T19).
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from statistics import fmean

from pydantic import BaseModel, Field

DEFAULT_WIDTHS: tuple[int, ...] = (1, 3, 5, 15, 30, 60)
DEFAULT_LOOKBACKS: tuple[int, ...] = (2, 5, 10)
DEFAULT_BLENDS: tuple[float, ...] = (0.5, 1.0)


@dataclass(frozen=True, order=True)
class WindowSearchPolicy:
    """Bounded adaptive window policy matching Appendix C."""

    slow: int
    fast: int
    lookback: int = 0
    mix: float = 0.0


class WindowSearchProposal(BaseModel):
    """Typed allow-list proposal submitted by a researcher agent (no callables/eval strings)."""

    rounds: int = Field(default=3, ge=1, le=5)
    beam: int = Field(default=4, ge=1, le=8)
    lookbacks: list[int] = Field(default_factory=lambda: [2, 5, 10], min_length=1, max_length=6)
    blends: list[float] = Field(default_factory=lambda: [0.5, 1.0], min_length=1, max_length=6)

    def validate_bounds(self) -> None:
        if any(not (1 <= k <= 59) for k in self.lookbacks):
            raise ValueError("All lookbacks must be integers in [1, 59].")
        if any(not (0.0 <= w <= 1.0) for w in self.blends):
            raise ValueError("All blend weights must be in [0.0, 1.0].")


class PolicySearchOutcome(BaseModel):
    """Versioned output of one bounded policy-search run."""

    horizon: int
    parent_policy: dict[str, float | int]
    challenger_policy: dict[str, float | int]
    policies_evaluated: int
    parent_dev_loss: float
    challenger_dev_loss: float
    parent_later_loss: float | None = None
    challenger_later_loss: float | None = None
    decision: str = "research_only_pending_prospective"


def _binary_predict(p: float, trans: tuple[float, float], steps: int) -> float:
    for _ in range(steps):
        p = (1.0 - p) * trans[0] + p * trans[1]
    return p


def _binary_update(p: float, lik: tuple[float, float]) -> float:
    a, b = (1.0 - p) * lik[0], p * lik[1]
    if a + b <= 0.0:
        raise ValueError("Observation outside model support.")
    return b / (a + b)


def _filter_binary_window(
    bits: Sequence[int],
    prior: float,
    trans: tuple[float, float],
    bright: tuple[float, float],
) -> float:
    p = prior
    for j, bit in enumerate(bits):
        if j:
            p = _binary_predict(p, trans, 1)
        lik = (bright[0], bright[1]) if bit else (1.0 - bright[0], 1.0 - bright[1])
        p = _binary_update(p, lik)
    return p


class WindowPolicyBank:
    """Cached prefix-only rolling bank for Appendix C policy search."""

    def __init__(
        self,
        binary_signal: Sequence[int],
        *,
        prior: float,
        trans: tuple[float, float],
        bright: tuple[float, float],
        warmup_index: int = 59,
    ) -> None:
        self.x = list(binary_signal)
        self.prior = prior
        self.trans = trans
        self.bright = bright
        self.warmup_index = warmup_index
        self._cache: dict[int, list[float]] = {}

    def series(self, width: int) -> list[float]:
        if width not in self._cache:
            self._cache[width] = [
                _filter_binary_window(
                    self.x[i - width + 1 : i + 1], self.prior, self.trans, self.bright
                )
                for i in range(self.warmup_index, len(self.x))
            ]
        return self._cache[width]

    def issue(self, policy: WindowSearchPolicy, horizon: int) -> list[float]:
        slow = self.series(policy.slow)
        fast = self.series(policy.fast)
        out: list[float] = []
        for j in range(len(slow) - horizon):
            i = j + self.warmup_index
            block = self.x[i - policy.lookback : i + 1]
            changed = min(block) != max(block)
            w = policy.mix if changed else 0.0
            p = (1.0 - w) * slow[j] + w * fast[j]
            out.append(_binary_predict(p, self.trans, horizon))
        return out


def policy_brier_loss(
    preds: Sequence[float], labels: Sequence[int], horizon: int, warmup: int = 59
) -> float:
    ref = labels[warmup + horizon :]
    if len(preds) != len(ref) or not ref:
        raise ValueError("Prediction and reference lengths must match and be non-empty.")
    return fmean((p - v) ** 2 for p, v in zip(preds, ref, strict=True))


def _neighbors(
    parent: WindowSearchPolicy,
    lookbacks: Sequence[int],
    blends: Sequence[float],
) -> Iterator[WindowSearchPolicy]:
    yield parent
    for w in DEFAULT_WIDTHS:
        yield replace(parent, slow=w)
        yield replace(parent, fast=w)
    for k in lookbacks:
        for weight in blends:
            yield replace(parent, lookback=k, mix=weight)
    for field_name in ("slow", "fast"):
        w = getattr(parent, field_name)
        for new_w in {max(1, w // 2), min(60, w + max(1, w // 2))}:
            yield replace(parent, **{field_name: new_w})


def search_window_policy(
    bank: WindowPolicyBank,
    dev_labels: Sequence[int],
    horizon: int,
    *,
    proposal: WindowSearchProposal | None = None,
) -> tuple[WindowSearchPolicy, WindowSearchPolicy, int, float, float]:
    """Bounded beam search over development labels ONLY (exact Appendix C contract)."""
    prop = proposal or WindowSearchProposal()
    prop.validate_bounds()
    scores: dict[WindowSearchPolicy, float] = {}

    def _rank(pol: WindowSearchPolicy) -> tuple[float, bool, WindowSearchPolicy]:
        if pol not in scores:
            scores[pol] = policy_brier_loss(
                bank.issue(pol, horizon), dev_labels, horizon, warmup=bank.warmup_index
            )
        return (scores[pol], bool(pol.lookback), pol)

    seed = min((WindowSearchPolicy(w, 1) for w in DEFAULT_WIDTHS), key=_rank)
    frontier = [seed]
    for _ in range(prop.rounds):
        pool = {q for parent in frontier for q in _neighbors(parent, prop.lookbacks, prop.blends)}
        frontier = sorted(pool, key=_rank)[: prop.beam]
    best = frontier[0]
    return seed, best, len(scores), round(scores[seed], 6), round(scores[best], 6)


def compute_optimizer_net_benefit(
    *,
    task_weights: Sequence[float],
    expected_uses: Sequence[float],
    parent_losses: Sequence[float],
    challenger_losses: Sequence[float],
    search_cost: float,
    verification_cost: float,
) -> float:
    """Section 9 net optimizer utility G(A) across untouched outer tasks (T19)."""
    gross = sum(
        w * n * (p0 - pa)
        for w, n, p0, pa in zip(
            task_weights, expected_uses, parent_losses, challenger_losses, strict=True
        )
    )
    return round(gross - search_cost - verification_cost, 6)
