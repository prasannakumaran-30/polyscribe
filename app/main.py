"""Application entry point."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import routes, stream
from app.core.config import get_settings
from app.db.models import Base
from app.db.session import engine
from app.stt import get_backend

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
)
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()

    # create_all is enough for a single-table schema. A project that expects the
    # schema to change over time would want Alembic instead; the tradeoff is
    # noted in the README rather than pretended away.
    Base.metadata.create_all(bind=engine)
    logger.info("schema ready on %s", "sqlite" if settings.is_sqlite else "postgres")

    backend = get_backend()
    try:
        await backend.warmup()
    except Exception:
        # A missing speech model should not stop the dashboard and the API from
        # serving; the socket will report the problem when someone records.
        logger.exception("transcription backend warmup failed")
    logger.info("transcription backend: %s", backend.name)

    yield


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        description=(
            "Real-time multilingual speech-to-text with a transcript dashboard. "
            "Recognition runs either in the browser or against a self-hosted Whisper model."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(routes.router)
    app.include_router(stream.router)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict:
        """Liveness probe. Hosting platforms poll this to decide if the
        container is up, so it stays cheap and touches nothing."""
        return {"status": "ok", "backend": get_backend().name}

    return app


app = create_app()
