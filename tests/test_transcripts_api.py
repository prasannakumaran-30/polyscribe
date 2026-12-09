"""Tests for the transcript CRUD endpoints."""


def create(client, **overrides):
    payload = {"text": "hello world", "source": "manual"}
    payload.update(overrides)
    return client.post("/api/transcripts", json=payload)


class TestCreate:
    def test_creates_and_returns_the_row(self, client):
        response = create(client, text="book a cab")
        assert response.status_code == 201
        body = response.json()
        assert body["text"] == "book a cab"
        assert body["id"] > 0
        assert body["created_at"]

    def test_derives_word_count(self, client):
        body = create(client, text="one two three four").json()
        assert body["word_count"] == 4

    def test_detects_language_when_not_given(self, client, hinglish):
        body = create(client, text=hinglish).json()
        assert body["language"] == "mixed"

    def test_respects_explicit_language(self, client):
        body = create(client, text="hello", language="hi-IN").json()
        assert body["language"] == "hi-IN"

    def test_strips_surrounding_whitespace(self, client):
        body = create(client, text="   padded   ").json()
        assert body["text"] == "padded"

    def test_rejects_blank_text(self, client):
        assert create(client, text="     ").status_code == 422

    def test_rejects_empty_text(self, client):
        assert create(client, text="").status_code == 422

    def test_rejects_unknown_source(self, client):
        assert create(client, source="telepathy").status_code == 422

    def test_rejects_negative_duration(self, client):
        assert create(client, duration_ms=-5).status_code == 422


class TestLocale:
    def test_locale_is_stored_alongside_the_detected_label(self, client, hinglish):
        body = create(client, text=hinglish, locale="hi-IN").json()
        assert body["locale"] == "hi-IN"
        assert body["language"] == "mixed"

    def test_locale_defaults_to_null(self, client):
        assert create(client).json()["locale"] is None

    def test_locale_can_be_patched(self, client):
        created = create(client).json()
        body = client.patch(
            f"/api/transcripts/{created['id']}", json={"locale": "en-IN"}
        ).json()
        assert body["locale"] == "en-IN"


class TestRead:
    def test_fetches_by_id(self, client):
        created = create(client, text="find me").json()
        response = client.get(f"/api/transcripts/{created['id']}")
        assert response.status_code == 200
        assert response.json()["text"] == "find me"

    def test_missing_id_is_404(self, client):
        assert client.get("/api/transcripts/999999").status_code == 404


class TestList:
    def test_empty_list(self, client):
        body = client.get("/api/transcripts").json()
        assert body["items"] == []
        assert body["total"] == 0

    def test_returns_newest_first_by_default(self, client):
        for text in ("first", "second", "third"):
            create(client, text=text)
        items = client.get("/api/transcripts").json()["items"]
        assert [i["text"] for i in items] == ["third", "second", "first"]

    def test_ascending_order(self, client):
        for text in ("first", "second"):
            create(client, text=text)
        items = client.get("/api/transcripts?order=asc").json()["items"]
        assert [i["text"] for i in items] == ["first", "second"]

    def test_pagination_reports_total_not_page_size(self, client):
        for i in range(5):
            create(client, text=f"row {i}")
        body = client.get("/api/transcripts?limit=2&offset=0").json()
        assert len(body["items"]) == 2
        assert body["total"] == 5

    def test_offset_moves_the_window(self, client):
        for i in range(5):
            create(client, text=f"row {i}")
        page_one = client.get("/api/transcripts?limit=2&offset=0").json()["items"]
        page_two = client.get("/api/transcripts?limit=2&offset=2").json()["items"]
        assert {i["id"] for i in page_one}.isdisjoint({i["id"] for i in page_two})

    def test_search_filters_by_substring(self, client):
        create(client, text="book a cab")
        create(client, text="cancel the meeting")
        body = client.get("/api/transcripts?search=cab").json()
        assert body["total"] == 1
        assert body["items"][0]["text"] == "book a cab"

    def test_search_matches_devanagari(self, client):
        create(client, text="मुझे बैठक चाहिए")
        create(client, text="hello world")
        body = client.get("/api/transcripts", params={"search": "बैठक"}).json()
        assert body["total"] == 1

    def test_filter_by_language(self, client):
        create(client, text="hello world", language="en-IN")
        create(client, text="नमस्ते दुनिया", language="hi-IN")
        body = client.get("/api/transcripts?language=hi-IN").json()
        assert body["total"] == 1

    def test_filter_by_session(self, client):
        create(client, text="a", session_id="s1")
        create(client, text="b", session_id="s2")
        body = client.get("/api/transcripts?session_id=s1").json()
        assert body["total"] == 1
        assert body["items"][0]["text"] == "a"

    def test_sort_by_word_count(self, client):
        create(client, text="one")
        create(client, text="one two three")
        items = client.get("/api/transcripts?sort_by=word_count&order=desc").json()["items"]
        assert items[0]["word_count"] == 3

    def test_unknown_sort_column_is_rejected(self, client):
        response = client.get("/api/transcripts?sort_by=text; DROP TABLE transcripts")
        assert response.status_code == 400

    def test_limit_above_maximum_is_rejected(self, client):
        assert client.get("/api/transcripts?limit=9999").status_code == 422


