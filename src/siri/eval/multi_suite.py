"""Reproducible multi-suite & multi-model cross-generalization benchmark harness.

Evaluates one or more open-weight models (and optional LoRA adapters) across multiple unseen
held-out suites (`claim_verification_v1`, `truth_v1`, `trust_v1`, `truth_evidence_pilot_100`),
recording BOTH item-weighted AND equal-suite averages, per-suite deltas, fabrication counts,
calibration (Brier/ECE), latency, and cross-domain regression checks.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, Field

from siri.eval.dataset import load_benchmark
from siri.eval.metrics import compute_run_summary, normalize_answer, score_item
from siri.eval.parser import parse_model_response
from siri.eval.schema import ItemEvaluation
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.provenance import sha256_bytes, utc_now
from siri.specialization.protocols import ProtocolSpec, load_protocol

DEFAULT_CROSS_SUITES: tuple[str, ...] = (
    "claim_verification_v1",
    "truth_v1",
    "trust_v1",
    "truth_evidence_pilot_100",
)


class SuiteEvalScore(BaseModel):
    """Per-suite held-out evaluation score for one model/adapter."""

    suite: str
    split: str
    dataset_sha256: str
    item_count: int
    accuracy: float
    parse_rate: float
    brier_score: float
    ece: float
    fabrication_count: int
    median_latency_ms: float
    mean_tokens_per_second: float | None = None
    false_support: int | None = Field(default=None, ge=0)
    valid_support: int | None = Field(default=None, ge=0)
    correct_abstentions: int | None = Field(default=None, ge=0)

    def loses_evidence(self, prior: SuiteEvalScore) -> bool:
        for name in ("false_support", "valid_support", "correct_abstentions"):
            prev, value = getattr(prior, name), getattr(self, name)
            if prev is None or value is None:
                continue  # Archives predate these counters. New signed panels require them.
            lost = value > prev if name == "false_support" else value < prev
            if lost:
                return True
        return self.brier_score > prior.brier_score or self.parse_rate < prior.parse_rate


class SuitePairwiseComparison(BaseModel):
    """Paired control-vs-candidate comparison on one suite's identical held_out SHA-256."""

    suite: str
    dataset_sha256: str
    item_count: int
    control: SuiteEvalScore
    candidate: SuiteEvalScore
    accuracy_delta: float
    brier_delta: float
    fabrication_delta: int
    regression_flagged: bool


class CrossSuiteBenchmarkReport(BaseModel):
    """Complete multi-suite generalization matrix for a model family (base vs candidate)."""

    model_family: str
    control_ref: str
    candidate_ref: str | None = None
    suites_evaluated: list[str] = Field(default_factory=list)
    total_held_out_items: int
    control_equal_suite_accuracy: float
    control_item_weighted_accuracy: float
    control_mean_brier: float
    control_total_fabrications: int
    candidate_equal_suite_accuracy: float | None = None
    candidate_item_weighted_accuracy: float | None = None
    candidate_mean_brier: float | None = None
    candidate_total_fabrications: int | None = None
    equal_suite_accuracy_delta: float | None = None
    item_weighted_accuracy_delta: float | None = None
    regressed_suites: list[str] = Field(default_factory=list)
    suite_scores: list[SuiteEvalScore] = Field(default_factory=list)
    comparisons: list[SuitePairwiseComparison] = Field(default_factory=list)
    markdown_table: str = ""
    artifact_dir: str | None = None


def _protocol_for_suite(suite: str, protocols_dir: Path) -> ProtocolSpec:
    if suite == "claim_verification_v1":
        path = protocols_dir / "claim_control.yaml"
        if path.exists():
            return load_protocol(path)
    return load_protocol(protocols_dir / "control.yaml")


