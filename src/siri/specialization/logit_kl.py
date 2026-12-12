"""Level-3 Verifier-Filtered Top-K Soft-Logit D_KL Knowledge Distillation (Pure MLX + Portable).

Unlike hard-label SFT (which discards the teacher's probability geometry), captures the teacher's
top-K token log-probabilities (e.g. K=16) ONLY on completions verified by SIRI's deterministic
epistemic verifier (fabrication_count == 0, high reward), then trains a compact edge LoRA student
with the exact hybrid objective:
    L(theta_S) = (1 - lambda) * L_CE(y*, P_S) + lambda * tau^2 * D_KL(P_T^(tau) || P_S^(tau))
"""

from __future__ import annotations

import json
import math
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from siri.eval.dataset import load_benchmark
from siri.provenance import utc_now
from siri.specialization.dataset_builder import LeakageError
from siri.specialization.hard_negatives import collect_all_held_out_paths
from siri.specialization.leakage import check_dataset_leakage
from siri.specialization.protocols import ProtocolSpec, load_protocol
from siri.specialization.rlvr_dpo import compute_epistemic_verifiable_reward


class SoftLogitExample(BaseModel):
    """Verifier-approved training example carrying top-K teacher log-probs per response token."""

    example_id: str
    suite: str
    teacher_model_ref: str
    system_prompt: str
    user_prompt: str
    assistant_text: str
    teacher_reward: float
    prompt_token_count: int
    full_token_ids: list[int]
    # For each response token position t, top-K teacher vocab token IDs and raw log-probs
    topk_token_ids: list[list[int]]
    topk_logprobs: list[list[float]]


class LogitKlCaptureReport(BaseModel):
    """Provenance for verifier-filtered Top-K teacher soft-logit extraction."""

    teacher_model_ref: str
    top_k: int
    items_queried: int
    accepted_examples: int
    blocked_fabrications: int
    leakage_passed: bool
    output_path: str


class LogitKlTrainConfig(BaseModel):
    """Configuration for pure Apple-Silicon MLX hybrid CE + Top-K Soft-Logit KL distillation."""

    student_model_ref: str
    logits_path: Path
    output_dir: Path
    init_adapter_path: Path | None = None
    kl_weight: float = Field(default=0.5, ge=0.0, le=1.0)
    temperature: float = Field(default=2.0, gt=0.0, le=10.0)
    learning_rate: float = Field(default=1.5e-5, gt=0.0)
    num_steps: int = Field(default=80, ge=1)
    num_layers: int = Field(default=12, ge=1)
    lora_rank: int = Field(default=8, ge=1)
    lora_scale: float = Field(default=20.0, gt=0.0)
    seed: int = 42


class LogitKlTrainReport(BaseModel):
    """Optimization telemetry from hybrid CE + Top-K KL distillation."""

    status: str
    student_model_ref: str
    output_dir: str
    examples_used: int
    num_steps: int
    kl_weight: float
    temperature: float
    initial_total_loss: float
    final_total_loss: float
    initial_kl_loss: float
    final_kl_loss: float
    elapsed_seconds: float


def compute_topk_kl_divergence_pure(
    teacher_logprobs: Sequence[float],
    student_logprobs: Sequence[float],
    *,
    temperature: float = 2.0,
) -> float:
    """Compute exact temperature-scaled top-K KL divergence tau^2 * D_KL(P_T^(tau) || P_S^(tau))."""
    if len(teacher_logprobs) != len(student_logprobs) or not teacher_logprobs:
        raise ValueError("teacher_logprobs and student_logprobs must be non-empty & equal length.")
    tau = max(1e-4, temperature)

    def _log_softmax_scaled(vals: Sequence[float]) -> list[float]:
        scaled = [v / tau for v in vals]
        m = max(scaled)
        lse = m + math.log(sum(math.exp(x - m) for x in scaled))
        return [x - lse for x in scaled]

    log_pt = _log_softmax_scaled(teacher_logprobs)
    log_ps = _log_softmax_scaled(student_logprobs)
    kl = sum(math.exp(lt) * (lt - ls) for lt, ls in zip(log_pt, log_ps, strict=True))
    return round(max(0.0, (tau * tau) * kl), 6)


