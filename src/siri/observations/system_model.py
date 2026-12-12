"""System-model measurement binding, mediator residuals & coupled-measurement guards (Spec 1.1 §6A).

Implements T26, T27, and T28 of SIRI Learning from Outcomes v1.1:
- T26 (`check_measurement_binding`): Exact 9-fixture Appendix J binding check catching wrong
  system instance, missing/displaced physical site or specimen (`oil_sump` vs `coolant_outlet`,
  `serum` vs `urine`), lapsed installation (`valid_from <= time < valid_until`), late availability
  (`time <= available <= cutoff`), and shared/missing root provenance while preserving raw data.
- T27 (`evaluate_mediator_residuals`): Computes overall residual r_overall and conditional-on-
  mediator residual r_conditional (e.g. oil pressure conditioned on oil temperature), preserving
  both the original safety event and any concurrent fault unexplained by the thermal path.
- T28 (`audit_coupled_sparse_measurements`): Prevents double-counting derived/coupled metrics
  (e.g. hydration-sensitive bioimpedance body-fat % that depends on weight), flags unknown onset
  across sparse lab intervals, and separates circulating concentration from production vs loss.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

BindingStatus = Literal["matched", "unmatched", "ineligible", "dependent_or_unknown"]


class MeasurementBindingTarget(BaseModel):
    """Expected system-model binding target for a specific physical component or specimen."""

    instance_id: str
    quantity: str
    site: str
    unit: str
    method: str


class BoundMeasurementRecord(BaseModel):
    """Raw measurement carrying installation validity interval, availability, and root lineage."""

    record_id: str
    instance_id: str
    quantity: str
    site: str
    unit: str
    method: str
    valid_from: float
    time: float
    valid_until: float
    available: float
    roots: list[str] = Field(default_factory=list)
    value: float | None = None


class BindingCheckResult(BaseModel):
    """Outcome of strict system-model binding check preserving the raw measurement."""

    record_id: str
    status: BindingStatus
    raw_preserved: bool = True
    reason: str = ""


def check_measurement_binding(
    *,
    record: BoundMeasurementRecord,
    expected: MeasurementBindingTarget,
    cutoff: float,
    used_roots: set[str],
) -> BindingCheckResult:
    """Strict Section 6A / Appendix J measurement binding check (T26)."""
    checks = (
        ("instance_id", record.instance_id, expected.instance_id),
        ("quantity", record.quantity, expected.quantity),
        ("site", record.site, expected.site),
        ("unit", record.unit, expected.unit),
        ("method", record.method, expected.method),
    )
    for field_name, got, want in checks:
        if not got or got != want:
            return BindingCheckResult(
                record_id=record.record_id,
                status="unmatched",
                raw_preserved=True,
                reason=f"Binding mismatch on {field_name}: got '{got}', expected '{want}'.",
            )

    if not (record.valid_from <= record.time < record.valid_until):
        return BindingCheckResult(
            record_id=record.record_id,
            status="ineligible",
            raw_preserved=True,
            reason=(
                f"Observation time {record.time} outside active installation window "
                f"[{record.valid_from}, {record.valid_until})."
            ),
        )
    if not (record.time <= record.available <= cutoff):
        return BindingCheckResult(
            record_id=record.record_id,
            status="ineligible",
            raw_preserved=True,
            reason=(
                f"Availability {record.available} violates time ({record.time}) <= available "
                f"<= cutoff ({cutoff})."
            ),
        )

    if not record.roots or used_roots.intersection(record.roots):
        return BindingCheckResult(
            record_id=record.record_id,
            status="dependent_or_unknown",
            raw_preserved=True,
            reason="Missing root provenance or root already counted in current inference.",
        )

    return BindingCheckResult(
        record_id=record.record_id,
        status="matched",
        raw_preserved=True,
        reason="Exact instance, site, unit, method, validity window, and independent root matched.",
    )


class ConditionalMediatorResult(BaseModel):
    """Paired overall vs conditional-on-mediator residual analysis (Example 1 Car / T27)."""

    observed_value: float
    expected_healthy_overall: float
    expected_conditional_on_mediator: float
    conditional_interval: tuple[float, float]
    r_overall: float
    r_conditional: float
    mediator_in_supported_range: bool
    absolute_limit_violated: bool
    explained_by_mediator_path: bool
    retain_additional_fault_hypothesis: bool
    summary: str


def evaluate_mediator_residuals(
    *,
    observed_value: float,
    expected_healthy_overall: float,
    expected_conditional_on_mediator: float,
    conditional_interval: tuple[float, float],
    mediator_value: float,
    supported_mediator_range: tuple[float, float],
    absolute_min_safe_value: float | None = None,
) -> ConditionalMediatorResult:
    """Compute r_overall & r_conditional without erasing absolute limits or concurrent faults."""
    r_overall = round(observed_value - expected_healthy_overall, 6)
    r_cond = round(observed_value - expected_conditional_on_mediator, 6)
    in_range = supported_mediator_range[0] <= mediator_value <= supported_mediator_range[1]
    abs_violated = absolute_min_safe_value is not None and observed_value < absolute_min_safe_value
    in_cond_interval = conditional_interval[0] <= observed_value <= conditional_interval[1]

    explained_by_mediator = in_range and in_cond_interval
    retain_additional = (not in_range) or (not in_cond_interval)

    if not in_range:
        summary = (
            "Mediator lies outside validated model range; conditional prediction unsupported — "
            "retain primary & additional fault hypotheses."
        )
    elif explained_by_mediator:
        summary = (
            f"Overall deviation ({r_overall:+.2f}) falls within conditional mediator interval "
            f"{conditional_interval} (r_conditional={r_cond:+.2f}); investigate upstream "
            "mediator cause while preserving original limit event."
        )
    else:
        summary = (
            f"Unexplained conditional residual ({r_cond:+.2f}) outside {conditional_interval}; "
            "retain separate concurrent component/measurement fault alongside mediator path."
        )

    return ConditionalMediatorResult(
        observed_value=observed_value,
        expected_healthy_overall=expected_healthy_overall,
        expected_conditional_on_mediator=expected_conditional_on_mediator,
        conditional_interval=conditional_interval,
        r_overall=r_overall,
        r_conditional=r_cond,
        mediator_in_supported_range=in_range,
        absolute_limit_violated=abs_violated,
        explained_by_mediator_path=explained_by_mediator,
        retain_additional_fault_hypothesis=retain_additional,
        summary=summary,
    )


class CoupledMeasurementInput(BaseModel):
    """Measurement node with optional upstream dependency & timestamp for T28 auditing."""

    measurement_id: str
    quantity: str
    site: str
    value: float
    unit: str
    observed_day: float
    depends_on_measurement_ids: list[str] = Field(default_factory=list)
    hydration_sensitive: bool = False


class CoupledBiometricAudit(BaseModel):
    """Audit preventing double-counting, naive fluid subtraction, and false onset interpolation."""

    independent_measurement_ids: list[str]
    coupled_derived_ids: list[str]
    double_count_prevented: bool
    onset_unknown_quantities: list[str]
    unresolved_competing_routes: list[str]
    naive_subtraction_prohibited: bool
    summary: str


def audit_coupled_sparse_measurements(
    measurements: Sequence[CoupledMeasurementInput],
    *,
    max_interpolation_gap_days: float = 14.0,
    urinary_loss_measured: bool = False,
    liver_synthesis_measured: bool = False,
    cardiac_congestion_measured: bool = False,
) -> CoupledBiometricAudit:
    """Audit coupled & sparse measurements per Section 6A Example 2 / T28."""
    by_qty: dict[str, list[CoupledMeasurementInput]] = {}
    independent_ids: list[str] = []
    coupled_ids: list[str] = []
    hydration_flag = False

    for m in measurements:
        by_qty.setdefault(m.quantity, []).append(m)
        if m.depends_on_measurement_ids:
            coupled_ids.append(m.measurement_id)
        else:
            independent_ids.append(m.measurement_id)
        if m.hydration_sensitive:
            hydration_flag = True

    onset_unknown: list[str] = []
    for qty, rows in by_qty.items():
        if len(rows) >= 2:
            days = sorted(r.observed_day for r in rows)
            if any(
                (b - a) > max_interpolation_gap_days for a, b in zip(days, days[1:], strict=False)
            ):
                onset_unknown.append(qty)

    unresolved_routes: list[str] = []
    if not urinary_loss_measured:
        unresolved_routes.append("urinary_protein_loss")
    if not liver_synthesis_measured:
        unresolved_routes.append("hepatic_protein_synthesis")
    if not cardiac_congestion_measured:
        unresolved_routes.append("cardiac_venous_congestion")

    return CoupledBiometricAudit(
        independent_measurement_ids=sorted(independent_ids),
        coupled_derived_ids=sorted(coupled_ids),
        double_count_prevented=bool(coupled_ids),
        onset_unknown_quantities=sorted(onset_unknown),
        unresolved_competing_routes=unresolved_routes,
        naive_subtraction_prohibited=hydration_flag,
        summary=(
            f"Separated {len(independent_ids)} direct readings from {len(coupled_ids)} "
            f"coupled/derived metrics; unknown onset for {onset_unknown or ['none']}; "
            f"unresolved routes={unresolved_routes}."
        ),
    )
