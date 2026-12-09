"""Conformance tests for Model-Release State Machine (Fixtures 6 & 7 + independence)."""

from __future__ import annotations

from pathlib import Path

import pytest

from siri.release.schema import (
    FrozenCandidate,
    FrozenTestContract,
    ReleaseVerificationReport,
)
from siri.release.state_machine import ReleaseController


def _contract() -> FrozenTestContract:
    return FrozenTestContract(
        contract_version="1.0",
        protected_dataset_sha256="sha256-protected-truth-v1",
        scoring_version="scorer-1.0",
        baseline_version="gemma4-e2b-v0",
        min_accuracy_gain=0.05,
        max_brier_increase=0.0,
        max_domain_regression=0.01,
        max_latency_ms=2000.0,
        max_fabrication_count=0,
        mandatory_test_ids=["abstention_gate", "zero_fabrication"],
    )


def _candidate(version: str = "gemma4-e2b-v1") -> FrozenCandidate:
    return FrozenCandidate(
        candidate_version=version,
        artifact_sha256=f"sha256-{version}",
        runtime_spec="ollama:gemma4:e2b+truth_lora",
    )


def test_fixture_6_failed_mandatory_test_fabrication_and_missing_reproduction(
    tmp_path: Path,
) -> None:
    """Fixture 6: Failing mandatory test or fabrication retains baseline; missing reproduction
    blocks promotion; proposer cannot freeze tests or self-verify."""
    ctrl = ReleaseController(f"sqlite:///{tmp_path / 'rel6.db'}")
    ctrl.propose_change(
        release_id="rel-fail-1",
        baseline_version="gemma4-e2b-v0",
        proposer_id="ai-proposer",
        summary="Protocol refinement",
        predicted_benefit="+10% abstention",
    )

    # Access rule: proposer cannot freeze protected tests
    with pytest.raises(PermissionError, match="Test independence violation"):
        ctrl.freeze_tests(
            release_id="rel-fail-1", test_author_id="ai-proposer", contract=_contract()
        )

    ctrl.freeze_tests(
        release_id="rel-fail-1", test_author_id="independent-author", contract=_contract()
    )
    ctrl.freeze_candidate(
        release_id="rel-fail-1", implementer_id="implementer-1", candidate=_candidate()
    )

    # Proposer cannot self-verify
    with pytest.raises(PermissionError, match="proposer cannot serve as independent verifier"):
        ctrl.submit_evaluation(
            release_id="rel-fail-1",
            report=ReleaseVerificationReport(
                reporter_id="ai-proposer",
                role="verifier",
                candidate_version="gemma4-e2b-v1",
                candidate_artifact_sha256="sha256-gemma4-e2b-v1",
                baseline_version="gemma4-e2b-v0",
                protected_dataset_sha256="sha256-protected-truth-v1",
                scoring_version="scorer-1.0",
                accuracy_delta=0.12,
                brier_delta=-0.08,
                max_observed_domain_regression=0.0,
                median_latency_ms=300.0,
            ),
        )

    # Candidate reports accuracy gain BUT fails mandatory test & fabricates a citation
    rec = ctrl.submit_evaluation(
        release_id="rel-fail-1",
        report=ReleaseVerificationReport(
            reporter_id="verifier-a",
            role="verifier",
            candidate_version="gemma4-e2b-v1",
            candidate_artifact_sha256="sha256-gemma4-e2b-v1",
            baseline_version="gemma4-e2b-v0",
            protected_dataset_sha256="sha256-protected-truth-v1",
            scoring_version="scorer-1.0",
            accuracy_delta=0.15,
            brier_delta=-0.05,
            max_observed_domain_regression=0.0,
            median_latency_ms=300.0,
            fabrication_count=1,
            failed_mandatory_tests=["zero_fabrication"],
            passed_all_criteria=False,
        ),
    )
    assert rec.state == "RetainedBaseline"

    # Promotion MUST be blocked even if someone attempts to promote it
    with pytest.raises(PermissionError, match="Promotion blocked"):
        ctrl.promote(release_id="rel-fail-1", reviewer_id="owner", rationale="Try bypass")

    baseline = ctrl.get_accepted_baseline()
    assert baseline is not None
    assert baseline.current_version == "gemma4-e2b-v0"

    # Second proposal passes verifier, but missing reproduction still blocks promotion
    ctrl.propose_change(
        release_id="rel-no-repro",
        baseline_version="gemma4-e2b-v0",
        proposer_id="ai-proposer",
        summary="Clean candidate",
        predicted_benefit="+10%",
    )
    ctrl.freeze_tests(
        release_id="rel-no-repro", test_author_id="independent-author", contract=_contract()
    )
    ctrl.freeze_candidate(
        release_id="rel-no-repro", implementer_id="implementer-1", candidate=_candidate("v2")
    )
    rec2 = ctrl.submit_evaluation(
        release_id="rel-no-repro",
        report=ReleaseVerificationReport(
            reporter_id="verifier-a",
            role="verifier",
            candidate_version="v2",
            candidate_artifact_sha256="sha256-v2",
            baseline_version="gemma4-e2b-v0",
            protected_dataset_sha256="sha256-protected-truth-v1",
            scoring_version="scorer-1.0",
            accuracy_delta=0.12,
            brier_delta=-0.08,
            max_observed_domain_regression=0.0,
            median_latency_ms=250.0,
        ),
    )
    assert rec2.state == "Evaluated"
    with pytest.raises(PermissionError, match="Promotion blocked"):
        ctrl.promote(release_id="rel-no-repro", reviewer_id="owner", rationale="Skip repro")


