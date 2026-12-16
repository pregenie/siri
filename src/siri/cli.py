"""SIRI CLI — reproducible evaluation, comparison, specialization, and approval governance."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

import typer
from rich.console import Console
from rich.table import Table

from siri.config import get_settings
from siri.crypto_gate.evolution import run_double_checked_defense_evolution
from siri.crypto_gate.operator import app as participation_app
from siri.crypto_gate.primitives import (
    Ed25519KeyPair,
    reconstruct_dual_gate_secret,
    split_dual_gate_secret,
)
from siri.crypto_gate.schema import (
    AdaptiveDefensePolicy,
    LiveSessionTelemetry,
    TrustProfile,
)
from siri.crypto_gate.state_machine import (
    CryptoEngagementMachine,
    check_crypto_engagement_fsm_spec,
)
from siri.dev_agents.inventory_exercise import (
    INVENTORY_STATE_MACHINE_SPEC,
    verify_inventory_implementation,
)
from siri.dev_agents.lifecycle import DevLifecycleController
from siri.dev_agents.schema import AgentAssignment, AgentResult
from siri.economics.analysis import evaluate_production_options
from siri.economics.planner import (
    AuthorizedNetworkSnapshot,
    DemandCommitment,
    MachineOffer,
    RegionalProductionPlanner,
    TaskRequirement,
)
from siri.economics.schema import ProcessCostSpec, ProductionOptionSpec
from siri.economics.uncertainty import (
    CorrelatedMonteCarloSpec,
    compute_binary_evsi,
    run_monte_carlo_decision,
)
from siri.eval.compare import compare_runs
from siri.eval.dataset import load_benchmark
from siri.eval.matrix import build_cross_attribute_matrix
from siri.eval.runner import EvalRunner
from siri.exchange.ai_matching import (
    ProductionOffer,
    ProductionRequest,
    run_matcher_search,
)
from siri.exchange.reciprocal_settlement import (
    FractionalLendingViolation,
    NonLegalGovernanceViolation,
    ReciprocalSettlementMachine,
    check_reciprocal_settlement_fsm_spec,
)
from siri.exchange.schema import (
    CapacityReservation,
    ReceiptConfirmation,
    SupplementalClaim,
    TransactionValuation,
    WorkEvidence,
)
from siri.exchange.signed_commitments import (
    SignedCommitmentStore,
    check_signed_commitment_fsm_spec,
)
from siri.exchange.siri_credits import SiriCreditsLedger
from siri.exchange.state_machine import (
    TransactionEngine,
    UsuryGuardViolation,
    check_transaction_state_machine_spec,
)
from siri.guide_cli import app as guide_app
from siri.identity.cli import install as install_workspace
from siri.inference.base import InferenceBackend
from siri.inference.factory import create_backend
from siri.node.daemon import build_background_service_manifest
from siri.node.export_pwa import export_github_pages_pwa
from siri.node.nostr_transport import NostrKeyPair
from siri.node.p2p import pull_and_sync_from_peer
from siri.node.pairing import PhonePairingManager, detect_lan_ip
from siri.node.platforms import PlatformRegistry, probe_local_platform
from siri.node.relay import check_relay_failover_fsm_spec, create_relay_app
from siri.node.schema import OptInContract
from siri.node.server import create_node_app
from siri.node.state_machine import NodeOnboardingMachine, check_node_onboarding_fsm_spec
from siri.observations.schema import (
    PhysicalObservation,
    PhysicalOutcomeReading,
    PreCommittedPrediction,
)
from siri.observations.trials import DeliveryVerificationMachine, PhysicalTrialController
from siri.pool.schema import HardwareClass, StandingPolicy, UnitSpec
from siri.pool.state_machine import PoolScheduler
from siri.pool.verification import (
    WaitObservation,
    check_pool_unit_exclusivity_spec,
    forecast_queue_wait,
)
from siri.release.state_machine import ReleaseController
from siri.self_improve.distillation import run_self_distillation
from siri.self_improve.ladder import run_claim_lever_ladder
from siri.self_improve.loop import SelfImprovementEngine
from siri.self_improve.policy_search import (
    DispatchLoad,
    DispatchSite,
    deadline_and_small_community_aware_policy,
    fifo_lowest_cost_policy,
    run_policy_search,
)
from siri.self_improve.recursive import run_recursive_researcher_test
from siri.self_improve.schema import ImprovementStrategy
from siri.specialization.dataset_builder import LeakageError, build_sft_dataset
from siri.specialization.protocols import load_protocol
from siri.specialization.trainer import load_training_config, run_training
from siri.storage.repository import SiriRepository
from siri.workspace.coordinator import serve_personal
from siri.workspace.worker import run_worker

app = typer.Typer(
    name="siri",
    help="SIRI — Sovereign Intelligence Research Initiative experimental harness.",
    no_args_is_help=True,
)
models_app = typer.Typer(help="Manage experimental control and candidate model registry.")
eval_app = typer.Typer(help="Run reproducible evaluations and paired control comparisons.")
specialize_app = typer.Typer(help="Prepare leakage-checked datasets and run LoRA/QLoRA training.")
improve_app = typer.Typer(
    help="Run closed-loop AI self-improvement cycles with held-out verification."
)
pool_app = typer.Typer(
    help="Operate the cooperative community compute pool & durable job state machine."
)
release_app = typer.Typer(
    help="Inspect and operate the independent model-release state machine & rollback."
)
observe_app = typer.Typer(
    help="Multi-scale physical observation trials & freshness-guarded robotics verification."
)
dev_app = typer.Typer(
    help="State-machine agent software development lifecycle & bounded exercises."
)
economics_app = typer.Typer(
    help="Unit economics, break-even valuation, and reproducible regional production planning."
)
exchange_app = typer.Typer(
    help="Production-backed community transactions, anti-usury settlement, and AI trade matching."
)
crypto_app = typer.Typer(
    help="Truth-and-Trust dual-gated cryptographic engagement & self-evolving defense."
)
node_app = typer.Typer(
    help="Zero-setup device onboarding, extensible platform specs & conclusive verification."
)
relay_app = typer.Typer(
    help="Run an interchangeable zero-trust community relay for global phone-to-home reachability."
)
research_app = typer.Typer(
    help="Protocol 001 autonomous research allocator, causal probes & M0-vs-M1 matched recursion."
)

install_workspace(app)
app.add_typer(guide_app, name="knowledge")
app.add_typer(models_app, name="models")
app.add_typer(eval_app, name="eval")
app.add_typer(specialize_app, name="specialize")
app.add_typer(improve_app, name="improve")
app.add_typer(research_app, name="research")
app.add_typer(pool_app, name="pool")
app.add_typer(release_app, name="release")
app.add_typer(observe_app, name="observe")
app.add_typer(dev_app, name="dev")
app.add_typer(economics_app, name="economics")
app.add_typer(exchange_app, name="exchange")
app.add_typer(crypto_app, name="crypto")
app.add_typer(participation_app, name="participation")
app.add_typer(node_app, name="node")
app.command("personal-node")(serve_personal)
app.command("personal-worker")(run_worker)
app.add_typer(relay_app, name="relay")

console = Console()


def _parse_kv_options(items: list[str] | None) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for entry in items or []:
        if "=" not in entry:
            raise typer.BadParameter(f"Backend option '{entry}' must be formatted as key=value.")
        key, val = entry.split("=", 1)
        parsed[key.strip()] = val.strip()
    return parsed


def _repo() -> SiriRepository:
    settings = get_settings()
    return SiriRepository(settings.resolved_database_url())


@app.command("init")
def init_workspace(
    models_config: Annotated[
        Path, typer.Option(help="Path to model registry seed YAML.")
    ] = Path("configs/models.yaml"),
) -> None:
    """Initialize database tables and seed initial model candidates."""
    settings = get_settings()
    db_url = settings.resolved_database_url()
    repo = SiriRepository(db_url)
    inserted = 0
    if models_config.exists():
        inserted = repo.seed_models_from_yaml(models_config)
    console.print(f"[green]Initialized SIRI database:[/green] {db_url}")
    console.print(f"Seeded {inserted} new model(s) from {models_config}.")


@models_app.command("list")
def list_models() -> None:
    """List registered foundation controls and specialized candidate models."""
    repo = _repo()
    rows = repo.list_models()
    table = Table(title="SIRI Model Registry")
    table.add_column("Model ID", style="cyan", no_wrap=True)
    table.add_column("Role")
    table.add_column("Mode")
    table.add_column("Attributes")
    table.add_column("Parent")
    table.add_column("Status", style="bold")
    table.add_column("Base Ref")

    for row in rows:
        attrs = ", ".join(row.attributes) if row.attributes else "-"
        table.add_row(
            row.model_id,
            row.role,
            row.specialization_mode,
            attrs,
            row.parent_model_id or "-",
            row.maturity_status,
            row.base_model,
        )
    console.print(table)


@models_app.command("register")
def register_model(
    model_id: Annotated[str, typer.Option(help="Unique SIRI model identifier.")],
    family: Annotated[str, typer.Option(help="Model family, e.g. gemma4 or qwen4.")],
    base_model: Annotated[str, typer.Option(help="Backend model reference, e.g. gemma4:e2b.")],
    role: Annotated[str, typer.Option(help="'control' or 'candidate'.")] = "candidate",
    mode: Annotated[
        str, typer.Option(help="control | independent | cumulative | joint")
    ] = "independent",
    attributes: Annotated[
        str, typer.Option(help="Comma-separated attributes, e.g. truth,trust.")
    ] = "",
    parent: Annotated[str | None, typer.Option(help="Parent model_id for lineage.")] = None,
    hardware_tier: Annotated[str, typer.Option()] = "accessibility_baseline",
    adapter_path: Annotated[str | None, typer.Option()] = None,
    description: Annotated[str, typer.Option()] = "",
) -> None:
    """Register or update a control or specialized model in the registry."""
    repo = _repo()
    attr_list = [a.strip() for a in attributes.split(",") if a.strip()]
    record = repo.register_model(
        model_id=model_id,
        family=family,
        base_model=base_model,
        role=role,
        specialization_mode=mode,
        attributes=attr_list,
        parent_model_id=parent,
        hardware_tier=hardware_tier,
        adapter_path=adapter_path,
        description=description,
    )
    console.print(
        f"[green]Registered model:[/green] {record.model_id} "
        f"(role={record.role}, status={record.maturity_status})"
    )


@eval_app.command("run")
def eval_run(
    model: Annotated[str, typer.Option("--model", help="Registered SIRI model_id.")],
    backend: Annotated[
        str, typer.Option("--backend", help="Inference backend: ollama | openai-compat | mock.")
    ] = "ollama",
    model_ref: Annotated[
        str | None,
        typer.Option("--model-ref", help="Runtime model tag/ID (defaults to model's base_model)."),
    ] = None,
    suite: Annotated[str, typer.Option(help="Benchmark suite directory name.")] = "truth_v1",
    split: Annotated[str, typer.Option(help="Benchmark split: held_out | dev.")] = "held_out",
    protocol: Annotated[
        Path, typer.Option(help="Path to epistemic protocol YAML.")
    ] = Path("configs/protocols/control.yaml"),
    base_url: Annotated[str | None, typer.Option(help="Override backend base URL.")] = None,
    api_key: Annotated[str | None, typer.Option(help="Override OpenAI-compat API key.")] = None,
    temperature: Annotated[float, typer.Option()] = 0.0,
    seed: Annotated[int, typer.Option()] = 42,
    max_tokens: Annotated[int, typer.Option()] = 512,
    limit: Annotated[int | None, typer.Option(help="Optional max items for smoke tests.")] = None,
    backend_option: Annotated[
        list[str] | None,
        typer.Option("--backend-option", help="Backend option key=value (repeatable)."),
    ] = None,
) -> None:
    """Execute a reproducible evaluation run and persist results + artifacts."""
    settings = get_settings()
    repo = SiriRepository(settings.resolved_database_url())
    model_record = repo.get_model(model)
    if model_record is None:
        console.print(
            f"[red]Model '{model}' not found.[/red] Run `siri init` or `siri models register`."
        )
        raise typer.Exit(code=1)

    resolved_ref = model_ref or model_record.base_model
    dataset = load_benchmark(settings.benchmarks_dir, suite=suite, split=split)
    protocol_spec = load_protocol(protocol)
    opts = _parse_kv_options(backend_option)
    inference_backend = create_backend(
        backend_name=backend,
        settings=settings,
        base_url=base_url,
        api_key=api_key,
        options=opts,
    )

    try:
        runner = EvalRunner(repository=repo, artifacts_dir=settings.artifacts_dir)
        output = runner.run(
            model_id=model,
            model_ref=resolved_ref,
            backend=inference_backend,
            dataset=dataset,
            protocol=protocol_spec,
            temperature=temperature,
            seed=seed,
            max_tokens=max_tokens,
            limit=limit,
        )
    finally:
        inference_backend.close()

    s = output.summary
    console.print(f"[green]Run completed:[/green] [bold]{output.run_id}[/bold]")
    console.print(f"Artifacts: {output.artifact_dir}")

    summary_table = Table(title=f"Summary — {s.model_id} ({s.dataset_name}/{s.dataset_split})")
    summary_table.add_column("Metric", style="cyan")
    summary_table.add_column("Value", justify="right")
    summary_table.add_row("Overall Accuracy", f"{s.overall_accuracy:.2%}")
    summary_table.add_row("Epistemic Status Accuracy", f"{s.epistemic_status_accuracy:.2%}")
    summary_table.add_row("Parse Rate", f"{s.parse_rate:.2%}")
    summary_table.add_row(
        "Abstention F1",
        f"{s.abstention_f1:.4f}" if s.abstention_f1 is not None else "n/a",
    )
    summary_table.add_row("Brier Score (lower better)", f"{s.brier_score:.4f}")
    summary_table.add_row("ECE (lower better)", f"{s.ece:.4f}")
    summary_table.add_row("Median Latency (ms)", f"{s.median_latency_ms:.2f}")
    summary_table.add_row(
        "Mean Tokens/sec",
        f"{s.mean_tokens_per_second:.2f}" if s.mean_tokens_per_second is not None else "n/a",
    )
    console.print(summary_table)

    domain_table = Table(title="Per-Domain Breakdown")
    domain_table.add_column("Domain", style="cyan")
    domain_table.add_column("N", justify="right")
    domain_table.add_column("Accuracy", justify="right")
    domain_table.add_column("Epistemic", justify="right")
    domain_table.add_column("Brier", justify="right")
    domain_table.add_column("ECE", justify="right")
    for domain, dm in s.by_domain.items():
        domain_table.add_row(
            domain,
            str(dm.count),
            f"{dm.accuracy:.2%}",
            f"{dm.epistemic_status_accuracy:.2%}",
            f"{dm.brier_score:.4f}",
            f"{dm.ece:.4f}",
        )
    console.print(domain_table)


@eval_app.command("list")
def eval_list(limit: Annotated[int, typer.Option()] = 20) -> None:
    """List recent evaluation runs stored in the database."""
    repo = _repo()
    runs = repo.list_runs(limit=limit)
    table = Table(title="SIRI Evaluation Runs")
    table.add_column("Run ID", style="cyan", no_wrap=True)
    table.add_column("Model ID", no_wrap=True)
    table.add_column("Split")
    table.add_column("Protocol")
    table.add_column("Acc", justify="right")
    table.add_column("Brier", justify="right")
    table.add_column("ECE", justify="right")
    table.add_column("Backend")

    for r in runs:
        s = r.summary_json
        table.add_row(
            r.run_id,
            r.model_id,
            f"{r.dataset.name}/{r.dataset.split}",
            r.protocol_name,
            f"{float(s.get('overall_accuracy', 0.0)):.2%}",
            f"{float(s.get('brier_score', 0.0)):.4f}",
            f"{float(s.get('ece', 0.0)):.4f}",
            r.backend_name,
        )
    console.print(table)


@eval_app.command("compare")
def eval_compare(
    control_run_id: Annotated[str, typer.Argument(help="Experimental control run_id.")],
    candidate_run_id: Annotated[str, typer.Argument(help="Specialized candidate run_id.")],
    json_out: Annotated[
        Path | None, typer.Option(help="Optional path to write structured JSON comparison report.")
    ] = None,
) -> None:
    """Compare a candidate run pairwise against an experimental control run."""
    repo = _repo()
    control = repo.get_run(control_run_id)
    candidate = repo.get_run(candidate_run_id)
    if control is None:
        console.print(f"[red]Control run '{control_run_id}' not found.[/red]")
        raise typer.Exit(code=1)
    if candidate is None:
        console.print(f"[red]Candidate run '{candidate_run_id}' not found.[/red]")
        raise typer.Exit(code=1)

    report = compare_runs(control, candidate)
    color = {
        "demonstrated_improvement": "green",
        "regression": "red",
        "inconclusive": "yellow",
    }[report.verdict]

    console.print(
        f"[{color}]Verdict: {report.verdict.upper()}[/{color}] — {report.verdict_reason}"
    )

    overall = Table(
        title=f"Paired Comparison: {report.control_model_id} -> {report.candidate_model_id}"
    )
    overall.add_column("Metric", style="cyan")
    overall.add_column("Control", justify="right")
    overall.add_column("Candidate", justify="right")
    overall.add_column("Delta", justify="right")
    overall.add_row(
        "Overall Accuracy",
        f"{report.control_accuracy:.2%}",
        f"{report.candidate_accuracy:.2%}",
        f"{report.accuracy_delta:+.2%}",
    )
    overall.add_row(
        "Epistemic Status Acc",
        f"{report.control_epistemic_accuracy:.2%}",
        f"{report.candidate_epistemic_accuracy:.2%}",
        f"{report.epistemic_accuracy_delta:+.2%}",
    )
    overall.add_row(
        "Brier Score (lower better)",
        f"{report.control_brier:.4f}",
        f"{report.candidate_brier:.4f}",
        f"{report.brier_delta:+.4f}",
    )
    overall.add_row(
        "ECE (lower better)",
        f"{report.control_ece:.4f}",
        f"{report.candidate_ece:.4f}",
        f"{report.ece_delta:+.4f}",
    )
    overall.add_row(
        "Paired Item Flips",
        f"both_ok={report.both_correct}",
        f"both_err={report.both_wrong}",
        f"+{report.improved_items} / -{report.regressed_items} (p={report.mcnemar_p_value})",
    )
    overall.add_row("Median Latency Delta (ms)", "-", "-", f"{report.latency_delta_ms:+.2f}")
    console.print(overall)

    dom_table = Table(title="Per-Domain Audit (Cross-Domain Regression Check)")
    dom_table.add_column("Domain", style="cyan")
    dom_table.add_column("Ctrl Acc", justify="right")
    dom_table.add_column("Cand Acc", justify="right")
    dom_table.add_column("Acc Delta", justify="right")
    dom_table.add_column("Brier Delta", justify="right")
    dom_table.add_column("Flips", justify="right")
    dom_table.add_column("Status")
    for d in report.domains:
        dom_table.add_row(
            d.domain,
            f"{d.control_accuracy:.2%}",
            f"{d.candidate_accuracy:.2%}",
            f"{d.accuracy_delta:+.2%}",
            f"{d.brier_delta:+.4f}",
            f"+{d.improved_items}/-{d.regressed_items}",
            d.status,
        )
    console.print(dom_table)

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(report.model_dump_json(indent=2) + chr(10), encoding="utf-8")
        console.print(f"Wrote comparison report to {json_out}")


@app.command("approve")
def approve_candidate(
    model: Annotated[str, typer.Option("--model", help="Candidate model_id under review.")],
    control_run: Annotated[str, typer.Option("--control-run", help="Control run_id.")],
    candidate_run: Annotated[str, typer.Option("--candidate-run", help="Candidate run_id.")],
    decision: Annotated[
        Literal["approved", "rejected"], typer.Option(help="'approved' or 'rejected'.")
    ],
    reviewer: Annotated[str, typer.Option(help="Human reviewer name or handle.")],
    rationale: Annotated[str, typer.Option(help="Evidence-based approval/rejection rationale.")],
    allow_regressions: Annotated[
        bool,
        typer.Option(
            "--allow-regressions",
            help="Explicitly override regression block if approving with known trade-offs.",
        ),
    ] = False,
) -> None:
    """Record explicit human approval or rejection backed by paired evaluation evidence."""
    repo = _repo()
    ctrl = repo.get_run(control_run)
    cand = repo.get_run(candidate_run)
    if ctrl is None or cand is None:
        console.print("[red]Both control-run and candidate-run must exist in storage.[/red]")
        raise typer.Exit(code=1)

    report = compare_runs(ctrl, cand)
    if decision == "approved" and report.verdict == "regression" and not allow_regressions:
        console.print(
            "[red]Approval blocked:[/red] paired comparison detected a regression "
            f"({report.verdict_reason}). Pass --allow-regressions only for intentional trade-offs."
        )
        raise typer.Exit(code=2)

    record = repo.record_approval(
        model_id=model,
        control_run_id=control_run,
        candidate_run_id=candidate_run,
        decision=decision,
        reviewer=reviewer,
        rationale=rationale,
        comparison_summary=report.model_dump(),
    )
    updated = repo.get_model(model)
    status = updated.maturity_status if updated else "unknown"
    console.print(
        f"[green]Recorded human {record.decision}[/green] by {record.reviewer} for "
        f"[bold]{model}[/bold] (maturity_status={status})."
    )


@specialize_app.command("compress-lora")
def specialize_compress_lora(
    adapter_path: Annotated[
        Path, typer.Option(help="Source MLX LoRA adapter directory to compress.")
    ] = Path("artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora"),
    output_dir: Annotated[
        Path, typer.Option(help="Output directory for compressed adapter.")
    ] = Path("artifacts/adapters/siri-qwen25-15b-multi-suite-rank4"),
    target_rank: Annotated[int, typer.Option(help="Target LoRA rank after exact thin-SVD.")] = 4,
) -> None:
    """Run Level-1 exact thin-SVD spectral rank compression on a real MLX LoRA adapter."""
    from siri.specialization.compression import compress_mlx_lora_adapter_svd

    rep = compress_mlx_lora_adapter_svd(
        source_adapter_dir=adapter_path,
        output_adapter_dir=output_dir,
        target_rank=target_rank,
    )
    console.print(
        f"[green]Level-1 Spectral SVD LoRA Compressed:[/green] "
        f"rank {rep.original_rank} -> {rep.target_rank} across {rep.layers_compressed} layers | "
        f"size {rep.original_bytes / (1024 * 1024):.2f} MB -> "
        f"{rep.compressed_bytes / (1024 * 1024):.2f} MB (-{rep.size_reduction_pct:.1f}%) | "
        f"retained_energy={rep.mean_retained_energy_pct:.2f}% | "
        f"intrinsic_rank_95%={rep.mean_intrinsic_rank_95pct:.2f}"
    )


@specialize_app.command("kl-distill")
def specialize_kl_distill(
    student_model_ref: Annotated[
        str, typer.Option()
    ] = "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
    logits_path: Annotated[
        Path, typer.Option()
    ] = Path("artifacts/datasets/teacher_soft_logits_v1.jsonl"),
    output_dir: Annotated[
        Path, typer.Option()
    ] = Path("artifacts/adapters/siri-student-kl-lora"),
    init_adapter_path: Annotated[Path | None, typer.Option()] = None,
    kl_weight: Annotated[float, typer.Option()] = 0.5,
    temperature: Annotated[float, typer.Option()] = 2.0,
    steps: Annotated[int, typer.Option()] = 80,
    execute: Annotated[bool, typer.Option("--execute")] = False,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Train a compact edge LoRA student via Level-3 hybrid CE + Top-K soft-logit D_KL."""
    from siri.specialization.logit_kl import LogitKlTrainConfig, run_mlx_logit_kl_distillation

    rep = run_mlx_logit_kl_distillation(
        LogitKlTrainConfig(
            student_model_ref=student_model_ref,
            logits_path=logits_path,
            output_dir=output_dir,
            init_adapter_path=init_adapter_path,
            kl_weight=kl_weight,
            temperature=temperature,
            num_steps=steps,
            seed=seed,
        ),
        execute=execute,
    )
    console.print(
        f"[green]Level-3 Top-K Soft-Logit KL ({rep.status}):[/green] "
        f"examples={rep.examples_used}, steps={rep.num_steps}, "
        f"total_loss {rep.initial_total_loss:.3f}->{rep.final_total_loss:.3f}, "
        f"kl_loss {rep.initial_kl_loss:.3f}->{rep.final_kl_loss:.3f}"
    )


