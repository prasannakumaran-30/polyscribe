"""Transcription backend selection."""

from functools import lru_cache

from app.core.config import get_settings
from app.stt.base import Segment, TranscriptionBackend, TranscriptionSession

__all__ = ["Segment", "TranscriptionBackend", "TranscriptionSession", "get_backend"]


@lru_cache
def get_backend() -> TranscriptionBackend:
    """Return the configured backend, built once per process.

    Whisper is imported inside the branch so that running the default browser
    backend never needs the heavy optional dependencies installed.
    """
    name = get_settings().stt_backend
    if name == "whisper":
        from app.stt.whisper import WhisperBackend

        return WhisperBackend()

    from app.stt.browser import BrowserBackend

    return BrowserBackend()
