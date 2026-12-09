"""Finding English words that a recogniser wrote in Devanagari.

Chrome's ``hi-IN`` recogniser does not preserve English in Latin script. Say
"I want to check this latest update" inside a Hindi sentence and it comes back
as "आई वांट टू चेक थिस लेटेस्ट अपडेट" — every word transliterated. Counting
Unicode blocks, which is what ``text.py`` does, then reports a single script
and the code-mixing disappears, even though the speaker plainly switched
language mid-sentence.

This module recovers it. Each Devanagari token is romanised, reduced to a
rough phonetic key, and looked up against English words that Indian speech
actually borrows. "वांट" → vaant → vnt → *want*.

Two things keep false positives down, because the cost of calling a Hindi word
English is much higher than missing a borrowing:

* a blocklist of common Hindi words, checked first — "मैं" romanises to "main",
  whose key collides with the English "main", and it is far too common a word
  to ever risk mislabelling;
* a curated loanword list rather than a full English dictionary, so rare
  English spellings cannot collide with ordinary Hindi.

This is a heuristic and is treated as one: it reports what it matched so the
guess can be inspected rather than taken on trust.
"""

import re

# ── romanisation ────────────────────────────────────────────────────────────
# Enough of a transliteration to feed the phonetic key below. It is not a
# faithful scheme: no diacritics and no attempt at vowel length, because the
# key discards both anyway.

_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "ळ": "l",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    # Nukta forms, used for sounds Hindi borrowed.
    "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f",
}

_INDEPENDENT_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
    "ऑ": "o", "ऍ": "e",
}

_MATRAS = {
    "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e",
}

_VIRAMA = "्"
_NASALS = {"ं": "n", "ँ": "n", "ः": "h"}
_NUKTA = "़"

#: Before a labial consonant the anusvara is an m, not an n — कंप्यूटर is
#: *kam-pyootar*. Spelling it n put कंप्यूटर's skeleton one letter away from
#: *computer* and the match was lost.
_LABIALS = {"प", "फ", "ब", "भ", "म"}


def romanise(token: str) -> str:
    """Transliterate a Devanagari token into rough Latin letters."""
    out: list[str] = []
    i = 0
    n = len(token)

    while i < n:
        char = token[i]

        # A consonant plus its nukta is one letter and has its own sound.
        if i + 1 < n and token[i + 1] == _NUKTA and (char + _NUKTA) in _CONSONANTS:
            out.append(_CONSONANTS[char + _NUKTA])
            i += 2
            consonant = True
        elif char in _CONSONANTS:
            out.append(_CONSONANTS[char])
            i += 1
            consonant = True
        elif char in _INDEPENDENT_VOWELS:
            out.append(_INDEPENDENT_VOWELS[char])
            i += 1
            continue
        elif char in _NASALS:
            if char == "ं" and i + 1 < n and token[i + 1] in _LABIALS:
                out.append("m")
            else:
                out.append(_NASALS[char])
            i += 1
            continue
        elif char in _MATRAS:
            out.append(_MATRAS[char])
            i += 1
            continue
        else:
            i += 1
            continue

        if not consonant:
            continue

        # A consonant carries an inherent "a" unless a matra or a virama says
        # otherwise. Getting this wrong is what turns "जस्ट" into "jasata".
        if i < n and token[i] in _MATRAS:
            out.append(_MATRAS[token[i]])
            i += 1
        elif i < n and token[i] == _VIRAMA:
            i += 1
        elif i < n and token[i] in _NASALS:
            out.append("a")
        else:
            out.append("a")

    return "".join(out)


# ── phonetic key ────────────────────────────────────────────────────────────

#: y counts as a vowel here. In "system" it stands for one, and keeping it as a
#: consonant left the skeleton a letter longer than सिस्टम's.
_VOWELS = set("aeiouy")


