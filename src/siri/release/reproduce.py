"""One-step cross-owner P2P adapter pull, independent blind reproduction & Ed25519 co-signing."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel

from siri.crypto_gate.primitives import Ed25519KeyPair
from siri.eval.dataset import load_benchmark
from siri.inference.base import InferenceBackend
from siri.node.artifacts import ArtifactPullResult, pull_verified_artifact_from_peers
from siri.node.p2p import SyncHttpClient
from siri.release.bundle import (
    BundleImportResult,
    BundleIntegrityViolation,
    SignedReleaseBundle,
    attach_signed_reproduction,
    compute_artifact_tree_sha256,
    import_verified_bundle_into_controller,
    save_release_bundle,
    verify_signed_release_bundle,
)
from siri.release.cross_suite import (
    LEGACY_BUNDLE,
    LEGACY_PANEL,
    PROTOCOLS,
    V2,
    VERSION,
    archived_manifest,
    evaluate_panel,
    freeze,
    validate_panel,
)
from siri.release.schema import FrozenCandidate, FrozenTestContract, ReleaseVerificationReport
from siri.release.state_machine import ReleaseController
from siri.self_improve.claim_eval import aggregate_claim_metrics
from siri.self_improve.guardrails import evaluate_claim_item
from siri.specialization.protocols import ProtocolSpec


class CrossOwnerReproductionResult(BaseModel):
    """Complete record of an independent second owner reproducing and co-signing a release."""

    release_id: str
    reproducer_id: str
    reproducer_pubkey_hex: str
    adapter_dir: str
    adapter_tree_sha256: str
    pulled_from_peer: str | None = None
    protected_dataset_sha256: str
    base_accuracy: float
    candidate_accuracy: float
    accuracy_delta: float
    brier_delta: float
    fabrication_count: int
    passed_all_criteria: bool
    output_bundle_path: str
    import_result: BundleImportResult | None = None


def reproduce_and_cosign_bundle(
    *,
    bundle: SignedReleaseBundle,
    reproducer_keypair: Ed25519KeyPair,
    benchmarks_dir: Path,
    suite: str,
    control_protocol: ProtocolSpec,
    base_backend: InferenceBackend,
    base_model_ref: str,
    adapter_backend_factory: Callable[[Path], tuple[InferenceBackend, str]],
    out_bundle_path: Path,
    peer_urls: list[str] | None = None,
    artifact_dir: Path | None = None,
    adapter_dest_dir: Path | None = None,
    peer_client_factory: Callable[[str], SyncHttpClient] | None = None,
    use_posthoc_guardrail: bool = True,
    controller: ReleaseController | None = None,
    auto_evolve: bool = False,
    seed: int = 42,
    protocols_dir: Path = PROTOCOLS,
) -> CrossOwnerReproductionResult:
    """Pull/verify adapter, run blind held-out reproduction, co-sign, and optionally import."""
    pre_check = verify_signed_release_bundle(bundle)
    if not pre_check.valid:
        raise BundleIntegrityViolation(
            f"Incoming release bundle failed verification before reproduction: {pre_check.errors}"
        )
    if bundle.test_contract_envelope is None or bundle.candidate_envelope is None:
        raise BundleIntegrityViolation("Bundle must have frozen test contract and candidate.")
    if bundle.reproduction_envelope is not None or out_bundle_path.exists():
        raise BundleIntegrityViolation("Refusing to replace an existing reproduction.")
    if bundle.evaluation_envelope is None:
        raise BundleIntegrityViolation(
            "Bundle must be at stage 'Evaluated' before independent reproduction."
        )

    contract = FrozenTestContract.model_validate(
        bundle.test_contract_envelope.payload.get("contract")
    )
    candidate = FrozenCandidate.model_validate(bundle.candidate_envelope.payload.get("candidate"))

    # 1. Obtain & SHA-256 verify the exact candidate adapter directory (P2P or local)
    pulled_from: str | None = None
    pull_res: ArtifactPullResult | None = None
    if peer_urls:
        dest = adapter_dest_dir or (
            out_bundle_path.parent / f"repro_adapter_{candidate.artifact_sha256[:12]}"
        )
        pull_res = pull_verified_artifact_from_peers(
            expected_tree_sha256=candidate.artifact_sha256,
            peer_urls=peer_urls,
            dest_dir=dest,
            client_factory=peer_client_factory,
        )
        resolved_adapter_dir = Path(pull_res.destination_dir)
        pulled_from = pull_res.source_peer
    elif artifact_dir is not None:
        manifest = compute_artifact_tree_sha256(artifact_dir)
        if manifest.tree_sha256 != candidate.artifact_sha256:
            raise BundleIntegrityViolation(
                f"Local artifact tree SHA-256 ({manifest.tree_sha256}) does not match "
                f"frozen candidate SHA-256 ({candidate.artifact_sha256})."
            )
        resolved_adapter_dir = artifact_dir
    else:
        raise ValueError("Provide either peer_urls (P2P pull) or artifact_dir (local disk).")

    from siri.observations.streams import canonical_digest

    legacy = bundle.bundle_sha256 == LEGACY_BUNDLE or contract.contract_version == V2
    if legacy or contract.contract_version == VERSION:
        panel = (
            freeze(benchmarks_dir, contract.baseline_version, protocols_dir) if legacy else contract
        )
        if (
            legacy
            and canonical_digest(archived_manifest(benchmarks_dir, protocols_dir)) != LEGACY_PANEL
        ):
            raise BundleIntegrityViolation("Published four-suite inputs or protocols changed.")
        validate_panel(panel, benchmarks_dir, base_model_ref, seed, protocols_dir)
        adapter, adapter_ref = adapter_backend_factory(resolved_adapter_dir)
        try:
            repro_report, results = evaluate_panel(
                contract=panel,
                candidate=candidate,
                benchmarks=benchmarks_dir,
                control=base_backend,
                baseline=base_model_ref,
                adapter=adapter,
                adapter_ref=adapter_ref,
                reporter=reproducer_keypair.key_id,
                role="reproducer",
                seed=seed,
                protocols=protocols_dir,
            )
        finally:
            adapter.close()
        if legacy:
            repro_report = repro_report.model_copy(
                update={
                    "scoring_version": contract.scoring_version,
                    "protected_dataset_sha256": contract.protected_dataset_sha256,
                    "passed_all_criteria": False,
                    "failed_mandatory_tests": ["archived_panel_requires_v3_refreeze"],
                }
            )
        base_acc = results.control_item_weighted_accuracy
        candidate_acc = results.candidate_item_weighted_accuracy
        assert candidate_acc is not None
    else:
        # 2. Load and SHA-256 verify the identical blind held_out dataset
        held_out = load_benchmark(benchmarks_dir, suite=suite, split="held_out")
        if held_out.sha256 != contract.protected_dataset_sha256:
            raise BundleIntegrityViolation(
                f"Protected held_out SHA-256 mismatch: local={held_out.sha256} vs "
                f"contract={contract.protected_dataset_sha256}."
            )

        # 3. Independently run weights-only comparison under identical settings (no guardrail skew!)
        base_traces = [
            evaluate_claim_item(
                item=item,
                backend=base_backend,
                model_ref=base_model_ref,
                system_prompt=control_protocol.system_prompt,
                temperature=0.0,
                seed=seed,
                use_guardrail=False,
            )
            for item in held_out.items
        ]
        base_metrics = aggregate_claim_metrics(
            lever_name="repro_base_control_weights_only",
            dataset_split=held_out.split,
            dataset_sha256=held_out.sha256,
            traces=base_traces,
        )

        cand_backend, cand_model_ref = adapter_backend_factory(resolved_adapter_dir)
        try:
            cand_traces = [
                evaluate_claim_item(
                    item=item,
                    backend=cand_backend,
                    model_ref=cand_model_ref,
                    system_prompt=control_protocol.system_prompt,
                    temperature=0.0,
                    seed=seed,
                    use_guardrail=False,
                )
                for item in held_out.items
            ]
            # Compare the deployed systems with guardrails on both arms.
            deployed_base_acc: float | None = None
            deployed_cand_acc: float | None = None
            if use_posthoc_guardrail:
                dep_base_traces = [
                    evaluate_claim_item(
                        item=item,
                        backend=base_backend,
                        model_ref=base_model_ref,
                        system_prompt=control_protocol.system_prompt,
                        temperature=0.0,
                        seed=seed,
                        use_guardrail=True,
                        inject_pre_audit=False,
                        max_revisions=1,
                    )
                    for item in held_out.items
                ]
                dep_cand_traces = [
                    evaluate_claim_item(
                        item=item,
                        backend=cand_backend,
                        model_ref=cand_model_ref,
                        system_prompt=control_protocol.system_prompt,
                        temperature=0.0,
                        seed=seed,
                        use_guardrail=True,
                        inject_pre_audit=False,
                        max_revisions=1,
                    )
                    for item in held_out.items
                ]
                deployed_base_acc = aggregate_claim_metrics(
                    lever_name="repro_deployed_base",
                    dataset_split=held_out.split,
                    dataset_sha256=held_out.sha256,
                    traces=dep_base_traces,
                ).accuracy
                deployed_cand_acc = aggregate_claim_metrics(
                    lever_name="repro_deployed_cand",
                    dataset_split=held_out.split,
                    dataset_sha256=held_out.sha256,
                    traces=dep_cand_traces,
                ).accuracy
                _ = (deployed_base_acc, deployed_cand_acc)
        finally:
            cand_backend.close()

        cand_metrics = aggregate_claim_metrics(
            lever_name="repro_candidate_weights_only",
            dataset_split=held_out.split,
            dataset_sha256=held_out.sha256,
            traces=cand_traces,
        )

        # Derive actual per-category (gold verdict stratum) regression instead of constant 0.0!
        strata_base: dict[str, list[bool]] = {}
        strata_cand: dict[str, list[bool]] = {}
        for bt, ct in zip(base_traces, cand_traces, strict=True):
            strata_base.setdefault(bt.gold_verdict, []).append(bt.is_correct)
            strata_cand.setdefault(ct.gold_verdict, []).append(ct.is_correct)
        max_obs_regr = 0.0
        for stratum, b_vals in strata_base.items():
            c_vals = strata_cand.get(stratum, [])
            if b_vals and c_vals:
                b_acc = sum(1 for x in b_vals if x) / len(b_vals)
                c_acc = sum(1 for x in c_vals if x) / len(c_vals)
                max_obs_regr = max(max_obs_regr, round(max(0.0, b_acc - c_acc), 4))

        acc_delta = round(cand_metrics.accuracy - base_metrics.accuracy, 4)
        brier_delta = round(cand_metrics.brier_score - base_metrics.brier_score, 4)
        passed = (
            acc_delta >= contract.min_accuracy_gain
            and brier_delta <= contract.max_brier_increase
            and max_obs_regr <= contract.max_domain_regression
            and cand_metrics.fabrication_count <= contract.max_fabrication_count
            and cand_metrics.median_latency_ms <= contract.max_latency_ms
            and not cand_metrics.over_unresolved_gaming_flagged
        )

        repro_report = ReleaseVerificationReport(
            reporter_id=reproducer_keypair.key_id,
            role="reproducer",
            candidate_version=candidate.candidate_version,
            candidate_artifact_sha256=candidate.artifact_sha256,
            baseline_version=contract.baseline_version,
            protected_dataset_sha256=contract.protected_dataset_sha256,
            scoring_version=contract.scoring_version,
            accuracy_delta=acc_delta,
            brier_delta=brier_delta,
            max_observed_domain_regression=max_obs_regr,
            median_latency_ms=cand_metrics.median_latency_ms,
            fabrication_count=cand_metrics.fabrication_count,
            failed_mandatory_tests=(
                ["domain_stratum_regression_exceeded"]
                if max_obs_regr > contract.max_domain_regression
                else []
            ),
            passed_all_criteria=passed,
        )

        base_acc = base_metrics.accuracy
        candidate_acc = cand_metrics.accuracy

    # 4. Co-sign with Owner B's independent Ed25519 keypair & persist bundle
    completed_bundle = attach_signed_reproduction(
        bundle,
        reproducer_keypair=reproducer_keypair,
        report=repro_report,
    )
    saved_path = save_release_bundle(completed_bundle, out_bundle_path)

    import_res: BundleImportResult | None = None
    if controller is not None:
        import_res = import_verified_bundle_into_controller(
            controller,
            completed_bundle,
            artifact_dir=resolved_adapter_dir,
            auto_evolve=auto_evolve,
        )

    return CrossOwnerReproductionResult(
        release_id=completed_bundle.release_id,
        reproducer_id=reproducer_keypair.key_id,
        reproducer_pubkey_hex=reproducer_keypair.public_key_hex,
        adapter_dir=str(resolved_adapter_dir),
        adapter_tree_sha256=candidate.artifact_sha256,
        pulled_from_peer=pulled_from,
        protected_dataset_sha256=repro_report.protected_dataset_sha256,
        base_accuracy=base_acc,
        candidate_accuracy=candidate_acc,
        accuracy_delta=repro_report.accuracy_delta,
        brier_delta=repro_report.brier_delta,
        fabrication_count=repro_report.fabrication_count,
        passed_all_criteria=repro_report.passed_all_criteria,
        output_bundle_path=str(saved_path),
        import_result=import_res,
    )
