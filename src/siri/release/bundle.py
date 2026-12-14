"""Ed25519-signed cross-owner Release & Reproduction Bundles (SIRI Alpha 1 Period 4).

Enables two or more separately owned SIRI nodes to exchange, verify, co-sign, and replay
model-release proposals (including MLX/PEFT LoRA adapter directories) without trusting any
central server:
- Deterministic SHA-256 hashing over single artifact files or full adapter directories
- Independent Ed25519 SignedEnvelopes for proposer, test author, implementer, verifier,
  and separately controlled reproducer
- Mechanical enforcement of BOTH actor-ID independence AND Ed25519 public-key independence
  (preventing one keypair from impersonating multiple independent roles)
- Idempotent import into ReleaseController with optional proof-gated auto-evolution and
  preserved one-step local rollback
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    SignedEnvelope,
    canonical_json_bytes,
    verify_signed_envelope,
)
from siri.provenance import sha256_bytes, utc_now
from siri.release.schema import (
    FrozenCandidate,
    FrozenTestContract,
    ReleaseReplayResult,
    ReleaseVerificationReport,
)
from siri.release.state_machine import ReleaseController


class BundleIntegrityViolation(PermissionError):
    """Raised when a signed release bundle fails signature, hash, or key-independence checks."""


class ArtifactFileDigest(BaseModel):
    """Deterministic multi-hash digest entry for one file inside a candidate artifact tree."""

    relative_path: str
    size_bytes: int
    sha256: str
    sha3_256: str | None = None
    blake2b_256: str | None = None


class ArtifactTreeManifest(BaseModel):
    """Content-addressed multi-hash manifest (SHA-256 + SHA3-256 + BLAKE2b-256) of an artifact."""

    root_name: str
    file_count: int
    total_bytes: int
    files: list[ArtifactFileDigest] = Field(default_factory=list)
    tree_sha256: str
    tree_sha3_256: str | None = None
    tree_blake2b_256: str | None = None


def compute_artifact_tree_sha256(path: Path) -> ArtifactTreeManifest:
    """Compute a deterministic 3-family multi-hash manifest over a file or directory tree."""
    if not path.exists():
        raise FileNotFoundError(f"Candidate artifact path not found: {path}")

    from siri.crypto_gate.post_quantum import compute_multihash_bytes, compute_multihash_file

    entries: list[ArtifactFileDigest] = []
    if path.is_file():
        mh = compute_multihash_file(path)
        entries.append(
            ArtifactFileDigest(
                relative_path=path.name,
                size_bytes=path.stat().st_size,
                sha256=mh.sha256,
                sha3_256=mh.sha3_256,
                blake2b_256=mh.blake2b_256,
            )
        )
    else:
        for child in sorted(p for p in path.rglob("*") if p.is_file()):
            rel = child.relative_to(path).as_posix()
            mh = compute_multihash_file(child)
            entries.append(
                ArtifactFileDigest(
                    relative_path=rel,
                    size_bytes=child.stat().st_size,
                    sha256=mh.sha256,
                    sha3_256=mh.sha3_256,
                    blake2b_256=mh.blake2b_256,
                )
            )

    if not entries:
        raise ValueError(f"Candidate artifact directory '{path}' contains no files.")

    # Preserve tree_sha256 bit-for-bit with previously signed cross-owner bundles
    canonical_sha2 = canonical_json_bytes(
        {
            "files": [
                {
                    "relative_path": e.relative_path,
                    "size_bytes": e.size_bytes,
                    "sha256": e.sha256,
                }
                for e in entries
            ]
        }
    )
    canonical_full = canonical_json_bytes({"files": [e.model_dump() for e in entries]})
    tree_mh = compute_multihash_bytes(canonical_full)
    return ArtifactTreeManifest(
        root_name=path.name,
        file_count=len(entries),
        total_bytes=sum(e.size_bytes for e in entries),
        files=entries,
        tree_sha256=sha256_bytes(canonical_sha2),
        tree_sha3_256=tree_mh.sha3_256,
        tree_blake2b_256=tree_mh.blake2b_256,
    )


class SignedReleaseBundle(BaseModel):
    """Portable, Ed25519-signed cross-owner release and reproduction bundle."""

    bundle_version: str = "1.0"
    release_id: str
    created_at: str
    updated_at: str
    proposal_envelope: SignedEnvelope
    test_contract_envelope: SignedEnvelope | None = None
    candidate_envelope: SignedEnvelope | None = None
    evaluation_envelope: SignedEnvelope | None = None
    reproduction_envelope: SignedEnvelope | None = None
    artifact_manifest: ArtifactTreeManifest | None = None
    bundle_sha256: str = ""


class BundleVerificationResult(BaseModel):
    """Outcome of independent cryptographic and structural bundle verification."""

    release_id: str
    valid: bool
    stage_reached: str
    verified_signers: dict[str, str] = Field(default_factory=dict)
    proof_sha256: str
    errors: list[str] = Field(default_factory=list)


class BundleImportResult(BaseModel):
    """Outcome of importing a verified SignedReleaseBundle into a local ReleaseController."""

    release_id: str
    verification: BundleVerificationResult
    final_state: str
    accepted_baseline_version: str | None = None
    previous_baseline_version: str | None = None
    auto_evolved: bool = False
    replay: ReleaseReplayResult


def _compute_bundle_sha256(bundle: SignedReleaseBundle) -> str:
    body: dict[str, Any] = {
        "bundle_version": bundle.bundle_version,
        "release_id": bundle.release_id,
        "created_at": bundle.created_at,
        "updated_at": bundle.updated_at,
        "proposal_envelope": bundle.proposal_envelope.model_dump(),
        "test_contract_envelope": (
            bundle.test_contract_envelope.model_dump()
            if bundle.test_contract_envelope is not None
            else None
        ),
        "candidate_envelope": (
            bundle.candidate_envelope.model_dump()
            if bundle.candidate_envelope is not None
            else None
        ),
        "evaluation_envelope": (
            bundle.evaluation_envelope.model_dump()
            if bundle.evaluation_envelope is not None
            else None
        ),
        "reproduction_envelope": (
            bundle.reproduction_envelope.model_dump()
            if bundle.reproduction_envelope is not None
            else None
        ),
        "artifact_manifest": (
            bundle.artifact_manifest.model_dump()
            if bundle.artifact_manifest is not None
            else None
        ),
    }
    return sha256_bytes(canonical_json_bytes(body))


def _sealed(bundle: SignedReleaseBundle) -> SignedReleaseBundle:
    digest = _compute_bundle_sha256(bundle)
    return bundle.model_copy(update={"bundle_sha256": digest})


def create_signed_proposal_bundle(
    *,
    release_id: str,
    baseline_version: str,
    proposer_keypair: Ed25519KeyPair,
    summary: str,
    predicted_benefit: str,
) -> SignedReleaseBundle:
    """Create a fresh Ed25519-signed release proposal bundle owned by the proposer."""
    now_iso = utc_now().isoformat()
    payload = {
        "stage": "proposal",
        "release_id": release_id,
        "baseline_version": baseline_version,
        "proposer_id": proposer_keypair.key_id,
        "summary": summary,
        "predicted_benefit": predicted_benefit,
    }
    env = proposer_keypair.sign_payload(payload)
    return _sealed(
        SignedReleaseBundle(
            release_id=release_id,
            created_at=now_iso,
            updated_at=now_iso,
            proposal_envelope=env,
        )
    )


def attach_signed_test_contract(
    bundle: SignedReleaseBundle,
    *,
    test_author_keypair: Ed25519KeyPair,
    contract: FrozenTestContract,
) -> SignedReleaseBundle:
    """Independently freeze and sign the protected test contract BEFORE candidate freeze."""
    proposer_id = str(bundle.proposal_envelope.payload.get("proposer_id", ""))
    baseline_ver = str(bundle.proposal_envelope.payload.get("baseline_version", ""))
    if test_author_keypair.key_id == proposer_id:
        raise BundleIntegrityViolation(
            "Test independence violation: test author ID cannot equal proposer ID."
        )
    if test_author_keypair.public_key_hex == bundle.proposal_envelope.public_key_hex:
        raise BundleIntegrityViolation(
            "Key independence violation: test author must use a distinct Ed25519 keypair."
        )
    if contract.baseline_version != baseline_ver:
        raise ValueError("Contract baseline_version must match proposal baseline_version.")

    payload = {
        "stage": "tests_frozen",
        "release_id": bundle.release_id,
        "test_author_id": test_author_keypair.key_id,
        "contract": contract.model_dump(),
    }
    env = test_author_keypair.sign_payload(payload)
    return _sealed(
        bundle.model_copy(
            update={
                "test_contract_envelope": env,
                "updated_at": utc_now().isoformat(),
            }
        )
    )


def attach_signed_candidate(
    bundle: SignedReleaseBundle,
    *,
    implementer_keypair: Ed25519KeyPair,
    candidate: FrozenCandidate,
    artifact_manifest: ArtifactTreeManifest | None = None,
) -> SignedReleaseBundle:
    """Freeze and sign candidate artifacts AFTER the independent test contract is frozen."""
    if bundle.test_contract_envelope is None:
        raise ValueError("Cannot attach candidate before test_contract_envelope is frozen.")
    if (
        artifact_manifest is not None
        and artifact_manifest.tree_sha256 != candidate.artifact_sha256
    ):
        raise ValueError(
            "candidate.artifact_sha256 does not match artifact_manifest.tree_sha256."
        )

    payload = {
        "stage": "candidate_frozen",
        "release_id": bundle.release_id,
        "implementer_id": implementer_keypair.key_id,
        "candidate": candidate.model_dump(),
    }
    env = implementer_keypair.sign_payload(payload)
    return _sealed(
        bundle.model_copy(
            update={
                "candidate_envelope": env,
                "artifact_manifest": artifact_manifest,
                "updated_at": utc_now().isoformat(),
            }
        )
    )


def attach_signed_evaluation(
    bundle: SignedReleaseBundle,
    *,
    verifier_keypair: Ed25519KeyPair,
    report: ReleaseVerificationReport,
) -> SignedReleaseBundle:
    """Sign and attach an independent evaluator's verification report."""
    if bundle.candidate_envelope is None:
        raise ValueError("Cannot attach evaluation before candidate_envelope is frozen.")
    if report.role != "verifier":
        raise ValueError("Evaluation report must have role='verifier'.")
    if report.reporter_id != verifier_keypair.key_id:
        raise ValueError("report.reporter_id must match verifier_keypair.key_id.")

    proposer_id = str(bundle.proposal_envelope.payload.get("proposer_id", ""))
    if verifier_keypair.key_id == proposer_id:
        raise BundleIntegrityViolation(
            "Verifier independence violation: proposer cannot evaluate their own candidate."
        )
    if verifier_keypair.public_key_hex == bundle.proposal_envelope.public_key_hex:
        raise BundleIntegrityViolation(
            "Key independence violation: verifier keypair must differ from proposer."
        )

    payload = {
        "stage": "evaluated",
        "release_id": bundle.release_id,
        "verifier_id": verifier_keypair.key_id,
        "report": report.model_dump(),
    }
    env = verifier_keypair.sign_payload(payload)
    return _sealed(
        bundle.model_copy(
            update={
                "evaluation_envelope": env,
                "updated_at": utc_now().isoformat(),
            }
        )
    )