def phonetic_key(word: str) -> str:
    """Reduce a word to its consonant skeleton, for forgiving comparison.

    Romanisation cannot reproduce English spelling — "चेक" comes out as *chek*,
    "अपडेट" as *apdet* — so the two sides are compared on consonants with the
    commonest confusions folded together.

    Digraphs are folded to single sentinel letters *before* the single-letter
    rules run. Doing it the other way round rewrites the c of "ch" and the two
    sides stop meeting: "check" collapsed to a bare k, which both lost the
    match and fell under the minimum length.

    Words made only of vowels keep them, since otherwise they would all reduce
    to nothing.
    """
    word = re.sub(r"[^a-z]", "", word.lower())
    if not word:
        return ""

    # Digraphs first, each to a single letter that no later rule touches.
    word = word.replace("chh", "C").replace("ch", "C")
    word = word.replace("sh", "S").replace("ph", "F").replace("th", "T")
    word = word.replace("gh", "g").replace("kh", "k").replace("dh", "d")
    word = word.replace("bh", "b").replace("jh", "j")

    # A soft c is an s sound, which is how Devanagari writes it: the स at the
    # end of "ऑफिस" has to meet the ce of "office".
    word = re.sub(r"c(?=[eiy])", "s", word)
    # Soft g is a j sound, which is the ज Devanagari writes in मैनेजर. Applied
    # to both sides, so a hard g that happens to precede e stays consistent.
    word = re.sub(r"g(?=[eiy])", "j", word)
    word = word.replace("c", "k").replace("q", "k").replace("x", "ks")
    word = word.replace("w", "v").replace("z", "j").replace("f", "F")

    skeleton = "".join(ch for ch in word if ch.lower() not in _VOWELS)
    if not skeleton:
        # Pure vowels: "आई" → aaee. Collapse runs so repeated vowels and a
        # single English vowel reduce to something comparable.
        return re.sub(r"(.)\1+", r"\1", word)

    return re.sub(r"(.)\1+", r"\1", skeleton)


# ── lexicons ────────────────────────────────────────────────────────────────

# English words Indian speech actually borrows, which is a far smaller and
# safer set than an English dictionary. A full dictionary would collide with
# ordinary Hindi constantly.
ENGLISH_LOANWORDS = {
    # pronouns, function words and fillers that appear once a speaker switches
    "i", "you", "we", "they", "he", "she", "it", "this", "that", "these",
    "and", "but", "or", "so", "then", "because", "if", "when", "what", "why",
    "how", "just", "only", "also", "actually", "basically", "really", "very",
    "want", "need", "like", "think", "know", "mean", "sure", "okay", "yes",
    "no", "not", "will", "would", "should", "can", "could", "please", "sorry",
    "thanks", "thank", "hello", "hi", "bye", "good", "bad", "nice", "fine",
    # work and office
    "meeting", "office", "work", "team", "manager", "boss", "client", "project",
    "deadline", "schedule", "calendar", "call", "email", "mail", "message",
    "report", "presentation", "slide", "document", "file", "folder", "sheet",
    "invoice", "payment", "salary", "leave", "holiday", "shift", "interview",
    "resume", "job", "company", "department", "colleague", "staff", "training",
    "session", "review", "feedback", "target", "budget", "order", "delivery",
    "customer", "service", "support", "sales", "marketing", "finance",
    # technology
    "computer", "laptop", "mobile", "phone", "screen", "keyboard", "mouse",
    "internet", "network", "server", "database", "software", "hardware",
    "system", "application", "app", "website", "page", "link", "login",
    "password", "account", "update", "upgrade", "download", "upload", "install",
    "backup", "data", "code", "bug", "error", "test", "testing", "tested",
    "deploy", "deployment", "release", "version", "feature", "ticket", "issue",
    "fix", "build", "model", "api", "cloud", "storage", "memory", "battery",
    "charger", "camera", "video", "audio", "photo", "image", "print", "scan",
    # time and daily life
    "morning", "evening", "night", "today", "tomorrow", "yesterday", "week",
    "weekend", "month", "year", "minute", "hour", "time", "date", "late",
    "early", "latest", "next", "last", "first", "second", "half", "full",
    "traffic", "train", "bus", "car", "bike", "auto", "metro", "station",
    "airport", "flight", "ticket", "hotel", "room", "market", "shop", "price",
    "money", "cash", "card", "bank", "address", "number", "list", "plan",
    "problem", "solution", "idea", "question", "answer", "point", "reason",
    "chance", "option", "choice", "change", "start", "stop", "finish", "done",
    "ready", "busy", "free", "open", "close", "send", "share", "check",
    "confirm", "cancel", "book", "booking", "order", "class", "exam", "result",
    "college", "school", "student", "teacher", "course", "subject", "degree",
    "doctor", "medicine", "food", "lunch", "dinner", "breakfast", "water",
    "home", "house", "family", "friend", "people", "person", "group",
}

