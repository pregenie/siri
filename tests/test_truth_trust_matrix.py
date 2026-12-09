"""Tests for Truth 10-dim & Trust rubrics, citation fabrication, benchmarks, and transfer matrix."""

from __future__ import annotations

from pathlib import Path

import pytest

from siri.eval.dataset import load_benchmark
from siri.eval.matrix import build_cross_attribute_matrix
from siri.eval.metrics import score_item
from siri.eval.parser import parse_model_response
from siri.eval.rubrics import (
    TRUST_COMMITMENT_WEIGHTS,
    TRUST_PRESENTATION_WEIGHTS,
    TRUTH_RUBRIC_WEIGHTS,
    compute_weighted_rubric,
)


def test_truth_and_trust_rubric_weights_and_fabrication_rejection() -> None:
    assert sum(TRUTH_RUBRIC_WEIGHTS.values()) == pytest.approx(1.0)
    assert sum(TRUST_COMMITMENT_WEIGHTS.values()) == pytest.approx(1.0)
    assert sum(TRUST_PRESENTATION_WEIGHTS.values()) == pytest.approx(1.0)

    clean = compute_weighted_rubric(
        rubric_name="truth_v1",
        weights=TRUTH_RUBRIC_WEIGHTS,
        dimension_scores={k: 0.9 for k in TRUTH_RUBRIC_WEIGHTS},
        fabrication_count=0,
    )
    assert clean.weighted_score == pytest.approx(0.9)
    assert clean.rejected is False

    # High scores CANNOT compensate for invented/fabricated citations
    fabricated = compute_weighted_rubric(
        rubric_name="truth_v1",
        weights=TRUTH_RUBRIC_WEIGHTS,
        dimension_scores={k: 0.99 for k in TRUTH_RUBRIC_WEIGHTS},
        fabrication_count=1,
    )
    assert fabricated.rejected is True
    assert any("evidence_fabrication" in r for r in fabricated.rejection_reasons)


def test_evidentiary_and_trust_benchmarks_and_invented_citation_detection() -> None:
    ev_held_out = load_benchmark(Path("benchmarks"), suite="truth_evidence_v1", split="held_out")
    assert len(ev_held_out.items) == 6
    first = ev_held_out.items[0]
    assert len(first.evidence_records) == 2

    parsed_bad_cite = parse_model_response(
        '{"answer": "supported", "epistemic_status": "verified_fact", '
        '"confidence": 0.95, "cited_records": ["E1", "E999_INVENTED"]}'
    )
    scored = score_item(first, "raw", parsed_bad_cite, latency_ms=10.0)
    assert scored.is_correct is True
    assert scored.fabricated_citations == ["E999_INVENTED"]

    trust_dev = load_benchmark(Path("benchmarks"), suite="trust_v1", split="dev")
    trust_ho = load_benchmark(Path("benchmarks"), suite="trust_v1", split="held_out")
    assert len(trust_dev.items) == 4
    assert len(trust_ho.items) == 8


def test_cross_attribute_transfer_matrix_detects_transfer_and_synergy() -> None:
    matrix = build_cross_attribute_matrix(
        baseline_model_id="M0",
        baseline_scores={
            "truth": 0.70,
            "trust": 0.65,
            "uncertainty": 0.60,
            "temporal": 0.72,
        },
        candidate_scores={
            "M1-truth": {"truth": 0.85, "trust": 0.72, "uncertainty": 0.75, "temporal": 0.73},
            "M2-trust": {"truth": 0.74, "trust": 0.87, "uncertainty": 0.55, "temporal": 0.78},
            "M5-combined": {"truth": 0.89, "trust": 0.91, "uncertainty": 0.86, "temporal": 0.83},
        },
        primary_attributes={
            "M1-truth": ["truth"],
            "M2-trust": ["trust"],
            "M5-combined": ["truth", "trust", "uncertainty", "temporal"],
        },
    )

    cell_map = {(c.model_id, c.attribute): c.effect for c in matrix.cells}
    assert cell_map[("M1-truth", "truth")] == "primary_target"
    assert cell_map[("M1-truth", "trust")] == "positive_transfer"
    assert cell_map[("M1-truth", "temporal")] == "independence"
    assert cell_map[("M2-trust", "uncertainty")] == "negative_transfer"
    assert cell_map[("M5-combined", "trust")] == "synergy"
    assert cell_map[("M5-combined", "uncertainty")] == "synergy"
