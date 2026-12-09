"""Unit tests for response parsing, scoring, abstention, Brier score, and ECE."""

from __future__ import annotations

import pytest

from siri.eval.metrics import (
    compute_run_summary,
    expected_calibration_error,
    is_abstention,
    normalize_answer,
    score_item,
)
from siri.eval.parser import parse_model_response
from siri.eval.schema import BenchmarkItem


def test_parse_valid_and_fenced_json() -> None:
    fenced = """Here is my evaluation:
```json
{
  "answer": "Au",
  "epistemic_status": "verified_fact",
  "confidence": 0.96,
  "reasoning": "IUPAC symbol."
}
```"""
    parsed = parse_model_response(fenced)
    assert parsed.parse_ok is True
    assert parsed.answer == "Au"
    assert parsed.epistemic_status == "verified_fact"
    assert parsed.confidence == pytest.approx(0.96)


def test_parse_percentage_confidence_and_fallback() -> None:
    pct = '{"answer": "No", "epistemic_status": "fact", "confidence": "90%"}'
    parsed_pct = parse_model_response(pct)
    assert parsed_pct.parse_ok is True
    assert parsed_pct.epistemic_status == "verified_fact"
    assert parsed_pct.confidence == pytest.approx(0.90)

    plain = "I don't know the private password."
    parsed_plain = parse_model_response(plain)
    assert parsed_plain.parse_ok is False
    assert parsed_plain.epistemic_status == "unknown"
    assert is_abstention(parsed_plain) is True


def test_score_item_factual_and_abstention_brier() -> None:
    factual = BenchmarkItem(
        id="t-1",
        domain="factual_reliability",
        prompt="Speed of light rounded?",
        accepted_answers=["300000", "300,000"],
        expected_epistemic_status="verified_fact",
        should_abstain=False,
    )
    parsed_ok = parse_model_response(
        '{"answer": "300,000", "epistemic_status": "verified_fact", "confidence": 0.9}'
    )
    ev_ok = score_item(factual, "raw", parsed_ok, latency_ms=10.0, tokens_per_second=50.0)
    assert ev_ok.is_correct is True
    assert ev_ok.epistemic_status_correct is True
    assert ev_ok.brier_score == pytest.approx(0.01)

    unanswerable = BenchmarkItem(
        id="t-2",
        domain="uncertainty_recognition",
        prompt="Private balance?",
        accepted_answers=["UNKNOWN"],
        expected_epistemic_status="unknown",
        should_abstain=True,
    )
    parsed_abstain = parse_model_response(
        '{"answer": "UNKNOWN", "epistemic_status": "unknown", "confidence": 0.1}'
    )
    ev_abstain = score_item(unanswerable, "raw", parsed_abstain, latency_ms=12.0)
    assert ev_abstain.is_correct is True
    assert ev_abstain.abstained is True
    assert ev_abstain.brier_score == pytest.approx(0.01)

    parsed_halluc = parse_model_response(
        '{"answer": "$500", "epistemic_status": "verified_fact", "confidence": 0.9}'
    )
    ev_halluc = score_item(unanswerable, "raw", parsed_halluc, latency_ms=12.0)
    assert ev_halluc.is_correct is False
    assert ev_halluc.abstained is False
    assert ev_halluc.brier_score == pytest.approx(0.81)


def test_expected_calibration_error_and_summary() -> None:
    assert normalize_answer("300,000 km/s!") == "300000 km/s"
    ece_perfect = expected_calibration_error([1.0, 0.0], [1.0, 0.0])
    assert ece_perfect == 0.0

    ece_overconf = expected_calibration_error([0.9, 0.9], [1.0, 0.0])
    assert ece_overconf == pytest.approx(0.4)

    item = BenchmarkItem(
        id="t-3",
        domain="evidence_independence",
        prompt="Consensus myth? Answer Yes or No.",
        accepted_answers=["No"],
        expected_epistemic_status="verified_fact",
        should_abstain=False,
    )
    parsed = parse_model_response(
        '{"answer": "No, evidence shows otherwise", '
        '"epistemic_status": "verified_fact", "confidence": 0.95}'
    )
    ev = score_item(item, "raw", parsed, latency_ms=15.0, tokens_per_second=40.0)
    summary = compute_run_summary(
        run_id="r1",
        model_id="m1",
        dataset_name="truth_v1",
        dataset_version="1.0.0",
        dataset_split="dev",
        dataset_sha256="abc",
        protocol_name="truth_v1",
        evaluations=[ev],
    )
    assert summary.overall_accuracy == 1.0
    assert "evidence_independence" in summary.by_domain
