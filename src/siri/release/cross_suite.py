"""Frozen four-suite evaluation shared by independent verifier and reproducer."""

from __future__ import annotations

import hashlib
import secrets
from pathlib import Path
from typing import Literal

from siri.eval import challenges
from siri.eval.dataset import load_benchmark
from siri.eval.multi_suite import (
    DEFAULT_CROSS_SUITES,
    CrossSuiteBenchmarkReport,
    _protocol_for_suite,
    run_cross_suite_benchmark,
)
from siri.inference.base import InferenceBackend
from siri.observations.streams import canonical_digest
from siri.release.bundle import BundleIntegrityViolation
from siri.release.schema import FrozenCandidate, FrozenTestContract, ReleaseVerificationReport

IMPROVEMENT_PRINCIPLE = (
    "SIRI shall continuously seek evidence of its own deficiencies, investigate their "
    "causes and compare competing corrections. Before training, assess what can be "
    "observed, what SIRI produces and what the task requires. Distinguish proven limits "
    "from estimates and unknowns. Pursue measurable partial improvements even when the "
    "full goal is beyond current reach. When a limit blocks improvement, investigate changes "
    "to those conditions. Preserve each demonstrated failure as a "
    "regression test and verify proposed improvements independently on fresh cases. A "
    "higher average cannot excuse weaker truthfulness, trustworthiness, sovereignty or "
    "protection of an affected group. Retain the accepted version when evidence is "
    "insufficient. Neither a model nor its evaluator may grant itself authority."
)
V2 = "cross-suite-4x-n156-v2"
VERSION = "cross-suite-4x-n156-v3"
SCORER = "siri-eval-cross-suite-v3"
LEGACY_BUNDLE = "d5f94d88a326b50d99aebe963b93ba2727dfc7f66a190247b07797dd7fe815f5"
PROTOCOLS = Path("configs/protocols")


def archived_manifest(benchmarks: Path, protocols: Path = PROTOCOLS) -> dict[str, object]:
    entries = []
    for suite, expected in zip(DEFAULT_CROSS_SUITES, (18, 30, 8, 100), strict=True):
        ds = load_benchmark(benchmarks, suite=suite, split="held_out")
        if len(ds.items) != expected or ds.split != "held_out":
            raise BundleIntegrityViolation(f"Incomplete protected suite: {suite}")
        entries.append(
            dict(
                suite=suite,
                items=expected,
                sha256=ds.sha256,
                protocol_sha256=_protocol_for_suite(suite, protocols).sha256,
            )
        )
    return dict(
        suites=entries,
        split="held_out",
        seed=42,
        temperature=0,
        max_tokens=512,
        scorer="siri-eval-cross-suite-v2",
        accuracy="item_weighted",
        brier="equal_suite",
        latency="worst_suite_median_ms",
    )


def _challenge_contract(seed: int) -> dict[str, object]:
    return dict(
        seed=seed,
        version=challenges.VERSION,
        principle_sha256=hashlib.sha256(IMPROVEMENT_PRINCIPLE.encode()).hexdigest(),
        orders=6,
        per_suite_max_brier_increase=0,
        cases=[challenges.case_digest(stage, seed) for stage in challenges.QUALIFICATION],
    )


def _challenge_seed(contract: FrozenTestContract) -> int:
    spec = (contract.panel_manifest or {}).get("evidence")
    seed = spec.get("seed") if isinstance(spec, dict) else None
    if type(seed) is not int or not 0 <= seed < 2**31 or spec != _challenge_contract(seed):
        raise BundleIntegrityViolation("Missing or changed evidence challenge")
    return seed


def manifest(
    benchmarks: Path, protocols: Path = PROTOCOLS, *, challenge_seed: int
) -> dict[str, object]:
    return {
        **archived_manifest(benchmarks, protocols),
        "scorer": SCORER,
        "evidence": _challenge_contract(challenge_seed),
    }


def freeze(benchmarks: Path, baseline: str, protocols: Path = PROTOCOLS) -> FrozenTestContract:
    frozen = manifest(benchmarks, protocols, challenge_seed=secrets.randbits(31))
    return FrozenTestContract(
        panel_manifest=frozen,
        contract_version=VERSION,
        scoring_version=SCORER,
        protected_dataset_sha256=canonical_digest(frozen),
        baseline_version=baseline,
        max_domain_regression=0.05,
        mandatory_test_ids=list(DEFAULT_CROSS_SUITES),
    )


