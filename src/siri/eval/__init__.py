"""Evaluation harness for SIRI Milestone 1: Truth, Calibration & Uncertainty."""

from siri.eval.compare import ComparisonReport, DomainDelta, compare_runs
from siri.eval.dataset import BenchmarkDataset, load_benchmark
from siri.eval.matrix import AttributeMatrixReport, MatrixCell, build_cross_attribute_matrix
from siri.eval.metrics import (
    compute_run_summary,
    expected_calibration_error,
    is_abstention,
    normalize_answer,
    score_item,
)
from siri.eval.parser import parse_model_response
from siri.eval.rubrics import (
    TRUST_COMMITMENT_WEIGHTS,
    TRUST_PRESENTATION_WEIGHTS,
    TRUTH_RUBRIC_WEIGHTS,
    WeightedRubricReport,
    compute_weighted_rubric,
    detect_fabricated_citations,
)
from siri.eval.runner import EvalRunner, EvalRunOutput
from siri.eval.schema import (
    BenchmarkItem,
    Domain,
    DomainMetrics,
    EpistemicStatus,
    EvidenceRecordRef,
    ItemEvaluation,
    ParsedResponse,
    RunSummary,
)

__all__ = [
    "AttributeMatrixReport",
    "BenchmarkDataset",
    "BenchmarkItem",
    "ComparisonReport",
    "Domain",
    "DomainDelta",
    "DomainMetrics",
    "EpistemicStatus",
    "EvalRunOutput",
    "EvalRunner",
    "EvidenceRecordRef",
    "ItemEvaluation",
    "MatrixCell",
    "ParsedResponse",
    "RunSummary",
    "TRUST_COMMITMENT_WEIGHTS",
    "TRUST_PRESENTATION_WEIGHTS",
    "TRUTH_RUBRIC_WEIGHTS",
    "WeightedRubricReport",
    "build_cross_attribute_matrix",
    "compare_runs",
    "compute_run_summary",
    "compute_weighted_rubric",
    "detect_fabricated_citations",
    "expected_calibration_error",
    "is_abstention",
    "load_benchmark",
    "normalize_answer",
    "parse_model_response",
    "score_item",
]
