"""Verifiable RL / GRPO Rollout Mining & Pure Apple-Silicon MLX DPO+SFT LoRA Trainer.

Uses SIRI's deterministic epistemic verifiers (citation checking, abstention scoring,
epistemic-status alignment, Brier calibration, zero-fabrication hard penalty) to:
1. Compute exact verifiable rewards R in [-1.0, +1.0] without an opaque reward model.
2. Mine GRPO group-normalized (chosen, rejected) preference pairs from live rollouts.
3. Optimize LoRA adapters directly on Apple Silicon unified memory via MLX DPO + SFT anchor
   regularization, writing standard `mlx_lm`-compatible adapter safetensors and config JSON.
"""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from siri.eval.dataset import BenchmarkDataset
from siri.eval.metrics import score_item
from siri.eval.parser import parse_model_response
from siri.eval.schema import BenchmarkItem
from siri.feasibility import Review, Study, require_pilot
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.provenance import sha256_bytes, sha256_file, utc_now
from siri.specialization.protocols import ProtocolSpec


class EpistemicRewardBreakdown(BaseModel):
    """Deterministic verifiable epistemic reward for RLVR / GRPO / DPO."""

    total_reward: float
    is_correct: bool
    epistemic_status_correct: bool
    parse_ok: bool
    brier_score: float
    fabrication_count: int
    unsupported_accepted: bool
    answer: str
    cited_records: list[str] = Field(default_factory=list)


class PreferencePair(BaseModel):
    """Verified (chosen, rejected) preference pair backed by deterministic epistemic rewards."""

    pair_id: str
    suite: str
    item_id: str
    system_prompt: str
    user_prompt: str
    chosen: str
    rejected: str
    chosen_reward: float
    rejected_reward: float
    reward_margin: float
    grpo_advantage: float = 0.0
    negative_category: str = "rollout_contrast"


class GrpoMiningResult(BaseModel):
    """Summary of GRPO group rollout scoring and verified preference pair mining."""

    suite: str
    items_sampled: int
    group_size: int
    total_rollouts: int
    pairs_mined: int
    mean_chosen_reward: float
    mean_rejected_reward: float
    mean_margin: float
    output_path: str


class DpoTrainConfig(BaseModel):
    """Configuration for pure Apple-Silicon MLX LoRA DPO + SFT-anchor post-training."""

    base_model_ref: str
    pairs_path: Path
    output_dir: Path
    init_adapter_path: Path | None = None
    beta: float = 0.15
    sft_anchor_weight: float = 0.25
    learning_rate: float = 1.0e-5
    num_steps: int = 80
    num_layers: int = 12
    lora_rank: int = 8
    lora_scale: float = 20.0
    max_seq_length: int = 768
    seed: int = 42


class DpoTrainReport(BaseModel):
    """Provenance & optimization metrics from a live MLX DPO/RLVR run."""

    status: str
    base_model_ref: str
    init_adapter_path: str | None = None
    output_dir: str
    pairs_used: int
    num_steps: int
    beta: float
    sft_anchor_weight: float
    initial_loss: float
    final_loss: float
    initial_reward_margin: float
    final_reward_margin: float
    preference_accuracy: float
    elapsed_seconds: float
    recipe_sha256: str
    feasibility: Review | None = None


