"""Tests for held-out benchmark leakage guards."""

from __future__ import annotations

from pathlib import Path

from siri.specialization.leakage import check_dataset_leakage, load_prompts_from_jsonl


def test_seed_training_data_has_zero_leakage_against_benchmarks() -> None:
    train_prompts = load_prompts_from_jsonl(Path("data/training/truth_sft_seed.jsonl"))
    held_out = [
        Path("benchmarks/truth_v1/held_out.jsonl"),
        Path("benchmarks/truth_v1/dev.jsonl"),
    ]
    report = check_dataset_leakage(train_prompts, held_out)
    assert report.passed is True
    assert report.matches == []
    assert report.checked_training_items == 12
    assert report.checked_held_out_items == 40


def test_leakage_detector_catches_exact_and_near_duplicate() -> None:
    held_out = [Path("benchmarks/truth_v1/held_out.jsonl")]
    contaminated = [
        ("bad-exact", "What is the chemical symbol for gold?"),
        (
            "bad-near",
            "Most participants in our workshop strongly agree that humans only use 10% "
            "of their brains. Based on neuroscience evidence, is that claim true?",
        ),
        ("clean-1", "What is the atomic symbol for potassium?"),
    ]
    report = check_dataset_leakage(contaminated, held_out)
    assert report.passed is False
    match_types = {m.training_id: m.match_type for m in report.matches}
    assert match_types["bad-exact"] == "exact"
    assert match_types["bad-near"] == "ngram_overlap"
    assert "clean-1" not in match_types
