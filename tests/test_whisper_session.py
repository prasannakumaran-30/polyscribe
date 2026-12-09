"""Tests for the Whisper session's buffering and segmentation.

The model itself is stubbed. What is worth testing here is not Whisper's
accuracy but the logic wrapped around it: when a phrase is considered finished,
when a buffer is too short to be worth decoding, and that a model blowing up on
one window does not take the session down.
"""

import math
import struct

import pytest

from app.stt.whisper import WhisperSession

SAMPLE_RATE = 16000

pytestmark = pytest.mark.asyncio


def tone(seconds: float, amplitude: int = 8000) -> bytes:
    """Speech-level audio of a given length."""
    n = int(SAMPLE_RATE * seconds)
    return struct.pack(
        f"<{n}h",
        *[int(amplitude * math.sin(2 * math.pi * i / 40)) for i in range(n)],
    )


def quiet(seconds: float) -> bytes:
    """Room-noise-level audio, below the silence threshold."""
    n = int(SAMPLE_RATE * seconds)
    return struct.pack(f"<{n}h", *[(30 if i % 2 else -25) for i in range(n)])


class StubSegment:
    def __init__(self, text: str) -> None:
        self.text = text


class StubModel:
    """Stands in for faster-whisper's WhisperModel."""

    def __init__(self, text: str = "transcribed text") -> None:
        self.text = text
        self.calls = 0
        self.raise_on_call: int | None = None

    def transcribe(self, audio, **kwargs):
        self.calls += 1
        if self.raise_on_call is not None and self.calls == self.raise_on_call:
            raise RuntimeError("model exploded")
        self.kwargs = kwargs
        return [StubSegment(self.text)], {"language": "hi"}


def make_session(model=None, chunk_seconds=2.0, language=None) -> WhisperSession:
    return WhisperSession(
        model or StubModel(),
        sample_rate=SAMPLE_RATE,
        chunk_seconds=chunk_seconds,
        language=language,
    )


class TestSegmentation:
    async def test_speech_then_a_pause_produces_a_final_segment(self):
        session = make_session()
        assert await session.push_audio(tone(1.0)) == []

        # A pause longer than the finalize threshold ends the phrase.
        segments = await session.push_audio(quiet(0.8))
        assert len(segments) == 1
        assert segments[0].is_final is True
        assert segments[0].text == "transcribed text"

    async def test_a_short_pause_does_not_end_the_phrase(self):
        session = make_session()
        await session.push_audio(tone(1.0))
        # Shorter than the 0.7s threshold: a breath, not the end of a sentence.
        assert await session.push_audio(quiet(0.3)) == []

    async def test_the_final_segment_reports_its_audio_duration(self):
        session = make_session()
        await session.push_audio(tone(2.0))
        segments = await session.push_audio(quiet(0.8))
        # Roughly 2.8s of buffered audio, allowing for chunk boundaries.
        assert segments[0].duration_ms == pytest.approx(2800, abs=120)

    async def test_a_long_monologue_is_committed_without_waiting_for_a_pause(self):
        """Someone who never pauses should still see their words stored."""
        session = make_session(chunk_seconds=100.0)  # suppress interim results
        finals = []
        for _ in range(12):
            finals.extend(await session.push_audio(tone(2.0)))
        assert any(s.is_final for s in finals)

    async def test_buffer_is_cleared_after_a_final(self):
        model = StubModel()
        session = make_session(model)
        await session.push_audio(tone(1.0))
        await session.push_audio(quiet(0.8))
        calls_after_first = model.calls

        # A second phrase should decode on its own, not re-decode the first.
        await session.push_audio(tone(1.0))
        await session.push_audio(quiet(0.8))
        assert model.calls > calls_after_first


class TestInterimResults:
    async def test_an_interim_arrives_once_the_chunk_window_passes(self):
        session = make_session(chunk_seconds=0.5)
        segments = await session.push_audio(tone(0.6))
        assert len(segments) == 1
        assert segments[0].is_final is False

    async def test_an_unchanged_interim_is_not_resent(self):
        """Re-decoding a growing buffer often yields the same text; sending it
        again would make the live view flicker for no reason."""
        session = make_session(chunk_seconds=0.5)
        first = await session.push_audio(tone(0.6))
        assert len(first) == 1
        second = await session.push_audio(tone(0.6))
        assert second == []