# Common Hindi words whose keys would otherwise collide with English. Checked
# first, so these are never reported as borrowings whatever they romanise to.
HINDI_COMMON = {
    "मैं", "मुझे", "मेरा", "मेरी", "मेरे", "हम", "हमें", "हमारा", "तुम", "तुम्हें",
    "आप", "आपको", "आपका", "वह", "वो", "यह", "ये", "उसे", "उसका", "उनका",
    "है", "हैं", "हूं", "हूँ", "था", "थी", "थे", "हो", "होगा", "होगी", "होंगे",
    "रहा", "रही", "रहे", "गया", "गई", "गए", "किया", "की", "का", "के", "को",
    "से", "में", "पर", "तक", "और", "या", "भी", "ही", "तो", "नहीं", "ना", "मत",
    "कि", "क्या", "कैसे", "कहाँ", "कहां", "कब", "कौन", "क्यों", "जो", "जब",
    "अब", "फिर", "बाद", "पहले", "आज", "कल", "परसों", "अभी", "यहाँ", "यहां",
    "वहाँ", "वहां", "सब", "कुछ", "बहुत", "थोड़ा", "ज्यादा", "कम", "अच्छा",
    "बुरा", "बड़ा", "छोटा", "नया", "पुराना", "ठीक", "सही", "गलत", "चाहिए",
    "चाहता", "चाहती", "चाहते", "सकता", "सकती", "सकते", "करना", "करें", "करो",
    "कर", "देना", "दें", "दो", "देखना", "देखो", "लेना", "लो", "जाना", "जाओ",
    "आना", "आओ", "कहना", "कहा", "बोलना", "बना", "बनाना", "मिलना", "मिल",
    "लिए", "वाला", "वाली", "साथ", "बिना", "लेकिन", "अगर", "क्योंकि", "इसलिए",
    "बात", "काम", "दिन", "रात", "सुबह", "शाम", "समय", "साल", "महीना", "हफ्ते",
    "घर", "लोग", "आदमी", "औरत", "बच्चा", "नाम", "जगह", "तरह", "बार", "दूसरा",
    "एक", "दो", "तीन", "चार", "पांच", "पाँच", "छह", "सात", "आठ", "नौ", "दस",
    "बैठक", "सूची", "कुर्सी", "मेज़", "सड़क", "पानी", "खाना",
    # Added after a false-positive sweep: each of these collided with an
    # English word once reduced to a consonant skeleton. "शुरू" matched
    # *share*, "सारा" matched *sure*, and so on.
    "कमरा", "तोड़ना", "पड़ोसी", "लगना", "रंग", "ढंग", "अंग",
    "शुरू", "शुरुआत", "दफ्तर", "जाऊंगा", "मिलूंगा", "सबसे", "सारा", "सारे",
    "सिर्फ", "जरूर", "ज़रूर", "जरूरत", "तैयार", "परेशान", "मुश्किल", "आसान",
    "जल्दी", "देर", "धीरे", "ऊपर", "नीचे", "अंदर", "बाहर", "आगे", "पीछे",
    "पास", "दूर", "बीच", "तरफ", "ओर", "सामने", "वापस", "फिर से", "हमेशा",
    "कभी", "शायद", "बिल्कुल", "ज़्यादा", "सारी", "पूरा", "पूरी", "आधा",
    "तीसरा", "चौथा", "कौनसा", "जैसा", "वैसा", "ऐसा", "इतना", "उतना", "कितना",
    "मुझको", "तुझे", "इसका", "उसको", "किसी", "कोई", "सभी", "दोनों",
    "सवाल", "जवाब", "मदद", "कोशिश", "उम्मीद", "खुश", "दुख", "प्यार",
    "सीखना", "पढ़ना", "लिखना", "सुनना", "बोलना", "समझना", "सोचना", "भेजना",
    "रखना", "उठाना", "चलना", "रुकना", "खोलना", "बंद", "शाम", "दोपहर",
}
# Note: words like फाइल, टिकट and मीटिंग look Hindi because they are written in
# Devanagari and used constantly, but they are English borrowings and belong on
# the other side of this fence.

