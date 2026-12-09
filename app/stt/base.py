"""The contract every transcription backend implements.

Two engines sit behind this interface and they work in opposite directions. The
browser engine recognises speech on the client and sends down finished text; the
Whisper engine receives raw audio and does the recognition on the server. The
WebSocket handler should not have to care which it is talking to, so both are
expressed as a session that takes input, emits segments, and can be flushed when
the microphone stops.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(slots=True)
class Segment:
    """One piece of recognised speech on its way to the client.

    ``is_final`` is the important flag. Interim segments are the engine's
    current best guess and are replaced as more audio arrives; they are shown
    live and never written to the database. A final segment is the engine
    committing, and that is what gets stored.
    """

    text: str
    is_final: bool
    language: str | None = None
    duration_ms: int | None = None


class TranscriptionSession(ABC):
    """One microphone sitting, for one connected client."""

    @abstractmethod
    async def push_audio(self, pcm16: bytes) -> list[Segment]:
        """Accept a chunk of 16-bit little-endian mono PCM.

        Returns any segments that chunk completed, which is usually none: an
        engine needs more than one chunk before it has anything to say.
        """

    @abstractmethod
    async def push_text(self, text: str, *, is_final: bool) -> list[Segment]:
        """Accept text a client-side engine has already recognised."""

    @abstractmethod
    async def flush(self) -> list[Segment]:
        """Finish up: transcribe whatever is buffered and return it.

        Called when the user stops recording, so that the tail of the audio is
        not silently dropped.
        """

    async def close(self) -> None:
        """Release anything the session holds. Safe to call more than once."""
        return None


class TranscriptionBackend(ABC):
    """Creates sessions. One instance per process, shared across connections."""

    #: Stored on every row this backend produces.
    name: str = "base"

    #: True when clients should stream audio rather than text.
    expects_audio: bool = False

    @abstractmethod
    def create_session(self, *, language: str | None = None) -> TranscriptionSession: ...

    async def warmup(self) -> None:
        """Do any expensive setup before the first request.

        Loading a speech model takes seconds; doing it at startup rather than on
        the first utterance keeps the first recording from looking broken.
        """
        return None
