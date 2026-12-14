"""Paired control-vs-candidate comparison with regression auditing and McNemar test."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, Field

from siri.storage.models import EvalRunRecord

Verdict = Literal["demonstrated_improvement", "regression", "inconclusive"]


class DomainDelta(BaseModel):
    """Per-domain comparison between control and candidate."""

    domain: str
    item_count: int
    control_accuracy: float
    candidate_accuracy: float
    accuracy_delta: float
    control_brier: float
    candidate_brier: float
    brier_delta: float
    improved_items: int
    regressed_items: int
    status: Verdict


class ComparisonReport(BaseModel):
    """Structured paired comparison enforcing SIRI's verified-improvement standards."""

    control_run_id: str
    candidate_run_id: str
    control_model_id: str
    candidate_model_id: str
    dataset_name: str
    dataset_split: str
    dataset_sha256: str
    paired_item_count: int
    control_accuracy: float
    candidate_accuracy: float
    accuracy_delta: float
    control_brier: float
    candidate_brier: float
    brier_delta: float
    control_ece: float
    candidate_ece: float
    ece_delta: float
    control_epistemic_accuracy: float
    candidate_epistemic_accuracy: float
    epistemic_accuracy_delta: float
    latency_delta_ms: float
    both_correct: int
    both_wrong: int
    improved_items: int
    regressed_items: int
    mcnemar_p_value: float
    regressed_domains: list[str] = Field(default_factory=list)
    improved_domains: list[str] = Field(default_factory=list)
    verdict: Verdict
    verdict_reason: str
    domains: list[DomainDelta] = Field(default_factory=list)


