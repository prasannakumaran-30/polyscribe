"""SQLAlchemy models."""

from datetime import datetime, timezone

from sqlalchemy import DateTime, Index, Integer, String, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Transcript(Base):
    """One finalized stretch of speech.

    A recording session normally produces several of these: the engine settles
    on a phrase, that phrase is written down, and the next one starts. Grouping
    them by ``session_id`` keeps the dashboard able to show a sitting as a whole
    while still letting a single phrase be corrected or deleted on its own.
    """

    __tablename__ = "transcripts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    text: Mapped[str] = mapped_column(Text, nullable=False)

    # What the text actually contains, derived from its characters:
    # "devanagari", "latin", "mixed", and so on. This is the queryable fact and
    # the one the dashboard reports on, because "did this line mix scripts" is
    # the question this application exists to answer.
    language: Mapped[str] = mapped_column(String(32), nullable=False, default="und")

    # The BCP-47 tag the engine was listening with ("hi-IN", "en-IN"). A setting
    # of the recording, not a property of the text, which is why it is stored
    # separately: a session set to hi-IN routinely produces lines that are
    # entirely English, and conflating the two would hide exactly that.
    locale: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # Which engine produced this: "browser" or "whisper". Worth storing, because
    # the two disagree often enough that knowing the provenance of a line
    # matters when you are judging quality.
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="browser")

    # Groups the segments of one recording sitting. Null for rows typed or
    # imported by hand through the API.
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Wall-clock length of the audio behind this text, when the client reports
    # it. Null when unknown rather than zero, which would read as "instant".
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Denormalised so the dashboard can sort and total without re-splitting
    # every row. Kept in step by the service layer, never set by clients.
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
    )

    __table_args__ = (
        Index("ix_transcripts_created_at", "created_at"),
        Index("ix_transcripts_session_id", "session_id"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        preview = self.text[:30] + "..." if len(self.text) > 30 else self.text
        return f"<Transcript id={self.id} lang={self.language} text={preview!r}>"


class LectureNote(Base):
    """Study notes written by an LLM from one recording sitting.

    One row per session: generating again replaces the notes rather than
    piling up versions, because a student wants the current notes for a
    lecture, not a history of drafts. Linked to transcripts by ``session_id``
    rather than a foreign key, since transcripts are grouped by that string
    and there is no sessions table to point at.
    """

    __tablename__ = "lecture_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)

    # Markdown, so headings and bullet lists survive storage and render as-is.
    notes: Mapped[str] = mapped_column(Text, nullable=False)

    # Stored as a JSON array in a text column so the same schema works on
    # SQLite and Postgres without a dialect-specific type.
    key_terms: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    # Which model wrote this, so notes from a weaker model can be told apart.
    model: Mapped[str] = mapped_column(String(100), nullable=False)

    # How many transcript lines went in. If the session grows afterwards, the
    # dashboard can tell the notes are out of date.
    source_lines: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
    )

    __table_args__ = (Index("ix_lecture_notes_created_at", "created_at"),)
