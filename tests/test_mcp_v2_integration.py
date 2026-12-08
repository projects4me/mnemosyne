"""The learn, conflicts and search MCP tools, in-process: same answers and access as REST, real Postgres, fake Gaia."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from sqlalchemy import Connection, text

from app.adapters.fake_embedder import FakeEmbedder
from app.config import Settings
from app.main import create_app
from app.repositories.conflicts_view import SqlConflictsView
from app.repositories.registry_store import RegistryStore
from app.repositories.search_view import SqlSearchView
from app.repositories.source_store import SourceStore
from app.services.access import CallerResolver
from app.services.conflicts_service import ConflictsService
from app.services.learn_service import FeedbackWriter, LearnService
from app.services.registry_sync import RegistrySync
from app.services.search_service import SearchService
from tests.access_fakes import PROJECTS, REPOSITORIES, Clock, FakeGateway, member
from tests.claim_helpers import ClaimBench
from tests.conflict_helpers import has
from tests.test_conflicts_api_integration import _p1 as p1_claim
from tests.test_conflicts_api_integration import build_claims, index_model, store_claims
from tests.test_facts_api_integration import THRESHOLD, Now
from tests.test_learn_api_integration import ConnectionWriter, body
from tests.test_mcp_integration import TOKEN, call_tool, rest, serving, session_for
from tests.test_search_api_integration import ALL, T0, build

LIMIT = 50


@pytest.fixture
def gateway() -> FakeGateway:
    fake = FakeGateway()
    fake.repositories = list(REPOSITORIES)
    fake.projects = list(PROJECTS)
    fake.tokens[TOKEN] = member("p1", readable=ALL)
    return fake


@pytest.fixture
async def bench(db_connection: Connection, gateway: FakeGateway) -> ClaimBench:
    await RegistrySync(gateway).run(RegistryStore(db_connection))
    bench = ClaimBench.create(db_connection)
    bench.gaia.enable("p1")
    bench.gaia.enable("p2")
    SourceStore(db_connection).add_projects(["p1", "p2"])
    return bench


@pytest.fixture
def app(db_connection: Connection, gateway: FakeGateway, bench: ClaimBench) -> FastAPI:
    @contextmanager
    def search_view() -> Iterator[SqlSearchView]:
        yield SqlSearchView(db_connection)

    @contextmanager
    def conflicts_view() -> Iterator[SqlConflictsView]:
        yield SqlConflictsView(db_connection)

    writer: FeedbackWriter = ConnectionWriter(db_connection)
    app = create_app(Settings(_env_file=None))
    app.state.caller_resolver = CallerResolver(gateway, ttl_seconds=0, clock=Clock())
    app.state.search_service = SearchService(search_view, FakeEmbedder(), 50, THRESHOLD, Now())
    app.state.conflicts_service = ConflictsService(conflicts_view, THRESHOLD, Now())
    app.state.learn_service = LearnService(writer, LIMIT)
    return app


def feedback_rows(connection: Connection) -> int:
    return int(connection.execute(text("SELECT count(*) FROM feedback")).scalar_one())


@serving
async def test_the_tool_list_has_the_new_tools_with_the_contract_inputs(app: FastAPI) -> None:
    async with session_for(app) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}

    assert set(tools) == {
        "mnemosyne_facts",
        "mnemosyne_validate",
        "mnemosyne_learn",
        "mnemosyne_conflicts",
        "mnemosyne_search",
    }
    learn = tools["mnemosyne_learn"].inputSchema
    assert set(learn["required"]) == set(body())
    assert learn["properties"]["mode"]["enum"] == ["ask", "review", "proactive"]
    assert learn["properties"]["outcome"]["enum"] == ["accepted", "edited", "rejected", "expired"]
    conflicts = tools["mnemosyne_conflicts"].inputSchema
    assert conflicts["required"] == ["subject"] and set(conflicts["properties"]) == {"subject", "repository"}
    search = tools["mnemosyne_search"].inputSchema
    assert search["required"] == ["q"] and set(search["properties"]) == {"q", "types", "limit"}
    assert search["properties"]["types"]["items"]["enum"] == ["issue", "comment", "doc"]
    assert {k: search["properties"]["q"][k] for k in ("minLength", "maxLength")} == {"minLength": 1, "maxLength": 500}
    limit = search["properties"]["limit"]
    assert (limit["minimum"], limit["maximum"], limit["default"]) == (1, 50, 20)


@serving
async def test_learn_returns_the_rest_payload_and_stores_once(app: FastAPI, db_connection: Connection) -> None:
    result = await call_tool(app, "mnemosyne_learn", body())

    assert not result.isError
    assert result.structuredContent == {"suggestionId": "sg-1", "status": "stored", "duplicate": False}
    expected = await rest(app, "POST", "/learn", json=body())
    assert expected == {**result.structuredContent, "duplicate": True}
    assert feedback_rows(db_connection) == 1


@serving
async def test_learn_takes_proactive_mode_and_expired_outcome(app: FastAPI, db_connection: Connection) -> None:
    stored = await call_tool(app, "mnemosyne_learn", body(mode="proactive", outcome="expired", kept=""))
    refused = await call_tool(app, "mnemosyne_learn", body(suggestionId="sg-2", mode="proactive", outcome="expired"))

    assert not stored.isError and stored.structuredContent["status"] == "stored"
    assert refused.isError
    assert feedback_rows(db_connection) == 1


@serving
async def test_learn_refused_like_rest(app: FastAPI, db_connection: Connection) -> None:
    other_project = await call_tool(app, "mnemosyne_learn", body(projectId="p2"))
    too_long = await call_tool(app, "mnemosyne_learn", body(suggested="x" * (LIMIT + 1)))
    await call_tool(app, "mnemosyne_learn", body())
    conflicting = await call_tool(app, "mnemosyne_learn", body(kept="something else"))

    refused = ((other_project, "forbidden"), (too_long, "payload_too_large"), (conflicting, "idempotency_conflict"))
    for result, code in refused:
        assert result.isError and f"{code}: " in result.content[0].text
    assert feedback_rows(db_connection) == 1


@serving
@pytest.mark.parametrize(
    "changes", [{"suggestionId": ""}, {"projectId": "p" * 201}, {"docId": ""}], ids=["empty", "too_long", "no_doc"]
)
async def test_a_malformed_learn_is_refused_like_rest_without_echoing_it(
    app: FastAPI, db_connection: Connection, changes: dict[str, str]
) -> None:
    result = await call_tool(app, "mnemosyne_learn", body(**changes))
    expected = await rest(app, "POST", "/learn", json=body(**changes))

    assert expected["error"]["code"] == "invalid_request"
    assert result.isError and result.content[0].text.endswith(f"invalid_request: {expected['error']['message']}")
    assert "ppp" not in result.content[0].text
    assert feedback_rows(db_connection) == 0


class RecordingRules:
    def __init__(self) -> None:
        self.refreshed: list[str] = []

    def refresh(self, project_id: str) -> None:
        self.refreshed.append(project_id)


@serving
async def test_learn_refreshes_the_candidate_rules_once_per_new_outcome(app: FastAPI) -> None:
    rules = RecordingRules()
    app.state.candidate_rules_service = rules

    await call_tool(app, "mnemosyne_learn", body())
    duplicate = await call_tool(app, "mnemosyne_learn", body())
    refused = await call_tool(app, "mnemosyne_learn", body(suggestionId="sg-2", projectId="p2"))

    assert duplicate.structuredContent["duplicate"] is True and refused.isError
    assert rules.refreshed == ["p1"]


@serving
async def test_learn_without_its_service_is_unavailable(app: FastAPI) -> None:
    app.state.learn_service = None

    result = await call_tool(app, "mnemosyne_learn", body())

    assert result.isError and "index_unavailable: " in result.content[0].text


@serving
async def test_conflicts_returns_the_rest_payload(app: FastAPI, db_connection: Connection) -> None:
    index_model(db_connection, "r-p1", "Workspace", ("deleted", "bool", None))
    store_claims(db_connection, "d1", p1_claim(has("Workspace", "isArchived", "d1")))
    build_claims(db_connection)

    result = await call_tool(app, "mnemosyne_conflicts", {"subject": "Workspace"})

    assert not result.isError
    expected = await rest(app, "GET", "/conflicts", params={"subject": "Workspace"})
    assert result.structuredContent == expected and len(expected["conflicts"]) == 1


@serving
async def test_conflicts_hides_what_the_caller_cannot_see_and_refuses_a_bad_subject(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway
) -> None:
    index_model(db_connection, "r-p1", "Workspace", ("deleted", "bool", None))
    store_claims(db_connection, "d1", p1_claim(has("Workspace", "isArchived", "d1")))
    build_claims(db_connection)
    gateway.tokens["nobody"] = member()

    hidden = await call_tool(app, "mnemosyne_conflicts", {"subject": "Workspace"}, "nobody")
    bad = await call_tool(app, "mnemosyne_conflicts", {"subject": "  "})

    assert hidden.structuredContent["conflicts"] == []
    assert bad.isError and "invalid_request: " in bad.content[0].text


@serving
async def test_search_returns_the_rest_payload(app: FastAPI, bench: ClaimBench) -> None:
    bench.gaia.put("issue", "i1", T0, subject="Workspace delete", description="<p>Soft delete keeps rows.</p>")
    bench.gaia.put("comment", "c1", T0, project=None, parent="i1", comment="Remember the deleted flag.")
    await build(bench, FakeEmbedder())

    result = await call_tool(app, "mnemosyne_search", {"q": "soft delete", "types": ["issue"], "limit": 5})

    assert not result.isError
    expected = await rest(app, "GET", "/search", params={"q": "soft delete", "types": "issue", "limit": 5})
    assert result.structuredContent == expected
    assert [hit["source"]["id"] for hit in expected["hits"]] == ["i1"]


@serving
async def test_search_never_returns_hidden_records_and_refuses_bad_input(
    app: FastAPI, bench: ClaimBench, gateway: FakeGateway
) -> None:
    bench.gaia.put("issue", "hidden", T0, project="p2", subject="vote vote", description="vote")
    bench.gaia.put("issue", "v1", T0, subject="Votes", description="vote once")
    await build(bench, FakeEmbedder())
    gateway.tokens["nobody"] = member()

    visible = await call_tool(app, "mnemosyne_search", {"q": "vote"})
    nobody = await call_tool(app, "mnemosyne_search", {"q": "vote"}, "nobody")
    bad = [
        await call_tool(app, "mnemosyne_search", arguments)
        for arguments in (
            {"q": "vote", "types": []},
            {"q": "vote", "types": ["wiki"]},
            {"q": "vote", "types": ["issue,comment"]},
            {"q": "vote", "limit": 0},
            {"q": "vote", "limit": 51},
            {"q": "v" * 501},
            {"q": "  "},
        )
    ]

    assert [hit["source"]["id"] for hit in visible.structuredContent["hits"]] == ["v1"]
    assert nobody.structuredContent["hits"] == []
    for result in bad:
        assert result.isError and "invalid_request: " in result.content[0].text


@serving
async def test_a_missing_service_makes_conflicts_and_search_unavailable(app: FastAPI) -> None:
    app.state.conflicts_service = None
    app.state.search_service = None

    conflicts = await call_tool(app, "mnemosyne_conflicts", {"subject": "Workspace"})
    search = await call_tool(app, "mnemosyne_search", {"q": "vote"})

    for result in (conflicts, search):
        assert result.isError and "index_unavailable: " in result.content[0].text
