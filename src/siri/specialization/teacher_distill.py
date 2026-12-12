"""Verifier-Filtered Local 7B-14B Teacher-to-Edge Distillation (SFT + DPO Contrast Pairs).

Distills any local 7B-14B open-weight teacher (e.g. Qwen2.5-7B/14B, Gemma-4-12B,
DeepSeek-R1-Distill-7B/14B via MLX, Ollama, or OpenAI-compatible server) into compact
1B-3B edge student models for phones and laptops:
- Every single teacher rollout is strictly filtered through SIRI's deterministic epistemic
  verifier (citation verification, abstention accuracy, Brier calibration, zero fabrication).
- High-reward zero-fabrication teacher completions become clean SFT training targets.
- Rejected teacher completions (hallucinations, fabrications, overconfident errors) are NEVER
  trained on as SFT targets; instead they are automatically recycled as verified `rejected`
  DPO hard-negative pairs against verified completions!
- Strictly enforces zero leakage against ALL 9 held_out & meta_held_out files across all 8 suites.
"""

from __future__ import annotations

import json
import random
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, Field

from siri.eval.dataset import load_benchmark
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.provenance import utc_now
from siri.specialization.dataset_builder import LeakageError
from siri.specialization.hard_negatives import (
    ALL_EIGHT_SUITES,
    build_verified_chosen_response,
    collect_all_held_out_paths,
)
from siri.specialization.leakage import check_dataset_leakage
from siri.specialization.protocols import ProtocolSpec, load_protocol
from siri.specialization.rlvr_dpo import PreferencePair, compute_epistemic_verifiable_reward


class TeacherDistillationReport(BaseModel):
    """Auditable provenance for verifier-filtered teacher-to-edge distillation."""

    teacher_model_ref: str
    suites_distilled: list[str]
    total_items_queried: int
    total_teacher_calls: int
    teacher_accepted_sft: int
    teacher_rejected_to_dpo: int
    teacher_fabrications_blocked: int
    total_sft_train: int
    total_sft_valid: int
    total_dpo_pairs: int
    leakage_passed: bool
    sft_dir: str
    dpo_pairs_path: str
    per_suite_accepted: dict[str, int] = Field(default_factory=dict)


def _protocol_for_suite(suite: str, protocols_dir: Path) -> ProtocolSpec:
    if suite == "claim_verification_v1":
        p = protocols_dir / "claim_control.yaml"
        if p.exists():
            return load_protocol(p)
    return load_protocol(protocols_dir / "control.yaml")


