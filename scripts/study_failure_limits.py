"""Offline examples for SIRI_SYSTEM_FAILURE_LIMITS.md. Never loads or trains a model."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from fractions import Fraction
from math import comb, fsum
from pathlib import Path

from siri.eval.challenges import ORDERS, VERDICTS, Panel, Stage, generate
from siri.eval.limits import choose_letter

ARCHIVE_SEED = 1863426716
STAGES: tuple[Stage, ...] = ("qualification", "confirmation")


def replay(batches: Iterable[tuple[Stage, int]]) -> dict[str, int]:
    """Mask the record only for the separate task of predicting the hidden full verdict."""
    hidden: dict[str, Counter[str]] = defaultdict(Counter)
    correct = total = records = 0
    for stage, seed in batches:
        for trial in generate(stage, seed):
            for i, expected in enumerate(VERDICTS):
                records += 1
                for order in ORDERS:
                    prompt = trial.prompt(i, order)
                    correct += order["ABC".index(choose_letter(prompt))] == expected
                    total += 1
                    masked = re.sub(r"(?m)^Record: .+$", "Record: [withheld]", prompt)
                    hidden[masked][expected] += 1
    # Any one answer per indistinguishable prompt can cover at most its largest class.
    best_hidden = sum(max(counts.values()) for counts in hidden.values())
    if not total or best_hidden * 3 != total or correct != total:
        raise ValueError("Recheck the template rules or the masking assumption")
    return {
        "records": records,
        "presentations": total,
        "visible_rule_errors": total - correct,
        "hidden_record_minimum_errors_for_original_verdict": total - best_hidden,
    }


def archived_counts(path: Path) -> dict[str, int]:
    """Recompute scores and verify case hashes against the current generator."""
    trials = json.loads(path.read_text(encoding="utf-8"))["trials"]
    result: Counter[str] = Counter()
    for stage, trial in zip(STAGES, trials, strict=True):
        for role in ("control", "candidate"):
            panel = Panel.model_validate(trial[role])
            if (panel.stage, panel.seed) != (stage, ARCHIVE_SEED):
                raise ValueError("Expected the archived four-step comparison")
            for score in panel.scores().values():
                result[role + "_correct"] += score.correct
                result[role + "_false_support"] += score.false_support
    return dict(result)


def report_example() -> dict[str, str]:
    """A constructed joint distribution, with no assumptions about actual SIRI users."""
    # Each world requires a forecast of on-time delivery and a compatible report format.
    worlds = {
        ("on time", "table"): 56,
        ("on time", "prose"): 24,
        ("late", "table"): 14,
        ("late", "prose"): 6,
    }
    total = sum(worlds.values())
    p = Fraction(sum(w for (y, _), w in worlds.items() if y == "on time"), total)
    # In the second condition, a single combined output satisfies either preference.
    one_format = tuple((y, {f}) for y, f in worlds)
    both_formats = tuple((y, {"table", "prose"}) for y in ("on time", "late"))

    def miss(plans: tuple[tuple[str, set[str]], ...]) -> Fraction:
        best = max(
            sum(w for (y, f), w in worlds.items() if y == forecast and f in formats)
            for forecast, formats in plans
        )
        return 1 - Fraction(best, total)

    return {
        "one_format_minimum_joint_failure": str(miss(one_format)),
        "both_formats_accepted_minimum_joint_failure": str(miss(both_formats)),
        "minimum_expected_binary_brier": str(p * (1 - p)),
    }


def sampling_example() -> dict[str, float]:
    """Illustration only. Exactly 80 of 100 independent, identically informed cases."""

    def lower(k: int) -> float:
        # Invert the binomial upper tail at 2.5% for this fixed sample size.
        lo, hi = 0.0, 1.0
        for _ in range(55):
            p = (lo + hi) / 2
            tail = fsum(comb(100, i) * p**i * (1 - p) ** (100 - i) for i in range(k, 101))
            if tail < 0.025:
                lo = p
            else:
                hi = p
        return lo

    left, right = lower(80), 1 - lower(20)
    if left <= 0.5:
        raise ValueError("The entire example interval must favor the same outcome")
    return {
        "probability_lower": left,
        "probability_upper": right,
        "minimum_error_lower": 1 - right,
        "minimum_error_upper": 1 - left,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparison", type=Path, help="Optional local four-step comparison.json")
    args = parser.parse_args()
    result = {
        "synthetic_archive_prompts": replay((stage, ARCHIVE_SEED) for stage in STAGES),
        "synthetic_development_prompts": replay(("dev", i) for i in range(100)),
        "hypothetical_report": report_example(),
        "hypothetical_binomial_95_percent": sampling_example(),
    }
    if args.comparison:
        result["archived_model_votes"] = archived_counts(args.comparison)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
