"""The FastAPI application: builds the app and mounts the routers. No side effects on import."""

from fastapi import FastAPI

from app import __version__
from app.config import Settings
from app.factories.health import build_health_check
from app.routers import health


def create_app(settings: Settings | None = None) -> FastAPI:
    """A configured application instance (uvicorn --factory); factories wire `settings` into services."""
    app = FastAPI(title="Mnemosyne", version=__version__)
    app.state.health_check = build_health_check(settings or Settings())
    app.include_router(health.router)
    return app