def test_fixture_7_conforming_promotion_replay_and_rollback(tmp_path: Path) -> None:
    """Fixture 7: Conforming candidate + two independent matching reports + human approval
    promotes exactly once; replay reconstructs decision; rollback restores previous baseline."""
    ctrl = ReleaseController(f"sqlite:///{tmp_path / 'rel7.db'}")
    ctrl.propose_change(
        release_id="rel-good-1",
        baseline_version="gemma4-e2b-v0",
        proposer_id="ai-proposer",
        summary="Verified truth adapter",
        predicted_benefit="+12% accuracy, -0.10 Brier",
    )
    ctrl.freeze_tests(
        release_id="rel-good-1", test_author_id="author-indep", contract=_contract()
    )
    ctrl.freeze_candidate(
        release_id="rel-good-1", implementer_id="impl-1", candidate=_candidate("gemma4-e2b-v1")
    )

    ctrl.submit_evaluation(
        release_id="rel-good-1",
        report=ReleaseVerificationReport(
            reporter_id="verifier-1",
            role="verifier",
            candidate_version="gemma4-e2b-v1",
            candidate_artifact_sha256="sha256-gemma4-e2b-v1",
            baseline_version="gemma4-e2b-v0",
            protected_dataset_sha256="sha256-protected-truth-v1",
            scoring_version="scorer-1.0",
            accuracy_delta=0.12,
            brier_delta=-0.10,
            max_observed_domain_regression=0.0,
            median_latency_ms=320.0,
        ),
    )

    # Same verifier cannot double as separate reproducer
    with pytest.raises(PermissionError, match="distinct from proposer & verifier"):
        ctrl.submit_reproduction(
            release_id="rel-good-1",
            report=ReleaseVerificationReport(
                reporter_id="verifier-1",
                role="reproducer",
                candidate_version="gemma4-e2b-v1",
                candidate_artifact_sha256="sha256-gemma4-e2b-v1",
                baseline_version="gemma4-e2b-v0",
                protected_dataset_sha256="sha256-protected-truth-v1",
                scoring_version="scorer-1.0",
                accuracy_delta=0.12,
                brier_delta=-0.10,
                max_observed_domain_regression=0.0,
                median_latency_ms=325.0,
            ),
        )

    rec_repro = ctrl.submit_reproduction(
        release_id="rel-good-1",
        report=ReleaseVerificationReport(
            reporter_id="reproducer-2",
            role="reproducer",
            candidate_version="gemma4-e2b-v1",
            candidate_artifact_sha256="sha256-gemma4-e2b-v1",
            baseline_version="gemma4-e2b-v0",
            protected_dataset_sha256="sha256-protected-truth-v1",
            scoring_version="scorer-1.0",
            accuracy_delta=0.115,
            brier_delta=-0.095,
            max_observed_domain_regression=0.0,
            median_latency_ms=330.0,
        ),
    )
    assert rec_repro.state == "Reproduced"

    baseline = ctrl.promote(
        release_id="rel-good-1",
        reviewer_id="human-owner",
        rationale="Both independent reports matched within tolerance.",
    )
    assert baseline.current_version == "gemma4-e2b-v1"
    assert baseline.previous_version == "gemma4-e2b-v0"
    assert baseline.promotion_count == 1

    # Cannot promote the same release twice (changes baseline exactly once)
    with pytest.raises(ValueError, match="already promoted"):
        ctrl.promote(release_id="rel-good-1", reviewer_id="human-owner", rationale="Duplicate")

    # Deterministic replay matches stored state
    replay = ctrl.replay("rel-good-1")
    assert replay.consistent is True
    assert replay.replayed_state == "Promoted"

    # Rollback restores previous baseline cleanly
    rolled = ctrl.rollback(reviewer_id="human-owner", rationale="Demonstrated rollback check")
    assert rolled.current_version == "gemma4-e2b-v0"
    assert ctrl.replay("rel-good-1").replayed_state == "RolledBack"