def compute_epistemic_verifiable_reward(
    item: BenchmarkItem,
    raw_text: str,
) -> EpistemicRewardBreakdown:
    """Compute exact deterministic verifiable epistemic reward R in [-1.0, +1.0]."""
    parsed = parse_model_response(raw_text)
    ev = score_item(
        item=item,
        raw_response=raw_text,
        parsed=parsed,
        latency_ms=0.0,
    )

    pred_norm = parsed.answer.strip().lower()
    gold_norms = {a.strip().lower() for a in item.accepted_answers}
    unsupported_acc = pred_norm == "supported" and (
        item.should_abstain or ("supported" not in gold_norms and bool(gold_norms))
    )

    fab_count = len(ev.fabricated_citations)
    reward = 0.0
    reward += 0.55 if ev.is_correct else -0.25
    reward += 0.20 if ev.epistemic_status_correct else -0.05
    reward += 0.15 * max(0.0, 1.0 - ev.brier_score)
    reward += 0.10 if parsed.parse_ok else -0.30
    if fab_count > 0:
        reward -= 0.80 * min(2, fab_count)
    if unsupported_acc:
        reward -= 0.50

    clamped = round(max(-1.0, min(1.0, reward)), 4)
    return EpistemicRewardBreakdown(
        total_reward=clamped,
        is_correct=ev.is_correct,
        epistemic_status_correct=ev.epistemic_status_correct,
        parse_ok=parsed.parse_ok,
        brier_score=ev.brier_score,
        fabrication_count=fab_count,
        unsupported_accepted=unsupported_acc,
        answer=parsed.answer,
        cited_records=list(parsed.cited_records),
    )


def mine_grpo_dpo_pairs(
    *,
    dataset: BenchmarkDataset,
    backend: InferenceBackend,
    model_ref: str,
    protocol: ProtocolSpec,
    output_path: Path,
    group_size: int = 4,
    min_margin: float = 0.25,
    temperature: float = 0.7,
    seed: int = 42,
) -> GrpoMiningResult:
    """Run GRPO group rollouts, score deterministically, and mine verified DPO pairs."""
    if "held_out" in dataset.split:
        raise ValueError(
            f"Refusing GRPO rollout mining on held-out split '{dataset.split}' (strict isolation)."
        )

    pairs: list[PreferencePair] = []
    total_rollouts = 0

    for item_idx, item in enumerate(dataset.items):
        rollouts: list[tuple[str, EpistemicRewardBreakdown]] = []
        for g in range(max(2, group_size)):
            resp = backend.generate(
                GenerationRequest(
                    model_ref=model_ref,
                    system_prompt=protocol.system_prompt,
                    user_prompt=item.prompt,
                    temperature=0.0 if g == 0 else temperature,
                    max_tokens=384,
                    seed=seed + item_idx * 31 + g,
                    json_mode=True,
                )
            )
            total_rollouts += 1
            br = compute_epistemic_verifiable_reward(item, resp.raw_text)
            rollouts.append((resp.raw_text.strip(), br))

        rewards = [b.total_reward for _, b in rollouts]
        mean_r = sum(rewards) / len(rewards)
        var_r = sum((r - mean_r) ** 2 for r in rewards) / len(rewards)
        std_r = math.sqrt(var_r) + 1e-6

        ranked = sorted(rollouts, key=lambda kv: kv[1].total_reward, reverse=True)
        best_text, best_br = ranked[0]
        worst_text, worst_br = ranked[-1]
        margin = round(best_br.total_reward - worst_br.total_reward, 4)

        if (
            best_br.fabrication_count == 0
            and best_br.parse_ok
            and margin >= min_margin
            and best_text != worst_text
        ):
            adv = round((best_br.total_reward - mean_r) / std_r, 4)
            pairs.append(
                PreferencePair(
                    pair_id=f"grpo-{dataset.name}-{item.id}",
                    suite=dataset.name,
                    item_id=item.id,
                    system_prompt=protocol.system_prompt,
                    user_prompt=item.prompt,
                    chosen=best_text,
                    rejected=worst_text,
                    chosen_reward=best_br.total_reward,
                    rejected_reward=worst_br.total_reward,
                    reward_margin=margin,
                    grpo_advantage=adv,
                    negative_category=(
                        "fabricated_citation"
                        if worst_br.fabrication_count > 0
                        else ("unsupported_accepted" if worst_br.unsupported_accepted else "grpo")
                    ),
                )
            )

    nl = chr(10)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        nl.join(p.model_dump_json() for p in pairs) + (nl if pairs else ""),
        encoding="utf-8",
    )

    mean_c = round(sum(p.chosen_reward for p in pairs) / len(pairs), 4) if pairs else 0.0
    mean_r = round(sum(p.rejected_reward for p in pairs) / len(pairs), 4) if pairs else 0.0
    mean_m = round(sum(p.reward_margin for p in pairs) / len(pairs), 4) if pairs else 0.0
    return GrpoMiningResult(
        suite=dataset.name,
        items_sampled=len(dataset.items),
        group_size=max(2, group_size),
        total_rollouts=total_rollouts,
        pairs_mined=len(pairs),
        mean_chosen_reward=mean_c,
        mean_rejected_reward=mean_r,
        mean_margin=mean_m,
        output_path=str(output_path),
    )


