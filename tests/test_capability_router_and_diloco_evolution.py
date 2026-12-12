"""Independent state-machine tests for Capability Router, Optimality Audit & DiLoCo."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.pool.capability_router import (
    RoutingPolicyParams,
    TrainingJobCapabilitySpec,
    plan_training_topology,
    young_daly_checkpoint_seconds,
)
from siri.pool.routing_evolution import (
    audit_routing_optimality,
    build_benchmark_routing_replay_splits,
    evolve_routing_policy,
)
from siri.pool.schema import StandingPolicy, UnitSpec
from siri.pool.state_machine import PoolScheduler
from siri.release.schema import FrozenCandidate, FrozenTestContract, ReleaseVerificationReport
from siri.release.state_machine import ReleaseController
from siri.specialization.diloco import (
    SiteAdapterSubmission,
    evaluate_diloco_merge_promotion_gate,
    merge_site_lora_updates,
)


def test_pool_state_machine_capability_routing_scarcity_and_no_training_split(
    tmp_path: Path,
) -> None:
    """PoolScheduler MUST hold GPU training in WaitingForCapacity when only phone/CPU online."""
    sched = PoolScheduler(database_url=f"sqlite:///{tmp_path / 'cap_pool.db'}")

    # 1. Enroll only a phone + CPU laptop (neither has an accelerator!)
    sched.enroll_device(
        device_id="phone-1",
        owner_id="owner-a",
        hardware_class="phone",
        available=True,
        offered_memory_gb=4.0,
        policy=StandingPolicy(
            allowed_workload_classes=["lora_training"],
            max_memory_gb=4.0,
            require_verified_evidence=False,
            site_id="site-a",
            accelerator_kind="none",
            measured_tok_s=2.0,
        ),
    )
    sched.enroll_device(
        device_id="cpu-old",
        owner_id="owner-b",
        hardware_class="old_pc",
        available=True,
        offered_memory_gb=16.0,
        policy=StandingPolicy(
            allowed_workload_classes=["lora_training"],
            max_memory_gb=16.0,
            require_verified_evidence=False,
            site_id="site-b",
            accelerator_kind="none",
            measured_tok_s=3.0,
        ),
    )

    # 2. Submit stateful GPU LoRA training unit requiring apple_silicon|cuda & 12 GB RAM
    cap_spec = TrainingJobCapabilitySpec(
        base_model_ref="mlx-community/Qwen2.5-1.5B-Instruct-4bit",
        required_memory_gb=12.0,
        required_accelerators=["apple_silicon", "cuda"],
        local_train_minutes=15.0,
        is_training_unit=True,
    )
    sched.submit_job(
        job_id="job-lora-1",
        requester_id="owner-a",
        origin_device_id="phone-1",
        workload_class="lora_training",
        workload_version="v1",
        goal="Train LoRA adapter on capable accelerator",
        completion_condition="Independent verifier confirms adapter",
        required_independent_evidence=0,
        units=[
            UnitSpec(
                unit_id="u-train-1",
                required_memory_gb=12.0,
                splittable=True,  # even if flagged splittable, training units must NOT split!
                payload={"capability_requirements": cap_spec.model_dump()},
            )
        ],
    )
    sched.tick()
    st_wait = sched.get_job_status("job-lora-1")
    assert st_wait.state == "WaitingForCapacity"
    assert st_wait.unmet_requirement is not None
    assert "compatible_training_worker" in st_wait.unmet_requirement

    # 3. Enroll TWO capable accelerators: cold-cache slow-WAN GPU vs warm-cache M4 Pro
    sched.enroll_device(
        device_id="gpu-cold",
        owner_id="owner-c",
        hardware_class="gpu_workstation",
        available=True,
        offered_memory_gb=24.0,
        policy=StandingPolicy(
            allowed_workload_classes=["lora_training"],
            max_memory_gb=24.0,
            require_verified_evidence=False,
            site_id="site-c",
            accelerator_kind="cuda",
            measured_tok_s=100.0,
            upload_mbps=5.0,
            cached_model_refs=[],
        ),
    )
    sched.enroll_device(
        device_id="mac-warm",
        owner_id="owner-d",
        hardware_class="laptop",
        available=True,
        offered_memory_gb=24.0,
        policy=StandingPolicy(
            allowed_workload_classes=["lora_training"],
            max_memory_gb=24.0,
            require_verified_evidence=False,
            site_id="site-d",
            accelerator_kind="apple_silicon",
            measured_tok_s=90.0,
            upload_mbps=60.0,
            cached_model_refs=["mlx-community/Qwen2.5-1.5B-Instruct-4bit"],
        ),
    )
    sched.tick()
    u = sched.list_units("job-lora-1")[0]
    assert u.state == "Leased"
    # Warm-cache M4 Pro beats cold-cache slow-WAN GPU mathematically!
    assert u.leased_device_id == "mac-warm"

    # 4. OOM on stateful training unit raises required_memory_gb instead of splitting
    sched.start_unit(unit_id="u-train-1", device_id="mac-warm", lease_generation=u.lease_generation)
    children = sched.report_memory_exhaustion(
        unit_id="u-train-1",
        device_id="mac-warm",
        lease_generation=u.lease_generation,
        observed_required_memory_gb=32.0,
        split_payloads=[{"half": 1}, {"half": 2}],
    )
    assert children == []
    assert sched.list_units("job-lora-1")[0].required_memory_gb == 32.0


def test_young_daly_and_diloco_straggler_pruning_mathematics() -> None:
    ckpt = young_daly_checkpoint_seconds(save_seconds=0.25, interruption_hazard_per_hr=0.5)
    assert 40.0 <= ckpt <= 80.0

    dev_cases, _ = build_benchmark_routing_replay_splits()
    short_case = dev_cases[0]
    long_case = dev_cases[1]
    straggler_case = dev_cases[2]

    pol = RoutingPolicyParams()
    p_short = plan_training_topology(devices=short_case.devices, job=short_case.job, policy=pol)
    assert p_short.mode == "single_site_parallel"
    assert p_short.selected_device_ids == ["mac-a"]

    p_long = plan_training_topology(devices=long_case.devices, job=long_case.job, policy=pol)
    assert p_long.mode == "site_local_diloco"
    assert len(p_long.selected_device_ids) == 3
    assert p_long.predicted_net_speedup > 2.0

    p_strag = plan_training_topology(
        devices=straggler_case.devices, job=straggler_case.job, policy=pol
    )
    assert p_strag.mode == "site_local_diloco"
    assert "slow-c" in p_strag.pruned_device_ids
    assert "slow-c" not in p_strag.selected_device_ids


def test_optimality_audit_proof_gated_ai_evolution_and_rollback(tmp_path: Path) -> None:
    dev_cases, ho_cases = build_benchmark_routing_replay_splits()
    # Overlapping dev/held_out MUST raise leakage error
    with pytest.raises(ValueError, match="Held-out leakage"):
        evolve_routing_policy(
            incumbent=RoutingPolicyParams(),
            dev_cases=dev_cases,
            held_out_cases=dev_cases,
        )

    conservative = RoutingPolicyParams(
        policy_version="router-v1.0-conservative",
        min_diloco_local_minutes=60.0,
        max_comm_overhead_ratio=0.05,
        min_multi_site_speedup=1.50,
        merge_efficiency_alpha=0.70,
    )
    res = evolve_routing_policy(
        incumbent=conservative,
        dev_cases=dev_cases,
        held_out_cases=ho_cases,
    )
    assert res.promoted is True
    assert res.candidate_constraint_violations == 0
    assert res.reproduced_matches is True
    assert res.candidate_held_out_gap_pct < res.incumbent_held_out_gap_pct
    assert res.proof_sha256 is not None

    # Evolved policy integrates into PoolScheduler with instant one-step rollback!
    sched = PoolScheduler(database_url=f"sqlite:///{tmp_path / 'evolve_pool.db'}")
    old_ver = sched.routing_policy.policy_version
    sched.update_routing_policy(res.active_policy)
    assert sched.routing_policy.policy_version == res.candidate_version
    assert sched.rollback_routing_policy() is True
    assert sched.routing_policy.policy_version == old_ver

    # Verify CLI smoke
    runner = CliRunner()
    cli_res = runner.invoke(app, ["pool", "evolve-router"], env={"COLUMNS": "160"})
    assert cli_res.exit_code == 0, cli_res.stdout
    assert "Proof-Gated Promoted" in cli_res.stdout
    ho_audit = audit_routing_optimality(policy=res.active_policy, cases=ho_cases)
    assert ho_audit.optimality_gap_pct < 5.0


def test_byzantine_safe_diloco_merge_and_release_controller_gate(tmp_path: Path) -> None:
    """Poisoned/inverted/unsigned/NaN sites rejected; merged adapter gated by ReleaseController."""
    subs = [
        SiteAdapterSubmission(
            site_id="site-a",
            owner_id="owner-a",
            base_model_ref="qwen25-1.5b",
            adapter_sha256="sha-a",
            local_steps=100,
            weights={"lora_a": [0.10, 0.20, 0.30], "lora_b": [0.05, 0.15]},
        ),
        SiteAdapterSubmission(
            site_id="site-b",
            owner_id="owner-b",
            base_model_ref="qwen25-1.5b",
            adapter_sha256="sha-b",
            local_steps=100,
            weights={"lora_a": [0.12, 0.18, 0.32], "lora_b": [0.06, 0.14]},
        ),
        SiteAdapterSubmission(
            site_id="site-c",
            owner_id="owner-c",
            base_model_ref="qwen25-1.5b",
            adapter_sha256="sha-c",
            local_steps=100,
            weights={"lora_a": [0.11, 0.19, 0.28], "lora_b": [0.04, 0.16]},
        ),
        # Byzantine exploded norm attacker
        SiteAdapterSubmission(
            site_id="site-poison-norm",
            owner_id="evil-1",
            base_model_ref="qwen25-1.5b",
            adapter_sha256="sha-evil1",
            local_steps=100,
            weights={"lora_a": [50.0, 50.0, 50.0], "lora_b": [50.0, 50.0]},
        ),
        # Byzantine inverted-direction attacker
        SiteAdapterSubmission(
            site_id="site-poison-dir",
            owner_id="evil-2",
            base_model_ref="qwen25-1.5b",
            adapter_sha256="sha-evil2",
            local_steps=100,
            weights={"lora_a": [-0.15, -0.20, -0.30], "lora_b": [-0.05, -0.15]},
        ),
        # Unsigned site
        SiteAdapterSubmission(
            site_id="site-unsigned",
            owner_id="evil-3",
            base_model_ref="qwen25-1.5b",
            adapter_sha256="sha-evil3",
            local_steps=100,
            weights={"lora_a": [0.1, 0.2, 0.3], "lora_b": [0.05, 0.15]},
            signature_verified=False,
        ),
    ]
    merged = merge_site_lora_updates(subs, expected_base_model_ref="qwen25-1.5b")
    assert merged.accepted_sites == ["site-a", "site-b", "site-c"]
    assert "site-poison-norm" in merged.rejected_sites
    assert "site-poison-dir" in merged.rejected_sites
    assert "site-unsigned" in merged.rejected_sites
    assert abs(merged.merged_weights["lora_a"][0] - 0.11) < 1e-6

    # Gate refuses merge if averaging underperforms best single site!
    hold_gate = evaluate_diloco_merge_promotion_gate(
        baseline_accuracy=0.51,
        single_site_accuracies={"site-a": 0.78, "site-b": 0.74},
        merged_accuracy=0.75,
        merged_fabrications=0,
        merged_max_domain_regression=0.0,
    )
    assert hold_gate.recommended_action == "retain_best_single_site"

    # Gate approves when merged beats BOTH baseline and best single site -> ReleaseController
    pass_gate = evaluate_diloco_merge_promotion_gate(
        baseline_accuracy=0.51,
        single_site_accuracies={"site-a": 0.78, "site-b": 0.76},
        merged_accuracy=0.81,
        merged_fabrications=0,
        merged_max_domain_regression=0.0,
    )
    assert pass_gate.recommended_action == "promote_merged"

    rel = ReleaseController(database_url=f"sqlite:///{tmp_path / 'diloco_rel.db'}")
    rel.propose_change(
        release_id="rel-diloco-1",
        baseline_version="base-v0",
        proposer_id="site-a",
        summary="Cross-site DiLoCo merged adapter",
        predicted_benefit="Beats best single site cleanly",
    )
    contract = FrozenTestContract(
        contract_version="c1",
        protected_dataset_sha256="ho-sha",
        scoring_version="s1",
        baseline_version="base-v0",
    )
    rel.freeze_tests(release_id="rel-diloco-1", test_author_id="indep-author", contract=contract)
    rel.freeze_candidate(
        release_id="rel-diloco-1",
        implementer_id="site-a",
        candidate=FrozenCandidate(
            candidate_version="diloco-merged-v1",
            artifact_sha256=merged.merged_sha256,
            runtime_spec="mlx-lora",
        ),
    )
    rep = ReleaseVerificationReport(
        reporter_id="indep-verifier",
        role="verifier",
        candidate_version="diloco-merged-v1",
        candidate_artifact_sha256=merged.merged_sha256,
        baseline_version="base-v0",
        protected_dataset_sha256="ho-sha",
        scoring_version="s1",
        accuracy_delta=0.30,
        brier_delta=-0.15,
        max_observed_domain_regression=0.0,
        median_latency_ms=350.0,
    )
    rel.submit_evaluation(release_id="rel-diloco-1", report=rep)
    rel.submit_reproduction(
        release_id="rel-diloco-1",
        report=rep.model_copy(update={"role": "reproducer", "reporter_id": "indep-reproducer"}),
    )
    evo = rel.auto_evolve_on_proof(release_id="rel-diloco-1", proof_sha256=merged.merged_sha256)
    assert evo.current_version == "diloco-merged-v1"


def test_site_private_organization_boundary_and_model_license_provenance(tmp_path: Path) -> None:
    """Sensitive site_private jobs MUST NEVER dispatch to external/public GPUs outside boundary."""
    import yaml

    sched = PoolScheduler(database_url=f"sqlite:///{tmp_path / 'org_boundary.db'}")
    # Enroll a fast EXTERNAL public GPU (must NOT receive site_private corp jobs!)
    sched.enroll_device(
        device_id="ext-public-gpu",
        owner_id="external-owner",
        hardware_class="gpu_workstation",
        available=True,
        offered_memory_gb=48.0,
        policy=StandingPolicy(
            allowed_workload_classes=["corp_private_eval"],
            max_memory_gb=48.0,
            require_verified_evidence=False,
            site_id="external-site",
            organization_id="external-org",
            allowed_data_classes=["public"],
            accelerator_kind="cuda",
            measured_tok_s=150.0,
        ),
    )
    priv_spec = TrainingJobCapabilitySpec(
        required_memory_gb=12.0,
        required_accelerators=["apple_silicon", "cuda"],
        data_class="site_private",
        required_organization_id="acme-coop",
        required_site_id="acme-hq",
        is_training_unit=False,
    )
    sched.submit_job(
        job_id="job-private-1",
        requester_id="acme-admin",
        origin_device_id="acme-phone",
        workload_class="corp_private_eval",
        workload_version="v1",
        goal="Private site evaluation",
        completion_condition="Verified inside acme-hq boundary",
        required_independent_evidence=0,
        units=[
            UnitSpec(
                unit_id="u-priv-1",
                required_memory_gb=12.0,
                payload={"capability_requirements": priv_spec.model_dump()},
            )
        ],
    )
    sched.tick()
    st = sched.get_job_status("job-private-1")
    assert st.state == "WaitingForCapacity"
    assert st.unmet_requirement is not None
    assert "authorized_site_boundary" in st.unmet_requirement

    # Enroll an authorized in-boundary device inside acme-coop / acme-hq -> dispatched immediately!
    sched.enroll_device(
        device_id="acme-mac-1",
        owner_id="acme-it",
        hardware_class="laptop",
        available=True,
        offered_memory_gb=24.0,
        policy=StandingPolicy(
            allowed_workload_classes=["corp_private_eval"],
            max_memory_gb=24.0,
            require_verified_evidence=False,
            site_id="acme-hq",
            organization_id="acme-coop",
            allowed_data_classes=["public", "site_private"],
            accelerator_kind="apple_silicon",
            measured_tok_s=85.0,
        ),
    )
    sched.tick()
    u = sched.list_units("job-private-1")[0]
    assert u.state == "Leased"
    assert u.leased_device_id == "acme-mac-1"

    # Verify every model in configs/models.yaml records explicit license & redistribution terms
    reg = yaml.safe_load(Path("configs/models.yaml").read_text(encoding="utf-8"))
    assert len(reg["models"]) >= 10
    for entry in reg["models"]:
        assert entry.get("license"), f"Missing license on {entry['model_id']}"
        assert entry.get("redistribution_terms"), f"Missing redistribution on {entry['model_id']}"
        assert entry.get("source_url"), f"Missing source_url on {entry['model_id']}"
        assert entry.get("training_recipe"), f"Missing training_recipe on {entry['model_id']}"
