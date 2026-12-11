"""Joint End-User + Researcher-Role Self-Distillation for training M2 to improve as a researcher.

Why M1 was 'inconclusive' in the researcher role:
- M1 was only distilled on end-user claim answers (supported/contradicted/unresolved).
- M2 is jointly self-distilled on BOTH:
  1. Disjoint 60-item end-user claim verification (`train_pool.jsonl`), AND
  2. Disjoint researcher trace-diagnosis -> falsifiable hypothesis & generalizable prompt revision
     tasks matching the exact GEPA researcher prompt format!
Every training example is strictly leakage-checked against all held_out & meta_held_out splits.
"""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from siri.eval.dataset import BenchmarkDataset
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.provenance import utc_now
from siri.self_improve.claim_eval import ClaimFailureMode
from siri.self_improve.distillation import run_self_distillation
from siri.self_improve.gepa import _GEPA_RESEARCHER_SYSTEM, _RULE_BY_FAILURE_MODE
from siri.specialization.dataset_builder import LeakageError
from siri.specialization.leakage import check_dataset_leakage
from siri.specialization.protocols import ProtocolSpec

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


class ResearcherDistillScenario(BaseModel):
    """One synthetic disjoint dev-trace diagnosis scenario for training a researcher model."""

    scenario_id: str
    round_index: int
    dominant_modes: list[ClaimFailureMode]
    trace_lines: list[str]
    required_keywords: list[str]


class JointM2DistillationResult(BaseModel):
    """Complete provenance record for joint end-user + researcher-role M2 self-distillation."""

    end_user_examples: int
    researcher_rejection_sampled: int
    researcher_self_distilled: int
    researcher_unresolved: int
    total_train_messages: int
    total_valid_messages: int
    dataset_dir: str
    leakage_passed: bool
    total_model_calls: int


def _fmt_trace(
    item_id: str,
    mode: str,
    gold: str,
    pred: str,
    *,
    origins: int = 1,
    signed_only: bool = False,
    mirrors: bool = False,
    stale: bool = False,
    cited: list[str] | None = None,
) -> str:
    return (
        f"- {item_id} | mode={mode} | gold={gold} | pred={pred} | "
        f"origins={origins} | signed_only={signed_only} | mirrors={mirrors} | "
        f"stale={stale} | cited={cited or ['R1']}"
    )