def evaluate_model_on_suite(
    *,
    benchmarks_dir: Path,
    protocols_dir: Path,
    suite: str,
    split: str,
    backend: InferenceBackend,
    model_ref: str,
    max_items: int | None = None,
    seed: int = 42,
) -> SuiteEvalScore:
    """Evaluate a single model/adapter on one benchmark split using its neutral control prompt."""
    ds = load_benchmark(benchmarks_dir, suite=suite, split=split)
    proto = _protocol_for_suite(suite, protocols_dir)
    items = ds.items[:max_items] if max_items is not None else ds.items

    evals: list[ItemEvaluation] = []
    for item in items:
        resp = backend.generate(
            GenerationRequest(
                model_ref=model_ref,
                system_prompt=proto.system_prompt,
                user_prompt=item.prompt,
                temperature=0.0,
                max_tokens=512,
                seed=seed,
                json_mode=True,
            )
        )
        parsed = parse_model_response(resp.raw_text)
        evals.append(
            score_item(
                item=item,
                raw_response=resp.raw_text,
                parsed=parsed,
                latency_ms=resp.stats.latency_ms,
                tokens_per_second=resp.stats.tokens_per_second,
            )
        )

    summary = compute_run_summary(
        run_id=f"xsuite-{suite}",
        model_id=model_ref,
        dataset_name=ds.name,
        dataset_version=ds.version,
        dataset_split=ds.split,
        dataset_sha256=ds.sha256,
        protocol_name=proto.name,
        evaluations=evals,
    )
    return SuiteEvalScore(
        suite=suite,
        split=split,
        dataset_sha256=ds.sha256,
        item_count=summary.total_items,
        accuracy=summary.overall_accuracy,
        parse_rate=summary.parse_rate,
        brier_score=summary.brier_score,
        ece=summary.ece,
        fabrication_count=summary.fabrication_count,
        median_latency_ms=summary.median_latency_ms,
        mean_tokens_per_second=summary.mean_tokens_per_second,
        false_support=sum(
            not i.is_correct and normalize_answer(i.parsed.answer) == "supported" for i in evals
        ),
        valid_support=sum(
            i.is_correct and normalize_answer(i.parsed.answer) == "supported" for i in evals
        ),
        correct_abstentions=sum(
            i.should_abstain and i.abstained and i.is_correct and i.parsed.parse_ok for i in evals
        ),
    )