#: Words with no inflected forms. Generating them produced *thened* and
#: *oring*, which promptly collided with ठंडा and रंग — invented words are all
#: cost and no recall.
_NO_INFLECTION = {
    "i", "you", "we", "they", "he", "she", "it", "this", "that", "these",
    "and", "but", "or", "so", "then", "because", "if", "when", "what", "why",
    "how", "just", "only", "also", "very", "really", "actually", "basically",
    "no", "not", "yes", "will", "would", "should", "can", "could", "please",
    "sorry", "thanks", "hello", "hi", "bye", "okay", "sure", "good", "bad",
    "nice", "fine", "first", "last", "next", "half", "full", "free", "busy",
    "ready", "done", "early", "late", "latest", "best", "one", "two",
    # Time nouns take no -ing: "year" produced *yearing*, which collided with रंग.
    # Nouns that take no -ing either: "error" produced *erroring*.
    "error", "data", "money", "cash", "traffic", "internet", "software",
    "memory", "battery", "salary", "budget", "company", "country",
    "hardware", "office", "home", "family", "people", "person",
    "year", "week", "month", "day", "time", "hour", "minute", "today",
    "tomorrow", "yesterday", "morning", "evening", "night", "weekend",
}


def _inflections(word: str):
    """The forms a speaker is as likely to use as the base one.

    "वांटेड" is *wanted*, and listing every inflection by hand would be both
    tedious and incomplete. Generated rather than enumerated, with the
    measured false-positive rate in the tests keeping the expansion honest.
    """
    yield word
    if word in _NO_INFLECTION or len(word) < 4:
        return
    if word.endswith("e"):
        yield word + "d"
        yield word + "s"
        yield word[:-1] + "ing"
    elif word.endswith(("s", "x", "ch", "sh")):
        yield word + "ed"
        yield word + "es"
        yield word + "ing"
    else:
        yield word + "ed"
        yield word + "s"
        yield word + "ing"


# Built once: English words indexed by phonetic key. Keys collide — "this" and
# "these" both reduce to Ts — so the shortest spelling wins, which picks the
# base form over its inflections, and alphabetical order breaks the remaining
# ties so the result does not depend on set iteration order.
#
# Base forms are inserted first, in their own pass. Interleaving them let a
# generated form claim a key a real word needed: *memorying* took mrng and
# मॉर्निंग stopped being *morning*.
_ENGLISH_BY_KEY: dict[str, str] = {}
_ORDER = sorted(ENGLISH_LOANWORDS, key=lambda w: (len(w), w))

for _base in _ORDER:
    _ENGLISH_BY_KEY.setdefault(phonetic_key(_base), _base)

for _base in _ORDER:
    for _form in _inflections(_base):
        _ENGLISH_BY_KEY.setdefault(phonetic_key(_form), _form)

# Short borrowings, spelled out. A two-consonant key is far too ambiguous to
# trust — कान/can, बीस/bus, सिर/sure and फल/file all collide — so the fuzzy
# path below refuses them, and the frequent short borrowings are listed here
# instead. Exact spellings, so no false positive is possible.
DEVANAGARI_ENGLISH = {
    "चेक": "check", "कॉल": "call", "फाइल": "file", "थिस": "this",
    "एंड": "and", "ऑफिस": "office", "मेल": "mail", "ईमेल": "email",
    "टीम": "team", "टाइम": "time", "डेट": "date", "फोन": "phone",
    "ऐप": "app", "कोड": "code", "बग": "bug", "लिंक": "link",
    "साइट": "site", "पेज": "page", "डेटा": "data", "यूज़": "use",
    "यूज": "use", "सेव": "save", "सेंड": "send", "शेयर": "share",
    "ओके": "okay", "ओके है": "okay", "यस": "yes", "नो": "no",
    "सो": "so", "बट": "but", "ऑर": "or", "वन": "one", "टू": "two",
    "नेक्स्ट": "next", "लास्ट": "last", "फर्स्ट": "first",
    "गुड": "good", "बेस्ट": "best", "फ्री": "free", "फुल": "full",
    "रूम": "room", "कार": "car", "बस": "bus", "ट्रेन": "train",
    "बुक": "book", "लिस्ट": "list", "नोट": "note", "प्लान": "plan",
    "स्टार्ट": "start", "स्टॉप": "stop", "क्लास": "class",
    "बॉस": "boss", "जॉब": "job", "शॉप": "shop", "बैंक": "bank",
    "कार्ड": "card", "कैश": "cash", "रेट": "rate", "कॉस्ट": "cost",
    # English spellings too irregular for the phonetic path to reach:
    # "schedule" hides a /sk/ behind sch, and पुलिस matched *please*.
    "स्लो": "slow", "फास्ट": "fast", "डाउन": "down", "अप": "up",
    # Hindi writes the /z/ of "result" as ज, which the skeleton reads as j and
    # never meets the s of the English spelling.
    "रिजल्ट": "result", "रिज़ल्ट": "result", "यूजर": "user", "यूज़र": "user",
    "बिजनेस": "business", "डिजाइन": "design", "डिज़ाइन": "design",
    "शेड्यूल": "schedule", "पुलिस": "police", "डॉक्टर": "doctor",
    "स्कूल": "school", "कॉलेज": "college", "साइंस": "science",
}

