# PolyScribe

Real-time speech to text for people who do not speak one language at a time.

▶️ **[Watch the 30-second intro](docs/polyscribe-intro.mp4)**

A sentence like *"मुझे कल morning एक meeting schedule करनी है"* is ordinary in
an Indian office and awkward for most transcription systems, which pick one
language and transliterate the rest. PolyScribe transcribes it live, stores it
in Postgres, and shows the mixing: Devanagari renders warm, Latin renders cool,
so a code-mixed line is visible as one at a glance.

A lecture assistant for Indian classrooms: live code-mixed transcription and AI study notes.

| | |
|---|---|
| **Live demo** |https://polyscribe-4t05.onrender.com/|
| **Stack** | Python 3.13, FastAPI, SQLAlchemy 2, Postgres, vanilla JS |
| **Tests** | 429, `pytest` |

---

## What it does

- **Live transcription.** Speak and the text appears as you go, interim results
  first and then the committed phrase.
- **Code-mixed input.** Hindi and English in the same sentence, plus Kannada,
  Tamil, Marathi, Bengali and Gujarati.
- **Stored history.** Every finalized phrase is a row in Postgres, grouped by
  the recording sitting it came from.
- **Full CRUD.** Search, filter, sort and page the history; edit a line in
  place; delete a line or a whole sitting.
- **Lecture notes.** Turn any recording into study notes: a title, a short
  summary, key terms and Markdown notes organised by topic, written by an LLM
  that is told to expect code-mixed, imperfectly recognised speech.
- **Two interchangeable engines.** Recognition in the browser, or a self-hosted
  Whisper model. Same socket protocol, chosen with one environment variable.

## Running it

```bash
git clone <this repo> && cd polyscribe
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Open <http://localhost:8000>. With no `DATABASE_URL` set it uses a local SQLite
file, so there is nothing to install before the first run.

With Postgres:

```bash
docker compose up --build      # app on :8000, Postgres on :5432
```

Tests:

```bash
pytest
```

## Lecture notes

Every recording sitting appears in the **Lecture notes** panel. *Make notes*
sends the whole sitting, in spoken order, to an LLM and stores what comes back
in a `lecture_notes` table, one row per sitting. Running it again replaces the
notes, and the panel marks notes as out of date once the sitting changes.

The model is reached over the OpenAI-compatible chat API, so the provider is
three environment variables. Groq's free tier is the default:

```bash
LLM_API_KEY=gsk_...                                # https://console.groq.com/keys
LLM_BASE_URL=https://api.groq.com/openai/v1        # or OpenAI, Ollama, ...
LLM_MODEL=llama-3.3-70b-versatile
```

With no key set the feature switches itself off and the buttons are hidden.

| Endpoint | |
|---|---|
| `GET /api/sessions` | recent sittings, with whether each has notes |
| `POST /api/sessions/{id}/notes` | write (or rewrite) notes for a sitting |
| `GET /api/sessions/{id}/notes` | read them |
| `DELETE /api/sessions/{id}/notes` | delete the notes, keep the transcript |

## The two engines

The hard part of this assignment is not transcription, it is transcription of
speech that switches language mid-sentence. The two usable approaches are good
at opposite things, so both are implemented behind one interface
(`app/stt/base.py`) and selected with `STT_BACKEND`.

### `browser` (default)

Recognition runs in the client through the Web Speech API. Pointed at `hi-IN`,
Google's recogniser handles Hindi-English switching inside a sentence better
than anything that fits on a free hosting tier, and it streams word by word.

- Nothing to host, no API key, no model download.
- Chrome and Edge only. Firefox has no implementation.
- The audio goes to Google, not to this server. Fine for a demo; not fine if
  the transcripts are confidential.

### `whisper`

The browser streams raw PCM up the socket and a locally hosted Whisper model
transcribes it. Nothing leaves the server.

```bash
pip install -r requirements-whisper.txt
STT_BACKEND=whisper WHISPER_MODEL=small uvicorn app.main:app
```

Two honest limitations, both of which shaped the code:

- **Whisper is not a streaming model.** It transcribes a window at a time, so
  "real-time" means a second or two behind the speaker.
  `app/stt/whisper.py` hides this as well as it can: it emits interim results
  from a growing buffer and commits a final segment when it hears a pause.
- **It decodes one language per window.** On a sentence that switches
  mid-phrase it tends to commit to one and transliterate the rest — exactly the
  case this application is about. It handles switching *between* sentences well
  and *within* one only passably.

So: the browser engine is better at code-mixing, the Whisper engine is better
at not depending on anyone else's service. Which matters more is a deployment
decision, which is why it is a deployment setting.

## How it is put together

```
app/
  core/config.py     settings, with the Postgres URL scheme normalised
  core/text.py       word counting and script detection
  db/models.py       the transcripts table
  db/crud.py         every database operation, shared by REST and the socket
  api/routes.py      the REST endpoints
  api/schemas.py     request and response shapes
  api/stream.py      the live transcription WebSocket
  stt/base.py        the interface both engines implement
  stt/browser.py     client-side recognition
  stt/whisper.py     server-side recognition
  stt/audio.py       PCM helpers, standard library only
