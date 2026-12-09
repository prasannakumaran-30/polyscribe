"""The live transcription WebSocket.

Protocol, client to server:

    {"type": "start", "language": "hi-IN", "session_id": "<optional>"}
    {"type": "text", "text": "...", "is_final": false}   # browser backend
    <binary frame>                                        # whisper backend: PCM16 mono
    {"type": "stop"}

Protocol, server to client:

    {"type": "ready",   "backend": "...", "sends_audio": false, "session_id": "..."}
    {"type": "interim", "text": "..."}
    {"type": "final",   "transcript": {<the saved row>}}
    {"type": "error",   "message": "...", "fatal": false}
    {"type": "closed",  "saved": 3}

Interim messages are the engine thinking out loud and are never stored. A final
message means a row exists, and it carries that row so the dashboard can prepend
it without refetching.
"""

import json
import logging
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.schemas import TranscriptRead
from app.core.translit import segment as split_runs
from app.db import crud
from app.db.session import SessionLocal
from app.stt import Segment, get_backend

logger = logging.getLogger(__name__)

router = APIRouter()

#: Refuse oversized text frames rather than letting a client fill memory.
_MAX_TEXT_FRAME = 32_000

#: Same idea for audio: roughly a second of 16 kHz 16-bit mono is 32 kB, so this
#: leaves generous headroom while still bounding a single frame.
_MAX_AUDIO_FRAME = 1_000_000


def _persist(
    segment: Segment, *, source: str, session_id: str, locale: str | None
) -> TranscriptRead:
    """Write one finalized segment.

    Opens its own short-lived session rather than holding one for the life of the
    socket, which could be many minutes of mostly idle time.
    """
    db = SessionLocal()
    try:
        row = crud.record_segment(
            db,
            text=segment.text,
            source=source,
            session_id=session_id,
            language=segment.language,
            locale=locale,
            duration_ms=segment.duration_ms,
        )
        return TranscriptRead.model_validate(row)
    finally:
        db.close()


@router.websocket("/ws/transcribe")
async def transcribe(websocket: WebSocket) -> None:
    await websocket.accept()

    backend = get_backend()
    session_id = uuid.uuid4().hex
    language: str | None = None
    session = None
    saved = 0

    async def emit(segments: list[Segment]) -> None:
        nonlocal saved
        for segment in segments:
            if not segment.is_final:
                # Interim text is coloured by the same analysis as a stored
                # row, so a phrase does not change colour the moment it is
                # committed.
                await websocket.send_text(
                    json.dumps(
                        {
                            "type": "interim",
                            "text": segment.text,
                            "segments": split_runs(segment.text),
                        }
                    )
                )
                continue
            row = _persist(
                segment, source=backend.name, session_id=session_id, locale=language
            )
            saved += 1
            await websocket.send_text(
                json.dumps(
                    {"type": "final", "transcript": json.loads(row.model_dump_json())}
                )
            )

    async def commit_tail() -> None:
        """Store whatever the engine had buffered when the connection ended.

        Reached when the user closes the tab or the network drops rather than
        sending "stop". Nothing can be sent back at this point, so the segments
        are written and not announced.
        """
        if session is None:
            return
        try:
            for segment in await session.flush():
                if segment.is_final:
                    _persist(
                        segment, source=backend.name, session_id=session_id, locale=language
                    )
        except Exception:
            logger.exception("failed to flush session after disconnect")

    try:
        while True:
            message = await websocket.receive()

            # Starlette reports a client-side close as a message rather than an
            # exception, so this is the ordinary disconnect path and it has to
            # commit the tail just as the exception handler below does.
            if message["type"] == "websocket.disconnect":
                await commit_tail()
                break

            # ---- binary: audio for a server-side engine ----------------------
            if (payload := message.get("bytes")) is not None:
                if not backend.expects_audio:
                    await websocket.send_text(
                        json.dumps(
                            {
                                "type": "error",
                                "message": "this server transcribes in the browser; send text frames",
                                "fatal": True,
                            }
                        )
                    )
                    break
                if len(payload) > _MAX_AUDIO_FRAME:
                    await websocket.send_text(
                        json.dumps(
                            {"type": "error", "message": "audio frame too large", "fatal": False}
                        )
                    )
                    continue
                if session is None:
                    session = backend.create_session(language=language)
                await emit(await session.push_audio(payload))
                continue

            # ---- text: control messages and client-side recognition ----------
            raw = message.get("text")
            if raw is None:
                continue
            if len(raw) > _MAX_TEXT_FRAME:
                await websocket.send_text(
                    json.dumps({"type": "error", "message": "frame too large", "fatal": False})
                )
                continue

            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_text(
                    json.dumps({"type": "error", "message": "expected JSON", "fatal": False})
                )
                continue
            if not isinstance(data, dict):
                await websocket.send_text(
                    json.dumps({"type": "error", "message": "expected an object", "fatal": False})
                )
                continue

            kind = data.get("type")

            if kind == "start":
                requested = data.get("language")
                if isinstance(requested, str) and 0 < len(requested) <= 32:
                    language = requested
                supplied = data.get("session_id")
                if isinstance(supplied, str) and 0 < len(supplied) <= 64:
                    session_id = supplied
                session = backend.create_session(language=language)
                await websocket.send_text(
                    json.dumps(
                        {
                            "type": "ready",
                            "backend": backend.name,
                            "sends_audio": backend.expects_audio,
                            "session_id": session_id,
                        }
                    )
                )
                continue

            if kind == "text":
                if backend.expects_audio:
                    await websocket.send_text(
                        json.dumps(
                            {
                                "type": "error",
                                "message": "this server transcribes audio; send binary frames",
                                "fatal": True,
                            }
                        )
                    )
                    break
                text = data.get("text")
                if not isinstance(text, str):
                    await websocket.send_text(
                        json.dumps(
                            {"type": "error", "message": "text must be a string", "fatal": False}
                        )
                    )
                    continue
                if session is None:
                    session = backend.create_session(language=language)
                await emit(await session.push_text(text, is_final=bool(data.get("is_final"))))
                continue

            if kind == "stop":
                if session is not None:
                    await emit(await session.flush())
                await websocket.send_text(json.dumps({"type": "closed", "saved": saved}))
                break

            await websocket.send_text(
                json.dumps(
                    {"type": "error", "message": f"unknown message type {kind!r}", "fatal": False}
                )
            )

    except WebSocketDisconnect:
        await commit_tail()
    except Exception:
        logger.exception("transcription socket failed")
        try:
            await websocket.send_text(
                json.dumps({"type": "error", "message": "internal error", "fatal": True})
            )
        except Exception:
            pass
    finally:
        if session is not None:
            try:
                await session.close()
            except Exception:
                logger.exception("failed to close transcription session")
