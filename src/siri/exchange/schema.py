"""Schemas for production-backed, anti-usury community transactions and settlement replay."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

TransactionState = Literal[
    "Proposed",
    "Authorized",
    "CapacityReserved",
    "WorkSubmitted",
    "Settled",
    "PartiallyFulfilled",
    "Disputed",
    "Cancelled",
]

SupplementalContributionKind = Literal[
    "storage_provided",
    "capacity_reserved",
    "maintenance_performed",
    "additional_delivery",
    "time_only_interest",
]


class TransactionValuation(BaseModel):
    """Economic basis grounding claimed value in marginal benefit, opportunity cost & options."""

    claimed_value_units: float = Field(gt=0.0)
    recipient_marginal_benefit_units: float = Field(gt=0.0)
    provider_opportunity_cost_units: float = Field(ge=0.0)
    local_alternative_cost_units: float = Field(gt=0.0)
    valuation_unit_label: str = "production_credits"
    notes: str = ""


class CapacityReservation(BaseModel):
    """Verifiable capacity actually reserved for this transaction."""

    reservation_id: str
    resource_id: str
    reserved_units: float = Field(gt=0.0)
    resource_unit: str
    owner_authorized_by: str


class WorkEvidence(BaseModel):
    """Transaction-specific evidence of work performed (cannot be reused across trades)."""

    evidence_id: str
    tx_id: str
    performed_quantity: float = Field(gt=0.0)
    method_description: str
    observer_id: str


class SupplementalClaim(BaseModel):
    """Additional claim over an open commitment — time-only interest is mechanically forbidden."""

    claim_id: str
    evidence_id: str
    contribution_kind: SupplementalContributionKind
    additional_value_units: float = Field(gt=0.0)
    opportunity_cost_basis_units: float = Field(ge=0.0)
    description: str


class ReceiptConfirmation(BaseModel):
    """Recipient confirmation of delivered quantity and quality."""

    receipt_id: str
    confirmed_by: str
    received_quantity: float = Field(ge=0.0)
    accepted: bool
    notes: str = ""


class SettlementReproduction(BaseModel):
    """Independent verifier reproduction of a transaction settlement from rules & evidence."""

    tx_id: str
    verifier_id: str
    stored_settled_value_units: float
    reproduced_settled_value_units: float
    stored_settlement_sha256: str | None = None
    reproduced_settlement_sha256: str
    matches: bool
    notes: str = ""


class MemberCommitmentRecord(BaseModel):
    """Context-scoped commitment history informing confidence in new promises (not moral score)."""

    member_id: str
    activity_context: str
    commitments_total: int
    fulfilled_count: int
    partially_fulfilled_count: int
    disputed_count: int
    voluntary_disclosures: int
    remedied_failures: int
    fulfillment_rate: float | None = None
