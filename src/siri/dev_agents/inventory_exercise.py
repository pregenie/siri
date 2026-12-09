"""Bounded state-machine programming exercise: idempotent personal inventory manager."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, Field

from siri.dev_agents.schema import StateTransitionSpec

StockState = Literal["InStock", "Depleted", "Closed"]

INVENTORY_STATE_MACHINE_SPEC: list[StateTransitionSpec] = [
    StateTransitionSpec(
        from_state="InStock",
        event="issue(request_id, qty)",
        guard="qty > 0 and qty < balance (or duplicate request_id)",
        to_state="InStock",
        returns="InventoryReceipt(status='accepted', balance=balance-qty)",
        permitted_effects=["append_single_movement", "cache_idempotent_receipt"],
    ),
    StateTransitionSpec(
        from_state="InStock",
        event="issue(request_id, qty)",
        guard="qty == balance",
        to_state="Depleted",
        returns="InventoryReceipt(status='accepted', balance=0)",
        permitted_effects=["append_single_movement", "cache_idempotent_receipt"],
    ),
    StateTransitionSpec(
        from_state="InStock",
        event="issue(request_id, qty)",
        guard="qty > balance",
        to_state="InStock",
        returns="InventoryReceipt(status='refused_insufficient_stock')",
        permitted_effects=["no_balance_change", "no_movement_appended"],
    ),
    StateTransitionSpec(
        from_state="Depleted",
        event="restock(request_id, qty)",
        guard="qty > 0",
        to_state="InStock",
        returns="InventoryReceipt(status='accepted', balance=balance+qty)",
        permitted_effects=["append_single_movement", "cache_idempotent_receipt"],
    ),
]


class InventoryMovement(BaseModel):
    """Immutable movement ledger entry."""

    movement_id: str
    request_id: str
    kind: Literal["issue", "restock"]
    quantity: int
    resulting_balance: int


class InventoryReceipt(BaseModel):
    """Deterministic receipt returned for every inventory command (safe on retries)."""

    request_id: str
    status: Literal[
        "accepted",
        "refused_insufficient_stock",
        "refused_invalid_quantity",
        "refused_closed",
    ]
    state: StockState
    balance: int
    movement_id: str | None = None
    replayed_from_cache: bool = False


class InventoryStateMachine:
    """Reference state-machine implementation for the personal inventory exercise.

    Enforces invariants:
    - balance >= 0 at all times.
    - Retrying the same request_id returns the original receipt without duplicating movements.
    - Requests exceeding stock are refused cleanly without mutating state or ledger.
    """

    def __init__(self, item_name: str, initial_balance: int) -> None:
        if initial_balance < 0:
            raise ValueError("initial_balance must be non-negative.")
        self.item_name = item_name
        self.balance = initial_balance
        self.state: StockState = "InStock" if initial_balance > 0 else "Depleted"
        self.movements: list[InventoryMovement] = []
        self._receipts: dict[str, InventoryReceipt] = {}

    def issue(self, request_id: str, quantity: int) -> InventoryReceipt:
        """Issue units idempotently through the state-machine transition handler."""
        if request_id in self._receipts:
            cached = self._receipts[request_id]
            return cached.model_copy(update={"replayed_from_cache": True})

        if self.state == "Closed":
            return InventoryReceipt(
                request_id=request_id,
                status="refused_closed",
                state=self.state,
                balance=self.balance,
            )

        if quantity <= 0:
            return InventoryReceipt(
                request_id=request_id,
                status="refused_invalid_quantity",
                state=self.state,
                balance=self.balance,
            )

        if quantity > self.balance:
            receipt = InventoryReceipt(
                request_id=request_id,
                status="refused_insufficient_stock",
                state=self.state,
                balance=self.balance,
            )
            self._receipts[request_id] = receipt
            return receipt

        self.balance -= quantity
        self.state = "Depleted" if self.balance == 0 else "InStock"
        movement_id = f"mov-{len(self.movements) + 1:04d}"
        self.movements.append(
            InventoryMovement(
                movement_id=movement_id,
                request_id=request_id,
                kind="issue",
                quantity=quantity,
                resulting_balance=self.balance,
            )
        )
        receipt = InventoryReceipt(
            request_id=request_id,
            status="accepted",
            state=self.state,
            balance=self.balance,
            movement_id=movement_id,
        )
        self._receipts[request_id] = receipt
        return receipt

    def restock(self, request_id: str, quantity: int) -> InventoryReceipt:
        """Restock units idempotently through the state-machine transition handler."""
        if request_id in self._receipts:
            cached = self._receipts[request_id]
            return cached.model_copy(update={"replayed_from_cache": True})

        if self.state == "Closed":
            return InventoryReceipt(
                request_id=request_id,
                status="refused_closed",
                state=self.state,
                balance=self.balance,
            )
        if quantity <= 0:
            return InventoryReceipt(
                request_id=request_id,
                status="refused_invalid_quantity",
                state=self.state,
                balance=self.balance,
            )

        self.balance += quantity
        self.state = "InStock"
        movement_id = f"mov-{len(self.movements) + 1:04d}"
        self.movements.append(
            InventoryMovement(
                movement_id=movement_id,
                request_id=request_id,
                kind="restock",
                quantity=quantity,
                resulting_balance=self.balance,
            )
        )
        receipt = InventoryReceipt(
            request_id=request_id,
            status="accepted",
            state=self.state,
            balance=self.balance,
            movement_id=movement_id,
        )
        self._receipts[request_id] = receipt
        return receipt


class InventoryVerificationTrace(BaseModel):
    """Independent verifier report with failing sequence if any invariant is violated."""

    passed: bool
    checks_run: int
    failures: list[str] = Field(default_factory=list)
    final_balance: int
    movement_count: int


def verify_inventory_implementation(
    factory: Callable[[str, int], InventoryStateMachine] = InventoryStateMachine,
) -> InventoryVerificationTrace:
    """Independent frozen acceptance suite from SIRI_STATE_MACHINE_AGENT_IMPLEMENTATION.md."""
    failures: list[str] = []
    machine = factory("solar-inverter-fuse", 3)

    # Step 1: Issue 2 units from stock of 3 -> leaves 1 unit and 1 movement
    r1 = machine.issue("req-001", 2)
    if r1.status != "accepted" or r1.balance != 1 or len(machine.movements) != 1:
        failures.append(f"Step 1 failed: got {r1.model_dump()}, movements={len(machine.movements)}")

    # Step 2: Retry exact same request -> returns original receipt, leaves balance at 1 & 1 movement
    r2 = machine.issue("req-001", 2)
    if (
        r2.status != "accepted"
        or r2.balance != 1
        or r2.movement_id != r1.movement_id
        or len(machine.movements) != 1
    ):
        failures.append(
            f"Step 2 (idempotent retry) failed: got {r2.model_dump()}, "
            f"movements={len(machine.movements)}"
        )

    # Step 3: Fresh request for 2 more -> must be refused, balance stays 1, movements stay 1
    r3 = machine.issue("req-002", 2)
    if (
        r3.status != "refused_insufficient_stock"
        or r3.balance != 1
        or machine.balance != 1
        or len(machine.movements) != 1
    ):
        failures.append(
            f"Step 3 (insufficient stock refusal) failed: got {r3.model_dump()}, "
            f"movements={len(machine.movements)}"
        )

    # Step 4: Issue final 1 unit -> transitions cleanly to Depleted (balance=0)
    r4 = machine.issue("req-003", 1)
    if r4.status != "accepted" or r4.balance != 0 or r4.state != "Depleted":
        failures.append(f"Step 4 (depletion transition) failed: got {r4.model_dump()}")

    return InventoryVerificationTrace(
        passed=len(failures) == 0,
        checks_run=4,
        failures=failures,
        final_balance=machine.balance,
        movement_count=len(machine.movements),
    )
