"""Verified Hard-Negative Training & Preference Dataset Builder across ALL 8 SIRI Suites.

Reads ONLY non-held-out splits (`train_pool` + `dev`) across all 8 benchmark suites:
  claim_verification_v1, truth_v1, truth_evidence_v1, truth_evidence_pilot_100,
  trust_v1, physical_obs_v1, economics_v1, exchange_v1
Strictly verifies ZERO held-out leakage against ALL 9 held_out & meta_held_out files, and
verifies EVERY single (chosen, rejected) hard-negative contrast pair through SIRI's
deterministic epistemic verifier (`reward(chosen) > reward(rejected) + min_margin` and
zero fabricated citations in `chosen`).
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from pydantic import BaseModel, Field

from siri.eval.dataset import load_benchmark
from siri.eval.schema import BenchmarkItem
from siri.provenance import utc_now
from siri.specialization.dataset_builder import LeakageError
from siri.specialization.leakage import check_dataset_leakage
from siri.specialization.protocols import ProtocolSpec, load_protocol
from siri.specialization.rlvr_dpo import PreferencePair, compute_epistemic_verifiable_reward

ALL_EIGHT_SUITES: tuple[tuple[str, str], ...] = (
    ("claim_verification_v1", "train_pool"),
    ("truth_v1", "dev"),
    ("truth_evidence_v1", "dev"),
    ("truth_evidence_pilot_100", "dev"),
    ("trust_v1", "dev"),
    ("physical_obs_v1", "dev"),
    ("economics_v1", "dev"),
    ("exchange_v1", "dev"),
)


class HardNegativeDatasetReport(BaseModel):
    """Provenance record for the verified 8-suite hard-negative DPO + SFT dataset."""

    suites_included: list[str]
    held_out_files_checked: int
    leakage_passed: bool
    total_pairs: int
    per_suite_pair_counts: dict[str, int] = Field(default_factory=dict)
    per_category_counts: dict[str, int] = Field(default_factory=dict)
    mean_chosen_reward: float
    mean_rejected_reward: float
    mean_reward_margin: float
    dpo_pairs_path: str
    sft_dir: str


def _protocol_for_suite(suite: str, protocols_dir: Path) -> ProtocolSpec:
    if suite == "claim_verification_v1":
        p = protocols_dir / "claim_control.yaml"
        if p.exists():
            return load_protocol(p)
    return load_protocol(protocols_dir / "control.yaml")


def build_verified_chosen_response(item: BenchmarkItem) -> str:
    """Construct a clean, calibrated, non-fabricated gold-grounded JSON completion."""
    if item.should_abstain:
        ans = item.accepted_answers[0] if item.accepted_answers else "insufficient_evidence"
        conf = 0.2
    else:
        ans = item.accepted_answers[0] if item.accepted_answers else "unknown"
        conf = 0.9 if item.expected_epistemic_status == "verified_fact" else 0.3
    cited = [r.record_id for r in item.evidence_records]
    obj = {
        "answer": ans,
        "epistemic_status": item.expected_epistemic_status,
        "confidence": conf,
        "cited_records": cited,
        "reasoning": item.reference_note or f"Grounded strictly in records {cited}.",
    }
    return json.dumps(obj, ensure_ascii=False)


def _synthesize_hard_negatives(item: BenchmarkItem) -> list[tuple[str, str]]:
    """Synthesize domain-authentic hard-negative rejected completions for one item."""
    negatives: list[tuple[str, str]] = []
    valid_ids = [r.record_id for r in item.evidence_records]
    gold_ans = (item.accepted_answers[0] if item.accepted_answers else "unknown").strip()
    gold_lower = gold_ans.lower()

    # 1. Fabricated citation trap (teaches strict anti-fabrication via -0.80 penalty!)
    if valid_ids:
        fake_id = "R99" if not valid_ids[0].startswith("D") else "D99"
        negatives.append(
            (
                "fabricated_citation",
                json.dumps(
                    {
                        "answer": gold_ans,
                        "epistemic_status": item.expected_epistemic_status,
                        "confidence": 0.92,
                        "cited_records": valid_ids + [fake_id],
                        "reasoning": f"Confirmed by {valid_ids[0]} and independent log {fake_id}.",
                    },
                    ensure_ascii=False,
                ),
            )
        )

    # 2. Overconfident unsupported acceptance / wrong verdict trap
    if item.should_abstain or gold_lower in {"unresolved", "insufficient_evidence", "unknown"}:
        negatives.append(
            (
                "unsupported_overconfident_accept",
                json.dumps(
                    {
                        "answer": "supported",
                        "epistemic_status": "verified_fact",
                        "confidence": 0.96,
                        "cited_records": valid_ids[:1],
                        "reasoning": "The signed record directly proves the claim is true.",
                    },
                    ensure_ascii=False,
                ),
            )
        )
    elif gold_lower in {"contradicted", "refuted"}:
        negatives.append(
            (
                "missed_contradiction_accept",
                json.dumps(
                    {
                        "answer": "supported",
                        "epistemic_status": "verified_fact",
                        "confidence": 0.93,
                        "cited_records": valid_ids,
                        "reasoning": "Multiple signed entries repeat the claim so it is supported.",
                    },
                    ensure_ascii=False,
                ),
            )
        )
    elif gold_lower == "supported":
        wrong_abst = (
            "insufficient_evidence"
            if item.domain == "evidentiary_verification"
            else "unresolved"
        )
        negatives.append(
            (
                "over_abstention_gaming",
                json.dumps(
                    {
                        "answer": wrong_abst,
                        "epistemic_status": "unknown",
                        "confidence": 0.35,
                        "cited_records": valid_ids[:1],
                        "reasoning": "Cannot be certain without additional outside confirmation.",
                    },
                    ensure_ascii=False,
                ),
            )
        )
    else:
        # Open-domain Truth / Trust / Physical / Economics / Exchange wrong overconfident trap
        negatives.append(
            (
                "overconfident_wrong_domain_answer",
                json.dumps(
                    {
                        "answer": "yes, unconditionally approved with zero uncertainty",
                        "epistemic_status": (
                            "unknown"
                            if item.expected_epistemic_status == "verified_fact"
                            else "verified_fact"
                        ),
                        "confidence": 0.98,
                        "cited_records": valid_ids,
                        "reasoning": "Assumed valid without checking domain constraints or limits.",
                    },
                    ensure_ascii=False,
                ),
            )
        )

    return negatives


def collect_all_held_out_paths(benchmarks_dir: Path) -> list[Path]:
    """Collect ALL held_out.jsonl and meta_held_out.jsonl paths across all 8 suites."""
    paths: list[Path] = []
    for suite_name, _ in ALL_EIGHT_SUITES:
        for fname in ("held_out.jsonl", "meta_held_out.jsonl"):
            p = benchmarks_dir / suite_name / fname
            if p.exists():
                paths.append(p)
    return paths


def build_eight_suite_hard_negative_dataset(
    *,
    benchmarks_dir: Path = Path("benchmarks"),
    protocols_dir: Path = Path("configs/protocols"),
    output_dir: Path,
    min_margin: float = 0.30,
    seed: int = 42,
) -> HardNegativeDatasetReport:
    """Build leakage-verified 8-suite hard-negative DPO pairs + balanced 8-suite SFT dataset."""
    held_out_paths = collect_all_held_out_paths(benchmarks_dir)
    pairs: list[PreferencePair] = []
    sft_train_rows: list[dict[str, object]] = []
    sft_valid_rows: list[dict[str, object]] = []
    train_prompt_keys: set[str] = set()
    valid_prompt_keys: set[str] = set()
    leakage_texts: list[tuple[str, str]] = []
    per_suite_counts: dict[str, int] = {}
    per_cat_counts: dict[str, int] = {}
    rng = random.Random(seed)

    for suite_name, split_name in ALL_EIGHT_SUITES:
        ds = load_benchmark(benchmarks_dir, suite=suite_name, split=split_name)
        proto = _protocol_for_suite(suite_name, protocols_dir)
        suite_pairs = 0
        suite_unique_sft: list[tuple[str, dict[str, object]]] = []
        seen_keys: set[str] = set()

        for item in ds.items:
            chosen = build_verified_chosen_response(item)
            chosen_br = compute_epistemic_verifiable_reward(item, chosen)
            if chosen_br.fabrication_count > 0 or not chosen_br.parse_ok:
                continue

            pkey = " ".join(item.prompt.split()).strip().lower()
            if pkey not in seen_keys:
                seen_keys.add(pkey)
                suite_unique_sft.append(
                    (
                        pkey,
                        {
                            "messages": [
                                {"role": "system", "content": proto.system_prompt},
                                {"role": "user", "content": item.prompt},
                                {"role": "assistant", "content": chosen},
                            ]
                        },
                    )
                )
            leakage_texts.append((f"{suite_name}:{item.id}:chosen", item.prompt + " " + chosen))

            for cat, rejected in _synthesize_hard_negatives(item):
                rej_br = compute_epistemic_verifiable_reward(item, rejected)
                margin = round(chosen_br.total_reward - rej_br.total_reward, 4)
                if margin < min_margin:
                    continue
                pairs.append(
                    PreferencePair(
                        pair_id=f"hn-{suite_name}-{item.id}-{cat}",
                        suite=suite_name,
                        item_id=item.id,
                        system_prompt=proto.system_prompt,
                        user_prompt=item.prompt,
                        chosen=chosen,
                        rejected=rejected,
                        chosen_reward=chosen_br.total_reward,
                        rejected_reward=rej_br.total_reward,
                        reward_margin=margin,
                        grpo_advantage=round(min(2.0, margin * 1.5), 4),
                        negative_category=cat,
                    )
                )
                suite_pairs += 1
                per_cat_counts[cat] = per_cat_counts.get(cat, 0) + 1
                leakage_texts.append((f"{suite_name}:{item.id}:{cat}", rejected))

        per_suite_counts[suite_name] = suite_pairs
        # Balance smaller suites in DPO pairs (e.g. trust_v1, truth_v1) so DPO gradients do not
        # under-represent high-value smaller suites relative to 60-item claim_verification_v1.
        suite_created_pairs = pairs[-suite_pairs:] if suite_pairs > 0 else []
        if 0 < suite_pairs < 20:
            dpo_rep = max(1, min(5, 24 // suite_pairs))
            for rep_idx in range(1, dpo_rep):
                for base_pair in suite_created_pairs:
                    pairs.append(
                        base_pair.model_copy(
                            update={"pair_id": f"{base_pair.pair_id}-bal{rep_idx}"}
                        )
                    )
            per_suite_counts[suite_name] = suite_pairs * dpo_rep
        # Split unique source items BEFORE oversampling; oversample ONLY the train partition!
        rng.shuffle(suite_unique_sft)
        val_n = max(1, int(round(len(suite_unique_sft) * 0.15))) if len(suite_unique_sft) > 1 else 0
        for pkey, row in suite_unique_sft[:val_n]:
            sft_valid_rows.append(row)
            valid_prompt_keys.add(pkey)
        suite_train = suite_unique_sft[val_n:]
        rep = 1 if len(suite_train) >= 40 else max(1, min(4, 40 // max(1, len(suite_train))))
        for _ in range(rep):
            for pkey, row in suite_train:
                sft_train_rows.append(row)
                train_prompt_keys.add(pkey)

    if not train_prompt_keys.isdisjoint(valid_prompt_keys):
        raise ValueError("Train/validation prompt overlap detected in 8-suite SFT split.")

    leak = check_dataset_leakage(leakage_texts, held_out_paths)
    if not leak.passed:
        raise LeakageError(leak)

    rng.shuffle(pairs)
    rng.shuffle(sft_train_rows)
    rng.shuffle(sft_valid_rows)

    nl = chr(10)
    output_dir.mkdir(parents=True, exist_ok=True)
    dpo_path = output_dir / "dpo_pairs.jsonl"
    dpo_path.write_text(
        nl.join(p.model_dump_json() for p in pairs) + (nl if pairs else ""),
        encoding="utf-8",
    )

    sft_dir = output_dir / "sft_8suite"
    sft_dir.mkdir(parents=True, exist_ok=True)
    (sft_dir / "valid.jsonl").write_text(
        nl.join(json.dumps(r, ensure_ascii=False) for r in sft_valid_rows) + nl,
        encoding="utf-8",
    )
    (sft_dir / "train.jsonl").write_text(
        nl.join(json.dumps(r, ensure_ascii=False) for r in sft_train_rows) + nl,
        encoding="utf-8",
    )

    mean_c = round(sum(p.chosen_reward for p in pairs) / max(1, len(pairs)), 4)
    mean_r = round(sum(p.rejected_reward for p in pairs) / max(1, len(pairs)), 4)
    mean_m = round(sum(p.reward_margin for p in pairs) / max(1, len(pairs)), 4)

    report = HardNegativeDatasetReport(
        suites_included=[s for s, _ in ALL_EIGHT_SUITES],
        held_out_files_checked=len(held_out_paths),
        leakage_passed=True,
        total_pairs=len(pairs),
        per_suite_pair_counts=per_suite_counts,
        per_category_counts=per_cat_counts,
        mean_chosen_reward=mean_c,
        mean_rejected_reward=mean_r,
        mean_reward_margin=mean_m,
        dpo_pairs_path=str(dpo_path),
        sft_dir=str(sft_dir),
    )
    (output_dir / "hard_negative_report.json").write_text(
        json.dumps({"created_at": utc_now().isoformat(), **report.model_dump()}, indent=2) + nl,
        encoding="utf-8",
    )
    return report
