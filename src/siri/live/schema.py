"""Version 1 of the local observation protocol."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    TypeAdapter,
    field_validator,
    model_validator,
)

from siri.observations.units import resolve_unit

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")]
Text = Annotated[str, Field(min_length=1, max_length=2048)]
Scalar = StrictBool | StrictInt | StrictFloat | Annotated[str, Field(max_length=256)] | None


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)

    source: Name
    session: Name
    sequence: StrictInt = Field(ge=0, le=2**53 - 1)


class Observation(Envelope):
    at: AwareDatetime | None = None

    @field_validator("at")
    @classmethod
    def utc(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value else None


class BlockRef(BaseModel):
    """Link back to the immutable SignalBlock held by the originating adapter."""

    model_config = ConfigDict(extra="forbid")
    record_id: str = Field(min_length=1, max_length=256)
    digest: str = Field(pattern="^[0-9a-f]{64}$")


class Sensor(Observation):
    kind: Literal["sensor"]
    unit: str = Field(min_length=1, max_length=24)
    value: StrictFloat | None = Field(ge=-1e100, le=1e100)
    quality: Literal["ok", "missing", "degraded"] = "ok"
    block_ref: BlockRef | None = None

    @model_validator(mode="after")
    def validate_reading(self) -> Self:
        resolve_unit(self.unit)
        if (self.value is None) != (self.quality == "missing"):
            raise ValueError("Only a missing sample must have a null value.")
        return self


class Note(Observation):
    kind: Literal["text"]
    text: Text
    reply_to: StrictInt | None = Field(default=None, gt=0, le=2**63 - 1)


class EventLabel(Observation):
    """A human report about one immutable observation. Never a verified outcome."""

    kind: Literal["label"]
    target: StrictInt = Field(gt=0, le=2**53 - 1)
    replaces: StrictInt | None = Field(default=None, gt=0, le=2**53 - 1)
    label: str = Field(min_length=1, max_length=160)
    certainty: Literal["Observed", "Unsure", "Retracted"]


class Event(Observation):
    kind: Literal["event"]
    name: Name
    fields: dict[Name, Scalar] = Field(default_factory=dict, max_length=16)


class Question(Envelope):
    kind: Literal["question"]
    text: Text


class Audio(Observation):
    """One bounded chunk of mono, signed little-endian 16-bit audio."""

    kind: Literal["audio"]
    sample_rate: Literal[16000]
    pcm16: str = Field(min_length=1, max_length=256000, repr=False)
    transcribe: StrictBool = False


class Video(Observation):
    """One sampled RGB frame, packed row-major, without a file container."""

    kind: Literal["video"]
    width: StrictInt = Field(ge=16, le=640)
    height: StrictInt = Field(ge=16, le=360)
    rgb24: str = Field(min_length=1, max_length=921600, repr=False)
    recognize: StrictBool = False


MediaPacket = Annotated[Audio | Video, Field(discriminator="kind")]
decode_media = TypeAdapter(MediaPacket)


class MediaEvidence(Observation):
    """Only non-reconstructive metadata is eligible for the durable journal."""

    kind: Literal["audio", "video"]
    sha256: str
    format: str
    recognition_requested: bool


LiveInput = Annotated[Sensor | Event | Note | EventLabel, Field(discriminator="kind")]
decode_observation = TypeAdapter(LiveInput)


class Receipt(BaseModel):
    status: Literal["accepted", "duplicate_idempotent", "quarantined_conflict", "quarantined_late"]
    cursor: int
