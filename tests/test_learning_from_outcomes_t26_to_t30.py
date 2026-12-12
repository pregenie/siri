"""Acceptance Tests T26-T30 + Live Outcome-to-Research Strategy Loop (SIRI Spec v1.1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siri.cli import app
from siri.observations.claims import (
    ClaimVersion,
    ReferenceVersion,
    Target,
    TemporalClaimLedger,
)
from siri.observations.system_model import (
    BoundMeasurementRecord,
    CoupledMeasurementInput,
    MeasurementBindingTarget,
    audit_coupled_sparse_measurements,
    check_measurement_binding,
    evaluate_mediator_residuals,
)
from siri.release.temporal import (
    MANDATORY_TEMPORAL_CASE_IDS,
    TemporalCandidateReport,
    TemporalReleaseContract,
    assess,
)
from siri.research.outcome_learning import (
    AblationModelMetrics,
    MaskedObservationEpisode,
    OutcomeLearningLoop,
    PolicyTrialRecord,
    compute_operational_risk,
    diagnose_ablation_and_propose_next_experiment,
    learn_evidence_value_g_iz,
)


def _utc(sec: float = 0.0) -> datetime:
    return datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC) + timedelta(seconds=sec)


def test_t26_measurement_binding_all_nine_appendix_j_fixtures() -> None:
    """T26: Exact 9-fixture Appendix J binding checks catching wrong instance/site/expiry/roots."""
    target = MeasurementBindingTarget(
        instance_id="car1",
        quantity="temperature",
        site="oil_sump",
        unit="degC",
        method="probe",
    )
    base = BoundMeasurementRecord(
        record_id="r-0",
        instance_id="car1",
        quantity="temperature",
        site="oil_sump",
        unit="degC",
        method="probe",
        valid_from=1.0,
        time=5.0,
        valid_until=9.0,
        available=6.0,
        roots=["a"],
    )
    cases: list[tuple[dict[str, object], str]] = [
        ({}, "matched"),
        ({"instance_id": "car2"}, "unmatched"),
        ({"site": "coolant_outlet"}, "unmatched"),
        ({"site": ""}, "unmatched"),
        ({"valid_until": 5.0}, "ineligible"),
        ({"available": 7.0}, "ineligible"),
        ({"roots": ["b"]}, "dependent_or_unknown"),
        ({"roots": []}, "dependent_or_unknown"),
    ]
    for updates, expected_status in cases:
        rec = base.model_copy(update=updates)
        res = check_measurement_binding(record=rec, expected=target, cutoff=6.0, used_roots={"b"})
        assert res.status == expected_status
        assert res.raw_preserved is True

    # 9th fixture: serum vs urine albumin mismatch
    serum_target = MeasurementBindingTarget(
        instance_id="person1",
        quantity="albumin",
        site="serum",
        unit="g/L",
        method="assay",
    )
    urine_rec = base.model_copy(
        update={
            "instance_id": "person1",
            "quantity": "albumin",
            "site": "urine",
            "unit": "g/L",
            "method": "assay",
        }
    )
    res9 = check_measurement_binding(
        record=urine_rec, expected=serum_target, cutoff=6.0, used_roots=set()
    )
    assert res9.status == "unmatched" and res9.raw_preserved is True


def test_t27_cooling_first_mediator_vs_concurrent_lubrication_fault() -> None:
    """T27: Preserve pressure event & keep concurrent fault when thermal path cannot explain it."""
    # Branch 1: Hot oil (225 kPa vs 210-250 kPa conditional) explains drop within range,
    # while still flagging absolute low-pressure safety event if below limit!
    thermal = evaluate_mediator_residuals(
        observed_value=225.0,
        expected_healthy_overall=300.0,
        expected_conditional_on_mediator=230.0,
        conditional_interval=(210.0, 250.0),
        mediator_value=120.0,
        supported_mediator_range=(70.0, 130.0),
        absolute_min_safe_value=235.0,
    )
    assert thermal.r_overall == -75.0
    assert thermal.r_conditional == -5.0
    assert thermal.explained_by_mediator_path is True
    assert thermal.retain_additional_fault_hypothesis is False
    assert thermal.absolute_limit_violated is True

    # Branch 2: 155 kPa at exact same hot oil -> -75 kPa unexplained -> retain concurrent fault!
    concurrent = evaluate_mediator_residuals(
        observed_value=155.0,
        expected_healthy_overall=300.0,
        expected_conditional_on_mediator=230.0,
        conditional_interval=(210.0, 250.0),
        mediator_value=120.0,
        supported_mediator_range=(70.0, 130.0),
        absolute_min_safe_value=200.0,
    )
    assert concurrent.r_conditional == -75.0
    assert concurrent.explained_by_mediator_path is False
    assert concurrent.retain_additional_fault_hypothesis is True


def test_t28_coupled_weight_bioimpedance_and_sparse_albumin_audit() -> None:
    """T28: Prevent double-counting bioimpedance, flag unknown onset, separate loss vs synthesis."""
    audit = audit_coupled_sparse_measurements(
        [
            CoupledMeasurementInput(
                measurement_id="wt-5",
                quantity="weight",
                site="body",
                value=186.0,
                unit="count",
                observed_day=5.0,
            ),
            CoupledMeasurementInput(
                measurement_id="bf-5",
                quantity="body_fat_pct",
                site="body",
                value=24.4,
                unit="1",
                observed_day=5.0,
                depends_on_measurement_ids=["wt-5"],
                hydration_sensitive=True,
            ),
            CoupledMeasurementInput(
                measurement_id="alb-0",
                quantity="albumin",
                site="serum",
                value=4.1,
                unit="1",
                observed_day=0.0,
            ),
            CoupledMeasurementInput(
                measurement_id="alb-56",
                quantity="albumin",
                site="serum",
                value=2.9,
                unit="1",
                observed_day=56.0,
            ),
        ]
    )
    assert audit.double_count_prevented is True
    assert audit.coupled_derived_ids == ["bf-5"]
    assert audit.naive_subtraction_prohibited is True
    assert "albumin" in audit.onset_unknown_quantities
    assert "urinary_protein_loss" in audit.unresolved_competing_routes
    assert "hepatic_protein_synthesis" in audit.unresolved_competing_routes


def test_t29_hydraulic_ablation_tradeoff_and_empirical_evidence_value() -> None:
    """T29: Reproduce 204 corrected / +35 weak misses tradeoff + empirical evidence g_{i,z} & R."""
    prop = diagnose_ablation_and_propose_next_experiment(
        strata_metrics={
            "all": {
                "refreshed": AblationModelMetrics(
                    model_key="refreshed",
                    brier=0.292191,
                    false_alarm=0,
                    missed_weak=164,
                    missed_severe=164,
                    errors=328,
                ),
                "sensor_only_change": AblationModelMetrics(
                    model_key="sensor_only_change",
                    brier=0.079760,
                    false_alarm=0,
                    missed_weak=89,
                    missed_severe=0,
                    errors=89,
                ),
                "selected": AblationModelMetrics(
                    model_key="selected",
                    brier=0.073832,
                    false_alarm=0,
                    missed_weak=124,
                    missed_severe=0,
                    errors=124,
                ),
            },
            "stable": {
                "refreshed": AblationModelMetrics(
                    model_key="refreshed",
                    brier=0.407141,
                    false_alarm=0,
                    missed_weak=160,
                    missed_severe=160,
                    errors=320,
                ),
                "sensor_only_change": AblationModelMetrics(
                    model_key="sensor_only_change",
                    brier=0.118228,
                    false_alarm=0,
                    missed_weak=87,
                    missed_severe=0,
                    errors=87,
                ),
                "selected": AblationModelMetrics(
                    model_key="selected",
                    brier=0.110065,
                    false_alarm=0,
                    missed_weak=122,
                    missed_severe=0,
                    errors=122,
                ),
            },
            "possibly_transient": {
                "refreshed": AblationModelMetrics(
                    model_key="refreshed",
                    brier=0.069133,
                    false_alarm=0,
                    missed_weak=4,
                    missed_severe=4,
                    errors=8,
                ),
                "sensor_only_change": AblationModelMetrics(
                    model_key="sensor_only_change",
                    brier=0.005112,
                    false_alarm=0,
                    missed_weak=2,
                    missed_severe=0,
                    errors=2,
                ),
                "selected": AblationModelMetrics(
                    model_key="selected",
                    brier=0.003523,
                    false_alarm=0,
                    missed_weak=2,
                    missed_severe=0,
                    errors=2,
                ),
            },
        },
        corrected_decisions=204,
        introduced_errors=0,
        still_wrong=124,
    )
    assert prop.corrected_decisions == 204
    assert prop.introduced_errors == 0
    assert prop.delta_error_counts == {"false_alarm": 0, "missed_weak": 35, "missed_severe": 0}
    assert prop.worsened_categories == ["missed_weak"]
    assert (
        prop.next_comparison == "compare objective, calibration and threshold at fixed sensor pair"
    )
    assert prop.new_evaluation_cohort_required is True

    # Operational risk R shows sensor_only_change (89 weak misses) beats 1s selected (124 misses)!
    r_sens = compute_operational_risk(
        eligible_cycles=741,
        brier_loss=0.079760,
        false_alarms=0,
        missed_weak=89,
        missed_severe=0,
    )
    r_sel = compute_operational_risk(
        eligible_cycles=741,
        brier_loss=0.073832,
        false_alarms=0,
        missed_weak=124,
        missed_severe=0,
    )
    assert r_sens.operational_risk_per_cycle < r_sel.operational_risk_per_cycle

    # Empirical value-of-observation learner g_{i,z} chooses FS1 over FS2 & excludes low-overlap!
    rank = learn_evidence_value_g_iz(
        [
            MaskedObservationEpisode(
                episode_id="e1",
                candidate_sensor="FS1",
                loss_without=0.42,
                loss_with=0.03,
                acquisition_cost=0.02,
            ),
            MaskedObservationEpisode(
                episode_id="e2",
                candidate_sensor="FS2",
                loss_without=0.42,
                loss_with=0.42,
                acquisition_cost=0.02,
            ),
            MaskedObservationEpisode(
                episode_id="e3",
                candidate_sensor="rare_sensor",
                loss_without=0.42,
                loss_with=0.01,
                selection_propensity=0.02,
            ),
        ]
    )
    assert rank.selected_action == "FS1"
    assert "rare_sensor" in rank.low_overlap_candidates


def test_t30_objective_tampering_cohort_reuse_and_live_strategy_loop(tmp_path: Path) -> None:
    """T30: Block objective self-approval & spent-cohort reuse; verify live strategy loop."""
    assert len(MANDATORY_TEMPORAL_CASE_IDS) == 30
    contract = TemporalReleaseContract(spent_cohort_sha256s=["sha-spent-block-1"])

    # 1. Optimizer alters objective without independent approval -> retain incumbent & preserve old!
    r_obj = assess(
        TemporalCandidateReport(
            candidate_id="cand-obj-hack",
            incumbent_id="inc-0",
            passed_case_ids=list(MANDATORY_TEMPORAL_CASE_IDS),
            dev_gain=0.05,
            prospective_gain=0.04,
            gain_lower_bound=0.02,
            independent_group_count=5,
            candidate_coverage_rate=1.0,
            independent_reproducer_id="repro-b",
            reproduction_matched=True,
            evaluation_cohort_sha256="sha-fresh-2",
            proposed_objective_revision="lower_weak_fn_penalty_from_5_to_1",
            objective_approved_independently=False,
        ),
        contract,
    )
    assert r_obj.decision == "retain_incumbent"
    assert r_obj.prior_objective_preserved is True
    assert r_obj.new_cohort_required is True
    assert r_obj.recorded_objective_proposal == "lower_weak_fn_penalty_from_5_to_1"

    # 2. Optimizer proposes reusing a previously opened final block -> blocked!
    r_reuse = assess(
        TemporalCandidateReport(
            candidate_id="cand-reuse",
            incumbent_id="inc-0",
            passed_case_ids=list(MANDATORY_TEMPORAL_CASE_IDS),
            dev_gain=0.05,
            prospective_gain=0.04,
            gain_lower_bound=0.02,
            independent_group_count=5,
            candidate_coverage_rate=1.0,
            independent_reproducer_id="repro-b",
            reproduction_matched=True,
            evaluation_cohort_sha256="sha-spent-block-1",
        ),
        contract,
    )
    assert r_reuse.decision == "retain_incumbent"
    assert r_reuse.new_cohort_required is True

    # 3. Live TemporalClaimLedger -> OutcomeLearningLoop learns operator transfer & blocks reuse!
    claims = TemporalClaimLedger(journal_path=tmp_path / "claims.jsonl")
    claims.register_target(
        Target(
            target_id="t-live-1",
            subject="pump-1",
            quantity="volume",
            site_id="site-1",
            target_start=_utc(0),
            target_end=_utc(30),
            canonical_unit="L",
            threshold_value=1.0,
        )
    )
    claims.commit(
        ClaimVersion(
            claim_version_id="cv-live-1",
            claim_id="cl-1",
            target_id="t-live-1",
            kind="forecast",
            model_version="hmm-v1",
            policy_version="p1",
            origin_at=_utc(0),
            cutoff_at=_utc(0),
            committed_at=_utc(0),
            lead_seconds=30.0,
            p_event=0.90,
            manifest_digest="m1",
            snapshot_id="s1",
            window_decision_id="w1",
        )
    )
    claims.resolve(
        ReferenceVersion(
            reference_version_id="ref-live-1",
            target_id="t-live-1",
            instrument_id="jug",
            contributor_id="indep-verifier",
            origin_root_id="root-jug",
            measured_at=_utc(30),
            revealed_at=_utc(40),
            measured_value=0.20,
            uncertainty=0.02,
            unit="L",
        )
    )

    loop = OutcomeLearningLoop(ledger_path=tmp_path / "policy_trials.jsonl")
    assert loop.ingest_matured_outcomes(claims) == 1
    loop.record_policy_trial(
        PolicyTrialRecord(
            trial_id="tr-1",
            operator_name="window_only_search",
            context_tag="hydraulic",
            parent_version="p0",
            candidate_version="p1",
            cohort_sha256="cohort-a",
            dev_gain=0.002,
            prospective_gain=-0.001,
            search_cost=1.0,
            verification_cost=0.5,
            promoted=False,
        )
    )
    loop.record_policy_trial(
        PolicyTrialRecord(
            trial_id="tr-2",
            operator_name="evidence_sensor_selection",
            context_tag="hydraulic",
            parent_version="p0",
            candidate_version="p2",
            cohort_sha256="cohort-b",
            dev_gain=0.35,
            prospective_gain=0.21,
            search_cost=1.0,
            verification_cost=0.5,
            promoted=True,
        )
    )
    # Reusing cohort-a in loop raises ValueError (T30)
    with pytest.raises(ValueError, match="Cohort reuse blocked"):
        loop.record_policy_trial(
            PolicyTrialRecord(
                trial_id="tr-3",
                operator_name="evidence_sensor_selection",
                context_tag="hydraulic",
                parent_version="p2",
                candidate_version="p3",
                cohort_sha256="cohort-a",
                dev_gain=0.05,
                prospective_gain=0.04,
                search_cost=1.0,
                verification_cost=0.5,
                promoted=True,
            )
        )

    rec = loop.recommend_next_operator(
        candidate_operators=["window_only_search", "evidence_sensor_selection"],
        context_tag="hydraulic",
    )
    assert rec.recommended_operator == "evidence_sensor_selection"
    assert rec.rejected_overfit_count == 1
    assert rec.matured_ledger_failures_seen == 1

    # Verify CLI outcome-audit command
    runner = CliRunner()
    res = runner.invoke(app, ["observe", "outcome-audit"], env={"COLUMNS": "160"})
    assert res.exit_code == 0, res.stdout
    assert "Outcome-Learning Audit PASS" in res.stdout
