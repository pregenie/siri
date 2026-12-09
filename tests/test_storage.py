"""Tests for SQLAlchemy storage (SQLite + PostgreSQL URL normalization) and approvals."""

from __future__ import annotations

from pathlib import Path

from siri.config import normalize_database_url
from siri.storage.repository import SiriRepository


def test_normalize_railway_postgres_urls() -> None:
    assert normalize_database_url("postgres://u:p@host:5432/db") == (
        "postgresql+psycopg://u:p@host:5432/db"
    )
    assert normalize_database_url("postgresql://u:p@host:5432/db") == (
        "postgresql+psycopg://u:p@host:5432/db"
    )
    assert normalize_database_url("sqlite:///data/siri.db") == "sqlite:///data/siri.db"


def test_repository_seed_and_lineage(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    repo = SiriRepository(db_url)
    inserted = repo.seed_models_from_yaml(Path("configs/models.yaml"))
    assert inserted >= 3
    # Idempotent second seed
    assert repo.seed_models_from_yaml(Path("configs/models.yaml")) == 0

    models = {m.model_id: m for m in repo.list_models()}
    assert models["gemma4-e2b-control"].role == "control"
    assert models["gemma4-12b-control"].role == "control"
    assert models["qwen4-35b-a3b-control"].role == "control"
    assert models["gemma4-e2b-truth-proto"].parent_model_id == "gemma4-e2b-control"
    assert models["gemma4-e2b-truth-proto"].maturity_status == "proposed"
