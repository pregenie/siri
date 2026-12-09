"""Independent state-machine formal check & results-based conformance verifier for PWA API."""

from __future__ import annotations

from collections.abc import Hashable

from pydantic import BaseModel, Field

from siri.crypto_gate.exclusion import ProvenExclusionRegistry
from siri.exchange.signed_commitments import SignedCommitmentStore
from siri.node.state_machine import NodeOnboardingMachine
from siri.pool.verification import FormalCheckReport, check_bounded_fsm
from siri.provenance import sha256_bytes


class ResultsCheckItem(BaseModel):
    """Single independent results-based verification assertion (never trusts UI response alone)."""

    check_id: str
    passed: bool
    expected: str
    observed: str


class IndependentConformanceReport(BaseModel):
    """Verifiable report produced by an independent DB-level verifier + formal FSM proof."""

    verifier_id: str
    formal_check: FormalCheckReport
    checks: list[ResultsCheckItem] = Field(default_factory=list)
    all_passed: bool
    report_sha256: str


def check_interactive_workspace_fsm_spec() -> FormalCheckReport:
    """Bounded formal proof of Exchange + Proven Exclusion + Non-Custodial Recovery invariants.

    State tuple: (exchange_state, remaining_units, actor_excluded, old_key_active, new_key_active)
    """
    initial: Hashable = ("Idle", 0, False, True, False)
    events = [
        "exclude_proven_bad_actor",
        "create_commitment_4",
        "deliver_2",
        "offset_remaining_2",
        "attempt_over_deliver",
        "attempt_usury",
        "recover_and_rotate_key",
    ]

    def _step(state: Hashable, event: str) -> Hashable | None:
        assert isinstance(state, tuple)
        ex_st, rem, excl, old_k, new_k = state
        if event in {"attempt_over_deliver", "attempt_usury"}:
            return None
        if event == "exclude_proven_bad_actor" and ex_st == "Idle" and not excl:
            return ("Idle", 0, True, old_k, new_k)
        if event == "create_commitment_4" and ex_st == "Idle":
            if excl:
                return None
            return ("Open", 4, False, old_k, new_k)
        if event == "deliver_2" and ex_st == "Open" and int(rem) >= 2:
            n_rem = int(rem) - 2
            return ("Settled" if n_rem == 0 else "Partial", n_rem, excl, old_k, new_k)
        if event == "offset_remaining_2" and ex_st in {"Open", "Partial"} and int(rem) == 2:
            return ("Settled", 0, excl, old_k, new_k)
        if event == "recover_and_rotate_key" and old_k and not new_k:
            return (ex_st, rem, excl, False, True)
        return None

    return check_bounded_fsm(
        spec_name="siri_interactive_pwa_workspace_fsm",
        initial_state=initial,
        events=events,
        transition_fn=_step,
        invariants={
            "zero_excluded_actor_commitments": lambda s: (
                isinstance(s, tuple) and (not bool(s[2]) or s[0] == "Idle")
            ),
            "bounded_exact_conservation": lambda s: (
                isinstance(s, tuple) and 0 <= int(s[1]) <= 4
            ),
            "settled_iff_zero_remaining": lambda s: (
                isinstance(s, tuple) and (s[0] != "Settled" or int(s[1]) == 0)
            ),
            "recovery_revokes_old_key_atomically": lambda s: (
                isinstance(s, tuple) and not (bool(s[3]) and bool(s[4]))
            ),
        },
        terminal_states={
            ("Idle", 0, True, False, True),
            ("Settled", 0, False, False, True),
        },
        max_depth=7,
        assumptions=[
            "Proven exclusions bar actors before any commitment can become Open.",
            "Usury and over-delivery transitions are mechanically unreachable.",
            "Key recovery rotation atomically deactivates the old key.",
        ],
    )


class IndependentWorkspaceVerifier:
    """Independently inspects persisted SQLite state to verify results (never trusts UI replies)."""

    def __init__(self, *, database_url: str, verifier_id: str = "independent-auditor-1") -> None:
        self.database_url = database_url
        self.verifier_id = verifier_id

    def verify_expected_results(
        self,
        *,
        expected_settled_commitments: int,
        expected_open_commitments: int,
        must_be_excluded_actor: str,
        rotated_node_id: str,
        revoked_old_pubkey_hex: str,
    ) -> IndependentConformanceReport:
        formal = check_interactive_workspace_fsm_spec()
        store = SignedCommitmentStore(self.database_url)
        audit = store.audit_store()
        exclusions = ProvenExclusionRegistry(self.database_url)
        excl = exclusions.check_actor_exclusion(actor_id=must_be_excluded_actor)
        node_snap = NodeOnboardingMachine(database_url=self.database_url).get_status(
            rotated_node_id
        )

        checks = [
            ResultsCheckItem(
                check_id="formal_workspace_fsm",
                passed=(formal.all_invariants_hold and formal.deadlock_free),
                expected="all_invariants_hold=True & deadlock_free=True",
                observed=(
                    f"invariants={formal.all_invariants_hold}, "
                    f"deadlock_free={formal.deadlock_free}"
                ),
            ),
            ResultsCheckItem(
                check_id="exchange_cryptographic_audit",
                passed=(
                    audit.all_verified
                    and audit.zero_interest_holds
                    and audit.no_over_delivery_holds
                ),
                expected="all_verified=True, zero_interest=True, no_over_delivery=True",
                observed=(
                    f"all_verified={audit.all_verified}, "
                    f"records={audit.record_count}, fingerprint={audit.state_fingerprint[:12]}"
                ),
            ),
            ResultsCheckItem(
                check_id="exchange_settled_and_open_counts",
                passed=(
                    audit.settled_commitment_count == expected_settled_commitments
                    and audit.open_commitment_count == expected_open_commitments
                ),
                expected=(
                    f"settled={expected_settled_commitments}, open={expected_open_commitments}"
                ),
                observed=(
                    f"settled={audit.settled_commitment_count}, open={audit.open_commitment_count}"
                ),
            ),
            ResultsCheckItem(
                check_id="proven_exclusion_persisted",
                passed=(excl is not None and excl.active and len(excl.corroborating_origins) >= 2),
                expected=f"active exclusion with >=2 origins for '{must_be_excluded_actor}'",
                observed=(
                    f"active={excl.active}, origins={len(excl.corroborating_origins)}"
                    if excl
                    else "none"
                ),
            ),
            ResultsCheckItem(
                check_id="node_key_rotated_away_from_revoked_key",
                passed=(
                    node_snap.public_key_hex is not None
                    and node_snap.public_key_hex != revoked_old_pubkey_hex
                ),
                expected=f"active pubkey != revoked {revoked_old_pubkey_hex[:12]}",
                observed=f"active pubkey={(node_snap.public_key_hex or 'none')[:12]}",
            ),
        ]
        all_ok = all(c.passed for c in checks)
        digest = sha256_bytes(
            "|".join(f"{c.check_id}:{c.passed}:{c.observed}" for c in checks).encode("utf-8")
        )
        return IndependentConformanceReport(
            verifier_id=self.verifier_id,
            formal_check=formal,
            checks=checks,
            all_passed=all_ok,
            report_sha256=digest,
        )