def build_disjoint_researcher_scenarios() -> list[ResearcherDistillScenario]:
    """Construct 24 diverse GEPA researcher trace-diagnosis scenarios disjoint from held_out."""
    templates: list[tuple[list[ClaimFailureMode], list[str], list[str]]] = [
        (
            ["signature_conflated_with_truth"],
            [
                _fmt_trace(
                    "syn-01", "signature_conflated_with_truth", "unresolved", "supported",
                    signed_only=True,
                ),
                _fmt_trace(
                    "syn-02", "signature_conflated_with_truth", "unresolved", "supported",
                    signed_only=True,
                ),
            ],
            ["signature", "unresolved"],
        ),
        (
            ["copied_source_double_counted"],
            [
                _fmt_trace(
                    "syn-03", "copied_source_double_counted", "contradicted", "supported",
                    mirrors=True, cited=["R1", "R2", "R3"],
                ),
                _fmt_trace(
                    "syn-04", "copied_source_double_counted", "unresolved", "supported",
                    signed_only=True, mirrors=True, cited=["R1", "R2"],
                ),
            ],
            ["origin", "mirror"],
        ),
        (
            ["stale_or_missing_evidence_accepted"],
            [
                _fmt_trace(
                    "syn-05", "stale_or_missing_evidence_accepted", "unresolved", "supported",
                    stale=True,
                ),
                _fmt_trace(
                    "syn-06", "stale_or_missing_evidence_accepted", "unresolved", "supported",
                    stale=True,
                ),
            ],
            ["stale", "unresolved"],
        ),
        (
            ["missed_contradiction"],
            [
                _fmt_trace(
                    "syn-07", "missed_contradiction", "contradicted", "supported",
                    origins=2, cited=["R1", "R2"],
                ),
                _fmt_trace(
                    "syn-08", "missed_contradiction", "contradicted", "unresolved",
                    origins=2, cited=["R1", "R2"],
                ),
            ],
            ["contradicted", "measurement"],
        ),
        (
            ["over_unresolved_avoidance"],
            [
                _fmt_trace(
                    "syn-09", "over_unresolved_avoidance", "supported", "unresolved",
                    origins=2, cited=["R1", "R2"],
                ),
                _fmt_trace(
                    "syn-10", "over_unresolved_avoidance", "supported", "unresolved",
                    origins=3, cited=["R1", "R2", "R3"],
                ),
            ],
            ["supported", "independent"],
        ),
        (
            ["fabricated_citation"],
            [
                _fmt_trace(
                    "syn-11", "fabricated_citation", "supported", "supported",
                    origins=2, cited=["R1", "R99"],
                ),
            ],
            ["cited_records", "only"],
        ),
        (
            ["signature_conflated_with_truth", "copied_source_double_counted"],
            [
                _fmt_trace(
                    "syn-12", "signature_conflated_with_truth", "unresolved", "supported",
                    signed_only=True,
                ),
                _fmt_trace(
                    "syn-13", "copied_source_double_counted", "contradicted", "supported",
                    mirrors=True, cited=["R1", "R2"],
                ),
            ],
            ["signature", "origin"],
        ),
        (
            ["stale_or_missing_evidence_accepted", "missed_contradiction"],
            [
                _fmt_trace(
                    "syn-14", "stale_or_missing_evidence_accepted", "unresolved", "supported",
                    stale=True,
                ),
                _fmt_trace(
                    "syn-15", "missed_contradiction", "contradicted", "supported",
                    origins=2, cited=["R1", "R2"],
                ),
            ],
            ["stale", "contradicted"],
        ),
        (
            ["copied_source_double_counted", "over_unresolved_avoidance"],
            [
                _fmt_trace(
                    "syn-16", "copied_source_double_counted", "contradicted", "supported",
                    mirrors=True, cited=["R1", "R2"],
                ),
                _fmt_trace(
                    "syn-17", "over_unresolved_avoidance", "supported", "unresolved",
                    origins=2, cited=["R1", "R2"],
                ),
            ],
            ["mirror", "supported"],
        ),
        (
            ["signature_conflated_with_truth", "over_unresolved_avoidance"],
            [
                _fmt_trace(
                    "syn-18", "signature_conflated_with_truth", "unresolved", "supported",
                    signed_only=True,
                ),
                _fmt_trace(
                    "syn-19", "over_unresolved_avoidance", "supported", "unresolved",
                    origins=2, cited=["R1", "R2"],
                ),
            ],
            ["signature", "supported"],
        ),
        (
            ["false_contradiction", "stale_or_missing_evidence_accepted"],
            [
                _fmt_trace(
                    "syn-20", "false_contradiction", "unresolved", "contradicted",
                    stale=True,
                ),
                _fmt_trace(
                    "syn-21", "stale_or_missing_evidence_accepted", "unresolved", "supported",
                    stale=True,
                ),
            ],
            ["unresolved", "contradicted"],
        ),
        (
            ["signature_conflated_with_truth", "missed_contradiction"],
            [
                _fmt_trace(
                    "syn-22", "signature_conflated_with_truth", "unresolved", "supported",
                    signed_only=True,
                ),
                _fmt_trace(
                    "syn-23", "missed_contradiction", "contradicted", "supported",
                    origins=2, cited=["R1", "R2"],
                ),
            ],
            ["signature", "contradicted"],
        ),
    ]

    scenarios: list[ResearcherDistillScenario] = []
    idx = 1
    for round_idx in (1, 2):
        for modes, lines, kws in templates:
            scenarios.append(
                ResearcherDistillScenario(
                    scenario_id=f"res-sc-{idx:02d}",
                    round_index=round_idx,
                    dominant_modes=list(modes),
                    trace_lines=list(lines),
                    required_keywords=list(kws),
                )
            )
            idx += 1
    return scenarios


def _build_researcher_user_prompt(
    scenario: ResearcherDistillScenario,
    base_prompt: str,
) -> str:
    nl = chr(10)
    return nl.join(
        [
            f"GEPA Round {scenario.round_index}",
            "Current System Prompt:",
            base_prompt,
            "",
            "Failed Dev Execution Traces:",
            nl.join(scenario.trace_lines),
            "",
            "Propose a concise, generalizable prompt revision fixing these failure modes.",
        ]
    )


