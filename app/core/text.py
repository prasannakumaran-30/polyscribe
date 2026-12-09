"""Text helpers: word counting and script detection.

Code-mixed speech is the point of this application, so the interesting question
about a transcript is usually not "what language is this" but "does this line
cross scripts". Counting the characters that fall in each Unicode block answers
that cheaply and without a model, which matters when it runs on every finalized
segment.
"""

import re

# Unicode ranges for the scripts worth distinguishing here. Latin covers the
# English half of Hinglish; Devanagari covers the Hindi half.
_SCRIPT_RANGES: dict[str, tuple[tuple[int, int], ...]] = {
    "latin": ((0x0041, 0x005A), (0x0061, 0x007A), (0x00C0, 0x024F)),
    "devanagari": ((0x0900, 0x097F), (0xA8E0, 0xA8FF)),
    "kannada": ((0x0C80, 0x0CFF),),
    "tamil": ((0x0B80, 0x0BFF),),
    "telugu": ((0x0C00, 0x0C7F),),
    "bengali": ((0x0980, 0x09FF),),
    "gurmukhi": ((0x0A00, 0x0A7F),),
    "gujarati": ((0x0A80, 0x0AFF),),
    "arabic": ((0x0600, 0x06FF), (0x0750, 0x077F)),
}

# A script has to carry at least this share of the letters before it counts as
# present. Without a floor, one stray character would label a whole sentence
# code-mixed.
_MIN_SCRIPT_SHARE = 0.12

_WORD_RE = re.compile(r"\S+")


def count_words(text: str) -> int:
    """Count whitespace-separated tokens.

    Deliberately naive: it has to behave the same for Hindi and English, and
    anything cleverer would need per-language rules that would then disagree
    with each other on a mixed line.
    """
    return len(_WORD_RE.findall(text))


def _script_of(char: str) -> str | None:
    code = ord(char)
    for script, ranges in _SCRIPT_RANGES.items():
        for low, high in ranges:
            if low <= code <= high:
                return script
    return None


def script_profile(text: str) -> dict[str, float]:
    """Return the share of recognised letters belonging to each script."""
    counts: dict[str, int] = {}
    total = 0
    for char in text:
        script = _script_of(char)
        if script is None:
            continue
        counts[script] = counts.get(script, 0) + 1
        total += 1
    if total == 0:
        return {}
    return {script: n / total for script, n in counts.items()}


#: Before a line is called code-mixed on the strength of transliterated
#: English, it needs both of these. A share alone is wrong in both directions:
#: a single borrowed noun in a short Hindi sentence clears any share worth
#: setting, while a genuine switch inside a long sentence — "he so I just
#: wanted to know" followed by thirty words of Hindi — clears none of them.
_MIN_BORROWING_SHARE = 0.15
_MIN_BORROWING_COUNT = 2


def detect_language(text: str, fallback: str = "und") -> str:
    """Label a transcript by the scripts it actually contains.

    Returns ``"mixed"`` when two or more scripts clear the share floor, which is
    the case this application cares about most; otherwise the single script
    present, or ``fallback`` when the text holds no letters at all.
    """
    profile = script_profile(text)
    if not profile:
        return fallback

    present = sorted(
        (s for s, share in profile.items() if share >= _MIN_SCRIPT_SHARE),
        key=lambda s: profile[s],
        reverse=True,
    )

    if not present:
        # Everything fell below the floor, which only happens for very short
        # text. Fall back to the single most common script.
        present = [max(profile, key=lambda s: profile[s])]

    if len(present) >= 2:
        return "mixed"

    # A single script does not settle it. Chrome's hi-IN recogniser writes
    # English in Devanagari, so a speaker who switched language mid-sentence
    # produces a line that looks monolingual to a character count. Ask the
    # transliteration heuristic before concluding it is not code-mixed.
    if present[0] == "devanagari":
        from app.core.translit import borrowing_count, borrowing_share

        if (
            borrowing_count(text) >= _MIN_BORROWING_COUNT
            and borrowing_share(text) >= _MIN_BORROWING_SHARE
        ):
            return "mixed"

    return present[0]
