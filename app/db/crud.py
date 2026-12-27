"""Database operations on transcripts.

Kept apart from the HTTP layer so that the WebSocket handler and the REST
endpoints write rows the same way, and so the rules about derived fields live in
exactly one place.
"""

import json

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.schemas import TranscriptCreate, TranscriptUpdate
from app.core.text import count_words, detect_language
from app.db.models import LectureNote, Transcript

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
    """Delete every transcript from one recording sitting, and its notes.
    Returns the number of transcripts removed."""
    rows = list(db.execute(select(Transcript).where(Transcript.session_id == session_id)).scalars())
    for row in rows:
        db.delete(row)
    # Notes written from a sitting that no longer exists would describe
    # nothing, so they go with it.
    db.execute(delete(LectureNote).where(LectureNote.session_id == session_id))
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


# ─────────────────────────────── sessions & notes ───────────────────────────


def list_sessions(db: Session, *, limit: int = 20) -> list[dict]:
    """Recording sittings, newest first, with whether each has notes yet."""
    grouped = db.execute(
        select(
            Transcript.session_id,
            func.min(Transcript.created_at).label("started_at"),
            func.max(Transcript.created_at).label("ended_at"),
            func.count().label("lines"),
            func.coalesce(func.sum(Transcript.word_count), 0).label("words"),
            func.min(Transcript.id).label("first_id"),
        )
        .where(Transcript.session_id.is_not(None))
        .group_by(Transcript.session_id)
        .order_by(func.max(Transcript.created_at).desc())
        .limit(limit)
    ).all()
    if not grouped:
        return []

    ids = [g.session_id for g in grouped]
    first_lines = dict(
        db.execute(
            select(Transcript.id, Transcript.text).where(
                Transcript.id.in_([g.first_id for g in grouped])
            )
        ).all()
    )
    notes = {
        n.session_id: n
        for n in db.execute(select(LectureNote).where(LectureNote.session_id.in_(ids))).scalars()
    }

    out = []
    for g in grouped:
        note = notes.get(g.session_id)
        preview = first_lines.get(g.first_id, "")
        out.append(
            {
                "session_id": g.session_id,
                "started_at": g.started_at,
                "ended_at": g.ended_at,
                "lines": g.lines,
                "words": int(g.words),
                "preview": preview[:120],
                "has_notes": note is not None,
                "notes_title": note.title if note else None,
                "notes_stale": bool(note and note.source_lines != g.lines),
            }
        )
    return out


def session_transcript(db: Session, session_id: str) -> tuple[str, int]:
    """The whole sitting as one text, in the order it was spoken, and the
    number of lines it was built from. Empty text when the session is unknown."""
    lines = list(
        db.execute(
            select(Transcript.text)
            .where(Transcript.session_id == session_id)
            .order_by(Transcript.created_at, Transcript.id)
        ).scalars()
    )
    return "\n".join(lines), len(lines)


def get_note(db: Session, session_id: str) -> LectureNote | None:
    return db.execute(
        select(LectureNote).where(LectureNote.session_id == session_id)
    ).scalar_one_or_none()


def save_note(
    db: Session,
    *,
    session_id: str,
    title: str,
    summary: str,
    notes: str,
    key_terms: list[str],
    model: str,
    source_lines: int,
) -> LectureNote:
    """Write the notes for a session, replacing any earlier ones."""
    row = get_note(db, session_id)
    if row is None:
        row = LectureNote(session_id=session_id)
        db.add(row)
    row.title = title
    row.summary = summary
    row.notes = notes
    row.key_terms = json.dumps(key_terms, ensure_ascii=False)
    row.model = model
    row.source_lines = source_lines
    db.commit()
    db.refresh(row)
    return row


def delete_note(db: Session, session_id: str) -> bool:
    row = get_note(db, session_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def note_as_dict(row: LectureNote) -> dict:
    try:
        terms = json.loads(row.key_terms or "[]")
    except ValueError:
        terms = []
    return {
        "session_id": row.session_id,
        "title": row.title,
        "summary": row.summary,
        "notes": row.notes,
        "key_terms": terms if isinstance(terms, list) else [],
        "model": row.model,
        "source_lines": row.source_lines,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
