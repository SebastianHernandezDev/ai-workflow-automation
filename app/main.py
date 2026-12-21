"""Application factory. Run with: uvicorn app.main:create_app --factory"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from sqlalchemy import Engine

from app.api.deps import require_api_key
from app.api.errors import register_error_handlers
from app.api.middleware import BodySizeLimitMiddleware, RequestIdMiddleware
from app.api.routes import documents, health, messages, profiles
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import create_db_engine, create_session_factory
from app.processing.storage import FileStorage, LocalFileStorage

# Room for multipart boundaries and form fields around the file itself.
MULTIPART_OVERHEAD_BYTES = 64 * 1024


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    storage: FileStorage | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    owns_engine = engine is None
    engine = engine or create_db_engine(settings.database_url.get_secret_value())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if owns_engine:
            engine.dispose()

    docs_enabled = settings.app_env != "production"
    app = FastAPI(
        title="AI Workflow Automation",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.state.storage = storage or LocalFileStorage(settings.storage_dir)

    register_error_handlers(app)
    # Added last = outermost: the request id exists before the size check runs.
    app.add_middleware(
        BodySizeLimitMiddleware, max_bytes=settings.max_upload_bytes + MULTIPART_OVERHEAD_BYTES
    )
    app.add_middleware(RequestIdMiddleware)

    app.include_router(health.router)
    protected = [Depends(require_api_key)]
    for module in (documents, messages, profiles):
        app.include_router(module.router, prefix="/api/v1", dependencies=protected)

    if settings.app_env != "test":
        configure_logging()
    return app