def attach_signed_reproduction(
    bundle: SignedReleaseBundle,
    *,
    reproducer_keypair: Ed25519KeyPair,
    report: ReleaseVerificationReport,
) -> SignedReleaseBundle:
    """Sign and attach a separately controlled reproducer's independent report."""
    if bundle.evaluation_envelope is None:
        raise ValueError("Cannot attach reproduction before evaluation_envelope is signed.")
    if report.role != "reproducer":
        raise ValueError("Reproduction report must have role='reproducer'.")
    if report.reporter_id != reproducer_keypair.key_id:
        raise ValueError("report.reporter_id must match reproducer_keypair.key_id.")

    proposer_id = str(bundle.proposal_envelope.payload.get("proposer_id", ""))
    verifier_id = str(bundle.evaluation_envelope.payload.get("verifier_id", ""))
    if reproducer_keypair.key_id in {proposer_id, verifier_id}:
        raise BundleIntegrityViolation(
            "Reproducer independence violation: must differ from proposer and verifier."
        )
    if reproducer_keypair.public_key_hex in {
        bundle.proposal_envelope.public_key_hex,
        bundle.evaluation_envelope.public_key_hex,
    }:
        raise BundleIntegrityViolation(
            "Key independence violation: reproducer keypair must differ from proposer & verifier."
        )

    payload = {
        "stage": "reproduced",
        "release_id": bundle.release_id,
        "reproducer_id": reproducer_keypair.key_id,
        "report": report.model_dump(),
    }
    env = reproducer_keypair.sign_payload(payload)
    return _sealed(
        bundle.model_copy(
            update={
                "reproduction_envelope": env,
                "updated_at": utc_now().isoformat(),
            }
        )
    )