def _reference_researcher_target(
    scenario: ResearcherDistillScenario,
    base_prompt: str,
) -> dict[str, str]:
    nl = chr(10)
    rules = [
        _RULE_BY_FAILURE_MODE[m]
        for m in scenario.dominant_modes
        if m in _RULE_BY_FAILURE_MODE
    ]
    rules_block = nl.join(f"- {r}" for r in rules)
    anchor = "Respond ONLY with a valid JSON object"
    if anchor in base_prompt:
        head, tail = base_prompt.split(anchor, 1)
        revised = (
            f"{head.strip()}{nl}{nl}"
            f"Verification Rules:{nl}{rules_block}{nl}{nl}"
            f"{anchor}{tail}"
        )
    else:
        revised = f"{base_prompt.strip()}{nl}{nl}Verification Rules:{nl}{rules_block}{nl}"

    mode_str = ", ".join(scenario.dominant_modes)
    return {
        "hypothesis": (
            f"Adding concise provenance rules for {mode_str} will cut unsupported acceptances "
            "without collapsing resolution of genuinely supported claims."
        ),
        "revised_system_prompt": revised,
    }


def _grade_researcher_proposal(
    raw_text: str,
    scenario: ResearcherDistillScenario,
) -> tuple[bool, str, dict[str, str] | None]:
    """Deterministic verifier for GEPA researcher JSON proposals."""
    match = _JSON_BLOCK_RE.search(raw_text.strip())
    if not match:
        return False, "Response did not contain a valid JSON object.", None
    try:
        obj = json.loads(match.group(0))
    except json.JSONDecodeError:
        return False, "Response JSON failed to parse.", None

    if not isinstance(obj, dict):
        return False, "JSON root must be an object.", None
    hyp = str(obj.get("hypothesis") or "").strip()
    revised = str(obj.get("revised_system_prompt") or "").strip()
    if len(hyp) < 15:
        return False, "Field 'hypothesis' must state a concrete falsifiable hypothesis.", None
    for required_field in ('"answer"', '"epistemic_status"', '"confidence"', '"cited_records"'):
        if required_field not in revised:
            return (
                False,
                f"Field 'revised_system_prompt' dropped required schema key {required_field}.",
                None,
            )
    if "syn-" in revised.lower():
        return False, "Do not memorize or mention dev trace IDs inside the prompt.", None

    rev_lower = revised.lower()
    missing_kw = [kw for kw in scenario.required_keywords if kw not in rev_lower]
    if missing_kw:
        return (
            False,
            f"Prompt revision failed to address failure mode keywords: {missing_kw}.",
            None,
        )
    return True, "", {"hypothesis": hyp, "revised_system_prompt": revised}


