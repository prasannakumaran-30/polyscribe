"""Test fixtures.

Each test gets its own empty SQLite database in a temporary directory, so tests
neither share state nor need a running Postgres. The code under test is the same
either way; only the engine differs.
"""

import os
import tempfile
from collections.abc import Iterator

import pytest

# Set before anything imports the settings, because the engine is built at
# import time from whatever the environment says.
_TMP = tempfile.mkdtemp(prefix="polyscribe-tests-")
os.environ.setdefault("DATABASE_URL", f"sqlite+pysqlite:///{_TMP}/test.db")
os.environ.setdefault("STT_BACKEND", "browser")

from fastapi.testclient import TestClient  # noqa: E402

from app.db.models import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_schema() -> Iterator[None]:
    """Drop and recreate the tables around every test."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db() -> Iterator[object]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def hinglish() -> str:
    """A code-mixed sentence, which is the case the app exists for."""
    return "मुझे एक meeting schedule करनी है kal morning"