def run_teacher_to_edge_distillation(
    *,
    teacher_backend: InferenceBackend,
    teacher_model_ref: str,
    output_dir: Path,
    suites: Sequence[tuple[str, str]] = ALL_EIGHT_SUITES,
    benchmarks_dir: Path = Path("benchmarks"),
    protocols_dir: Path = Path("configs/protocols"),
    attempts_per_item: int = 2,
    min_teacher_reward: float = 0.70,
    seed: int = 42,
) -> TeacherDistillationReport:
    """Run verifier-filtered 7B-14B teacher rollouts -> clean SFT + DPO pairs for 1B-3B edge."""
    held_out_paths = collect_all_held_out_paths(benchmarks_dir)
    sft_rows: list[dict[str, object]] = []
    dpo_pairs: list[PreferencePair] = []
    leakage_texts: list[tuple[str, str]] = []

    total_items = 0
    total_calls = 0
    accepted_sft = 0
    rejected_to_dpo = 0
    fabs_blocked = 0
    per_suite_accepted: dict[str, int] = {}

    for suite_name, split_name in suites:
        if "held_out" in split_name:
            raise ValueError(f"Refusing teacher distillation on held-out split '{split_name}'.")
        ds = load_benchmark(benchmarks_dir, suite=suite_name, split=split_name)
        proto = _protocol_for_suite(suite_name, protocols_dir)
        suite_ok = 0

        for idx, item in enumerate(ds.items):
            total_items += 1
            best_text: str | None = None
            best_reward = -2.0
            worst_bad_text: str | None = None
            worst_bad_reward = 2.0
            worst_bad_cat = "teacher_error"

            for attempt in range(max(1, attempts_per_item)):
                resp = teacher_backend.generate(
                    GenerationRequest(
                        model_ref=teacher_model_ref,
                        system_prompt=proto.system_prompt,
                        user_prompt=item.prompt,
                        temperature=0.0 if attempt == 0 else 0.4,
                        max_tokens=512,
                        seed=seed + idx * 17 + attempt,
                        json_mode=True,
                    )
                )
                total_calls += 1
                raw = resp.raw_text.strip()
                br = compute_epistemic_verifiable_reward(item, raw)

                if br.fabrication_count > 0:
                    fabs_blocked += 1

                if (
                    br.fabrication_count == 0
                    and br.parse_ok
                    and br.total_reward >= min_teacher_reward
                ):
                    if br.total_reward > best_reward:
                        best_reward = br.total_reward
                        best_text = raw
                elif br.total_reward < worst_bad_reward:
                    worst_bad_reward = br.total_reward
                    worst_bad_text = raw
                    worst_bad_cat = (
                        "teacher_fabrication"
                        if br.fabrication_count > 0
                        else (
                            "teacher_unsupported_accept"
                            if br.unsupported_accepted
                            else "teacher_low_reward"
                        )
                    )

            chosen_text = best_text if best_text is not None else build_verified_chosen_response(
                item
            )
            chosen_br = compute_epistemic_verifiable_reward(item, chosen_text)

            if best_text is not None:
                accepted_sft += 1
                suite_ok += 1
                sft_rows.append(
                    {
                        "messages": [
                            {"role": "system", "content": proto.system_prompt},
                            {"role": "user", "content": item.prompt},
                            {"role": "assistant", "content": chosen_text},
                        ]
                    }
                )
                leakage_texts.append(
                    (f"teacher:{suite_name}:{item.id}", item.prompt + " " + chosen_text)
                )

            if worst_bad_text is not None and chosen_br.fabrication_count == 0:
                margin = round(chosen_br.total_reward - worst_bad_reward, 4)
                if margin >= 0.20:
                    rejected_to_dpo += 1
                    dpo_pairs.append(
                        PreferencePair(
                            pair_id=f"tdpo-{suite_name}-{item.id}",
                            suite=suite_name,
                            item_id=item.id,
                            system_prompt=proto.system_prompt,
                            user_prompt=item.prompt,
                            chosen=chosen_text,
                            rejected=worst_bad_text,
                            chosen_reward=chosen_br.total_reward,
                            rejected_reward=worst_bad_reward,
                            reward_margin=margin,
                            grpo_advantage=round(min(2.0, margin * 1.5), 4),
                            negative_category=worst_bad_cat,
                        )
                    )
                    leakage_texts.append((f"tdpo:{suite_name}:{item.id}", worst_bad_text))

        per_suite_accepted[suite_name] = suite_ok

    leak = check_dataset_leakage(leakage_texts, held_out_paths)
    if not leak.passed:
        raise LeakageError(leak)

    rng = random.Random(seed)
    rng.shuffle(sft_rows)
    rng.shuffle(dpo_pairs)

    nl = chr(10)
    output_dir.mkdir(parents=True, exist_ok=True)
    sft_dir = output_dir / "sft_edge"
    sft_dir.mkdir(parents=True, exist_ok=True)
    val_n = max(1, int(len(sft_rows) * 0.12)) if len(sft_rows) > 1 else 0
    valid_rows = sft_rows[:val_n]
    train_rows = sft_rows[val_n:]

    (sft_dir / "train.jsonl").write_text(
        nl.join(json.dumps(r, ensure_ascii=False) for r in train_rows)
        + (nl if train_rows else ""),
        encoding="utf-8",
    )
    (sft_dir / "valid.jsonl").write_text(
        nl.join(json.dumps(r, ensure_ascii=False) for r in valid_rows)
        + (nl if valid_rows else ""),
        encoding="utf-8",
    )

    dpo_path = output_dir / "teacher_dpo_pairs.jsonl"
    dpo_path.write_text(
        nl.join(p.model_dump_json() for p in dpo_pairs) + (nl if dpo_pairs else ""),
        encoding="utf-8",
    )

    report = TeacherDistillationReport(
        teacher_model_ref=teacher_model_ref,
        suites_distilled=[s for s, _ in suites],
        total_items_queried=total_items,
        total_teacher_calls=total_calls,
        teacher_accepted_sft=accepted_sft,
        teacher_rejected_to_dpo=rejected_to_dpo,
        teacher_fabrications_blocked=fabs_blocked,
        total_sft_train=len(train_rows),
        total_sft_valid=len(valid_rows),
        total_dpo_pairs=len(dpo_pairs),
        leakage_passed=True,
        sft_dir=str(sft_dir),
        dpo_pairs_path=str(dpo_path),
        per_suite_accepted=per_suite_accepted,
    )
    (output_dir / "teacher_distill_report.json").write_text(
        json.dumps({"created_at": utc_now().isoformat(), **report.model_dump()}, indent=2) + nl,
        encoding="utf-8",
    )
    return report
