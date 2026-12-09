"""Standardized 8-role agent contracts and state-machine development schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

AgentRole = Literal[
    "Interviewer",
    "Architect",
    "StateModeler",
    "TestDesigner",
    "Implementer",
    "Verifier",
    "Reviewer",
    "Evaluator",
]

DevState = Literal[
    "Interviewing",
    "SpecApproved",
    "Modeled",
    "TestsFrozen",
    "Implemented",
    "ReworkRequested",
    "Verified",
    "Accepted",
]


class StateTransitionSpec(BaseModel):
    """Formal transition row: start state, event, guard, next state, return value, effects."""

    from_state: str
    event: str
    guard: str
    to_state: str
    returns: str
    permitted_effects: list[str] = Field(default_factory=list)


class AgentAssignment(BaseModel):
    """Standardized work contract handed to any model-independent SIRI agent role."""

    assignment_id: str
    agent_id: str
    role: AgentRole
    requirement_ids: list[str]
    current_state: DevState
    spec_version: str
    input_artifacts: dict[str, Any] = Field(default_factory=dict)
    expected_deliverables: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    resource_needs: dict[str, Any] = Field(default_factory=dict)


class AgentResult(BaseModel):
    """Standardized output contract returned by any SIRI agent role."""

    assignment_id: str
    agent_id: str
    role: AgentRole
    deliverables: dict[str, Any] = Field(default_factory=dict)
    supporting_evidence: list[str] = Field(default_factory=list)
    requirements_addressed: list[str] = Field(default_factory=list)
    unresolved_issues: list[str] = Field(default_factory=list)
    assumptions_and_uncertainties: list[str] = Field(default_factory=list)
    tokens_consumed: int = Field(default=0, ge=0)
    energy_wh: float = Field(default=0.0, ge=0.0)
    recommended_next_action: str = ""


class AgentEvaluationMetrics(BaseModel):
    """Measured agent development metrics (never treating fewer human reviews as better)."""

    features_evaluated: int
    accepted_count: int
    first_pass_acceptance_rate: float
    mean_rework_cycles: float
    total_tokens_consumed: int
    total_energy_wh: float
    total_human_interventions: int