#: Minimum consonants for the fuzzy path. Below three the collisions with
#: ordinary Hindi outnumber the genuine borrowings; see DEVANAGARI_ENGLISH.
_MIN_KEY = 3


def english_in_devanagari(token: str) -> str | None:
    """Return the English word this Devanagari token appears to be, or None.

    >>> english_in_devanagari("मीटिंग")
    'meeting'
    >>> english_in_devanagari("मैं") is None
    True
    """
    cleaned = token.strip("।,.!?;:'\"()[]")
    if not cleaned:
        return None

    # The spelled-out list wins outright: it is exact, so it is both safer than
    # the heuristic and allowed to name borrowings the heuristic must refuse.
    direct = DEVANAGARI_ENGLISH.get(cleaned)
    if direct is not None:
        return direct

    if cleaned in HINDI_COMMON:
        return None

    key = phonetic_key(romanise(cleaned))
    if len(key) < _MIN_KEY:
        return None

    return _ENGLISH_BY_KEY.get(key)


# ── segmentation ────────────────────────────────────────────────────────────


def classify_token(token: str) -> tuple[str, str | None]:
    """Classify one whitespace-separated token.

    Returns the kind and, for a borrowing, the English word it appears to be:
    ``("english-in-devanagari", "meeting")``.
    """
    # Deliberately the raw script profile, not detect_language: that function
    # now consults this heuristic, and a borrowed token asked to classify
    # itself would come back "mixed" and never reach the branch below.
    from app.core.text import script_profile

    profile = script_profile(token)
    if not profile:
        return "plain", None

    script = max(profile, key=lambda s: profile[s])
    if script == "devanagari":
        english = english_in_devanagari(token)
        if english is not None:
            return "english-in-devanagari", english
    return script, None


def segment(text: str) -> list[dict]:
    """Split a line into runs the front end can colour.

    Adjacent tokens of the same kind are merged, so a sentence becomes a
    handful of runs rather than one entry per word. Whitespace rides along
    with the run before it, so joining the texts reproduces the original.
    """
    tokens = text.split(" ")
    runs: list[dict] = []

    for i, token in enumerate(tokens):
        piece = token if i == len(tokens) - 1 else token + " "
        if not token:
            # A run of spaces: attach it to whatever came before.
            if runs:
                runs[-1]["text"] += piece
            else:
                runs.append({"text": piece, "kind": "plain", "english": None})
            continue

        kind, english = classify_token(token)

        if runs and runs[-1]["kind"] == kind and english is None and runs[-1]["english"] is None:
            runs[-1]["text"] += piece
        else:
            runs.append({"text": piece, "kind": kind, "english": english})

    return runs


def borrowing_count(text: str) -> int:
    """How many word tokens look like English written in Devanagari."""
    return sum(1 for t in text.split() if t and english_in_devanagari(t) is not None)


def borrowing_share(text: str) -> float:
    """Share of word tokens that look like English written in Devanagari."""
    tokens = [t for t in text.split() if t]
    if not tokens:
        return 0.0
    return borrowing_count(text) / len(tokens)
