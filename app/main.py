"""The FastAPI application: builds the app and mounts the routers. No side effects on import."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.adapters.database import create_db_engine
from app.config import Settings
from app.factories.access import build_caller_resolver
from app.factories.conflicts import build_conflicts_service
from app.factories.facts import build_facts_service
from app.factories.gaia import build_gaia_client
from app.factories.health import build_health_check
from app.factories.identity import build_service_identity
from app.factories.learn import build_candidate_rules_service, build_learn_service
from app.factories.schedule import build_scheduler
from app.factories.search import build_search_service
from app.factories.validate import build_validate_service
from app.routers import conflicts, facts, health, learn, mcp, search, validate
from app.routers.cors import install_cors
from app.routers.errors import install_error_handlers
from app.services.schedule import Scheduler


def create_app(settings: Settings | None = None) -> FastAPI:
    """A configured application instance (uvicorn --factory); factories wire `settings` into services."""
    settings = settings or Settings()
    gaia = build_gaia_client(settings)
    identity = build_service_identity(settings, gaia)
    scheduler = build_scheduler(settings, gaia)
    engine = create_db_engine(settings.database_url) if settings.database_url else None

    async def start_scheduler_when_ready(scheduler: Scheduler) -> None:
        await identity.wait_ready()
        scheduler.start()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        identity.start()
        starter = asyncio.create_task(start_scheduler_when_ready(scheduler)) if scheduler is not None else None
        try:
            async with _app.state.mcp_server.session_manager.run():
                yield
        finally:
            if starter is not None:
                starter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await starter
            await identity.stop()
            if scheduler is not None:
                await scheduler.stop()
            await gaia.aclose()
            if engine is not None:
                engine.dispose()

    app = FastAPI(title="Mnemosyne", version=__version__, lifespan=lifespan)
    app.state.health_check = build_health_check(settings, identity)
    app.state.caller_resolver = build_caller_resolver(settings, gaia)
    app.state.facts_service = build_facts_service(settings, engine)
    app.state.conflicts_service = build_conflicts_service(settings, engine)
    app.state.search_service = build_search_service(settings, engine)
    app.state.validate_service = build_validate_service(settings, engine)
    app.state.learn_service = build_learn_service(settings, engine)
    app.state.candidate_rules_service = build_candidate_rules_service(settings, engine)
    app.state.mcp_server = mcp.build_mcp_server(app, settings.search_max_limit)
    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(facts.router)
    app.include_router(conflicts.router)
    app.include_router(search.router)
    app.include_router(validate.router)
    app.include_router(learn.router)
    app.include_router(mcp.router)
    install_cors(app, settings.cors_origins)
    return app
