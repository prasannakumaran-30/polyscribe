"""Self-hosted transcription with a Whisper model, via faster-whisper.

This is the open-source path the assignment asks about. Nothing leaves the
server: the browser streams raw PCM up the socket and the model runs in this
process.

Two honest limitations, since they shape the design:

* Whisper is not a streaming model. It transcribes a window of audio at a time,
  so "real-time" here means a couple of seconds behind the speaker rather than
  word-by-word. The session below hides that as well as it can by emitting
  interim results from a growing buffer and committing a final segment when the
  speaker pauses.
* Whisper decodes one language per window. On a sentence that switches between
  Hindi and English mid-phrase it tends to commit to one and transliterate the
  rest, which is exactly the case this application cares about. Running it with
  ``language=None`` lets it decide per window, which handles switching between
  sentences well and within a sentence only passably.

The browser backend is better at code-mixing; this one is better at not
depending on anyone else's service. Which matters more is a deployment choice,
which is why both are here.
"""

import asyncio
import logging

from app.core.config import get_settings
from app.core.text import detect_language
from app.stt.audio import (
    BYTES_PER_SAMPLE,
    duration_seconds,
    is_silent,
    to_float32_list,
)
from app.stt.base import Segment, TranscriptionBackend, TranscriptionSession

logger = logging.getLogger(__name__)

#: A pause at least this long is treated as the end of a phrase.
_SILENCE_TO_FINALIZE = 0.7

#: Never let the buffer grow past this without committing, so that someone who
#: talks without pausing still sees their words written down.
_MAX_BUFFER_SECONDS = 20.0


class WhisperSession(TranscriptionSession):
    def __init__(self, model, *, sample_rate: int, chunk_seconds: float, language: str | None):
        self._model = model
        self._sample_rate = sample_rate
        self._chunk_seconds = chunk_seconds
        self._language = language

        self._buffer = bytearray()
        self._silence_seconds = 0.0
        self._seconds_since_transcribe = 0.0
        self._last_interim = ""

    async def push_text(self, text: str, *, is_final: bool) -> list[Segment]:
        raise RuntimeError(
            "the whisper backend expects audio frames, not text; check /api/engine "
            "before streaming"
        )

    async def push_audio(self, pcm16: bytes) -> list[Segment]:
        if not pcm16:
            return []

        self._buffer.extend(pcm16)
        chunk_duration = duration_seconds(pcm16, self._sample_rate)
        self._seconds_since_transcribe += chunk_duration

        if is_silent(pcm16):
            self._silence_seconds += chunk_duration
        else:
            self._silence_seconds = 0.0

        buffered = duration_seconds(bytes(self._buffer), self._sample_rate)

        # The speaker paused, or has gone on long enough that waiting for a pause
        # is no longer reasonable. Commit what we have.
        speaker_paused = self._silence_seconds >= _SILENCE_TO_FINALIZE
        buffer_full = buffered >= _MAX_BUFFER_SECONDS
        if (speaker_paused or buffer_full) and self._has_speech(buffered):
            return await self._finalize()

        # Mid-phrase: re-transcribe the growing buffer so the user sees progress.
        # The speech guard matters as much here as on the finalize path; without
        # it a microphone left open in a quiet room decodes silence every couple
        # of seconds and Whisper answers with invented words.
        if self._seconds_since_transcribe >= self._chunk_seconds and self._has_speech(buffered):
            self._seconds_since_transcribe = 0.0
            text = await self._transcribe(bytes(self._buffer))
            if text and text != self._last_interim:
                self._last_interim = text
                return [Segment(text=text, is_final=False)]

        return []

    async def flush(self) -> list[Segment]:
        buffered = duration_seconds(bytes(self._buffer), self._sample_rate)
        if not self._has_speech(buffered):
            self._reset()
            return []
        return await self._finalize()

    async def close(self) -> None:
        self._reset()

    def _has_speech(self, buffered_seconds: float) -> bool:
        """Is there enough audio here to be worth running the model on?

        Below about a third of a second Whisper reliably hallucinates a few
        words out of silence, so a short buffer is dropped rather than decoded.
        """
        if buffered_seconds < 0.35:
            return False
        return not is_silent(bytes(self._buffer))

    async def _finalize(self) -> list[Segment]:
        audio = bytes(self._buffer)
        duration_ms = int(duration_seconds(audio, self._sample_rate) * 1000)
        self._reset()

        text = await self._transcribe(audio)
        if not text:
            return []
        return [
            Segment(
                text=text,
                is_final=True,
                # Derived from the decoded text rather than taken from the
                # locale the model was pointed at, for the same reason as in the
                # browser backend: the two disagree often and the text wins.
                language=detect_language(text),
                duration_ms=duration_ms,
            )
        ]

    def _reset(self) -> None:
        self._buffer.clear()
        self._silence_seconds = 0.0
        self._seconds_since_transcribe = 0.0
        self._last_interim = ""

    async def _transcribe(self, pcm16: bytes) -> str:
        if len(pcm16) < BYTES_PER_SAMPLE:
            return ""
        # faster-whisper blocks, and blocking the event loop would stall every
        # other connection in the process.
        return await asyncio.to_thread(self._transcribe_blocking, pcm16)

    @staticmethod
    def _as_model_audio(pcm16: bytes):
        """Convert PCM to whatever the model wants, preferring a numpy array.

        faster-whisper depends on numpy, so any installation that can really
        transcribe has it. The fallback exists for the tests, which drive this
        class against a stub model and should not have to install a numerical
        stack to check that buffering and segmentation behave.
        """
        samples = to_float32_list(pcm16)
        try:
            import numpy as np
        except ImportError:
            return samples
        return np.asarray(samples, dtype=np.float32)

    def _transcribe_blocking(self, pcm16: bytes) -> str:
        audio = self._as_model_audio(pcm16)
        try:
            segments, _info = self._model.transcribe(
                audio,
                language=self._language,
                vad_filter=True,
                beam_size=1,
                condition_on_previous_text=False,
            )
            return " ".join(s.text.strip() for s in segments).strip()
        except Exception:
            # One failed window should not take the socket down with it; the
            # next chunk usually succeeds.
            logger.exception("whisper transcription failed")
            return ""


class WhisperBackend(TranscriptionBackend):
    name = "whisper"
    expects_audio = True

    def __init__(self) -> None:
        settings = get_settings()
        self._settings = settings
        self._model = None

    async def warmup(self) -> None:
        await asyncio.to_thread(self._load_model)

    def _load_model(self):
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise RuntimeError(
                "STT_BACKEND=whisper needs the optional dependencies: "
                "pip install -r requirements-whisper.txt"
            ) from exc

        logger.info("loading whisper model %s", self._settings.whisper_model)
        self._model = WhisperModel(
            self._settings.whisper_model,
            device=self._settings.whisper_device,
            compute_type=self._settings.whisper_compute_type,
        )
        return self._model

    def create_session(self, *, language: str | None = None) -> TranscriptionSession:
        model = self._load_model()
        # Whisper wants a bare language code; the browser sends BCP-47 tags.
        short = language.split("-")[0] if language else None
        return WhisperSession(
            model,
            sample_rate=self._settings.audio_sample_rate,
            chunk_seconds=self._settings.whisper_chunk_seconds,
            language=short,
        )
