"""Application entry point."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import routes
from app.core.config import get_settings
from app.db.models import Base
from app.db.session import engine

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

    yield


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        description="Transcript storage and retrieval.",
        version="0.1.0",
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

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict:
        """Liveness probe. Hosting platforms poll this to decide if the
        container is up, so it stays cheap and touches nothing."""
        return {"status": "ok"}

    return app


app = create_app()
