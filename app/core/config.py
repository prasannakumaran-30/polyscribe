"""Application settings, read from the environment.

Everything the app needs to run is expressed here so that deployment is a
matter of setting environment variables rather than editing code.
"""

from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "PolyScribe"

    # Postgres in every real environment. The SQLite default exists so that
    # `pytest` and a first local run work without standing up a database.
    database_url: str = "sqlite+pysqlite:///./polyscribe.db"

    # Which transcription engine the server advertises to the client.
    #
    #   browser - recognition happens in the browser via the Web Speech API and
    #             the server persists the text it is handed. No model to host,
    #             genuinely real-time, and what the public demo runs on.
    #   whisper - the browser streams raw audio and the server transcribes it
    #             with a locally hosted Whisper model. Fully open source, and
    #             the reason the audio frames in the socket protocol exist.
    stt_backend: Literal["browser", "whisper"] = "browser"

    # Whisper settings, ignored unless stt_backend == "whisper".
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"

    # How much audio to buffer before handing a chunk to Whisper. Shorter is
    # more responsive but gives the model less context to work with; around two
    # seconds is the usual compromise.
    whisper_chunk_seconds: float = 2.0

    # Audio the browser is asked to capture. Whisper expects 16 kHz mono.
    audio_sample_rate: int = 16000

    # Longest single transcript the API will accept, in characters.
    max_transcript_chars: int = 20000

    # Lecture notes. Any OpenAI-compatible chat endpoint works: Groq's free tier
    # is the default because it is fast and needs no card, but OpenAI, Gemini's
    # compatibility endpoint, or a local Ollama are one variable away. With no
    # key set the notes feature reports itself as off instead of failing.
    llm_api_key: str = ""
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "llama-3.3-70b-versatile"
    llm_timeout_seconds: float = 60.0

    # Longest transcript, in characters, sent to the model in one go. A
    # one-hour lecture is roughly 50k characters; anything longer is trimmed
    # from the middle so the opening and the wrap-up both survive.
    notes_max_input_chars: int = 60000

    # Comma-separated list, or "*" for any origin.
    cors_origins: str = "*"

    @field_validator("database_url")
    @classmethod
    def normalise_driver(cls, url: str) -> str:
        """Point Postgres URLs at psycopg 3, which is the driver installed here.

        Hosting providers hand out ``postgres://`` or ``postgresql://``, and
        SQLAlchemy reads both as a request for psycopg 2. That fails at startup
        with a driver error that looks nothing like the real problem, so the
        scheme is rewritten rather than documented as a gotcha.
        """
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        return url

    @property
    def cors_origin_list(self) -> list[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def notes_enabled(self) -> bool:
        return bool(self.llm_api_key.strip())

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
