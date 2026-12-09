"""Database operations on transcripts.

Kept apart from the HTTP layer so that the WebSocket handler and the REST
endpoints write rows the same way, and so the rules about derived fields live in
exactly one place.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.schemas import TranscriptCreate, TranscriptUpdate
from app.core.text import count_words, detect_language
from app.db.models import Transcript

# Columns a client is allowed to order by, mapped to the real column. An
# allow-list rather than string interpolation, so a query parameter can never
# reach the SQL.
SORTABLE = {
    "created_at": Transcript.created_at,
    "updated_at": Transcript.updated_at,
    "word_count": Transcript.word_count,
    "id": Transcript.id,
}


def create_transcript(db: Session, payload: TranscriptCreate) -> Transcript:
    row = Transcript(
        text=payload.text,
        language=payload.language or detect_language(payload.text),
        locale=payload.locale,
        source=payload.source,
        session_id=payload.session_id,
        duration_ms=payload.duration_ms,
        word_count=count_words(payload.text),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def record_segment(
    db: Session,
    *,
    text: str,
    source: str,
    session_id: str | None,
    language: str | None = None,
    locale: str | None = None,
    duration_ms: int | None = None,
) -> Transcript:
    """Persist a finalized segment arriving over the socket.

    Separate from ``create_transcript`` because the socket already holds plain
    values and has no Pydantic model to hand over.
    """
    row = Transcript(
        text=text.strip(),
        language=language or detect_language(text),
        locale=locale,
        source=source,
        session_id=session_id,
        duration_ms=duration_ms,
        word_count=count_words(text),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_transcript(db: Session, transcript_id: int) -> Transcript | None:
    return db.get(Transcript, transcript_id)


def list_transcripts(
    db: Session,
    *,
    limit: int = 50,
    offset: int = 0,
    search: str | None = None,
    language: str | None = None,
    session_id: str | None = None,
    sort_by: str = "created_at",
    descending: bool = True,
) -> tuple[list[Transcript], int]:
    """Return one page of transcripts and the total matching the same filters."""
    filters = []
    if search:
        filters.append(Transcript.text.ilike(f"%{search}%"))
    if language:
        filters.append(Transcript.language == language)
    if session_id:
        filters.append(Transcript.session_id == session_id)

    column = SORTABLE.get(sort_by, Transcript.created_at)
    order = column.desc() if descending else column.asc()

    page_stmt = select(Transcript).where(*filters).order_by(order).limit(limit).offset(offset)
    count_stmt = select(func.count()).select_from(Transcript).where(*filters)

    items = list(db.execute(page_stmt).scalars())
    total = db.execute(count_stmt).scalar_one()
    return items, total


def update_transcript(
    db: Session, transcript_id: int, payload: TranscriptUpdate
) -> Transcript | None:
    row = db.get(Transcript, transcript_id)
    if row is None:
        return None

    # exclude_unset keeps a PATCH honest: a field the caller did not mention is
    # untouched, while one sent explicitly as null is cleared.
    changes = payload.model_dump(exclude_unset=True)

    if "text" in changes and changes["text"] is not None:
        row.text = changes["text"]
        row.word_count = count_words(changes["text"])
        # An edit that was not accompanied by an explicit language keeps the
        # label honest by re-deriving it from the new text.
        if "language" not in changes:
            row.language = detect_language(row.text)

    for field in ("language", "locale", "session_id", "duration_ms"):
        if field in changes:
            setattr(row, field, changes[field])

    db.commit()
    db.refresh(row)
    return row


def delete_transcript(db: Session, transcript_id: int) -> bool:
    row = db.get(Transcript, transcript_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def delete_session(db: Session, session_id: str) -> int:
    """Delete every transcript from one recording sitting. Returns the count."""
    rows = list(db.execute(select(Transcript).where(Transcript.session_id == session_id)).scalars())
    for row in rows:
        db.delete(row)
    db.commit()
    return len(rows)


def stats(db: Session) -> dict:
    total = db.execute(select(func.count()).select_from(Transcript)).scalar_one()
    words = db.execute(select(func.coalesce(func.sum(Transcript.word_count), 0))).scalar_one()
    sessions = db.execute(
        select(func.count(func.distinct(Transcript.session_id))).where(
            Transcript.session_id.is_not(None)
        )
    ).scalar_one()
    by_language_rows = db.execute(
        select(Transcript.language, func.count()).group_by(Transcript.language)
    ).all()
    return {
        "total_transcripts": total,
        "total_words": int(words),
        "sessions": sessions,
        "by_language": {lang: count for lang, count in by_language_rows},
    }