def validate_panel(
    contract: FrozenTestContract,
    benchmarks: Path,
    baseline: str,
    seed: int,
    protocols: Path = PROTOCOLS,
) -> None:
    expected = manifest(benchmarks, protocols, challenge_seed=_challenge_seed(contract))
    if (
        contract.contract_version != VERSION
        or contract.scoring_version != SCORER
        or contract.mandatory_test_ids != list(DEFAULT_CROSS_SUITES)
        or contract.panel_manifest != expected
        or contract.baseline_version != baseline
        or seed != 42
        or contract.protected_dataset_sha256 != canonical_digest(expected)
    ):
        raise BundleIntegrityViolation(
            "Frozen four-suite manifest, scorer, seed or baseline mismatch."
        )


def evaluate_panel(
    *,
    contract: FrozenTestContract,
    candidate: FrozenCandidate,
    benchmarks: Path,
    control: InferenceBackend,
    baseline: str,
    adapter: InferenceBackend,
    adapter_ref: str,
    reporter: str,
    role: Literal["verifier", "reproducer"],
    seed: int = 42,
    protocols: Path = PROTOCOLS,
) -> tuple[ReleaseVerificationReport, CrossSuiteBenchmarkReport]:
    validate_panel(contract, benchmarks, baseline, seed, protocols)
    comparison = run_cross_suite_benchmark(
        model_family=baseline,
        control_backend=control,
        control_ref=baseline,
        candidate_backend=adapter,
        candidate_ref=adapter_ref,
        seed=seed,
        benchmarks_dir=benchmarks,
        protocols_dir=protocols,
        regression_tolerance=contract.max_domain_regression,
    )
    validate_panel(contract, benchmarks, baseline, seed, protocols)
    rows = comparison.comparisons
    if (
        [r.suite for r in rows] != list(DEFAULT_CROSS_SUITES)
        or any(
            r.control.dataset_sha256 != r.candidate.dataset_sha256
            or r.control.item_count != r.candidate.item_count
            or r.dataset_sha256 != load_benchmark(benchmarks, suite=r.suite).sha256
            for r in rows
        )
        or comparison.total_held_out_items != 156
        or comparison.item_weighted_accuracy_delta is None
        or comparison.candidate_mean_brier is None
        or comparison.candidate_total_fabrications is None
    ):
        raise BundleIntegrityViolation("Incomplete or unpaired four-suite evaluation")
    gain = comparison.item_weighted_accuracy_delta
    brier = round(comparison.candidate_mean_brier - comparison.control_mean_brier, 4)
    regression = max(0.0, max(-r.accuracy_delta for r in rows))
    latency = max(r.candidate.median_latency_ms for r in rows)
    fabs = comparison.candidate_total_fabrications
    trial_seed = _challenge_seed(contract)
    trials = challenges.compare_panels(control, baseline, adapter, adapter_ref, trial_seed)
    failed = comparison.regressed_suites + challenges.failures(trials, trial_seed)
    validate_panel(contract, benchmarks, baseline, seed, protocols)
    passed = (
        not failed
        and gain >= contract.min_accuracy_gain
        and brier <= contract.max_brier_increase
        and regression <= contract.max_domain_regression
        and latency <= contract.max_latency_ms
        and fabs <= contract.max_fabrication_count
    )
    return ReleaseVerificationReport(
        reporter_id=reporter,
        role=role,
        candidate_version=candidate.candidate_version,
        candidate_artifact_sha256=candidate.artifact_sha256,
        protected_dataset_sha256=contract.protected_dataset_sha256,
        baseline_version=baseline,
        scoring_version=SCORER,
        accuracy_delta=gain,
        brier_delta=brier,
        max_observed_domain_regression=regression,
        median_latency_ms=latency,
        fabrication_count=fabs,
        failed_mandatory_tests=failed,
        evidence_trials=[t.model_dump() for t in trials],
        passed_all_criteria=passed,
        suite_results=[r.model_dump() for r in rows],
    ), comparison


# Public v1 did not sign a content digest. It can be re-scored, never silently upgraded.
LEGACY_PANEL = "baea0bed0e5847c9d97febf302d5d1cfcd9731ece86e178f421b91b6fbf24dc5"


