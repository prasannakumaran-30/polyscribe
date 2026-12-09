"""Request and response shapes for the HTTP API."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import get_settings

_MAX_CHARS = get_settings().max_transcript_chars


class TranscriptBase(BaseModel):
    text: str = Field(..., min_length=1, max_length=_MAX_CHARS)
    language: str | None = Field(
        default=None,
        max_length=32,
        description=(
            "Script make-up of the text: devanagari, latin, mixed, and so on. "
            "Derived from the text itself when omitted, which is the usual case."
        ),
    )
    locale: str | None = Field(
        default=None,
        max_length=32,
        description="BCP-47 tag the engine was listening with, such as hi-IN.",
    )
    source: str = Field(default="browser", max_length=32)
    session_id: str | None = Field(default=None, max_length=64)
    duration_ms: int | None = Field(default=None, ge=0, le=86_400_000)

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("text must contain something other than whitespace")
        return cleaned

    @field_validator("source")
    @classmethod
    def known_source(cls, v: str) -> str:
        allowed = {"browser", "whisper", "manual", "import"}
        if v not in allowed:
            raise ValueError(f"source must be one of {sorted(allowed)}")
        return v


class TranscriptCreate(TranscriptBase):
    pass


class TranscriptUpdate(BaseModel):
    """Every field optional: this backs a PATCH, so an absent field means
    "leave it alone" and is distinct from an explicit null."""

    text: str | None = Field(default=None, min_length=1, max_length=_MAX_CHARS)
    language: str | None = Field(default=None, max_length=32)
    locale: str | None = Field(default=None, max_length=32)
    session_id: str | None = Field(default=None, max_length=64)
    duration_ms: int | None = Field(default=None, ge=0, le=86_400_000)

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("text must contain something other than whitespace")
        return cleaned


class TranscriptRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    text: str
    language: str
    locale: str | None
    source: str
    session_id: str | None
    duration_ms: int | None
    word_count: int
    created_at: datetime
    updated_at: datetime


class TranscriptPage(BaseModel):
    """A page of results plus the total, so the dashboard can show counts
    without a second round trip."""

    items: list[TranscriptRead]
    total: int
    limit: int
    offset: int


class TranscriptStats(BaseModel):
    total_transcripts: int
    total_words: int
    sessions: int
    by_language: dict[str, int]


class EngineInfo(BaseModel):
    """What the client needs to know before it opens a socket: which backend is
    running, and therefore whether it should send text or audio."""

    backend: str
    sends_audio: bool
    sample_rate: int
    chunk_seconds: float | None = None
    model: str | None = None