static/
  index.html         landing page and the working app, one document
  motion.js          adaptive rem grid, springs, reveals, parallax, loader
  app.js             transcription, script colouring, the history dashboard
  app.css            everything visual
```

### The front end has no dependencies

No build step, no framework, no bundler, nothing from a CDN but two webfonts.
That is a deliberate constraint rather than a shortcut: a reviewer can open
`static/` and read the whole thing, and the deploy is a `COPY` in the
Dockerfile.

The page opens on a landing section and scrolls into the working transcriber,
so the first thing you see is what the product is for. The oversized headline
is a real code-mixed sentence coloured by the same rule the transcripts use —
the feature demonstrating itself rather than being described.

Two decisions worth defending. There is no smooth-scroll library: hijacking the
wheel to animate the page fights trackpad inertia, keyboard paging and screen
readers, and a dependency is a poor trade for it, so anchors use CSS
`scroll-behavior` and springs are kept for hover and parallax where continuous
control actually earns them. And the numbers band reads from
`/api/transcripts/stats` rather than carrying invented figures, so what it
shows is whatever is in your database.

### Two columns for language, not one

`language` holds what the text actually contains — `devanagari`, `latin`,
`mixed` — worked out from the characters. `locale` holds what the engine was
told to listen for, like `hi-IN`.

These get conflated often and the result is a dashboard that cannot answer its
own question. A sitting set to `hi-IN` produces plenty of lines that are
entirely English; storing the locale as the language would label those Hindi
and the "code-mixed" count would always read zero. The script detector
(`app/core/text.py`) counts characters per Unicode block and calls a line mixed
when two scripts each clear 12% of its letters. The floor is there so one
borrowed word does not relabel a whole Hindi sentence.

### The recogniser hides the code-mixing, so it is recovered

This is the most interesting thing the project found, and it was found by
testing on a real microphone rather than by reasoning about it.

Chrome's `hi-IN` recogniser does not preserve English in Latin script. Say
*"I want to just check this latest update"* inside a Hindi sentence and it
comes back as:

> आई वांट टू जस्ट चेक थिस लेटेस्ट अपडेट

Every English word transliterated. A character count then reports one script,
the line gets labelled Devanagari, and the code-mixing this application exists
to show disappears — even though the speaker plainly switched language
mid-sentence.

`app/core/translit.py` recovers it. Each Devanagari token is romanised, reduced
to a rough consonant skeleton, and looked up against English words that Indian
speech actually borrows. वांट → *vaant* → `vnt` → **want**.

Precision matters more than recall here, because calling a Hindi word English
is a worse error than missing a borrowing, so three things hold it down:

- a blocklist of common Hindi words, checked first — मैं romanises to *main*,
  which collides with the English *main*, and it is far too common a word to
  risk;
- a curated loanword list rather than an English dictionary, since a full
  dictionary collides with ordinary Hindi constantly;
- a three-consonant minimum on the fuzzy path, with frequent short borrowings
  (चेक, कॉल, फाइल) spelled out exactly instead — at two consonants कान/*can*,
  बीस/*bus* and सिर/*sure* all collide.

Inflected forms are generated rather than listed — "वांटेड" is *wanted* — but
only for words that take them. Inflecting function words and time nouns
invented *thened*, *oring*, *yearing* and *erroring*, each of which promptly
collided with real Hindi. Base forms are indexed before generated ones, after
*memorying* claimed the key that मॉर्निंग needed.

Measured in `tests/test_translit.py`: **0 false positives** across 180 common
Hindi words, **100% recall** across 34 borrowings. The tests assert floors
rather than the exact figures — under 2% false positives, over 95% recall — so
there is room to extend the lexicon, but a change that buys recall by wrecking
precision fails.

In the dashboard a recovered word takes the English colour but is underlined,
because it is not written in Latin and the reader should be able to see that
the label is an inference rather than a character count. Hovering names the
word it was read as. `GET /api/analyse?text=…` runs the same analysis on any
line without storing it.

It is a heuristic and is presented as one. A production system would want a
transliteration model rather than a lexicon.

### Interim results are never stored

The socket sends two kinds of segment. Interim ones are the engine's current
guess, shown live and replaced as more audio arrives. Final ones are the engine
committing, and only those become rows.

The exception is deliberate: when a connection ends — "stop" pressed, tab
closed, network dropped — any trailing interim is committed, because otherwise
the last thing you said disappears. That is the most common way to lose a
phrase, so it is covered by tests on both paths.

### WebSocket protocol

Client to server:

```json
{"type": "start", "language": "hi-IN", "session_id": "optional"}
{"type": "text",  "text": "...", "is_final": false}
{"type": "stop"}
```

…or binary frames of 16-bit mono PCM when the server runs the Whisper backend.

Server to client:

```json
{"type": "ready",   "backend": "browser", "sends_audio": false, "session_id": "..."}
{"type": "interim", "text": "..."}
{"type": "final",   "transcript": {"id": 1, "text": "...", "language": "mixed", ...}}
{"type": "error",   "message": "...", "fatal": false}
{"type": "closed",  "saved": 3}
```

The client asks `GET /api/engine` on load to learn which direction to stream.

## API

| Method | Path | |
|---|---|---|
| `GET` | `/api/engine` | which backend is running, and whether to send audio |
| `GET` | `/api/analyse` | label a line and split it into runs, without storing it |
| `GET` | `/api/transcripts` | list, with `search`, `language`, `session_id`, `sort_by`, `order`, `limit`, `offset` |
| `GET` | `/api/transcripts/stats` | totals and a breakdown by script |
| `GET` | `/api/transcripts/{id}` | one transcript |
| `POST` | `/api/transcripts` | create |
| `PATCH` | `/api/transcripts/{id}` | update; omitted fields are left alone |
| `DELETE` | `/api/transcripts/{id}` | delete |
| `DELETE` | `/api/sessions/{session_id}` | delete a whole sitting |
| `GET` | `/healthz` | liveness |

Interactive docs at `/docs`.

## Deploying

The blueprint in `render.yaml` builds the Dockerfile on Render's free tier.
Postgres is left to you to supply: Render's free database expires after a
month, so Neon's free tier is the better pairing. Paste its connection string
into `DATABASE_URL` and leave `STT_BACKEND=browser` — the Whisper backend wants
more memory than a free instance has.

One deployment detail worth knowing: microphone access requires HTTPS. Render
and Neon both provide it; a plain-HTTP host will show a permission error no
matter what the code does.

## Tests

398 tests, no network and no database server required — they run against a
temporary SQLite file, and need nothing from `requirements-whisper.txt`.

```
tests/test_text.py             script detection and word counting
tests/test_config.py           settings, including Postgres URL normalisation
tests/test_transcripts_api.py  every CRUD path, validation and error case
tests/test_stream.py           the socket: handshake, interim, final, disconnect
tests/test_audio.py            PCM maths
tests/test_whisper_session.py  buffering and segmentation, with a stub model
tests/test_translit.py         romanisation, the borrowing heuristic, and its
                               measured precision and recall
```

Four bugs the suite caught, all worth keeping tests for. A client disconnect
was reported as a message rather than an exception, so the tail-commit never
ran and the last phrase was lost. The Whisper session's interim path decoded
buffers of pure silence, which makes Whisper invent words. The suite itself
needed numpy, which is an optional dependency — it passed on a machine that
happened to have it and failed on a clean checkout, which is the sort of thing
only a second machine ever tells you. And timestamps left the API without an
offset, so a browser read every UTC time as local and the dashboard showed
every row five and a half hours out in India, and correctly in London, which
is exactly how that bug survives review.

## What is not here

Worth stating plainly rather than leaving to be discovered:

- **No authentication.** Every visitor sees the same transcripts. A real
  deployment needs accounts and per-user rows.
- **No migrations.** The schema is created with `create_all`, which is enough
  for one table. A schema expected to change wants Alembic.
- **No text to speech.** The assignment lists it as optional and it is a
  different problem from the one that makes this interesting.
- **The Whisper path is untested on real hardware at scale.** Its logic is
  covered by tests with a stubbed model; the model itself was not run on a
  GPU here.