class TestUpdate:
    def test_updates_text(self, client):
        created = create(client, text="old text").json()
        response = client.patch(
            f"/api/transcripts/{created['id']}", json={"text": "new text"}
        )
        assert response.status_code == 200
        assert response.json()["text"] == "new text"

    def test_recomputes_word_count_on_edit(self, client):
        created = create(client, text="one").json()
        body = client.patch(
            f"/api/transcripts/{created['id']}", json={"text": "one two three"}
        ).json()
        assert body["word_count"] == 3

    def test_redetects_language_on_edit(self, client, hinglish):
        created = create(client, text="hello world").json()
        assert created["language"] == "latin"
        body = client.patch(f"/api/transcripts/{created['id']}", json={"text": hinglish}).json()
        assert body["language"] == "mixed"

    def test_explicit_language_survives_an_edit(self, client, hinglish):
        created = create(client, text="hello").json()
        body = client.patch(
            f"/api/transcripts/{created['id']}",
            json={"text": hinglish, "language": "hi-IN"},
        ).json()
        assert body["language"] == "hi-IN"

    def test_omitted_fields_are_left_alone(self, client):
        created = create(client, text="keep me", session_id="s1").json()
        body = client.patch(
            f"/api/transcripts/{created['id']}", json={"duration_ms": 1200}
        ).json()
        assert body["text"] == "keep me"
        assert body["session_id"] == "s1"
        assert body["duration_ms"] == 1200

    def test_explicit_null_clears_a_field(self, client):
        created = create(client, text="x", session_id="s1").json()
        body = client.patch(
            f"/api/transcripts/{created['id']}", json={"session_id": None}
        ).json()
        assert body["session_id"] is None

    def test_rejects_blank_text(self, client):
        created = create(client).json()
        response = client.patch(f"/api/transcripts/{created['id']}", json={"text": "   "})
        assert response.status_code == 422

    def test_missing_id_is_404(self, client):
        assert client.patch("/api/transcripts/999999", json={"text": "x"}).status_code == 404


class TestDelete:
    def test_deletes_and_is_then_gone(self, client):
        created = create(client).json()
        assert client.delete(f"/api/transcripts/{created['id']}").status_code == 204
        assert client.get(f"/api/transcripts/{created['id']}").status_code == 404

    def test_missing_id_is_404(self, client):
        assert client.delete("/api/transcripts/999999").status_code == 404

    def test_deleting_a_session_removes_only_its_rows(self, client):
        create(client, text="a", session_id="s1")
        create(client, text="b", session_id="s1")
        create(client, text="c", session_id="s2")
        response = client.delete("/api/sessions/s1")
        assert response.status_code == 200
        assert response.json()["deleted"] == 2
        assert client.get("/api/transcripts").json()["total"] == 1

    def test_deleting_an_unknown_session_is_404(self, client):
        assert client.delete("/api/sessions/nope").status_code == 404


class TestTimestamps:
    """Timestamps must leave the API carrying an offset.

    Regression test. SQLite has no timezone type and returns naive datetimes;
    serialised without an offset, a browser reads a UTC timestamp as local and
    every row in the dashboard shows the wrong hour — five and a half hours out
    in India, and correct in London, so it survives a careless review.
    """

    def test_created_at_is_offset_aware(self, client):
        body = create(client).json()
        assert body["created_at"].endswith("Z") or "+" in body["created_at"][10:]

    def test_updated_at_is_offset_aware(self, client):
        body = create(client).json()
        assert body["updated_at"].endswith("Z") or "+" in body["updated_at"][10:]

    def test_listed_rows_are_offset_aware(self, client):
        create(client)
        item = client.get("/api/transcripts").json()["items"][0]
        assert item["created_at"].endswith("Z") or "+" in item["created_at"][10:]

    def test_a_patched_row_keeps_its_offset(self, client):
        created = create(client).json()
        body = client.patch(f"/api/transcripts/{created['id']}", json={"text": "new"}).json()
        assert body["updated_at"].endswith("Z") or "+" in body["updated_at"][10:]

    def test_the_timestamp_parses_back_to_the_same_instant(self, client):
        from datetime import datetime, timezone

        body = create(client).json()
        parsed = datetime.fromisoformat(body["created_at"].replace("Z", "+00:00"))
        assert parsed.tzinfo is not None
        # Written moments ago, so it must be close to now in UTC.
        drift = abs((datetime.now(timezone.utc) - parsed).total_seconds())
        assert drift < 60


class TestStats:
    def test_empty_stats(self, client):
        body = client.get("/api/transcripts/stats").json()
        assert body == {
            "total_transcripts": 0,
            "total_words": 0,
            "sessions": 0,
            "by_language": {},
        }

    def test_totals_and_language_breakdown(self, client):
        create(client, text="one two", language="en-IN")
        create(client, text="three four five", language="en-IN")
        create(client, text="नमस्ते", language="hi-IN", session_id="s1")
        body = client.get("/api/transcripts/stats").json()
        assert body["total_transcripts"] == 3
        assert body["total_words"] == 6
        assert body["sessions"] == 1
        assert body["by_language"] == {"en-IN": 2, "hi-IN": 1}


class TestOps:
    def test_healthz(self, client):
        body = client.get("/healthz").json()
        assert body["status"] == "ok"

    def test_engine_info_describes_the_browser_backend(self, client):
        body = client.get("/api/engine").json()
        assert body["backend"] == "browser"
        assert body["sends_audio"] is False

    def test_openapi_schema_builds(self, client):
        assert client.get("/openapi.json").status_code == 200
