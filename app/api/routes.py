"""REST endpoints for transcripts."""

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.schemas import (
    EngineInfo,
    LectureNoteRead,
    SessionList,
    SessionSummary,
    TextAnalysis,
    TextRun,
    TranscriptCreate,
    TranscriptPage,
    TranscriptRead,
    TranscriptStats,
    TranscriptUpdate,
)
from app.core.config import Settings, get_settings
from app.db import crud
from app.db.session import get_db
from app.notes.writer import NotesError, write_notes

router = APIRouter(prefix="/api")


@router.get("/engine", response_model=EngineInfo, tags=["engine"])
def engine_info(settings: Settings = Depends(get_settings)) -> EngineInfo:
    """Tell the client which transcription backend is live.

    The browser checks this on load to decide whether to run recognition itself
    and send text, or capture PCM and send audio frames.
    """
    if settings.stt_backend == "whisper":
        return EngineInfo(
            backend="whisper",
            sends_audio=True,
            sample_rate=settings.audio_sample_rate,
            chunk_seconds=settings.whisper_chunk_seconds,
            model=settings.whisper_model,
        )
    return EngineInfo(
        backend="browser",
        sends_audio=False,
        sample_rate=settings.audio_sample_rate,
    )


@router.get("/analyse", response_model=TextAnalysis, tags=["engine"])
def analyse(text: str = Query(..., min_length=1, max_length=2000)) -> TextAnalysis:
    """Label a line without storing it.

    The page uses this for its worked example, so the demonstration runs the
    same code as the transcripts rather than a second copy of it on the
    client. Useful on its own for checking how a sentence would be labelled.
    """
    from app.core.text import count_words, detect_language
    from app.core.translit import borrowing_share, segment

    return TextAnalysis(
        text=text,
        language=detect_language(text),
        word_count=count_words(text),
        borrowing_share=round(borrowing_share(text), 4),
        segments=[TextRun(**run) for run in segment(text)],
    )


@router.get("/transcripts", response_model=TranscriptPage, tags=["transcripts"])
def list_transcripts(
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    search: str | None = Query(None, max_length=200),
    language: str | None = Query(None, max_length=32),
    session_id: str | None = Query(None, max_length=64),
    sort_by: str = Query("created_at"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
) -> TranscriptPage:
    if sort_by not in crud.SORTABLE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"sort_by must be one of {sorted(crud.SORTABLE)}",
        )

    items, total = crud.list_transcripts(
        db,
        limit=limit,
        offset=offset,
        search=search,
        language=language,
        session_id=session_id,
        sort_by=sort_by,
        descending=(order == "desc"),
    )
    return TranscriptPage(
        items=[TranscriptRead.model_validate(i) for i in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/transcripts/stats", response_model=TranscriptStats, tags=["transcripts"])
def transcript_stats(db: Session = Depends(get_db)) -> TranscriptStats:
    return TranscriptStats(**crud.stats(db))


@router.get("/transcripts/{transcript_id}", response_model=TranscriptRead, tags=["transcripts"])
def get_transcript(transcript_id: int, db: Session = Depends(get_db)) -> TranscriptRead:
    row = crud.get_transcript(db, transcript_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="transcript not found")
    return TranscriptRead.model_validate(row)


@router.post(
    "/transcripts",
    response_model=TranscriptRead,
    status_code=status.HTTP_201_CREATED,
    tags=["transcripts"],
)
def create_transcript(
    payload: TranscriptCreate, db: Session = Depends(get_db)
) -> TranscriptRead:
    row = crud.create_transcript(db, payload)
    return TranscriptRead.model_validate(row)


@router.patch("/transcripts/{transcript_id}", response_model=TranscriptRead, tags=["transcripts"])
def update_transcript(
    transcript_id: int, payload: TranscriptUpdate, db: Session = Depends(get_db)
) -> TranscriptRead:
    row = crud.update_transcript(db, transcript_id, payload)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="transcript not found")
    return TranscriptRead.model_validate(row)


@router.delete(
    "/transcripts/{transcript_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["transcripts"],
)
def delete_transcript(transcript_id: int, db: Session = Depends(get_db)) -> Response:
    if not crud.delete_transcript(db, transcript_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="transcript not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/sessions/{session_id}", tags=["transcripts"])
def delete_session(session_id: str, db: Session = Depends(get_db)) -> dict:
    deleted = crud.delete_session(db, session_id)
    if deleted == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")
    return {"session_id": session_id, "deleted": deleted}


# ─────────────────────────────── lecture notes ──────────────────────────────


@router.get("/sessions", response_model=SessionList, tags=["notes"])
def list_sessions(
    db: Session = Depends(get_db),
    limit: int = Query(20, ge=1, le=100),
    settings: Settings = Depends(get_settings),
) -> SessionList:
    """Recent recording sittings, each marked with whether it has notes.

    ``notes_enabled`` lets the page hide the notes buttons on a server with no
    model configured, instead of offering something that will only fail.
    """
    return SessionList(
        items=[SessionSummary(**s) for s in crud.list_sessions(db, limit=limit)],
        notes_enabled=settings.notes_enabled,
    )


@router.get("/sessions/{session_id}/notes", response_model=LectureNoteRead, tags=["notes"])
def get_notes(session_id: str, db: Session = Depends(get_db)) -> LectureNoteRead:
    row = crud.get_note(db, session_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no notes for this session")
    return LectureNoteRead(**crud.note_as_dict(row))


@router.post("/sessions/{session_id}/notes", response_model=LectureNoteRead, tags=["notes"])
def make_notes(
    session_id: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LectureNoteRead:
    """Write study notes for a sitting, replacing any earlier notes for it.

    A plain ``def`` on purpose: the model call blocks for several seconds, and
    FastAPI runs sync endpoints in a worker thread, so it does not hold up the
    event loop that the live transcription socket runs on.
    """
    if not settings.notes_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Notes are turned off: set LLM_API_KEY on the server to enable them.",
        )

    text, lines = crud.session_transcript(db, session_id)
    if lines == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")
    if len(text.split()) < 20:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="This recording is too short to make notes from. Record at least a few sentences.",
        )

    try:
        written = write_notes(text, settings)
    except NotesError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    row = crud.save_note(
        db,
        session_id=session_id,
        title=written.title,
        summary=written.summary,
        notes=written.notes,
        key_terms=written.key_terms,
        model=written.model,
        source_lines=lines,
    )
    return LectureNoteRead(**crud.note_as_dict(row))


@router.delete(
    "/sessions/{session_id}/notes",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["notes"],
)
def delete_notes(session_id: str, db: Session = Depends(get_db)) -> Response:
    if not crud.delete_note(db, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no notes for this session")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
