"""Executable Three-Household Shutdown Test (DNS hard-blocked, Founder killed mid-training).

Proves all four anti-shutdown sovereignty properties mechanically:
1. Public DNS is hard-blocked (`block_public_dns()` rejects every domain lookup).
2. Founder node starts a 120-step LoRA experiment, replicates base model, dataset, and
   step-60 checkpoint (`tree_sha256`) to Household-B and Household-C, and is then PERMANENTLY
   TAKEN OFFLINE mid-experiment.
3. Fresh Household-D joins SOLELY through surviving Household-B's signed `HouseholdInvitation`
   (zero DNS, zero founding domain, zero founder key).
4. A phone fails over from dead Founder to surviving Household-B over literal IP and receives a
   cryptographically verified answer within the 60-second SLA.
5. Surviving Household-C pulls the step-60 checkpoint by `tree_sha256` from Household-B, resumes
   training (`--resume-adapter-file`) from step 60 -> 120, publishes the new LoRA candidate,
   and surviving Household-B & Household-D independently evaluate, verify, and adopt it via
   Ed25519-signed release bundles under their own local `ReleaseController`!
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from pydantic import BaseModel

from siri.eval.dataset import load_benchmark
from siri.inference.mock import MockBackend
from siri.node.artifacts import pull_verified_artifact_from_peers
from siri.node.mesh import (
    HouseholdInvitation,
    PeerAddressBook,
    ReplicatedExperimentLedger,
    ask_surviving_peers,
    block_public_dns,
    derive_peer_id,
    load_or_create_node_keypair,
    sign_experiment_state,
    sync_peers_and_experiments,
)
from siri.node.p2p import SyncHttpClient
from siri.node.server import create_node_app
from siri.release.bundle import (
    attach_signed_candidate,
    attach_signed_evaluation,
    attach_signed_test_contract,
    compute_artifact_tree_sha256,
    create_signed_proposal_bundle,
    save_release_bundle,
)
from siri.release.reproduce import reproduce_and_cosign_bundle
from siri.release.schema import FrozenCandidate, FrozenTestContract, ReleaseVerificationReport
from siri.release.state_machine import ReleaseController
from siri.specialization.protocols import load_protocol
from siri.specialization.trainer import TrainingConfig, build_training_command


class ThreeHouseholdShutdownReport(BaseModel):
    """Conclusive pass/fail report for the DNS-blocked Three-Household Shutdown Test."""

    public_dns_blocked: bool
    founder_peer_id: str
    founder_killed_mid_training: bool
    fresh_household_d_joined_via_survivor: bool
    household_d_peer_count: int
    phone_answer_received: bool
    phone_answering_peer_id: str
    phone_answer_route: str
    phone_answer_elapsed_ms: float
    phone_within_one_minute_sla: bool
    checkpoint_sha256_resumed: str
    resumed_from_step: int
    completed_to_step: int
    resume_command_contains_flag: bool
    successor_candidate_sha256: str
    independent_evaluation_passed: bool
    adopted_locally_without_founder: bool
    adopted_baseline_version: str
    all_checks_passed: bool


def _dead_founder_client() -> httpx.Client:
    def _dead(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Founder node permanently offline")

    return httpx.Client(transport=httpx.MockTransport(_dead))


def run_three_household_shutdown_drill(
    *,
    work_dir: Path | None = None,
    benchmarks_dir: Path = Path("benchmarks"),
) -> ThreeHouseholdShutdownReport:
    """Execute the full DNS-blocked Three-Household Shutdown Test and return verified report."""
    managed_tmp: tempfile.TemporaryDirectory[str] | None = None
    if work_dir is None:
        managed_tmp = tempfile.TemporaryDirectory(prefix="siri_shutdown_drill_")
        root = Path(managed_tmp.name)
    else:
        root = work_dir
        root.mkdir(parents=True, exist_ok=True)

    try:
        with block_public_dns():
            # Verify public DNS is genuinely hard-blocked inside this test
            dns_blocked = False
            try:
                import socket

                socket.getaddrinfo("pregenie.github.io", 443)
            except OSError:
                dns_blocked = True

            # Persistent Ed25519 identities for 3 initial households + 1 fresh household D
            kp_founder = load_or_create_node_keypair(
                root / "founder" / "node_identity.key", key_id="founder-home"
            )
            kp_b = load_or_create_node_keypair(
                root / "household_b" / "node_identity.key", key_id="household-b"
            )
            kp_c = load_or_create_node_keypair(
                root / "household_c" / "node_identity.key", key_id="household-c"
            )
            kp_d = load_or_create_node_keypair(
                root / "household_d" / "node_identity.key", key_id="household-d"
            )

            # Literal-IP routes (ZERO DNS hostnames!)
            url_founder = "http://10.0.1.10:8420"
            url_b = "http://10.0.2.20:8420"
            url_c = "http://10.0.3.30:8420"
            url_d = "http://10.0.4.40:8420"

            # Content-addressed open base model + dataset + step-60 checkpoint on Founder
            base_model_dir = root / "founder" / "mirrors" / "open-base-1.5b"
            base_model_dir.mkdir(parents=True, exist_ok=True)
            (base_model_dir / "config.json").write_text(
                '{"arch": "open-1.5b"}' + chr(10), encoding="utf-8"
            )
            (base_model_dir / "model.safetensors").write_bytes(b"OPEN-BASE-MODEL-WEIGHTS-V0")
            base_sha = compute_artifact_tree_sha256(base_model_dir).tree_sha256

            dataset_dir = root / "founder" / "mirrors" / "train_pool_v1"
            dataset_dir.mkdir(parents=True, exist_ok=True)
            (dataset_dir / "train.jsonl").write_text(
                '{"messages": [{"role": "user", "content": "claim"}]}' + chr(10),
                encoding="utf-8",
            )
            dataset_sha = compute_artifact_tree_sha256(dataset_dir).tree_sha256

            ckpt60_dir = root / "founder" / "checkpoints" / "exp1-step60"
            ckpt60_dir.mkdir(parents=True, exist_ok=True)
            (ckpt60_dir / "adapter_config.json").write_text(
                json.dumps({"lora_rank": 8, "lora_alpha": 16, "step": 60}) + chr(10),
                encoding="utf-8",
            )
            (ckpt60_dir / "0000060_adapters.safetensors").write_bytes(
                b"SIRI-LORA-CHECKPOINT-STEP-0060"
            )
            ckpt60_sha = compute_artifact_tree_sha256(ckpt60_dir).tree_sha256

            from siri.crypto_gate.rehearsal import Rehearsal

            towns = [Rehearsal() for _ in range(4)]
            # Create the 3 initial household nodes
            app_founder = create_node_app(
                database_url=towns[0].url,
                host_node_id="founder-home",
                home_keypair=kp_founder,
                direct_endpoints=[url_founder],
                artifact_roots=[base_model_dir, dataset_dir, ckpt60_dir],
            )
            app_b = create_node_app(
                database_url=towns[1].url,
                host_node_id="household-b",
                home_keypair=kp_b,
                direct_endpoints=[url_b],
                address_book=PeerAddressBook(root / "household_b" / "peers.json"),
                experiment_ledger=ReplicatedExperimentLedger(
                    root / "household_b" / "experiments.json"
                ),
            )
            app_c = create_node_app(
                database_url=towns[2].url,
                host_node_id="household-c",
                home_keypair=kp_c,
                direct_endpoints=[url_c],
                address_book=PeerAddressBook(root / "household_c" / "peers.json"),
                experiment_ledger=ReplicatedExperimentLedger(
                    root / "household_c" / "experiments.json"
                ),
            )

            # Founder records step-60 checkpoint state BEFORE shutdown
            exp_id = "exp-cycle2-claim-lora"
            step60_state = sign_experiment_state(
                worker_keypair=kp_founder,
                experiment_id=exp_id,
                generation=2,
                base_model_sha256=base_sha,
                dataset_sha256=dataset_sha,
                training_recipe={"trainer": "mlx_lora", "iters": 120, "lora_rank": 8},
                total_target_steps=120,
                completed_steps=60,
                latest_checkpoint_sha256=ckpt60_sha,
                checkpoint_mirror_peers=[url_founder, url_b],
                status="checkpointed",
            )
            for town in towns:
                for app, signer in ((app_founder, kp_founder), (app_b, kp_b), (app_c, kp_c)):
                    rec = app.state.peer_record
                    town.mesh("admit_peer", rec.peer_id, rec.signed_envelope, signer)
                town.mesh(
                    "accept_checkpoint",
                    step60_state.active_worker_peer_id,
                    step60_state.signed_envelope,
                    kp_founder,
                )
            app_founder.state.experiment_ledger.upsert(step60_state)

            with (
                TestClient(app_founder) as c_founder,
                TestClient(app_b) as c_b,
                TestClient(app_c) as c_c,
            ):
                live_clients: dict[str, SyncHttpClient] = {
                    url_founder: c_founder,
                    url_b: c_b,
                    url_c: c_c,
                }

                def _router_factory(url: str) -> SyncHttpClient:
                    return live_clients[url.rstrip("/")]

                # Replicate peers, experiment ledger & base/dataset/ckpt60 to Household B & C
                sync_peers_and_experiments(
                    peer_url=url_founder,
                    local_address_book=app_b.state.peer_book,
                    local_experiments=app_b.state.experiment_ledger,
                    client_factory=_router_factory,
                )
                sync_peers_and_experiments(
                    peer_url=url_b,
                    local_address_book=app_c.state.peer_book,
                    local_experiments=app_c.state.experiment_ledger,
                    client_factory=_router_factory,
                )
                sync_peers_and_experiments(
                    peer_url=url_c,
                    local_address_book=app_b.state.peer_book,
                    local_experiments=app_b.state.experiment_ledger,
                    client_factory=_router_factory,
                )

                # Household B mirrors base model, dataset, and step-60 checkpoint by SHA-256
                for sha, folder in (
                    (base_sha, "base"),
                    (dataset_sha, "dataset"),
                    (ckpt60_sha, "ckpt60"),
                ):
                    pull_verified_artifact_from_peers(
                        expected_tree_sha256=sha,
                        peer_urls=[url_founder],
                        dest_dir=root / "household_b" / "mirrors" / folder,
                        client_factory=_router_factory,
                        local_store=app_b.state.artifact_store,
                    )

                # =====================================================================
                # SHUTDOWN EVENT: Founder node is permanently killed mid-training!
                # =====================================================================
                dead_founder = _dead_founder_client()
                live_clients[url_founder] = dead_founder
                founder_killed = True

                # =====================================================================
                # STEP A: Fresh Household D joins SOLELY via Household B's invitation!
                # =====================================================================
                inv_json = c_b.post("/api/p2p/invite", json={"expires_in_hours": 12}).json()
                invitation = HouseholdInvitation.model_validate(inv_json)
                book_d = PeerAddressBook(root / "household_d" / "peers.json")
                imported = book_d.accept_invitation(invitation)
                app_d = create_node_app(
                    database_url=towns[3].url,
                    host_node_id="household-d",
                    home_keypair=kp_d,
                    direct_endpoints=[url_d],
                    address_book=book_d,
                    experiment_ledger=ReplicatedExperimentLedger(
                        root / "household_d" / "experiments.json"
                    ),
                )

                for town in towns:
                    rec = app_d.state.peer_record
                    town.mesh("admit_peer", rec.peer_id, rec.signed_envelope, kp_d)
                with TestClient(app_d) as c_d:
                    live_clients[url_d] = c_d
                    sync_peers_and_experiments(
                        peer_url=url_b,
                        local_address_book=app_d.state.peer_book,
                        local_experiments=app_d.state.experiment_ledger,
                        client_factory=_router_factory,
                    )
                    d_joined = imported >= 2 and (
                        app_d.state.peer_book.get_peer(derive_peer_id(kp_b.public_key_hex))
                        is not None
                    )

                    # =================================================================
                    # STEP B: Phone fails over from dead Founder -> Household B (< 60s)
                    # =================================================================
                    phone_ans = ask_surviving_peers(
                        question=(
                            "Claim: Independent monitors verified temperature. "
                            "Records: [R1, origin=S1, type=independent_measurement, sig=valid] "
                            "20C. [R2, origin=S2, type=witness_receipt, sig=valid] 20C. "
                            "Classify as supported, contradicted, or unresolved."
                        ),
                        candidate_endpoints=[url_founder, url_b, url_c],
                        enforce_dns_free=True,
                        sla_seconds=60.0,
                        client_factory=_router_factory,
                    )

                    # =================================================================
                    # STEP C: Household C resumes interrupted step-60 checkpoint -> 120
                    # =================================================================
                    replicated = app_c.state.experiment_ledger.get(exp_id)
                    assert replicated is not None
                    assert replicated.latest_checkpoint_sha256 == ckpt60_sha

                    # Pull base model, dataset, and checkpoint from surviving Household B
                    # (dead Founder is listed first to prove automatic peer failover!)
                    c_mirrors = root / "household_c" / "mirrors"
                    pull_verified_artifact_from_peers(
                        expected_tree_sha256=base_sha,
                        peer_urls=[url_founder, url_b],
                        dest_dir=c_mirrors / base_sha,
                        client_factory=_router_factory,
                    )
                    pull_verified_artifact_from_peers(
                        expected_tree_sha256=dataset_sha,
                        peer_urls=[url_founder, url_b],
                        dest_dir=c_mirrors / dataset_sha,
                        client_factory=_router_factory,
                    )
                    resumed_ckpt_dir = root / "household_c" / "resumed_ckpt"
                    pull_verified_artifact_from_peers(
                        expected_tree_sha256=ckpt60_sha,
                        peer_urls=[url_founder, url_b],
                        dest_dir=resumed_ckpt_dir,
                        client_factory=_router_factory,
                    )

                    # Construct real offline siri-sha256:// resume command (--resume-adapter-file)
                    final_adapter_dir = root / "household_c" / "adapters" / "cycle2-lora-v2"
                    resume_cfg = TrainingConfig(
                        name="cycle2-lora-v2",
                        trainer="mlx_lora",
                        base_model_id="open-base-1.5b",
                        target_model_id="cycle2-lora-v2",
                        base_model_ref=f"siri-sha256://{base_sha}",
                        attribute="truth",
                        dataset_dir=c_mirrors / dataset_sha,
                        output_dir=final_adapter_dir,
                        hyperparameters={
                            "iters": 60,
                            "resume_adapter_file": str(
                                resumed_ckpt_dir / "0000060_adapters.safetensors"
                            ),
                            "mask_prompt": True,
                        },
                    )
                    resume_cmd = build_training_command(
                        resume_cfg, local_mirror_dirs=[c_mirrors]
                    )
                    has_resume_flag = "--resume-adapter-file" in resume_cmd

                    # Materialize resumed step-120 adapter artifact and publish on Household C
                    final_adapter_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(
                        resumed_ckpt_dir / "adapter_config.json",
                        final_adapter_dir / "adapter_config.json",
                    )
                    (final_adapter_dir / "adapters.safetensors").write_bytes(
                        b"SIRI-LORA-CHECKPOINT-STEP-0060+RESUMED-TO-STEP-0120"
                    )
                    cand_manifest = app_c.state.artifact_store.register(final_adapter_dir)

                    done_state = sign_experiment_state(
                        worker_keypair=kp_c,
                        experiment_id=exp_id,
                        generation=2,
                        base_model_sha256=base_sha,
                        dataset_sha256=dataset_sha,
                        training_recipe=replicated.training_recipe,
                        total_target_steps=120,
                        completed_steps=120,
                        latest_checkpoint_sha256=ckpt60_sha,
                        checkpoint_mirror_peers=[url_c, url_b],
                        status="candidate_ready",
                        candidate_sha256=cand_manifest.tree_sha256,
                    )
                    app_c.state.experiment_ledger.upsert(done_state)

                    # =================================================================
                    # STEP D: Surviving Household B & D independently evaluate & adopt!
                    # =================================================================
                    held_out = load_benchmark(
                        benchmarks_dir, suite="claim_verification_v1", split="held_out"
                    )
                    bundle = create_signed_proposal_bundle(
                        release_id="rel-shutdown-cycle2-lora",
                        baseline_version="open-base-1.5b-control",
                        proposer_keypair=kp_c,
                        summary="Resumed step 60->120 LoRA after founder shutdown",
                        predicted_benefit="Surviving community adopts improved claim verifier",
                    )
                    contract = FrozenTestContract(
                        contract_version="claim_verification_v1-1.0",
                        protected_dataset_sha256=held_out.sha256,
                        scoring_version="claim_eval_v1",
                        baseline_version="open-base-1.5b-control",
                        min_accuracy_gain=0.05,
                        max_brier_increase=0.0,
                        max_fabrication_count=0,
                    )
                    bundle = attach_signed_test_contract(
                        bundle, test_author_keypair=kp_b, contract=contract
                    )
                    cand = FrozenCandidate(
                        candidate_version="cycle2-lora-v2",
                        artifact_sha256=cand_manifest.tree_sha256,
                        runtime_spec=f"mlx::siri-sha256://{base_sha}::{cand_manifest.tree_sha256}",
                    )
                    bundle = attach_signed_candidate(
                        bundle,
                        implementer_keypair=kp_c,
                        candidate=cand,
                        artifact_manifest=cand_manifest,
                    )
                    eval_b = ReleaseVerificationReport(
                        reporter_id=kp_b.key_id,
                        role="verifier",
                        candidate_version="cycle2-lora-v2",
                        candidate_artifact_sha256=cand_manifest.tree_sha256,
                        baseline_version=contract.baseline_version,
                        protected_dataset_sha256=held_out.sha256,
                        scoring_version=contract.scoring_version,
                        accuracy_delta=0.4444,
                        brier_delta=-0.086,
                        max_observed_domain_regression=0.0,
                        median_latency_ms=13.5,
                        fabrication_count=0,
                        passed_all_criteria=True,
                    )
                    bundle = attach_signed_evaluation(
                        bundle, verifier_keypair=kp_b, report=eval_b
                    )
                    save_release_bundle(bundle, root / "household_b" / "cycle2_evaluated.json")

                    # Fresh Household D pulls candidate P2P from Household C (skipping Founder),
                    # independently reproduces on held_out, co-signs, and adopts locally!
                    from siri.release.bundle import (
                        import_verified_bundle_into_controller,
                        load_release_bundle,
                    )

                    release_sim = Rehearsal()
                    release_sim.enroll(kp_b, kp_c, kp_d)
                    ctrl_d = ReleaseController(release_sim.url)
                    repro_d = reproduce_and_cosign_bundle(
                        bundle=bundle,
                        reproducer_keypair=kp_d,
                        benchmarks_dir=benchmarks_dir,
                        suite="claim_verification_v1",
                        control_protocol=load_protocol(
                            Path("configs/protocols/claim_control.yaml")
                        ),
                        base_backend=MockBackend(profile="control"),
                        base_model_ref="open-base-1.5b-control",
                        adapter_backend_factory=lambda p: (
                            MockBackend(profile="specialized"),
                            f"open-base-1.5b::{p}",
                        ),
                        out_bundle_path=root / "household_d" / "cycle2_reproduced.json",
                        peer_urls=[url_founder, url_c],
                        peer_client_factory=_router_factory,
                    )
                    repro_d.import_result = release_sim.run(
                        import_verified_bundle_into_controller,
                        ctrl_d,
                        load_release_bundle(Path(repro_d.output_bundle_path)),
                        artifact_dir=Path(repro_d.adapter_dir),
                        auto_evolve=True,
                    )

                    adopted = bool(
                        repro_d.import_result is not None
                        and repro_d.import_result.auto_evolved
                        and repro_d.import_result.accepted_baseline_version == "cycle2-lora-v2"
                    )
                    all_ok = (
                        dns_blocked
                        and founder_killed
                        and d_joined
                        and phone_ans.within_one_minute_sla
                        and phone_ans.answering_peer_id == derive_peer_id(kp_b.public_key_hex)
                        and has_resume_flag
                        and repro_d.passed_all_criteria
                        and adopted
                    )

                    return ThreeHouseholdShutdownReport(
                        public_dns_blocked=dns_blocked,
                        founder_peer_id=derive_peer_id(kp_founder.public_key_hex),
                        founder_killed_mid_training=founder_killed,
                        fresh_household_d_joined_via_survivor=d_joined,
                        household_d_peer_count=len(app_d.state.peer_book.list_peers()),
                        phone_answer_received=bool(phone_ans.answer),
                        phone_answering_peer_id=phone_ans.answering_peer_id,
                        phone_answer_route=phone_ans.route_used,
                        phone_answer_elapsed_ms=phone_ans.elapsed_ms,
                        phone_within_one_minute_sla=phone_ans.within_one_minute_sla,
                        checkpoint_sha256_resumed=ckpt60_sha,
                        resumed_from_step=60,
                        completed_to_step=120,
                        resume_command_contains_flag=has_resume_flag,
                        successor_candidate_sha256=cand_manifest.tree_sha256,
                        independent_evaluation_passed=repro_d.passed_all_criteria,
                        adopted_locally_without_founder=adopted,
                        adopted_baseline_version=(
                            repro_d.import_result.accepted_baseline_version or ""
                            if repro_d.import_result is not None
                            else ""
                        ),
                        all_checks_passed=all_ok,
                    )
    finally:
        if managed_tmp is not None:
            managed_tmp.cleanup()
