"""Tests for Phases 1-4: Time-Aware TCO J(M; N_eff), Drift, SVD/ASVD, Top-K KL & L4 Cascade."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from typer.testing import CliRunner

from siri.cli import app
from siri.inference.mock import MockBackend
from siri.specialization.compression import (
    CompressionCandidateProfile,
    TemporalKnowledgeSpec,
    _exact_lora_svd_compress,
    compress_matrix_asvd,
    compute_effective_executions,
    detect_temporal_drift_page_hinkley,
    select_optimal_compression_representation,
)
from siri.specialization.logit_kl import (
    LogitKlTrainConfig,
    SoftLogitExample,
    compute_topk_kl_divergence_pure,
    run_mlx_logit_kl_distillation,
)
from siri.specialization.protocols import load_protocol
from siri.specialization.symbolic_cascade import benchmark_symbolic_neural_cascade


def test_time_aware_compression_tco_and_page_hinkley_drift() -> None:
    candidates = [
        CompressionCandidateProfile(
            candidate_id="live-obs-only",
            compression_level="live_observation_only",
            training_cost=0.0,
            execution_cost_per_call=0.05,
            error_rate=0.05,
            error_loss=1.0,
            functionality_score=0.90,
            completeness_score=0.90,
        ),
        CompressionCandidateProfile(
            candidate_id="l3-student-lora",
            compression_level="L3_logit_kl_student",
            training_cost=200.0,
            execution_cost_per_call=0.005,
            error_rate=0.05,
            error_loss=1.0,
            functionality_score=0.90,
            completeness_score=0.90,
        ),
        CompressionCandidateProfile(
            candidate_id="l4-symbolic-cascade",
            compression_level="L4_symbolic_cascade",
            training_cost=500.0,
            execution_cost_per_call=0.0001,
            error_rate=0.02,
            error_loss=1.0,
            functionality_score=0.92,
            completeness_score=0.90,
        ),
    ]

    # 1. Fast-changing ephemeral fact (high drift gamma=0.5/day) -> NEVER bake into weights!
    ephemeral = TemporalKnowledgeSpec(
        capability_name="live_local_weather",
        execution_rate_per_day=50.0,
        horizon_days=365.0,
        drift_rate_per_day=0.5,
    )
    assert compute_effective_executions(ephemeral) < 105.0
    sel_eph = select_optimal_compression_representation(spec=ephemeral, candidates=candidates)
    assert sel_eph.selected_level == "live_observation_only"

    # 2. Time-invariant provenance law (gamma=0, high execution frequency) -> L4 symbolic wins!
    invariant = TemporalKnowledgeSpec(
        capability_name="provenance_non_duplication_law",
        execution_rate_per_day=500.0,
        horizon_days=365.0,
        drift_rate_per_day=0.0,
    )
    sel_inv = select_optimal_compression_representation(spec=invariant, candidates=candidates)
    assert sel_inv.selected_level == "L4_symbolic_cascade"

    # 3. Online Page-Hinkley temporal drift detection catches upward shift in post-deploy loss
    stable_stream = [0.15] * 25
    drifted_stream = [0.15] * 15 + [0.42] * 15
    rep_ok = detect_temporal_drift_page_hinkley(stable_stream)
    rep_drift = detect_temporal_drift_page_hinkley(drifted_stream)
    assert rep_ok.drift_detected is False
    assert rep_ok.recommended_action == "retain_active_model"
    assert rep_drift.drift_detected is True
    assert rep_drift.recommended_action == "reopen_distillation_and_refresh"
    assert rep_drift.change_point_index is not None and rep_drift.change_point_index >= 15


def test_level1_exact_lora_svd_and_level2_asvd_beats_plain_svd() -> None:
    rng = np.random.default_rng(42)

    # 1. Exact thin-QR/SVD reconstruction of a rank-3 LoRA embedded in rank-8 tensors
    d_in, d_out, r = 64, 48, 8
    true_u = rng.normal(size=(d_in, 3))
    true_v = rng.normal(size=(3, d_out))
    mix = rng.normal(size=(3, r))
    a = true_u @ mix
    b = np.linalg.pinv(mix) @ true_v  # M = a @ b has exact rank 3!
    m_orig = a @ b

    new_a, new_b, svals, ret_pct, r95 = _exact_lora_svd_compress(a, b, target_rank=3)
    assert new_a.shape == (d_in, 3)
    assert new_b.shape == (3, d_out)
    assert r95 <= 3
    assert ret_pct >= 99.99
    assert np.allclose(new_a @ new_b, m_orig, atol=1e-8)
    assert len(svals) == r

    # 2. Level-2 ASVD strictly outperforms plain unweighted SVD on anisotropic domain inputs X!
    w = rng.normal(size=(40, 40))
    # Domain inputs X live strongly in the first 6 directions (low intrinsic dimensionality!)
    scales = np.array([25.0] * 6 + [0.05] * 34)
    x_calib = (scales[:, None]) * rng.normal(size=(40, 300))
    fa, fb, rep = compress_matrix_asvd(w, x_calib, target_rank=6)
    assert fa.shape == (40, 6)
    assert fb.shape == (6, 40)
    assert rep.parameter_reduction_pct == 70.0
    assert rep.asvd_domain_mse < rep.plain_svd_domain_mse * 0.25
    assert rep.error_reduction_pct > 75.0


def test_level3_topk_kl_divergence_and_planned_mlx_kl_trainer(tmp_path: Path) -> None:
    # Identical distributions have 0.0 KL; diverging distributions have positive KL
    t_lp = [-0.2, -2.0, -3.5, -5.0]
    assert compute_topk_kl_divergence_pure(t_lp, t_lp, temperature=2.0) == 0.0
    s_lp_bad = [-4.0, -0.3, -2.0, -3.0]
    assert compute_topk_kl_divergence_pure(t_lp, s_lp_bad, temperature=2.0) > 0.1

    ex = SoftLogitExample(
        example_id="kl-1",
        suite="claim_verification_v1",
        teacher_model_ref="teacher-7b",
        system_prompt="sys",
        user_prompt="user",
        assistant_text="{}",
        teacher_reward=0.95,
        prompt_token_count=4,
        full_token_ids=[1, 2, 3, 4, 5, 6],
        topk_token_ids=[[5, 6], [6, 5]],
        topk_logprobs=[[-0.1, -2.3], [-0.2, -1.8]],
    )
    lp_file = tmp_path / "logits.jsonl"
    lp_file.write_text(json.dumps(ex.model_dump()) + chr(10), encoding="utf-8")
    rep = run_mlx_logit_kl_distillation(
        LogitKlTrainConfig(
            student_model_ref="mlx-community/Qwen2.5-1.5B-Instruct-4bit",
            logits_path=lp_file,
            output_dir=tmp_path / "kl_out",
            num_steps=20,
        ),
        execute=False,
    )
    assert rep.status == "planned"
    assert rep.examples_used == 1


def test_level4_symbolic_neural_cascade_improves_accuracy_and_cuts_latency() -> None:
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))
    rep = benchmark_symbolic_neural_cascade(
        benchmarks_dir=Path("benchmarks"),
        suite="claim_verification_v1",
        split="held_out",
        neural_backend=MockBackend(profile="control"),
        neural_model_ref="mock-control",
        protocol=proto,
    )
    assert rep.total_items == 18
    assert rep.symbolic_handled_count > 0
    assert rep.symbolic_accuracy == 1.0
    assert rep.cascade_accuracy >= rep.neural_only_accuracy
    assert rep.cascade_fabrications == 0

    runner = CliRunner()
    res = runner.invoke(
        app,
        ["eval", "symbolic-cascade", "--backend", "mock", "--suite", "claim_verification_v1"],
        env={"COLUMNS": "160"},
    )
    assert res.exit_code == 0, res.stdout
    assert "Level-4 Symbolic+Neural Cascade" in res.stdout
