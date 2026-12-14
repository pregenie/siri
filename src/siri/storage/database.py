"""Database engine and session management for SQLite and PostgreSQL."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from siri.config import normalize_database_url
from siri.storage import participation  # noqa: F401  (register additive journal tables)
from siri.storage.models import Base


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    """Create parent directory for file-backed SQLite URLs if needed."""
    prefix = "sqlite:///"
    if database_url.startswith(prefix) and not database_url.startswith("sqlite:///:memory:"):
        raw_path = database_url[len(prefix) :]
        if raw_path:
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine tuned for either SQLite or PostgreSQL."""
    normalized = normalize_database_url(database_url)
    _ensure_sqlite_parent_dir(normalized)
    if normalized.startswith("sqlite"):
        return create_engine(normalized, future=True)
    return create_engine(normalized, future=True, pool_pre_ping=True)


def init_db(database_url: str) -> Engine:
    """Initialize all SIRI tables and return the engine."""
    engine = create_db_engine(database_url)
    Base.metadata.create_all(engine)
    return engine


def create_session_factory(database_url: str) -> sessionmaker[Session]:
    """Return a configured SQLAlchemy session factory."""
    engine = init_db(database_url)
    return sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
