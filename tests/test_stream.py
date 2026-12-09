"""Tests for the live transcription WebSocket.

These drive the socket the way the browser does and then check the database,
because the thing that matters is not only what comes back down the wire but
which segments ended up stored. Interim results must not be stored; final ones
must.
"""

import json


def drain_until(ws, kind: str, limit: int = 10) -> dict:
    """Read messages until one of ``kind`` arrives."""
    for _ in range(limit):
        message = json.loads(ws.receive_text())
        if message["type"] == kind:
            return message
    raise AssertionError(f"no {kind!r} message within {limit} messages")


class TestHandshake:
    def test_start_returns_ready_with_the_backend(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start", "language": "hi-IN"}))
            ready = drain_until(ws, "ready")
            assert ready["backend"] == "browser"
            assert ready["sends_audio"] is False
            assert ready["session_id"]

    def test_client_may_supply_its_own_session_id(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start", "session_id": "my-session"}))
            assert drain_until(ws, "ready")["session_id"] == "my-session"

    def test_an_overlong_session_id_is_ignored_in_favour_of_a_generated_one(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start", "session_id": "x" * 500}))
            session_id = drain_until(ws, "ready")["session_id"]
            assert session_id != "x" * 500
            assert len(session_id) <= 64


class TestInterimResults:
    def test_interim_text_comes_back_but_is_not_stored_while_streaming(self, client):
        """An interim result is the engine's guess and must not reach the table
        while it is still being revised.

        Checked inside the connection on purpose: closing the socket commits
        any trailing interim, which is deliberate and covered separately.
        """
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            drain_until(ws, "ready")
            ws.send_text(json.dumps({"type": "text", "text": "मुझे meet", "is_final": False}))
            interim = drain_until(ws, "interim")
            assert interim["text"] == "मुझे meet"

            assert client.get("/api/transcripts").json()["total"] == 0

    def test_a_revised_interim_replaces_rather_than_accumulates(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            drain_until(ws, "ready")
            for guess in ("मुझे", "मुझे meet", "मुझे meeting"):
                ws.send_text(json.dumps({"type": "text", "text": guess, "is_final": False}))
                assert drain_until(ws, "interim")["text"] == guess

            assert client.get("/api/transcripts").json()["total"] == 0
            ws.send_text(json.dumps({"type": "stop"}))
            # Only the last guess is committed, not all three.
            assert drain_until(ws, "closed")["saved"] == 1

        items = client.get("/api/transcripts").json()["items"]
        assert [i["text"] for i in items] == ["मुझे meeting"]

    def test_empty_interim_produces_nothing(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            drain_until(ws, "ready")
            ws.send_text(json.dumps({"type": "text", "text": "   ", "is_final": False}))
            ws.send_text(json.dumps({"type": "stop"}))
            assert drain_until(ws, "closed")["saved"] == 0


class TestFinalResults:
    def test_final_text_is_stored_and_echoed_with_its_row(self, client, hinglish):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start", "language": "hi-IN"}))
            drain_until(ws, "ready")
            ws.send_text(json.dumps({"type": "text", "text": hinglish, "is_final": True}))
            final = drain_until(ws, "final")

        row = final["transcript"]
        assert row["text"] == hinglish
        assert row["source"] == "browser"
        assert row["word_count"] == 8
        assert row["id"] > 0

        listed = client.get("/api/transcripts").json()
        assert listed["total"] == 1
        assert listed["items"][0]["text"] == hinglish

    def test_several_finals_share_one_session_id(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            session_id = drain_until(ws, "ready")["session_id"]
            for phrase in ("first phrase", "second phrase", "third phrase"):
                ws.send_text(json.dumps({"type": "text", "text": phrase, "is_final": True}))
                drain_until(ws, "final")

        body = client.get(f"/api/transcripts?session_id={session_id}").json()
        assert body["total"] == 3

    def test_the_label_describes_the_text_and_the_locale_is_kept_separately(self, client):
        """A session set to hi-IN produces all-English lines all the time, so
        the label has to come from the text while the locale records what the
        engine was told to listen for."""
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start", "language": "hi-IN"}))
            drain_until(ws, "ready")
            ws.send_text(
                json.dumps({"type": "text", "text": "send the invoice", "is_final": True})
            )
            final = drain_until(ws, "final")

        row = final["transcript"]
        assert row["language"] == "latin"
        assert row["locale"] == "hi-IN"

    def test_a_code_mixed_line_is_labelled_mixed(self, client, hinglish):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start", "language": "hi-IN"}))
            drain_until(ws, "ready")
            ws.send_text(json.dumps({"type": "text", "text": hinglish, "is_final": True}))
            final = drain_until(ws, "final")
        assert final["transcript"]["language"] == "mixed"

    def test_locale_is_null_when_the_client_never_declared_one(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            drain_until(ws, "ready")
            ws.send_text(json.dumps({"type": "text", "text": "नमस्ते", "is_final": True}))
            final = drain_until(ws, "final")
        assert final["transcript"]["locale"] is None
        assert final["transcript"]["language"] == "devanagari"


class TestStop:
    def test_stop_reports_how_many_were_saved(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            drain_until(ws, "ready")
            for phrase in ("one", "two"):
                ws.send_text(json.dumps({"type": "text", "text": phrase, "is_final": True}))
                drain_until(ws, "final")
            ws.send_text(json.dumps({"type": "stop"}))
            assert drain_until(ws, "closed")["saved"] == 2

    def test_a_trailing_interim_is_committed_on_stop(self, client):
        """Stopping right after speaking must not lose the last phrase.

        The engine often has an interim result it never finalised when the user
        hits stop, and dropping it is the bug this guards against.
        """
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            drain_until(ws, "ready")
            ws.send_text(
                json.dumps({"type": "text", "text": "unfinished thought", "is_final": False})
            )
            drain_until(ws, "interim")
            ws.send_text(json.dumps({"type": "stop"}))
            closed = drain_until(ws, "closed")

        assert closed["saved"] == 1
        assert client.get("/api/transcripts").json()["items"][0]["text"] == "unfinished thought"

    def test_an_interim_already_finalised_is_not_saved_twice(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            drain_until(ws, "ready")
            ws.send_text(json.dumps({"type": "text", "text": "hello the", "is_final": False}))
            drain_until(ws, "interim")
            ws.send_text(json.dumps({"type": "text", "text": "hello there", "is_final": True}))
            drain_until(ws, "final")
            ws.send_text(json.dumps({"type": "stop"}))
            assert drain_until(ws, "closed")["saved"] == 1

        assert client.get("/api/transcripts").json()["total"] == 1


class TestProtocolErrors:
    def test_malformed_json_is_reported_without_closing(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text("{not json")
            error = drain_until(ws, "error")
            assert error["fatal"] is False
            # The socket still works afterwards.
            ws.send_text(json.dumps({"type": "start"}))
            assert drain_until(ws, "ready")

    def test_a_json_array_is_rejected(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps([1, 2, 3]))
            assert drain_until(ws, "error")["fatal"] is False

    def test_unknown_message_type_is_reported(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "levitate"}))
            assert "levitate" in drain_until(ws, "error")["message"]

    def test_non_string_text_is_rejected(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            drain_until(ws, "ready")
            ws.send_text(json.dumps({"type": "text", "text": 42, "is_final": True}))
            assert drain_until(ws, "error")["fatal"] is False

    def test_an_overlong_frame_is_refused(self, client):
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "text", "text": "x" * 40_000}))
            assert "too large" in drain_until(ws, "error")["message"]

    def test_audio_sent_to_the_browser_backend_is_a_fatal_mismatch(self, client):
        """Streaming audio at a server configured for browser recognition is a
        disagreement about the protocol, and saying so beats transcribing
        nothing and looking broken."""
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            drain_until(ws, "ready")
            ws.send_bytes(b"\x00\x01" * 100)
            error = drain_until(ws, "error")
            assert error["fatal"] is True
            assert "browser" in error["message"]

    def test_text_before_start_still_works(self, client):
        """A client that skips the handshake should not be punished for it; the
        session is created lazily."""
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "text", "text": "no handshake", "is_final": True}))
            final = drain_until(ws, "final")
            assert final["transcript"]["text"] == "no handshake"


class TestDisconnect:
    def test_dropping_the_connection_still_commits_the_tail(self, client):
        """A closed tab is the common case, not an edge case."""
        with client.websocket_connect("/ws/transcribe") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            drain_until(ws, "ready")
            ws.send_text(json.dumps({"type": "text", "text": "lost words", "is_final": False}))
            drain_until(ws, "interim")
            # Leaving the context manager closes without sending "stop".

        body = client.get("/api/transcripts").json()
        assert body["total"] == 1
        assert body["items"][0]["text"] == "lost words"
