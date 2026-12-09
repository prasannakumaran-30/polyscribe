"""Backend for recognition that happens in the browser.

The Web Speech API already does streaming recognition with interim results, and
when it is pointed at ``hi-IN`` Google's recogniser handles Hindi-English
switching inside a sentence rather well. Using it means the live demo needs no
model hosting and no API key, which is why it is the default.

The server's job here is narrow: validate what arrives, label the script, and
decide what gets written down. That is still worth doing on the server, because
a client is free to send anything.
"""

from app.core.text import detect_language
from app.stt.base import Segment, TranscriptionBackend, TranscriptionSession


class BrowserSession(TranscriptionSession):
    def __init__(self, language: str | None = None) -> None:
        self._language = language
        # Kept so a flush can commit a trailing interim result the engine never
        # got around to finalising, which happens when the user stops speaking
        # and immediately hits stop.
        self._pending_interim = ""

    async def push_audio(self, pcm16: bytes) -> list[Segment]:
        # A client talking to this backend should be sending text. Audio means
        # the two sides disagree about the protocol; say so rather than
        # pretending to transcribe.
        raise RuntimeError(
            "the browser backend expects recognised text, not audio frames; "
            "check /api/engine before streaming"
        )

    async def push_text(self, text: str, *, is_final: bool) -> list[Segment]:
        cleaned = text.strip()
        if not cleaned:
            # An empty interim is the engine resetting between phrases, which is
            # normal and not worth forwarding.
            self._pending_interim = ""
            return []

        if not is_final:
            self._pending_interim = cleaned
            return [Segment(text=cleaned, is_final=False)]

        self._pending_interim = ""
        # The label describes the text, not the locale the engine was set to: a
        # session listening for hi-IN produces plenty of all-English lines.
        return [Segment(text=cleaned, is_final=True, language=detect_language(cleaned))]

    async def flush(self) -> list[Segment]:
        if not self._pending_interim:
            return []
        trailing = self._pending_interim
        self._pending_interim = ""
        return [Segment(text=trailing, is_final=True, language=detect_language(trailing))]


class BrowserBackend(TranscriptionBackend):
    name = "browser"
    expects_audio = False

    def create_session(self, *, language: str | None = None) -> TranscriptionSession:
        return BrowserSession(language=language)