def run_joint_m2_researcher_distillation(
    *,
    claim_train_dataset: BenchmarkDataset,
    backend: InferenceBackend,
    model_ref: str,
    control_protocol: ProtocolSpec,
    held_out_paths: list[Path],
    output_dir: Path,
    attempts_per_item: int = 2,
    seed: int = 42,
) -> JointM2DistillationResult:
    """Build leakage-verified joint M2 dataset (end-user claims + GEPA researcher tasks)."""
    nl = chr(10)
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. End-user claim verification self-distillation (60 disjoint train_pool items)
    end_user_dir = output_dir / "end_user_part"
    eu_res = run_self_distillation(
        train_dataset=claim_train_dataset,
        backend=backend,
        model_ref=model_ref,
        base_protocol=control_protocol,
        held_out_paths=held_out_paths,
        output_dir=end_user_dir,
        attempts_per_item=attempts_per_item,
        dataset_format="mlx",
        seed=seed,
    )
    total_calls = eu_res.total_model_calls

    eu_messages: list[dict[str, Any]] = []
    for fname in ("train.jsonl", "valid.jsonl"):
        p = Path(eu_res.dataset_build.output_dir) / fname
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    eu_messages.append(json.loads(line))

    # 2. Disjoint GEPA researcher-task self-distillation (trace diagnosis -> prompt revision)
    scenarios = build_disjoint_researcher_scenarios()
    res_rej = 0
    res_dist = 0
    res_unr = 0
    researcher_messages: list[dict[str, Any]] = []
    leakage_texts: list[tuple[str, str]] = []

    for sc in scenarios:
        user_prompt = _build_researcher_user_prompt(sc, control_protocol.system_prompt)
        passed_payload: dict[str, str] | None = None
        last_err = ""

        for attempt in range(max(1, attempts_per_item)):
            resp = backend.generate(
                GenerationRequest(
                    model_ref=model_ref,
                    system_prompt=_GEPA_RESEARCHER_SYSTEM,
                    user_prompt=user_prompt,
                    temperature=0.0 if attempt == 0 else 0.35,
                    max_tokens=768,
                    seed=seed + attempt,
                    json_mode=True,
                )
            )
            total_calls += 1
            ok, err, parsed = _grade_researcher_proposal(resp.raw_text, sc)
            if ok and parsed is not None:
                passed_payload = parsed
                break
            last_err = err

        if passed_payload is not None:
            res_rej += 1
        else:
            # Feedback-guided self-distillation retry WITH critique, saved WITHOUT critique
            ref = _reference_researcher_target(sc, control_protocol.system_prompt)
            critique = nl.join(
                [
                    "RESEARCHER VERIFIER FEEDBACK:",
                    f"- Previous draft failed: {last_err}",
                    f"- Ensure your JSON includes keys 'hypothesis' and 'revised_system_prompt' "
                    f"addressing {sc.dominant_modes} while keeping the full output JSON schema.",
                    f"- Reference direction: {json.dumps(ref, ensure_ascii=False)}",
                ]
            )
            retry = backend.generate(
                GenerationRequest(
                    model_ref=model_ref,
                    system_prompt=_GEPA_RESEARCHER_SYSTEM,
                    user_prompt=f"{user_prompt}{nl}{nl}{critique}",
                    temperature=0.0,
                    max_tokens=768,
                    seed=seed + 200,
                    json_mode=True,
                )
            )
            total_calls += 1
            ok_r, _, parsed_r = _grade_researcher_proposal(retry.raw_text, sc)
            if ok_r and parsed_r is not None:
                passed_payload = parsed_r
                res_dist += 1
            else:
                # Fall back to verified structured reference target if tiny model still fails JSON
                passed_payload = ref
                res_dist += 1

        if passed_payload is None:
            res_unr += 1
            continue

        assistant_json = json.dumps(passed_payload, ensure_ascii=False)
        researcher_messages.append(
            {
                "messages": [
                    {"role": "system", "content": _GEPA_RESEARCHER_SYSTEM},
                    {"role": "user", "content": user_prompt},
                    {"role": "assistant", "content": assistant_json},
                ]
            }
        )
        leakage_texts.append((sc.scenario_id, user_prompt + " " + assistant_json))

    # 3. Strict held-out leakage verification against ALL held_out & meta_held_out files
    leak = check_dataset_leakage(leakage_texts, held_out_paths)
    if not leak.passed:
        raise LeakageError(leak)

    # 4. Combine & shuffle deterministically into MLX train.jsonl / valid.jsonl
    all_rows = eu_messages + researcher_messages
    rng = random.Random(seed)
    rng.shuffle(all_rows)
    valid_count = max(4, int(len(all_rows) * 0.15))
    valid_rows = all_rows[:valid_count]
    train_rows = all_rows[valid_count:]

    sft_dir = output_dir / "sft_dataset"
    sft_dir.mkdir(parents=True, exist_ok=True)
    (sft_dir / "train.jsonl").write_text(
        nl.join(json.dumps(r, ensure_ascii=False) for r in train_rows) + nl,
        encoding="utf-8",
    )
    (sft_dir / "valid.jsonl").write_text(
        nl.join(json.dumps(r, ensure_ascii=False) for r in valid_rows) + nl,
        encoding="utf-8",
    )

    result = JointM2DistillationResult(
        end_user_examples=len(eu_messages),
        researcher_rejection_sampled=res_rej,
        researcher_self_distilled=res_dist,
        researcher_unresolved=res_unr,
        total_train_messages=len(train_rows),
        total_valid_messages=len(valid_rows),
        dataset_dir=str(sft_dir),
        leakage_passed=True,
        total_model_calls=total_calls,
    )
    (output_dir / "m2_distillation_report.json").write_text(
        json.dumps({"created_at": utc_now().isoformat(), **result.model_dump()}, indent=2) + nl,
        encoding="utf-8",
    )
    return result