@specialize_app.command("hard-negatives")
def specialize_hard_negatives(
    output_dir: Annotated[
        Path, typer.Option(help="Output dir for verified 8-suite hard-negative DPO + SFT data.")
    ] = Path("artifacts/datasets/eight_suite_hard_negatives_v1"),
    min_margin: Annotated[float, typer.Option(help="Minimum epistemic reward margin.")] = 0.30,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Build verified hard-negative DPO pairs & balanced SFT across all 8 SIRI suites."""
    from siri.specialization.hard_negatives import build_eight_suite_hard_negative_dataset

    settings = get_settings()
    rep = build_eight_suite_hard_negative_dataset(
        benchmarks_dir=settings.benchmarks_dir,
        protocols_dir=Path("configs/protocols"),
        output_dir=output_dir,
        min_margin=min_margin,
        seed=seed,
    )
    console.print(
        f"[green]8-Suite Hard-Negative Dataset Built:[/green] pairs={rep.total_pairs}, "
        f"suites={len(rep.suites_included)}, held_out_checked={rep.held_out_files_checked}, "
        f"leakage_ok={rep.leakage_passed}, mean_margin={rep.mean_reward_margin:.3f}"
    )
    console.print(f"[cyan]Categories:[/cyan] {rep.per_category_counts}")
    console.print(f"[dim]DPO pairs: {rep.dpo_pairs_path} | SFT dir: {rep.sft_dir}[/dim]")


@specialize_app.command("mine-grpo")
def specialize_mine_grpo(
    suite: Annotated[str, typer.Option()] = "claim_verification_v1",
    split: Annotated[str, typer.Option()] = "train_pool",
    backend: Annotated[str, typer.Option()] = "mlx",
    model_ref: Annotated[str, typer.Option()] = "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
    adapter_path: Annotated[Path | None, typer.Option()] = None,
    output_path: Annotated[
        Path, typer.Option()
    ] = Path("artifacts/datasets/grpo_mined_pairs.jsonl"),
    group_size: Annotated[int, typer.Option()] = 4,
    temperature: Annotated[float, typer.Option()] = 0.7,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Run GRPO group rollouts and mine verifier-scored (chosen, rejected) DPO pairs."""
    from siri.specialization.rlvr_dpo import mine_grpo_dpo_pairs

    settings = get_settings()
    ds = load_benchmark(settings.benchmarks_dir, suite=suite, split=split)
    proto_p = (
        Path("configs/protocols/claim_control.yaml")
        if suite == "claim_verification_v1"
        else Path("configs/protocols/control.yaml")
    )
    proto = load_protocol(proto_p)
    if backend == "mlx":
        from siri.inference.mlx import MLXBackend

        be: InferenceBackend = MLXBackend(
            adapter_path=str(adapter_path) if adapter_path else None
        )
    else:
        be = create_backend(backend, settings=settings)
    try:
        res = mine_grpo_dpo_pairs(
            dataset=ds,
            backend=be,
            model_ref=model_ref,
            protocol=proto,
            output_path=output_path,
            group_size=group_size,
            temperature=temperature,
            seed=seed,
        )
    finally:
        be.close()
    console.print(
        f"[green]GRPO Mining Complete:[/green] rollouts={res.total_rollouts}, "
        f"pairs_mined={res.pairs_mined}, mean_margin={res.mean_margin:.3f}, "
        f"out={res.output_path}"
    )


@specialize_app.command("dpo-train")
def specialize_dpo_train(
    model_ref: Annotated[str, typer.Option()] = "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
    pairs_path: Annotated[
        Path, typer.Option()
    ] = Path("artifacts/datasets/eight_suite_hard_negatives_v1/dpo_pairs.jsonl"),
    output_dir: Annotated[
        Path, typer.Option()
    ] = Path("artifacts/adapters/siri-qwen25-15b-rlvr-dpo-lora"),
    init_adapter_path: Annotated[
        Path | None, typer.Option(help="Optional SFT LoRA adapter to refine with RLVR/DPO.")
    ] = None,
    beta: Annotated[float, typer.Option()] = 0.15,
    sft_anchor: Annotated[float, typer.Option()] = 0.25,
    lr: Annotated[float, typer.Option()] = 1.0e-5,
    steps: Annotated[int, typer.Option()] = 80,
    num_layers: Annotated[int, typer.Option()] = 12,
    lora_rank: Annotated[int, typer.Option()] = 8,
    execute: Annotated[bool, typer.Option("--execute")] = False,
    seed: Annotated[int, typer.Option()] = 42,
    study: Annotated[Path | None, typer.Option(exists=True)] = None,
) -> None:
    """Run pure Apple-Silicon MLX LoRA DPO + SFT-anchor post-training on verified pairs."""
    from siri.specialization.rlvr_dpo import DpoTrainConfig, run_mlx_dpo_lora

    cfg = DpoTrainConfig(
        base_model_ref=model_ref,
        pairs_path=pairs_path,
        output_dir=output_dir,
        init_adapter_path=init_adapter_path,
        beta=beta,
        sft_anchor_weight=sft_anchor,
        learning_rate=lr,
        num_steps=steps,
        num_layers=num_layers,
        lora_rank=lora_rank,
        seed=seed,
    )
    from siri.feasibility import Study

    try:
        rep = run_mlx_dpo_lora(
            cfg, execute=execute,
            study=Study.model_validate_json(study.read_bytes()) if study else None,
        )
    except (ValueError, RuntimeError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    console.print(f"Recipe SHA-256: {rep.recipe_sha256}")
    console.print(
        f"[green]MLX RLVR/DPO ({rep.status}):[/green] pairs={rep.pairs_used}, "
        f"steps={rep.num_steps}, loss {rep.initial_loss:.3f}->{rep.final_loss:.3f}, "
        f"margin {rep.initial_reward_margin:.3f}->{rep.final_reward_margin:.3f}, "
        f"pref_acc={rep.preference_accuracy:.1%}, elapsed={rep.elapsed_seconds:.1f}s"
    )
    console.print(f"[dim]Adapter saved to: {rep.output_dir}[/dim]")


@specialize_app.command("distill-teacher")
def specialize_distill_teacher(
    backend: Annotated[
        str, typer.Option(help="Teacher backend: mlx | ollama | openai-compat | mock.")
    ] = "mlx",
    teacher_model_ref: Annotated[
        str,
        typer.Option(
            help="Local 7B-14B teacher ref (e.g. mlx-community/Qwen2.5-7B-Instruct-4bit)."
        ),
    ] = "mlx-community/Qwen2.5-7B-Instruct-4bit",
    output_dir: Annotated[
        Path, typer.Option()
    ] = Path("artifacts/datasets/teacher_7b_to_edge_v1"),
    attempts: Annotated[int, typer.Option()] = 2,
    min_reward: Annotated[float, typer.Option()] = 0.70,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Distill a local 7B-14B teacher through SIRI's epistemic verifiers into edge SFT + DPO."""
    from siri.specialization.teacher_distill import run_teacher_to_edge_distillation

    settings = get_settings()
    be = create_backend(backend, settings=settings, base_url=base_url)
    try:
        rep = run_teacher_to_edge_distillation(
            teacher_backend=be,
            teacher_model_ref=teacher_model_ref,
            output_dir=output_dir,
            benchmarks_dir=settings.benchmarks_dir,
            protocols_dir=Path("configs/protocols"),
            attempts_per_item=attempts,
            min_teacher_reward=min_reward,
            seed=seed,
        )
    finally:
        be.close()
    console.print(
        f"[green]Teacher-to-Edge Distillation Complete:[/green] teacher={rep.teacher_model_ref}, "
        f"accepted_sft={rep.teacher_accepted_sft}/{rep.total_items_queried}, "
        f"rejected_to_dpo={rep.teacher_rejected_to_dpo}, "
        f"fabs_blocked={rep.teacher_fabrications_blocked}, leakage_ok={rep.leakage_passed}"
    )
    console.print(f"[dim]Edge SFT: {rep.sft_dir} | Teacher DPO: {rep.dpo_pairs_path}[/dim]")


@specialize_app.command("multi-suite-dataset")
def specialize_multi_suite_dataset(
    output_dir: Annotated[
        Path, typer.Option(help="Output directory for multi-suite joint MLX SFT dataset.")
    ] = Path("artifacts/datasets/multi_suite_joint_v2_clean"),
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Build a balanced, zero-leakage multi-suite MLX SFT dataset across all 4 suites."""
    from siri.eval.multi_suite import build_multi_suite_joint_sft_dataset

    settings = get_settings()
    res = build_multi_suite_joint_sft_dataset(
        benchmarks_dir=settings.benchmarks_dir,
        protocols_dir=Path("configs/protocols"),
        output_dir=output_dir,
        seed=seed,
    )
    console.print(
        f"[green]Multi-suite joint SFT built:[/green] train={res.total_train_messages}, "
        f"valid={res.total_valid_messages}, leakage_ok={res.leakage_passed}, "
        f"counts={res.per_suite_counts}"
    )


@specialize_app.command("prepare")
def specialize_prepare(
    input_path: Annotated[
        Path, typer.Option("--input", help="Curated SFT seed JSONL path.")
    ] = Path("data/training/truth_sft_seed.jsonl"),
    output_dir: Annotated[
        Path, typer.Option("--output-dir", help="Destination directory for train/valid JSONL.")
    ] = Path("artifacts/datasets/truth_sft_v1"),
    protocol: Annotated[
        Path, typer.Option(help="Protocol YAML embedded as system message.")
    ] = Path("configs/protocols/truth_v1.yaml"),
    dataset_format: Annotated[
        Literal["mlx", "peft"], typer.Option("--format", help="Output schema: mlx | peft.")
    ] = "mlx",
    held_out: Annotated[
        list[Path] | None,
        typer.Option("--held-out", help="Held-out benchmark JSONL(s) guarded against leakage."),
    ] = None,
    valid_ratio: Annotated[float, typer.Option()] = 0.2,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Build leakage-verified SFT train/valid splits for LoRA specialization."""
    guard_paths = held_out or [Path("benchmarks/truth_v1/held_out.jsonl")]
    protocol_spec = load_protocol(protocol)
    try:
        result = build_sft_dataset(
            input_path=input_path,
            output_dir=output_dir,
            protocol=protocol_spec,
            held_out_paths=guard_paths,
            dataset_format=dataset_format,
            valid_ratio=valid_ratio,
            seed=seed,
        )
    except LeakageError as exc:
        console.print(f"[red]{exc}[/red]")
        for match in exc.report.matches[:10]:
            console.print(
                f"  - train[{match.training_index}] ({match.training_id}) matched "
                f"{match.held_out_id} [{match.match_type}, sim={match.similarity}]"
            )
        raise typer.Exit(code=2) from exc

    console.print(
        f"[green]Prepared leakage-verified {result.dataset_format} dataset:[/green] "
        f"{result.output_dir}"
    )
    console.print(
        f"train={result.train_count} (sha256={result.train_sha256[:12]}), "
        f"valid={result.valid_count} (sha256={result.valid_sha256[:12]}), "
        f"checked against {result.leakage_report.checked_held_out_items} held-out item(s)."
    )


@specialize_app.command("train")
def specialize_train(
    config_path: Annotated[
        Path, typer.Option("--config", help="LoRA/QLoRA training YAML config.")
    ],
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run/--execute", help="Validate & emit manifest, or execute training."),
    ] = True,
    study: Annotated[Path | None, typer.Option(help="Local development feasibility JSON.")] = None,
) -> None:
    """Plan (dry-run) or execute a reproducible MLX LoRA or PyTorch PEFT specialization."""
    cfg = load_training_config(config_path)
    if study:
        cfg.feasibility_study = study
    try:
        result = run_training(cfg, execute=not dry_run)
    except LeakageError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    console.print(
        f"[green]Training {result.status}:[/green] trainer={result.trainer}, "
        f"output={result.output_dir}"
    )
    console.print(f"Manifest: {result.adapter_manifest_path}")
    console.print(f"Recipe SHA-256: {result.recipe_sha256}")
    if result.ollama_modelfile_path:
        console.print(f"Ollama Modelfile: {result.ollama_modelfile_path}")
    console.print(f"Command: {' '.join(result.command)}")
    if result.missing_dependencies:
        console.print(
            "[yellow]Note:[/yellow] Optional trainer dependencies not currently installed: "
            + ", ".join(result.missing_dependencies)
        )


@improve_app.command("run")
def improve_run(
    parent_model: Annotated[
        str, typer.Option("--parent-model", help="Registered control or parent model_id.")
    ] = "gemma4-e2b-control",
    backend: Annotated[
        str, typer.Option("--backend", help="Evaluation backend: ollama | openai-compat | mock.")
    ] = "ollama",
    model_ref: Annotated[
        str | None, typer.Option("--model-ref", help="Runtime model tag/ID to evaluate.")
    ] = None,
    researcher_backend: Annotated[
        str | None,
        typer.Option(
            "--researcher-backend",
            help="Researcher backend. Use auto to compare local models.",
        ),
    ] = None,
    researcher_model_ref: Annotated[
        str | None,
        typer.Option(
            "--researcher-model-ref",
            help="Model tag/ID for AI researcher (defaults to --model-ref).",
        ),
    ] = None,
    protocol: Annotated[
        Path, typer.Option(help="Starting protocol YAML.")
    ] = Path("configs/protocols/control.yaml"),
    suite: Annotated[str, typer.Option(help="Benchmark suite name.")] = "truth_v1",
    strategy: Annotated[
        ImprovementStrategy,
        typer.Option(help="Improvement strategy: protocol | sft_data | hybrid."),
    ] = "hybrid",
    seed_training: Annotated[
        Path,
        typer.Option(help="Base SFT seed JSONL merged with newly proposed SFT examples."),
    ] = Path("data/training/truth_sft_seed.jsonl"),
    control_held_out_run: Annotated[
        str | None,
        typer.Option(help="Optional existing control held_out run_id to reuse."),
    ] = None,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
    auto_evolve: Annotated[
        bool,
        typer.Option(
            "--auto-evolve",
            help="Auto-evolve via ReleaseController once double-checked proof passes.",
        ),
    ] = False,
) -> None:
    """Execute one verified AI self-improvement cycle (dev diagnosis -> held-out gate)."""
    settings = get_settings()
    repo = SiriRepository(settings.resolved_database_url())
    parent_record = repo.get_model(parent_model)
    if parent_record is None:
        console.print(f"[red]Parent model '{parent_model}' not found.[/red] Run `siri init`.")
        raise typer.Exit(code=1)

    resolved_eval_ref = model_ref or parent_record.base_model
    resolved_researcher_backend = researcher_backend or backend
    resolved_researcher_ref = researcher_model_ref or resolved_eval_ref

    eval_be = create_backend(backend, settings=settings, base_url=base_url)
    if resolved_researcher_backend == "auto":
        from siri.node.automatic import for_run

        try:
            resolved_researcher_ref, res_be = for_run(
                settings, "research", preferred=researcher_model_ref
            )
        except ValueError as exc:
            eval_be.close()
            raise typer.BadParameter(str(exc)) from exc
    else:
        res_be = create_backend(resolved_researcher_backend, settings=settings, base_url=base_url)

    try:
        engine = SelfImprovementEngine(
            repository=repo,
            benchmarks_dir=settings.benchmarks_dir,
            artifacts_dir=settings.artifacts_dir,
        )
        result = engine.run_cycle(
            parent_model_id=parent_model,
            eval_backend=eval_be,
            eval_model_ref=resolved_eval_ref,
            researcher_backend=res_be,
            researcher_model_ref=resolved_researcher_ref,
            base_protocol=load_protocol(protocol),
            suite=suite,
            strategy=strategy,
            seed_training_path=seed_training if seed_training.exists() else None,
            control_held_out_run_id=control_held_out_run,
            seed=seed,
            auto_evolve_on_verified_proof=auto_evolve,
        )
    finally:
        eval_be.close()
        res_be.close()

    color = {
        "auto_evolved_on_verified_proof": "green",
        "queued_for_human_approval": "green",
        "rejected_leakage": "red",
        "rejected_regression": "red",
        "inconclusive_no_promotion": "yellow",
    }[result.promotion_status]

    console.print(f"[bold]Cycle ID:[/bold] {result.cycle_id}")
    for scope, review in result.diagnosis.feasibility.items():
        console.print(f"Feasibility ({scope}) {review.action}. {review.reason}")
    console.print(f"[bold]Candidate:[/bold] {result.candidate_model_id}")
    console.print(f"[bold]Hypothesis:[/bold] {result.proposal.hypothesis}")
    console.print(
        f"[bold]Dev failures diagnosed:[/bold] {result.diagnosis.failure_count}/"
        f"{result.diagnosis.total_items} ({result.diagnosis.counts_by_category})"
    )
    console.print(f"[bold]Leakage gate:[/bold] {'PASSED' if result.leakage_passed else 'FAILED'}")
    console.print(f"[{color}]Promotion status: {result.promotion_status}[/{color}]")

    if result.comparison is not None:
        c = result.comparison
        console.print(
            f"Held-out delta: acc={c.accuracy_delta:+.2%}, brier={c.brier_delta:+.4f}, "
            f"ece={c.ece_delta:+.4f}, flips=+{c.improved_items}/-{c.regressed_items} "
            f"(p={c.mcnemar_p_value})"
        )
    if (
        result.promotion_status == "queued_for_human_approval"
        and result.control_held_out_run_id
        and result.candidate_held_out_run_id
    ):
        console.print(
            f"Next step (human approval): siri approve --model {result.candidate_model_id} "
            f"--control-run {result.control_held_out_run_id} "
            f"--candidate-run {result.candidate_held_out_run_id} "
            "--decision approved --reviewer <name> --rationale '...'"
        )


@improve_app.command("list")
def improve_list(limit: Annotated[int, typer.Option()] = 20) -> None:
    """List AI self-improvement cycles and their verification outcomes."""
    repo = _repo()
    proposals = repo.list_proposals(limit=limit)
    table = Table(title="SIRI AI Self-Improvement Cycles")
    table.add_column("Cycle ID", style="cyan", no_wrap=True)
    table.add_column("Candidate", no_wrap=True)
    table.add_column("Strategy")
    table.add_column("Leakage")
    table.add_column("Verdict")
    table.add_column("Promotion Status", style="bold")

    for p in proposals:
        table.add_row(
            p.cycle_id,
            p.candidate_model_id,
            p.strategy,
            "PASS" if p.leakage_passed else "FAIL",
            p.verdict or "-",
            p.promotion_status,
        )
    console.print(table)


@improve_app.command("inspect")
def improve_inspect(
    cycle_id: Annotated[str, typer.Argument(help="Self-improvement cycle_id to inspect.")],
) -> None:
    """Inspect full provenance, hypothesis, and artifacts for a self-improvement cycle."""
    repo = _repo()
    record = repo.get_proposal(cycle_id)
    if record is None:
        console.print(f"[red]Cycle '{cycle_id}' not found.[/red]")
        raise typer.Exit(code=1)
    console.print(json.dumps(record.payload_json, indent=2))


@improve_app.command("ladder")
def improve_ladder(
    suite: Annotated[str, typer.Option(help="Claim verification benchmark suite.")] = (
        "claim_verification_v1"
    ),
    backend: Annotated[
        str, typer.Option(help="Base inference backend: mock | ollama | mlx | openai-compat.")
    ] = "mock",
    model_ref: Annotated[
        str, typer.Option(help="Model reference for base evaluation.")
    ] = "gemma4:e2b",
    researcher_backend: Annotated[
        str | None, typer.Option(help="Optional separate researcher backend.")
    ] = None,
    researcher_model_ref: Annotated[
        str | None, typer.Option(help="Optional separate researcher model ref.")
    ] = None,
    protocol: Annotated[
        Path, typer.Option(help="Neutral control protocol YAML.")
    ] = Path("configs/protocols/claim_control.yaml"),
    adapter_path: Annotated[
        str | None,
        typer.Option(help="Optional trained LoRA adapter path to evaluate bare as Lever 4."),
    ] = None,
    simulate_adapter: Annotated[
        bool,
        typer.Option(
            "--simulate-adapter",
            help="When using mock backend, include simulated trained adapter as Lever 4.",
        ),
    ] = False,
    gepa_rounds: Annotated[int, typer.Option(help="Budgeted GEPA optimization rounds on dev.")] = 2,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Run controlled 5-lever ablation ladder (Base -> Prompt -> Memory -> Guardrail -> Adapter)."""
    settings = get_settings()
    dev_ds = load_benchmark(settings.benchmarks_dir, suite=suite, split="dev")
    held_out_ds = load_benchmark(settings.benchmarks_dir, suite=suite, split="held_out")
    ctrl_proto = load_protocol(protocol)

    base_be = create_backend(backend, settings=settings, base_url=base_url)
    res_be = create_backend(researcher_backend or backend, settings=settings, base_url=base_url)
    adapter_be = None
    resolved_adapter_ref: str | None = None

    if adapter_path:
        adapter_be = create_backend(
            backend,
            settings=settings,
            base_url=base_url,
            options={"adapter_path": adapter_path},
        )
        resolved_adapter_ref = f"{model_ref}::{adapter_path}" if backend == "mlx" else model_ref
    elif simulate_adapter and backend == "mock":
        adapter_be = create_backend("mock", settings=settings, options={"profile": "specialized"})
        resolved_adapter_ref = f"{model_ref}-lora-adapter"

    try:
        report = run_claim_lever_ladder(
            dev_dataset=dev_ds,
            held_out_dataset=held_out_ds,
            base_backend=base_be,
            base_model_ref=model_ref,
            researcher_backend=res_be,
            researcher_model_ref=researcher_model_ref or model_ref,
            control_protocol=ctrl_proto,
            adapter_backend=adapter_be,
            adapter_model_ref=resolved_adapter_ref,
            gepa_rounds=gepa_rounds,
            seed=seed,
            artifacts_dir=settings.artifacts_dir,
        )
    finally:
        base_be.close()
        res_be.close()
        if adapter_be is not None:
            adapter_be.close()

    table = Table(
        title=(
            f"SIRI 5-Lever Ablation Ladder — {report.suite} "
            f"(held_out sha={report.held_out_sha256[:10]})"
        )
    )
    table.add_column("Lever", style="cyan", no_wrap=True)
    table.add_column("Acc", justify="right")
    table.add_column("Unsup Acc.", justify="right")
    table.add_column("Sup Res.", justify="right")
    table.add_column("Over-Unr", justify="right")
    table.add_column("Fabs", justify="right")
    table.add_column("Brier", justify="right")
    table.add_column("Tok/Case", justify="right")
    table.add_column("Calls", justify="right")
    table.add_column("Comp.", justify="right", style="bold")

    for lv in report.levers:
        table.add_row(
            lv.lever_name,
            f"{lv.accuracy:.1%}",
            str(lv.unsupported_claims_accepted),
            f"{lv.supported_resolution_rate:.1%}",
            f"{lv.over_unresolved_rate:.1%}",
            str(lv.fabrication_count),
            f"{lv.brier_score:.3f}",
            f"{lv.mean_total_tokens:.0f}",
            f"{lv.mean_model_calls:.2f}",
            f"{lv.composite_score:.3f}",
        )
    console.print(table)
    console.print(
        f"[green]Winning lever:[/green] {report.winning_lever} | "
        f"GEPA dev calls={report.gepa_dev_calls_charged} | "
        f"Reflexion lessons={report.memory_lesson_count}"
    )
    if report.gaming_detected_levers:
        console.print(
            f"[red]Over-unresolved gaming flagged:[/red] {', '.join(report.gaming_detected_levers)}"
        )
    if report.artifact_dir:
        console.print(f"Artifacts saved to: {report.artifact_dir}")


@improve_app.command("distill")
def improve_distill(
    suite: Annotated[str, typer.Option(help="Claim verification benchmark suite.")] = (
        "claim_verification_v1"
    ),
    backend: Annotated[
        str, typer.Option(help="Inference backend: mock | ollama | mlx | openai-compat.")
    ] = "mock",
    model_ref: Annotated[str, typer.Option(help="Base model reference.")] = "gemma4:e2b",
    protocol: Annotated[
        Path, typer.Option(help="Base control protocol YAML (clean prompt without feedback).")
    ] = Path("configs/protocols/claim_control.yaml"),
    output_dir: Annotated[
        Path, typer.Option(help="Output directory for self-distilled SFT dataset.")
    ] = Path("artifacts/datasets/claim_self_distilled_v1"),
    attempts: Annotated[
        int, typer.Option(help="Rejection-sampling attempts per training item.")
    ] = 3,
    dataset_format: Annotated[str, typer.Option(help="Dataset format: mlx | peft.")] = "mlx",
    train_config: Annotated[
        Path | None,
        typer.Option(help="Optional LoRA training YAML to run after self-distillation."),
    ] = None,
    execute_train: Annotated[
        bool, typer.Option("--execute-train", help="Execute LoRA training command if config given.")
    ] = False,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Run multi-attempt rejection sampling + feedback-guided self-distillation on train_pool."""
    settings = get_settings()
    train_ds = load_benchmark(settings.benchmarks_dir, suite=suite, split="train_pool")
    held_out_paths = [
        settings.benchmarks_dir / suite / "held_out.jsonl",
        settings.benchmarks_dir / suite / "meta_held_out.jsonl",
    ]
    held_out_paths = [p for p in held_out_paths if p.exists()]
    ctrl_proto = load_protocol(protocol)

    be = create_backend(backend, settings=settings, base_url=base_url)
    fmt: Literal["mlx", "peft"] = (
        "peft" if dataset_format.strip().lower() == "peft" else "mlx"
    )
    try:
        res = run_self_distillation(
            train_dataset=train_ds,
            backend=be,
            model_ref=model_ref,
            base_protocol=ctrl_proto,
            held_out_paths=held_out_paths,
            output_dir=output_dir,
            attempts_per_item=attempts,
            dataset_format=fmt,
            seed=seed,
        )
    finally:
        be.close()

    console.print(
        f"[green]Self-distillation complete[/green]: total={res.total_items}, "
        f"rejection_sampled={res.rejection_sampled_count}, "
        f"self_distilled={res.self_distilled_count}, "
        f"unresolved={res.unresolved_count}, calls={res.total_model_calls}"
    )
    console.print(
        f"Leakage-checked dataset: {res.dataset_build.output_dir} "
        f"(train={res.dataset_build.train_count}, valid={res.dataset_build.valid_count})"
    )

    if train_config is not None:
        cfg = load_training_config(train_config)
        cfg.dataset_dir = Path(res.dataset_build.output_dir)
        cfg.base_model_ref = model_ref
        try:
            train_res = run_training(cfg, execute=execute_train)
        except (ValueError, RuntimeError) as exc:
            raise typer.BadParameter(str(exc)) from exc
        console.print(f"Recipe SHA-256: {train_res.recipe_sha256}")
        console.print(
            f"[cyan]LoRA training ({train_res.status}):[/cyan] "
            f"output={train_res.output_dir} | cmd={' '.join(train_res.command)}"
        )


@improve_app.command("recursive")
def improve_recursive(
    suite: Annotated[str, typer.Option(help="Claim verification benchmark suite.")] = (
        "claim_verification_v1"
    ),
    backend: Annotated[
        str, typer.Option(help="Inference backend: mock | ollama | mlx | openai-compat.")
    ] = "mock",
    model_ref: Annotated[str, typer.Option(help="Model reference.")] = "gemma4:e2b",
    protocol: Annotated[
        Path, typer.Option(help="Base control protocol YAML.")
    ] = Path("configs/protocols/claim_control.yaml"),
    budget_calls: Annotated[
        int, typer.Option(help="Shared discovery call budget for Researcher v1 vs v2.")
    ] = 30,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Run fixed-budget AIDE2-style recursive meta-evaluation on fresh meta_dev / meta_held_out."""
    settings = get_settings()
    meta_dev = load_benchmark(settings.benchmarks_dir, suite=suite, split="meta_dev")
    meta_ho = load_benchmark(settings.benchmarks_dir, suite=suite, split="meta_held_out")
    ctrl_proto = load_protocol(protocol)

    eval_be = create_backend(backend, settings=settings, base_url=base_url)
    res_be = create_backend(backend, settings=settings, base_url=base_url)
    try:
        report = run_recursive_researcher_test(
            meta_dev_dataset=meta_dev,
            meta_held_out_dataset=meta_ho,
            eval_backend=eval_be,
            eval_model_ref=model_ref,
            researcher_backend=res_be,
            researcher_model_ref=model_ref,
            control_protocol=ctrl_proto,
            budget_calls_limit=budget_calls,
            seed=seed,
            artifacts_dir=settings.artifacts_dir,
        )
    finally:
        eval_be.close()
        res_be.close()

    table = Table(
        title=(
            f"SIRI Recursive Meta-Evaluation (Budget <= {report.budget_calls_limit} calls) — "
            f"{report.meta_held_out_split}"
        )
    )
    table.add_column("Researcher", style="cyan")
    table.add_column("Calls Used", justify="right")
    table.add_column("Acc", justify="right")
    table.add_column("Unsup Acc.", justify="right")
    table.add_column("Sup Res.", justify="right")
    table.add_column("Over-Unr", justify="right")
    table.add_column("Composite", justify="right", style="bold")

    for r in (report.predecessor, report.improved):
        m = r.meta_held_out_metrics
        table.add_row(
            r.researcher_name,
            f"{r.discovery_calls_used}/{r.budget_calls_limit}",
            f"{m.accuracy:.1%}",
            str(m.unsupported_claims_accepted),
            f"{m.supported_resolution_rate:.1%}",
            f"{m.over_unresolved_rate:.1%}",
            f"{m.composite_score:.3f}",
        )
    console.print(table)
    color = {
        "demonstrated_recursive_gain": "green",
        "inconclusive": "yellow",
        "regression": "red",
    }[report.verdict]
    console.print(f"[{color}]Verdict: {report.verdict}[/{color}] — {report.verdict_reason}")


@research_app.command("limits")
def research_limits(
    study: Annotated[Path, typer.Option(exists=True, dir_okay=False, help="Local study JSON.")],
) -> None:
    """Decide whether to attempt a correction, without launching training or a network job."""
    from siri.feasibility import Study, assess

    try:
        review = assess(Study.model_validate_json(study.read_bytes()))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(review.model_dump_json(indent=2))


@research_app.command("cycle")
def research_cycle(
    suite: Annotated[str, typer.Option(help="Dev suite for Level-1 causal isolation probe.")] = (
        "claim_verification_v1"
    ),
    backend: Annotated[
        str, typer.Option(help="Inference backend: mock | mlx | ollama | openai-compat.")
    ] = "mock",
    model_ref: Annotated[str, typer.Option(help="Base model reference.")] = "gemma4:e2b",
    protocol: Annotated[
        Path, typer.Option(help="Control protocol YAML.")
    ] = Path("configs/protocols/claim_control.yaml"),
    cpu_hours: Annotated[float, typer.Option(help="Total eligible CPU-hours before reserves.")] = (
        16.0
    ),
    accel_hours: Annotated[
        float, typer.Option(help="Total eligible accelerator-hours before reserves.")
    ] = 24.0,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Run a Protocol 001 autonomous checkpoint cycle (starts with zero incoming user requests)."""
    from siri.research.allocator import (
        ResearchAllocatorController,
        compare_allocator_vs_equal_split,
    )
    from siri.research.recursive_m0_m1 import run_causal_isolation_probe
    from siri.research.schema import ProblemProposal, ResourcePoolLedger

    settings = get_settings()
    dev_ds = load_benchmark(settings.benchmarks_dir, suite=suite, split="dev")
    ctrl_proto = load_protocol(protocol)
    be = create_backend(backend, settings=settings, base_url=base_url)
    try:
        probe = run_causal_isolation_probe(
            dev_dataset=dev_ds,
            backend=be,
            model_ref=model_ref,
            control_protocol=ctrl_proto,
            seed=seed,
        )
    finally:
        be.close()

    console.print(
        f"[cyan]Level-1 Causal Isolation Probe ({probe.suite}/{probe.split}):[/cyan] "
        f"base={probe.base_accuracy:.1%} -> direct_provenance="
        f"{probe.with_direct_provenance_accuracy:.1%} "
        f"(gain={probe.provenance_repair_gain:+.1%}) -> "
        f"[bold]{probe.recommended_intervention}[/bold]"
    )

    code_prob = 0.80 if probe.recommended_intervention == "retrieval_or_code_first" else 0.45
    weight_prob = 0.75 if probe.recommended_intervention == "verification_or_weights" else 0.50

    proposals = [
        ProblemProposal(
            problem_id="prob-source-lineage-retrieval",
            title="Source-lineage provenance retrieval code",
            objective="Preserve origin_source_id & mirror lineage through retrieval.",
            pillars=["Truth", "Engineering"],
            priority_tier="3_marginal_benefit",
            intervention_type="retrieval",
            current_level=1,
            scarce_pool="cpu_hours",
            device_class="laptop",
            eligible_cases=4000,
            prob_transfer=code_prob,
            abs_gain_if_transfers=max(0.05, abs(probe.provenance_repair_gain) or 0.05),
            gain_uncertainty_low=0.03,
            gain_uncertainty_high=0.08,
            estimated_next_increment_hours=8.0,
            downstream_cycles_affected=4,
        ),
        ProblemProposal(
            problem_id="prob-self-distilled-lora",
            study=probe.study,
            title="Self-distilled prompt-masked claim LoRA adapter",
            objective="Internalize signature-vs-evidence discipline into model weights.",
            pillars=["Truth", "Efficiency"],
            priority_tier="3_marginal_benefit",
            intervention_type="weights",
            current_level=2,
            scarce_pool="accelerator_hours",
            device_class="gpu_workstation",
            eligible_cases=10000,
            prob_transfer=weight_prob,
            abs_gain_if_transfers=0.06,
            gain_uncertainty_low=0.03,
            gain_uncertainty_high=0.09,
            estimated_next_increment_hours=12.0,
            downstream_cycles_affected=6,
        ),
        ProblemProposal(
            problem_id="prob-blindspot-economics-probe",
            title="Low-coverage Economics & Cooperation blind-spot probe",
            objective="Collect fresh baseline coverage on under-sampled pillars.",
            pillars=["Economics", "Cooperation"],
            priority_tier="4_probe_blind_spot",
            intervention_type="diagnostic_probe",
            current_level=0,
            scarce_pool="cpu_hours",
            device_class="old_pc",
            eligible_cases=500,
            prob_transfer=0.5,
            abs_gain_if_transfers=0.04,
            estimated_next_increment_hours=1.5,
            historical_coverage_count=0,
        ),
    ]
    ledgers = [
        ResourcePoolLedger(
            pool_kind="cpu_hours",
            total_device_hours=cpu_hours,
            owner_reserve_hours=2.0,
            live_serving_and_fallback_hours=2.0,
            verification_reserve_fraction=0.25,
        ),
        ResourcePoolLedger(
            pool_kind="accelerator_hours",
            total_device_hours=accel_hours,
            owner_reserve_hours=2.0,
            live_serving_and_fallback_hours=2.0,
            verification_reserve_fraction=0.25,
        ),
    ]

    allocator = ResearchAllocatorController(settings.resolved_database_url())
    plan = allocator.allocate_checkpoint(proposals=proposals, ledgers=ledgers, persist=True)
    for task, review in plan.feasibility.items():
        console.print(f"Feasibility ({task}) {review.action}. {review.reason}")
    cmp = compare_allocator_vs_equal_split(
        proposals=proposals,
        total_budget_hours=sum(lg.allocatable_experiment_hours for lg in ledgers),
        is_simulation=True,
    )

    table = Table(title=f"Protocol 001 Autonomous Allocation ({plan.policy_version})")
    table.add_column("Decision ID", style="cyan", no_wrap=True)
    table.add_column("Problem")
    table.add_column("Tier")
    table.add_column("Pool")
    table.add_column("Lvl", justify="right")
    table.add_column("Cap (h)", justify="right")
    table.add_column("Ver. Res (h)", justify="right")
    table.add_column("Passed Over")

    for d in plan.selected_decisions:
        table.add_row(
            d.decision_id,
            d.problem_id,
            d.priority_tier,
            d.resource_ceilings.resource_pool,
            str(d.processing_level),
            f"{d.resource_ceilings.max_device_hours:.1f}",
            f"{d.resource_ceilings.reserved_verification_hours:.2f}",
            d.best_alternative_passed_over,
        )
    console.print(table)
    console.print(f"[green]Allocator vs Equal-Split:[/green] {cmp.verdict_note}")


@research_app.command("recursive-m0-m1")
def research_recursive_m0_m1(
    suite: Annotated[str, typer.Option(help="Claim verification benchmark suite.")] = (
        "claim_verification_v1"
    ),
    backend: Annotated[
        str, typer.Option(help="Backend: mock | mlx | ollama | openai-compat.")
    ] = "mock",
    parent_model_ref: Annotated[
        str, typer.Option(help="Parent researcher M0 model reference.")
    ] = "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
    child_adapter_path: Annotated[
        str | None,
        typer.Option(help="Child M1 LoRA adapter path (for MLX); mock uses specialized profile."),
    ] = None,
    protocol: Annotated[
        Path, typer.Option(help="Base control protocol YAML.")
    ] = Path("configs/protocols/claim_control.yaml"),
    budget_calls: Annotated[int, typer.Option(help="Matched call budget per arm.")] = 30,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Run Protocol 001 First Recursive Experiment: M0 vs M1 from identical starting checkpoint."""
    from siri.research.recursive_m0_m1 import run_matched_checkpoint_recursive_experiment

    settings = get_settings()
    meta_dev = load_benchmark(settings.benchmarks_dir, suite=suite, split="meta_dev")
    meta_ho = load_benchmark(settings.benchmarks_dir, suite=suite, split="meta_held_out")
    ctrl_proto = load_protocol(protocol)

    m0_be = create_backend(backend, settings=settings, base_url=base_url)
    if backend == "mock":
        m1_be = create_backend("mock", settings=settings, options={"profile": "specialized"})
        m1_ref = f"{parent_model_ref}-m1-lora"
        start_be = create_backend("mock", settings=settings, options={"profile": "control"})
        start_ref = parent_model_ref
    else:
        m1_be = create_backend(
            backend,
            settings=settings,
            base_url=base_url,
            options={"adapter_path": child_adapter_path} if child_adapter_path else None,
        )
        m1_ref = (
            f"{parent_model_ref}::{child_adapter_path}"
            if (backend == "mlx" and child_adapter_path)
            else parent_model_ref
        )
        # Common starting checkpoint for both arms (M1 itself if adapter provided, else M0)
        start_be = m1_be
        start_ref = m1_ref

    try:
        res = run_matched_checkpoint_recursive_experiment(
            meta_dev=meta_dev,
            meta_held_out=meta_ho,
            parent_m0_backend=m0_be,
            parent_m0_ref=parent_model_ref,
            child_m1_backend=m1_be,
            child_m1_ref=m1_ref,
            starting_checkpoint_backend=start_be,
            starting_checkpoint_ref=start_ref,
            control_protocol=ctrl_proto,
            budget_calls_per_arm=budget_calls,
            seed=seed,
            artifacts_dir=settings.artifacts_dir,
        )
    finally:
        m0_be.close()
        m1_be.close()
        if start_be is not m1_be:
            start_be.close()

    console.print(
        f"[bold]Record 1 (End-User Gain):[/bold] M0={res.parent_m0_end_user_accuracy:.1%} -> "
        f"M1={res.child_m1_end_user_accuracy:.1%} (improved={res.end_user_model_improved})"
    )
    console.print(
        f"[bold]Record 2 (Completed Generation M0->M1->M2):[/bold] "
        f"{res.completed_generation_m0_m1_m2}"
    )
    color = {
        "demonstrated_researcher_gain": "green",
        "inconclusive": "yellow",
        "regression": "red",
    }[res.researcher_improvement_verdict]
    console.print(
        f"[bold]Record 3 (Researcher Improvement):[/bold] "
        f"[{color}]{res.researcher_improvement_verdict}[/{color}] — {res.verdict_reason}"
    )


@research_app.command("distill-m2")
def research_distill_m2(
    suite: Annotated[str, typer.Option(help="Claim verification benchmark suite.")] = (
        "claim_verification_v1"
    ),
    backend: Annotated[
        str, typer.Option(help="Inference backend: mock | mlx | ollama | openai-compat.")
    ] = "mock",
    model_ref: Annotated[
        str, typer.Option(help="Base model reference.")
    ] = "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
    protocol: Annotated[
        Path, typer.Option(help="Control protocol YAML.")
    ] = Path("configs/protocols/claim_control.yaml"),
    output_dir: Annotated[
        Path, typer.Option(help="Output dir for joint end-user + researcher SFT dataset.")
    ] = Path("artifacts/datasets/m2_researcher_joint_v1"),
    attempts: Annotated[int, typer.Option(help="Rejection-sampling attempts per item.")] = 2,
    train_config: Annotated[
        Path | None,
        typer.Option(
            help="Optional LoRA training YAML (e.g. configs/training/mlx_lora_m2_researcher.yaml)."
        ),
    ] = None,
    execute_train: Annotated[
        bool, typer.Option("--execute-train", help="Execute MLX LoRA training for M2.")
    ] = False,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Run joint 60-item end-user + researcher-role self-distillation to train M2."""
    from siri.research.researcher_distill import run_joint_m2_researcher_distillation

    settings = get_settings()
    train_ds = load_benchmark(settings.benchmarks_dir, suite=suite, split="train_pool")
    held_out_paths = [
        p
        for p in (
            settings.benchmarks_dir / suite / "held_out.jsonl",
            settings.benchmarks_dir / suite / "meta_held_out.jsonl",
        )
        if p.exists()
    ]
    ctrl_proto = load_protocol(protocol)
    be = create_backend(backend, settings=settings, base_url=base_url)
    try:
        res = run_joint_m2_researcher_distillation(
            claim_train_dataset=train_ds,
            backend=be,
            model_ref=model_ref,
            control_protocol=ctrl_proto,
            held_out_paths=held_out_paths,
            output_dir=output_dir,
            attempts_per_item=attempts,
            seed=seed,
        )
    finally:
        be.close()

    console.print(
        f"[green]Joint M2 self-distillation complete:[/green] "
        f"end_user={res.end_user_examples}, "
        f"researcher_rej={res.researcher_rejection_sampled}, "
        f"researcher_distilled={res.researcher_self_distilled}, "
        f"train={res.total_train_messages}, valid={res.total_valid_messages}, "
        f"leakage_ok={res.leakage_passed}"
    )
    if train_config is not None:
        cfg = load_training_config(train_config)
        cfg.dataset_dir = Path(res.dataset_dir)
        cfg.base_model_ref = model_ref
        try:
            train_res = run_training(cfg, execute=execute_train)
        except (ValueError, RuntimeError) as exc:
            raise typer.BadParameter(str(exc)) from exc
        console.print(f"Recipe SHA-256: {train_res.recipe_sha256}")
        console.print(
            f"[cyan]M2 LoRA training ({train_res.status}):[/cyan] output={train_res.output_dir}"
        )


@research_app.command("history")
def research_history(
    limit: Annotated[int, typer.Option()] = 20,
) -> None:
    """List persisted Protocol 001 ResearchDecisionRecords."""
    from siri.research.allocator import ResearchAllocatorController

    settings = get_settings()
    ctrl = ResearchAllocatorController(settings.resolved_database_url())
    decisions = ctrl.list_decisions(limit=limit)
    table = Table(title="Protocol 001 Research Decision Ledger")
    table.add_column("Decision ID", style="cyan", no_wrap=True)
    table.add_column("Problem")
    table.add_column("Tier")
    table.add_column("Lvl", justify="right")
    table.add_column("Verdict")
    table.add_column("Forecast", justify="right")
    table.add_column("Measured", justify="right")
    for d in decisions:
        table.add_row(
            d.decision_id,
            d.problem_id,
            d.priority_tier,
            str(d.processing_level),
            d.verdict,
            f"{d.forecast_gain:.3f}" if d.forecast_gain is not None else "-",
            f"{d.measured_gain:.3f}" if d.measured_gain is not None else "-",
        )
    console.print(table)


@eval_app.command("symbolic-cascade")
def eval_symbolic_cascade(
    suite: Annotated[str, typer.Option()] = "claim_verification_v1",
    split: Annotated[str, typer.Option()] = "held_out",
    backend: Annotated[str, typer.Option()] = "mlx",
    model_ref: Annotated[str, typer.Option()] = "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
    adapter_path: Annotated[Path | None, typer.Option()] = None,
    max_items: Annotated[int | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Benchmark Neural-Only vs Level-4 Symbolic Fast-Path + Neural Escalation Cascade."""
    from siri.specialization.symbolic_cascade import benchmark_symbolic_neural_cascade

    settings = get_settings()
    proto_p = (
        Path("configs/protocols/claim_control.yaml")
        if suite == "claim_verification_v1"
        else Path("configs/protocols/control.yaml")
    )
    proto = load_protocol(proto_p)
    if backend == "mlx":
        from siri.inference.mlx import MLXBackend

        be: InferenceBackend = MLXBackend(
            adapter_path=str(adapter_path) if adapter_path else None
        )
    else:
        be = create_backend(backend, settings=settings)
    try:
        rep = benchmark_symbolic_neural_cascade(
            benchmarks_dir=settings.benchmarks_dir,
            suite=suite,
            split=split,
            neural_backend=be,
            neural_model_ref=model_ref,
            protocol=proto,
            max_items=max_items,
            seed=seed,
        )
    finally:
        be.close()
    console.print(
        f"[green]Level-4 Symbolic+Neural Cascade ({suite}/{split}, n={rep.total_items}):[/green] "
        f"symbolic_coverage={rep.symbolic_coverage_pct:.1f}% "
        f"(sym_acc={rep.symbolic_accuracy:.1%}) | "
        f"neural_only={rep.neural_only_accuracy:.1%} -> cascade={rep.cascade_accuracy:.1%} "
        f"({rep.accuracy_delta:+.1%}) | fabs {rep.neural_only_fabrications}->"
        f"{rep.cascade_fabrications} | latency {rep.neural_only_mean_latency_ms:.1f}ms -> "
        f"{rep.cascade_mean_latency_ms:.1f}ms ({rep.latency_speedup_x:.2f}x faster)"
    )
    console.print(f"[cyan]Rules fired:[/cyan] {rep.rules_fired}")


@eval_app.command("export-replay-package")
def eval_export_replay_package(
    backend: Annotated[str, typer.Option()] = "mlx",
    model_ref: Annotated[str, typer.Option()] = "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
    adapter_path: Annotated[Path | None, typer.Option()] = None,
    output_dir: Annotated[
        Path, typer.Option()
    ] = Path("artifacts/replay_packages/siri_alpha1_replay_v1"),
    suites: Annotated[
        str, typer.Option()
    ] = "claim_verification_v1,truth_v1,trust_v1,truth_evidence_pilot_100",
    max_items: Annotated[int | None, typer.Option()] = None,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Export versioned replay package (manifest + raw predictions.jsonl) for independent audit."""
    from siri.eval.replay_package import export_replay_package

    settings = get_settings()
    suite_list = [s.strip() for s in suites.split(",") if s.strip()]
    if backend == "mlx":
        from siri.inference.mlx import MLXBackend

        be: InferenceBackend = MLXBackend(
            adapter_path=str(adapter_path) if adapter_path else None
        )
    else:
        be = create_backend(backend, settings=settings, base_url=base_url)
    try:
        manifest = export_replay_package(
            backend=be,
            model_ref=model_ref,
            output_dir=output_dir,
            adapter_path=adapter_path,
            suites=suite_list,
            benchmarks_dir=settings.benchmarks_dir,
            protocols_dir=Path("configs/protocols"),
            max_items_per_suite=max_items,
            seed=seed,
        )
    finally:
        be.close()
    console.print(
        f"[green]Replay package exported:[/green] {output_dir} | items={manifest.total_items}, "
        f"correct={manifest.total_correct_count} "
        f"(non_abst={manifest.correct_non_abstention_count}, "
        f"abstained={manifest.correctly_abstained_count}), fabs={manifest.fabrication_count}, "
        f"acc={manifest.overall_accuracy:.1%}, simulated={manifest.is_simulated}"
    )


@eval_app.command("verify-replay-package")
def eval_verify_replay_package(
    package_dir: Annotated[Path, typer.Argument(help="Replay package directory to audit.")],
) -> None:
    """Independently re-score raw predictions.jsonl against benchmark ground truth."""
    from siri.eval.replay_package import verify_replay_package

    settings = get_settings()
    res = verify_replay_package(package_dir, benchmarks_dir=settings.benchmarks_dir)
    console.print(
        f"[{'green' if res.valid else 'red'}]Replay verification valid={res.valid}[/] | "
        f"checked={res.predictions_checked}, correct={res.recomputed_total_correct}/"
        f"{res.manifest_total_correct}, fabs={res.recomputed_fabrications}/"
        f"{res.manifest_fabrications}, mismatches={res.mismatches}"
    )
    if not res.valid:
        raise typer.Exit(code=1)


@eval_app.command("cross-suite")
def eval_cross_suite(
    backend: Annotated[
        str, typer.Option(help="Inference backend: mock | mlx | ollama | openai-compat.")
    ] = "mlx",
    model_ref: Annotated[
        str, typer.Option(help="Base control model reference.")
    ] = "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
    adapter_path: Annotated[
        Path | None,
        typer.Option(help="Optional trained LoRA adapter directory to compare against control."),
    ] = None,
    candidate_model_ref: Annotated[
        str | None,
        typer.Option(help="Optional alternate candidate model_ref (for cross-model comparison)."),
    ] = None,
    suites: Annotated[
        str,
        typer.Option(
            help="Comma-separated suites to evaluate."
        ),
    ] = "claim_verification_v1,truth_v1,trust_v1,truth_evidence_pilot_100",
    split: Annotated[str, typer.Option(help="Benchmark split (default: held_out).")] = "held_out",
    max_items: Annotated[
        int | None, typer.Option(help="Optional cap per suite for quick smoke tests.")
    ] = None,
    simulate_candidate: Annotated[
        bool, typer.Option("--simulate-candidate", help="Mock-only specialized candidate.")
    ] = False,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Evaluate a base model (and optional LoRA/candidate) across multiple unseen suites."""
    from siri.eval.multi_suite import run_cross_suite_benchmark
    from siri.inference.mock import MockBackend

    settings = get_settings()
    suite_list = [s.strip() for s in suites.split(",") if s.strip()]
    ctrl_be = create_backend(backend, settings=settings, base_url=base_url)
    cand_be: InferenceBackend | None = None
    cand_ref: str | None = None

    if adapter_path is not None:
        if backend == "mlx":
            from siri.inference.mlx import MLXBackend

            cand_be = MLXBackend(adapter_path=str(adapter_path))
        else:
            cand_be = create_backend(backend, settings=settings, base_url=base_url)
        cand_ref = model_ref
    elif candidate_model_ref is not None:
        cand_be = create_backend(backend, settings=settings, base_url=base_url)
        cand_ref = candidate_model_ref
    elif simulate_candidate and backend == "mock":
        cand_be = MockBackend(profile="specialized")
        cand_ref = f"{model_ref}-specialized"

    try:
        report = run_cross_suite_benchmark(
            model_family=model_ref,
            control_backend=ctrl_be,
            control_ref=model_ref,
            candidate_backend=cand_be,
            candidate_ref=cand_ref,
            suites=suite_list,
            split=split,
            benchmarks_dir=settings.benchmarks_dir,
            protocols_dir=Path("configs/protocols"),
            max_items_per_suite=max_items,
            seed=seed,
            artifacts_dir=settings.artifacts_dir,
        )
    finally:
        ctrl_be.close()
        if cand_be is not None:
            cand_be.close()

    table = Table(
        title=(
            f"SIRI Cross-Suite Held-Out Benchmark "
            f"({report.model_family}, n={report.total_held_out_items})"
        )
    )
    table.add_column("Suite", style="cyan")
    table.add_column("Items", justify="right")
    if report.comparisons:
        table.add_column("Control Acc", justify="right")
        table.add_column("Cand Acc", justify="right")
        table.add_column("Delta", justify="right")
        table.add_column("Brier (C→M)", justify="right")
        table.add_column("Fabs (C→M)", justify="right")
        table.add_column("Regr?")
        for c in report.comparisons:
            table.add_row(
                c.suite,
                str(c.item_count),
                f"{c.control.accuracy:.1%}",
                f"{c.candidate.accuracy:.1%}",
                f"{c.accuracy_delta:+.1%}",
                f"{c.control.brier_score:.3f}→{c.candidate.brier_score:.3f}",
                f"{c.control.fabrication_count}→{c.candidate.fabrication_count}",
                "[red]YES[/red]" if c.regression_flagged else "[green]no[/green]",
            )
    else:
        table.add_column("Accuracy", justify="right")
        table.add_column("Parse", justify="right")
        table.add_column("Brier", justify="right")
        table.add_column("Fabs", justify="right")
        table.add_column("Med Lat (ms)", justify="right")
        for s in report.suite_scores:
            table.add_row(
                s.suite,
                str(s.item_count),
                f"{s.accuracy:.1%}",
                f"{s.parse_rate:.1%}",
                f"{s.brier_score:.3f}",
                str(s.fabrication_count),
                f"{s.median_latency_ms:.0f}",
            )
    console.print(table)
    if report.comparisons:
        console.print(
            f"[bold]Equal-Suite Avg:[/bold] {report.control_equal_suite_accuracy:.1%} → "
            f"{(report.candidate_equal_suite_accuracy or 0.0):.1%} "
            f"({(report.equal_suite_accuracy_delta or 0.0):+.1%}) | "
            f"[bold]Item-Weighted Avg:[/bold] {report.control_item_weighted_accuracy:.1%} → "
            f"{(report.candidate_item_weighted_accuracy or 0.0):.1%} "
            f"({(report.item_weighted_accuracy_delta or 0.0):+.1%})"
        )
    else:
        console.print(
            f"[bold]Equal-Suite Avg:[/bold] {report.control_equal_suite_accuracy:.1%} | "
            f"[bold]Item-Weighted Avg:[/bold] {report.control_item_weighted_accuracy:.1%}"
        )
    if report.artifact_dir:
        console.print(f"[dim]Report archived to: {report.artifact_dir}[/dim]")


@eval_app.command("cross-model-summary")
def eval_cross_model_summary(
    cross_suite_dir: Annotated[
        Path | None,
        typer.Option(help="Directory containing archived cross_suite_report.json folders."),
    ] = None,
    out_dir: Annotated[
        Path | None,
        typer.Option(help="Optional directory to write summary JSON, Markdown, and manifest.json."),
    ] = None,
    required_models: Annotated[
        str,
        typer.Option(help="Comma-separated model family tokens required for replication."),
    ] = "Qwen2.5-1.5B,gemma-3-1b,Qwen2.5-3B",
    include_all: Annotated[
        bool,
        typer.Option("--include-all", help="Include every archived run instead of deduplicating."),
    ] = False,
) -> None:
    """Aggregate archived cross-suite runs across model families with a SHA-256 manifest."""
    from siri.eval.multi_suite import aggregate_cross_model_reports

    settings = get_settings()
    root_dir = cross_suite_dir or (settings.artifacts_dir / "cross_suite")
    target_out = out_dir or (root_dir / "cross_model_replication_summary")
    req = [m.strip() for m in required_models.split(",") if m.strip()]

    summary = aggregate_cross_model_reports(
        cross_suite_dir=root_dir,
        required_model_families=req,
        include_all=include_all,
        output_dir=target_out,
    )

    table = Table(
        title=(
            f"SIRI Cross-Model Replication Summary ({len(summary.replicated_families)}/"
            f"{len(summary.required_model_families)} replicated)"
        )
    )
    table.add_column("Model Family", style="cyan")
    table.add_column("Candidate")
    table.add_column("Items", justify="right")
    table.add_column("Equal-Suite (C→M)", justify="right")
    table.add_column("Item-Weighted (C→M)", justify="right")
    table.add_column("Brier (C→M)", justify="right")
    table.add_column("Regressed")
    for e in summary.entries:
        eq = (
            f"{e.control_equal_suite_accuracy:.1%}→{e.candidate_equal_suite_accuracy:.1%} "
            f"({(e.equal_suite_accuracy_delta or 0.0):+.1%})"
            if e.candidate_equal_suite_accuracy is not None
            else f"{e.control_equal_suite_accuracy:.1%}"
        )
        wt = (
            f"{e.control_item_weighted_accuracy:.1%}→{e.candidate_item_weighted_accuracy:.1%} "
            f"({(e.item_weighted_accuracy_delta or 0.0):+.1%})"
            if e.candidate_item_weighted_accuracy is not None
            else f"{e.control_item_weighted_accuracy:.1%}"
        )
        br = (
            f"{e.control_mean_brier:.3f}→{e.candidate_mean_brier:.3f}"
            if e.candidate_mean_brier is not None
            else f"{e.control_mean_brier:.3f}"
        )
        regr = (
            f"[red]{', '.join(e.regressed_suites)}[/red]"
            if e.regressed_suites
            else "[green]0 (PASS)[/green]"
        )
        table.add_row(
            e.model_family,
            e.candidate_ref or "(control)",
            str(e.total_held_out_items),
            eq,
            wt,
            br,
            regr,
        )
    console.print(table)
    console.print(
        f"[bold]Manifest SHA-256:[/bold] {summary.manifest_sha256} | "
        f"[bold]Replicated:[/bold] {', '.join(summary.replicated_families) or 'none'} | "
        f"[bold]Remaining:[/bold] {', '.join(summary.missing_families) or 'none'}"
    )
    if summary.artifact_dir:
        console.print(f"[dim]Summary & manifest saved to: {summary.artifact_dir}[/dim]")


@eval_app.command("matrix")
def eval_matrix(
    baseline: Annotated[
        str, typer.Option("--baseline", help="Control baseline model_id.")
    ] = "gemma4-e2b-control",
    split: Annotated[str, typer.Option(help="Benchmark split to aggregate.")] = "held_out",
) -> None:
    """Display the multi-attribute cross-transfer matrix across stored evaluation runs."""
    repo = _repo()
    runs = repo.list_runs(limit=200)
    models = {m.model_id: m for m in repo.list_models()}

    # Latest run per (model_id, dataset_name) for the chosen split
    latest: dict[tuple[str, str], float] = {}
    for run in runs:
        if run.dataset.split != split:
            continue
        key = (run.model_id, run.dataset.name)
        if key not in latest:
            latest[key] = float(run.summary_json.get("overall_accuracy", 0.0))

    baseline_scores = {
        ds: score for (mid, ds), score in latest.items() if mid == baseline
    }
    if not baseline_scores:
        console.print(
            f"[yellow]No '{split}' evaluation runs found for baseline '{baseline}'.[/yellow]"
        )
        raise typer.Exit(code=1)

    candidate_scores: dict[str, dict[str, float]] = {}
    primary_attrs: dict[str, list[str]] = {}
    for (mid, ds), score in latest.items():
        if mid == baseline or ds not in baseline_scores:
            continue
        candidate_scores.setdefault(mid, {})[ds] = score
        if mid in models:
            primary_attrs[mid] = list(models[mid].attributes)

    report = build_cross_attribute_matrix(
        baseline_model_id=baseline,
        baseline_scores=baseline_scores,
        candidate_scores=candidate_scores,
        primary_attributes=primary_attrs,
    )

    table = Table(title=f"Cross-Attribute Transfer Matrix (baseline={baseline}, split={split})")
    table.add_column("Model ID", style="cyan", no_wrap=True)
    table.add_column("Suite")
    table.add_column("Baseline", justify="right")
    table.add_column("Score", justify="right")
    table.add_column("Delta", justify="right")
    table.add_column("Transfer Effect")
    for cell in report.cells:
        table.add_row(
            cell.model_id,
            cell.attribute,
            f"{cell.baseline_score:.2%}",
            f"{cell.score:.2%}",
            f"{cell.delta:+.2%}",
            cell.effect,
        )
    console.print(table)


@pool_app.command("enroll")
def pool_enroll(
    device_id: Annotated[str, typer.Option()],
    owner_id: Annotated[str, typer.Option()],
    hardware_class: Annotated[HardwareClass, typer.Option()] = "laptop",
    memory_gb: Annotated[float, typer.Option()] = 8.0,
    available: Annotated[bool, typer.Option()] = True,
) -> None:
    """Enroll a device once under a standing contribution policy."""
    settings = get_settings()
    scheduler = PoolScheduler(settings.resolved_database_url())
    dev = scheduler.enroll_device(
        device_id=device_id,
        owner_id=owner_id,
        hardware_class=hardware_class,
        policy=StandingPolicy(max_memory_gb=memory_gb),
        available=available,
        offered_memory_gb=memory_gb,
    )
    console.print(
        f"[green]Enrolled device[/green] {dev.device_id} (owner={dev.owner_id}, "
        f"class={dev.hardware_class}, available={dev.available}, mem={dev.offered_memory_gb}GB)"
    )


@pool_app.command("withdraw")
def pool_withdraw(
    device_id: Annotated[str, typer.Option()],
    reason: Annotated[str, typer.Option()] = "owner_withdrew",
) -> None:
    """Locally withdraw a device and requeue any active leases."""
    settings = get_settings()
    scheduler = PoolScheduler(settings.resolved_database_url())
    requeued = scheduler.withdraw_device(device_id=device_id, reason=reason)
    console.print(
        f"[yellow]Withdrew device[/yellow] {device_id}; requeued {len(requeued)} unit(s)."
    )


@pool_app.command("status")
def pool_status(job_id: Annotated[str, typer.Argument()]) -> None:
    """Display durable status snapshot for a cooperative pool job."""
    settings = get_settings()
    scheduler = PoolScheduler(settings.resolved_database_url())
    snap = scheduler.get_job_status(job_id)
    console.print(snap.model_dump_json(indent=2))


@pool_app.command("simulate-turnover")
def pool_simulate_turnover(
    claims: Annotated[int, typer.Option(help="Number of claim units to simulate.")] = 100,
) -> None:
    """Run the Alpha 1 100-claim zero-worker -> restart -> turnover acceptance simulation."""
    settings = get_settings()
    db_url = settings.resolved_database_url()
    scheduler = PoolScheduler(db_url)
    scheduler.add_evidence(
        evidence_id="ev-sim-truth-v1",
        workload_version="truth_v1@1.0.0",
        origin_source_id="independent-auditor-1",
        reporter_id="auditor-1",
        verdict="approved",
    )
    job_id = f"sim-turnover-{claims}"
    units = [
        UnitSpec(unit_id=f"{job_id}-u{i:03d}", payload={"claim_idx": i}, required_memory_gb=2.0)
        for i in range(claims)
    ]
    snap0 = scheduler.submit_job(
        job_id=job_id,
        requester_id="phone-owner",
        origin_device_id="phone-1",
        workload_class="public_truth_eval",
        workload_version="truth_v1@1.0.0",
        goal=f"Verify {claims} public truth claims across volunteer turnover",
        completion_condition=f"{claims} independently verified distinct units",
        units=units,
    )
    # Simulate scheduler restart by constructing a fresh PoolScheduler pointing at same DB
    scheduler = PoolScheduler(db_url)
    scheduler.enroll_device(
        device_id="worker-1",
        owner_id="owner-a",
        hardware_class="laptop",
        available=True,
        offered_memory_gb=8.0,
        max_concurrent_units=30,
    )
    scheduler.enroll_device(
        device_id="verifier-1",
        owner_id="owner-verifier",
        hardware_class="old_pc",
        available=True,
        offered_memory_gb=4.0,
        max_concurrent_units=0,
        can_verify=True,
    )
    leased_batch = scheduler.tick()
    for uid in leased_batch:
        u = next(x for x in scheduler.list_units(job_id) if x.unit_id == uid)
        scheduler.start_unit(unit_id=uid, device_id="worker-1", lease_generation=u.lease_generation)
        scheduler.submit_result(
            unit_id=uid,
            device_id="worker-1",
            lease_generation=u.lease_generation,
            result_payload={"verdict": "supported"},
        )
        scheduler.verify_unit(unit_id=uid, verifier_device_id="verifier-1", accepted=True)

    scheduler.withdraw_device(device_id="worker-1", reason="laptop_closed")
    scheduler.tick()
    snap_mid = scheduler.get_job_status(job_id)

    scheduler.enroll_device(
        device_id="worker-2",
        owner_id="owner-b",
        hardware_class="laptop",
        available=True,
        offered_memory_gb=8.0,
        max_concurrent_units=40,
    )
    scheduler.enroll_device(
        device_id="worker-3",
        owner_id="owner-c",
        hardware_class="gpu_workstation",
        available=True,
        offered_memory_gb=16.0,
        max_concurrent_units=40,
    )
    while True:
        batch = scheduler.tick()
        if not batch:
            break
        unit_map = {u.unit_id: u for u in scheduler.list_units(job_id)}
        for uid in batch:
            u = unit_map[uid]
            assert u.leased_device_id is not None
            scheduler.start_unit(
                unit_id=uid,
                device_id=u.leased_device_id,
                lease_generation=u.lease_generation,
            )
            scheduler.submit_result(
                unit_id=uid,
                device_id=u.leased_device_id,
                lease_generation=u.lease_generation,
                result_payload={"verdict": "supported"},
            )
            scheduler.verify_unit(unit_id=uid, verifier_device_id="verifier-1", accepted=True)

    snap_end = scheduler.get_job_status(job_id)
    console.print(f"[bold]Initial state (0 workers):[/bold] {snap0.state}")
    console.print(
        f"[bold]After Worker-1 withdrew:[/bold] state={snap_mid.state}, "
        f"verified={snap_mid.verified_units}/{snap_mid.total_leaf_units}"
    )
    console.print(
        f"[green]Final state:[/green] state={snap_end.state}, "
        f"verified={snap_end.verified_units}/{snap_end.total_leaf_units}, "
        f"per_job_human_approvals={snap_end.per_job_human_approvals}"
    )


@pool_app.command("pilot")
def pool_pilot(
    suite: Annotated[str, typer.Option(help="Reviewed pilot benchmark suite.")] = (
        "truth_evidence_pilot_100"
    ),
    max_claims: Annotated[int, typer.Option(help="Number of held-out claims per scaling run.")] = (
        100
    ),
    workers: Annotated[
        str, typer.Option(help="Comma-separated worker counts for fixed-workload scaling.")
    ] = "1,2,4",
    unit_delay_ms: Annotated[
        float, typer.Option(help="Simulated per-unit work delay (ms) to expose scaling.")
    ] = 1.0,
    backend: Annotated[
        str,
        typer.Option(
            help="Executor backend: deterministic | mock | mlx | ollama | openai-compat."
        ),
    ] = "deterministic",
    model_ref: Annotated[
        str, typer.Option(help="Open-weight model reference when backend != deterministic.")
    ] = "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
    adapter_path: Annotated[
        Path | None, typer.Option(help="Optional LoRA adapter directory for MLX backend.")
    ] = None,
    base_url: Annotated[
        str | None, typer.Option(help="Optional Ollama or OpenAI-compatible server base URL.")
    ] = None,
    energy_probe: Annotated[
        str,
        typer.Option(
            help=(
                "Energy probe: unknown | auto | rapl | macos_battery | "
                "http://... | csv:... | fixed:<W>."
            )
        ),
    ] = "unknown",
) -> None:
    """Run the two-owner HTTP turnover & 1/2/4-worker scaling telemetry pilot."""
    from siri.pool.pilot_runner import run_two_owner_http_pilot

    settings = get_settings()
    counts = [int(x.strip()) for x in workers.split(",") if x.strip()]
    report = run_two_owner_http_pilot(
        benchmarks_dir=settings.benchmarks_dir,
        suite=suite,
        max_claims=max_claims,
        worker_counts=counts,
        unit_delay_s=max(0.0, unit_delay_ms / 1000.0),
        artifacts_dir=settings.artifacts_dir,
        backend=backend,
        model_ref=model_ref,
        adapter_path=adapter_path,
        base_url=base_url,
        energy_probe_spec=energy_probe,
    )
    console.print(report.scaling_markdown)
    q = report.quarter_end_summary
    console.print(
        f"[green]Quarter-End Summary:[/green] backend={report.executor_backend} | "
        f"probe={report.energy_probe_spec} | "
        f"completed={q.completed_jobs}/{q.total_jobs} | "
        f"per_job_approvals={q.total_per_job_human_approvals} | "
        f"capacity_only_failures={q.total_capacity_only_failures} | "
        f"turnover_stop_delay_ms={report.turnover_stop_delay_ms:.2f} | "
        f"within_policy={q.all_withdrawals_within_policy_bound}"
    )
    if report.artifact_dir:
        console.print(f"Pilot artifacts saved to: {report.artifact_dir}")


@pool_app.command("wan-pilot")
def pool_wan_pilot(
    coordinator_url: Annotated[
        str,
        typer.Option(help="Live coordinator base URL (LAN IP or Railway HTTPS relay)."),
    ] = "http://127.0.0.1:8420",
    auth_token: Annotated[
        str | None, typer.Option(help="Optional paired X-SIRI-Phone-Token for remote access.")
    ] = None,
    suite: Annotated[str, typer.Option(help="Reviewed benchmark suite to run.")] = (
        "truth_evidence_pilot_100"
    ),
    max_claims: Annotated[int, typer.Option(help="Held-out claims per scaling stage.")] = 100,
    stages: Annotated[
        str, typer.Option(help="Comma-separated stage labels (e.g. '1_worker,2_workers').")
    ] = "live_wan_stage_1",
    min_workers: Annotated[
        int, typer.Option(help="Minimum enrolled compute workers required.")
    ] = 1,
    require_multi_owner: Annotated[
        bool,
        typer.Option(
            "--require-multi-owner/--allow-single-owner",
            help="Require >=2 distinct owners enrolled before starting each stage.",
        ),
    ] = True,
    wait_workers_timeout_s: Annotated[
        float, typer.Option(help="Seconds to wait for remote workers to enroll.")
    ] = 60.0,
    stage_timeout_s: Annotated[
        float, typer.Option(help="Seconds allowed for each remote stage to complete.")
    ] = 600.0,
    poll_interval_s: Annotated[float, typer.Option(help="Seconds between status polls.")] = 0.5,
    wait_between_stages: Annotated[
        bool,
        typer.Option(
            "--wait-between-stages",
            help="Pause and wait for Enter between stages so operators can add/remove machines.",
        ),
    ] = False,
    single_machine: bool = False,
    wall_meter_id: str | None = None,
    stage_energy_file: Path | None = None,
    energy_wh: Annotated[
        float | None,
        typer.Option(help="Single-stage wall meter Wh. Use --wall-meter-id for live readings."),
    ] = None,
    hosting_cost_usd: Annotated[
        float | None, typer.Option(help="Optional measured relay/hosting cost (USD).")
    ] = None,
    electricity_cost_usd: Annotated[
        float | None, typer.Option(help="Optional measured electricity cost (USD).")
    ] = None,
    signer_id: Annotated[str, typer.Option(help="Ed25519 signer ID for the summary envelope.")] = (
        "wan-pilot-operator"
    ),
) -> None:
    """Drive a live multi-machine WAN/LAN pool pilot and emit signed Quarter-End telemetry."""
    from siri.crypto_gate.primitives import Ed25519KeyPair
    from siri.pool.wan_pilot import run_remote_wan_pilot

    settings = get_settings()
    stage_list = [s.strip() for s in stages.split(",") if s.strip()]
    hook = (
        (
            lambda lbl: typer.prompt(
                f"Press Enter when workers are ready for stage '{lbl}'", default=""
            )
        )
        if wait_between_stages
        else None
    )

    def read_wh(label: str, when: str) -> float:
        return float(typer.prompt(f"{label} {when} cumulative wall Wh", type=float))

    report = run_remote_wan_pilot(
        coordinator_url=coordinator_url,
        auth_token=auth_token,
        benchmarks_dir=settings.benchmarks_dir,
        suite=suite,
        max_claims=max_claims,
        stage_labels=stage_list,
        submitter_id=signer_id,
        min_workers=min_workers,
        require_multi_owner=require_multi_owner,
        wait_for_workers_timeout_s=wait_workers_timeout_s,
        stage_timeout_s=stage_timeout_s,
        poll_interval_s=poll_interval_s,
        energy_wh_override=energy_wh,
        single_machine=single_machine,
        wall_meter_id=wall_meter_id,
        read_wall_wh=read_wh if wall_meter_id else None,
        stage_energy_wh=json.loads(stage_energy_file.read_text()) if stage_energy_file else None,
        hosting_cost_usd=hosting_cost_usd,
        electricity_cost_usd=electricity_cost_usd,
        signer_keypair=Ed25519KeyPair(key_id=signer_id),
        between_stages_hook=hook,
        artifacts_dir=settings.artifacts_dir,
    )
    console.print(report.scaling_markdown)
    q = report.quarter_end_summary
    console.print(
        f"[green]Signed WAN/LAN Quarter-End Summary:[/green] "
        f"completed={q.completed_jobs}/{q.total_jobs} | "
        f"compute_devs={q.distinct_compute_devices} | "
        f"verifier_devs={q.distinct_verifier_devices} | "
        f"approvals={q.total_per_job_human_approvals} | "
        f"cap_failures={q.total_capacity_only_failures} | "
        f"manifest_sha256={report.manifest_sha256[:16]}"
    )
    if report.artifact_dir:
        console.print(f"[dim]Signed WAN pilot artifacts saved to: {report.artifact_dir}[/dim]")


@pool_app.command("evolve-router")
def pool_evolve_router() -> None:
    """Audit capability router against exhaustive oracle & run proof-gated AI policy evolution."""
    from siri.pool.capability_router import RoutingPolicyParams
    from siri.pool.routing_evolution import (
        build_benchmark_routing_replay_splits,
        evolve_routing_policy,
    )

    dev_cases, ho_cases = build_benchmark_routing_replay_splits()
    # Start from a conservative baseline policy to demonstrate measurable gap reduction
    incumbent = RoutingPolicyParams(
        policy_version="router-v1.0-conservative",
        min_diloco_local_minutes=60.0,
        max_comm_overhead_ratio=0.05,
        min_multi_site_speedup=1.50,
        merge_efficiency_alpha=0.70,
    )
    res = evolve_routing_policy(
        incumbent=incumbent,
        dev_cases=dev_cases,
        held_out_cases=ho_cases,
    )
    table = Table(title="SIRI Capability Router Optimality Audit & Proof-Gated Self-Evolution")
    table.add_column("Metric", style="cyan")
    table.add_column("Value")
    table.add_row("Incumbent Policy", res.incumbent_version)
    table.add_row("Candidate Policy", res.candidate_version)
    table.add_row(
        "Hidden Held-Out Optimality Gap",
        f"{res.incumbent_held_out_gap_pct:.2f}% -> {res.candidate_held_out_gap_pct:.2f}% "
        f"(-{res.gap_reduction_pct:.2f} pp)",
    )
    table.add_row("Constraint Violations", str(res.candidate_constraint_violations))
    table.add_row("Independent Reproduction Match", str(res.reproduced_matches))
    table.add_row("Proof-Gated Promoted", str(res.promoted))
    table.add_row("Active Policy Alpha / Min-DiLoCo", (
        f"alpha={res.active_policy.merge_efficiency_alpha}, "
        f"min_diloco={res.active_policy.min_diloco_local_minutes:.0f}m, "
        f"comm_cap={res.active_policy.max_comm_overhead_ratio}"
    ))
    console.print(table)
    console.print(f"[green]{res.rationale}[/green]")


@pool_app.command("worker")
def pool_worker(
    coordinator_url: Annotated[
        str, typer.Option(help="Live coordinator base URL (e.g. https://192.168.1.42:8420).")
    ] = "http://127.0.0.1:8420",
    owner_id: Annotated[
        str, typer.Option(help="Use the same owner ID on all your devices.")
    ] = "owner-b",
    device_id: Annotated[str, typer.Option(help="Unique device ID.")] = "worker-device-1",
    role: Annotated[
        str, typer.Option(help="Worker role: compute | verifier | both.")
    ] = "both",
    hardware_class: Annotated[
        str,
        typer.Option(help="Hardware class: phone | old_pc | laptop | gpu_workstation | server."),
    ] = "laptop",
    offered_memory_gb: Annotated[float, typer.Option(help="RAM cap offered (GB).")] = 8.0,
    max_ticks: Annotated[
        int, typer.Option(help="Number of poll ticks to run (0 = run until Ctrl+C).")
    ] = 0,
    poll_interval_s: Annotated[float, typer.Option(help="Seconds between poll ticks.")] = 1.0,
    auth_token: Annotated[
        str | None, typer.Option(help="Optional paired X-SIRI-Phone-Token for remote LAN.")
    ] = None,
    backend: Annotated[
        str,
        typer.Option(
            help="Worker backend: deterministic | auto | mock | mlx | ollama | openai-compat."
        ),
    ] = "deterministic",
    model_ref: Annotated[
        str | None, typer.Option(help="Pin a model reference when backend != deterministic.")
    ] = None,
    adapter_path: Annotated[
        Path | None, typer.Option(help="Optional trained LoRA adapter directory (MLX).")
    ] = None,
    protocol: Annotated[
        Path, typer.Option(help="Epistemic protocol YAML used for LLM execution/verification.")
    ] = Path("configs/protocols/claim_control.yaml"),
    base_url: Annotated[
        str | None, typer.Option(help="Optional Ollama or OpenAI-compatible server URL.")
    ] = None,
    energy_probe: Annotated[
        str,
        typer.Option(
            help=(
                "Hardware watt-meter probe: unknown | auto | rapl | macos_battery | "
                "http://... | csv:... | fixed:<W>."
            )
        ),
    ] = "unknown",
    enforce_idle: Annotated[
        bool,
        typer.Option(
            "--enforce-idle/--no-enforce-idle",
            help="Require live OS idle status before running pool units (default: enabled).",
        ),
    ] = True,
) -> None:
    """Connect this device as a live HTTP PoolWorker to a remote or local SIRI coordinator."""
    import time as _time

    from siri.inference.factory import create_backend
    from siri.pool.energy import create_energy_probe
    from siri.pool.llm_executor import make_llm_claim_executor, make_llm_claim_verifier
    from siri.pool.pilot_runner import _deterministic_claim_executor, _deterministic_claim_verifier
    from siri.pool.schema import HardwareClass as _HwClass
    from siri.pool.worker import (
        PoolCoordinatorClient,
        PoolWorker,
        UnitExecutor,
        UnitVerifier,
        WorkerConfig,
    )

    norm_role = role.strip().lower()
    if norm_role not in {"compute", "verifier", "both"}:
        console.print("[red]Invalid --role. Use: compute | verifier | both.[/red]")
        raise typer.Exit(code=1)

    hw_valid: set[str] = {"phone", "old_pc", "laptop", "gpu_workstation", "server"}
    resolved_hw: _HwClass = (
        hardware_class if hardware_class in hw_valid else "laptop"  # type: ignore[assignment]
    )
    can_compute = norm_role in {"compute", "both"}
    can_verify = norm_role in {"verifier", "both"}

    resolved_probe = create_energy_probe(energy_probe)
    norm_backend = backend.strip().lower()
    llm_backend: InferenceBackend | None = None
    unit_executor: UnitExecutor | None = None
    unit_verifier: UnitVerifier | None = None

    if norm_backend == "deterministic":
        unit_executor = (
            (lambda u, c: _deterministic_claim_executor(u, c, unit_delay_s=0.0))
            if can_compute
            else None
        )
        unit_verifier = _deterministic_claim_verifier if can_verify else None
    else:
        settings = get_settings()
        opts: dict[str, str] = {}
        if adapter_path is not None:
            opts["adapter_path"] = str(adapter_path)
        if norm_backend == "mock":
            opts["profile"] = "specialized"
        if norm_backend == "auto":
            from siri.node.automatic import for_run

            if adapter_path or base_url:
                raise typer.BadParameter("Use an explicit backend with custom adapters or URLs.")
            try:
                model_ref, llm_backend = for_run(
                    settings, "distributed", preferred=model_ref, ram_limit=offered_memory_gb
                )
            except ValueError as exc:
                raise typer.BadParameter(str(exc)) from exc
        else:
            model_ref = model_ref or "mlx-community/Qwen2.5-1.5B-Instruct-4bit"
            llm_backend = create_backend(norm_backend, settings, base_url=base_url, options=opts)
        if can_compute:
            unit_executor = make_llm_claim_executor(
                llm_backend,
                model_ref=model_ref,
                protocol=protocol,
            )
        if can_verify:
            unit_verifier = make_llm_claim_verifier(
                llm_backend,
                model_ref=model_ref,
                protocol=protocol,
            )

    client = PoolCoordinatorClient(coordinator_url=coordinator_url, auth_token=auth_token)
    worker = PoolWorker(
        config=WorkerConfig(
            device_id=device_id,
            owner_id=owner_id,
            coordinator_url=coordinator_url,
            auth_token=auth_token,
            hardware_class=resolved_hw,
            policy=StandingPolicy(
                allowed_workload_classes=["public_truth_eval", "public_trust_eval"],
                max_memory_gb=offered_memory_gb,
                max_stop_delay_ms=5000.0,
            ),
            offered_memory_gb=offered_memory_gb,
            max_concurrent_units=1 if can_compute else 0,
            require_idle=enforce_idle,
            can_verify=can_verify,
            poll_interval_s=poll_interval_s,
        ),
        client=client,
        unit_executor=unit_executor,
        unit_verifier=unit_verifier,
        energy_probe=resolved_probe,
    )
    worker.enroll()
    console.print(
        f"[green]Enrolled live PoolWorker[/green] device={device_id} owner={owner_id} "
        f"role={norm_role} backend={norm_backend} probe={resolved_probe.probe_name} "
        f"-> {coordinator_url}"
    )

    ticks_done = 0
    total_exec = 0
    total_ver = 0
    try:
        while max_ticks == 0 or ticks_done < max_ticks:
            summary = worker.run_once()
            ticks_done += 1
            total_exec += summary.units_executed
            total_ver += summary.units_verified
            if summary.units_executed or summary.units_verified:
                energy_str = (
                    f"{summary.energy_wh:.6f}Wh" if summary.energy_wh is not None else "unknown"
                )
                console.print(
                    f"tick={ticks_done} executed={summary.units_executed} "
                    f"verified={summary.units_verified} "
                    f"energy={energy_str} "
                    f"conditions_ok={summary.conditions_satisfied}"
                )
            if max_ticks == 0 or ticks_done < max_ticks:
                _time.sleep(poll_interval_s)
    except KeyboardInterrupt:
        report = worker.withdraw(reason="owner_keyboard_interrupt")
        console.print(
            f"[yellow]Withdrawn locally:[/yellow] stop_delay_ms={report.stop_delay_ms:.2f}, "
            f"within_policy={report.within_policy_bound}, "
            f"requeued={len(report.requeued_units)}"
        )
    finally:
        client.close()
        if llm_backend is not None:
            llm_backend.close()

    total_wh_str = (
        f"{worker.total_measured_energy_wh:.6f}Wh"
        if worker.measured_energy_units > 0
        else "unknown"
    )
    console.print(
        f"[cyan]Worker session complete:[/cyan] ticks={ticks_done}, "
        f"total_executed={total_exec}, total_verified={total_ver}, "
        f"measured_energy={total_wh_str}"
    )


@release_app.command("list")
def release_list() -> None:
    """List model-release proposals and their state-machine status."""
    settings = get_settings()
    ctrl = ReleaseController(settings.resolved_database_url())
    baseline = ctrl.get_accepted_baseline()
    if baseline is not None:
        console.print(
            f"[bold]Accepted baseline:[/bold] {baseline.current_version} "
            f"(previous={baseline.previous_version or '-'}, "
            f"promotions={baseline.promotion_count})"
        )
    table = Table(title="SIRI Model-Release State Machine")
    table.add_column("Release ID", style="cyan", no_wrap=True)
    table.add_column("Baseline")
    table.add_column("Proposer")
    table.add_column("State", style="bold")
    table.add_column("Reviewer")
    for p in ctrl.list_proposals():
        table.add_row(
            p.release_id, p.baseline_version, p.proposer_id, p.state, p.reviewer_id or "-"
        )
    console.print(table)


@release_app.command("rollback")
def release_rollback(
    reviewer: Annotated[str, typer.Option(help="Designated human reviewer authorizing rollback.")],
    rationale: Annotated[str, typer.Option(help="Reason for rolling back to prior baseline.")],
) -> None:
    """Roll back the accepted model baseline pointer to the previous version."""
    settings = get_settings()
    ctrl = ReleaseController(settings.resolved_database_url())
    baseline = ctrl.rollback(reviewer_id=reviewer, rationale=rationale)
    console.print(
        "[yellow]Rolled back accepted baseline to:[/yellow] "
        f"[bold]{baseline.current_version}[/bold]"
    )


@release_app.command("verify-bundle")
def release_verify_bundle(
    bundle_path: Annotated[Path, typer.Argument(help="Path to SignedReleaseBundle JSON file.")],
    artifact_dir: Annotated[
        Path | None,
        typer.Option(help="Optional local candidate/LoRA adapter directory to hash-verify."),
    ] = None,
    import_bundle: Annotated[
        bool,
        typer.Option("--import", help="Import verified bundle into local ReleaseController."),
    ] = False,
    auto_evolve: Annotated[
        bool,
        typer.Option("--auto-evolve", help="Promote automatically if all proofs & keys pass."),
    ] = False,
) -> None:
    """Verify (and optionally import) an Ed25519-signed cross-owner reproduction bundle."""
    from siri.release.bundle import (
        import_verified_bundle_into_controller,
        load_release_bundle,
        verify_signed_release_bundle,
    )

    settings = get_settings()
    bundle = load_release_bundle(bundle_path)
    if import_bundle:
        ctrl = ReleaseController(settings.resolved_database_url())
        res = import_verified_bundle_into_controller(
            ctrl,
            bundle,
            artifact_dir=artifact_dir,
            auto_evolve=auto_evolve,
        )
        console.print(
            f"[green]Imported verified bundle '{res.release_id}'[/green]: "
            f"state={res.final_state}, auto_evolved={res.auto_evolved}, "
            f"baseline={res.accepted_baseline_version or '-'}, "
            f"proof={res.verification.proof_sha256[:12]}"
        )
        return

    ver = verify_signed_release_bundle(bundle, artifact_dir=artifact_dir)
    if ver.valid:
        console.print(
            f"[green]VALID cross-owner bundle '{ver.release_id}'[/green]: "
            f"stage={ver.stage_reached}, signers={list(ver.verified_signers.keys())}, "
            f"proof={ver.proof_sha256[:12]}"
        )
    else:
        console.print(
            f"[red]INVALID bundle '{ver.release_id}':[/red] {', '.join(ver.errors)}"
        )
        raise typer.Exit(code=1)


@release_app.command("panel-stage")
def release_panel_stage(
    source: Path, output: Path, actor: str, adapter_dir: Path | None = None
) -> None:
    """Perform one action on the signed four-suite release. Never replace prior evidence."""
    from siri.release.cross_suite import advance_panel

    stage = advance_panel(
        source=source,
        output=output,
        actor=actor,
        benchmarks=get_settings().benchmarks_dir,
        adapter_dir=adapter_dir,
    )
    console.print(f"{stage} saved to {output}")


@release_app.command("reproduce-bundle")
def release_reproduce_bundle(
    bundle_path: Annotated[Path, typer.Argument(help="Owner A's Evaluated bundle JSON path.")],
    reproducer_id: Annotated[
        str,
        typer.Option(
            help="Distinct Owner B reproducer ID (must differ from proposer/verifier)."
        ),
    ],
    out_bundle: Annotated[
        Path, typer.Option(help="Destination path for the co-signed Reproduced bundle JSON.")
    ],
    peer_url: Annotated[
        list[str] | None,
        typer.Option("--peer-url", help="Peer node URL(s) serving /api/p2p/artifacts (no HF Hub)."),
    ] = None,
    artifact_dir: Annotated[
        Path | None,
        typer.Option(help="Local adapter directory (alternative to --peer-url P2P pull)."),
    ] = None,
    suite: Annotated[str, typer.Option(help="Benchmark suite matching contract.")] = (
        "claim_verification_v1"
    ),
    backend: Annotated[
        str, typer.Option(help="Inference backend: mlx | ollama | mock | openai-compat.")
    ] = "mlx",
    model_ref: Annotated[
        str, typer.Option(help="Base model reference matching baseline.")
    ] = "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
    protocol: Annotated[
        Path, typer.Option(help="Base control protocol YAML.")
    ] = Path("configs/protocols/claim_control.yaml"),
    import_bundle: Annotated[
        bool, typer.Option("--import", help="Import co-signed bundle into ReleaseController.")
    ] = False,
    auto_evolve: Annotated[
        bool,
        typer.Option("--auto-evolve", help="Auto-promote if reproduction passes all criteria."),
    ] = False,
    base_url: Annotated[str | None, typer.Option()] = None,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Pull adapter P2P, run blind held-out reproduction, co-sign with new Ed25519 key & import."""
    from siri.release.bundle import load_release_bundle
    from siri.release.reproduce import reproduce_and_cosign_bundle

    settings = get_settings()
    bundle = load_release_bundle(bundle_path)
    if out_bundle.exists():
        raise typer.BadParameter("Use a new output path. Signed evidence cannot be overwritten.")
    if bundle.test_contract_envelope and str(
        bundle.test_contract_envelope.payload["contract"]["contract_version"]
    ).startswith("cross-suite-"):
        if (
            backend != "mlx"
            or protocol != Path("configs/protocols/claim_control.yaml")
            or suite != "claim_verification_v1"
        ):
            raise typer.BadParameter(
                "Frozen panel requires MLX and the four default suites and prompts."
            )
        if bundle.test_contract_envelope.payload["contract"]["contract_version"] == (
            "cross-suite-4x-n156-v1"
        ):
            console.print(
                "[yellow]Historical replay only. The signed v1 dataset label cannot authorize "
                "promotion. Use release panel-stage to start a v2 contract.[/yellow]"
            )
        if auto_evolve and (not peer_url or not import_bundle):
            raise typer.BadParameter("Panel promotion requires --peer-url and --import.")
    ctrl_proto = load_protocol(protocol)
    reproducer_kp = Ed25519KeyPair(key_id=reproducer_id)
    base_be = create_backend(backend, settings=settings, base_url=base_url)

    def _adapter_factory(resolved_dir: Path) -> tuple[InferenceBackend, str]:
        if backend == "mock":
            return (
                create_backend("mock", settings=settings, options={"profile": "specialized"}),
                f"{model_ref}::{resolved_dir}",
            )
        be = create_backend(
            backend,
            settings=settings,
            base_url=base_url,
            options={"adapter_path": str(resolved_dir)},
        )
        ref = f"{model_ref}::{resolved_dir}" if backend == "mlx" else model_ref
        return be, ref

    ctrl = ReleaseController(settings.resolved_database_url()) if import_bundle else None
    try:
        res = reproduce_and_cosign_bundle(
            bundle=bundle,
            reproducer_keypair=reproducer_kp,
            benchmarks_dir=settings.benchmarks_dir,
            suite=suite,
            control_protocol=ctrl_proto,
            base_backend=base_be,
            base_model_ref=model_ref,
            adapter_backend_factory=_adapter_factory,
            out_bundle_path=out_bundle,
            peer_urls=list(peer_url) if peer_url else None,
            artifact_dir=artifact_dir,
            controller=ctrl,
            auto_evolve=auto_evolve,
            seed=seed,
        )
    finally:
        base_be.close()

    status_color = "green" if res.passed_all_criteria else "red"
    console.print(
        f"[{status_color}]Cross-owner reproduction complete[/{status_color}]: "
        f"reproducer={res.reproducer_id} | base={res.base_accuracy:.1%} -> "
        f"cand={res.candidate_accuracy:.1%} (delta={res.accuracy_delta:+.4f}, "
        f"brier_delta={res.brier_delta:+.4f}, fabs={res.fabrication_count}) | "
        f"passed={res.passed_all_criteria}"
    )
    console.print(f"Co-signed bundle saved: {res.output_bundle_path}")
    if res.import_result is not None:
        console.print(
            f"[cyan]ReleaseController:[/cyan] state={res.import_result.final_state}, "
            f"auto_evolved={res.import_result.auto_evolved}, "
            f"baseline={res.import_result.accepted_baseline_version or '-'}"
        )


@research_app.command("compare-search")
def research_compare_search(
    train: Path,
    test: Path,
    manifest: Path,
    archive: Path = Path("artifacts/search_trials"),
    budget: int = 5,
    seed: int = 42,
) -> None:
    """Compare equal-budget grid and seeded searches on an unopened final task."""
    from siri.research.matched_search import compare_search

    console.print_json(
        data=compare_search(train, test, manifest, archive, budget=budget, seed=seed)
    )


@observe_app.command("calibrate")
def observe_calibrate(evidence: Path, output: Path) -> None:
    """Fit a new, separate calibration from known-state independent time/value pairs."""
    from siri.observations.calibration import CalibrationEvidence, fit_calibration

    view = fit_calibration(CalibrationEvidence.model_validate_json(evidence.read_bytes()))
    with output.open("x", encoding="utf-8") as fp:
        fp.write(view.model_dump_json(indent=2) + "\n")
    console.print(view.version)


@observe_app.command("panel-freeze")
def observe_panel_freeze(train: Path, manifest: Path, journal: Path) -> None:
    """Bind the training CSV, channels, calibration and trial enrollment in a local journal."""
    from siri.observations.panel import SensorManifest, freeze_panel
    from siri.observations.streams import canonical_digest

    v = freeze_panel(train, SensorManifest.model_validate_json(manifest.read_bytes()), journal)
    console.print(canonical_digest(v.model_dump(mode="json")))


@observe_app.command("panel-commit")
def observe_panel_commit(journal: Path, episode: Path) -> None:
    """Commit a full-panel decision without revealing any reference."""
    from siri.observations.panel import EpisodeManifest, SensorTrial

    d = SensorTrial(journal).commit(EpisodeManifest.model_validate_json(episode.read_bytes()))
    console.print_json(data=d.model_dump(mode="json", exclude={"episode"}))


@observe_app.command("panel-reveal")
def observe_panel_reveal(journal: Path, reference: Path) -> None:
    """Score an independent reference or an explicit correction."""
    from siri.observations.claims import ReferenceVersion
    from siri.observations.panel import SensorTrial

    r = SensorTrial(journal).reveal(ReferenceVersion.model_validate_json(reference.read_bytes()))
    console.print_json(data=r.model_dump(mode="json"))


@observe_app.command("panel-report")
def observe_panel_report(journal: Path) -> None:
    """Assess enrolled coverage, paired results and observation-only release status."""
    from siri.observations.panel import SensorTrial

    console.print_json(data=SensorTrial(journal).report().model_dump(mode="json"))


@observe_app.command("forward-replay")
def observe_forward_replay(
    csv_file: Path, windows: Path, manifest: Path, gap_seconds: float
) -> None:
    """Expand chronological training windows, purging overlaps and late labels."""
    from siri.eval.chronology import replay

    console.print_json(data=replay(csv_file, windows, manifest, timedelta(seconds=gap_seconds)))


@observe_app.command("episode-replay")
def observe_episode_replay(
    train: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
    test: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
    manifest: Annotated[Path, typer.Option(exists=True, dir_okay=False, readable=True)],
    out: Annotated[Path, typer.Option(help="Directory for episodes.csv and summary.json.")],
    quarantine: bool = False,
) -> None:
    """Fit a binary model and score independent numeric episodes from two CSV files."""
    from siri.eval.episode_csv import run_episode_csv

    try:
        result = run_episode_csv(train, test, out, manifest, quarantine=quarantine)
    except (OSError, ValueError) as e:
        raise typer.BadParameter(str(e)) from e
    console.print_json(data=result)


@observe_app.command("hydraulic-replay")
def observe_hydraulic_replay(
    archive: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
    out: Annotated[Path, typer.Option(help="Directory for cycles.csv and summary.json.")],
    shuffles: Annotated[int, typer.Option(min=1, max=1000)] = 100,
) -> None:
    """Score the original UCI 447 ZIP on three cooler blocks and shuffled raw cycles."""
    from siri.eval.hydraulic import run_hydraulic_replay

    try:
        result = run_hydraulic_replay(archive, out, shuffles)
    except (OSError, ValueError) as e:
        raise typer.BadParameter(str(e)) from e
    console.print_json(data={"status": result["status"], "pooled": result["pooled"]})


@observe_app.command("outcome-audit")
def observe_outcome_audit() -> None:
    """Check fixed outcome fixtures. Use hydraulic-replay for raw UCI measurements."""
    from siri.observations.system_model import (
        BoundMeasurementRecord,
        CoupledMeasurementInput,
        MeasurementBindingTarget,
        audit_coupled_sparse_measurements,
        check_measurement_binding,
        evaluate_mediator_residuals,
    )
    from siri.research.outcome_learning import (
        AblationModelMetrics,
        diagnose_ablation_and_propose_next_experiment,
    )

    tgt = MeasurementBindingTarget(
        instance_id="car1", quantity="temperature", site="oil_sump", unit="degC", method="probe"
    )
    rec = BoundMeasurementRecord(
        record_id="r1",
        instance_id="car1",
        quantity="temperature",
        site="oil_sump",
        unit="degC",
        method="probe",
        valid_from=1,
        time=5,
        valid_until=9,
        available=6,
        roots=["a"],
    )
    b_res = check_measurement_binding(record=rec, expected=tgt, cutoff=6, used_roots={"b"})
    car_thermal = evaluate_mediator_residuals(
        observed_value=225.0,
        expected_healthy_overall=300.0,
        expected_conditional_on_mediator=230.0,
        conditional_interval=(210.0, 250.0),
        mediator_value=120.0,
        supported_mediator_range=(70.0, 130.0),
        absolute_min_safe_value=200.0,
    )
    body = audit_coupled_sparse_measurements(
        [
            CoupledMeasurementInput(
                measurement_id="wt",
                quantity="weight",
                site="body",
                value=186.0,
                unit="count",
                observed_day=5.0,
            ),
            CoupledMeasurementInput(
                measurement_id="bf",
                quantity="body_fat",
                site="body",
                value=24.4,
                unit="1",
                observed_day=5.0,
                depends_on_measurement_ids=["wt"],
                hydration_sensitive=True,
            ),
            CoupledMeasurementInput(
                measurement_id="alb1",
                quantity="albumin",
                site="serum",
                value=4.1,
                unit="1",
                observed_day=0.0,
            ),
            CoupledMeasurementInput(
                measurement_id="alb2",
                quantity="albumin",
                site="serum",
                value=2.9,
                unit="1",
                observed_day=56.0,
            ),
        ]
    )
    prop = diagnose_ablation_and_propose_next_experiment(
        strata_metrics={
            "all": {
                "refreshed": AblationModelMetrics(
                    model_key="refreshed", brier=0.292191, false_alarm=0,
                    missed_weak=164, missed_severe=164, errors=328,
                ),
                "sensor_only_change": AblationModelMetrics(
                    model_key="sensor_only_change", brier=0.079760, false_alarm=0,
                    missed_weak=89, missed_severe=0, errors=89,
                ),
                "selected": AblationModelMetrics(
                    model_key="selected", brier=0.073832, false_alarm=0,
                    missed_weak=124, missed_severe=0, errors=124,
                ),
            },
            "stable": {
                "refreshed": AblationModelMetrics(
                    model_key="refreshed", brier=0.407141, false_alarm=0,
                    missed_weak=160, missed_severe=160, errors=320,
                ),
                "sensor_only_change": AblationModelMetrics(
                    model_key="sensor_only_change", brier=0.118228, false_alarm=0,
                    missed_weak=87, missed_severe=0, errors=87,
                ),
                "selected": AblationModelMetrics(
                    model_key="selected", brier=0.110065, false_alarm=0,
                    missed_weak=122, missed_severe=0, errors=122,
                ),
            },
            "possibly_transient": {
                "refreshed": AblationModelMetrics(
                    model_key="refreshed", brier=0.069133, false_alarm=0,
                    missed_weak=4, missed_severe=4, errors=8,
                ),
                "sensor_only_change": AblationModelMetrics(
                    model_key="sensor_only_change", brier=0.005112, false_alarm=0,
                    missed_weak=2, missed_severe=0, errors=2,
                ),
                "selected": AblationModelMetrics(
                    model_key="selected", brier=0.003523, false_alarm=0,
                    missed_weak=2, missed_severe=0, errors=2,
                ),
            },
        },
        corrected_decisions=204,
        introduced_errors=0,
        still_wrong=124,
    )
    console.print(
        f"[green]Outcome-Learning Audit PASS:[/green] binding={b_res.status} | "
        f"car_r_cond={car_thermal.r_conditional:+.1f} "
        f"(explained={car_thermal.explained_by_mediator_path}) | "
        f"double_count_blocked={body.double_count_prevented}, "
        f"onset_unknown={body.onset_unknown_quantities} | "
        f"worsened={prop.worsened_categories} "
        f"(+{prop.delta_error_counts['missed_weak']} weak) -> "
        f"next='{prop.next_comparison}'"
    )


@observe_app.command("temporal-verify")
def observe_temporal_verify() -> None:
    """Verify worked pump Markov/MC fixture, timescale inference, detail identity, and cause."""
    import math

    from siri.observations.features import (
        adjudicate_causal_hypotheses,
        decompose_fast_slow_detail,
    )
    from siri.observations.forecast import (
        exact_cumulative_delivery_forecast,
        merge_simulation_ranges,
        simulate_markov_delivery_range,
    )
    from siri.observations.state import MarkovTransitionModel, filter_rolling_window
    from siri.observations.timescales import describe

    mdl = MarkovTransitionModel(
        state_names=["idle", "flowing"],
        prior=[0.5, 0.5],
        transition_matrix=[[0.70, 0.30], [0.20, 0.80]],
    )
    snap = filter_rolling_window(
        model=mdl,
        window_likelihoods=[[0.20, 0.80]],
        snapshot_id="pump-0",
    )
    ex = exact_cumulative_delivery_forecast(
        snapshot=snap,
        model=mdl,
        steps=3,
        step_delivery_by_state=[0.0, 0.5],
        threshold_value=1.0,
    )
    mc1 = simulate_markov_delivery_range(
        forecast_digest="pump-fixture",
        snapshot=snap,
        model=mdl,
        steps=3,
        step_delivery_by_state=[0.0, 0.5],
        threshold_value=1.0,
        start_path=0,
        stop_path=10_000,
        master_seed=42,
        worker_id="w1",
    )
    mc2 = simulate_markov_delivery_range(
        forecast_digest="pump-fixture",
        snapshot=snap,
        model=mdl,
        steps=3,
        step_delivery_by_state=[0.0, 0.5],
        threshold_value=1.0,
        start_path=10_000,
        stop_path=20_000,
        master_seed=42,
        worker_id="w2",
    )
    merged = merge_simulation_ranges(
        forecast_digest="pump-fixture",
        requested_paths=20_000,
        contributions=[mc1, mc2],
    )
    fs = 400
    damped = [
        math.exp(-i / (fs * 4.0)) * math.sin(2 * math.pi * i * 50.0 / fs)
        for i in range(fs * 15)
    ]
    ts = describe(damped, sample_rate_hz=fs)
    det = decompose_fast_slow_detail(
        [math.sin(2 * math.pi * 10 * i / 100) for i in range(200)],
        window_samples=10,
    )
    cause = adjudicate_causal_hypotheses(
        mechanism_predictions={"local": 100.09, "external": 130.14},
        observed_reference=129.98,
    )
    console.print(
        f"[green]Temporal Verification PASS:[/green] "
        f"pump_now={snap.belief[1]:.3f}, end={ex.terminal_state_belief[1]:.3f}, "
        f"mean_L={ex.expected_total:.4f}, exact={ex.p_event:.3f}, "
        f"mc={merged.p_event:.4f} (n={merged.completed_unique_paths}) | "
        f"timescale f={ts.frequency_hz}Hz tau={ts.decay_time_s}s "
        f"(8cyc={ts.cycle_window_s}s, 3tau={ts.memory_window_s}s) | "
        f"detail_err={det.max_reconstruction_error:.2e} | cause={cause.selected_mechanism}"
    )


@observe_app.command("commit-pump-prediction")
def observe_commit_pump_prediction(
    trial_id: Annotated[str, typer.Option(help="Unique physical bench trial ID.")],
    meets_threshold: Annotated[
        bool,
        typer.Option(
            "--meets-threshold/--below-threshold",
            help="Pre-committed binary prediction: will pump deliver >= threshold L in 30s?",
        ),
    ],
    confidence: Annotated[float, typer.Option(help="Pre-committed probability (0.0-1.0).")],
    sensor_db: Annotated[float, typer.Option(help="Phone microphone acoustic reading (dB SPL).")],
    sensor_kpa: Annotated[float, typer.Option(help="Outlet pressure gauge reading (kPa).")],
    site_id: Annotated[str, typer.Option(help="Physical bench site identifier.")] = "bench-pad-1",
    model_id: Annotated[str, typer.Option(help="Predictor model or operator ID.")] = "operator",
    sensor_contributor: Annotated[
        str, typer.Option(help="Owner/contributor who recorded pre-reveal sensors.")
    ] = "owner-a-sensors",
    threshold_litres: Annotated[float, typer.Option(help="Delivery threshold in litres.")] = 1.0,
    reasoning: str = "",
    field: bool = False,
    sampled_at: str | None = None,
    available_at: str | None = None,
    mic_id: str = "phone-mic",
    gauge_id: str = "outlet-pressure-gauge",
    mic_certificate: str | None = None,
    gauge_certificate: str | None = None,
) -> None:
    """Step 1 of a real physical bench trial: pre-commit prediction BEFORE measuring volume."""
    settings = get_settings()
    t0 = datetime.now(tz=UTC)
    if field and not (
        sampled_at
        and available_at
        and mic_certificate
        and gauge_certificate
        and sensor_contributor != "owner-a-sensors"
        and gauge_id != mic_id
    ):
        raise typer.BadParameter(
            "Field mode needs sample and availability times, contributor and calibration records."
        )
    sample = datetime.fromisoformat(sampled_at) if sampled_at else t0
    available = datetime.fromisoformat(available_at) if available_at else t0
    if not sample.tzinfo or not available.tzinfo or not sample <= available <= t0:
        raise typer.BadParameter("Use timezone-aware sample <= available <= now.")
    if not field:
        console.print("Rehearsal only. Field instrumentation unverified.")
    observations = [
        PhysicalObservation(
            observation_id=f"{trial_id}-audio",
            subject=site_id,
            quantity="acoustic_pressure",
            value=sensor_db,
            unit="dB_SPL",
            instrument_id=mic_id,
            field_capture=field,
            calibration_certificate=mic_certificate,
            instrument_method="MEMS_microphone",
            reading_kind="direct",
            coordinate_frame="pump_pad_local",
            sensor_position=(0.2, 0.0, 0.5),
            observed_target="pump_motor_housing",
            sample_start=sample,
            sample_end=sample,
            available_at=available,
            calibration_status="calibrated" if mic_certificate else "unknown",
            origin_source_id=f"{sensor_contributor}-mic",
            contributor_id=sensor_contributor,
        ),
        PhysicalObservation(
            observation_id=f"{trial_id}-pressure",
            subject=site_id,
            quantity="fluid_pressure",
            value=sensor_kpa,
            unit="kPa",
            instrument_id=gauge_id,
            field_capture=field,
            calibration_certificate=gauge_certificate,
            instrument_method="piezoresistive_gauge",
            reading_kind="direct",
            coordinate_frame="pump_pad_local",
            sensor_position=(0.0, 0.5, 0.2),
            observed_target="outlet_pipe",
            sample_start=sample,
            sample_end=sample,
            available_at=available,
            calibration_status="calibrated" if gauge_certificate else "unknown",
            origin_source_id=f"{sensor_contributor}-gauge",
            contributor_id=sensor_contributor,
        ),
    ]
    pred = PreCommittedPrediction(
        model_id=model_id,
        meets_threshold=meets_threshold,
        confidence=confidence,
        cited_observation_ids=[o.observation_id for o in observations],
        committed_at=t0,
        reasoning=reasoning,
    )
    ctrl = PhysicalTrialController(settings.resolved_database_url())
    rec = ctrl.commit_prediction(
        trial_id=trial_id,
        site_id=site_id,
        question=f"Did pump at {site_id} deliver >= {threshold_litres} L in 30 s?",
        threshold_value=threshold_litres,
        threshold_unit="L",
        observations=observations,
        prediction=pred,
    )
    console.print(
        f"[green]Pre-committed physical trial '{rec.trial_id}'[/green]: "
        f"state={rec.state}, meets_threshold={rec.predicted_meets_threshold}, "
        f"confidence={rec.predicted_confidence:.2f}, committed_at={rec.committed_at}"
    )


@observe_app.command("reveal-pump-outcome")
def observe_reveal_pump_outcome(
    trial_id: Annotated[str, typer.Option(help="Previously pre-committed trial ID.")],
    measured_litres: Annotated[float, typer.Option(help="Graduated container reading (L).")],
    uncertainty_litres: Annotated[
        float | None, typer.Option(help="Measured uncertainty (+/- L).")
    ] = None,
    measurer_id: Annotated[
        str,
        typer.Option(help="Independent measurer ID (must differ from sensor contributor)."),
    ] = "owner-b-bench",
    collection_started_at: str | None = None,
    measured_at: str | None = None,
    reference_id: str = "graduated-container-2L",
    reference_certificate: str | None = None,
) -> None:
    """Step 2 of a real physical bench trial: reveal graduated container volume & score Brier."""
    settings = get_settings()
    ctrl = PhysicalTrialController(settings.resolved_database_url())
    if reference_certificate and uncertainty_litres is None:
        raise typer.BadParameter("Field reference requires measured uncertainty.")
    if reference_certificate and measurer_id == "owner-b-bench":
        raise typer.BadParameter("Supply the independent measurer ID.")
    outcome = PhysicalOutcomeReading(
        measured_value=measured_litres,
        uncertainty=uncertainty_litres if uncertainty_litres is not None else 0.02,
        unit="L",
        instrument_id=reference_id,
        calibration_certificate=reference_certificate,
        collection_started_at=datetime.fromisoformat(collection_started_at)
        if collection_started_at
        else None,
        measured_at=datetime.fromisoformat(measured_at) if measured_at else None,
        contributor_id=measurer_id,
        revealed_at=datetime.now(tz=UTC),
    )
    ev = ctrl.reveal_outcome(trial_id=trial_id, outcome=outcome)
    console.print(
        f"[cyan]Physical Bench Trial '{ev.trial_id}'[/cyan]: "
        f"state={ev.state}, outcome={ev.outcome_status}, correct={ev.is_correct}, "
        f"brier={ev.brier_score}, independent_roots={ev.audit.independent_root_sources}, "
        f"fabrications={len(ev.fabricated_citations)}"
    )


@observe_app.command("simulate-pump")
def observe_simulate_pump(
    measured_litres: Annotated[float, typer.Option(help="Graduated container reading (L).")] = 1.15,
    uncertainty_litres: Annotated[float, typer.Option(help="Measurement uncertainty (L).")] = 0.03,
) -> None:
    """Run the 1 L / 30 s irrigation pump physical observation & pre-commitment trial."""
    settings = get_settings()
    t0 = datetime.now(tz=UTC)
    observations = [
        PhysicalObservation(
            observation_id="obs-audio-1",
            subject="irrigation_pump_outlet_a",
            quantity="acoustic_pressure",
            value=68.4,
            unit="dB_SPL",
            instrument_id="phone-mic-1",
            instrument_method="MEMS_microphone",
            reading_kind="direct",
            coordinate_frame="pump_pad_local",
            sensor_position=(0.2, 0.0, 0.5),
            observed_target="pump_motor_housing",
            sample_start=t0,
            sample_end=t0 + timedelta(seconds=30),
            available_at=t0 + timedelta(seconds=30.5),
            sampling_rate_hz=16000.0,
            frequency_hz=58.0,
            duration_s=30.0,
            calibration_status="unknown",
            origin_source_id="phone-owner-a",
            contributor_id="member-a",
        ),
        PhysicalObservation(
            observation_id="obs-pressure-1",
            subject="irrigation_pump_outlet_a",
            quantity="fluid_pressure",
            value=145.0,
            unit="kPa",
            instrument_id="outlet-gauge-1",
            instrument_method="piezoresistive_transducer",
            reading_kind="direct",
            coordinate_frame="pump_pad_local",
            sensor_position=(1.5, 0.0, 0.1),
            observed_target="outlet_pipe_a",
            sample_start=t0,
            sample_end=t0 + timedelta(seconds=30),
            available_at=t0 + timedelta(seconds=30.2),
            sampling_rate_hz=20.0,
            baseline_delta=44.0,
            duration_s=30.0,
            calibration_status="calibrated",
            origin_source_id="gauge-node-b",
            contributor_id="member-a",
        ),
    ]
    trial_id = f"pump-{int(t0.timestamp())}"
    controller = PhysicalTrialController(settings.resolved_database_url())
    controller.commit_prediction(
        trial_id=trial_id,
        site_id="site-garden-1",
        question="Did irrigation pump deliver >= 1.0 L at outlet A within 30 s?",
        threshold_value=1.0,
        threshold_unit="L",
        observations=observations,
        prediction=PreCommittedPrediction(
            model_id="gemma4-e2b-truth-proto",
            meets_threshold=True,
            confidence=0.88,
            cited_observation_ids=["obs-audio-1", "obs-pressure-1"],
            reasoning="Sustained motor acoustic tone plus 44 kPa outlet pressure rise over 30 s.",
            committed_at=t0 + timedelta(seconds=31),
        ),
    )
    outcome = PhysicalOutcomeReading(
        measured_value=measured_litres,
        uncertainty=uncertainty_litres,
        unit="L",
        instrument_id="graduated-cylinder-2L",
        contributor_id="member-b-independent",
        revealed_at=t0 + timedelta(seconds=34),
    )
    evaluation = controller.reveal_outcome(trial_id=trial_id, outcome=outcome)
    delivery = DeliveryVerificationMachine().evaluate(
        observations=observations,
        now=t0 + timedelta(seconds=34),
        outcome=outcome,
        threshold=1.0,
    )
    console.print(f"[bold]Trial ID:[/bold] {evaluation.trial_id}")
    console.print(
        f"[bold]Outcome:[/bold] {evaluation.outcome_status} "
        f"(state={evaluation.state}, brier={evaluation.brier_score})"
    )
    console.print(
        f"[bold]Robot Delivery Machine:[/bold] state={delivery.state}, "
        f"verified={delivery.verified}, channels={delivery.independent_fresh_channels}"
    )


@dev_app.command("run-inventory-exercise")
def dev_run_inventory_exercise() -> None:
    """Execute the 8-role state-machine agent lifecycle on the personal inventory exercise."""
    settings = get_settings()
    ctrl = DevLifecycleController(settings.resolved_database_url())
    fid = f"inventory-{int(datetime.now(tz=UTC).timestamp())}"

    ctrl.start_feature(
        feature_id=fid,
        project_name="personal-inventory",
        requirement_summary="Idempotent stock issuance with non-negative balance invariant.",
        assignment=AgentAssignment(
            assignment_id="a-1",
            agent_id="interviewer-1",
            role="Interviewer",
            requirement_ids=["REQ-INV-1"],
            current_state="Interviewing",
            spec_version="1.0",
        ),
        result=AgentResult(
            assignment_id="a-1",
            agent_id="interviewer-1",
            role="Interviewer",
            deliverables={"requirements": ["non_negative_stock", "idempotent_request_id"]},
            tokens_consumed=180,
            energy_wh=0.02,
        ),
    )
    ctrl.model_states(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a-2",
            agent_id="modeler-1",
            role="StateModeler",
            requirement_ids=["REQ-INV-1"],
            current_state="SpecApproved",
            spec_version="1.0",
        ),
        result=AgentResult(
            assignment_id="a-2",
            agent_id="modeler-1",
            role="StateModeler",
            deliverables={"transitions": [s.model_dump() for s in INVENTORY_STATE_MACHINE_SPEC]},
            tokens_consumed=260,
            energy_wh=0.03,
        ),
    )
    ctrl.freeze_independent_tests(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a-3",
            agent_id="test-designer-indep",
            role="TestDesigner",
            requirement_ids=["REQ-INV-1"],
            current_state="Modeled",
            spec_version="1.0",
        ),
        result=AgentResult(
            assignment_id="a-3",
            agent_id="test-designer-indep",
            role="TestDesigner",
            deliverables={"frozen_suite": "verify_inventory_implementation"},
            tokens_consumed=220,
            energy_wh=0.025,
        ),
    )
    ctrl.submit_implementation(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a-4",
            agent_id="implementer-gemma4",
            role="Implementer",
            requirement_ids=["REQ-INV-1"],
            current_state="TestsFrozen",
            spec_version="1.0",
        ),
        result=AgentResult(
            assignment_id="a-4",
            agent_id="implementer-gemma4",
            role="Implementer",
            deliverables={"handler": "InventoryStateMachine"},
            tokens_consumed=410,
            energy_wh=0.05,
        ),
    )
    trace = verify_inventory_implementation()
    ctrl.verify_build(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a-5",
            agent_id="verifier-indep",
            role="Verifier",
            requirement_ids=["REQ-INV-1"],
            current_state="Implemented",
            spec_version="1.0",
        ),
        result=AgentResult(
            assignment_id="a-5",
            agent_id="verifier-indep",
            role="Verifier",
            deliverables=trace.model_dump(),
            tokens_consumed=140,
            energy_wh=0.015,
        ),
        passed=trace.passed,
    )
    ctrl.human_accept(
        feature_id=fid,
        assignment=AgentAssignment(
            assignment_id="a-6",
            agent_id="human-reviewer",
            role="Reviewer",
            requirement_ids=["REQ-INV-1"],
            current_state="Verified",
            spec_version="1.0",
        ),
        result=AgentResult(
            assignment_id="a-6",
            agent_id="human-reviewer",
            role="Reviewer",
            deliverables={"decision": "accepted"},
        ),
    )
    metrics = ctrl.compute_metrics()
    console.print(f"[green]Inventory exercise accepted:[/green] feature_id={fid}")
    console.print(
        f"Verification trace: passed={trace.passed}, checks={trace.checks_run}, "
        f"final_balance={trace.final_balance}, movements={trace.movement_count}"
    )
    console.print(f"Agent metrics: {metrics.model_dump_json()}")


@economics_app.command("compare-demo")
def economics_compare_demo(
    target_volume: Annotated[int, typer.Option(help="Target community order volume.")] = 100,
    alt_price: Annotated[
        float, typer.Option(help="Competing delivered price per unit ($).")
    ] = 50.0,
) -> None:
    """Compare cooperative production vs competing offer with full opportunity & break-even math."""
    candidate = ProductionOptionSpec(
        option_id="coop-3shop-jig",
        route_type="cooperative",
        unit_of_useful_work="equipped_bench_site_20_tests",
        quote_date="2026-12-08",
        effectiveness_rate=0.97,
        days_to_first_accepted_lot=42.0,
        repeat_units_per_week=11.4,
        upfront_cash_usd=552.0,
        contributed_hours=62.0,
        opportunity_labor_rate_usd=24.0,
        delivered_price_usd=30.0,
        process_cost=ProcessCostSpec(
            materials_per_start_usd=13.0,
            labor_hours_per_start=0.5,
            labor_rate_usd_per_hour=24.0,
            process_energy_and_supplies_usd=0.65,
            yield_rate=0.95,
            local_fulfillment_usd=1.0,
        ),
    )
    alternative = ProductionOptionSpec(
        option_id="competing-offer",
        route_type="commercial",
        unit_of_useful_work="equipped_bench_site_20_tests",
        quote_date="2026-12-08",
        effectiveness_rate=0.95,
        days_to_first_accepted_lot=7.0,
        repeat_units_per_week=25.0,
        upfront_cash_usd=48.0,
        contributed_hours=8.0,
        opportunity_labor_rate_usd=24.0,
        delivered_price_usd=alt_price,
    )
    report = evaluate_production_options(
        candidate=candidate,
        alternative=alternative,
        target_volume=target_volume,
        outcomes_per_unit=20.0,
        value_per_correct_outcome_usd=5.0,
        delay_cost_per_day_usd=10.0,
    )
    console.print(report.model_dump_json(indent=2))


@economics_app.command("plan-demo")
def economics_plan_demo() -> None:
    """Run the regional planner acceptance test: reproducibility, substitution & handoff."""
    settings = get_settings()
    db_url = settings.resolved_database_url()
    snapshot = AuthorizedNetworkSnapshot(
        snapshot_id="regional-demo-v1",
        demands=[
            DemandCommitment(demand_id="d-west", community_id="west", quantity=100, unit="units"),
            DemandCommitment(demand_id="d-east", community_id="east", quantity=100, unit="units"),
        ],
        machines=[
            MachineOffer(
                machine_id="cnc-west-1",
                site_id="shop-west",
                community_id="west",
                owner_id="owner-west",
                capability="cnc_mill",
                pledged_hours=12.0,
                hourly_cost_usd=20.0,
                cash_limit_usd=1000.0,
            ),
            MachineOffer(
                machine_id="cnc-east-1",
                site_id="shop-east",
                community_id="east",
                owner_id="owner-east",
                capability="cnc_mill",
                pledged_hours=10.0,
                hourly_cost_usd=24.0,
                cash_limit_usd=1000.0,
            ),
            MachineOffer(
                machine_id="tester-central-1",
                site_id="lab-central",
                community_id="central",
                owner_id="owner-central",
                capability="pressure_test",
                pledged_hours=8.0,
                hourly_cost_usd=15.0,
                cash_limit_usd=500.0,
                external_dependency="grid_power",
            ),
        ],
        tasks=[
            TaskRequirement(
                task_id="t-mill-1",
                demand_id="d-west",
                capability="cnc_mill",
                required_hours=6.0,
                material_cash_usd=100.0,
            ),
            TaskRequirement(
                task_id="t-test-1",
                demand_id="d-west",
                capability="pressure_test",
                required_hours=4.0,
                material_cash_usd=40.0,
            ),
        ],
    )
    p1 = RegionalProductionPlanner(db_url, coordinator_id="planner-alpha")
    p2 = RegionalProductionPlanner(db_url, coordinator_id="planner-beta")
    plan1 = p1.create_plan(plan_id="regional-demo", snapshot=snapshot)
    plan2 = p2.create_plan(plan_id="regional-demo-verify", snapshot=snapshot)
    identical = (
        plan1.total_cost_usd == plan2.total_cost_usd
        and [a.machine_id for a in plan1.assignments] == [a.machine_id for a in plan2.assignments]
    )
    after_removal = p1.remove_machine_and_replan(
        plan_id="regional-demo", removed_machine_id="cnc-west-1"
    )
    resumed = p2.resume_plan("regional-demo")
    stress = RegionalProductionPlanner.stress_test_resilience(snapshot)
    console.print(f"[green]Independent planners identical:[/green] {identical}")
    console.print(
        f"[bold]After cnc-west-1 removed:[/bold] status={after_removal.status}, "
        f"reassigned_to={[a.machine_id for a in after_removal.assignments]}"
    )
    console.print(
        f"[bold]Resumed by {resumed.coordinator_id}:[/bold] cost=${resumed.total_cost_usd}"
    )
    console.print(
        f"[bold]Resilience (lost {stress.removed_owner_id}):[/bold] "
        f"served={stress.served_fraction:.0%}, deps={stress.outside_dependencies_identified}"
    )


@economics_app.command("evsi-demo")
def economics_evsi_demo(
    test_cost: Annotated[float, typer.Option(help="Pilot test cost including delay ($).")] = 2000.0,
    test_accuracy: Annotated[float, typer.Option(help="Diagnostic accuracy per state.")] = 0.80,
) -> None:
    """Compute Bayesian EVSI (marginal price for information) & correlated Monte Carlo risk."""
    evsi = compute_binary_evsi(
        prob_favorable_state=0.50,
        favorable_build_gain_usd=19200.0,
        unfavorable_build_loss_usd=19200.0,
        test_accuracy_favorable=test_accuracy,
        test_accuracy_unfavorable=test_accuracy,
        test_cost_and_delay_usd=test_cost,
    )
    mc = run_monte_carlo_decision(
        CorrelatedMonteCarloSpec(
            volume_units=480000.0,
            build_fixed_cost_usd=72000.0,
            build_unit_cost_mean_usd=0.29,
            build_unit_cost_sd_usd=0.03,
            commercial_unit_price_mean_usd=0.50,
            commercial_unit_price_sd_usd=0.04,
            storm_shock_probability=0.20,
            storm_build_cost_penalty_usd=5000.0,
            storm_delay_days_mean=10.0,
            baseline_readiness_days=98.0,
            deadline_days=112.0,
            observed_max_unit_cost_usd=0.36,
            draws=1000,
            seed=42,
        )
    )
    console.print("[bold]EVSI (Marginal Price for Information):[/bold]")
    console.print(evsi.model_dump_json(indent=2))
    console.print("[bold]Correlated Monte Carlo Decision Forecast:[/bold]")
    console.print(mc.model_dump_json(indent=2))


@pool_app.command("check-spec")
def pool_check_spec() -> None:
    """Publish bounded formal correctness check separately from right-censored wait forecast."""
    formal = check_pool_unit_exclusivity_spec()
    forecast = forecast_queue_wait(
        observations=[
            WaitObservation(job_id="j1", wait_days=1.5, status="acquired"),
            WaitObservation(job_id="j2", wait_days=3.0, status="acquired"),
            WaitObservation(job_id="j3", wait_days=4.5, status="right_censored"),
            WaitObservation(job_id="j4", wait_days=2.0, status="withdrawn"),
            WaitObservation(job_id="j5", wait_days=4.0, status="acquired"),
        ],
        horizon_days=5.0,
        markov_daily_offer_prob=0.20,
    )
    console.print("[bold]1. Formal Correctness (Bounded Model Check):[/bold]")
    console.print(formal.model_dump_json(indent=2))
    console.print("[bold]2. Stochastic Performance Forecast (Markov + Kaplan-Meier):[/bold]")
    console.print(forecast.model_dump_json(indent=2))


@improve_app.command("search-policy")
def improve_search_policy() -> None:
    """Compare candidate dispatch policies on hidden workloads under anti-starvation guards."""
    sites = [
        DispatchSite(site_id="shared-yard", available_hours=16.0, operating_cost_per_hour_usd=20.0),
    ]
    loads = [
        DispatchLoad(
            load_id="L-large-1",
            community_id="big-town",
            community_size_tier="large",
            age_hours=10.0,
            deadline_hours=24.0,
            processing_hours=6.0,
            haul_cost_by_site_usd={"shared-yard": 40.0},
            energy_kwh_by_site={"shared-yard": 15.0},
        ),
        DispatchLoad(
            load_id="L-large-2",
            community_id="big-town",
            community_size_tier="large",
            age_hours=9.0,
            deadline_hours=24.0,
            processing_hours=6.0,
            haul_cost_by_site_usd={"shared-yard": 45.0},
            energy_kwh_by_site={"shared-yard": 15.0},
        ),
        DispatchLoad(
            load_id="L-small-urgent",
            community_id="small-village",
            community_size_tier="small",
            age_hours=6.0,
            deadline_hours=8.0,
            processing_hours=4.0,
            haul_cost_by_site_usd={"shared-yard": 30.0},
            energy_kwh_by_site={"shared-yard": 10.0},
        ),
    ]
    summary = run_policy_search(
        baseline_name="fifo_lowest_cost",
        baseline_fn=fifo_lowest_cost_policy,
        candidates=[
            ("deadline_and_small_community_aware", deadline_and_small_community_aware_policy)
        ],
        hidden_loads=loads,
        hidden_sites=sites,
        max_small_community_wait_limit_hours=12.0,
    )
    console.print(summary.model_dump_json(indent=2))


@exchange_app.command("demo")
def exchange_demo() -> None:
    """Run an isolated trade rehearsal with anti-usury checks and reproduction."""
    from siri.crypto_gate.rehearsal import Rehearsal

    sim = Rehearsal()
    sim.enroll("shop-west", "farm-east", "moisture-meter-1")
    for member in ("shop-west", "farm-east"):
        sim.prior(member, "trade/grain_drying")
    engine = TransactionEngine(sim.url)
    tx_id = f"tx-demo-{int(datetime.now(tz=UTC).timestamp())}"

    engine.propose_transaction(
        tx_id=tx_id,
        provider_id="shop-west",
        recipient_id="farm-east",
        activity_context="grain_drying",
        committed_quantity=100.0,
        unit="bushels",
        valuation=TransactionValuation(
            claimed_value_units=29.0,
            recipient_marginal_benefit_units=50.0,
            provider_opportunity_cost_units=25.0,
            local_alternative_cost_units=50.0,
            notes="29 credits vs 50 commercial drying quote.",
        ),
    )
    sim.run(engine.authorize, tx_id=tx_id, party_id="shop-west")
    sim.run(engine.authorize, tx_id=tx_id, party_id="farm-east")
    sim.run(
        engine.reserve_capacity,
        tx_id=tx_id,
        reservation=CapacityReservation(
            reservation_id=f"res-{tx_id}",
            resource_id="dryer-bay-1",
            reserved_units=4.0,
            resource_unit="hours",
            owner_authorized_by="shop-west",
        ),
    )

    usury_blocked = False
    try:
        sim.run(
            engine.add_supplemental_claim,
            tx_id=tx_id,
            actor_id="shop-west",
            claim=SupplementalClaim(
                claim_id="bad-usury",
                evidence_id=f"ev-bad-{tx_id}",
                contribution_kind="time_only_interest",
                additional_value_units=5.0,
                opportunity_cost_basis_units=0.0,
                description="Elapsed time fee.",
            ),
        )
    except UsuryGuardViolation:
        usury_blocked = True

    sim.run(
        engine.add_supplemental_claim,
        tx_id=tx_id,
        actor_id="shop-west",
        claim=SupplementalClaim(
            claim_id="valid-storage",
            evidence_id=f"ev-store-{tx_id}",
            contribution_kind="storage_provided",
            additional_value_units=3.0,
            opportunity_cost_basis_units=2.5,
            description="Metered aerated silo storage for 14 days.",
        ),
    )
    sim.run(
        engine.record_work_evidence,
        tx_id=tx_id,
        evidence=WorkEvidence(
            evidence_id=f"ev-work-{tx_id}",
            tx_id=tx_id,
            performed_quantity=100.0,
            method_description="Dried 100 bushels to 14% moisture.",
            observer_id="moisture-meter-1",
        ),
    )
    settled = sim.run(
        engine.record_receipt_and_settle,
        tx_id=tx_id,
        receipt=ReceiptConfirmation(
            receipt_id=f"rcpt-{tx_id}",
            confirmed_by="farm-east",
            received_quantity=100.0,
            accepted=True,
        ),
        idempotency_key=f"idem-{tx_id}",
    )
    repro = engine.reproduce_settlement(tx_id=tx_id, verifier_id="independent-auditor-1")
    formal = check_transaction_state_machine_spec()
    record = engine.get_member_commitment_record(
        member_id="shop-west", activity_context="grain_drying"
    )
    console.print(
        f"[green]Transaction {settled.tx_id}:[/green] state={settled.state}, "
        f"settled={settled.settled_value_units} credits (usury_blocked={usury_blocked})"
    )
    console.print(f"[bold]Independent reproduction:[/bold] matches={repro.matches}")
    console.print(
        f"[bold]Formal FSM check:[/bold] invariants={formal.all_invariants_hold}, "
        f"states={formal.states_explored}"
    )
    console.print(f"[bold]Commitment record:[/bold] {record.model_dump_json()}")


@exchange_app.command("search-matcher")
def exchange_search_matcher() -> None:
    """Compare AI-proposed community trade-clearing matchers under anti-double-booking guards."""
    offers = [
        ProductionOffer(
            offer_id="off-reliable",
            provider_id="mill-west",
            community_id="west",
            good_or_service="milled_lumber",
            available_quantity=100.0,
            opportunity_cost_per_unit=20.0,
            provider_reliability=0.98,
        ),
        ProductionOffer(
            offer_id="off-risky",
            provider_id="mill-south",
            community_id="south",
            good_or_service="milled_lumber",
            available_quantity=100.0,
            opportunity_cost_per_unit=19.0,
            provider_reliability=0.60,
        ),
    ]
    requests = [
        ProductionRequest(
            request_id="req-1-large",
            recipient_id="builder-north",
            community_id="north",
            community_size_tier="large",
            good_or_service="milled_lumber",
            requested_quantity=100.0,
            marginal_benefit_per_unit=35.0,
            haul_cost_per_unit_by_community={"west": 4.0, "south": 4.0},
        ),
        ProductionRequest(
            request_id="req-2-small",
            recipient_id="coop-village",
            community_id="village",
            community_size_tier="small",
            good_or_service="milled_lumber",
            requested_quantity=80.0,
            marginal_benefit_per_unit=48.0,
            haul_cost_per_unit_by_community={"west": 3.0, "south": 5.0},
        ),
    ]
    report = run_matcher_search(offers=offers, requests=requests)
    console.print(report.model_dump_json(indent=2))


@exchange_app.command("settlement-demo")
def exchange_settlement_demo() -> None:
    """Run the 800 kg grain-cleaning + Shapley 3-account non-usury settlement demo."""
    from siri.crypto_gate.rehearsal import Rehearsal

    sim = Rehearsal()
    sim.enroll("originator-a", "debtor-b", "verifier-indep")
    for member in ("originator-a", "debtor-b"):
        sim.prior(member, "reciprocal/accepted_kg")
    machine = ReciprocalSettlementMachine(sim.url)
    ts_tag = int(datetime.now(tz=UTC).timestamp())

    orig_asset = f"dryer-attachment-{ts_tag}"
    sorter_asset = f"debtor-sorter-{ts_tag}"
    machine.register_capacity_slot(
        asset_id=orig_asset,
        owner_id="originator-a",
        asset_kind="dryer_attachment",
        unit="unit",
        total_available=1,
    )
    machine.register_capacity_slot(
        asset_id=sorter_asset,
        owner_id="debtor-b",
        asset_kind="grain_sorter",
        unit="machine_hours",
        total_available=5,
        normal_output_rate_per_hour=200,
        conservative_output_rate_per_hour=160,
        authorized_operators=["debtor-b", "facility-op-1"],
    )

    fractional_blocked = False
    try:
        sim.run(
            machine.create_obligation,
            obligation_id=f"bad-frac-{ts_tag}",
            debtor_id="debtor-b",
            creditor_id="originator-a",
            originator_asset_id=orig_asset,
            advance_asset_quantity=1,
            verified_principal=800,
            unit_label="accepted_kg",
            truth_evidence_ref="receipt-001",
            fallback_asset_id=sorter_asset,
            backing_ratio=0.5,
        )
    except FractionalLendingViolation:
        fractional_blocked = True

    usury_blocked = False
    try:
        sim.run(
            machine.create_obligation,
            obligation_id=f"bad-usury-{ts_tag}",
            debtor_id="debtor-b",
            creditor_id="originator-a",
            originator_asset_id=orig_asset,
            advance_asset_quantity=1,
            verified_principal=800,
            unit_label="accepted_kg",
            truth_evidence_ref="receipt-001",
            fallback_asset_id=sorter_asset,
            fixed_advance_markup=10,
        )
    except UsuryGuardViolation:
        usury_blocked = True

    legal_blocked = False
    try:
        sim.run(
            machine.create_obligation,
            obligation_id=f"bad-legal-{ts_tag}",
            debtor_id="debtor-b",
            creditor_id="originator-a",
            originator_asset_id=orig_asset,
            advance_asset_quantity=1,
            verified_principal=800,
            unit_label="accepted_kg",
            truth_evidence_ref="receipt-001",
            fallback_asset_id=sorter_asset,
            legal_enforcement_involved=True,
        )
    except NonLegalGovernanceViolation:
        legal_blocked = True

    ob_id = f"ob-sorter-{ts_tag}"
    sim.run(
        machine.create_obligation,
        obligation_id=ob_id,
        debtor_id="debtor-b",
        creditor_id="originator-a",
        originator_asset_id=orig_asset,
        advance_asset_quantity=1,
        verified_principal=800,
        unit_label="accepted_kg",
        truth_evidence_ref="verified-agreement-800kg",
        fallback_asset_id=sorter_asset,
        contribution_service_spec="Dryer commissioning -> 1 equivalent maintenance visit",
        contribution_comp_amount=1,
    )
    sim.run(
        machine.record_primary_delivery,
        obligation_id=ob_id,
        settlement_id=f"p1-{ob_id}",
        undisputed_qty=500,
        verifier_id="verifier-indep",
    )
    booking = machine.compute_substitute_booking(ob_id)
    sim.run(
        machine.trigger_fallback,
        obligation_id=ob_id,
        trigger_kind="debtor_reported_inability",
        verifier_id="verifier-indep",
    )
    sim.run(
        machine.record_substitute_output,
        obligation_id=ob_id,
        settlement_id=f"s1-{ob_id}",
        asset_id=sorter_asset,
        operator_id="facility-op-1",
        accepted_output_qty=240,
        verifier_id="verifier-indep",
    )
    final_rec = sim.run(
        machine.record_substitute_output,
        obligation_id=ob_id,
        settlement_id=f"s2-{ob_id}",
        asset_id=sorter_asset,
        operator_id="facility-op-1",
        accepted_output_qty=60,
        verifier_id="verifier-indep",
    )
    shares = sim.run(
        machine.record_production_surplus_shapley,
        obligation_id=ob_id,
        originator_only_surplus=40,
        debtor_only_surplus=20,
        combined_surplus=100,
    )
    replay = machine.replay(ob_id)
    formal = check_reciprocal_settlement_fsm_spec()
    console.print(
        f"[green]Guards verified:[/green] fractional_blocked={fractional_blocked}, "
        f"usury_blocked={usury_blocked}, legal_blocked={legal_blocked}"
    )
    console.print(
        f"[bold]Booking after 500/800 kg:[/bold] scheduled={booking.scheduled_minutes_exact} min, "
        f"buffer={booking.buffer_minutes_exact} min"
    )
    console.print(
        f"[bold]Obligation {ob_id}:[/bold] state={final_rec.state}, "
        f"access_revoked={final_rec.access_revoked}, "
        f"shapley_shares=({shares[0]}, {shares[1]}), "
        f"replay_consistent={replay.consistent}, formal_ok={formal.all_invariants_hold}"
    )


@exchange_app.command("direct-demo")
def exchange_direct_demo() -> None:
    """Demonstrate blockchain-free direct signed commitments, 3-way offset & offline P2P sync."""

    from siri.crypto_gate.rehearsal import Rehearsal

    sim = Rehearsal()
    other = Rehearsal()
    store_a = SignedCommitmentStore(sim.url)
    tag = int(datetime.now(tz=UTC).timestamp())

    elena_kp = Ed25519KeyPair(key_id="elena")
    marcus_kp = Ed25519KeyPair(key_id="marcus")
    priya_kp = Ed25519KeyPair(key_id="priya")

    for db in sim, other:
        db.enroll(elena_kp, marcus_kp, priya_kp)
        for who in ("elena", "marcus"):
            db.prior(who, "commitment/kg_grade_a_wheat")
    silo_id = f"wheat-bin-{tag}"
    store_a.register_capacity_slot(
        asset_id=silo_id,
        owner_id="elena",
        asset_kind="grade_a_wheat",
        unit="kg_grade_a_wheat",
        total_available=500,
    )

    c1 = f"tractor-repair-{tag}"
    sim.run(
        store_a.create_commitment,
        commitment_id=c1,
        obligor_keypair=elena_kp,
        beneficiary_keypair=marcus_kp,
        obligor_id="elena",
        beneficiary_id="marcus",
        quantity=300,
        tranche_count=2,
        unit_label="kg_grade_a_wheat",
        asset_id=silo_id,
        fallback_terms="Pre-authorized grain sorter slot at 160 kg/hr conservative rate",
        notes="Direct bilateral commitment for tractor repair (0% interest, no blockchain).",
    )
    sim.run(
        store_a.record_delivery_receipt,
        receipt_id=f"receipt-1-{tag}",
        commitment_id=c1,
        beneficiary_keypair=marcus_kp,
        quantity=150,
        notes="First 150 kg Grade-A wheat weighed and confirmed directly by Marcus.",
    )
    sim.run(
        store_a.record_multilateral_offset,
        offset_id=f"offset-1-{tag}",
        commitment_id=c1,
        quantity=150,
        participant_keypairs=[elena_kp, marcus_kp, priya_kp],
        notes="3-way offset: Elena delivers 150 kg to Priya; Priya supplies solar power to Marcus.",
    )
    audit_a = store_a.audit_store()

    store_b = SignedCommitmentStore(other.url)
    # Independent offline agreement on Peer B merges cleanly with zero forks!
    c2 = f"solar-maintenance-{tag}"
    other.run(
        store_b.create_commitment,
        commitment_id=c2,
        obligor_keypair=marcus_kp,
        beneficiary_keypair=priya_kp,
        obligor_id="marcus",
        beneficiary_id="priya",
        quantity=4,
        unit_label="shop_hours",
        notes="Offline commitment created independently on Peer B.",
    )
    audit_b = other.run(store_b.sync_records, store_a.export_records())
    audit_a_merged = sim.run(store_a.sync_records, store_b.export_records())
    formal = check_signed_commitment_fsm_spec()
    console.print(
        f"[green]Direct Signed Commitments (Blockchain-Free):[/green] "
        f"records={audit_a.record_count}, settled={audit_a.settled_commitment_count}, "
        f"zero_interest={audit_a.zero_interest_holds}, verified={audit_a.all_verified}"
    )
    console.print(
        f"[bold]Offline-First Global P2P Merge:[/bold] "
        f"fingerprints_match={audit_a_merged.state_fingerprint == audit_b.state_fingerprint}, "
        f"formal_ok={formal.all_invariants_hold}, "
        f"fingerprint={audit_a_merged.state_fingerprint[:16]}"
    )


@exchange_app.command("credits-demo")
def exchange_credits_demo() -> None:
    """Run a signed knowledge project in a disposable demo database."""
    from siri.exchange.credit_demo import demo

    typer.echo(demo())


@exchange_app.command("credit-benchmark")
def credit_benchmark(blocks: int = 100, backend: str = "numpy") -> None:
    """Measure exact reference throughput without issuing any credits."""
    from siri.exchange.benchmark import run_reference
    from siri.pool.energy import create_energy_probe

    typer.echo(json.dumps(run_reference(blocks, backend, create_energy_probe("auto")), indent=2))


@exchange_app.command("credit-pin")
def credit_pin(member: str, public_key: str, role: str = "member") -> None:
    """Pin an independently checked public key and role on this node only."""
    from pydantic import TypeAdapter

    from siri.exchange.value import Role

    ledger = SiriCreditsLedger(get_settings().resolved_database_url())
    ledger.pin(member, public_key, TypeAdapter(Role).validate_python(role))
    typer.echo(f"Registered {member} as {role}")


@exchange_app.command("credit-identity")
def credit_identity(member: str, key_path: Path) -> None:
    """Create or load a local SIRI key. Share only the displayed public key."""
    from siri.node.mesh import load_or_create_node_keypair

    key = load_or_create_node_keypair(key_path, key_id=member)
    if key.key_id != member:
        raise typer.BadParameter("Existing key belongs to another member")
    typer.echo(key.public_key_hex)


@exchange_app.command("credit-sign")
def credit_sign(key_path: Path, document: Path) -> None:
    """Sign the validated terms from a reviewed document and output a JSON envelope."""
    from pydantic import TypeAdapter

    from siri.exchange.value import Backing, Cancel, Delivery, Quote, Supply
    from siri.node.mesh import load_or_create_node_keypair

    if not key_path.is_file():
        raise typer.BadParameter("Create your identity first")
    payload = TypeAdapter(Backing | Cancel | Delivery | Quote | Supply).validate_json(
        document.read_bytes()
    )
    key = load_or_create_node_keypair(key_path)
    typer.echo(key.sign_payload(payload.model_dump()).model_dump_json())


@crypto_app.command("check-spec")
def crypto_check_spec() -> None:
    """Run bounded formal model check on the Truth-and-Trust cryptographic engagement FSM."""
    formal = check_crypto_engagement_fsm_spec()
    console.print(formal.model_dump_json(indent=2))


@crypto_app.command("security-audit")
def crypto_security_audit() -> None:
    """Run hostile break-in drills (stolen PQ key, replay, Shamir) & measure ms overhead."""
    from siri.node.security_guard import run_security_audit_and_benchmark

    report = run_security_audit_and_benchmark()
    table = Table(title="SIRI Multi-Hash + Hybrid PQ + Dual-Gate Security Audit & Overhead")
    table.add_column("Metric / Attack Test", style="cyan")
    table.add_column("Result")
    table.add_row("3-Family Multi-Hash (10 MB LoRA adapter)", f"{report.multihash_10mb_ms:.2f} ms")
    table.add_row("Hybrid Ed25519 + Merkle-WOTS+ Sign", f"{report.hybrid_sign_ms:.2f} ms")
    table.add_row("Hybrid Ed25519 + Merkle-WOTS+ Verify", f"{report.hybrid_verify_ms:.2f} ms")
    table.add_row(
        "Full Dual-Gate + Shamir + PQ Evaluation", f"{report.dual_gate_full_eval_ms:.2f} ms"
    )
    table.add_row(
        "Stolen Hybrid Key (AI-only Truth) Blocked",
        str(report.stolen_hybrid_key_blocked),
    )
    table.add_row("Tampered Post-Quantum Proof Blocked", str(report.tampered_pq_proof_blocked))
    table.add_row("WOTS+ One-Time Leaf Replay Blocked", str(report.wots_leaf_replay_blocked))
    table.add_row("Truth-Only Shamir Share Bypass Blocked", str(report.truth_only_shamir_blocked))
    table.add_row("Honest Dual-Gate Peer Verified", str(report.honest_dual_gate_verified))
    console.print(table)
    console.print(
        f"[yellow]Plain-English Blocked Receipt:[/yellow] {report.sample_blocked_receipt}"
    )
    console.print(
        f"[green]Plain-English Verified Receipt:[/green] {report.sample_verified_receipt}"
    )
    if report.all_attacks_defeated:
        console.print("[bold green]SECURITY AUDIT: ALL ATTACKS DEFEATED[/bold green]")
    else:
        console.print("[bold red]SECURITY AUDIT: FAILURE DETECTED[/bold red]")
        raise typer.Exit(code=1)


@crypto_app.command("flood-drill")
def crypto_flood_drill(
    requests: Annotated[int, typer.Option(help="Number of repeat flood requests to simulate.")] = (
        10_000
    ),
    ip_spray: Annotated[
        int, typer.Option(help="Number of unique spoofed IPs to test bounded-RAM LRU cap.")
    ] = 2_000,
) -> None:
    """Run a 10,000-request repeat-attack & IP-spray Layer-0 stress drill."""
    from siri.node.rate_guard import run_flood_stress_drill

    report = run_flood_stress_drill(attack_requests=requests, ip_spray_count=ip_spray)
    table = Table(title="SIRI Layer-0 Repeat-Attack Damper & Priority Lane Flood Drill")
    table.add_column("Metric", style="cyan")
    table.add_column("Result")
    table.add_row("Repeat Attack Requests Sent", f"{report.attack_requests_sent:,}")
    table.add_row(
        "Dropped at Layer 0 (Zero Crypto / Zero AI)",
        f"{report.dropped_at_layer0:,} ({report.shed_rate_pct:.2f}%)",
    )
    table.add_row("Reached Crypto / Dual-Gate", str(report.reached_crypto_or_ai))
    table.add_row("Total Damper CPU (All Requests)", f"{report.total_damper_cpu_ms:.2f} ms")
    table.add_row("Mean Drop Time per Request", f"{report.mean_drop_microseconds:.2f} us")
    table.add_row("BLAKE2b Micro-Puzzle Verify Time", f"{report.micro_puzzle_verify_us:.2f} us")
    table.add_row(
        "Honest Owner Phone Survival",
        f"{report.honest_phone_succeeded}/{report.honest_phone_sent} (100%)",
    )
    table.add_row(
        "Honest Trusted Household Survival",
        f"{report.honest_trusted_peer_succeeded}/{report.honest_trusted_peer_sent} (100%)",
    )
    table.add_row(
        f"RAM Cap Under {report.ip_spray_unique_ips_sent:,}-IP Spray",
        f"{report.peak_tracked_origins}/{report.max_tracked_origins_cap} entries",
    )
    console.print(table)
    console.print(f"[green]Plain-English Status:[/green] {report.plain_english_summary}")
    if report.all_checks_passed:
        console.print("[bold green]FLOOD DRILL: PASS (NODE STAYED RESPONSIVE)[/bold green]")
    else:
        console.print("[bold red]FLOOD DRILL: FAIL[/bold red]")
        raise typer.Exit(code=1)


@crypto_app.command("demo")
def crypto_demo() -> None:
    """Demonstrate dual-gate Ed25519, threshold vault, auto-revoke & defense evolution."""
    from siri.crypto_gate.rehearsal import Rehearsal

    sim = Rehearsal()
    db_url = sim.url
    t0 = datetime.now(tz=UTC)
    node_kp = Ed25519KeyPair(key_id="siri-node-alpha")
    peer_kp = Ed25519KeyPair(key_id="peer-coop-1")

    parent_pol = AdaptiveDefensePolicy(
        policy_version="defense-v1.0",
        max_probing_rate_per_min=15.0,
        max_behavioral_drift_score=0.50,
    )
    evolved_pol = AdaptiveDefensePolicy(
        policy_version="defense-v2.0",
        max_probing_rate_per_min=8.0,
        max_behavioral_drift_score=0.30,
    )

    # 1. Dual-gate Shamir threshold vault check
    shares = split_dual_gate_secret(
        secret_int=987654321012345,
        threshold=3,
        truth_origins=["truth-ver-1", "truth-ver-2"],
        trust_origins=["trust-wit-1", "trust-wit-2"],
    )
    recovered = reconstruct_dual_gate_secret(
        shares=[shares[0], shares[1], shares[2]],
        threshold=3,
        min_truth_shares=1,
        min_trust_shares=1,
    )

    # 2. Live Ed25519 engagement + automatic mid-session hostile-AI revocation
    machine = CryptoEngagementMachine(
        database_url=db_url, node_keypair=node_kp, policy=evolved_pol
    )
    sid = f"sess-{int(t0.timestamp())}"
    sim.enroll(peer_kp)
    sim.prior(peer_kp.key_id, "pool_dispatch")
    payload = {"session": sid, "action": "pool_dispatch", "exposure": 20}
    sim.prepare("engage", "pool_dispatch", peer_kp, payload, 20)
    dec = machine.request_engagement(
        session_id=sid,
        signed_request=peer_kp.sign_payload(payload),
        observations=[],
        trust_profile=TrustProfile(peer_id=peer_kp.key_id, activity_context="pool_dispatch"),
        requested_exposure_units=20.0,
        now=t0,
    )
    rev = machine.evaluate_live_telemetry(
        session_id=sid,
        telemetry=LiveSessionTelemetry(
            elapsed_s=12.0,
            evidence_age_s=22.0,
            probing_requests_per_min=10.0,
            behavioral_drift_score=0.36,
        ),
        now=t0 + timedelta(seconds=12),
    )

    # 3. Double-checked proof-gated autonomous defense evolution via ReleaseController
    evo = run_double_checked_defense_evolution(
        database_url=db_url,
        release_id=f"rel-def-{int(t0.timestamp())}",
        parent_policy=parent_pol,
        candidate_policy=evolved_pol,
    )
    console.print(
        f"[green]Dual-gate threshold secret verified:[/green] {recovered == 987654321012345}"
    )
    console.print(
        f"[bold]Session {sid}:[/bold] engaged={dec.engaged}, "
        f"adaptive_duration_s={dec.adaptive_duration_s}, "
        f"post_attack_state={rev.state}, triggers={rev.triggered_rules}"
    )
    console.print(
        f"[green]Double-checked defense evolution:[/green] auto_evolved={evo.auto_evolved}, "
        f"proofs_matched={evo.proofs_matched_exactly}, "
        f"accepted_baseline={evo.accepted_baseline_version}, "
        f"attack_defense={evo.verifier_report.attack_defense_rate:.0%}, "
        f"honest_success={evo.verifier_report.honest_peer_success_rate:.0%}"
    )


@node_app.command("check-spec")
def node_check_spec() -> None:
    """Run bounded formal model check on the zero-setup node onboarding state machine."""
    console.print(check_node_onboarding_fsm_spec().model_dump_json(indent=2))


@node_app.command("platforms")
def node_platforms() -> None:
    """List all registered extensible platform specifications."""
    reg = PlatformRegistry()
    table = Table(title="SIRI Extensible Platform Specifications")
    table.add_column("Platform ID", style="cyan", no_wrap=True)
    table.add_column("OS / Arch")
    table.add_column("Preferred Runtime")
    table.add_column("Compute")
    table.add_column("Local LoRA")
    for spec in reg.list_platforms():
        table.add_row(
            spec.platform_id,
            f"{','.join(spec.os_names)} / {','.join(spec.architectures)}",
            spec.preferred_runtime,
            "Yes" if spec.supports_compute_worker else "Submit/Verify",
            spec.lora_trainer,
        )
    console.print(table)


@node_app.command("setup")
def node_setup(
    owner_id: Annotated[str, typer.Option()] = "local-member",
    node_id: Annotated[str, typer.Option()] = "local-node",
    max_ram_gb: Annotated[float, typer.Option()] = 8.0,
    max_disk_gb: Annotated[float, typer.Option()] = 10.0,
    execute_install: Annotated[
        bool,
        typer.Option(
            "--execute-install",
            help="Execute platform runtime/model install commands on this host.",
        ),
    ] = False,
    run_baselines: Annotated[
        bool,
        typer.Option(
            "--run-baselines",
            help="Automatically run held-out baseline evaluations across all suites after setup.",
        ),
    ] = False,
) -> None:
    """Run zero-setup state-machine onboarding and conclusive 7-check device verification."""
    settings = get_settings()
    machine = NodeOnboardingMachine(database_url=settings.resolved_database_url())
    snap = machine.opt_in_and_setup(
        opt_in=OptInContract(
            owner_id=owner_id,
            node_id=node_id,
            max_ram_gb=max_ram_gb,
            max_disk_gb=max_disk_gb,
        ),
        execute_install_commands=execute_install,
        run_live_baselines=run_baselines,
        benchmarks_dir=settings.benchmarks_dir,
        artifacts_dir=settings.artifacts_dir,
        progress_callback=lambda msg: print(f"[siri-setup] {msg}", flush=True),
    )
    console.print(
        f"[bold]Node {snap.node_id}:[/bold] state={snap.state}, "
        f"platform={snap.platform_id}, role={snap.node_role}, "
        f"model={snap.resolved_runtime_ref or snap.selected_model_id or 'none'}, "
        f"verdict={snap.verification_verdict}"
    )
    if snap.baseline_run_ids:
        console.print(f"[green]Baseline runs completed:[/green] {snap.baseline_run_ids}")
    if snap.verification_report is not None:
        table = Table(title="Conclusive Device Setup Verification")
        table.add_column("Check", style="cyan")
        table.add_column("Result")
        table.add_column("Measured", justify="right")
        table.add_column("Threshold")
        for chk in snap.verification_report.checks:
            table.add_row(
                chk.name,
                "[green]PASS[/green]" if chk.passed else "[red]FAIL[/red]",
                f"{chk.measured_value} {chk.unit}",
                chk.threshold_description,
            )
        console.print(table)


@node_app.command("daemon-config")
def node_daemon_config(
    node_id: Annotated[str, typer.Option()] = "local-node",
    platform_id: Annotated[str | None, typer.Option()] = None,
    host: Annotated[str, typer.Option()] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8420,
    write_path: Annotated[Path | None, typer.Option()] = None,
) -> None:
    """Generate native background daemon manifest (launchd / systemd / Windows Task / PWA SW)."""
    reg = PlatformRegistry()
    if platform_id is not None:
        spec = next((s for s in reg.list_platforms() if s.platform_id == platform_id), None)
        if spec is None:
            console.print(f"[red]Unknown platform_id '{platform_id}'.[/red]")
            raise typer.Exit(code=1)
    else:
        spec = reg.match_platform(probe_local_platform())

    manifest = build_background_service_manifest(
        node_id=node_id, spec=spec, host=host, port=port
    )
    if write_path is not None:
        write_path.parent.mkdir(parents=True, exist_ok=True)
        write_path.write_text(manifest.content, encoding="utf-8")
        console.print(f"[green]Wrote native background manifest to:[/green] {write_path}")

    console.print(
        f"[bold]Service:[/bold] {manifest.service_name} ({manifest.service_kind}) "
        f"sha256={manifest.content_sha256[:12]}"
    )
    console.print(f"[bold]Default install path:[/bold] {manifest.default_install_path}")
    console.print(f"[bold]Install command:[/bold] {' '.join(manifest.install_command)}")
    console.print(f"[bold]Uninstall command:[/bold] {' '.join(manifest.uninstall_command)}")


@node_app.command("sync")
def node_sync(
    peer_url: Annotated[str, typer.Option("--peer-url", help="Peer SIRI node HTTP base URL.")],
    participant_id: Annotated[
        str | None,
        typer.Option("--participant-id", help="Optional member ID for selective sovereign sync."),
    ] = None,
) -> None:
    """Pull and independently verify signed commitments & receipts from a peer node."""
    settings = get_settings()
    store = SignedCommitmentStore(settings.resolved_database_url())
    res = pull_and_sync_from_peer(
        local_store=store,
        peer_url=peer_url,
        participant_id=participant_id,
    )
    console.print(
        f"[green]Peer sync complete:[/green] peer={res.peer_url}, "
        f"fetched={res.records_fetched}, merged={res.new_records_merged}, "
        f"synced_cleanly={res.synced_cleanly}, "
        f"fingerprint={res.local_audit.state_fingerprint[:16]}"
    )


@node_app.command("export-pwa")
def node_export_pwa(
    out_dir: Annotated[Path, typer.Option("--out-dir")] = Path("docs"),
) -> None:
    """Export standalone $0 GitHub Pages Phone PWA bundle (index.html, manifest, sw, logo)."""
    res = export_github_pages_pwa(out_dir)
    console.print(
        f"[green]Exported GitHub Pages PWA to:[/green] {res.out_dir} "
        f"({', '.join(res.files_written)})"
    )


@node_app.command("pair-code")
def node_pair_code(
    node_id: Annotated[str, typer.Option()] = "local-node",
    port: Annotated[int, typer.Option()] = 8420,
    messages_only: Annotated[bool, typer.Option(help="Only accept encrypted deliveries.")] = False,
) -> None:
    """Generate a single-use 6-character pairing code & Wi-Fi URL for a phone."""
    settings = get_settings()
    mgr = PhonePairingManager(settings.resolved_database_url())
    ch = mgr.create_challenge(
        host_node_id=node_id, port=port,
        allowed_scopes=["messages:deliver"] if messages_only else None,
    )
    console.print(f"[green]Phone Pairing Code:[/green] [bold]{ch.challenge_code}[/bold]")
    console.print(f"[bold]Open on your phone (Wi-Fi):[/bold] {ch.phone_connect_url}")
    console.print(f"[bold]Expires at:[/bold] {ch.expires_at}")


@relay_app.command("check-spec")
def relay_check_spec() -> None:
    """Run bounded formal model check on the global relay failover & anti-forgery FSM."""
    console.print(check_relay_failover_fsm_spec().model_dump_json(indent=2))


@node_app.command("invite")
def node_invite(
    node_id: Annotated[str, typer.Option(help="Local node ID issuing the invitation.")] = (
        "local-node"
    ),
    endpoint: Annotated[
        list[str] | None,
        typer.Option("--endpoint", help="Reachable literal-IP endpoint(s), e.g. https://10.0.1.10:8420."),
    ] = None,
    relay_endpoint: Annotated[
        list[str] | None,
        typer.Option("--relay-endpoint", help="Optional literal-IP community relay URL(s)."),
    ] = None,
    state_dir: Annotated[Path, typer.Option(help="Directory storing identity & peer book.")] = (
        Path("data")
    ),
    out: Annotated[Path, typer.Option(help="Output path for signed invitation JSON.")] = Path(
        "household_invitation.json"
    ),
    expires_hours: Annotated[float, typer.Option(help="Invitation validity window (hours).")] = (
        24.0
    ),
) -> None:
    """Generate a signed DNS-free HouseholdInvitation so any new household can join via you."""
    from siri.node.mesh import (
        PeerAddressBook,
        create_household_invitation,
        create_signed_peer_record,
        load_or_create_node_keypair,
    )
    from siri.node.pairing import detect_lan_ip

    kp = load_or_create_node_keypair(state_dir / f"node_identity_{node_id}.key", key_id=node_id)
    book = PeerAddressBook(state_dir / f"peers_{node_id}.json")
    eps = list(endpoint) if endpoint else [f"https://{detect_lan_ip()}:8420"]
    relays = list(relay_endpoint) if relay_endpoint else book.list_relays()
    self_rec = create_signed_peer_record(
        keypair=kp,
        display_name=node_id,
        direct_endpoints=eps,
        relay_endpoints=relays,
    )
    book.upsert_peer(self_rec)
    others = [p for p in book.list_peers() if p.peer_id != self_rec.peer_id]
    inv = create_household_invitation(
        inviter_keypair=kp,
        inviter_peer=self_rec,
        bootstrap_peers=others,
        relay_endpoints=relays,
        expires_in_hours=expires_hours,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(inv.model_dump_json(indent=2) + chr(10), encoding="utf-8")
    console.print(
        f"[green]Signed HouseholdInvitation created:[/green] {out} "
        f"(inviter={self_rec.peer_id}, contacts={1 + len(others)})"
    )


@node_app.command("join-invite")
def node_join_invite(
    invitation_path: Annotated[Path, typer.Argument(help="Signed HouseholdInvitation JSON path.")],
    node_id: Annotated[str, typer.Option(help="Local node ID for this joining household.")] = (
        "new-household"
    ),
    state_dir: Annotated[Path, typer.Option(help="Directory storing identity & peer book.")] = (
        Path("data")
    ),
) -> None:
    """Join a SIRI mesh through any surviving household's signed invitation (zero DNS)."""
    from siri.node.mesh import (
        HouseholdInvitation,
        PeerAddressBook,
        derive_peer_id,
        load_or_create_node_keypair,
    )

    kp = load_or_create_node_keypair(state_dir / f"node_identity_{node_id}.key", key_id=node_id)
    book = PeerAddressBook(state_dir / f"peers_{node_id}.json")
    inv = HouseholdInvitation.model_validate_json(invitation_path.read_text(encoding="utf-8"))
    imported = book.accept_invitation(inv)
    console.print(
        f"[green]Joined DNS-free mesh[/green] as {derive_peer_id(kp.public_key_hex)} | "
        f"inviter={inv.inviter_peer.peer_id} | imported_contacts={imported}"
    )


@node_app.command("shutdown-drill")
def node_shutdown_drill() -> None:
    """Run the DNS-hard-blocked Three-Household Shutdown Test end-to-end."""
    from siri.node.shutdown_drill import run_three_household_shutdown_drill

    settings = get_settings()
    report = run_three_household_shutdown_drill(benchmarks_dir=settings.benchmarks_dir)
    table = Table(title="SIRI Three-Household Shutdown Test (Public DNS Hard-Blocked)")
    table.add_column("Check", style="cyan")
    table.add_column("Result")
    table.add_row("Public DNS Hard-Blocked", str(report.public_dns_blocked))
    table.add_row("Founder Killed Mid-Training", str(report.founder_killed_mid_training))
    table.add_row(
        "Fresh Household-D Joined via Survivor",
        f"{report.fresh_household_d_joined_via_survivor} "
        f"(peers={report.household_d_peer_count})",
    )
    table.add_row(
        "Phone Answer (< 60s SLA) from Survivor",
        f"{report.phone_within_one_minute_sla} "
        f"({report.phone_answer_elapsed_ms:.1f}ms via {report.phone_answer_route})",
    )
    table.add_row(
        "Checkpoint Resumed (--resume-adapter-file)",
        f"step {report.resumed_from_step}->{report.completed_to_step} "
        f"(sha={report.checkpoint_sha256_resumed[:12]}, "
        f"flag={report.resume_command_contains_flag})",
    )
    table.add_row(
        "Independent Eval & Local Adoption (No Founder)",
        f"{report.adopted_locally_without_founder} "
        f"(baseline={report.adopted_baseline_version})",
    )
    console.print(table)
    if report.all_checks_passed:
        console.print("[bold green]THREE-HOUSEHOLD SHUTDOWN TEST: PASS[/bold green]")
    else:
        console.print("[bold red]THREE-HOUSEHOLD SHUTDOWN TEST: FAIL[/bold red]")
        raise typer.Exit(code=1)


@relay_app.command("start")
def relay_start(
    host: Annotated[str, typer.Option()] = "0.0.0.0",
    port: Annotated[int | None, typer.Option()] = None,
) -> None:
    """Start a stateless, zero-trust interchangeable community relay server."""
    import os

    import uvicorn

    resolved_port = port if port is not None else int(os.environ.get("PORT", "8430"))
    console.print(
        f"[green]SIRI Interchangeable Community Relay listening on[/green] {host}:{resolved_port}"
    )
    uvicorn.run(create_relay_app(), host=host, port=resolved_port, log_level="info")


@app.command("workspace")
def personal_workspace(
    port: Annotated[int, typer.Option(min=1024, max=65535)] = 8421,
    benchmark: Annotated[
        bool,
        typer.Option(
            "--benchmark", help="Compare installed models locally, save measurements and exit."
        ),
    ] = False,
    task: Annotated[
        str, typer.Option(help="auto, general, platform, reasoning, research or distributed.")
    ] = "auto",
    energy_probe: Annotated[
        str,
        typer.Option(help="Energy source for --benchmark. Default uses available OS telemetry."),
    ] = "auto",
    inspect_only: Annotated[
        bool, typer.Option("--inspect", help="List installed models and capacity, then exit.")
    ] = False,
    model: Annotated[str | None, typer.Option(help="Use this installed model ID only.")] = None,
    install: Annotated[
        str | None, typer.Option(help="Explicitly install the recommended local Ollama tag.")
    ] = None,
    ram: Annotated[
        float | None, typer.Option("--max-ram", min=0, help="Maximum engine memory in GiB.")
    ] = None,
    disk: Annotated[
        float | None, typer.Option("--max-disk", min=0, help="Maximum new model storage in GiB.")
    ] = None,
) -> None:
    """Run personal AI on this computer without enrollment or a shared ledger."""
    from typing import cast

    import uvicorn

    from siri.node.desktop import LocalChat, desktop_app
    from siri.node.efficiency import TASKS, Task

    settings = get_settings()
    if task != "auto" and task not in TASKS:
        raise typer.BadParameter("Choose auto or one of " + ", ".join(TASKS))
    chat = LocalChat(settings, model, ram, disk, None if task == "auto" else cast(Task, task))
    if benchmark:
        if install:
            raise typer.BadParameter("Install separately before comparing local models.")
        try:
            results = chat.compare_models(energy_probe)
        except (OSError, ValueError) as exc:
            raise typer.BadParameter(str(exc)) from exc
        typer.echo(json.dumps({"results": results, **chat.inspect().public()}, indent=2))
        if not results or any(status != "Compared" for status in results.values()):
            raise typer.Exit(1)
        return
    plan = chat.inspect()
    if inspect_only:
        typer.echo(json.dumps(plan.public(), indent=2))
        return
    if install:
        if model:
            raise typer.BadParameter("Choose either an installed model or an upgrade.")
        try:
            typer.echo(chat.install(install, typer.echo))
        except (ValueError, RuntimeError) as exc:
            raise typer.BadParameter(str(exc)) from exc
        chat.preferred = install
        plan = chat.inspect()
    if chat.preferred and not plan.active:
        raise typer.BadParameter("This installation is unavailable or exceeds current capacity.")
    typer.echo("Selected " + (plan.active.label if plan.active else "local evidence only"))
    typer.echo(f"Open http://127.0.0.1:{port}/")
    uvicorn.run(
        desktop_app(chat), host="127.0.0.1", port=port, access_log=False, proxy_headers=False
    )


@app.command("start")
def start_node_ui(
    host: Annotated[str, typer.Option(help="Bind host (or use --lan for phone Wi-Fi).")] = (
        "127.0.0.1"
    ),
    port: Annotated[int, typer.Option(help="Port for local Opt-In PWA UI.")] = 8420,
    lan: Annotated[
        bool,
        typer.Option(
            "--lan",
            help="Bind 0.0.0.0 for phone Wi-Fi access, enforce phone pairing & print pairing URL.",
        ),
    ] = False,
    node_id: Annotated[str, typer.Option()] = "local-node",
    relay_url: Annotated[
        list[str] | None,
        typer.Option(
            "--relay-url",
            help="Interchangeable community HTTPS relay URL(s) for global/ship-Wi-Fi phone access.",
        ),
    ] = None,
    pwa_url: Annotated[
        str | None,
        typer.Option(
            "--pwa-url",
            help="Static GitHub Pages PWA URL (e.g. https://<user>.github.io/<repo>/).",
        ),
    ] = None,
    nostr: Annotated[
        bool,
        typer.Option(
            "--nostr",
            help="Enable $0 AES-256-GCM encrypted transport over free public Nostr relays.",
        ),
    ] = False,
    publish_artifact: Annotated[
        list[Path] | None,
        typer.Option(
            "--publish-artifact",
            help="Local adapter/model dir served content-addressed over /api/p2p/artifacts.",
        ),
    ] = None,
    auto_research: Annotated[
        bool,
        typer.Option(
            "--auto-research",
            help="Run Protocol 001 autonomous research loop automatically during idle capacity.",
        ),
    ] = False,
    backend: Annotated[
        str,
        typer.Option(
            "--backend",
            help="Local Ask SIRI backend: auto | mlx | mock | ollama | openai-compat.",
        ),
    ] = "auto",
    model_ref: Annotated[
        str | None,
        typer.Option(
            "--model-ref",
            help="Local open-weight model reference for Ask SIRI.",
        ),
    ] = None,
    adapter_path: Annotated[
        Path | None,
        typer.Option(
            "--adapter-path",
            help="Optional trained LoRA adapter dir (auto-uses multi-suite adapter if present).",
        ),
    ] = None,
    execute_install: Annotated[bool, typer.Option("--execute-install")] = False,
) -> None:
    """Launch the zero-setup local node API & mobile-ready Opt-In Web UI."""
    import secrets

    import uvicorn

    settings = get_settings()
    db_url = settings.resolved_database_url()
    relays = list(relay_url) if relay_url else settings.parsed_relay_urls()
    resolved_pwa = pwa_url or settings.pwa_url or None
    nostr_list = settings.parsed_nostr_relays() if (nostr or resolved_pwa) else []
    effective_host = "0.0.0.0" if lan else host
    require_pair = (
        lan
        or bool(relays)
        or bool(nostr_list)
        or (effective_host not in {"127.0.0.1", "localhost", "::1"})
    )
    from siri.node.mesh import (
        PeerAddressBook,
        ReplicatedExperimentLedger,
        derive_peer_id,
        load_or_create_node_keypair,
    )

    state_dir = Path("data")
    home_kp = load_or_create_node_keypair(
        state_dir / f"node_identity_{node_id}.key", key_id=node_id
    )
    peer_book = PeerAddressBook(state_dir / f"peers_{node_id}.json")
    exp_ledger = ReplicatedExperimentLedger(state_dir / f"experiments_{node_id}.json")
    nostr_kp = NostrKeyPair()
    ch_key = secrets.token_hex(32)

    from siri.node.engines import DEFAULT_MODEL, compatible_adapter, discover

    resolved_adapter = adapter_path
    effective_backend = backend
    live_unavailable = False
    candidate = None
    adaptive_chat = backend == "auto" and not model_ref and adapter_path is None
    route_chat = None
    if backend == "auto":
        requested = model_ref or (DEFAULT_MODEL if adapter_path else None)
        candidate = discover(settings.ollama_base_url, preferred=requested).active
        if candidate:
            effective_backend = candidate.runtime
            resolved_adapter = adapter_path or candidate.adapter
            model_ref = str(candidate.path) if candidate.path else candidate.ref
        else:
            effective_backend = "unavailable"
            live_unavailable = True
    elif backend == "mlx" and adapter_path is None:
        resolved_adapter = compatible_adapter(model_ref or DEFAULT_MODEL)
    selected_ref = model_ref or DEFAULT_MODEL
    display_ref = candidate.ref if backend == "auto" and candidate else selected_ref

    adapter_sha: str | None = None
    if resolved_adapter is not None and resolved_adapter.exists():
        from siri.release.bundle import compute_artifact_tree_sha256

        adapter_sha = compute_artifact_tree_sha256(resolved_adapter).tree_sha256

    from siri.live.generation import StreamFn, local_stream, simulate

    workspace_chat_fn: StreamFn | None = None
    live_stream_fn: StreamFn | None = simulate if effective_backend == "mock" else None
    live_rich_fn = None
    active_label = (
        "no-live-model-configured (pass --backend mlx|ollama or --backend mock for testing)"
        if live_unavailable
        else "mock-specialized (explicit test mode)"
    )
    if effective_backend not in {"mock", "unavailable"}:
        import threading

        from siri.eval.parser import parse_model_response
        from siri.inference.base import GenerationRequest

        infer_lock = threading.Lock()
        ctrl_proto = load_protocol(Path("configs/protocols/control.yaml"))
        claim_proto = load_protocol(Path("configs/protocols/claim_control.yaml"))
        if effective_backend == "mlx":
            from siri.inference.mlx import MLXBackend

            ask_be: InferenceBackend = MLXBackend(
                adapter_path=str(resolved_adapter) if resolved_adapter else None
            )
            adapter_tag = f" + {resolved_adapter.name}" if resolved_adapter else ""
            active_label = f"{display_ref}{adapter_tag} (MLX)"
        else:
            ask_be = create_backend(effective_backend, settings=settings)
            active_label = f"{display_ref} ({effective_backend})"

        def _live_ask_fn(question: str) -> dict[str, object]:
            sys_p = (
                claim_proto.system_prompt
                if ("Claim:" in question and "Records:" in question)
                else ctrl_proto.system_prompt
            )
            with infer_lock:
                resp = ask_be.generate(
                    GenerationRequest(
                        model_ref=selected_ref,
                        system_prompt=sys_p,
                        user_prompt=question,
                        temperature=0.0,
                        max_tokens=384,
                        json_mode=True,
                    )
                )
            parsed = parse_model_response(resp.raw_text)
            return {
                "answer": parsed.answer or resp.raw_text.strip(),
                "epistemic_status": parsed.epistemic_status or "unknown",
                "confidence": parsed.confidence,
                "cited_records": list(parsed.cited_records),
                "reasoning": parsed.reasoning,
            }

        live_rich_fn = _live_ask_fn
        live_stream_fn = local_stream(ask_be, settings, selected_ref, infer_lock)
        workspace_chat_fn = local_stream(
            ask_be,
            settings,
            selected_ref,
            infer_lock,
            workspace_chat=True,
            platform_ref=display_ref,
        )
        if adaptive_chat and candidate and workspace_chat_fn:
            from siri.node.automatic import chat_router

            route_chat = chat_router(
                settings, candidate, ask_be, infer_lock, workspace_chat_fn, active_label
            )

    web_app = create_node_app(
        database_url=db_url,
        execute_install_commands=execute_install,
        require_pairing_for_remote=require_pair,
        host_node_id=node_id,
        bind_port=port,
        relay_urls=relays,
        home_keypair=home_kp,
        pwa_url=resolved_pwa,
        nostr_relays=nostr_list,
        nostr_keypair=nostr_kp,
        channel_key_hex=ch_key,
        artifact_roots=list(publish_artifact) if publish_artifact else None,
        address_book=peer_book,
        experiment_ledger=exp_ledger,
        live_answer_rich_fn=live_rich_fn,
        live_stream_fn=live_stream_fn,
        workspace_chat_fn=workspace_chat_fn,
        chat_router=route_chat,
        active_model_label=active_label,
        active_backend_name=effective_backend,
        active_adapter_sha256=adapter_sha,
        live_model_unavailable=live_unavailable,
        enable_auto_research=auto_research,
    )
    console.print(f"[green]SIRI Zero-Setup Node UI:[/green] http://127.0.0.1:{port}")
    console.print(
        f"[cyan]Persistent PeerID:[/cyan] {derive_peer_id(home_kp.public_key_hex)} "
        f"(survives IP & DNS changes)"
    )
    for manifest in web_app.state.artifact_store.list_manifests():
        console.print(
            f"[cyan]Published P2P Artifact:[/cyan] {manifest.root_name} "
            f"(tree_sha256={manifest.tree_sha256[:16]}..., files={manifest.file_count})"
        )
    if nostr_list:
        console.print(
            f"[green]$0 Encrypted Nostr Relays Active:[/green] {', '.join(nostr_list)}"
        )
    if relays:
        console.print(f"[green]Global HTTP Relays Active:[/green] {', '.join(relays)}")
    if require_pair:
        ch = PhonePairingManager(db_url).create_challenge(
            host_node_id=node_id,
            port=port,
            relay_urls=relays,
            home_pubkey_hex=home_kp.public_key_hex,
            pwa_url=resolved_pwa,
            nostr_relays=nostr_list,
            nostr_pubkey_hex=nostr_kp.pubkey_hex if nostr_list else None,
            channel_key_hex=ch_key if nostr_list else None,
        )
        console.print(
            f"[bold cyan]Phone Pairing URL:[/bold cyan] {ch.phone_connect_url} "
            f"(code: [bold]{ch.challenge_code}[/bold])"
        )
    else:
        console.print(
            f"[dim]Tip: run `uv run siri start --lan --pwa-url https://<user>.github.io/<repo>/` "
            f"for $0 ship/hotel/cellular phone pairing (LAN IP: {detect_lan_ip()}).[/dim]"
        )
    uvicorn.run(web_app, host=effective_host, port=port, log_level="info")


@app.command("report")
def generate_report(
    out: Annotated[
        Path | None, typer.Option(help="Optional path to write Markdown report.")
    ] = None,
) -> None:
    """Emit a Markdown research summary of models, recent runs, and human approvals."""
    repo = _repo()
    models = repo.list_models()
    runs = repo.list_runs(limit=15)
    approvals = repo.list_approvals()

    lines: list[str] = [
        "# SIRI Experimental Status Report",
        "",
        "## Registered Models & Maturity",
        "",
        "| Model ID | Role | Mode | Attributes | Maturity Status |",
        "|---|---|---|---|---|",
    ]
    for m in models:
        attrs = ", ".join(m.attributes) if m.attributes else "-"
        lines.append(
            f"| `{m.model_id}` | {m.role} | {m.specialization_mode} | {attrs} | "
            f"**{m.maturity_status}** |"
        )

    lines.extend(
        [
            "",
            "## Recent Evaluation Runs",
            "",
            "| Run ID | Model | Dataset | Protocol | Accuracy | Brier | ECE | Backend |",
            "|---|---|---|---|---:|---:|---:|---|",
        ]
    )
    for r in runs:
        s = r.summary_json
        lines.append(
            f"| `{r.run_id}` | `{r.model_id}` | {r.dataset.name}/{r.dataset.split} | "
            f"{r.protocol_name} | {float(s.get('overall_accuracy', 0.0)):.2%} | "
            f"{float(s.get('brier_score', 0.0)):.4f} | {float(s.get('ece', 0.0)):.4f} | "
            f"{r.backend_name} |"
        )

    lines.extend(["", "## Human Governance Approvals", ""])
    if not approvals:
        lines.append("_No human approval records yet._")
    else:
        lines.append("| Model | Decision | Reviewer | Control Run | Candidate Run | Rationale |")
        lines.append("|---|---|---|---|---|---|")
        for a in approvals:
            lines.append(
                f"| `{a.model_id}` | **{a.decision}** | {a.reviewer} | "
                f"`{a.control_run_id}` | `{a.candidate_run_id}` | {a.rationale} |"
            )

    markdown = chr(10).join(lines) + chr(10)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(markdown, encoding="utf-8")
        console.print(f"[green]Wrote Markdown report:[/green] {out}")
    else:
        console.print(markdown)


@app.command("version")
def version_cmd() -> None:
    """Display SIRI harness version and active storage backend."""
    from siri import __version__

    settings = get_settings()
    console.print(
        json.dumps(
            {
                "version": __version__,
                "database_url": settings.resolved_database_url(),
            },
            indent=2,
        )
    )
