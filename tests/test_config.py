"""Tests for settings handling."""

import pytest

from app.core.config import Settings


class TestDatabaseUrlNormalisation:
    @pytest.mark.parametrize(
        "given",
        [
            "postgres://user:pw@host:5432/db",
            "postgresql://user:pw@host:5432/db",
            "postgresql+psycopg://user:pw@host:5432/db",
        ],
    )
    def test_every_postgres_spelling_lands_on_psycopg3(self, given):
        """Providers hand out all three; SQLAlchemy reads the first two as a
        request for psycopg 2, which is not installed."""
        settings = Settings(database_url=given)
        assert settings.database_url.startswith("postgresql+psycopg://")
        assert settings.database_url.endswith("user:pw@host:5432/db")

    def test_credentials_containing_the_scheme_text_survive(self):
        settings = Settings(database_url="postgres://u:postgres://x@host/db")
        assert settings.database_url == "postgresql+psycopg://u:postgres://x@host/db"

    def test_sqlite_is_left_alone(self):
        settings = Settings(database_url="sqlite+pysqlite:///./local.db")
        assert settings.database_url == "sqlite+pysqlite:///./local.db"
        assert settings.is_sqlite is True

    def test_postgres_is_not_sqlite(self):
        assert Settings(database_url="postgres://u:p@h/db").is_sqlite is False


class TestCorsOrigins:
    def test_star_means_any_origin(self):
        assert Settings(cors_origins="*").cors_origin_list == ["*"]

    def test_a_comma_separated_list_is_split_and_trimmed(self):
        settings = Settings(cors_origins="https://a.com, https://b.com ")
        assert settings.cors_origin_list == ["https://a.com", "https://b.com"]

    def test_empty_entries_are_dropped(self):
        assert Settings(cors_origins="https://a.com,,").cors_origin_list == ["https://a.com"]


class TestBackendSelection:
    def test_default_backend_is_the_browser(self):
        assert Settings().stt_backend == "browser"

    def test_whisper_is_accepted(self):
        assert Settings(stt_backend="whisper").stt_backend == "whisper"

    def test_an_unknown_backend_is_rejected_at_startup(self):
        """Better a clear failure on boot than a socket that never transcribes."""
        with pytest.raises(ValueError):
            Settings(stt_backend="telepathy")