def verify_signed_release_bundle(
    bundle: SignedReleaseBundle,
    *,
    expected_keys: dict[str, str] | None = None,
    artifact_dir: Path | None = None,
) -> BundleVerificationResult:
    """Independently verify all Ed25519 signatures, hashes, role/key separation & artifact tree."""
    errors: list[str] = []
    verified_signers: dict[str, str] = {}
    pinned = expected_keys or {}

    computed_sha = _compute_bundle_sha256(bundle)
    if bundle.bundle_sha256 != computed_sha:
        errors.append("bundle_sha256_mismatch")

    def _check_env(role_label: str, env: SignedEnvelope, expected_actor: str) -> bool:
        expected_pk = pinned.get(expected_actor)
        if env.signer_id != expected_actor:
            errors.append(f"{role_label}:signer_id_mismatch")
            return False
        if env.payload.get("release_id") != bundle.release_id:
            errors.append(f"{role_label}:release_id_mismatch")
            return False
        if not verify_signed_envelope(env, expected_public_key_hex=expected_pk):
            errors.append(f"{role_label}:invalid_ed25519_signature")
            return False
        verified_signers[role_label] = env.public_key_hex
        return True

    # 1. Proposal
    proposer_id = str(bundle.proposal_envelope.payload.get("proposer_id", ""))
    _check_env("proposer", bundle.proposal_envelope, proposer_id)
    stage = "Proposed"

    contract: FrozenTestContract | None = None
    candidate: FrozenCandidate | None = None

    # 2. Frozen Test Contract
    if bundle.test_contract_envelope is not None:
        ta_id = str(bundle.test_contract_envelope.payload.get("test_author_id", ""))
        _check_env("test_author", bundle.test_contract_envelope, ta_id)
        if ta_id == proposer_id:
            errors.append("test_author_equals_proposer")
        if bundle.test_contract_envelope.public_key_hex == bundle.proposal_envelope.public_key_hex:
            errors.append("key_independence_violation:test_author_same_key_as_proposer")
        try:
            contract = FrozenTestContract.model_validate(
                bundle.test_contract_envelope.payload.get("contract")
            )
            prop_base = bundle.proposal_envelope.payload.get("baseline_version")
            if contract.baseline_version != prop_base:
                errors.append("contract_baseline_version_mismatch")
        except Exception as exc:
            errors.append(f"invalid_test_contract:{exc}")
        stage = "TestsFrozen"

    # 3. Frozen Candidate
    if bundle.candidate_envelope is not None:
        if bundle.test_contract_envelope is None:
            errors.append("candidate_present_without_frozen_tests")
        imp_id = str(bundle.candidate_envelope.payload.get("implementer_id", ""))
        _check_env("implementer", bundle.candidate_envelope, imp_id)
        try:
            candidate = FrozenCandidate.model_validate(
                bundle.candidate_envelope.payload.get("candidate")
            )
        except Exception as exc:
            errors.append(f"invalid_candidate:{exc}")
        if (
            candidate is not None
            and bundle.artifact_manifest is not None
            and bundle.artifact_manifest.tree_sha256 != candidate.artifact_sha256
        ):
            errors.append("artifact_manifest_sha256_mismatch")
        if candidate is not None and artifact_dir is not None:
            try:
                live_tree = compute_artifact_tree_sha256(artifact_dir)
                if live_tree.tree_sha256 != candidate.artifact_sha256:
                    errors.append("local_artifact_dir_sha256_mismatch")
            except (FileNotFoundError, ValueError) as exc:
                errors.append(f"local_artifact_dir_error:{exc}")
        stage = "CandidateFrozen"

    # 4. Independent Evaluation
    verifier_id: str | None = None
    if bundle.evaluation_envelope is not None:
        if bundle.candidate_envelope is None:
            errors.append("evaluation_present_without_candidate")
        verifier_id = str(bundle.evaluation_envelope.payload.get("verifier_id", ""))
        _check_env("verifier", bundle.evaluation_envelope, verifier_id)
        if verifier_id == proposer_id:
            errors.append("verifier_equals_proposer")
        if bundle.evaluation_envelope.public_key_hex == bundle.proposal_envelope.public_key_hex:
            errors.append("key_independence_violation:verifier_same_key_as_proposer")
        try:
            ev_rep = ReleaseVerificationReport.model_validate(
                bundle.evaluation_envelope.payload.get("report")
            )
            if ev_rep.role != "verifier" or ev_rep.reporter_id != verifier_id:
                errors.append("evaluation_report_role_or_reporter_mismatch")
            if contract is not None and (
                ev_rep.protected_dataset_sha256 != contract.protected_dataset_sha256
                or ev_rep.scoring_version != contract.scoring_version
            ):
                errors.append("evaluation_report_contract_mismatch")
            if candidate is not None and (
                ev_rep.candidate_version != candidate.candidate_version
                or ev_rep.candidate_artifact_sha256 != candidate.artifact_sha256
            ):
                errors.append("evaluation_report_candidate_mismatch")
        except Exception as exc:
            errors.append(f"invalid_evaluation_report:{exc}")
        stage = "Evaluated"

    # 5. Separately Controlled Reproduction
    if bundle.reproduction_envelope is not None:
        if bundle.evaluation_envelope is None:
            errors.append("reproduction_present_without_evaluation")
        reproducer_id = str(bundle.reproduction_envelope.payload.get("reproducer_id", ""))
        _check_env("reproducer", bundle.reproduction_envelope, reproducer_id)
        if reproducer_id in {proposer_id, verifier_id}:
            errors.append("reproducer_not_independent_of_proposer_and_verifier")
        used_keys = {bundle.proposal_envelope.public_key_hex}
        if bundle.evaluation_envelope is not None:
            used_keys.add(bundle.evaluation_envelope.public_key_hex)
        if bundle.reproduction_envelope.public_key_hex in used_keys:
            errors.append("key_independence_violation:reproducer_reused_key")
        try:
            rep_rep = ReleaseVerificationReport.model_validate(
                bundle.reproduction_envelope.payload.get("report")
            )
            if rep_rep.role != "reproducer" or rep_rep.reporter_id != reproducer_id:
                errors.append("reproduction_report_role_or_reporter_mismatch")
            if contract is not None and (
                rep_rep.protected_dataset_sha256 != contract.protected_dataset_sha256
                or rep_rep.scoring_version != contract.scoring_version
            ):
                errors.append("reproduction_report_contract_mismatch")
            if candidate is not None and (
                rep_rep.candidate_version != candidate.candidate_version
                or rep_rep.candidate_artifact_sha256 != candidate.artifact_sha256
            ):
                errors.append("reproduction_report_candidate_mismatch")
        except Exception as exc:
            errors.append(f"invalid_reproduction_report:{exc}")
        stage = "Reproduced"

    return BundleVerificationResult(
        release_id=bundle.release_id,
        valid=(len(errors) == 0),
        stage_reached=stage,
        verified_signers=verified_signers,
        proof_sha256=computed_sha,
        errors=errors,
    )


