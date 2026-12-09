"""REST endpoints for transcripts."""

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.schemas import (
    EngineInfo,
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
