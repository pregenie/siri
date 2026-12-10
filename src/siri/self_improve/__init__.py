"""SIRI AI-assisted self-improvement engine across all five adaptation levers."""

from siri.self_improve.analyzer import diagnose_dev_run
from siri.self_improve.claim_eval import (
    ClaimCaseTrace,
    ClaimFailureMode,
    ClaimVerdict,
    ClaimVerificationMetrics,
    aggregate_claim_metrics,
    build_claim_trace,
    canonical_claim_verdict,
)
from siri.self_improve.distillation import (
    DistilledItemRecord,
    SelfDistillationResult,
    run_self_distillation,
)
from siri.self_improve.gepa import GepaRoundRecord, GepaSearchResult, optimize_prompt_gepa
from siri.self_improve.guardrails import (
    GuardrailCheckResult,
    ProvenanceAudit,
    audit_case_provenance,
    check_claim_response,
    evaluate_claim_item,
)
from siri.self_improve.ladder import LeverDelta, LeverLadderReport, run_claim_lever_ladder
from siri.self_improve.loop import SelfImprovementEngine
from siri.self_improve.memory import EpisodicLesson, ReflexionMemoryStore
from siri.self_improve.policy_search import (
    DispatchLoad,
    DispatchPolicyMetrics,
    DispatchSite,
    PolicySearchSummary,
    deadline_and_small_community_aware_policy,
    evaluate_dispatch_policy,
    fifo_lowest_cost_policy,
    run_policy_search,
)
from siri.self_improve.proposer import AIImprovementProposer
from siri.self_improve.recursive import (
    RecursiveBenchmarkReport,
    ResearcherRunOutcome,
    run_recursive_researcher_test,
)
from siri.self_improve.schema import (
    FailureCase,
    FailureCategory,
    FailureDiagnosis,
    ImprovementProposal,
    ImprovementStrategy,
    PromotionStatus,
    SelfImprovementCycleResult,
)

__all__ = [
    "AIImprovementProposer",
    "ClaimCaseTrace",
    "ClaimFailureMode",
    "ClaimVerdict",
    "ClaimVerificationMetrics",
    "DispatchLoad",
    "DispatchPolicyMetrics",
    "DispatchSite",
    "DistilledItemRecord",
    "EpisodicLesson",
    "FailureCase",
    "FailureCategory",
    "FailureDiagnosis",
    "GepaRoundRecord",
    "GepaSearchResult",
    "GuardrailCheckResult",
    "ImprovementProposal",
    "ImprovementStrategy",
    "LeverDelta",
    "LeverLadderReport",
    "PolicySearchSummary",
    "PromotionStatus",
    "ProvenanceAudit",
    "RecursiveBenchmarkReport",
    "ReflexionMemoryStore",
    "ResearcherRunOutcome",
    "SelfDistillationResult",
    "SelfImprovementCycleResult",
    "SelfImprovementEngine",
    "aggregate_claim_metrics",
    "audit_case_provenance",
    "build_claim_trace",
    "canonical_claim_verdict",
    "check_claim_response",
    "deadline_and_small_community_aware_policy",
    "diagnose_dev_run",
    "evaluate_claim_item",
    "evaluate_dispatch_policy",
    "fifo_lowest_cost_policy",
    "optimize_prompt_gepa",
    "run_claim_lever_ladder",
    "run_policy_search",
    "run_recursive_researcher_test",
    "run_self_distillation",
]
