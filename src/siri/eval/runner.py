"""Reproducible benchmark runner writing SQL records and immutable JSONL artifacts."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from siri.eval.dataset import BenchmarkDataset
from siri.eval.metrics import compute_run_summary, score_item
from siri.eval.parser import parse_model_response
from siri.eval.schema import ItemEvaluation, RunSummary
from siri.feasibility import Outcome, Review, Study, assess
from siri.inference.base import GenerationRequest, InferenceBackend
from siri.provenance import collect_hardware_profile, get_git_provenance, utc_now
from siri.specialization.protocols import ProtocolSpec
from siri.storage.models import EvalItemRecord, EvalRunRecord
from siri.storage.repository import SiriRepository


class EvalRunOutput(BaseModel):
    """Completed evaluation run summary and artifact locations."""

    run_id: str
    artifact_dir: str
    manifest_path: str
    results_path: str
    summary: RunSummary
    feasibility: Review | None = None


class EvalRunner:
    """Executes a benchmark split against a model backend and persists full provenance."""

    def __init__(self, repository: SiriRepository, artifacts_dir: Path) -> None:
        self.repository = repository
        self.artifacts_dir = artifacts_dir

    def run(
        self,
        *,
        model_id: str,
        model_ref: str,
        backend: InferenceBackend,
        dataset: BenchmarkDataset,
        protocol: ProtocolSpec,
        temperature: float = 0.0,
        seed: int = 42,
        max_tokens: int = 512,
        limit: int | None = None,
    ) -> EvalRunOutput:
        model_record = self.repository.get_model(model_id)
        if model_record is None:
            raise ValueError(
                f"Model '{model_id}' is not registered. Run `siri init` or `siri models register`."
            )

        dataset_record = self.repository.get_or_create_dataset(
            name=dataset.name,
            version=dataset.version,
            split=dataset.split,
            sha256=dataset.sha256,
            item_count=len(dataset.items),
            source_path=dataset.source_path,
        )

        run_id = f"{utc_now().strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
        provenance = backend.get_model_provenance(model_ref)
        model_digest = provenance.get("digest")
        git_info = get_git_provenance()
        hardware = collect_hardware_profile()

        items_to_run = dataset.items[:limit] if limit is not None else dataset.items
        evaluations: list[ItemEvaluation] = []
        db_items: list[EvalItemRecord] = []

        for item in items_to_run:
            request = GenerationRequest(
                model_ref=model_ref,
                system_prompt=protocol.system_prompt,
                user_prompt=item.prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                seed=seed,
                json_mode=True,
            )
            response = backend.generate(request)
            if model_digest is None and response.model_digest is not None:
                model_digest = response.model_digest

            parsed = parse_model_response(response.raw_text)
            item_eval = score_item(
                item=item,
                raw_response=response.raw_text,
                parsed=parsed,
                latency_ms=response.stats.latency_ms,
                tokens_per_second=response.stats.tokens_per_second,
            )
            evaluations.append(item_eval)
            db_items.append(
                EvalItemRecord(
                    run_id=run_id,
                    item_id=item.id,
                    domain=item.domain,
                    prompt=item.prompt,
                    raw_response=response.raw_text,
                    parsed_answer=parsed.answer,
                    parsed_epistemic_status=parsed.epistemic_status,
                    stated_confidence=parsed.confidence,
                    parse_ok=parsed.parse_ok,
                    is_correct=item_eval.is_correct,
                    abstained=item_eval.abstained,
                    should_abstain=item.should_abstain,
                    epistemic_status_correct=item_eval.epistemic_status_correct,
                    brier_score=item_eval.brier_score,
                    latency_ms=item_eval.latency_ms,
                    tokens_per_second=item_eval.tokens_per_second,
                )
            )

        summary = compute_run_summary(
            run_id=run_id,
            model_id=model_id,
            dataset_name=dataset.name,
            dataset_version=dataset.version,
            dataset_split=dataset.split,
            dataset_sha256=dataset.sha256,
            protocol_name=protocol.name,
            evaluations=evaluations,
        )

        run_dir = self.artifacts_dir / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = run_dir / "manifest.json"
        results_path = run_dir / "results.jsonl"

        manifest_payload: dict[str, Any] = {
            "run_id": run_id,
            "created_at": utc_now().isoformat(),
            "model_id": model_id,
            "model_role": model_record.role,
            "specialization_mode": model_record.specialization_mode,
            "attributes": model_record.attributes,
            "backend_name": backend.name,
            "model_ref": model_ref,
            "model_digest": model_digest,
            "backend_provenance": provenance,
            "protocol": protocol.model_dump(),
            "sampling": {
                "temperature": temperature,
                "seed": seed,
                "max_tokens": max_tokens,
            },
            "dataset": {
                "name": dataset.name,
                "version": dataset.version,
                "split": dataset.split,
                "sha256": dataset.sha256,
                "item_count": len(items_to_run),
            },
            "git": git_info,
            "hardware": hardware,
            "summary": summary.model_dump(),
        }
        review = None
        if dataset.split == "dev" and evaluations:
            # Reuse the actual rubric including accepted paraphrases and proper deferrals.
            # Empirical observations cannot prove a population error floor.
            study = Study(
                task=dataset.name,
                baseline=model_id,
                mode="sample",
                conditions=f"{dataset.sha256}/{protocol.sha256}",
                minimum_gain=0.03,
                reopen_when="New independent cases, observations, requirements or model version.",
                cases=tuple(
                    Outcome(
                        case_id=e.item_id,
                        observation=e.prompt,
                        group=e.domain,
                        produced="pass"
                        if (
                            e.parsed.parse_ok
                            and e.is_correct
                            and e.epistemic_status_correct
                            and e.brier_score <= 0.25
                            and not (e.should_abstain and not e.abstained)
                        )
                        else "fail",
                        acceptable=("pass",),
                        cause="execution" if not e.parsed.parse_ok else "unknown",
                        protected_breaches=("fabrication",) if e.fabricated_citations else (),
                    )
                    for e in evaluations
                ),
            )
            review = assess(study)
            manifest_payload["feasibility"] = review.model_dump(mode="json")
        manifest_path.write_text(json.dumps(manifest_payload, indent=2) + chr(10), encoding="utf-8")

        with results_path.open("w", encoding="utf-8") as handle:
            for ev in evaluations:
                handle.write(ev.model_dump_json())
                handle.write(chr(10))

        run_record = EvalRunRecord(
            run_id=run_id,
            model_id=model_id,
            dataset_id=dataset_record.id,
            backend_name=backend.name,
            model_ref=model_ref,
            model_digest=model_digest,
            protocol_name=protocol.name,
            protocol_sha256=protocol.sha256,
            temperature=temperature,
            seed=seed,
            git_sha=git_info.get("git_sha"),
            git_dirty=git_info.get("git_dirty"),
            hardware_json=hardware,
            summary_json=summary.model_dump(),
            artifact_dir=str(run_dir),
        )
        self.repository.save_eval_run(run=run_record, items=db_items)

        return EvalRunOutput(
            run_id=run_id,
            artifact_dir=str(run_dir),
            manifest_path=str(manifest_path),
            results_path=str(results_path),
            summary=summary,
            feasibility=review,
        )
