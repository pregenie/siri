"""Owner-attached paired inference worker. Does not pull checkpoints or approve releases."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from siri.eval.challenges import compare_panels
from siri.inference.base import InferenceBackend
from siri.observations.streams import canonical_digest
from siri.research.daemon import ExperimentEvidenceReceipt, evidence_input, evidence_result
from siri.research.schema import ResearchDecisionRecord


@dataclass(frozen=True)
class EvidenceWorker:
    control: InferenceBackend
    control_ref: str
    candidate: InferenceBackend
    candidate_ref: str
    output: Path

    def __call__(self, decision: ResearchDecisionRecord) -> ExperimentEvidenceReceipt | None:
        if not decision.problem_id.startswith("evidence-"):
            return None
        started = time.monotonic()
        limits = decision.resource_ceilings
        deadline = started + min(limits.max_elapsed_seconds, limits.max_device_hours * 3600)
        identity = canonical_digest(decision.decision_id)
        pairs = compare_panels(
            self.control,
            self.control_ref,
            self.candidate,
            self.candidate_ref,
            int(identity[:7], 16),
            deadline=deadline,
        )
        rows = [pair.model_dump() for pair in pairs]
        baseline, candidate, negative = evidence_result(decision, rows)
        receipt = ExperimentEvidenceReceipt(
            experiment_id=decision.problem_id,
            decision_id=decision.decision_id,
            input_sha256=evidence_input(decision, self.control_ref, self.candidate_ref),
            output_sha256=canonical_digest(rows),
            worker_receipt_id=identity,
            spent_hours=(time.monotonic() - started) / 3600,
            baseline_version=self.control_ref,
            candidate_version=self.candidate_ref,
            baseline_accuracy=baseline,
            candidate_accuracy=candidate,
            per_case_outcomes=rows,
            decisive_negative=negative,
        )
        self.output.mkdir(exist_ok=True, parents=True)
        with (self.output / (identity + ".json")).open("x", encoding="utf-8") as f:
            f.write(receipt.model_dump_json(indent=2))
        return receipt
