"""Versioned canonical unit registry and uncertainty-preserving unit conversion.

Fixes Defect 3 from SIRI Temporal State Estimation Spec 1.0 (Section 2):
- Converts both measured value and symmetric uncertainty by the exact physical scale factor
  (e.g. 1.15 +/- 0.03 mL -> 0.00115 +/- 0.00003 L).
- Rejects unknown units and physical dimension mismatches before scoring.
- Applies the conservative threshold rule (L > theta -> met, U < theta -> not_met, touching
  or straddling bounds -> unresolved in v1).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from siri.observations.schema import OutcomeStatus

UNIT_REGISTRY_VERSION = "1.0"


@dataclass(frozen=True)
class UnitDefinition:
    """Linear affine conversion to canonical SI-aligned base unit for a physical dimension."""

    canonical_symbol: str
    dimension: str
    scale_to_base: float
    offset_to_base: float = 0.0


# Canonical unit registry keyed by normalized symbol
_UNIT_DEFS: dict[str, UnitDefinition] = {
    # Volume (base: L)
    "L": UnitDefinition("L", "volume", 1.0),
    "l": UnitDefinition("L", "volume", 1.0),
    "mL": UnitDefinition("mL", "volume", 1e-3),
    "ml": UnitDefinition("mL", "volume", 1e-3),
    "uL": UnitDefinition("uL", "volume", 1e-6),
    "m3": UnitDefinition("m3", "volume", 1000.0),
    # Flow rate (base: L/s)
    "L/s": UnitDefinition("L/s", "volume_flow", 1.0),
    "L/min": UnitDefinition("L/min", "volume_flow", 1.0 / 60.0),
    "mL/s": UnitDefinition("mL/s", "volume_flow", 1e-3),
    # Time (base: s)
    "s": UnitDefinition("s", "time", 1.0),
    "ms": UnitDefinition("ms", "time", 1e-3),
    "us": UnitDefinition("us", "time", 1e-6),
    "min": UnitDefinition("min", "time", 60.0),
    "hr": UnitDefinition("hr", "time", 3600.0),
    # Frequency (base: Hz)
    "Hz": UnitDefinition("Hz", "frequency", 1.0),
    "kHz": UnitDefinition("kHz", "frequency", 1e3),
    # Pressure (base: Pa)
    "Pa": UnitDefinition("Pa", "pressure", 1.0),
    "kPa": UnitDefinition("kPa", "pressure", 1e3),
    "bar": UnitDefinition("bar", "pressure", 1e5),
    # Acceleration (base: m/s2)
    "m/s2": UnitDefinition("m/s2", "acceleration", 1.0),
    "g": UnitDefinition("g", "acceleration", 9.80665),
    # Device motion, position and environmental readings
    "m": UnitDefinition("m", "length", 1.0),
    "cm": UnitDefinition("cm", "length", 0.01),
    "m/s": UnitDefinition("m/s", "speed", 1.0),
    "deg": UnitDefinition("deg", "angle", math.pi / 180),
    "rad": UnitDefinition("rad", "angle", 1.0),
    "deg/s": UnitDefinition("deg/s", "angular_velocity", math.pi / 180),
    "rad/s": UnitDefinition("rad/s", "angular_velocity", 1.0),
    "uT": UnitDefinition("uT", "magnetic_flux_density", 1e-6),
    "%": UnitDefinition("%", "dimensionless", 0.01),
    "bpm": UnitDefinition("bpm", "frequency", 1.0 / 60),
    "hPa": UnitDefinition("hPa", "pressure", 100.0),
    # Temperature (base: K)
    "K": UnitDefinition("K", "temperature", 1.0, 0.0),
    "C": UnitDefinition("C", "temperature", 1.0, 273.15),
    "degC": UnitDefinition("C", "temperature", 1.0, 273.15),
    # Illuminance / Concentration / Power / Energy / Electrical / Dimensionless
    "lux": UnitDefinition("lux", "illuminance", 1.0),
    "ppm": UnitDefinition("ppm", "concentration", 1.0),
    "W": UnitDefinition("W", "power", 1.0),
    "kW": UnitDefinition("kW", "power", 1e3),
    "Wh": UnitDefinition("Wh", "energy", 3600.0),
    "kWh": UnitDefinition("kWh", "energy", 3.6e6),
    "J": UnitDefinition("J", "energy", 1.0),
    "A": UnitDefinition("A", "current", 1.0),
    "mA": UnitDefinition("mA", "current", 1e-3),
    "V": UnitDefinition("V", "voltage", 1.0),
    "dB": UnitDefinition("dB", "sound_level", 1.0),
    "1": UnitDefinition("1", "dimensionless", 1.0),
    "count": UnitDefinition("count", "dimensionless", 1.0),
}


def resolve_unit(unit: str) -> UnitDefinition:
    """Look up a registered unit symbol or raise ValueError."""
    cleaned = unit.strip()
    if cleaned not in _UNIT_DEFS:
        raise ValueError(f"Unsupported unit '{unit}' in unit registry v{UNIT_REGISTRY_VERSION}.")
    return _UNIT_DEFS[cleaned]


def convert_measurement(
    *,
    value: float,
    uncertainty: float,
    from_unit: str,
    to_unit: str,
) -> tuple[float, float]:
    """Convert value and non-negative uncertainty from from_unit to to_unit."""
    if not math.isfinite(value) or not math.isfinite(uncertainty) or uncertainty < 0.0:
        raise ValueError(
            f"Measurement value ({value}) and uncertainty ({uncertainty}) must be finite "
            "with uncertainty >= 0."
        )
    src = resolve_unit(from_unit)
    dst = resolve_unit(to_unit)
    if src.dimension != dst.dimension:
        raise ValueError(
            f"Unit dimension mismatch: cannot convert '{from_unit}' ({src.dimension}) "
            f"to '{to_unit}' ({dst.dimension})."
        )
    base_val = value * src.scale_to_base + src.offset_to_base
    converted_val = (base_val - dst.offset_to_base) / dst.scale_to_base
    converted_unc = uncertainty * (src.scale_to_base / dst.scale_to_base)
    return converted_val, converted_unc


def evaluate_conservative_threshold(
    *,
    measured_value: float,
    uncertainty: float,
    measured_unit: str,
    threshold_value: float,
    threshold_unit: str,
    rule_version: Literal["v1_strict_bound", "v2_inclusive_bound"] = "v1_strict_bound",
) -> tuple[OutcomeStatus, float, float]:
    """Convert to threshold_unit and apply conservative interval threshold rule.

    In v1_strict_bound (default):
      - L > threshold -> 'met'
      - U < threshold -> 'not_met'
      - L <= threshold <= U (touching or straddling) -> 'unresolved'
    """
    conv_val, conv_unc = convert_measurement(
        value=measured_value,
        uncertainty=uncertainty,
        from_unit=measured_unit,
        to_unit=threshold_unit,
    )
    low = conv_val - conv_unc
    high = conv_val + conv_unc
    if rule_version == "v2_inclusive_bound":
        if low >= threshold_value:
            return "met", conv_val, conv_unc
        if high < threshold_value:
            return "not_met", conv_val, conv_unc
        return "unresolved", conv_val, conv_unc

    if low > threshold_value:
        return "met", conv_val, conv_unc
    if high < threshold_value:
        return "not_met", conv_val, conv_unc
    return "unresolved", conv_val, conv_unc
