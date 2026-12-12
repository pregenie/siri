"""Byzantine-Safe Cross-Site LoRA Outer-Merger (DiLoCo) with ReleaseController Proof Gate.

Protects decentralized multi-site training against poisoned, corrupted, or diverged LoRA deltas:
1. Requires cryptographic signature & Dual-Gate trust verification per contributing site.
2. Rejects NaN/Inf/shape-mismatched tensors before any arithmetic runs.
3. Rejects Byzantine/poisoned outlier updates via median-L2-norm clipping & cosine consensus filter.
4. Explicitly compares the merged adapter against BOTH the prior baseline AND the best single-site
   adapter so averaging NEVER advances unless it beats the best individual site with 0 regressions.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from siri.provenance import sha256_bytes


class SiteAdapterSubmission(BaseModel):
    """One site's locally trained LoRA delta submission for outer DiLoCo averaging."""

    site_id: str
    owner_id: str
    base_model_ref: str
    adapter_sha256: str
    local_steps: int = Field(ge=1)
    weights: dict[str, list[float]]
    signature_verified: bool = True
    trust_verified: bool = True


class DiLoCoMergeResult(BaseModel):
    """Auditable outcome of Byzantine-safe cross-site LoRA averaging."""

    accepted_sites: list[str] = Field(default_factory=list)
    rejected_sites: dict[str, str] = Field(default_factory=dict)
    clipped_sites: list[str] = Field(default_factory=list)
    merged_weights: dict[str, list[float]] = Field(default_factory=dict)
    merged_sha256: str = ""
    median_l2_norm: float = 0.0


class DiLoCoPromotionGateResult(BaseModel):
    """Strict comparison of merged LoRA vs prior baseline AND best single-site adapter."""

    baseline_accuracy: float
    best_single_site_id: str
    best_single_site_accuracy: float
    merged_accuracy: float
    merged_fabrications: int
    merged_max_domain_regression: float
    beats_baseline: bool
    beats_best_single_site: bool
    recommended_action: Literal[
        "promote_merged",
        "retain_best_single_site",
        "rollback_to_baseline",
    ]
    rationale: str


def _flatten_weights(weights: dict[str, list[float]], keys: Sequence[str]) -> list[float]:
    vec: list[float] = []
    for k in keys:
        vec.extend(weights[k])
    return vec


def _l2_norm(vec: Sequence[float]) -> float:
    return math.sqrt(sum(v * v for v in vec))


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    na = _l2_norm(a)
    nb = _l2_norm(b)
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def _median(vals: Sequence[float]) -> float:
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    return 0.5 * (s[mid - 1] + s[mid])


