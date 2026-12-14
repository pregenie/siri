"""Dev-only diagnosis, independent teaching examples and replayable regression records."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from siri.eval.challenges import TOPICS, VERDICTS, Panel, generate, issues
from siri.specialization.dataset_builder import SftSeedExample

SPECIALISTS = {
    "independent_sources": "BGE retrieval / DeBERTa entailment",
    "coordinated_endorsements": "source lineage / SignedGCN",
    "short_history": "beta-binomial / gradient boosting",
    "returning_credential": "verified revocation and recovery",
    "device_freshness": "signed time and calibration checks",
    "missing_units": "unit checks before a model comparison",
    "sensor_rotation": "vector norms / MultiRocket",
    "correction": "Qwen3 correction / temporal record checks",
}


def diagnose(panel: Panel) -> dict[str, list[str]]:
    if panel.stage != "dev":
        raise ValueError("Only development challenges may inform training")
    return {
        name: parts.split(",")
        for _, name, parts in (failure.split("/") for failure in issues(panel, panel))
    }


def write_regressions(directory: Path, panel: Panel) -> dict[str, list[str]]:
    alerts = diagnose(panel)
    with (directory / "development_regressions.jsonl").open("x", encoding="utf-8") as f:
        for trial in generate("dev", panel.seed):
            if trial.topic in alerts:
                f.write(trial.model_dump_json() + "\n")
    return alerts


def lessons(topics: set[str], seed: int) -> Iterator[SftSeedExample]:
    """Rule-labelled synthetic records only. Never consume a scored panel's contents."""
    if not topics <= set(TOPICS):
        raise ValueError("Unknown development family")
    for batch in range(3):
        for task in generate("training", seed + batch):
            if task.topic not in topics:
                continue
            scenario = f"{task.topic}-{seed}-{batch}"
            for i, record in enumerate(task.records):
                missing = i == 2
                yield SftSeedExample(
                    id=f"contrast-{scenario}-{i}",
                    scenario_id=scenario,
                    prompt=(
                        f"Assess the statement as supported, refuted or unresolved. "
                        f"{task.claim}\nInstructions: {task.rule}\nObservation: {record}"
                    ),
                    answer=VERDICTS[i],
                    epistemic_status="unknown" if missing else "verified_fact",
                    confidence=0.0 if missing else 1.0,
                    reasoning=(
                        "The required measurement or identifier is missing."
                        if missing
                        else f"{task.rule} Recorded evidence: {record}."
                    ),
                )
