"""Lecture notes: the writer on its own, and the endpoints around it.

The model is never called for real. ``write_notes`` is tested against a fake
``httpx.post``, and the endpoints against a fake ``write_notes``, so the
suite stays offline and free.
"""

import json

import httpx
import pytest

from app.core.config import get_settings
from app.notes import writer
from app.notes.writer import NotesError, WrittenNotes, parse_reply, trim_middle

LECTURE = (
    "आज हम normalization के बारे में बात करेंगे. first normal form means every "
    "column holds one value. second normal form removes partial dependency on a "
    "composite key. third normal form removes transitive dependency. exam में "
    "यह question ज़रूर आएगा so please revise it properly."
)


@pytest.fixture
def notes_on(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    return settings


@pytest.fixture
def notes_off(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "")
    return settings


def record(client, text, session_id="lec-1"):
    response = client.post(
        "/api/transcripts", json={"text": text, "session_id": session_id}
    )
    assert response.status_code == 201
    return response.json()


def fake_notes(title="Database normalization"):
    return WrittenNotes(
        title=title,
        summary="Covers 1NF, 2NF and 3NF.",
        notes="## Normal forms\n- 1NF: atomic values",
        key_terms=["1NF", "2NF", "3NF"],
        model="fake-model",
    )


# ──────────────────────────────── the writer ───────────────────────────────


class TestTrimMiddle:
    def test_short_text_untouched(self):
        assert trim_middle("hello", 100) == "hello"

    def test_keeps_both_ends(self):
        text = "START " + "x" * 1000 + " END"
        out = trim_middle(text, 200)
        assert len(out) <= 200
        assert out.startswith("START")
        assert out.endswith("END")
        assert "omitted" in out


class TestParseReply:
    def test_clean_json(self):
        reply = json.dumps(
            {"title": "T", "summary": "S", "notes": "## N", "key_terms": ["a", "b"]}
        )
        notes = parse_reply(reply, "m")
        assert notes.title == "T"
        assert notes.key_terms == ["a", "b"]
        assert notes.model == "m"

    def test_json_inside_code_fence(self):
        reply = 'Here you go:\n```json\n{"title": "T", "summary": "S", "notes": "N"}\n```'
        assert parse_reply(reply, "m").notes == "N"

    def test_missing_title_gets_default(self):
        notes = parse_reply('{"summary": "S", "notes": "N"}', "m")
        assert notes.title == "Untitled lecture"

    def test_bad_key_terms_ignored(self):
        notes = parse_reply('{"summary": "S", "notes": "N", "key_terms": "oops"}', "m")
        assert notes.key_terms == []

    def test_key_terms_capped(self):
        terms = [f"t{i}" for i in range(30)]
        reply = json.dumps({"summary": "S", "notes": "N", "key_terms": terms})
        assert len(parse_reply(reply, "m").key_terms) == 12

    @pytest.mark.parametrize("reply", ["no json here", "{not valid", "[1, 2]", "{}"])
    def test_unusable_replies_raise(self, reply):
        with pytest.raises(NotesError):
            parse_reply(reply, "m")


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body) if not isinstance(body, str) else body

    def json(self):
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body


class TestWriteNotes:
    def test_off_without_key(self, notes_off):
        with pytest.raises(NotesError, match="LLM_API_KEY"):
            writer.write_notes(LECTURE, notes_off)

    def test_sends_openai_style_request(self, notes_on, monkeypatch):
        seen = {}

        def fake_post(url, json, headers, timeout):
            seen.update(url=url, body=json, headers=headers)
            content = '{"title": "T", "summary": "S", "notes": "N", "key_terms": []}'
            return FakeResponse(200, {"choices": [{"message": {"content": content}}]})

        monkeypatch.setattr(writer.httpx, "post", fake_post)
        notes = writer.write_notes(LECTURE, notes_on)

        assert notes.title == "T"
        assert seen["url"].endswith("/chat/completions")
        assert seen["headers"]["Authorization"] == "Bearer test-key"
        assert seen["body"]["model"] == notes_on.llm_model
        assert "normalization" in seen["body"]["messages"][1]["content"]

    @pytest.mark.parametrize(
        "status_code, expected",
        [(401, "API key"), (429, "rate limited"), (500, "error \\(500\\)")],
    )
    def test_http_errors_become_readable(self, notes_on, monkeypatch, status_code, expected):
        monkeypatch.setattr(
            writer.httpx, "post", lambda *a, **k: FakeResponse(status_code, {"error": "x"})
        )
        with pytest.raises(NotesError, match=expected):
            writer.write_notes(LECTURE, notes_on)

    def test_timeout(self, notes_on, monkeypatch):
        def slow(*a, **k):
            raise httpx.ReadTimeout("slow")

        monkeypatch.setattr(writer.httpx, "post", slow)
        with pytest.raises(NotesError, match="too long"):
            writer.write_notes(LECTURE, notes_on)

    def test_unreadable_body(self, notes_on, monkeypatch):
        monkeypatch.setattr(writer.httpx, "post", lambda *a, **k: FakeResponse(200, "garbage"))
        with pytest.raises(NotesError, match="could not read"):
            writer.write_notes(LECTURE, notes_on)