def _protocol_for_suite(suite: str, protocols_dir: Path) -> ProtocolSpec:
    if suite == "claim_verification_v1":
        p = protocols_dir / "claim_control.yaml"
        if p.exists():
            return load_protocol(p)
    return load_protocol(protocols_dir / "control.yaml")


def capture_verified_teacher_logits_mlx(
    *,
    teacher_model_ref: str,
    output_path: Path,
    teacher_adapter_path: Path | None = None,
    suites: Sequence[tuple[str, str]] = (
        ("claim_verification_v1", "train_pool"),
        ("truth_evidence_pilot_100", "dev"),
    ),
    benchmarks_dir: Path = Path("benchmarks"),
    protocols_dir: Path = Path("configs/protocols"),
    top_k: int = 16,
    min_teacher_reward: float = 0.70,
    max_items_per_suite: int | None = None,
) -> LogitKlCaptureReport:
    """Run local MLX teacher, verify deterministically, and archive exact top-K response logits."""
    import mlx.core as mx
    from mlx_lm import generate as mlx_generate
    from mlx_lm import load as mlx_load

    held_out_paths = collect_all_held_out_paths(benchmarks_dir)
    loaded: Any = mlx_load(
        teacher_model_ref,
        adapter_path=str(teacher_adapter_path) if teacher_adapter_path else None,
    )
    model: Any = loaded[0]
    tokenizer: Any = loaded[1]

    examples: list[SoftLogitExample] = []
    leakage_texts: list[tuple[str, str]] = []
    queried = 0
    blocked_fabs = 0

    for suite_name, split_name in suites:
        if "held_out" in split_name:
            raise ValueError(f"Refusing logit capture on held-out split '{split_name}'.")
        ds = load_benchmark(benchmarks_dir, suite=suite_name, split=split_name)
        proto = _protocol_for_suite(suite_name, protocols_dir)
        items = ds.items[:max_items_per_suite] if max_items_per_suite else ds.items

        for item in items:
            queried += 1
            prompt_msgs = [
                {"role": "system", "content": proto.system_prompt},
                {"role": "user", "content": item.prompt},
            ]
            prompt_str = tokenizer.apply_chat_template(
                prompt_msgs, tokenize=False, add_generation_prompt=True
            )
            raw_out = str(
                mlx_generate(
                    model,
                    tokenizer,
                    prompt=prompt_str,
                    max_tokens=384,
                    verbose=False,
                )
            ).strip()
            br = compute_epistemic_verifiable_reward(item, raw_out)
            if br.fabrication_count > 0:
                blocked_fabs += 1
                continue
            if not br.parse_ok or br.total_reward < min_teacher_reward:
                continue

            full_msgs = prompt_msgs + [{"role": "assistant", "content": raw_out}]
            full_str = tokenizer.apply_chat_template(
                full_msgs, tokenize=False, add_generation_prompt=False
            )
            prompt_ids: list[int] = list(tokenizer.encode(prompt_str))
            full_ids: list[int] = list(tokenizer.encode(full_str))
            if len(full_ids) < len(prompt_ids) + 2:
                continue

            # Forward pass once to extract exact top-K teacher log-probs on response tokens
            x = mx.array(full_ids[:-1])[None, :]
            logits = model(x)[0]
            log_probs = logits - mx.logsumexp(logits, axis=-1, keepdims=True)
            start = max(0, len(prompt_ids) - 1)
            resp_lp = log_probs[start:]
            k_eff = min(top_k, int(resp_lp.shape[-1]))
            top_idx = mx.argpartition(-resp_lp, kth=k_eff - 1, axis=-1)[:, :k_eff]
            top_vals = mx.take_along_axis(resp_lp, top_idx, axis=-1)
            mx.eval(top_idx, top_vals)

            top_idx_rows: Any = top_idx.tolist()
            top_val_rows: Any = top_vals.tolist()
            examples.append(
                SoftLogitExample(
                    example_id=f"kl-{suite_name}-{item.id}",
                    suite=suite_name,
                    teacher_model_ref=teacher_model_ref,
                    system_prompt=proto.system_prompt,
                    user_prompt=item.prompt,
                    assistant_text=raw_out,
                    teacher_reward=br.total_reward,
                    prompt_token_count=len(prompt_ids),
                    full_token_ids=full_ids,
                    topk_token_ids=[[int(v) for v in row] for row in top_idx_rows],
                    topk_logprobs=[[round(float(v), 5) for v in row] for row in top_val_rows],
                )
            )
            leakage_texts.append((f"{suite_name}:{item.id}", item.prompt + " " + raw_out))

    leak = check_dataset_leakage(leakage_texts, held_out_paths)
    if not leak.passed:
        raise LeakageError(leak)

    nl = chr(10)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        nl.join(ex.model_dump_json() for ex in examples) + (nl if examples else ""),
        encoding="utf-8",
    )
    return LogitKlCaptureReport(
        teacher_model_ref=teacher_model_ref,
        top_k=top_k,
        items_queried=queried,
        accepted_examples=len(examples),
        blocked_fabrications=blocked_fabs,
        leakage_passed=True,
        output_path=str(output_path),
    )


