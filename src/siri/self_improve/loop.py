"""Closed-loop verified AI self-improvement engine with leakage & approval gates."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import yaml

from siri.eval import challenges
from siri.eval.compare import compare_runs
from siri.eval.dataset import load_benchmark
from siri.eval.limits import panel_study
from siri.eval.runner import EvalRunner
from siri.feasibility import assess
from siri.inference.base import InferenceBackend
from siri.inference.mock import MockBackend
from siri.provenance import sha256_bytes, utc_now
from siri.release.schema import (
    FrozenCandidate,
    FrozenTestContract,
    ReleaseVerificationReport,
)
from siri.release.state_machine import ReleaseController
from siri.self_improve.analyzer import diagnose_dev_run
from siri.self_improve.lessons import SPECIALISTS, lessons, write_regressions
from siri.self_improve.proposer import AIImprovementProposer
from siri.self_improve.schema import (
    ImprovementProposal,
    ImprovementStrategy,
    PromotionStatus,
    SelfImprovementCycleResult,
)
from siri.specialization.dataset_builder import LeakageError, build_sft_dataset
from siri.specialization.leakage import check_dataset_leakage
from siri.specialization.protocols import ProtocolSpec, load_protocol
from siri.storage.models import ProposalRecord
from siri.storage.repository import SiriRepository


class SelfImprovementEngine:
    """Orchestrates diagnose(dev) -> propose -> leakage_gate -> eval(held_out) -> queue."""

    def __init__(
        self,
        *,
        repository: SiriRepository,
        benchmarks_dir: Path,
        artifacts_dir: Path,
    ) -> None:
        self.repository = repository
        self.benchmarks_dir = benchmarks_dir
        self.artifacts_dir = artifacts_dir
        self.eval_runner = EvalRunner(repository=repository, artifacts_dir=artifacts_dir)

    def run_cycle(
        self,
        *,
        parent_model_id: str,
        eval_backend: InferenceBackend,
        eval_model_ref: str,
        researcher_backend: InferenceBackend,
        researcher_model_ref: str,
        base_protocol: ProtocolSpec,
        suite: str = "truth_v1",
        strategy: ImprovementStrategy = "hybrid",
        seed_training_path: Path | None = None,
        control_held_out_run_id: str | None = None,
        temperature: float = 0.0,
        seed: int = 42,
        auto_evolve_on_verified_proof: bool = False,
        standing_policy_ref: str = "standing-auto-evolution-v1",
    ) -> SelfImprovementCycleResult:
        """Execute one verified self-improvement cycle without ever leaking held_out."""
        parent = self.repository.get_model(parent_model_id)
        if parent is None:
            raise ValueError(f"Parent model '{parent_model_id}' is not registered.")

        dev_dataset = load_benchmark(self.benchmarks_dir, suite=suite, split="dev")
        held_out_dataset = load_benchmark(self.benchmarks_dir, suite=suite, split="held_out")
        held_out_path = Path(held_out_dataset.source_path)

        cycle_id = f"cycle-{utc_now().strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
        cycle_dir = self.artifacts_dir / "self_improve" / cycle_id
        cycle_dir.mkdir(parents=True, exist_ok=True)

        # Step 1: Run parent on dev split and diagnose failures (strictly dev-only)
        dev_out = self.eval_runner.run(
            model_id=parent_model_id,
            model_ref=eval_model_ref,
            backend=eval_backend,
            dataset=dev_dataset,
            protocol=base_protocol,
            temperature=temperature,
            seed=seed,
        )
        dev_run = self.repository.get_run(dev_out.run_id)
        if dev_run is None:
            raise RuntimeError(f"Failed to reload dev run {dev_out.run_id}")
        diagnosis = diagnose_dev_run(dev_run)

        dev_panel = challenges.run_panel(
            eval_backend, eval_model_ref, "dev", seed, base_protocol.system_prompt
        )
        (cycle_dir / "dev_panel.json").write_text(dev_panel.model_dump_json(indent=2))
        gaps = write_regressions(cycle_dir, dev_panel)
        diagnosis.challenge_seed = seed
        diagnosis.challenge_failures = gaps
        diagnosis.next_experiments = {k: SPECIALISTS[k] for k in gaps}
        diagnosis.feasibility["evidence"] = assess(panel_study(dev_panel, parent_model_id))
        if dev_out.feasibility is not None:
            diagnosis.feasibility["benchmark"] = dev_out.feasibility
        (cycle_dir / "feasibility.json").write_text(
            json.dumps(
                {k: v.model_dump(mode="json") for k, v in diagnosis.feasibility.items()}, indent=2
            )
        )
        if dev_out.feasibility and not dev_out.feasibility.failures and not gaps:
            # Leave the parent untouched. No researcher call, registration or holdout access.
            result = SelfImprovementCycleResult(
                cycle_id=cycle_id,
                parent_model_id=parent_model_id,
                candidate_model_id=parent_model_id,
                strategy=strategy,
                dev_run_id=dev_out.run_id,
                diagnosis=diagnosis,
                proposal=ImprovementProposal(
                    strategy=strategy, hypothesis="Seek broader coverage before proposing changes."
                ),
                leakage_passed=True,
                promotion_status="inconclusive_no_promotion",
                artifact_dir=str(cycle_dir),
            )
            self._persist_cycle(
                result=result,
                researcher_backend=researcher_backend.name,
                researcher_model_ref=researcher_model_ref,
                cycle_dir=cycle_dir,
            )
            return result
        # Freeze the two fresh batches before a researcher sees the development diagnosis.
        trial_seed = int(sha256_bytes(cycle_id.encode())[:7], 16)
        (cycle_dir / "trial_manifest.json").write_text(
            json.dumps(
                {
                    "seed": trial_seed,
                    "batches": {
                        s: challenges.case_digest(s, trial_seed) for s in challenges.QUALIFICATION
                    },
                }
            )
        )

        # Step 2: AI researcher proposes a falsifiable improvement
        proposer = AIImprovementProposer(
            backend=researcher_backend,
            model_ref=researcher_model_ref,
        )
        proposal = proposer.propose(
            diagnosis=diagnosis,
            current_protocol=base_protocol,
            strategy=strategy,
            seed=seed,
        )

        if strategy in {"sft_data", "hybrid"}:
            proposal.proposed_sft_examples.extend(lessons(set(gaps), seed))
        protected = sorted(set(self.benchmarks_dir.glob("*/*held_out.jsonl")) | {held_out_path})

        # Step 3: Enforce held-out leakage gate on BOTH proposed prompt and proposed SFT examples
        candidate_model_id = f"{parent_model_id}-si-{cycle_id[-6:]}"
        self.repository.register_model(
            model_id=candidate_model_id,
            family=parent.family,
            base_model=parent.base_model,
            role="candidate",
            specialization_mode=("independent" if parent.role == "control" else "cumulative"),
            attributes=sorted(set(parent.attributes) | {"truth"}),
            parent_model_id=parent_model_id,
            hardware_tier=parent.hardware_tier,
            description=f"AI self-improvement candidate ({cycle_id}): {proposal.hypothesis[:200]}",
        )

        leakage_prompts: list[tuple[str | None, str]] = []
        if proposal.proposed_system_prompt:
            for idx, line in enumerate(proposal.proposed_system_prompt.splitlines()):
                stripped = line.strip()
                if len(stripped) >= 20:
                    leakage_prompts.append((f"prompt-line-{idx}", stripped))
        for ex in proposal.proposed_sft_examples:
            leakage_prompts.append((ex.id, ex.prompt))

        leak_report = check_dataset_leakage(leakage_prompts, protected)
        if not leak_report.passed:
            result = SelfImprovementCycleResult(
                cycle_id=cycle_id,
                parent_model_id=parent_model_id,
                candidate_model_id=candidate_model_id,
                strategy=strategy,
                dev_run_id=dev_out.run_id,
                diagnosis=diagnosis,
                proposal=proposal,
                leakage_passed=False,
                leakage_match_count=len(leak_report.matches),
                promotion_status="rejected_leakage",
                artifact_dir=str(cycle_dir),
            )
            self._persist_cycle(
                result=result,
                researcher_backend=researcher_backend.name,
                researcher_model_ref=researcher_model_ref,
                cycle_dir=cycle_dir,
            )
            return result

        # Step 4: Materialize versioned candidate protocol and/or leakage-checked SFT dataset
        candidate_protocol = base_protocol
        protocol_path: Path | None = None
        if proposal.proposed_system_prompt:
            protocol_path = cycle_dir / "proposed_protocol.yaml"
            proto_doc = {
                "name": f"{base_protocol.name}_si_{cycle_id[-6:]}",
                "version": "1.0",
                "role": "specialization",
                "attribute": "truth",
                "description": proposal.hypothesis,
                "system_prompt": proposal.proposed_system_prompt,
            }
            protocol_path.write_text(yaml.safe_dump(proto_doc, sort_keys=False), encoding="utf-8")
            candidate_protocol = load_protocol(protocol_path)

        dataset_dir: Path | None = None
        if proposal.proposed_sft_examples:
            combined_seed = cycle_dir / "combined_sft_seed.jsonl"
            lines: list[str] = []
            if seed_training_path is not None and seed_training_path.exists():
                lines.extend(
                    line.strip()
                    for line in seed_training_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                )
            for ex in proposal.proposed_sft_examples:
                lines.append(ex.model_dump_json())
            combined_seed.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")

            dataset_dir = cycle_dir / "sft_dataset"
            try:
                build_sft_dataset(
                    input_path=combined_seed,
                    output_dir=dataset_dir,
                    protocol=candidate_protocol,
                    held_out_paths=protected,
                    dataset_format="mlx",
                    seed=seed,
                )
            except LeakageError as exc:
                result = SelfImprovementCycleResult(
                    cycle_id=cycle_id,
                    parent_model_id=parent_model_id,
                    candidate_model_id=candidate_model_id,
                    strategy=strategy,
                    dev_run_id=dev_out.run_id,
                    diagnosis=diagnosis,
                    proposal=proposal,
                    leakage_passed=False,
                    leakage_match_count=len(exc.report.matches),
                    protocol_path=str(protocol_path) if protocol_path else None,
                    promotion_status="rejected_leakage",
                    artifact_dir=str(cycle_dir),
                )
                self._persist_cycle(
                    result=result,
                    researcher_backend=researcher_backend.name,
                    researcher_model_ref=researcher_model_ref,
                    cycle_dir=cycle_dir,
                )
                return result

        # Writing examples does not change the parent model. Never score it as a new adapter.
        if protocol_path is None or candidate_protocol.system_prompt == base_protocol.system_prompt:
            result = SelfImprovementCycleResult(
                cycle_id=cycle_id,
                parent_model_id=parent_model_id,
                candidate_model_id=candidate_model_id,
                strategy=strategy,
                dev_run_id=dev_out.run_id,
                diagnosis=diagnosis,
                proposal=proposal,
                leakage_passed=True,
                dataset_dir=str(dataset_dir) if dataset_dir else None,
                promotion_status="inconclusive_no_promotion",
                artifact_dir=str(cycle_dir),
            )
            self._persist_cycle(
                result=result,
                researcher_backend=researcher_backend.name,
                researcher_model_ref=researcher_model_ref,
                cycle_dir=cycle_dir,
            )
            return result

        # Step 5: Independent held-out evaluation (control vs candidate)
        if control_held_out_run_id is not None:
            ctrl_held_out_run = self.repository.get_run(control_held_out_run_id)
            if ctrl_held_out_run is None:
                raise ValueError(f"Control held-out run '{control_held_out_run_id}' not found.")
            if (
                ctrl_held_out_run.model_id != parent_model_id
                or ctrl_held_out_run.model_ref != eval_model_ref
                or ctrl_held_out_run.dataset.split != "held_out"
                or ctrl_held_out_run.dataset.sha256 != held_out_dataset.sha256
                or ctrl_held_out_run.protocol_sha256 != base_protocol.sha256
                or ctrl_held_out_run.seed != seed
                or ctrl_held_out_run.temperature != temperature
                or ctrl_held_out_run.model_digest != dev_run.model_digest
            ):
                raise ValueError("Stored control does not match this model, protocol or panel.")
        else:
            ctrl_ho_out = self.eval_runner.run(
                model_id=parent_model_id,
                model_ref=eval_model_ref,
                backend=eval_backend,
                dataset=held_out_dataset,
                protocol=base_protocol,
                temperature=temperature,
                seed=seed,
            )
            ctrl_held_out_run = self.repository.get_run(ctrl_ho_out.run_id)
            if ctrl_held_out_run is None:
                raise RuntimeError("Failed to reload control held-out run.")

        # For offline mock verification, evaluate the newly specialized candidate under
        # MockBackend(profile="specialized") when the candidate produced a new protocol.
        candidate_backend: InferenceBackend = eval_backend
        if isinstance(eval_backend, MockBackend) and protocol_path is not None:
            candidate_backend = MockBackend(profile="specialized")

        cand_ho_out = self.eval_runner.run(
            model_id=candidate_model_id,
            model_ref=eval_model_ref,
            backend=candidate_backend,
            dataset=held_out_dataset,
            protocol=candidate_protocol,
            temperature=temperature,
            seed=seed,
        )
        cand_held_out_run = self.repository.get_run(cand_ho_out.run_id)
        if cand_held_out_run is None:
            raise RuntimeError("Failed to reload candidate held-out run.")

        comparison = compare_runs(ctrl_held_out_run, cand_held_out_run)
        pairs = challenges.compare_panels(
            eval_backend,
            eval_model_ref,
            candidate_backend,
            eval_model_ref,
            trial_seed,
            base_protocol.system_prompt,
            candidate_protocol.system_prompt,
        )
        challenge_failures = challenges.failures(pairs, trial_seed)
        evidence = json.dumps([pair.model_dump() for pair in pairs], sort_keys=True)
        (cycle_dir / "qualification.json").write_text(evidence)
        challenge_sha = sha256_bytes(evidence.encode())
        reproducer_run_id: str | None = None
        release_id: str | None = None
        proof_sha: str | None = None

        if challenge_failures:
            promotion_status: PromotionStatus = "rejected_regression"
        elif comparison.verdict == "demonstrated_improvement":
            # A second call to one runtime is only a rehearsal. Real releases need signed peers.
            if auto_evolve_on_verified_proof and isinstance(eval_backend, MockBackend):
                # Independent double-check pass (Reproducer #2) on identical frozen held_out
                repro_out = self.eval_runner.run(
                    model_id=candidate_model_id,
                    model_ref=eval_model_ref,
                    backend=candidate_backend,
                    dataset=held_out_dataset,
                    protocol=candidate_protocol,
                    temperature=temperature,
                    seed=seed,
                )
                repro_run = self.repository.get_run(repro_out.run_id)
                if repro_run is None:
                    raise RuntimeError("Failed to reload reproducer held-out run.")
                reproducer_run_id = repro_run.run_id
                repro_cmp = compare_runs(ctrl_held_out_run, repro_run)

                release_id = f"rel-{cycle_id}"
                artifact_sha = candidate_protocol.sha256
                ctrl = ReleaseController(self.repository.database_url, track=suite)
                ctrl.propose_change(
                    release_id=release_id,
                    baseline_version=parent_model_id,
                    proposer_id=f"researcher:{researcher_model_ref}",
                    summary=proposal.hypothesis,
                    predicted_benefit=proposal.hypothesis,
                )
                ctrl.freeze_tests(
                    release_id=release_id,
                    test_author_id="independent-benchmark-author",
                    contract=FrozenTestContract(
                        contract_version=f"{suite}-1.0",
                        protected_dataset_sha256=held_out_dataset.sha256,
                        scoring_version="siri-eval-1.0",
                        baseline_version=parent_model_id,
                        min_accuracy_gain=0.01,
                        max_brier_increase=0.0,
                        max_domain_regression=0.01,
                        max_latency_ms=5000.0,
                        max_fabrication_count=0,
                    ),
                )
                ctrl.freeze_candidate(
                    release_id=release_id,
                    implementer_id=f"researcher:{researcher_model_ref}",
                    candidate=FrozenCandidate(
                        candidate_version=candidate_model_id,
                        artifact_sha256=artifact_sha,
                        runtime_spec=f"{eval_backend.name}:{eval_model_ref}",
                        training_lineage_ref=cycle_id,
                    ),
                )

                def _max_reg(cmp_obj: object) -> float:
                    # Largest negative domain accuracy delta expressed as positive regression
                    assert hasattr(cmp_obj, "domains")
                    neg = [
                        -float(d.accuracy_delta)
                        for d in cmp_obj.domains
                        if float(d.accuracy_delta) < 0.0
                    ]
                    return round(max(neg), 4) if neg else 0.0

                v_fab = int(cand_held_out_run.summary_json.get("fabrication_count", 0))
                r_fab = int(repro_run.summary_json.get("fabrication_count", 0))
                ctrl.submit_evaluation(
                    release_id=release_id,
                    report=ReleaseVerificationReport(
                        reporter_id="independent-verifier-1",
                        role="verifier",
                        candidate_version=candidate_model_id,
                        candidate_artifact_sha256=artifact_sha,
                        baseline_version=parent_model_id,
                        protected_dataset_sha256=held_out_dataset.sha256,
                        scoring_version="siri-eval-1.0",
                        accuracy_delta=comparison.accuracy_delta,
                        brier_delta=comparison.brier_delta,
                        max_observed_domain_regression=_max_reg(comparison),
                        median_latency_ms=float(
                            cand_held_out_run.summary_json.get("median_latency_ms", 0.0)
                        ),
                        fabrication_count=v_fab,
                        passed_all_criteria=(
                            comparison.verdict == "demonstrated_improvement" and v_fab == 0
                        ),
                    ),
                )
                repro_rec = ctrl.submit_reproduction(
                    release_id=release_id,
                    report=ReleaseVerificationReport(
                        reporter_id="independent-reproducer-2",
                        role="reproducer",
                        candidate_version=candidate_model_id,
                        candidate_artifact_sha256=artifact_sha,
                        baseline_version=parent_model_id,
                        protected_dataset_sha256=held_out_dataset.sha256,
                        scoring_version="siri-eval-1.0",
                        accuracy_delta=repro_cmp.accuracy_delta,
                        brier_delta=repro_cmp.brier_delta,
                        max_observed_domain_regression=_max_reg(repro_cmp),
                        median_latency_ms=float(
                            repro_run.summary_json.get("median_latency_ms", 0.0)
                        ),
                        fabrication_count=r_fab,
                        passed_all_criteria=(
                            repro_cmp.verdict == "demonstrated_improvement" and r_fab == 0
                        ),
                    ),
                )
                if repro_rec.state == "Reproduced":
                    proof_sha = sha256_bytes(
                        json.dumps(
                            {
                                "release_id": release_id,
                                "dataset_sha256": held_out_dataset.sha256,
                                "artifact_sha256": artifact_sha,
                                "evidence_sha256": challenge_sha,
                                "v_acc": comparison.accuracy_delta,
                                "r_acc": repro_cmp.accuracy_delta,
                            },
                            sort_keys=True,
                        ).encode("utf-8")
                    )
                    ctrl.auto_evolve_on_proof(
                        release_id=release_id,
                        proof_sha256=proof_sha,
                        standing_policy_ref=standing_policy_ref,
                    )
                    promotion_status = "auto_evolved_on_verified_proof"
                else:
                    promotion_status = "inconclusive_no_promotion"
            else:
                promotion_status = "queued_for_human_approval"
        elif comparison.verdict == "regression":
            promotion_status = "rejected_regression"
        else:
            promotion_status = "inconclusive_no_promotion"

        result = SelfImprovementCycleResult(
            cycle_id=cycle_id,
            parent_model_id=parent_model_id,
            candidate_model_id=candidate_model_id,
            strategy=strategy,
            dev_run_id=dev_out.run_id,
            diagnosis=diagnosis,
            proposal=proposal,
            leakage_passed=True,
            leakage_match_count=0,
            protocol_path=str(protocol_path) if protocol_path else None,
            dataset_dir=str(dataset_dir) if dataset_dir else None,
            control_held_out_run_id=ctrl_held_out_run.run_id,
            candidate_held_out_run_id=cand_held_out_run.run_id,
            reproducer_held_out_run_id=reproducer_run_id,
            release_id=release_id,
            double_checked_proof_sha256=proof_sha,
            comparison=comparison,
            evaluated_change="protocol",
            challenge_failures=challenge_failures,
            challenge_sha256=challenge_sha,
            promotion_status=promotion_status,
            artifact_dir=str(cycle_dir),
        )
        self._persist_cycle(
            result=result,
            researcher_backend=researcher_backend.name,
            researcher_model_ref=researcher_model_ref,
            cycle_dir=cycle_dir,
        )
        return result

    def _persist_cycle(
        self,
        *,
        result: SelfImprovementCycleResult,
        researcher_backend: str,
        researcher_model_ref: str,
        cycle_dir: Path,
    ) -> None:
        report_path = cycle_dir / "cycle_report.json"
        report_path.write_text(result.model_dump_json(indent=2) + chr(10), encoding="utf-8")

        payload = json.loads(result.model_dump_json())
        panel = challenges.Panel.model_validate_json((cycle_dir / "dev_panel.json").read_bytes())
        payload["evidence_study"] = panel_study(panel, result.parent_model_id).model_dump(
            mode="json"
        )
        record = ProposalRecord(
            cycle_id=result.cycle_id,
            parent_model_id=result.parent_model_id,
            candidate_model_id=result.candidate_model_id,
            researcher_backend=researcher_backend,
            researcher_model_ref=researcher_model_ref,
            strategy=result.strategy,
            hypothesis=result.proposal.hypothesis,
            dev_run_id=result.dev_run_id,
            control_held_out_run_id=result.control_held_out_run_id,
            candidate_held_out_run_id=result.candidate_held_out_run_id,
            leakage_passed=result.leakage_passed,
            verdict=(
                "regression"
                if result.challenge_failures
                else result.comparison.verdict
                if result.comparison
                else None
            ),
            promotion_status=result.promotion_status,
            artifact_dir=result.artifact_dir,
            payload_json=payload,
        )
        self.repository.save_proposal(record)
