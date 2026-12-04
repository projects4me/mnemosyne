"""require_caller over HTTP: 401 and 503 in the contract's error body, the caller for a later router."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app import main
from app.config import Settings
from app.main import create_app
from app.routers.caller import CurrentCaller
from app.services.access import CallerResolver
from tests.access_fakes import Clock, FakeGateway, member

TOKEN = "caller-token-0123456789"


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def app(gateway: FakeGateway) -> FastAPI:
    app = create_app(Settings(_env_file=None))
    app.state.caller_resolver = CallerResolver(gateway, ttl_seconds=30, clock=Clock())

    @app.get("/whoami")
    async def whoami(caller: CurrentCaller) -> dict[str, object]:
        return {"sub": caller.sub, "projectIds": sorted(caller.project_ids)}

    return app


async def get(app: FastAPI, headers: dict[str, str] | None = None) -> tuple[int, dict[str, object], str | None]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/whoami", headers=headers or {})
    return response.status_code, response.json(), response.headers.get("www-authenticate")


async def test_an_active_token_reaches_the_route(app: FastAPI, gateway: FakeGateway) -> None:
    gateway.tokens[TOKEN] = member("p2", "p1", sub="u7")

    status, body, _ = await get(app, {"Authorization": f"Bearer {TOKEN}"})

    assert status == 200
    assert body == {"sub": "u7", "projectIds": ["p1", "p2"]}


@pytest.mark.parametrize("headers", [None, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "}])
async def test_no_bearer_token_is_401(app: FastAPI, gateway: FakeGateway, headers: dict[str, str] | None) -> None:
    status, body, challenge = await get(app, headers)

    assert status == 401
    assert body == {"error": {"code": "invalid_token", "message": "A bearer token is required."}}
    assert challenge is not None and challenge.startswith("Bearer")
    assert gateway.introspections == []


async def test_an_inactive_token_is_401(app: FastAPI) -> None:
    status, body, _ = await get(app, {"Authorization": f"Bearer {TOKEN}"})

    assert status == 401
    assert body == {"error": {"code": "invalid_token", "message": "The token is not active."}}


async def test_gaia_down_is_503_and_the_route_never_runs(app: FastAPI, gateway: FakeGateway) -> None:
    gateway.fail_with()

    status, body, _ = await get(app, {"Authorization": f"Bearer {TOKEN}"})

    assert status == 503
    assert body == {"error": {"code": "gaia_unavailable", "message": "Access could not be checked; try again later."}}
    assert TOKEN not in str(body)


async def test_the_app_closes_its_gaia_client_on_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[bool] = []

    class ClosingGateway(FakeGateway):
        async def aclose(self) -> None:
            closed.append(True)

    monkeypatch.setattr(main, "build_gaia_client", lambda _settings: ClosingGateway())
    app = main.create_app(Settings(_env_file=None))

    async with app.router.lifespan_context(app):
        assert closed == []

    assert closed == [True]