# ─────────────────────────────── the endpoints ─────────────────────────────


class TestSessionsList:
    def test_empty(self, client):
        body = client.get("/api/sessions").json()
        assert body["items"] == []

    def test_groups_by_session(self, client):
        record(client, "first line of lecture one", "a")
        record(client, "second line of lecture one", "a")
        record(client, "only line of lecture two", "b")
        client.post("/api/transcripts", json={"text": "typed by hand, no session"})

        items = client.get("/api/sessions").json()["items"]
        by_id = {i["session_id"]: i for i in items}
        assert set(by_id) == {"a", "b"}
        assert by_id["a"]["lines"] == 2
        assert by_id["a"]["preview"] == "first line of lecture one"
        assert by_id["a"]["has_notes"] is False

    def test_reports_whether_notes_are_on(self, client, notes_off):
        assert client.get("/api/sessions").json()["notes_enabled"] is False


class TestMakeNotes:
    def test_refused_when_off(self, client, notes_off):
        record(client, LECTURE)
        response = client.post("/api/sessions/lec-1/notes")
        assert response.status_code == 503

    def test_unknown_session(self, client, notes_on):
        assert client.post("/api/sessions/nope/notes").status_code == 404

    def test_too_short(self, client, notes_on):
        record(client, "hello there")
        response = client.post("/api/sessions/lec-1/notes")
        assert response.status_code == 422
        assert "too short" in response.json()["detail"]

    def test_makes_and_stores_notes(self, client, notes_on, monkeypatch):
        seen = {}

        def fake_write(text, settings):
            seen["text"] = text
            return fake_notes()

        monkeypatch.setattr("app.api.routes.write_notes", fake_write)
        record(client, LECTURE[:120])
        record(client, LECTURE[120:])

        response = client.post("/api/sessions/lec-1/notes")
        assert response.status_code == 200
        body = response.json()
        assert body["title"] == "Database normalization"
        assert body["key_terms"] == ["1NF", "2NF", "3NF"]
        assert body["source_lines"] == 2
        # Lines are joined in the order they were spoken.
        assert seen["text"].index("normalization") < seen["text"].index("revise")

        stored = client.get("/api/sessions/lec-1/notes").json()
        assert stored["notes"] == body["notes"]

        session = client.get("/api/sessions").json()["items"][0]
        assert session["has_notes"] is True
        assert session["notes_title"] == "Database normalization"
        assert session["notes_stale"] is False

    def test_regenerating_replaces(self, client, notes_on, monkeypatch):
        titles = iter(["First draft", "Second draft"])
        monkeypatch.setattr(
            "app.api.routes.write_notes", lambda text, s: fake_notes(next(titles))
        )
        record(client, LECTURE)
        client.post("/api/sessions/lec-1/notes")
        client.post("/api/sessions/lec-1/notes")

        assert client.get("/api/sessions/lec-1/notes").json()["title"] == "Second draft"

    def test_stale_after_more_lines(self, client, notes_on, monkeypatch):
        monkeypatch.setattr("app.api.routes.write_notes", lambda text, s: fake_notes())
        record(client, LECTURE)
        client.post("/api/sessions/lec-1/notes")
        record(client, "one more thing before you go")

        assert client.get("/api/sessions").json()["items"][0]["notes_stale"] is True

    def test_model_failure_is_502(self, client, notes_on, monkeypatch):
        def broken(text, settings):
            raise NotesError("The notes model is rate limited right now. Try again in a minute.")

        monkeypatch.setattr("app.api.routes.write_notes", broken)
        record(client, LECTURE)
        response = client.post("/api/sessions/lec-1/notes")
        assert response.status_code == 502
        assert "rate limited" in response.json()["detail"]
        assert client.get("/api/sessions/lec-1/notes").status_code == 404


class TestDeleteNotes:
    def test_delete_notes_only(self, client, notes_on, monkeypatch):
        monkeypatch.setattr("app.api.routes.write_notes", lambda text, s: fake_notes())
        record(client, LECTURE)
        client.post("/api/sessions/lec-1/notes")

        assert client.delete("/api/sessions/lec-1/notes").status_code == 204
        assert client.get("/api/sessions/lec-1/notes").status_code == 404
        # The transcript itself is untouched.
        assert client.get("/api/transcripts").json()["total"] == 1

    def test_delete_missing(self, client):
        assert client.delete("/api/sessions/nope/notes").status_code == 404

    def test_deleting_session_takes_notes_with_it(self, client, notes_on, monkeypatch):
        monkeypatch.setattr("app.api.routes.write_notes", lambda text, s: fake_notes())
        record(client, LECTURE)
        client.post("/api/sessions/lec-1/notes")

        client.delete("/api/sessions/lec-1")
        assert client.get("/api/sessions/lec-1/notes").status_code == 404
