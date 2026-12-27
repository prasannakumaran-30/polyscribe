"""Write study notes from a lecture transcript with an LLM.

The model is reached over the OpenAI-compatible chat completions API, which
Groq, OpenAI, Gemini's compatibility endpoint and Ollama all speak, so the
provider is a setting rather than a dependency.

The transcript is code-mixed and full of recognition errors, and that shapes
the prompt: the model is told to expect both, to write the notes in English,
and to keep technical terms in the form the lecturer used them.
"""

import json
import logging
from dataclasses import dataclass, field

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)


class NotesError(Exception):
    """The notes could not be written. The message is safe to show a user."""


@dataclass
class WrittenNotes:
    title: str
    summary: str
    notes: str
    key_terms: list[str] = field(default_factory=list)
    model: str = ""


SYSTEM_PROMPT = """\
You turn classroom lecture transcripts into study notes for a college student.

The transcript came from live speech recognition in an Indian classroom, so:
- The lecturer may switch between English and Hindi, Kannada, Tamil or another
  Indian language mid-sentence. Understand all of it.
- English words are sometimes written in Devanagari or another Indian script.
- Recognition makes mistakes: misheard words, missing punctuation, repeated
  fragments. Infer what was meant; do not copy errors into the notes.

Write the notes in English. Keep technical terms, formulas and names exactly as
the lecturer meant them. Only include what was actually taught. Do not add
facts, properties or examples the lecturer did not mention, even if they are
true. Write formulas as plain text, like O(n^2) or O(n log n), never as LaTeX.
If the transcript is too short or too garbled to make notes from, say so in
the summary and keep the notes brief.

Reply with a single JSON object and nothing else, with these keys:
  "title":     a short title for the lecture, at most 10 words
  "summary":   the lecture in 3 to 5 plain sentences
  "notes":     Markdown study notes, using ## headings and bullet points,
               organised by topic in the order they were taught
  "key_terms": a list of up to 12 important terms, each a short string
"""


def trim_middle(text: str, limit: int) -> str:
    """Cut a too-long transcript from the middle.

    A lecture's opening says what it will cover and its end usually recaps,
    so those are the parts worth keeping when something has to go.
    """
    if len(text) <= limit:
        return text
    marker = "\n[... middle of the lecture omitted for length ...]\n"
    keep = max(limit - len(marker), 0)
    head = keep // 2
    tail = keep - head
    return text[:head] + marker + (text[-tail:] if tail else "")


def build_messages(transcript: str, max_chars: int) -> list[dict]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "Transcript:\n\n" + trim_middle(transcript, max_chars)},
    ]


def parse_reply(content: str, model: str) -> WrittenNotes:
    """Pull the notes out of the model's reply.

    Models asked for JSON still sometimes wrap it in a code fence or add a
    sentence before it, so the outermost braces are found rather than
    trusting the reply to be clean.
    """
    start, end = content.find("{"), content.rfind("}")
    if start == -1 or end <= start:
        raise NotesError("The model did not return notes in the expected format.")
    try:
        data = json.loads(content[start : end + 1])
    except json.JSONDecodeError as exc:
        raise NotesError("The model did not return notes in the expected format.") from exc
    if not isinstance(data, dict):
        raise NotesError("The model did not return notes in the expected format.")

    notes = str(data.get("notes") or "").strip()
    summary = str(data.get("summary") or "").strip()
    if not notes and not summary:
        raise NotesError("The model returned empty notes.")

    terms_raw = data.get("key_terms") or []
    if not isinstance(terms_raw, list):
        terms_raw = []
    terms = [str(t).strip() for t in terms_raw if str(t).strip()][:12]

    title = str(data.get("title") or "").strip() or "Untitled lecture"
    return WrittenNotes(
        title=title[:200],
        summary=summary,
        notes=notes,
        key_terms=terms,
        model=model,
    )


def write_notes(transcript: str, settings: Settings) -> WrittenNotes:
    """Ask the configured model for notes on ``transcript``."""
    if not settings.notes_enabled:
        raise NotesError("Notes are turned off: set LLM_API_KEY on the server to enable them.")

    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.llm_model,
        "messages": build_messages(transcript, settings.notes_max_input_chars),
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}

    try:
        response = httpx.post(
            url, json=payload, headers=headers, timeout=settings.llm_timeout_seconds
        )
    except httpx.TimeoutException as exc:
        raise NotesError("The notes model took too long to answer. Try again.") from exc
    except httpx.HTTPError as exc:
        logger.warning("notes request failed: %s", exc)
        raise NotesError("Could not reach the notes model.") from exc

    if response.status_code == 401:
        raise NotesError("The notes model rejected the API key. Check LLM_API_KEY.")
    if response.status_code == 429:
        raise NotesError("The notes model is rate limited right now. Try again in a minute.")
    if response.status_code >= 400:
        logger.warning("notes model returned %s: %s", response.status_code, response.text[:500])
        raise NotesError(f"The notes model returned an error ({response.status_code}).")

    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise NotesError("The notes model sent back a reply this app could not read.") from exc

    return parse_reply(content or "", settings.llm_model)
