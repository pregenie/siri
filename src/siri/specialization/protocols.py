"""Versioned epistemic protocol definitions for control and specialized baselines."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel

from siri.provenance import sha256_bytes


class ProtocolSpec(BaseModel):
    """Immutable system protocol definition with content hash."""

    name: str
    version: str
    role: str
    attribute: str | None = None
    description: str = ""
    system_prompt: str
    sha256: str
    source_path: str


def load_protocol(path: Path) -> ProtocolSpec:
    """Load and hash a YAML protocol definition."""
    raw = path.read_bytes()
    data = yaml.safe_load(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Protocol file {path} must contain a YAML mapping.")
    return ProtocolSpec(
        name=str(data["name"]),
        version=str(data.get("version", "1.0")),
        role=str(data.get("role", "control")),
        attribute=data.get("attribute"),
        description=str(data.get("description", "")),
        system_prompt=str(data["system_prompt"]).strip(),
        sha256=sha256_bytes(raw),
        source_path=str(path),
    )
