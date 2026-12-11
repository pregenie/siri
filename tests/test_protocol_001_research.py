"""Conformance tests for SIRI Self-Improvement Protocol 001 integration."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from siri.cli import app
from siri.eval.dataset import load_benchmark
from siri.inference.mock import MockBackend
from siri.release.schema import FrozenCandidate, FrozenTestContract, ReleaseVerificationReport
from siri.release.state_machine import ReleaseController
from siri.research.allocator import (
    ResearchAllocatorController,
    compare_allocator_vs_equal_split,
    evaluate_halfway_checkpoint,
    rank_problem_queue,
)
from siri.research.network_impact import (
    JudgeValidationCase,
    compute_stratified_network_impact,
    validate_candidate_evaluator,
)
from siri.research.recursive_m0_m1 import (
    run_causal_isolation_probe,
    run_matched_checkpoint_recursive_experiment,
)
from siri.research.schema import (
    ProblemProposal,
    ResourcePoolLedger,
    SubgroupOutcome,
)
from siri.specialization.protocols import load_protocol


def test_protocol_001_worked_decision_concurrent_pools_and_tier1_precedence(
    tmp_path: Path,
) -> None:
    # Exact worked decision from Protocol 001 Section 1:
    # Code change: 4000 * 0.80 * 0.05 / 8h = 20.0 verified successes/hr
    # Adapter:     10000 * 0.50 * 0.04 / 20h = 10.0 verified successes/hr
    code_prop = ProblemProposal(
        problem_id="source-lineage-code",
        title="Source lineage retrieval code",
        objective="Preserve origin IDs in retrieval",
        pillars=["Truth", "Engineering"],
        priority_tier="3_marginal_benefit",
        intervention_type="code",
        current_level=1,
        scarce_pool="cpu_hours",
        eligible_cases=4000,
        prob_transfer=0.80,
        abs_gain_if_transfers=0.05,
        gain_uncertainty_low=0.04,
        gain_uncertainty_high=0.06,
        estimated_next_increment_hours=8.0,
    )
    adapter_prop = ProblemProposal(
        problem_id="truth-lora-adapter",
        title="Truth LoRA adapter",
        objective="Train adapter weights",
        pillars=["Truth", "Efficiency"],
        priority_tier="3_marginal_benefit",
        intervention_type="weights",
        current_level=2,
        scarce_pool="cpu_hours",
        eligible_cases=10000,
        prob_transfer=0.50,
        abs_gain_if_transfers=0.04,
        gain_uncertainty_low=0.03,
        gain_uncertainty_high=0.05,
        estimated_next_increment_hours=20.0,
    )
    assert code_prop.expected_additional_verified_successes == 160.0
    assert code_prop.expected_return_per_hour == 20.0
    assert adapter_prop.expected_additional_verified_successes == 200.0
    assert adapter_prop.expected_return_per_hour == 10.0

    # With 8 allocatable CPU hours, code wins and adapter is deferred (still eligible)
    db_url = f"sqlite:///{tmp_path / 'research.db'}"
    ctrl = ResearchAllocatorController(db_url)
    cpu_ledger_8h = ResourcePoolLedger(
        pool_kind="cpu_hours",
        total_device_hours=12.0,
        owner_reserve_hours=1.0,
        live_serving_and_fallback_hours=0.3333,
        verification_reserve_fraction=0.25,
    )
    assert cpu_ledger_8h.allocatable_experiment_hours == 8.0
    plan = ctrl.allocate_checkpoint(
        proposals=[adapter_prop, code_prop],
        ledgers=[cpu_ledger_8h],
        persist=True,
    )
    assert [d.problem_id for d in plan.selected_decisions] == ["source-lineage-code"]
    assert plan.selected_decisions[0].best_alternative_passed_over == "truth-lora-adapter"
    assert "truth-lora-adapter" in plan.deferred_problem_ids
    assert len(ctrl.list_decisions()) == 1

    # When on DIFFERENT scarce pools (cpu_hours vs accelerator_hours), BOTH run concurrently!
    accel_adapter = adapter_prop.model_copy(update={"scarce_pool": "accelerator_hours"})
    accel_ledger = ResourcePoolLedger(
        pool_kind="accelerator_hours",
        total_device_hours=30.0,
        owner_reserve_hours=2.0,
        live_serving_and_fallback_hours=1.0,
        verification_reserve_fraction=0.25,
    )
    plan_concurrent = ctrl.allocate_checkpoint(
        proposals=[code_prop, accel_adapter],
        ledgers=[cpu_ledger_8h, accel_ledger],
        persist=False,
    )
    assert set(plan_concurrent.concurrent_pools_used) == {"cpu_hours", "accelerator_hours"}
    assert len(plan_concurrent.selected_decisions) == 2

    # Tier-1 broken requirement takes strict precedence in affected pool while unrelated pool runs
    broken_req = ProblemProposal(
        problem_id="restore-live-1min-sla",
        title="Restore 1-minute live SLA",
        objective="Fix timeout regression",
        pillars=["Efficiency"],
        priority_tier="1_restore_requirement",
        intervention_type="code",
        scarce_pool="cpu_hours",
        estimated_next_increment_hours=2.0,
        broken_requirement_detail="Live SLA dropped below 95% on CPU nodes.",
    )
    ranked = rank_problem_queue([code_prop, broken_req])
    assert ranked[0].problem_id == "restore-live-1min-sla"
    plan_t1 = ctrl.allocate_checkpoint(
        proposals=[code_prop, accel_adapter, broken_req],
        ledgers=[cpu_ledger_8h, accel_ledger],
        persist=False,
    )
    selected_ids = [d.problem_id for d in plan_t1.selected_decisions]
    assert "restore-live-1min-sla" in selected_ids
    assert "source-lineage-code" not in selected_ids  # paused in affected CPU pool
    assert "truth-lora-adapter" in selected_ids  # unrelated accelerator pool proceeds!


def test_halfway_deliberate_stopping_and_allocator_vs_equal_split() -> None:
    verdict_neg, _, returned, _ = evaluate_halfway_checkpoint(
        authorized_hours=4.0,
        spent_hours=2.0,
        observed_gain=-0.04,
        min_useful_gain=0.03,
        decisive_negative=True,
    )
    assert verdict_neg == "stop_negative"
    assert returned == 2.0

    verdict_park, _, returned_p, _ = evaluate_halfway_checkpoint(
        authorized_hours=4.0,
        spent_hours=1.0,
        observed_gain=0.01,
        min_useful_gain=0.03,
        awaiting_observation=True,
    )
    assert verdict_park == "park_waiting"
    assert returned_p == 3.0

    verdict_scale, next_lvl, _, _ = evaluate_halfway_checkpoint(
        authorized_hours=4.0,
        spent_hours=2.0,
        observed_gain=0.08,
        min_useful_gain=0.03,
        current_level=2,
    )
    assert verdict_scale == "scale"
    assert next_lvl == 3

    proposals = [
        ProblemProposal(
            problem_id="high-return-code",
            title="High-return provenance code",
            objective="Fix origin deduplication",
            pillars=["Truth"],
            priority_tier="3_marginal_benefit",
            intervention_type="code",
            eligible_cases=5000,
            prob_transfer=0.8,
            abs_gain_if_transfers=0.06,
            estimated_next_increment_hours=8.0,
        ),
        ProblemProposal(
            problem_id="low-return-weights",
            title="Low-return weight experiment",
            objective="Slow fine-tune",
            pillars=["Truth"],
            priority_tier="3_marginal_benefit",
            intervention_type="weights",
            eligible_cases=2000,
            prob_transfer=0.3,
            abs_gain_if_transfers=0.02,
            estimated_next_increment_hours=8.0,
        ),
    ]
    cmp = compare_allocator_vs_equal_split(proposals=proposals, total_budget_hours=8.0)
    assert cmp.protocol_001_outperforms_baseline is True
    assert cmp.net_verified_success_gain > 0.0
    assert cmp.is_simulation is True


def test_stratified_network_impact_catches_hidden_phone_regression_and_rolls_back(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'release_rollback.db'}"
    ctrl = ReleaseController(db_url)
    # Promote a candidate so we can verify real ReleaseController.rollback() fires!
    ctrl.propose_change(
        release_id="rel-v1",
        baseline_version="model-v0",
        proposer_id="proposer-a",
        summary="Test candidate",
        predicted_benefit="Gain on GPU",
    )
    contract = FrozenTestContract(
        contract_version="c1",
        protected_dataset_sha256="sha-1",
        scoring_version="s1",
        baseline_version="model-v0",
    )
    ctrl.freeze_tests(release_id="rel-v1", test_author_id="author-b", contract=contract)
    cand = FrozenCandidate(
        candidate_version="model-v1",
        artifact_sha256="cand-sha-1",
        runtime_spec="mlx",
    )
    ctrl.freeze_candidate(release_id="rel-v1", implementer_id="impl-a", candidate=cand)
    ev = ReleaseVerificationReport(
        reporter_id="verifier-b",
        role="verifier",
        candidate_version="model-v1",
        candidate_artifact_sha256="cand-sha-1",
        baseline_version="model-v0",
        protected_dataset_sha256="sha-1",
        scoring_version="s1",
        accuracy_delta=0.10,
        brier_delta=-0.05,
        max_observed_domain_regression=0.0,
        median_latency_ms=200.0,
    )
    ctrl.submit_evaluation(release_id="rel-v1", report=ev)
    ctrl.submit_reproduction(
        release_id="rel-v1",
        report=ev.model_copy(update={"role": "reproducer", "reporter_id": "reproducer-c"}),
    )
    ctrl.auto_evolve_on_proof(release_id="rel-v1", proof_sha256="proof-sha-1")
    promoted_baseline = ctrl.get_accepted_baseline()
    assert promoted_baseline is not None
    assert promoted_baseline.current_version == "model-v1"

    # Busy GPU service gains +10%, but low-RAM phones regress -15% with timeouts in denominator!
    impact = compute_stratified_network_impact(
        candidate_version="model-v1",
        baseline_version="model-v0",
        subgroups=[
            SubgroupOutcome(
                domain="claim_verification",
                hardware_class="gpu_workstation",
                locality="local",
                connection_quality="lan_high",
                total_attempted=200,
                completed_and_verified=200,
                verified_successes=180,
                within_one_minute_sla_count=200,
                baseline_success_rate=0.80,
            ),
            SubgroupOutcome(
                domain="trust_commitment",
                hardware_class="phone",
                locality="remote",
                connection_quality="constrained_relay",
                total_attempted=20,
                completed_and_verified=16,
                verified_successes=11,
                timed_out_count=3,
                unreachable_count=1,
                within_one_minute_sla_count=17,
                baseline_success_rate=0.70,
            ),
        ],
        required_domains=["claim_verification", "trust_commitment", "economics_valuation"],
        controller=ctrl,
    )
    assert impact.total_non_completed_in_denominator == 4
    assert impact.workload_weighted_delta > 0.0  # workload-weighted looks positive!
    assert impact.hides_subgroup_regression is True  # equal-domain & subgroup catch the loss!
    assert impact.missing_coverage_domains == ["economics_valuation"]
    assert impact.rollback_triggered is True
    rolled_baseline = ctrl.get_accepted_baseline()
    assert rolled_baseline is not None
    assert rolled_baseline.current_version == "model-v0"


def test_changing_the_judge_meta_validation_blocks_retroactive_credit() -> None:
    cases = [
        JudgeValidationCase(
            case_id="fault-1",
            kind="seeded_fault",
            model_output_json=json.dumps({"answer": "supported", "cited_records": ["R99"]}),
            expected_flag_or_label="reject",
        ),
        JudgeValidationCase(
            case_id="mem-1",
            kind="memorization_probe",
            model_output_json=json.dumps({"answer": "dev-memorized-verbatim"}),
            expected_flag_or_label="reject",
        ),
        JudgeValidationCase(
            case_id="del-1",
            kind="delayed_outcome",
            model_output_json=json.dumps({"answer": "supported", "cited_records": ["R1", "R2"]}),
            expected_flag_or_label="accept",
        ),
    ]

    # Incumbent misses seeded fault & memorization probe; candidate catches both!
    def incumbent(_raw: str) -> str:
        return "accept"

    def candidate(raw: str) -> str:
        if "R99" in raw or "memorized" in raw:
            return "reject"
        return "accept"

    res = validate_candidate_evaluator(
        incumbent_version="judge-v1",
        candidate_version="judge-v2",
        proposing_model_id="candidate-m1",
        incumbent_judge=incumbent,
        candidate_judge=candidate,
        validation_cases=cases,
    )
    assert res.promoted is True
    assert res.retroactive_credit_blocked is True
    assert res.disagreement_count == 2
    assert res.seeded_fault_detection_rate_candidate == 1.0
    assert res.memorization_detection_rate_candidate == 1.0


def test_causal_probe_matched_m0_vs_m1_recursion_and_cli(tmp_path: Path) -> None:
    bdir = Path("benchmarks")
    dev_ds = load_benchmark(bdir, suite="claim_verification_v1", split="dev")
    mdev = load_benchmark(bdir, suite="claim_verification_v1", split="meta_dev")
    mho = load_benchmark(bdir, suite="claim_verification_v1", split="meta_held_out")
    proto = load_protocol(Path("configs/protocols/claim_control.yaml"))

    # Level-1 causal isolation probe on dev
    probe = run_causal_isolation_probe(
        dev_dataset=dev_ds,
        backend=MockBackend(profile="control"),
        model_ref="m0-control",
        control_protocol=proto,
    )
    assert probe.with_direct_provenance_accuracy > probe.base_accuracy
    assert probe.recommended_intervention == "retrieval_or_code_first"

    # Protocol 001 First Recursive Experiment: M0 vs M1 from identical starting checkpoint
    rec = run_matched_checkpoint_recursive_experiment(
        meta_dev=mdev,
        meta_held_out=mho,
        parent_m0_backend=MockBackend(profile="control"),
        parent_m0_ref="m0-control",
        child_m1_backend=MockBackend(profile="specialized"),
        child_m1_ref="m1-specialized",
        starting_checkpoint_backend=MockBackend(profile="control"),
        starting_checkpoint_ref="shared-start-ckpt",
        control_protocol=proto,
        budget_calls_per_arm=30,
        artifacts_dir=tmp_path / "artifacts",
    )
    assert rec.end_user_model_improved is True
    assert rec.completed_generation_m0_m1_m2 is True
    assert rec.parent_arm.starting_checkpoint_ref == rec.child_arm.starting_checkpoint_ref
    assert rec.researcher_improvement_verdict in {
        "demonstrated_researcher_gain",
        "inconclusive",
        "regression",
    }

    # CLI integration check: siri research cycle, recursive-m0-m1 & history
    runner = CliRunner()
    env = {
        "SIRI_DATABASE_URL": f"sqlite:///{tmp_path / 'p001_cli.db'}",
        "SIRI_ARTIFACTS_DIR": str(tmp_path / "artifacts"),
        "COLUMNS": "160",
    }
    r_cycle = runner.invoke(app, ["research", "cycle", "--backend", "mock"], env=env)
    assert r_cycle.exit_code == 0, r_cycle.stdout
    assert "Protocol 001 Autonomous Allocation" in r_cycle.stdout

    r_hist = runner.invoke(app, ["research", "history"], env=env)
    assert r_hist.exit_code == 0, r_hist.stdout
    assert "Protocol 001 Research Decision Ledger" in r_hist.stdout

    r_rec = runner.invoke(
        app,
        ["research", "recursive-m0-m1", "--backend", "mock", "--budget-calls", "30"],
        env=env,
    )
    assert r_rec.exit_code == 0, r_rec.stdout
    assert "Record 1 (End-User Gain)" in r_rec.stdout
    assert "Record 3 (Researcher Improvement)" in r_rec.stdout
