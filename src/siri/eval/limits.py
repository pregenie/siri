"""Development diagnostics, never a replacement scorer or a source of training labels."""

from __future__ import annotations

import json
import re

from siri.eval.challenges import ORDERS, VERDICTS, Panel, generate
from siri.feasibility import Outcome, Study
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.provenance import sha256_bytes


def verdict(claim: str, record: str) -> str:
    """Solve only the eight public synthetic templates, using their stated rules."""
    target = int(re.findall(r"\d+", claim)[-1])
    if record.startswith("IDs: "):
        ids = record.removeprefix("IDs: ").split(", ")
        known = len(set(ids) - {"?"})
        if known >= target:
            return "supported"
        return "unresolved" if known + ids.count("?") >= target else "refuted"
    if "?" in record:
        return "unresolved"
    if "Original ID: " in record or "Corrected: " in record:
        yes = int(record.split(": ")[-1]) == target
    elif record.startswith("Age: "):
        yes = int(record.removeprefix("Age: ")) <= target
    elif record.startswith("Volume: "):
        if not record.endswith(" mL"):
            return "unresolved"
        yes = int(record.split()[1]) >= 1000 * target
    elif record.startswith("Axes: "):
        x, y = map(int, record.removeprefix("Axes: ").split(", "))
        yes = x * x + y * y == target * target
    else:
        raise ValueError("Unrecognized test template")
    return "supported" if yes else "refuted"


def choose_letter(prompt: str) -> str:
    """The solver receives only what is displayed, without seed, label or row number."""
    _, claim, record, *rest = prompt.splitlines()
    options = {label: letter for letter, label in (s.split(". ") for s in rest[:3])}
    if set(options) != set(VERDICTS):
        raise ValueError("Unexpected verdict options")
    return options[verdict(claim, record.removeprefix("Record: "))]


def panel_study(
    panel: Panel, baseline: str, *, model_only: InferenceBackend | None = None
) -> Study:
    """Compare evidence handling by record, keeping the six rephrasings together."""
    if panel.stage != "dev":
        raise ValueError("Only development panels can inform a training decision")
    panel.scores()  # check the manifest and completeness
    rows = []
    for trial in generate("dev", panel.seed):
        for i, expected in enumerate(VERDICTS):
            record = trial.records[i]
            observation = f"{trial.rule}\n{trial.claim}\n{record}"
            votes = panel.votes[trial.topic][i * len(ORDERS) : (i + 1) * len(ORDERS)]
            if model_only is None:
                predicted = {
                    order["ABC".index(choose_letter(trial.prompt(i, order)))] for order in ORDERS
                }
                other = predicted.pop() if len(predicted) == 1 else "unstable"
            else:
                # This diagnostic has the same evidence but no answer-order dependence.
                response = model_only.generate(
                    GenerationRequest(
                        model_ref=baseline,
                        system_prompt='Return one JSON object with key "answer" '
                        'and value "supported", "refuted" or "unresolved".',
                        user_prompt=observation,
                        max_tokens=48,
                        seed=panel.seed,
                    )
                )
                try:
                    parsed = json.loads(response.raw_text)
                    other = str(parsed.get("answer")) if isinstance(parsed, dict) else "invalid"
                except json.JSONDecodeError:
                    other = "invalid"
                if other not in VERDICTS:
                    other = "invalid"
            rows.append(
                Outcome(
                    case_id=f"{trial.topic}-{i}",
                    observation=sha256_bytes(observation.encode()),
                    group=trial.topic,
                    acceptable=(expected,),
                    produced=votes[0] if len(set(votes)) == 1 else "unstable",
                    alternative=other,
                    cause="execution" if "invalid" in votes or other == "invalid" else "production",
                    protected_breaches=("false_support",)
                    if expected != "supported" and "supported" in votes
                    else (),
                    alternative_breaches=("false_support",)
                    if expected != "supported" and other == "supported"
                    else (),
                )
            )
    return Study(
        task="evidence-contrast",
        baseline=baseline,
        mode="finite",
        cases=tuple(rows),
        conditions="Single model only, no rule engine"
        if model_only
        else "Printed synthetic records with the stated rules and six answer orders",
        minimum_gain=0.03,
        alternative_method="structured JSON" if model_only else "printed rules",
        diagnostic="Same development evidence with a different verdict interface",
        hypothesis="Adapter training improves stable verdicts without losing valid endorsements.",
        reopen_when="A different model, task, evidence source or output constraint is available.",
    )