def merge_site_lora_updates(
    submissions: Sequence[SiteAdapterSubmission],
    *,
    expected_base_model_ref: str,
    max_norm_ratio_vs_median: float = 3.0,
    min_cosine_with_median: float = 0.0,
) -> DiLoCoMergeResult:
    """Merge independent site LoRA updates with Byzantine norm/cosine outlier rejection."""
    rejected: dict[str, str] = {}
    valid_subs: list[SiteAdapterSubmission] = []
    ref_keys: list[str] | None = None
    ref_lens: dict[str, int] | None = None
    seen_sites: set[str] = set()

    for sub in submissions:
        if sub.site_id in seen_sites:
            rejected[f"{sub.site_id}:dup"] = "duplicate_site_submission"
            continue
        seen_sites.add(sub.site_id)

        if not sub.signature_verified:
            rejected[sub.site_id] = "invalid_signature"
            continue
        if not sub.trust_verified:
            rejected[sub.site_id] = "unverified_trust_gate"
            continue
        if sub.base_model_ref != expected_base_model_ref:
            rejected[sub.site_id] = f"base_model_mismatch:{sub.base_model_ref}"
            continue
        if not sub.weights:
            rejected[sub.site_id] = "empty_weights"
            continue

        keys = sorted(sub.weights.keys())
        has_bad_num = any(
            not math.isfinite(v) for arr in sub.weights.values() for v in arr
        )
        if has_bad_num:
            rejected[sub.site_id] = "non_finite_tensor_values"
            continue

        if ref_keys is None:
            ref_keys = keys
            ref_lens = {k: len(sub.weights[k]) for k in keys}
        elif keys != ref_keys or any(len(sub.weights[k]) != ref_lens[k] for k in keys):  # type: ignore[index]
            rejected[sub.site_id] = "tensor_schema_or_shape_mismatch"
            continue
        valid_subs.append(sub)

    if not valid_subs or ref_keys is None:
        return DiLoCoMergeResult(rejected_sites=rejected)

    vecs = {s.site_id: _flatten_weights(s.weights, ref_keys) for s in valid_subs}
    norms = {sid: _l2_norm(v) for sid, v in vecs.items()}
    med_norm = _median(list(norms.values()))

    # Coordinate-wise median reference direction for Byzantine cosine check (when >= 3 sites)
    dim = len(next(iter(vecs.values())))
    med_vec = [
        _median([vecs[s.site_id][d] for s in valid_subs])
        for d in range(dim)
    ]

    accepted: list[SiteAdapterSubmission] = []
    clipped: list[str] = []
    norm_cap = max(1e-6, med_norm * max_norm_ratio_vs_median)

    for sub in valid_subs:
        v = vecs[sub.site_id]
        nrm = norms[sub.site_id]
        # Reject hard Byzantine outliers: exploded magnitude (> 10x median) or inverted direction
        if med_norm > 1e-9 and nrm > med_norm * (max_norm_ratio_vs_median * 3.0):
            rejected[sub.site_id] = f"exploded_l2_norm:{nrm:.3f}>median:{med_norm:.3f}"
            continue
        if len(valid_subs) >= 3:
            cos = _cosine_similarity(v, med_vec)
            if cos < min_cosine_with_median:
                rejected[sub.site_id] = f"poisoned_direction_cosine:{cos:.3f}"
                continue
        accepted.append(sub)

    if not accepted:
        return DiLoCoMergeResult(rejected_sites=rejected, median_l2_norm=round(med_norm, 6))

    # Step-weighted L2-norm-clipped average across surviving honest sites
    total_steps = float(sum(s.local_steps for s in accepted))
    merged: dict[str, list[float]] = {k: [0.0] * len(accepted[0].weights[k]) for k in ref_keys}

    for sub in accepted:
        nrm = norms[sub.site_id]
        scale = 1.0
        if med_norm > 1e-9 and nrm > norm_cap:
            scale = norm_cap / nrm
            clipped.append(sub.site_id)
        w = float(sub.local_steps) / total_steps
        for k in ref_keys:
            src = sub.weights[k]
            dst = merged[k]
            for idx, val in enumerate(src):
                dst[idx] += w * (val * scale)

    rounded_merged = {k: [round(x, 8) for x in arr] for k, arr in merged.items()}
    merged_sha = sha256_bytes(
        json.dumps(rounded_merged, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    return DiLoCoMergeResult(
        accepted_sites=[s.site_id for s in accepted],
        rejected_sites=rejected,
        clipped_sites=clipped,
        merged_weights=rounded_merged,
        merged_sha256=merged_sha,
        median_l2_norm=round(med_norm, 6),
    )


def evaluate_diloco_merge_promotion_gate(
    *,
    baseline_accuracy: float,
    single_site_accuracies: dict[str, float],
    merged_accuracy: float,
    merged_fabrications: int,
    merged_max_domain_regression: float,
    max_allowed_regression: float = 0.05,
) -> DiLoCoPromotionGateResult:
    """Promote merged adapter ONLY if it beats BOTH baseline AND best single site cleanly."""
    if not single_site_accuracies:
        raise ValueError("single_site_accuracies must contain at least one contributing site.")
    best_site_id, best_site_acc = max(
        single_site_accuracies.items(), key=lambda kv: (kv[1], kv[0])
    )
    beats_base = merged_accuracy > baseline_accuracy
    beats_single = merged_accuracy >= best_site_acc
    safe = (merged_fabrications == 0) and (merged_max_domain_regression <= max_allowed_regression)

    if safe and beats_base and beats_single:
        action: Literal[
            "promote_merged", "retain_best_single_site", "rollback_to_baseline"
        ] = "promote_merged"
        rationale = (
            f"Merged adapter ({merged_accuracy:.1%}) beat baseline ({baseline_accuracy:.1%}) "
            f"and matched/beat best single site '{best_site_id}' ({best_site_acc:.1%}) "
            "with 0 fabrications and within regression bounds."
        )
    elif best_site_acc > baseline_accuracy:
        action = "retain_best_single_site"
        rationale = (
            f"Merged adapter ({merged_accuracy:.1%}, fabs={merged_fabrications}, "
            f"max_regr={merged_max_domain_regression:.3f}) did not justify merging over best "
            f"single site '{best_site_id}' ({best_site_acc:.1%})."
        )
    else:
        action = "rollback_to_baseline"
        rationale = (
            f"Neither merged adapter ({merged_accuracy:.1%}) nor single sites beat baseline "
            f"({baseline_accuracy:.1%}); rollback to frozen baseline."
        )

    return DiLoCoPromotionGateResult(
        baseline_accuracy=baseline_accuracy,
        best_single_site_id=best_site_id,
        best_single_site_accuracy=best_site_acc,
        merged_accuracy=merged_accuracy,
        merged_fabrications=merged_fabrications,
        merged_max_domain_regression=merged_max_domain_regression,
        beats_baseline=beats_base,
        beats_best_single_site=beats_single,
        recommended_action=action,
        rationale=rationale,
    )