def exact_mcnemar_p_value(b: int, c: int) -> float:
    """Two-sided exact binomial McNemar p-value for discordant pairs (b=improved, c=regressed)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / float(1 << n)
    return round(min(1.0, 2.0 * tail), 6)


def _classify_domain(acc_delta: float, brier_delta: float, tolerance: float = 0.01) -> Verdict:
    if acc_delta < -tolerance or brier_delta > 0.0:
        return "regression"
    if acc_delta > tolerance or brier_delta < -0.05:
        return "demonstrated_improvement"
    return "inconclusive"


def compare_runs(
    control_run: EvalRunRecord,
    candidate_run: EvalRunRecord,
    regression_tolerance: float = 0.01,
) -> ComparisonReport:
    """Compare a candidate run against an experimental control on the same dataset split."""
    if control_run.dataset.sha256 != candidate_run.dataset.sha256:
        raise ValueError(
            "Cannot compare runs evaluated on different dataset versions: "
            f"control={control_run.dataset.sha256[:12]} vs "
            f"candidate={candidate_run.dataset.sha256[:12]}"
        )

    ctrl_items = {item.item_id: item for item in control_run.items}
    cand_items = {item.item_id: item for item in candidate_run.items}
    shared_ids = sorted(set(ctrl_items.keys()) & set(cand_items.keys()))
    if (
        len(shared_ids) != len(control_run.items)
        or len(shared_ids) != len(candidate_run.items)
        or any(ctrl_items[i].domain != cand_items[i].domain for i in shared_ids)
    ):
        raise ValueError("Incomplete, duplicated or mismatched paired evaluation.")
    if not shared_ids:
        raise ValueError("No overlapping item IDs found between control and candidate runs.")

    both_correct = 0
    both_wrong = 0
    improved = 0
    regressed = 0

    for item_id in shared_ids:
        c_ok = ctrl_items[item_id].is_correct
        n_ok = cand_items[item_id].is_correct
        if c_ok and n_ok:
            both_correct += 1
        elif (not c_ok) and (not n_ok):
            both_wrong += 1
        elif (not c_ok) and n_ok:
            improved += 1
        else:
            regressed += 1

    ctrl_sum = control_run.summary_json
    cand_sum = candidate_run.summary_json
    ctrl_domains = ctrl_sum.get("by_domain", {})
    cand_domains = cand_sum.get("by_domain", {})

    domain_deltas: list[DomainDelta] = []
    regressed_domains: list[str] = []
    improved_domains: list[str] = []

    for domain in sorted(set(ctrl_domains.keys()) & set(cand_domains.keys())):
        d_ids = [i for i in shared_ids if ctrl_items[i].domain == domain]
        d_imp = sum(1 for i in d_ids if (not ctrl_items[i].is_correct) and cand_items[i].is_correct)
        d_reg = sum(1 for i in d_ids if ctrl_items[i].is_correct and (not cand_items[i].is_correct))
        c_acc = float(ctrl_domains[domain]["accuracy"])
        n_acc = float(cand_domains[domain]["accuracy"])
        c_brier = float(ctrl_domains[domain]["brier_score"])
        n_brier = float(cand_domains[domain]["brier_score"])
        acc_delta = round(n_acc - c_acc, 4)
        brier_delta = round(n_brier - c_brier, 4)
        d_status = _classify_domain(acc_delta, brier_delta, tolerance=regression_tolerance)

        if d_status == "regression":
            regressed_domains.append(domain)
        elif d_status == "demonstrated_improvement":
            improved_domains.append(domain)

        domain_deltas.append(
            DomainDelta(
                domain=domain,
                item_count=len(d_ids),
                control_accuracy=c_acc,
                candidate_accuracy=n_acc,
                accuracy_delta=acc_delta,
                control_brier=c_brier,
                candidate_brier=n_brier,
                brier_delta=brier_delta,
                improved_items=d_imp,
                regressed_items=d_reg,
                status=d_status,
            )
        )

    ctrl_acc = float(ctrl_sum["overall_accuracy"])
    cand_acc = float(cand_sum["overall_accuracy"])
    acc_delta = round(cand_acc - ctrl_acc, 4)

    ctrl_brier = float(ctrl_sum["brier_score"])
    cand_brier = float(cand_sum["brier_score"])
    brier_delta = round(cand_brier - ctrl_brier, 4)

    ctrl_ece = float(ctrl_sum["ece"])
    cand_ece = float(cand_sum["ece"])
    ece_delta = round(cand_ece - ctrl_ece, 4)

    ctrl_ep = float(ctrl_sum["epistemic_status_accuracy"])
    cand_ep = float(cand_sum["epistemic_status_accuracy"])
    ep_delta = round(cand_ep - ctrl_ep, 4)

    lat_delta = round(
        float(cand_sum["median_latency_ms"]) - float(ctrl_sum["median_latency_ms"]), 2
    )
    p_value = exact_mcnemar_p_value(improved, regressed)

    if regressed_domains or acc_delta < -regression_tolerance or brier_delta > 0.0:
        verdict: Verdict = "regression"
        verdict_reason = (
            f"Regression detected in domains={regressed_domains or ['overall']} "
            f"(acc_delta={acc_delta:+.4f}, brier_delta={brier_delta:+.4f})."
        )
    elif (acc_delta > regression_tolerance or brier_delta < -0.05) and improved >= regressed:
        verdict = "demonstrated_improvement"
        verdict_reason = (
            f"Positive improvement without domain regressions "
            f"(acc_delta={acc_delta:+.4f}, brier_delta={brier_delta:+.4f}, "
            f"flips=+{improved}/-{regressed}, p={p_value})."
        )
    else:
        verdict = "inconclusive"
        verdict_reason = (
            f"Changes within noise threshold or balanced flips "
            f"(acc_delta={acc_delta:+.4f}, brier_delta={brier_delta:+.4f}, "
            f"flips=+{improved}/-{regressed})."
        )

    return ComparisonReport(
        control_run_id=control_run.run_id,
        candidate_run_id=candidate_run.run_id,
        control_model_id=control_run.model_id,
        candidate_model_id=candidate_run.model_id,
        dataset_name=control_run.dataset.name,
        dataset_split=control_run.dataset.split,
        dataset_sha256=control_run.dataset.sha256,
        paired_item_count=len(shared_ids),
        control_accuracy=ctrl_acc,
        candidate_accuracy=cand_acc,
        accuracy_delta=acc_delta,
        control_brier=ctrl_brier,
        candidate_brier=cand_brier,
        brier_delta=brier_delta,
        control_ece=ctrl_ece,
        candidate_ece=cand_ece,
        ece_delta=ece_delta,
        control_epistemic_accuracy=ctrl_ep,
        candidate_epistemic_accuracy=cand_ep,
        epistemic_accuracy_delta=ep_delta,
        latency_delta_ms=lat_delta,
        both_correct=both_correct,
        both_wrong=both_wrong,
        improved_items=improved,
        regressed_items=regressed,
        mcnemar_p_value=p_value,
        regressed_domains=regressed_domains,
        improved_domains=improved_domains,
        verdict=verdict,
        verdict_reason=verdict_reason,
        domains=domain_deltas,
    )
