"""Configuration settings for SIRI experimental harness."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def normalize_database_url(url: str) -> str:
    """Normalize PostgreSQL URLs (e.g., Railway's postgres://) for SQLAlchemy 2 + psycopg."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://") and "+psycopg" not in url and "+psycopg2" not in url:
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class SiriSettings(BaseSettings):
    """Runtime configuration loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_prefix="SIRI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(default="sqlite:///data/siri.db")
    ollama_base_url: str = Field(default="http://127.0.0.1:11434")
    openai_compat_base_url: str = Field(default="http://127.0.0.1:8080/v1")
    openai_compat_api_key: str = Field(default="local-no-key-required")
    relay_urls: str = Field(default="")
    pwa_url: str = Field(default="")
    nostr_relays: str = Field(
        default="wss://relay.damus.io,wss://nos.lol,wss://relay.primal.net"
    )
    artifacts_dir: Path = Field(default=Path("artifacts"))
    benchmarks_dir: Path = Field(default=Path("benchmarks"))
    configs_dir: Path = Field(default=Path("configs"))

    def resolved_database_url(self) -> str:
        """Prefer explicit SIRI_DATABASE_URL, falling back to Railway's DATABASE_URL."""
        raw = os.environ.get("SIRI_DATABASE_URL") or os.environ.get("DATABASE_URL")
        url = raw if raw else self.database_url
        return normalize_database_url(url)

    def parsed_relay_urls(self) -> list[str]:
        """Return ordered list of interchangeable community relay base URLs."""
        return [u.strip().rstrip("/") for u in self.relay_urls.split(",") if u.strip()]

    def parsed_nostr_relays(self) -> list[str]:
        """Return ordered list of public/community WSS Nostr relay URLs."""
        return [u.strip() for u in self.nostr_relays.split(",") if u.strip()]


def get_settings() -> SiriSettings:
    """Create a fresh settings instance reflecting the current environment."""
    return SiriSettings()
