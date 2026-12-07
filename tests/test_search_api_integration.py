"""GET /search over HTTP: real Postgres (a rolled-back connection), fake Gaia and the fake embedder. Hidden records are
never returned and never take a visible record's place in the limit; the result is ranked sanely; without the embedder
it answers keyword-only."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection

from app.adapters.fake_embedder import FakeEmbedder
from app.config import Settings
from app.main import create_app
from app.repositories.chunk_store import ChunkStore
from app.repositories.registry_store import RegistryStore
from app.repositories.search_view import SqlSearchView
from app.services.access import CallerResolver
from app.services.chunk_embedding import ChunkEmbedding
from app.services.registry_sync import RegistrySync
from app.services.search_service import SearchService
from tests.access_fakes import PROJECTS, REPOSITORIES, Clock, FakeGateway, member
from tests.claim_helpers import ClaimBench
from tests.test_facts_api_integration import THRESHOLD, Now

TOKEN = "caller-token-0123456789"
T0 = "2026-12-02 10:00:00"
ALL = {
    "Issue": frozenset({"subject", "description"}),
    "Comment": frozenset({"comment"}),
    "Doc": frozenset({"title", "plainText"}),
    "Doccontent": frozenset({"plainText"}),
}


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
    return bench


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


def make_app(
    connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder | None, max_limit: int = 50
) -> FastAPI:
    @contextmanager
    def open_view() -> Iterator[SqlSearchView]:
        yield SqlSearchView(connection)

    app = create_app(Settings(_env_file=None))
    app.state.caller_resolver = CallerResolver(gateway, ttl_seconds=0, clock=Clock())
    app.state.search_service = SearchService(open_view, embedder, max_limit, THRESHOLD, Now())
    return app


async def build(bench: ClaimBench, embedder: FakeEmbedder | None = None) -> None:
    await bench.sync()
    bench.incremental()
    if embedder is not None:
        ChunkEmbedding(embedder).run(ChunkStore(bench.connection))


async def get(app: FastAPI, query: str, token: str | None = TOKEN) -> tuple[int, dict[str, Any]]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/search?{query}", headers=headers)
    return response.status_code, response.json()


def ids(body: dict[str, Any]) -> list[str]:
    return [hit["source"]["id"] for hit in body["hits"]]


async def test_a_hit_has_source_title_snippet_score_and_index_time(
    bench: ClaimBench, db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder
) -> None:
    bench.gaia.put("issue", "i1", T0, subject="Workspace delete", description="<p>Soft   delete keeps rows.</p>")
    bench.gaia.put("comment", "c1", T0, project=None, parent="i1", comment="Remember the deleted flag.")
    await build(bench, embedder)
    app = make_app(db_connection, gateway, embedder)

    status, body = await get(app, "q=soft+delete")
    assert status == 200
    assert body["mode"] == "hybrid"
    hit = body["hits"][0]
    assert hit["source"] == {"type": "issue", "id": "i1", "projectId": "p1", "field": "description"}
    assert hit["title"] == "Workspace delete"
    assert hit["snippet"] == "Soft delete keeps rows."
    assert hit["score"] > 0 and hit["indexedAt"]

    _, body = await get(app, "q=deleted+flag&types=comment")
    assert [(h["source"]["type"], h["title"]) for h in body["hits"]] == [("comment", "Workspace delete")]


async def test_hidden_records_are_never_returned_and_never_push_visible_ones_out_of_the_limit(
    bench: ClaimBench, db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder
) -> None:
    for number in range(6):  # a project the caller is not in, with the best matches
        bench.gaia.put("issue", f"hidden{number}", T0, project="p2", subject="vote vote vote", description="vote vote")
    bench.gaia.put("issue", "off", T0, project="p3", subject="vote", description="vote")
    bench.gaia.put("issue", "v1", T0, subject="Votes", description="vote once")
    bench.gaia.put("issue", "v2", T0, subject="Votes again", description="one vote")
    await build(bench, embedder)
    app = make_app(db_connection, gateway, embedder)

    _, body = await get(app, "q=vote&limit=2")
    assert sorted(ids(body)) == ["v1", "v2"]
    _, body = await get(app, "q=vote")
    assert sorted(ids(body)) == ["v1", "v2"]


async def test_a_field_the_token_cannot_read_is_not_searched_and_its_title_is_not_shown(
    bench: ClaimBench, db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder
) -> None:
    bench.gaia.put("issue", "i1", T0, subject="Secret subject", description="the plan")
    bench.gaia.put("doc", "d1", T0, title="Plan")
    bench.gaia.put("doccontent", "x1", T0, parent="d1", plainText="the plan in a doc")
    await build(bench, embedder)
    app = make_app(db_connection, gateway, embedder)

    gateway.tokens[TOKEN] = member("p1", readable={"Issue": frozenset({"description"})})
    _, body = await get(app, "q=secret")  # the nearest-meaning list may return something; never the hidden subject
    assert all(hit["source"]["field"] == "description" and hit["title"] is None for hit in body["hits"])
    assert "Secret" not in str(body)
    _, body = await get(app, "q=plan")
    assert [(h["source"]["type"], h["title"]) for h in body["hits"]] == [("issue", None)]

    gateway.tokens[TOKEN] = member("p1", readable={"Doc": frozenset({"title"})})  # no Doccontent: body hidden
    _, body = await get(app, "q=plan")
    assert [(h["source"]["field"], h["title"]) for h in body["hits"]] == [("title", "Plan")]

    gateway.tokens[TOKEN] = member("p1")
    _, body = await get(app, "q=plan")
    assert body["hits"] == []


async def test_a_project_with_ai_off_is_not_searched(
    bench: ClaimBench, db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder
) -> None:
    bench.gaia.put("issue", "i2", T0, project="p2", subject="Votes", description="vote")
    await build(bench, embedder)
    gateway.tokens[TOKEN] = member("p1", "p2", readable=ALL)
    app = make_app(db_connection, gateway, embedder)
    assert ids((await get(app, "q=vote"))[1]) == ["i2"]
    bench.gaia.enable("p2", enabled=False)
    await bench.sync()
    assert (await get(app, "q=vote"))[1]["hits"] == []


async def test_without_the_embedder_search_is_keyword_only(
    bench: ClaimBench, db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder
) -> None:
    bench.gaia.put("issue", "i1", T0, subject="dateCreated", description="Use dateCreated, not createdAt.")
    await build(bench)  # nothing embedded
    for engine in (None, embedder):
        embedder.failing = True
        _, body = await get(make_app(db_connection, gateway, engine), "q=dateCreated")
        assert body["mode"] == "keyword"
        assert ids(body) == ["i1"]


async def test_vectors_of_another_model_are_ignored_and_a_meaning_match_without_the_word_is_found(
    bench: ClaimBench, db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder
) -> None:
    bench.gaia.put("issue", "i1", T0, subject="Alpha", description="river banks flood")
    await build(bench, embedder)
    other = FakeEmbedder(model_name="another-model")
    _, body = await get(make_app(db_connection, gateway, other), "q=banks+river+flood")
    assert body["mode"] == "hybrid"
    assert ids(body) == ["i1"]  # found by keyword; the vector list is empty (other model)
    _, body = await get(make_app(db_connection, gateway, embedder), "q=flood+banks+levee")
    assert ids(body) == ["i1"]  # keyword needs every word ("levee" is missing); the vector list finds it


async def test_ranking_prefers_the_record_both_lists_agree_on(
    bench: ClaimBench, db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder
) -> None:
    bench.gaia.put("issue", "best", T0, subject="Workspace soft delete", description="workspace soft delete rule")
    bench.gaia.put("issue", "partial", T0, subject="Workspace", description="workspace list")
    bench.gaia.put("issue", "other", T0, subject="Billing", description="invoices")
    await build(bench, embedder)
    _, body = await get(make_app(db_connection, gateway, embedder), "q=workspace+soft+delete")
    assert ids(body)[0] == "best"
    assert "other" not in ids(body) or ids(body).index("other") > ids(body).index("best")
    scores = [hit["score"] for hit in body["hits"]]
    assert scores == sorted(scores, reverse=True)


async def test_the_answer_says_how_fresh_the_gaia_index_is(
    bench: ClaimBench, db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder
) -> None:
    app = make_app(db_connection, gateway, embedder)
    _, body = await get(app, "q=anything")
    assert body["index"] == [] and body["stale"] is False
    bench.gaia.put("issue", "i1", T0, subject="Votes", description="vote")
    await build(bench, embedder)
    _, body = await get(app, "q=vote")
    assert body["index"][0]["source"] == "gaia"


@pytest.mark.parametrize("query", ["q=", "q=%20%20", ""])
async def test_an_empty_query_is_422(
    db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder, query: str
) -> None:
    status, body = await get(make_app(db_connection, gateway, embedder), query)
    assert status == (422 if query else 400)
    assert body["error"]["code"] == "invalid_request"


BAD = ["q=x&types=issue,wiki", "q=x&limit=0", "q=x&limit=51", "q=x&limit=abc", "q=x&types="]


@pytest.mark.parametrize("query", BAD)
async def test_bad_parameters_are_400(
    db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder, query: str
) -> None:
    status, _ = await get(make_app(db_connection, gateway, embedder, max_limit=50), query)
    assert status == 400


async def test_a_too_long_query_is_400_and_no_token_is_401_and_no_index_is_503(
    db_connection: Connection, gateway: FakeGateway, embedder: FakeEmbedder
) -> None:
    app = make_app(db_connection, gateway, embedder)
    assert (await get(app, "q=" + "a" * 501))[0] == 400
    assert (await get(app, "q=x", token=None))[0] == 401
    app.state.search_service = None
    status, body = await get(app, "q=x")
    assert (status, body["error"]["code"]) == (503, "index_unavailable")