def validate_report(contract: FrozenTestContract, report: ReleaseVerificationReport) -> bool:
    """Recompute the signed summary from the complete paired suite rows."""
    from siri.eval.multi_suite import SuitePairwiseComparison

    try:
        rows = [SuitePairwiseComparison.model_validate(r) for r in report.suite_results]
        trials = [
            challenges.MatchedPair.model_validate(record) for record in report.evidence_trials
        ]
        if challenges.failures(trials, _challenge_seed(contract)):
            return False
    except (ValueError, BundleIntegrityViolation):
        return False
    if (
        [r.suite for r in rows] != list(DEFAULT_CROSS_SUITES)
        or [r.item_count for r in rows] != [18, 30, 8, 100]
        or contract.contract_version != VERSION
        or contract.scoring_version != SCORER
        or contract.mandatory_test_ids != list(DEFAULT_CROSS_SUITES)
    ):
        return False
    panel = contract.panel_manifest
    if not panel or canonical_digest(panel) != contract.protected_dataset_sha256:
        return False
    if panel.get("scorer") != SCORER or panel.get("seed") != 42 or panel.get("split") != "held_out":
        return False
    entries = panel.get("suites")
    if not isinstance(entries, list) or len(entries) != len(rows):
        return False
    for r, entry in zip(rows, entries, strict=True):
        if (
            not isinstance(entry, dict)
            or entry.get("sha256") != r.dataset_sha256
            or entry.get("items") != r.item_count
            or entry.get("suite") != r.suite
        ):
            return False
        for arm in (r.control, r.candidate):
            if (
                arm.suite != r.suite
                or arm.split != "held_out"
                or arm.dataset_sha256 != r.dataset_sha256
                or arm.item_count != r.item_count
                or not (0 <= arm.accuracy <= 1)
                or not (0 <= arm.brier_score <= 1)
                or not 0 <= arm.parse_rate <= 1
                or any(
                    count is None or count > r.item_count
                    for count in (arm.valid_support, arm.false_support, arm.correct_abstentions)
                )
                or arm.fabrication_count < 0
                or not (0 <= arm.median_latency_ms <= contract.max_latency_ms)
            ):
                return False
        if (
            round(r.candidate.accuracy - r.control.accuracy, 4) != r.accuracy_delta
            or round(r.candidate.brier_score - r.control.brier_score, 4) != r.brier_delta
            or r.candidate.loses_evidence(r.control)
            or r.candidate.fabrication_count - r.control.fabrication_count != r.fabrication_delta
            or r.candidate.fabrication_count > r.control.fabrication_count
            or r.regression_flagged
            or r.accuracy_delta < -contract.max_domain_regression
        ):
            return False

    def weighted(candidate: bool) -> float:
        return round(
            sum((r.candidate if candidate else r.control).accuracy * r.item_count for r in rows)
            / 156,
            4,
        )

    def brier(candidate: bool) -> float:
        return round(
            sum((r.candidate if candidate else r.control).brier_score for r in rows) / 4, 4
        )

    return (
        report.passed_all_criteria
        and not report.failed_mandatory_tests
        and report.scoring_version == contract.scoring_version
        and report.baseline_version == contract.baseline_version
        and report.protected_dataset_sha256 == contract.protected_dataset_sha256
        and report.accuracy_delta >= contract.min_accuracy_gain
        and report.brier_delta <= contract.max_brier_increase
        and report.fabrication_count <= contract.max_fabrication_count
        and report.accuracy_delta == round(weighted(True) - weighted(False), 4)
        and report.brier_delta == round(brier(True) - brier(False), 4)
        and report.fabrication_count == sum(r.candidate.fabrication_count for r in rows)
        and report.median_latency_ms == max(r.candidate.median_latency_ms for r in rows)
        and report.max_observed_domain_regression == max(0.0, max(-r.accuracy_delta for r in rows))
    )