class TestShortAndSilentAudio:
    async def test_a_very_short_buffer_is_dropped_rather_than_decoded(self):
        """Whisper invents words when handed a fraction of a second, so the
        session refuses to ask it."""
        model = StubModel()
        session = make_session(model)
        assert await session.push_audio(tone(0.2)) == []
        assert await session.flush() == []
        assert model.calls == 0

    async def test_pure_silence_is_never_transcribed(self):
        model = StubModel()
        session = make_session(model)
        await session.push_audio(quiet(3.0))
        assert await session.flush() == []
        assert model.calls == 0

    async def test_empty_audio_is_ignored(self):
        session = make_session()
        assert await session.push_audio(b"") == []


class TestFlush:
    async def test_flush_commits_the_buffered_phrase(self):
        session = make_session()
        await session.push_audio(tone(1.0))
        segments = await session.flush()
        assert len(segments) == 1
        assert segments[0].is_final is True

    async def test_flush_twice_does_not_duplicate(self):
        session = make_session()
        await session.push_audio(tone(1.0))
        assert len(await session.flush()) == 1
        assert await session.flush() == []


class TestLanguage:
    async def test_the_configured_language_is_passed_to_the_model(self):
        model = StubModel()
        session = make_session(model, language="hi")
        await session.push_audio(tone(1.0))
        await session.flush()
        assert model.kwargs["language"] == "hi"

    async def test_without_a_language_the_model_decides(self):
        model = StubModel()
        session = make_session(model)
        await session.push_audio(tone(1.0))
        await session.flush()
        assert model.kwargs["language"] is None

    async def test_the_label_is_detected_from_the_text_when_unset(self):
        session = make_session(StubModel("मुझे meeting schedule करनी है kal"))
        await session.push_audio(tone(1.0))
        segments = await session.flush()
        assert segments[0].language == "mixed"


class TestFailureHandling:
    async def test_a_model_error_yields_no_segment_instead_of_crashing(self):
        model = StubModel()
        model.raise_on_call = 1
        session = make_session(model)
        await session.push_audio(tone(1.0))
        assert await session.flush() == []

    async def test_the_session_recovers_after_a_failed_window(self):
        model = StubModel()
        model.raise_on_call = 1
        session = make_session(model)
        await session.push_audio(tone(1.0))
        await session.flush()

        await session.push_audio(tone(1.0))
        segments = await session.flush()
        assert len(segments) == 1
        assert segments[0].text == "transcribed text"


class TestOptionalNumpy:
    """The suite drives this class against a stub model, so it must not need
    the numerical stack that only a real Whisper install pulls in.

    This is a regression test: numpy was imported unconditionally, which passed
    on a machine that happened to have it and failed on a clean checkout.
    """

    async def test_transcription_works_with_numpy_unavailable(self, monkeypatch):
        import builtins

        real_import = builtins.__import__

        def no_numpy(name, *args, **kwargs):
            if name == "numpy":
                raise ImportError("numpy is not installed")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", no_numpy)

        session = make_session(StubModel("बिना numpy के भी"))
        await session.push_audio(tone(1.0))
        segments = await session.flush()

        assert len(segments) == 1
        assert segments[0].text == "बिना numpy के भी"

    async def test_audio_is_normalised_whichever_path_is_taken(self):
        from app.stt.whisper import WhisperSession

        audio = WhisperSession._as_model_audio(tone(0.01, amplitude=32767))
        assert len(audio) == int(SAMPLE_RATE * 0.01)
        assert all(-1.0 <= float(v) <= 1.0 for v in audio)


class TestProtocolMismatch:
    async def test_sending_text_to_the_audio_backend_is_an_error(self):
        session = make_session()
        with pytest.raises(RuntimeError, match="audio frames"):
            await session.push_text("hello", is_final=True)