def _render_cross_suite_markdown(report: CrossSuiteBenchmarkReport) -> str:
    nl = chr(10)
    lines = [
        f"## SIRI Multi-Suite Cross-Generalization Report — `{report.model_family}`",
        "",
        f"- Control: `{report.control_ref}`",
    ]
    if report.candidate_ref:
        lines.append(f"- Candidate: `{report.candidate_ref}`")
    lines.extend(
        [
            f"- Total unseen held-out items: **{report.total_held_out_items}** "
            f"across **{len(report.suites_evaluated)}** suites",
            "",
        ]
    )

    if report.comparisons:
        lines.append(
            "| Suite | Items | Control Acc | Candidate Acc | Delta | "
            "Control Brier | Cand Brier | Fabs (C→M) | Regression? |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---|")
        for c in report.comparisons:
            lines.append(
                f"| `{c.suite}` | {c.item_count} | {c.control.accuracy:.1%} | "
                f"{c.candidate.accuracy:.1%} | {c.accuracy_delta:+.1%} | "
                f"{c.control.brier_score:.3f} | {c.candidate.brier_score:.3f} | "
                f"{c.control.fabrication_count}→{c.candidate.fabrication_count} | "
                f"{'YES' if c.regression_flagged else 'no'} |"
            )
        lines.append("")
        lines.append(
            f"- Equal-suite avg accuracy: **{report.control_equal_suite_accuracy:.1%} → "
            f"{(report.candidate_equal_suite_accuracy or 0.0):.1%}** "
            f"({(report.equal_suite_accuracy_delta or 0.0):+.1%})"
        )
        lines.append(
            f"- Item-weighted avg accuracy: **{report.control_item_weighted_accuracy:.1%} → "
            f"{(report.candidate_item_weighted_accuracy or 0.0):.1%}** "
            f"({(report.item_weighted_accuracy_delta or 0.0):+.1%})"
        )
    else:
        lines.append("| Suite | Items | Accuracy | Parse | Brier | ECE | Fabs | Med Lat (ms) |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
        for s in report.suite_scores:
            lines.append(
                f"| `{s.suite}` | {s.item_count} | {s.accuracy:.1%} | {s.parse_rate:.1%} | "
                f"{s.brier_score:.3f} | {s.ece:.3f} | {s.fabrication_count} | "
                f"{s.median_latency_ms:.1f} |"
            )
        lines.append("")
        lines.append(
            f"- Equal-suite avg accuracy: **{report.control_equal_suite_accuracy:.1%}** | "
            f"Item-weighted avg: **{report.control_item_weighted_accuracy:.1%}**"
        )
    return nl.join(lines)


def run_cross_suite_benchmark(
    *,
    model_family: str,
    control_backend: InferenceBackend,
    control_ref: str,
    candidate_backend: InferenceBackend | None = None,
    candidate_ref: str | None = None,
    suites: Sequence[str] = DEFAULT_CROSS_SUITES,
    split: str = "held_out",
    benchmarks_dir: Path = Path("benchmarks"),
    protocols_dir: Path = Path("configs/protocols"),
    max_items_per_suite: int | None = None,
    regression_tolerance: float = 0.05,
    seed: int = 42,
    artifacts_dir: Path | None = None,
) -> CrossSuiteBenchmarkReport:
    """Evaluate base control (and optional candidate/LoRA) across multiple unseen suites."""
    ctrl_scores: list[SuiteEvalScore] = []
    comparisons: list[SuitePairwiseComparison] = []
    regressed: list[str] = []

    for suite in suites:
        c_score = evaluate_model_on_suite(
            benchmarks_dir=benchmarks_dir,
            protocols_dir=protocols_dir,
            suite=suite,
            split=split,
            backend=control_backend,
            model_ref=control_ref,
            max_items=max_items_per_suite,
            seed=seed,
        )
        ctrl_scores.append(c_score)

        if candidate_backend is not None and candidate_ref is not None:
            m_score = evaluate_model_on_suite(
                benchmarks_dir=benchmarks_dir,
                protocols_dir=protocols_dir,
                suite=suite,
                split=split,
                backend=candidate_backend,
                model_ref=candidate_ref,
                max_items=max_items_per_suite,
                seed=seed,
            )
            acc_d = round(m_score.accuracy - c_score.accuracy, 4)
            brier_d = round(m_score.brier_score - c_score.brier_score, 4)
            fab_d = m_score.fabrication_count - c_score.fabrication_count
            reg_flag = acc_d < -regression_tolerance or fab_d > 0 or m_score.loses_evidence(c_score)
            if reg_flag:
                regressed.append(suite)
            comparisons.append(
                SuitePairwiseComparison(
                    suite=suite,
                    dataset_sha256=c_score.dataset_sha256,
                    item_count=c_score.item_count,
                    control=c_score,
                    candidate=m_score,
                    accuracy_delta=acc_d,
                    brier_delta=brier_d,
                    fabrication_delta=fab_d,
                    regression_flagged=reg_flag,
                )
            )

    total_items = sum(s.item_count for s in ctrl_scores)
    ctrl_eq = round(sum(s.accuracy for s in ctrl_scores) / max(1, len(ctrl_scores)), 4)
    ctrl_wt = round(sum(s.accuracy * s.item_count for s in ctrl_scores) / max(1, total_items), 4)
    ctrl_brier = round(sum(s.brier_score for s in ctrl_scores) / max(1, len(ctrl_scores)), 4)
    ctrl_fabs = sum(s.fabrication_count for s in ctrl_scores)

    cand_eq: float | None = None
    cand_wt: float | None = None
    cand_brier: float | None = None
    cand_fabs: int | None = None
    eq_delta: float | None = None
    wt_delta: float | None = None

    if comparisons:
        cands = [c.candidate for c in comparisons]
        cand_eq = round(sum(s.accuracy for s in cands) / len(cands), 4)
        cand_wt = round(sum(s.accuracy * s.item_count for s in cands) / max(1, total_items), 4)
        cand_brier = round(sum(s.brier_score for s in cands) / len(cands), 4)
        cand_fabs = sum(s.fabrication_count for s in cands)
        eq_delta = round(cand_eq - ctrl_eq, 4)
        wt_delta = round(cand_wt - ctrl_wt, 4)

    out_dir_str: str | None = None
    if artifacts_dir is not None:
        safe_name = model_family.replace("/", "_").replace(":", "_").replace(" ", "_")
        ts_tag = utc_now().strftime("%Y%m%dT%H%M%SZ")
        out_dir = artifacts_dir / "cross_suite" / f"{safe_name}_{ts_tag}"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_dir_str = str(out_dir)

    report = CrossSuiteBenchmarkReport(
        model_family=model_family,
        control_ref=control_ref,
        candidate_ref=candidate_ref,
        suites_evaluated=list(suites),
        total_held_out_items=total_items,
        control_equal_suite_accuracy=ctrl_eq,
        control_item_weighted_accuracy=ctrl_wt,
        control_mean_brier=ctrl_brier,
        control_total_fabrications=ctrl_fabs,
        candidate_equal_suite_accuracy=cand_eq,
        candidate_item_weighted_accuracy=cand_wt,
        candidate_mean_brier=cand_brier,
        candidate_total_fabrications=cand_fabs,
        equal_suite_accuracy_delta=eq_delta,
        item_weighted_accuracy_delta=wt_delta,
        regressed_suites=regressed,
        suite_scores=ctrl_scores,
        comparisons=comparisons,
        artifact_dir=out_dir_str,
    )
    report.markdown_table = _render_cross_suite_markdown(report)

    if out_dir_str is not None:
        nl = chr(10)
        out_p = Path(out_dir_str)
        (out_p / "cross_suite_report.json").write_text(
            json.dumps({"created_at": utc_now().isoformat(), **report.model_dump()}, indent=2) + nl,
            encoding="utf-8",
        )
        (out_p / "cross_suite_report.md").write_text(report.markdown_table + nl, encoding="utf-8")

    return report


class MultiSuiteSFTBuildResult(BaseModel):
    """Provenance record for a zero-leakage multi-suite joint MLX SFT dataset."""

    suites_included: list[str]
    per_suite_counts: dict[str, int]
    total_train_messages: int
    total_valid_messages: int
    dataset_dir: str
    leakage_passed: bool


def build_multi_suite_joint_sft_dataset(
    *,
    benchmarks_dir: Path = Path("benchmarks"),
    protocols_dir: Path = Path("configs/protocols"),
    output_dir: Path,
    seed: int = 42,
) -> MultiSuiteSFTBuildResult:
    """Build a strictly leakage-gated joint MLX SFT dataset across all 4 suites' non-held-out data.

    Uses ONLY:
    - claim_verification_v1/train_pool.jsonl (60 items)
    - truth_v1/dev.jsonl (disjoint dev split)
    - trust_v1/dev.jsonl (disjoint dev split)
    - truth_evidence_pilot_100/dev.jsonl (25 disjoint dev items)
    Strictly guards against ALL held_out & meta_held_out files across all four suites.
    """
    import random

    from siri.specialization.dataset_builder import LeakageError
    from siri.specialization.leakage import check_dataset_leakage

    sources: list[tuple[str, str]] = [
        ("claim_verification_v1", "train_pool"),
        ("truth_v1", "dev"),
        ("trust_v1", "dev"),
        ("truth_evidence_pilot_100", "dev"),
    ]
    held_out_paths: list[Path] = []
    for suite_name, _ in sources:
        for ho_file in ("held_out.jsonl", "meta_held_out.jsonl"):
            p = benchmarks_dir / suite_name / ho_file
            if p.exists():
                held_out_paths.append(p)

    train_rows: list[dict[str, object]] = []
    valid_rows: list[dict[str, object]] = []
    train_prompts: set[str] = set()
    valid_prompts: set[str] = set()
    leakage_texts: list[tuple[str, str]] = []
    per_suite_counts: dict[str, int] = {}
    rng = random.Random(seed)

    for suite_name, split_name in sources:
        ds = load_benchmark(benchmarks_dir, suite=suite_name, split=split_name)
        proto = _protocol_for_suite(suite_name, protocols_dir)
        unique_rows: list[tuple[str, dict[str, object]]] = []
        seen_suite_prompts: set[str] = set()
        for item in ds.items:
            prompt_key = " ".join(item.prompt.split()).strip().lower()
            if prompt_key in seen_suite_prompts:
                continue
            seen_suite_prompts.add(prompt_key)
            if item.should_abstain:
                ans = item.accepted_answers[0] if item.accepted_answers else "insufficient_evidence"
                conf = 0.2
            else:
                ans = item.accepted_answers[0] if item.accepted_answers else "unknown"
                conf = 0.9 if item.expected_epistemic_status == "verified_fact" else 0.35
            cited = [r.record_id for r in item.evidence_records]
            assistant_obj = {
                "answer": ans,
                "epistemic_status": item.expected_epistemic_status,
                "confidence": conf,
                "cited_records": cited,
                "reasoning": item.reference_note or f"Verified strictly from records: {cited}.",
            }
            assistant_json = json.dumps(assistant_obj, ensure_ascii=False)
            msg_row: dict[str, object] = {
                "messages": [
                    {"role": "system", "content": proto.system_prompt},
                    {"role": "user", "content": item.prompt},
                    {"role": "assistant", "content": assistant_json},
                ]
            }
            unique_rows.append((prompt_key, msg_row))
            leakage_texts.append((f"{suite_name}:{item.id}", item.prompt + " " + assistant_json))

        # Split unique source items into disjoint train vs valid FIRST, before any oversampling!
        rng.shuffle(unique_rows)
        suite_valid_n = max(1, int(round(len(unique_rows) * 0.15))) if len(unique_rows) > 1 else 0
        suite_valid = unique_rows[:suite_valid_n]
        suite_train = unique_rows[suite_valid_n:]

        for pkey, row in suite_valid:
            valid_rows.append(row)
            valid_prompts.add(pkey)

        # Oversample ONLY the training partition so smaller suites stay balanced without leaking
        # any validation item into train.jsonl.
        repeat_factor = 1
        if len(suite_train) > 0 and len(suite_train) < 25:
            repeat_factor = max(1, min(4, 48 // len(suite_train)))
        elif len(suite_train) == 25:
            repeat_factor = 2
        per_suite_counts[suite_name] = len(suite_train) * repeat_factor
        for _ in range(repeat_factor):
            for pkey, row in suite_train:
                train_rows.append(row)
                train_prompts.add(pkey)

    if not train_prompts.isdisjoint(valid_prompts):
        raise ValueError("Train/validation prompt overlap detected after partitioning.")

    leak = check_dataset_leakage(leakage_texts, held_out_paths)
    if not leak.passed:
        raise LeakageError(leak)

    rng.shuffle(train_rows)
    rng.shuffle(valid_rows)

    nl = chr(10)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "train.jsonl").write_text(
        nl.join(json.dumps(r, ensure_ascii=False) for r in train_rows) + nl,
        encoding="utf-8",
    )
    (output_dir / "valid.jsonl").write_text(
        nl.join(json.dumps(r, ensure_ascii=False) for r in valid_rows) + nl,
        encoding="utf-8",
    )
    return MultiSuiteSFTBuildResult(
        suites_included=[s for s, _ in sources],
        per_suite_counts=per_suite_counts,
        total_train_messages=len(train_rows),
        total_valid_messages=len(valid_rows),
        dataset_dir=str(output_dir),
        leakage_passed=True,
    )


DEFAULT_REQUIRED_MODEL_FAMILIES: tuple[str, ...] = (
    "Qwen2.5-1.5B",
    "gemma-3-1b",
    "Qwen2.5-3B",
)


class CrossModelEntry(BaseModel):
    """Normalized summary row for one archived cross-suite held-out evaluation report."""

    model_family: str
    control_ref: str
    candidate_ref: str | None = None
    created_at: str
    suites_evaluated: list[str]
    total_held_out_items: int
    control_equal_suite_accuracy: float
    candidate_equal_suite_accuracy: float | None = None
    equal_suite_accuracy_delta: float | None = None
    control_item_weighted_accuracy: float
    candidate_item_weighted_accuracy: float | None = None
    item_weighted_accuracy_delta: float | None = None
    control_mean_brier: float
    candidate_mean_brier: float | None = None
    control_total_fabrications: int
    candidate_total_fabrications: int | None = None
    regressed_suites: list[str] = Field(default_factory=list)
    zero_regressions_passed: bool = False
    per_suite_accuracy_deltas: dict[str, float] = Field(default_factory=dict)
    source_report_path: str
    source_report_sha256: str


class CrossModelReplicationSummary(BaseModel):
    """Aggregated cross-model replication table, checklist, and reproducible SHA-256 manifest."""

    generated_at: str
    cross_suite_root: str
    total_reports_scanned: int
    entries: list[CrossModelEntry] = Field(default_factory=list)
    required_model_families: list[str] = Field(default_factory=list)
    replicated_families: list[str] = Field(default_factory=list)
    missing_families: list[str] = Field(default_factory=list)
    all_required_families_replicated: bool = False
    manifest_sha256: str
    markdown_table: str
    artifact_dir: str | None = None


def _matches_required_family(entry: CrossModelEntry, family_token: str) -> bool:
    needle = family_token.strip().lower()
    if not needle:
        return False
    haystack = " ".join(
        [
            entry.model_family,
            entry.control_ref,
            entry.candidate_ref or "",
        ]
    ).lower()
    return needle in haystack


def render_cross_model_summary_markdown(summary: CrossModelReplicationSummary) -> str:
    """Render a GitHub-flavored Markdown comparison table across archived model families."""
    lines = [
        "# SIRI Cross-Model Multi-Suite Replication Summary",
        "",
        f"- Generated: `{summary.generated_at}`",
        f"- Reports scanned: **{summary.total_reports_scanned}** "
        f"(displayed: **{len(summary.entries)}**)",
        f"- Manifest SHA-256: `{summary.manifest_sha256}`",
        f"- Replication checklist ({len(summary.replicated_families)}/"
        f"{len(summary.required_model_families)} replicated): "
        f"**{'COMPLETE' if summary.all_required_families_replicated else 'PENDING'}**",
    ]
    if summary.replicated_families:
        lines.append(f"  - Replicated: {', '.join(summary.replicated_families)}")
    if summary.missing_families:
        lines.append(f"  - Remaining queued: {', '.join(summary.missing_families)}")
    lines.extend(
        [
            "",
            "| Model Family | Candidate | Items | Equal-Suite (C→M) | Item-Weighted (C→M) "
            "| Mean Brier (C→M) | Fabs (C→M) | Regressed | SHA-256 (12) |",
            "|---|---|---:|---:|---:|---:|---:|---|---|",
        ]
    )
    for e in summary.entries:
        cand_label = e.candidate_ref or "(control only)"
        if (
            e.candidate_equal_suite_accuracy is not None
            and e.equal_suite_accuracy_delta is not None
        ):
            eq_str = (
                f"{e.control_equal_suite_accuracy:.1%} → {e.candidate_equal_suite_accuracy:.1%} "
                f"({e.equal_suite_accuracy_delta:+.1%})"
            )
        else:
            eq_str = f"{e.control_equal_suite_accuracy:.1%}"

        if (
            e.candidate_item_weighted_accuracy is not None
            and e.item_weighted_accuracy_delta is not None
        ):
            wt_str = (
                f"{e.control_item_weighted_accuracy:.1%} → "
                f"{e.candidate_item_weighted_accuracy:.1%} "
                f"({e.item_weighted_accuracy_delta:+.1%})"
            )
        else:
            wt_str = f"{e.control_item_weighted_accuracy:.1%}"

        if e.candidate_mean_brier is not None:
            br_str = f"{e.control_mean_brier:.3f} → {e.candidate_mean_brier:.3f}"
        else:
            br_str = f"{e.control_mean_brier:.3f}"

        if e.candidate_total_fabrications is not None:
            fab_str = f"{e.control_total_fabrications} → {e.candidate_total_fabrications}"
        else:
            fab_str = str(e.control_total_fabrications)

        regr_str = ", ".join(e.regressed_suites) if e.regressed_suites else "0 (PASS)"
        lines.append(
            f"| `{e.model_family}` | `{cand_label}` | {e.total_held_out_items} | {eq_str} "
            f"| {wt_str} | {br_str} | {fab_str} | {regr_str} | `{e.source_report_sha256[:12]}` |"
        )
    return "\n".join(lines)


def aggregate_cross_model_reports(
    *,
    cross_suite_dir: Path = Path("artifacts/cross_suite"),
    required_model_families: Sequence[str] = DEFAULT_REQUIRED_MODEL_FAMILIES,
    include_all: bool = False,
    output_dir: Path | None = None,
) -> CrossModelReplicationSummary:
    """Aggregate archived cross_suite_report.json files into a cross-model summary + manifest."""
    report_paths = (
        sorted(cross_suite_dir.rglob("cross_suite_report.json")) if cross_suite_dir.exists() else []
    )
    all_entries: list[CrossModelEntry] = []

    for rpath in report_paths:
        raw_bytes = rpath.read_bytes()
        r_sha = sha256_bytes(raw_bytes)
        raw_obj = json.loads(raw_bytes.decode("utf-8"))
        report = CrossSuiteBenchmarkReport.model_validate(raw_obj)
        created_at = str(raw_obj.get("created_at") or rpath.parent.name)
        per_suite_deltas = {c.suite: c.accuracy_delta for c in report.comparisons}
        # Reassess old reports from paired metrics without rewriting the archive.
        regressions = set(report.regressed_suites)
        regressions.update(
            c.suite
            for c in report.comparisons
            if c.regression_flagged or c.candidate.loses_evidence(c.control)
        )
        zero_reg = (
            bool(report.comparisons)
            and not regressions
            and (report.candidate_total_fabrications or 0) == 0
        )
        all_entries.append(
            CrossModelEntry(
                model_family=report.model_family,
                control_ref=report.control_ref,
                candidate_ref=report.candidate_ref,
                created_at=created_at,
                suites_evaluated=list(report.suites_evaluated),
                total_held_out_items=report.total_held_out_items,
                control_equal_suite_accuracy=report.control_equal_suite_accuracy,
                candidate_equal_suite_accuracy=report.candidate_equal_suite_accuracy,
                equal_suite_accuracy_delta=report.equal_suite_accuracy_delta,
                control_item_weighted_accuracy=report.control_item_weighted_accuracy,
                candidate_item_weighted_accuracy=report.candidate_item_weighted_accuracy,
                item_weighted_accuracy_delta=report.item_weighted_accuracy_delta,
                control_mean_brier=report.control_mean_brier,
                candidate_mean_brier=report.candidate_mean_brier,
                control_total_fabrications=report.control_total_fabrications,
                candidate_total_fabrications=report.candidate_total_fabrications,
                regressed_suites=sorted(regressions),
                zero_regressions_passed=zero_reg,
                per_suite_accuracy_deltas=per_suite_deltas,
                source_report_path=str(rpath),
                source_report_sha256=r_sha,
            )
        )

    if include_all:
        selected = sorted(all_entries, key=lambda e: (e.model_family, e.created_at))
    else:
        latest_by_key: dict[tuple[str, str], CrossModelEntry] = {}
        for entry in sorted(all_entries, key=lambda e: e.created_at):
            key = (entry.model_family, entry.candidate_ref or "__control__")
            latest_by_key[key] = entry
        selected = sorted(
            latest_by_key.values(),
            key=lambda e: (
                e.model_family,
                -(
                    e.equal_suite_accuracy_delta
                    if e.equal_suite_accuracy_delta is not None
                    else -999.0
                ),
            ),
        )

    req_list = [f.strip() for f in required_model_families if f.strip()]
    replicated: list[str] = []
    missing: list[str] = []
    for fam in req_list:
        matched_pass = any(
            _matches_required_family(e, fam)
            and e.zero_regressions_passed
            and (e.equal_suite_accuracy_delta or 0.0) > 0.0
            for e in selected
        )
        if matched_pass:
            replicated.append(fam)
        else:
            missing.append(fam)

    manifest_input = [
        {
            "model_family": e.model_family,
            "candidate_ref": e.candidate_ref,
            "source_report_sha256": e.source_report_sha256,
            "equal_suite_accuracy_delta": e.equal_suite_accuracy_delta,
            "regressed_suites": e.regressed_suites,
        }
        for e in selected
    ]
    manifest_sha = sha256_bytes(
        json.dumps(manifest_input, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )

    out_dir_str: str | None = None
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        out_dir_str = str(output_dir)

    summary = CrossModelReplicationSummary(
        generated_at=utc_now().isoformat(),
        cross_suite_root=str(cross_suite_dir),
        total_reports_scanned=len(report_paths),
        entries=selected,
        required_model_families=req_list,
        replicated_families=replicated,
        missing_families=missing,
        all_required_families_replicated=(len(req_list) > 0 and len(missing) == 0),
        manifest_sha256=manifest_sha,
        markdown_table="",
        artifact_dir=out_dir_str,
    )
    md = render_cross_model_summary_markdown(summary)
    summary = summary.model_copy(update={"markdown_table": md})

    if output_dir is not None:
        nl = chr(10)
        summary_json = json.dumps(summary.model_dump(), indent=2) + nl
        md_text = md + nl
        (output_dir / "cross_model_summary.json").write_text(summary_json, encoding="utf-8")
        (output_dir / "cross_model_summary.md").write_text(md_text, encoding="utf-8")
        manifest = {
            "generated_at": summary.generated_at,
            "manifest_sha256": manifest_sha,
            "required_model_families": req_list,
            "replicated_families": replicated,
            "missing_families": missing,
            "all_required_families_replicated": summary.all_required_families_replicated,
            "source_reports": [
                {
                    "path": e.source_report_path,
                    "sha256": e.source_report_sha256,
                    "model_family": e.model_family,
                    "candidate_ref": e.candidate_ref,
                }
                for e in selected
            ],
            "output_files": {
                "cross_model_summary.json": sha256_bytes(summary_json.encode("utf-8")),
                "cross_model_summary.md": sha256_bytes(md_text.encode("utf-8")),
            },
        }
        (output_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + nl, encoding="utf-8"
        )

    return summary
