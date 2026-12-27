"""Request and response shapes for the HTTP API."""

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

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


class TextRun(BaseModel):
    """One stretch of a transcript that reads as a single script."""

    text: str
    kind: str = Field(
        description=(
            "devanagari, latin, english-in-devanagari, another script name, "
            "or plain for anything with no letters in it"
        )
    )
    english: str | None = Field(
        default=None,
        description="For a borrowing, the English word it appears to be.",
    )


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

    @computed_field
    @property
    def segments(self) -> list[TextRun]:
        """The line split into runs the client can colour.

        Derived on read rather than stored. The client could split on Unicode
        blocks itself, and did, but it cannot know that "वांट" is the English
        *want* without shipping the lexicon too — and two copies of a lexicon
        drift. The server decides; the client draws.
        """
        from app.core.translit import segment

        return [TextRun(**run) for run in segment(self.text)]

    @field_validator("created_at", "updated_at")
    @classmethod
    def always_aware(cls, value: datetime) -> datetime:
        """Guarantee the timestamp leaves here carrying its offset.

        Timestamps are written in UTC, but SQLite has no timezone type and
        hands them back naive. Serialised without an offset, a browser reads
        them as local time, so every row in the dashboard showed the wrong
        hour — by five and a half hours in India, by nothing at all in London,
        which is exactly the kind of bug that survives review.

        Postgres returns them aware already and is left alone.
        """
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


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


class TextAnalysis(BaseModel):
    """What the server makes of a line, without storing it."""

    text: str
    language: str
    word_count: int
    borrowing_share: float = Field(
        description="Share of words that look like English written in Devanagari."
    )
    segments: list[TextRun]


def _aware(value: datetime) -> datetime:
    """Same fix as ``TranscriptRead.always_aware``: SQLite hands back naive
    UTC timestamps, which a browser would read as local time."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class SessionSummary(BaseModel):
    """One recording sitting as the notes panel lists it."""

    session_id: str
    started_at: datetime
    ended_at: datetime
    lines: int
    words: int
    preview: str = Field(description="The opening of the first line, for recognising the sitting.")
    has_notes: bool
    notes_title: str | None = None
    notes_stale: bool = Field(
        default=False,
        description="True when lines were added or removed after the notes were written.",
    )

    @field_validator("started_at", "ended_at")
    @classmethod
    def always_aware(cls, value: datetime) -> datetime:
        return _aware(value)


class SessionList(BaseModel):
    items: list[SessionSummary]
    notes_enabled: bool


class LectureNoteRead(BaseModel):
    session_id: str
    title: str
    summary: str
    notes: str
    key_terms: list[str]
    model: str
    source_lines: int
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def always_aware(cls, value: datetime) -> datetime:
        return _aware(value)