def save_release_bundle(bundle: SignedReleaseBundle, path: Path) -> Path:
    """Persist a SignedReleaseBundle to a standalone JSON file for cross-owner transfer."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{json.dumps(bundle.model_dump(), indent=2)}\n", encoding="utf-8")
    return path


def load_release_bundle(path: Path) -> SignedReleaseBundle:
    """Load a SignedReleaseBundle from disk."""
    return SignedReleaseBundle.model_validate_json(path.read_text(encoding="utf-8"))


def import_verified_bundle_into_controller(
    controller: ReleaseController,
    bundle: SignedReleaseBundle,
    *,
    expected_keys: dict[str, str] | None = None,
    artifact_dir: Path | None = None,
    auto_evolve: bool = False,
    standing_policy_ref: str = "standing-auto-evolution-v1",
) -> BundleImportResult:
    """Verify a SignedReleaseBundle and idempotently replay it into ReleaseController."""
    verification = verify_signed_release_bundle(
        bundle,
        expected_keys=expected_keys,
        artifact_dir=artifact_dir,
    )
    if not verification.valid:
        raise BundleIntegrityViolation(
            f"Refusing to import invalid release bundle '{bundle.release_id}': "
            f"{', '.join(verification.errors)}"
        )

    from siri.crypto_gate import participation as gate
    from siri.storage.database import create_session_factory

    parties: dict[str, str] = {}
    for envelope in (
        bundle.proposal_envelope,
        bundle.test_contract_envelope,
        bundle.candidate_envelope,
        bundle.evaluation_envelope,
        bundle.reproduction_envelope,
    ):
        if (
            envelope
            and parties.setdefault(envelope.signer_id, envelope.public_key_hex)
            != envelope.public_key_hex
        ):
            raise BundleIntegrityViolation("Signer changed key between release stages")
    rec = controller.get_proposal(bundle.release_id)
    if rec:
        proposal = bundle.proposal_envelope.payload
        for field in ("baseline_version", "proposer_id", "summary", "predicted_benefit"):
            if getattr(rec, field) != proposal[field]:
                raise BundleIntegrityViolation("Release conflicts with the original proposal")
        for saved, stage, key in (
            (rec.test_author_id, bundle.test_contract_envelope, "test_author_id"),
            (rec.test_contract_json, bundle.test_contract_envelope, "contract"),
            (rec.implementer_id, bundle.candidate_envelope, "implementer_id"),
            (rec.candidate_json, bundle.candidate_envelope, "candidate"),
            (rec.evaluation_report_json, bundle.evaluation_envelope, "report"),
            (rec.reproduction_report_json, bundle.reproduction_envelope, "report"),
        ):
            if saved is not None and (not stage or stage.payload.get(key) != saved):
                raise BundleIntegrityViolation("Bundle does not cover the frozen release")
    with create_session_factory(controller.database_url).begin() as db:
        gate.serialize(db)
        gate.require(
            db,
            "import_release",
            "release/" + controller.track,
            parties,
            {
                "release": bundle.release_id,
                "bundle": bundle.bundle_sha256,
                "auto_evolve": auto_evolve,
                "policy": standing_policy_ref,
            },
        )

    rec = controller.get_proposal(bundle.release_id)
    if rec is None:
        p = bundle.proposal_envelope.payload
        rec = controller.propose_change(
            release_id=bundle.release_id,
            baseline_version=str(p["baseline_version"]),
            proposer_id=str(p["proposer_id"]),
            summary=str(p["summary"]),
            predicted_benefit=str(p["predicted_benefit"]),
        )

    if rec.state == "Proposed" and bundle.test_contract_envelope is not None:
        tp = bundle.test_contract_envelope.payload
        rec = controller.freeze_tests(
            release_id=bundle.release_id,
            test_author_id=str(tp["test_author_id"]),
            contract=FrozenTestContract.model_validate(tp["contract"]),
        )

    if rec.state == "TestsFrozen" and bundle.candidate_envelope is not None:
        cp = bundle.candidate_envelope.payload
        rec = controller.freeze_candidate(
            release_id=bundle.release_id,
            implementer_id=str(cp["implementer_id"]),
            candidate=FrozenCandidate.model_validate(cp["candidate"]),
        )

    if rec.state == "CandidateFrozen" and bundle.evaluation_envelope is not None:
        ep = bundle.evaluation_envelope.payload
        rec = controller.submit_evaluation(
            release_id=bundle.release_id,
            report=ReleaseVerificationReport.model_validate(ep["report"]),
        )

    if rec.state == "Evaluated" and bundle.reproduction_envelope is not None:
        rp = bundle.reproduction_envelope.payload
        rec = controller.submit_reproduction(
            release_id=bundle.release_id,
            report=ReleaseVerificationReport.model_validate(rp["report"]),
        )

    auto_evolved = False
    if auto_evolve and rec.state == "Reproduced":
        controller.auto_evolve_on_proof(
            release_id=bundle.release_id,
            proof_sha256=verification.proof_sha256,
            standing_policy_ref=standing_policy_ref,
        )
        auto_evolved = True
        updated = controller.get_proposal(bundle.release_id)
        if updated is not None:
            rec = updated

    baseline = controller.get_accepted_baseline()
    replay = controller.replay(bundle.release_id)
    return BundleImportResult(
        release_id=bundle.release_id,
        verification=verification,
        final_state=rec.state,
        accepted_baseline_version=baseline.current_version if baseline else None,
        previous_baseline_version=baseline.previous_version if baseline else None,
        auto_evolved=auto_evolved,
        replay=replay,
    )