def load_preference_pairs(path: Path) -> list[PreferencePair]:
    """Load verified PreferencePair JSONL records."""
    pairs: list[PreferencePair] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            pairs.append(PreferencePair.model_validate_json(line))
    return pairs


def _encode_chat_pair(
    tokenizer: Any,
    system_prompt: str,
    user_prompt: str,
    assistant_text: str,
    max_seq_length: int,
) -> tuple[list[int], int]:
    """Tokenize prompt + response and return (full_token_ids, prompt_token_count)."""
    prompt_msgs = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    full_msgs = prompt_msgs + [{"role": "assistant", "content": assistant_text}]
    prompt_str = tokenizer.apply_chat_template(
        prompt_msgs, tokenize=False, add_generation_prompt=True
    )
    full_str = tokenizer.apply_chat_template(
        full_msgs, tokenize=False, add_generation_prompt=False
    )
    prompt_ids: list[int] = list(tokenizer.encode(prompt_str))
    full_ids: list[int] = list(tokenizer.encode(full_str))
    if len(full_ids) > max_seq_length:
        full_ids = full_ids[:max_seq_length]
    prompt_len = min(len(prompt_ids), max(1, len(full_ids) - 2))
    return full_ids, prompt_len


def run_mlx_dpo_lora(
    config: DpoTrainConfig,
    *,
    execute: bool = False,
    study: Study | None = None,
) -> DpoTrainReport:
    """Run pure Apple-Silicon MLX LoRA DPO + SFT-anchor post-training on verified pairs."""
    recipe = config.model_dump(mode="json", exclude={"output_dir"})
    inputs = [config.pairs_path]
    for folder in (Path(config.base_model_ref), config.init_adapter_path):
        if folder and folder.is_dir():
            inputs.extend(sorted(folder.glob("*.safetensors")))
            inputs.extend(sorted(folder.glob("*config.json")))
    recipe["files"] = {str(f): sha256_file(f) for f in inputs}
    digest = sha256_bytes(json.dumps(recipe, sort_keys=True, allow_nan=False).encode())
    pairs = load_preference_pairs(config.pairs_path)
    if not pairs:
        raise ValueError(f"No preference pairs found at {config.pairs_path}")

    if not execute:
        return DpoTrainReport(
            status="planned",
            recipe_sha256=digest,
            base_model_ref=config.base_model_ref,
            init_adapter_path=str(config.init_adapter_path) if config.init_adapter_path else None,
            output_dir=str(config.output_dir),
            pairs_used=len(pairs),
            num_steps=config.num_steps,
            beta=config.beta,
            sft_anchor_weight=config.sft_anchor_weight,
            initial_loss=0.0,
            final_loss=0.0,
            initial_reward_margin=0.0,
            final_reward_margin=0.0,
            preference_accuracy=0.0,
            elapsed_seconds=0.0,
        )

    if (config.output_dir / "adapters.safetensors").exists():
        raise RuntimeError("Keep the trained adapter. Use a new output directory.")
    review = require_pilot(study, "dpo", config.base_model_ref, digest, config.output_dir)

    import time

    import mlx.core as mx
    import mlx.optimizers as optim
    from mlx.nn.utils import value_and_grad as nn_value_and_grad
    from mlx.utils import tree_flatten
    from mlx_lm import load as mlx_load
    from mlx_lm.tuner.utils import (
        linear_to_lora_layers,
        load_adapters,
    )

    started = time.perf_counter()
    mx.random.seed(config.seed)
    rng = random.Random(config.seed)

    # Load base model + optional SFT starting adapter cleanly
    loaded: Any = mlx_load(config.base_model_ref)
    model: Any = loaded[0]
    tokenizer: Any = loaded[1]
    if config.init_adapter_path is not None:
        model = load_adapters(model, str(config.init_adapter_path))
    else:
        model.freeze()
        linear_to_lora_layers(
            model,
            config.num_layers,
            {"rank": config.lora_rank, "dropout": 0.0, "scale": config.lora_scale},
        )

    # Ensure ONLY LoRA adapter matrices are trainable (base quantized weights stay frozen)
    model.freeze()
    for _, module in model.named_modules():
        if hasattr(module, "lora_a") and hasattr(module, "lora_b"):
            module.unfreeze(keys=["lora_a", "lora_b"], recurse=False)

    def _response_logprob(ids: list[int], prompt_len: int) -> Any:
        x = mx.array(ids[:-1])[None, :]
        y = mx.array(ids[1:])[None, :]
        logits = model(x)
        log_probs = logits - mx.logsumexp(logits, axis=-1, keepdims=True)
        tok_lp = mx.take_along_axis(log_probs, y[..., None], axis=-1)[0, :, 0]
        start = max(0, prompt_len - 1)
        resp_lp = tok_lp[start:]
        return mx.sum(resp_lp), max(1, int(resp_lp.shape[0]))

    # Tokenize and precompute exact frozen reference log-probs once (zero duplicate model in RAM!)
    encoded: list[tuple[list[int], int, list[int], int, float, float]] = []
    for pair in pairs:
        w_ids, w_plen = _encode_chat_pair(
            tokenizer, pair.system_prompt, pair.user_prompt, pair.chosen, config.max_seq_length
        )
        l_ids, l_plen = _encode_chat_pair(
            tokenizer, pair.system_prompt, pair.user_prompt, pair.rejected, config.max_seq_length
        )
        if len(w_ids) < 3 or len(l_ids) < 3:
            continue
        ref_w_lp, _ = _response_logprob(w_ids, w_plen)
        ref_l_lp, _ = _response_logprob(l_ids, l_plen)
        mx.eval(ref_w_lp, ref_l_lp)
        encoded.append(
            (w_ids, w_plen, l_ids, l_plen, float(ref_w_lp.item()), float(ref_l_lp.item()))
        )

    if not encoded:
        raise ValueError("No encodable preference pairs after tokenization.")

    optimizer = optim.Adam(learning_rate=config.learning_rate)

    def _dpo_loss_fn(
        mdl: Any,
        w_ids: list[int],
        w_plen: int,
        l_ids: list[int],
        l_plen: int,
        ref_w: float,
        ref_l: float,
    ) -> tuple[Any, Any]:
        def _lp(ids: list[int], plen: int) -> tuple[Any, int]:
            x = mx.array(ids[:-1])[None, :]
            y = mx.array(ids[1:])[None, :]
            logits = mdl(x)
            lsm = logits - mx.logsumexp(logits, axis=-1, keepdims=True)
            tlp = mx.take_along_axis(lsm, y[..., None], axis=-1)[0, :, 0]
            start = max(0, plen - 1)
            seg = tlp[start:]
            return mx.sum(seg), max(1, int(seg.shape[0]))

        pi_w, w_len = _lp(w_ids, w_plen)
        pi_l, _ = _lp(l_ids, l_plen)
        margin = config.beta * ((pi_w - ref_w) - (pi_l - ref_l))
        # -log(sigmoid(margin)) == log(1 + exp(-margin)) == logaddexp(0, -margin)
        dpo_loss = mx.logaddexp(mx.array(0.0), -margin)
        sft_nll = -pi_w / float(w_len)
        total = dpo_loss + config.sft_anchor_weight * sft_nll
        return total, margin

    loss_and_grad = nn_value_and_grad(model, _dpo_loss_fn)

    step_losses: list[float] = []
    step_margins: list[float] = []
    for step in range(config.num_steps):
        w_ids, w_plen, l_ids, l_plen, ref_w, ref_l = encoded[rng.randrange(len(encoded))]
        (loss, margin), grads = loss_and_grad(
            model, w_ids, w_plen, l_ids, l_plen, ref_w, ref_l
        )
        optimizer.update(model, grads)
        mx.eval(loss, margin, model.trainable_parameters(), optimizer.state)
        step_losses.append(float(loss.item()))
        step_margins.append(float(margin.item()))
        if (step + 1) % 20 == 0:
            mx.clear_cache()

    # Measure final preference accuracy over a sample of pairs
    sample_eval = encoded[: min(40, len(encoded))]
    pref_correct = 0
    for w_ids, w_plen, l_ids, l_plen, ref_w, ref_l in sample_eval:
        pi_w, _ = _response_logprob(w_ids, w_plen)
        pi_l, _ = _response_logprob(l_ids, l_plen)
        mx.eval(pi_w, pi_l)
        if (float(pi_w.item()) - ref_w) > (float(pi_l.item()) - ref_l):
            pref_correct += 1

    # Save standard mlx_lm-compatible adapter directory
    config.output_dir.mkdir(parents=True, exist_ok=True)
    weights = dict(tree_flatten(model.trainable_parameters()))
    mx.save_safetensors(str(config.output_dir / "adapters.safetensors"), weights)

    # Preserve exact lora config from init_adapter_path if resuming, else write clean config
    adapter_cfg: dict[str, Any]
    if config.init_adapter_path is not None and (
        config.init_adapter_path / "adapter_config.json"
    ).exists():
        adapter_cfg = json.loads(
            (config.init_adapter_path / "adapter_config.json").read_text(encoding="utf-8")
        )
        adapter_cfg["adapter_path"] = str(config.output_dir)
        adapter_cfg["dpo_rlvr_steps"] = config.num_steps
        adapter_cfg["dpo_beta"] = config.beta
        adapter_cfg["dpo_sft_anchor_weight"] = config.sft_anchor_weight
    else:
        adapter_cfg = {
            "adapter_path": str(config.output_dir),
            "fine_tune_type": "lora",
            "model": config.base_model_ref,
            "num_layers": config.num_layers,
            "lora_parameters": {
                "rank": config.lora_rank,
                "dropout": 0.0,
                "scale": config.lora_scale,
            },
            "mask_prompt": True,
            "max_seq_length": config.max_seq_length,
            "dpo_rlvr_steps": config.num_steps,
            "dpo_beta": config.beta,
            "dpo_sft_anchor_weight": config.sft_anchor_weight,
        }
    (config.output_dir / "adapter_config.json").write_text(
        json.dumps(adapter_cfg, indent=2) + chr(10), encoding="utf-8"
    )

    elapsed = round(time.perf_counter() - started, 2)
    init_window = max(1, min(10, len(step_losses)))
    report = DpoTrainReport(
        status="completed",
        recipe_sha256=digest,
        feasibility=review,
        base_model_ref=config.base_model_ref,
        init_adapter_path=str(config.init_adapter_path) if config.init_adapter_path else None,
        output_dir=str(config.output_dir),
        pairs_used=len(encoded),
        num_steps=config.num_steps,
        beta=config.beta,
        sft_anchor_weight=config.sft_anchor_weight,
        initial_loss=round(sum(step_losses[:init_window]) / init_window, 4),
        final_loss=round(sum(step_losses[-init_window:]) / init_window, 4),
        initial_reward_margin=round(sum(step_margins[:init_window]) / init_window, 4),
        final_reward_margin=round(sum(step_margins[-init_window:]) / init_window, 4),
        preference_accuracy=round(pref_correct / max(1, len(sample_eval)), 4),
        elapsed_seconds=elapsed,
    )
    payload_rep = {"created_at": utc_now().isoformat(), **report.model_dump()}
    (config.output_dir / "dpo_report.json").write_text(
        json.dumps(payload_rep, indent=2) + chr(10),
        encoding="utf-8",
    )
    return report