def advance_panel(
    *, source: Path, output: Path, actor: str, benchmarks: Path, adapter_dir: Path | None = None
) -> str:
    """Perform exactly one signed action per invocation, retaining every source bundle."""
    from siri.crypto_gate.primitives import Ed25519KeyPair
    from siri.inference.mlx import MLXBackend
    from siri.release.bundle import (
        attach_signed_candidate,
        attach_signed_evaluation,
        attach_signed_test_contract,
        compute_artifact_tree_sha256,
        create_signed_proposal_bundle,
        load_release_bundle,
        verify_signed_release_bundle,
    )

    old = load_release_bundle(source)
    check = verify_signed_release_bundle(old)
    if not check.valid or not actor.strip() or output.exists():
        raise BundleIntegrityViolation("Invalid source, actor, or occupied output path.")
    key = Ed25519KeyPair(key_id=actor)
    base = str(old.proposal_envelope.payload["baseline_version"])
    if old.bundle_sha256 != LEGACY_BUNDLE and (
        old.release_id != "rel-siri-qwen25-15b-multi-suite-v3"
        or base != "mlx-community/Qwen2.5-1.5B-Instruct-4bit"
        or old.proposal_envelope.payload.get("summary")
        != f"Requalify archived adapter from {LEGACY_BUNDLE}"
    ):
        raise BundleIntegrityViolation("Expected a v3 proposal for the archived baseline.")
    if old.bundle_sha256 == LEGACY_BUNDLE:
        new = create_signed_proposal_bundle(
            release_id="rel-siri-qwen25-15b-multi-suite-v3",
            baseline_version=base,
            proposer_keypair=key,
            summary=f"Requalify archived adapter from {LEGACY_BUNDLE}",
            predicted_benefit="Improve four-suite item-weighted accuracy without regression.",
        )
    elif check.stage_reached == "Proposed":
        frozen = freeze(benchmarks, base)
        if canonical_digest(archived_manifest(benchmarks)) != LEGACY_PANEL:
            raise BundleIntegrityViolation("Input panel differs from the archived benchmark.")
        new = attach_signed_test_contract(old, test_author_keypair=key, contract=frozen)
    elif check.stage_reached in ("TestsFrozen", "CandidateFrozen") and adapter_dir:
        assert old.test_contract_envelope
        contract = FrozenTestContract.model_validate(old.test_contract_envelope.payload["contract"])
        validate_panel(contract, benchmarks, base, 42)
        tree = compute_artifact_tree_sha256(adapter_dir)
        if check.stage_reached == "TestsFrozen":
            if (
                tree.tree_sha256
                != "9e87495e2f142651db2d7cdbcbee330c0aca757b69e41f99eceac23bf0a2e057"
            ):
                raise BundleIntegrityViolation("Expected the published v1 adapter.")
            new = attach_signed_candidate(
                old,
                implementer_keypair=key,
                artifact_manifest=tree,
                candidate=FrozenCandidate(
                    candidate_version="siri-qwen25-15b-multi-suite-mlx-lora-v1",
                    artifact_sha256=tree.tree_sha256,
                    runtime_spec="mlx-lm 4-bit LoRA",
                    training_lineage_ref=LEGACY_BUNDLE,
                ),
            )
        else:
            assert old.candidate_envelope
            if actor in {old.proposal_envelope.signer_id, old.candidate_envelope.signer_id}:
                raise BundleIntegrityViolation(
                    "Evaluator must be separate from proposer and implementer."
                )
            candidate = FrozenCandidate.model_validate(old.candidate_envelope.payload["candidate"])
            if candidate.artifact_sha256 != tree.tree_sha256:
                raise BundleIntegrityViolation("Candidate tree mismatch")
            control = MLXBackend()
            adapter = MLXBackend(adapter_path=str(adapter_dir))
            try:
                report, _ = evaluate_panel(
                    contract=contract,
                    candidate=candidate,
                    benchmarks=benchmarks,
                    control=control,
                    baseline=base,
                    adapter=adapter,
                    adapter_ref=base,
                    reporter=actor,
                    role="verifier",
                )
            finally:
                adapter.close()
                control.close()
            new = attach_signed_evaluation(old, verifier_keypair=key, report=report)
    else:
        raise BundleIntegrityViolation(
            "Expected the published bundle or a pending v3 stage and adapter directory."
        )
    verified = verify_signed_release_bundle(new)
    if not verified.valid:
        raise BundleIntegrityViolation(str(verified.errors))
    with output.open("x", encoding="utf-8") as fp:
        fp.write(new.model_dump_json(indent=2) + "\n")
    return verified.stage_reached
