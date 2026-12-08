"""The MCP tools over streamable HTTP, in-process: same answers and access as REST, real Postgres, fake Gaia."""

import functools
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.types import TextContent
from sqlalchemy import Connection

from app.config import Settings
from app.conventions.roles import load_lexicon
from app.main import create_app
from app.repositories.fact_store import FactStore
from app.repositories.facts_view import SqlFactsView
from app.repositories.registry_store import RegistryStore
from app.services.access import CallerResolver
from app.services.facts_service import FactsService
from app.services.registry_sync import RegistrySync
from app.services.validate_service import ValidateService
from tests.access_fakes import PROJECTS, REPOSITORIES, Clock, FakeGateway, member
from tests.test_facts_api_integration import THRESHOLD, Now, finished_at, index
from tests.test_validate_api_integration import DRAFT
from tests.test_validate_api_integration import index as validate_index

TOKEN = "caller-token-0123456789"
BASE = "http://test"


@pytest.fixture
def gateway() -> FakeGateway:
    fake = FakeGateway()
    fake.repositories = list(REPOSITORIES)
    fake.projects = list(PROJECTS)
    fake.tokens[TOKEN] = member("p1")
    return fake


@pytest.fixture
def now() -> Now:
    return Now()


@pytest.fixture
async def app(db_connection: Connection, gateway: FakeGateway, now: Now) -> FastAPI:
    await RegistrySync(gateway).run(RegistryStore(db_connection))

    @contextmanager
    def open_view() -> Iterator[SqlFactsView]:
        yield SqlFactsView(db_connection)

    app = create_app(Settings(_env_file=None))
    app.state.caller_resolver = CallerResolver(gateway, ttl_seconds=0, clock=Clock())
    app.state.facts_service = FactsService(open_view, THRESHOLD, now)
    app.state.validate_service = ValidateService(open_view, THRESHOLD, load_lexicon(), 1000, now)
    return app


def serving(test: Callable[..., Awaitable[None]]) -> Callable[..., Awaitable[None]]:
    """Runs the test inside the app's lifespan (the MCP session manager runs once per app, in the test's task)."""

    @functools.wraps(test)
    async def wrapper(app: FastAPI, *args: Any, **kwargs: Any) -> None:
        async with app.router.lifespan_context(app):
            await test(app, *args, **kwargs)

    return wrapper


def factory(app: FastAPI) -> Any:
    def make(
        headers: dict[str, str] | None = None, timeout: httpx.Timeout | None = None, auth: httpx.Auth | None = None
    ) -> httpx.AsyncClient:
        return AsyncClient(
            transport=ASGITransport(app=app), base_url=BASE, headers=headers, timeout=timeout or 30, auth=auth
        )

    return make


@asynccontextmanager
async def session_for(app: FastAPI, token: str | None = TOKEN) -> AsyncIterator[ClientSession]:
    headers = {"Authorization": f"Bearer {token}"} if token else None
    async with (
        streamablehttp_client(f"{BASE}/mcp", headers=headers, httpx_client_factory=factory(app)) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        yield session


async def call_tool(app: FastAPI, name: str, arguments: dict[str, Any], token: str | None = TOKEN) -> Any:
    async with session_for(app, token) as session:
        return await session.call_tool(name, arguments)


async def rest(app: FastAPI, method: str, path: str, **kwargs: Any) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as client:
        response = await client.request(method, path, headers={"Authorization": f"Bearer {TOKEN}"}, **kwargs)
    return response.json()


@serving
async def test_the_tool_list_has_the_facts_and_validate_tools_with_their_inputs(app: FastAPI) -> None:
    async with session_for(app) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}

    assert {"mnemosyne_facts", "mnemosyne_validate"} <= set(tools)
    assert tools["mnemosyne_facts"].inputSchema["required"] == ["subject"]
    assert set(tools["mnemosyne_facts"].inputSchema["properties"]) == {"subject", "repository"}
    assert tools["mnemosyne_validate"].inputSchema["required"] == ["draft"]
    assert set(tools["mnemosyne_validate"].inputSchema["properties"]) == {"draft", "subject", "repository"}


@serving
async def test_facts_returns_the_rest_payload(app: FastAPI, db_connection: Connection, now: Now) -> None:
    index(FactStore(db_connection), "r-p1")
    now.value = finished_at(db_connection, "r-p1")

    result = await call_tool(app, "mnemosyne_facts", {"subject": "model:Workspace"})

    assert not result.isError
    expected = await rest(app, "GET", "/facts", params={"subject": "model:Workspace"})
    assert result.structuredContent == expected
    assert expected["status"] == "ok" and expected["facts"]


@serving
async def test_validate_returns_the_rest_payload(app: FastAPI, db_connection: Connection, now: Now) -> None:
    validate_index(db_connection, "r-p1")
    now.value = finished_at(db_connection, "r-p1")

    result = await call_tool(app, "mnemosyne_validate", {"draft": DRAFT, "subject": "Contact"})

    assert not result.isError
    expected = await rest(app, "POST", "/validate", json={"draft": DRAFT, "subject": "Contact"})
    assert result.structuredContent == expected
    assert expected["valid"] is False and len(expected["violations"]) == 2
    assert isinstance(result.content[0], TextContent)


@serving
async def test_a_caller_without_access_gets_nothing(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway
) -> None:
    index(FactStore(db_connection), "r-p3")  # workspace w2: p1's caller does not see it
    gateway.tokens["nobody"] = member()

    hidden = await call_tool(app, "mnemosyne_facts", {"subject": "model:Workspace", "repository": "r-p3"})
    nobody = await call_tool(app, "mnemosyne_facts", {"subject": "model:Workspace"}, "nobody")

    for result in (hidden, nobody):
        assert result.structuredContent["status"] == "not_found"
        assert result.structuredContent["facts"] == [] and result.structuredContent["index"] == []


@serving
async def test_an_error_is_a_tool_error_with_the_contract_code(app: FastAPI) -> None:
    result = await call_tool(app, "mnemosyne_facts", {"subject": "  "})

    assert result.isError
    assert isinstance(result.content[0], TextContent) and "invalid_request: " in result.content[0].text


@pytest.mark.parametrize("token", [None, "", "not-a-token"])
@serving
async def test_a_missing_or_invalid_token_is_refused(app: FastAPI, token: str | None) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as client:
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        response = await client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={**headers, "Accept": "application/json, text/event-stream"},
        )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_token"
    assert TOKEN not in response.text
