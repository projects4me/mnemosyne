"""The FastAPI application: builds the app and mounts the routers. No side effects on import."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.config import Settings
from app.factories.access import build_caller_resolver
from app.factories.gaia import build_gaia_client
from app.factories.health import build_health_check
from app.factories.schedule import build_scheduler
from app.routers import health
from app.routers.errors import install_error_handlers


def create_app(settings: Settings | None = None) -> FastAPI:
    """A configured application instance (uvicorn --factory); factories wire `settings` into services."""
    settings = settings or Settings()
    gaia = build_gaia_client(settings)
    scheduler = build_scheduler(settings, gaia)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if scheduler is not None:
            scheduler.start()
        try:
            yield
        finally:
            if scheduler is not None:
                await scheduler.stop()
            await gaia.aclose()

    app = FastAPI(title="Mnemosyne", version=__version__, lifespan=lifespan)
    app.state.health_check = build_health_check(settings)
    app.state.caller_resolver = build_caller_resolver(settings, gaia)
    install_error_handlers(app)
    app.include_router(health.router)
    return app
