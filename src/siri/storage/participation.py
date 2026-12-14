"""Additive, node-local verification journal. Never stores private keys."""

from typing import Any

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from siri.storage.models import Base


class PrincipalPin(Base):
    __tablename__ = "participation_pins"
    actor: Mapped[str] = mapped_column(String(160), primary_key=True)
    public: Mapped[str] = mapped_column(String(64), unique=True)
    controller: Mapped[str] = mapped_column(String(160))
    origin: Mapped[str] = mapped_column(String(160))
    witness_scope: Mapped[str] = mapped_column(String(160))
    active: Mapped[bool] = mapped_column(default=True)


class Observation(Base):
    __tablename__ = "participation_observations"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    claim: Mapped[str] = mapped_column(String(64), index=True)
    envelope: Mapped[dict[str, Any]] = mapped_column(JSON)


class Admission(Base):
    __tablename__ = "participation_admissions"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    intent: Mapped[dict[str, Any]] = mapped_column(JSON)
    observations: Mapped[list[str]] = mapped_column(JSON)
    assessed: Mapped[int]
    profiles: Mapped[dict[str, Any]] = mapped_column(JSON)


class Outcome(Base):
    __tablename__ = "participation_outcomes"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor: Mapped[str] = mapped_column(String(160), index=True)
    context: Mapped[str] = mapped_column(String(160))
    reference: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(32))
    previous: Mapped[str] = mapped_column(String(64), unique=True)


class Domain(Base):
    __tablename__ = "participation_domain"
    slot: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))


class OutcomeSource(Base):
    """A source may substantiate corrections but cannot inflate a track record."""

    __tablename__ = "participation_outcome_sources"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    reference: Mapped[str] = mapped_column(String(64))


class Agreement(Base):
    """Seller consent bound to a negotiated debit by the terms digest."""

    __tablename__ = "participation_agreements"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    envelope: Mapped[dict[str, Any]] = mapped_column(JSON)


class Directive(Base):
    """Signed governance and qualification events. Prior revisions remain inspectable."""

    __tablename__ = "participation_directives"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    stream: Mapped[str] = mapped_column(String(64), index=True)
    previous: Mapped[str] = mapped_column(String(64), unique=True)
    body: Mapped[dict[str, Any]] = mapped_column(JSON)
    signatures: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    recorded: Mapped[int]


class AuthorityHead(Base):
    __tablename__ = "participation_authority_heads"
    stream: Mapped[str] = mapped_column(String(64), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64))


class Reservation(Base):
    """An enrollment can rotate its keys but cannot transfer its identifiers."""

    __tablename__ = "participation_identifiers"
    tag: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor: Mapped[str] = mapped_column(String(160))


class LocalSecret(Base):
    __tablename__ = "participation_selection"
    slot: Mapped[int] = mapped_column(primary_key=True)
    seed: Mapped[str] = mapped_column(String(64))


class ObservationTime(Base):
    __tablename__ = "participation_observed_at"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    received: Mapped[int]
    objection: Mapped[str | None] = mapped_column(String(64), index=True)


class DeviceRisk(Base):
    __tablename__ = "participation_device_risk"
    public: Mapped[str] = mapped_column(String(64), primary_key=True)
    window: Mapped[int]
    commands: Mapped[int]
    suspended: Mapped[bool]
    reason: Mapped[str] = mapped_column(String(160))


class WitnessUse(Base):
    __tablename__ = "participation_witness_uses"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    party: Mapped[str] = mapped_column(String(160), index=True)
    witness: Mapped[str] = mapped_column(String(160), index=True)
    recorded: Mapped[int]


class DecisionIndex(Base):
    __tablename__ = "participation_decision_index"
    terms: Mapped[str] = mapped_column(String(64), primary_key=True)
    admission: Mapped[str] = mapped_column(String(64))
