"""State-machine-driven 8-agent software development lifecycle and inventory exercise."""

from siri.dev_agents.inventory_exercise import (
    INVENTORY_STATE_MACHINE_SPEC,
    InventoryMovement,
    InventoryReceipt,
    InventoryStateMachine,
    InventoryVerificationTrace,
    verify_inventory_implementation,
)
from siri.dev_agents.lifecycle import DevLifecycleController
from siri.dev_agents.schema import (
    AgentAssignment,
    AgentEvaluationMetrics,
    AgentResult,
    AgentRole,
    DevState,
    StateTransitionSpec,
)

__all__ = [
    "AgentAssignment",
    "AgentEvaluationMetrics",
    "AgentResult",
    "AgentRole",
    "DevLifecycleController",
    "DevState",
    "INVENTORY_STATE_MACHINE_SPEC",
    "InventoryMovement",
    "InventoryReceipt",
    "InventoryStateMachine",
    "InventoryVerificationTrace",
    "StateTransitionSpec",
    "verify_inventory_implementation",
]
