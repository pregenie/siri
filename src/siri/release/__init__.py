"""Executable Model-Release State Machine with independent evaluation, reproduction & rollback."""

from siri.release.bundle import (
    ArtifactFileDigest,
    ArtifactTreeManifest,
    BundleImportResult,
    BundleIntegrityViolation,
    BundleVerificationResult,
    SignedReleaseBundle,
    attach_signed_candidate,
    attach_signed_evaluation,
    attach_signed_reproduction,
    attach_signed_test_contract,
    compute_artifact_tree_sha256,
    create_signed_proposal_bundle,
    import_verified_bundle_into_controller,
    load_release_bundle,
    save_release_bundle,
    verify_signed_release_bundle,
)
from siri.release.schema import (
    FrozenCandidate,
    FrozenTestContract,
    ReleaseReplayResult,
    ReleaseState,
    ReleaseVerificationReport,
)
from siri.release.state_machine import ReleaseController

__all__ = [
    "ArtifactFileDigest",
    "ArtifactTreeManifest",
    "BundleImportResult",
    "BundleIntegrityViolation",
    "BundleVerificationResult",
    "FrozenCandidate",
    "FrozenTestContract",
    "ReleaseController",
    "ReleaseReplayResult",
    "ReleaseState",
    "ReleaseVerificationReport",
    "SignedReleaseBundle",
    "attach_signed_candidate",
    "attach_signed_evaluation",
    "attach_signed_reproduction",
    "attach_signed_test_contract",
    "compute_artifact_tree_sha256",
    "create_signed_proposal_bundle",
    "import_verified_bundle_into_controller",
    "load_release_bundle",
    "save_release_bundle",
    "verify_signed_release_bundle",
]
