"""Mathematical Compression (Level 1 SVD LoRA + Level 2 ASVD) & Time-Aware TCO / Drift Selection.

Implements four exact mathematical foundations for SIRI:
1. Time-decayed compression TCO objective J(M; N_eff(T, gamma)):
     N_eff(T, gamma) = (q / gamma) * (1 - exp(-gamma * T))   (or q * T if gamma == 0)
     J(M) = C_train + N_eff * (C_exec + C_comm + C_delay + P_err * L_err)
   Automatically separates fast-changing world state (keep in live observations, never bake into
   weights) from slow-drift skills (LoRA / distilled students) and time-invariant laws (Level-4
   verified symbolic procedures).
2. Page-Hinkley online temporal drift detector: triggers re-distillation or adapter refresh when
   post-deployment error/Brier shifts beyond statistical bounds.
3. Level-1 Spectral LoRA Adapter Compression (exact thin-QR + thin-SVD on real MLX safetensors):
   Computes exact singular values of delta_W = B @ A per adapted layer, measures intrinsic rank
   for a target spectral energy threshold, and writes a smaller mlx_lm-compatible adapter!
4. Level-2 Activation-Weighted SVD (ASVD): whitens W by domain calibration covariance C_X^{1/2}
   before rank truncation so compression minimizes actual output error on SIRI's workload D.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from siri.provenance import utc_now

CompressionLevel = Literal[
    "live_observation_only",
    "L1_spectral_lora",
    "L2_subspace_svd",
    "L3_logit_kl_student",
    "L4_symbolic_cascade",
]


class TemporalKnowledgeSpec(BaseModel):
    """Execution frequency, horizon, and environmental staleness (drift) rate."""

    capability_name: str
    execution_rate_per_day: float = Field(gt=0.0)
    horizon_days: float = Field(default=365.0, gt=0.0)
    drift_rate_per_day: float = Field(default=0.0, ge=0.0)
    min_functionality: float = Field(default=0.75, ge=0.0, le=1.0)
    min_completeness: float = Field(default=0.80, ge=0.0, le=1.0)


class CompressionCandidateProfile(BaseModel):
    """Cost and quality profile of one candidate representation M."""

    candidate_id: str
    compression_level: CompressionLevel
    training_cost: float = Field(ge=0.0)
    execution_cost_per_call: float = Field(ge=0.0)
    comm_cost_per_call: float = Field(default=0.0, ge=0.0)
    delay_cost_per_call: float = Field(default=0.0, ge=0.0)
    error_rate: float = Field(ge=0.0, le=1.0)
    error_loss: float = Field(ge=0.0)
    functionality_score: float = Field(ge=0.0, le=1.0)
    completeness_score: float = Field(ge=0.0, le=1.0)


class CompressionEvaluationEntry(BaseModel):
    """Evaluated total cost J(M; N_eff) for one candidate."""

    candidate_id: str
    compression_level: CompressionLevel
    feasible: bool
    infeasible_reason: str | None = None
    effective_executions: float
    per_call_total_cost: float
    total_lifecycle_cost: float


class CompressionSelectionResult(BaseModel):
    """Optimal compression decision under time-decayed TCO and hard quality bounds."""

    capability_name: str
    effective_executions: float
    selected_candidate_id: str | None = None
    selected_level: CompressionLevel | None = None
    selected_total_cost: float | None = None
    evaluations: list[CompressionEvaluationEntry] = Field(default_factory=list)
    rationale: str = ""


def compute_effective_executions(spec: TemporalKnowledgeSpec) -> float:
    """Compute exact time-decayed effective execution volume N_eff(T, gamma)."""
    q = spec.execution_rate_per_day
    t = spec.horizon_days
    g = spec.drift_rate_per_day
    if g <= 1e-12:
        return round(q * t, 4)
    return round((q / g) * (1.0 - math.exp(-g * t)), 4)


def select_optimal_compression_representation(
    *,
    spec: TemporalKnowledgeSpec,
    candidates: Sequence[CompressionCandidateProfile],
) -> CompressionSelectionResult:
    """Minimize J(M; N_eff) subject to Functionality(M) >= F_min and Completeness(M) >= Q_min."""
    n_eff = compute_effective_executions(spec)
    entries: list[CompressionEvaluationEntry] = []

    for cand in candidates:
        reason: str | None = None
        if cand.functionality_score < spec.min_functionality:
            reason = f"functionality<{spec.min_functionality}"
        elif cand.completeness_score < spec.min_completeness:
            reason = f"completeness<{spec.min_completeness}"

        per_call = (
            cand.execution_cost_per_call
            + cand.comm_cost_per_call
            + cand.delay_cost_per_call
            + (cand.error_rate * cand.error_loss)
        )
        total_j = cand.training_cost + (n_eff * per_call)
        entries.append(
            CompressionEvaluationEntry(
                candidate_id=cand.candidate_id,
                compression_level=cand.compression_level,
                feasible=(reason is None),
                infeasible_reason=reason,
                effective_executions=n_eff,
                per_call_total_cost=round(per_call, 6),
                total_lifecycle_cost=round(total_j, 4),
            )
        )

    feasible = [e for e in entries if e.feasible]
    if not feasible:
        return CompressionSelectionResult(
            capability_name=spec.capability_name,
            effective_executions=n_eff,
            evaluations=entries,
            rationale="No candidate met minimum functionality & completeness constraints.",
        )

    best = min(feasible, key=lambda e: (e.total_lifecycle_cost, e.candidate_id))
    return CompressionSelectionResult(
        capability_name=spec.capability_name,
        effective_executions=n_eff,
        selected_candidate_id=best.candidate_id,
        selected_level=best.compression_level,
        selected_total_cost=best.total_lifecycle_cost,
        evaluations=entries,
        rationale=(
            f"Selected '{best.candidate_id}' ({best.compression_level}) with "
            f"J={best.total_lifecycle_cost:.2f} over N_eff={n_eff:.1f} effective executions "
            f"(drift={spec.drift_rate_per_day}/day)."
        ),
    )


class DriftDetectionReport(BaseModel):
    """Online Page-Hinkley temporal drift audit over observed post-deployment loss/error stream."""

    observations_checked: int
    drift_detected: bool
    change_point_index: int | None = None
    max_cumulative_statistic: float
    threshold_lambda: float
    recommended_action: Literal["retain_active_model", "reopen_distillation_and_refresh"]


def detect_temporal_drift_page_hinkley(
    loss_stream: Sequence[float],
    *,
    delta: float = 0.01,
    threshold_lambda: float = 0.35,
    min_observations: int = 10,
) -> DriftDetectionReport:
    """Detect upward drift in post-deployment error or Brier loss via Page-Hinkley test."""
    if not loss_stream:
        return DriftDetectionReport(
            observations_checked=0,
            drift_detected=False,
            max_cumulative_statistic=0.0,
            threshold_lambda=threshold_lambda,
            recommended_action="retain_active_model",
        )

    running_mean = 0.0
    cum_sum = 0.0
    min_cum = 0.0
    max_stat = 0.0
    change_idx: int | None = None

    for idx, val in enumerate(loss_stream):
        n = idx + 1
        running_mean += (val - running_mean) / n
        cum_sum += val - running_mean - delta
        if cum_sum < min_cum:
            min_cum = cum_sum
        stat = cum_sum - min_cum
        if stat > max_stat:
            max_stat = stat
        if n >= min_observations and stat > threshold_lambda and change_idx is None:
            change_idx = idx

    drifted = change_idx is not None
    return DriftDetectionReport(
        observations_checked=len(loss_stream),
        drift_detected=drifted,
        change_point_index=change_idx,
        max_cumulative_statistic=round(max_stat, 4),
        threshold_lambda=threshold_lambda,
        recommended_action=(
            "reopen_distillation_and_refresh" if drifted else "retain_active_model"
        ),
    )


class LayerSpectrumReport(BaseModel):
    """Exact singular-value spectrum of one LoRA adapted layer delta_W = A @ B."""

    layer_prefix: str
    original_rank: int
    target_rank: int
    intrinsic_rank_95pct: int
    retained_energy_pct: float
    singular_values: list[float] = Field(default_factory=list)


class LoraSpectralCompressionReport(BaseModel):
    """Complete provenance & compression metrics for Level-1 thin-SVD LoRA compression."""

    source_adapter_dir: str
    output_adapter_dir: str
    layers_compressed: int
    original_rank: int
    target_rank: int
    original_bytes: int
    compressed_bytes: int
    size_reduction_pct: float
    mean_retained_energy_pct: float
    mean_intrinsic_rank_95pct: float
    layer_reports: list[LayerSpectrumReport] = Field(default_factory=list)


def _exact_lora_svd_compress(
    lora_a: np.ndarray[Any, Any],
    lora_b: np.ndarray[Any, Any],
    *,
    target_rank: int,
) -> tuple[np.ndarray[Any, Any], np.ndarray[Any, Any], list[float], float, int]:
    """Exact thin-QR + thin-SVD rank compression of MLX LoRA pair (A: d_in x r, B: r x d_out).

    In MLX LoRALinear, forward computes (x @ lora_a) @ lora_b where:
      lora_a has shape (d_in, r)
      lora_b has shape (r, d_out)
    So the exact linear map is M = lora_a @ lora_b (shape d_in x d_out).
    Using thin QR:
      lora_a = Q_a @ R_a   (Q_a: d_in x r, R_a: r x r)
      lora_b.T = Q_b @ R_b (Q_b: d_out x r, R_b: r x r)
    Therefore M = Q_a @ (R_a @ R_b.T) @ Q_b.T.
    Only an r x r SVD is computed (microseconds!), preserving exact singular values!
    """
    a64 = lora_a.astype(np.float64)
    b64 = lora_b.astype(np.float64)
    q_a, r_a = np.linalg.qr(a64, mode="reduced")
    q_b, r_b = np.linalg.qr(b64.T, mode="reduced")
    core = r_a @ r_b.T
    u, s, vt = np.linalg.svd(core, full_matrices=False)

    orig_r = len(s)
    k = max(1, min(target_rank, orig_r))
    s_sq = s * s
    tot_energy = float(np.sum(s_sq))
    if tot_energy <= 1e-18:
        retained_pct = 100.0
        r95 = 1
    else:
        cum = np.cumsum(s_sq) / tot_energy
        retained_pct = round(float(cum[k - 1]) * 100.0, 3)
        r95 = int(np.searchsorted(cum, 0.95) + 1)
        r95 = min(orig_r, max(1, r95))

    sqrt_s = np.sqrt(s[:k])
    new_a = (q_a @ u[:, :k]) * sqrt_s[None, :]
    new_b = (sqrt_s[:, None]) * (vt[:k, :] @ q_b.T)
    return (
        new_a.astype(lora_a.dtype),
        new_b.astype(lora_b.dtype),
        [round(float(x), 6) for x in s],
        retained_pct,
        r95,
    )


def compress_mlx_lora_adapter_svd(
    *,
    source_adapter_dir: Path,
    output_adapter_dir: Path,
    target_rank: int,
) -> LoraSpectralCompressionReport:
    """Compress a real MLX LoRA adapter via exact thin-SVD rank truncation (mlx_lm compatible)."""
    src_weights_path = source_adapter_dir / "adapters.safetensors"
    src_cfg_path = source_adapter_dir / "adapter_config.json"
    if not src_weights_path.exists() or not src_cfg_path.exists():
        raise FileNotFoundError(
            f"Missing adapters.safetensors or adapter_config.json in {source_adapter_dir}"
        )

    from safetensors.numpy import load_file, save_file

    raw_tensors: dict[str, np.ndarray[Any, Any]] = load_file(str(src_weights_path))
    cfg: dict[str, Any] = json.loads(src_cfg_path.read_text(encoding="utf-8"))

    # Group paired lora_a / lora_b tensors cleanly
    prefixes: list[str] = sorted(
        k[: -len(".lora_a")] for k in raw_tensors if k.endswith(".lora_a")
    )
    out_tensors: dict[str, np.ndarray[Any, Any]] = {}
    layer_reports: list[LayerSpectrumReport] = []
    orig_rank = 0

    for pref in prefixes:
        ka = f"{pref}.lora_a"
        kb = f"{pref}.lora_b"
        a_arr = raw_tensors[ka]
        b_arr = raw_tensors[kb]
        orig_rank = max(orig_rank, int(a_arr.shape[1]))
        new_a, new_b, svals, ret_pct, r95 = _exact_lora_svd_compress(
            a_arr, b_arr, target_rank=target_rank
        )
        out_tensors[ka] = np.ascontiguousarray(new_a)
        out_tensors[kb] = np.ascontiguousarray(new_b)
        layer_reports.append(
            LayerSpectrumReport(
                layer_prefix=pref,
                original_rank=int(a_arr.shape[1]),
                target_rank=int(new_a.shape[1]),
                intrinsic_rank_95pct=r95,
                retained_energy_pct=ret_pct,
                singular_values=svals,
            )
        )

    # Copy any non-LoRA auxiliary tensors verbatim
    for k, v in raw_tensors.items():
        if not (k.endswith(".lora_a") or k.endswith(".lora_b")):
            out_tensors[k] = v

    output_adapter_dir.mkdir(parents=True, exist_ok=True)
    out_weights_path = output_adapter_dir / "adapters.safetensors"
    save_file(out_tensors, str(out_weights_path))

    # Update adapter_config.json so mlx_lm.load reads exact compressed rank cleanly!
    # IMPORTANT: Keep `scale` unchanged because delta_W = scale * (A @ B) already preserves
    # exact singular-value scaling inside new_a @ new_b!
    new_cfg = dict(cfg)
    lora_params = dict(new_cfg.get("lora_parameters") or {})
    lora_params["rank"] = target_rank
    new_cfg["lora_parameters"] = lora_params
    new_cfg["adapter_path"] = str(output_adapter_dir)
    new_cfg["spectral_compression_source"] = str(source_adapter_dir)
    new_cfg["spectral_compression_original_rank"] = orig_rank
    (output_adapter_dir / "adapter_config.json").write_text(
        json.dumps(new_cfg, indent=2) + chr(10), encoding="utf-8"
    )

    orig_bytes = src_weights_path.stat().st_size
    comp_bytes = out_weights_path.stat().st_size
    red_pct = round((1.0 - (comp_bytes / max(1, orig_bytes))) * 100.0, 2)
    mean_ret = round(
        sum(r.retained_energy_pct for r in layer_reports) / max(1, len(layer_reports)), 3
    )
    mean_r95 = round(
        sum(r.intrinsic_rank_95pct for r in layer_reports) / max(1, len(layer_reports)), 2
    )

    report = LoraSpectralCompressionReport(
        source_adapter_dir=str(source_adapter_dir),
        output_adapter_dir=str(output_adapter_dir),
        layers_compressed=len(layer_reports),
        original_rank=orig_rank,
        target_rank=target_rank,
        original_bytes=orig_bytes,
        compressed_bytes=comp_bytes,
        size_reduction_pct=red_pct,
        mean_retained_energy_pct=mean_ret,
        mean_intrinsic_rank_95pct=mean_r95,
        layer_reports=layer_reports,
    )
    (output_adapter_dir / "compression_report.json").write_text(
        json.dumps({"created_at": utc_now().isoformat(), **report.model_dump()}, indent=2)
        + chr(10),
        encoding="utf-8",
    )
    return report


class AsvdComparisonReport(BaseModel):
    """Exact Level-2 comparison: Activation-Weighted SVD vs plain unweighted SVD on workload D."""

    matrix_shape: tuple[int, int]
    target_rank: int
    parameter_reduction_pct: float
    plain_svd_domain_mse: float
    asvd_domain_mse: float
    error_reduction_pct: float


def compress_matrix_asvd(
    weight: np.ndarray[Any, Any],
    calibration_inputs: np.ndarray[Any, Any],
    *,
    target_rank: int,
    damping: float = 1e-6,
) -> tuple[np.ndarray[Any, Any], np.ndarray[Any, Any], AsvdComparisonReport]:
    """Level-2 Activation-Weighted SVD (ASVD) minimizing ||(W - A @ B) X||_F^2 on domain inputs X.

    Parameters
    ----------
    weight: shape (d_out, d_in)
    calibration_inputs: shape (d_in, n_samples) drawn strictly from non-held-out domain D.
    """
    w = weight.astype(np.float64)
    x = calibration_inputs.astype(np.float64)
    d_out, d_in = w.shape
    k = max(1, min(target_rank, min(d_out, d_in)))

    # 1. Plain unweighted SVD baseline: W ~ U_k S_k V_k^T
    u_p, s_p, vt_p = np.linalg.svd(w, full_matrices=False)
    w_plain = (u_p[:, :k] * s_p[:k]) @ vt_p[:k, :]
    y_true = w @ x
    plain_mse = float(np.mean((y_true - (w_plain @ x)) ** 2))

    # 2. Activation-weighted SVD via covariance square-root Cholesky/eigendecomp:
    #    C_X = (X @ X^T) / N + damping * I = L @ L^T -> minimize ||(W - W_hat) L||_F^2
    n_samp = max(1, x.shape[1])
    cov = (x @ x.T) / float(n_samp) + damping * np.eye(d_in, dtype=np.float64)
    eigvals, eigvecs = np.linalg.eigh(cov)
    eigvals = np.maximum(eigvals, damping)
    sqrt_cov = (eigvecs * np.sqrt(eigvals)[None, :]) @ eigvecs.T
    inv_sqrt_cov = (eigvecs * (1.0 / np.sqrt(eigvals))[None, :]) @ eigvecs.T

    w_weighted = w @ sqrt_cov
    u_a, s_a, vt_a = np.linalg.svd(w_weighted, full_matrices=False)
    sqrt_s = np.sqrt(s_a[:k])
    factor_a = u_a[:, :k] * sqrt_s[None, :]  # (d_out, k)
    factor_b = (sqrt_s[:, None] * vt_a[:k, :]) @ inv_sqrt_cov  # (k, d_in)

    w_asvd = factor_a @ factor_b
    asvd_mse = float(np.mean((y_true - (w_asvd @ x)) ** 2))

    orig_params = d_out * d_in
    new_params = k * (d_out + d_in)
    param_red = round((1.0 - (new_params / max(1, orig_params))) * 100.0, 2)
    err_red = (
        round((1.0 - (asvd_mse / plain_mse)) * 100.0, 2) if plain_mse > 1e-18 else 0.0
    )

    rep = AsvdComparisonReport(
        matrix_shape=(d_out, d_in),
        target_rank=k,
        parameter_reduction_pct=param_red,
        plain_svd_domain_mse=round(plain_mse, 8),
        asvd_domain_mse=round(asvd_mse, 8),
        error_reduction_pct=err_red,
    )
    return factor_a, factor_b, rep