def run_mlx_logit_kl_distillation(
    config: LogitKlTrainConfig,
    *,
    execute: bool = False,
) -> LogitKlTrainReport:
    """Train a compact MLX LoRA student with exact hybrid CE + Top-K Soft-Logit D_KL loss."""
    examples: list[SoftLogitExample] = [
        SoftLogitExample.model_validate_json(ln)
        for ln in config.logits_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    if not examples:
        raise ValueError(f"No SoftLogitExample rows found in {config.logits_path}")

    if not execute:
        return LogitKlTrainReport(
            status="planned",
            student_model_ref=config.student_model_ref,
            output_dir=str(config.output_dir),
            examples_used=len(examples),
            num_steps=config.num_steps,
            kl_weight=config.kl_weight,
            temperature=config.temperature,
            initial_total_loss=0.0,
            final_total_loss=0.0,
            initial_kl_loss=0.0,
            final_kl_loss=0.0,
            elapsed_seconds=0.0,
        )

    import time

    import mlx.core as mx
    import mlx.optimizers as optim
    from mlx.nn.utils import value_and_grad as nn_value_and_grad
    from mlx.utils import tree_flatten
    from mlx_lm import load as mlx_load
    from mlx_lm.tuner.utils import linear_to_lora_layers, load_adapters

    started = time.perf_counter()
    mx.random.seed(config.seed)
    rng = random.Random(config.seed)

    loaded: Any = mlx_load(config.student_model_ref)
    model: Any = loaded[0]
    if config.init_adapter_path is not None:
        model = load_adapters(model, str(config.init_adapter_path))
    else:
        model.freeze()
        linear_to_lora_layers(
            model,
            config.num_layers,
            {"rank": config.lora_rank, "dropout": 0.0, "scale": config.lora_scale},
        )

    model.freeze()
    for _, module in model.named_modules():
        if hasattr(module, "lora_a") and hasattr(module, "lora_b"):
            module.unfreeze(keys=["lora_a", "lora_b"], recurse=False)

    optimizer = optim.Adam(learning_rate=config.learning_rate)
    tau = config.temperature
    lam = config.kl_weight

    def _kl_ce_loss(mdl: Any, ex: SoftLogitExample) -> tuple[Any, Any]:
        x = mx.array(ex.full_token_ids[:-1])[None, :]
        y = mx.array(ex.full_token_ids[1:])
        logits = mdl(x)[0]
        start = max(0, ex.prompt_token_count - 1)
        resp_logits = logits[start:]
        resp_y = y[start:]

        # Hard-label cross-entropy on verified target tokens
        log_ps_full = resp_logits - mx.logsumexp(resp_logits, axis=-1, keepdims=True)
        ce_tok = -mx.take_along_axis(log_ps_full, resp_y[:, None], axis=-1)[:, 0]
        ce_loss = mx.mean(ce_tok)

        # Temperature-scaled Top-K Soft-Logit KL divergence: tau^2 * D_KL(P_T^(tau) || P_S^(tau))
        n_pos = min(int(resp_logits.shape[0]), len(ex.topk_token_ids))
        idx_arr = mx.array(ex.topk_token_ids[:n_pos])
        t_lp = mx.array(ex.topk_logprobs[:n_pos], dtype=mx.float32) / tau
        t_log_p = t_lp - mx.logsumexp(t_lp, axis=-1, keepdims=True)
        t_p = mx.exp(t_log_p)

        s_raw = mx.take_along_axis(resp_logits[:n_pos], idx_arr, axis=-1).astype(mx.float32) / tau
        s_log_p = s_raw - mx.logsumexp(s_raw, axis=-1, keepdims=True)
        kl_loss = (tau * tau) * mx.mean(mx.sum(t_p * (t_log_p - s_log_p), axis=-1))

        total = ((1.0 - lam) * ce_loss) + (lam * kl_loss)
        return total, kl_loss

    loss_and_grad = nn_value_and_grad(model, _kl_ce_loss)
    tot_losses: list[float] = []
    kl_losses: list[float] = []

    for step in range(config.num_steps):
        ex = examples[rng.randrange(len(examples))]
        (t_loss, k_loss), grads = loss_and_grad(model, ex)
        optimizer.update(model, grads)
        mx.eval(t_loss, k_loss, model.trainable_parameters(), optimizer.state)
        tot_losses.append(float(t_loss.item()))
        kl_losses.append(float(k_loss.item()))
        if (step + 1) % 20 == 0:
            mx.clear_cache()

    config.output_dir.mkdir(parents=True, exist_ok=True)
    weights = dict(tree_flatten(model.trainable_parameters()))
    mx.save_safetensors(str(config.output_dir / "adapters.safetensors"), weights)
    adapter_cfg: dict[str, Any] = {
        "adapter_path": str(config.output_dir),
        "fine_tune_type": "lora",
        "model": config.student_model_ref,
        "num_layers": config.num_layers,
        "lora_parameters": {
            "rank": config.lora_rank,
            "dropout": 0.0,
            "scale": config.lora_scale,
        },
        "mask_prompt": True,
        "distillation_mode": "hybrid_ce_topk_kl",
        "kl_weight": config.kl_weight,
        "temperature": config.temperature,
    }
    (config.output_dir / "adapter_config.json").write_text(
        json.dumps(adapter_cfg, indent=2) + chr(10), encoding="utf-8"
    )

    elapsed = round(time.perf_counter() - started, 2)
    win = max(1, min(10, len(tot_losses)))
    report = LogitKlTrainReport(
        status="completed",
        student_model_ref=config.student_model_ref,
        output_dir=str(config.output_dir),
        examples_used=len(examples),
        num_steps=config.num_steps,
        kl_weight=config.kl_weight,
        temperature=config.temperature,
        initial_total_loss=round(sum(tot_losses[:win]) / win, 4),
        final_total_loss=round(sum(tot_losses[-win:]) / win, 4),
        initial_kl_loss=round(sum(kl_losses[:win]) / win, 4),
        final_kl_loss=round(sum(kl_losses[-win:]) / win, 4),
        elapsed_seconds=elapsed,
    )
    (config.output_dir / "kl_distill_report.json").write_text(
        json.dumps({"created_at": utc_now().isoformat(), **report.model_dump()}, indent=2)
        + chr(10),
        encoding="utf-8",
    )
    return report
