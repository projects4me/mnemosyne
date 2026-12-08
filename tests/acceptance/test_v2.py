"""The v2 acceptance scenario, end to end through the real pieces; only Gaia is faked.

The corpus repository's model metadata, fake Gaia records, the real claim and chunk builds, the learn intake with its
candidate-rule refresh, and the real facts, validate, conflicts and search use cases, over REST and over MCP, on a
real Postgres (a rolled-back connection). The same answer must come back both ways.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection

from app.adapters.fake_embedder import FakeEmbedder
from app.config import Settings
from app.conventions.roles import load_lexicon
from app.main import create_app
from app.parsers.base import SourceFile
from app.parsers.gaia_metadata import GaiaModelMetadataParser
from app.repositories.candidate_rule_work import SqlRuleWork, lock
from app.repositories.conflicts_view import SqlConflictsView
from app.repositories.fact_store import BuildKind, FactStore
from app.repositories.fact_store import SourceFile as IndexedFile
from app.repositories.facts_view import SqlFactsView
from app.repositories.registry_store import RegistryStore
from app.repositories.search_view import SqlSearchView
from app.repositories.source_store import SourceStore
from app.services.access import CallerResolver
from app.services.candidate_rules_service import CandidateRulesService
from app.services.conflicts_service import ConflictsService
from app.services.facts_service import FactsService
from app.services.learn_service import FeedbackWriter, LearnService
from app.services.registry_sync import RegistrySync
from app.services.search_service import SearchService
from app.services.validate_service import ValidateService
from tests.access_fakes import PROJECTS, REPOSITORIES, Clock, FakeGateway, member
from tests.claim_helpers import ClaimBench
from tests.corpus_helpers import SOURCES
from tests.test_facts_api_integration import THRESHOLD, Now
from tests.test_learn_api_integration import ConnectionWriter, body
from tests.test_mcp_integration import TOKEN, call_tool, serving
from tests.test_search_api_integration import ALL, T0, build

NO_DOCS_TOKEN = "no-doc-get-token-0123456789"
ISSUES_ONLY_TOKEN = "scoped-to-issues-token-0123456789"
ISSUE_MODEL = SOURCES / "app/metadata/model/Issue.php"
MODEL_PATH = "app/metadata/model/Issue.php"
DOC_TEXT = "`Issue` has no `deletedAt` field. `Issue` has `deleted`. The retention plan keeps rows."
DRAFT = "| Field | Type |\n|---|---|\n| `createdAt` | datetime |\n| name | string |\n"


class RuleUnit:
    """The candidate-rule work on the test's connection, under the lock the engine's unit takes."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    @contextmanager
    def begin(self, project_id: str) -> Iterator[SqlRuleWork]:
        lock(self._connection, project_id)
        yield SqlRuleWork(self._connection)


@pytest.fixture
def gateway() -> FakeGateway:
    fake = FakeGateway()
    fake.repositories = list(REPOSITORIES)
    fake.projects = list(PROJECTS)
    fake.tokens[TOKEN] = member("p1", readable=ALL)
    fake.tokens[NO_DOCS_TOKEN] = member("p1", readable={"Issue": ALL["Issue"]})
    fake.tokens[ISSUES_ONLY_TOKEN] = member("p1", readable={"Comment": ALL["Comment"]})
    return fake


@pytest.fixture
async def bench(db_connection: Connection, gateway: FakeGateway) -> ClaimBench:
    await RegistrySync(gateway).run(RegistryStore(db_connection))
    bench = ClaimBench.create(db_connection)
    bench.gaia.enable("p1")
    SourceStore(db_connection).add_projects(["p1"])
    return bench


@pytest.fixture
def app(db_connection: Connection, gateway: FakeGateway, bench: ClaimBench) -> FastAPI:
    now = Now()

    @contextmanager
    def facts_view() -> Iterator[SqlFactsView]:
        yield SqlFactsView(db_connection)

    @contextmanager
    def conflicts_view() -> Iterator[SqlConflictsView]:
        yield SqlConflictsView(db_connection)

    @contextmanager
    def search_view() -> Iterator[SqlSearchView]:
        yield SqlSearchView(db_connection)

    writer: FeedbackWriter = ConnectionWriter(db_connection)
    app = create_app(Settings(_env_file=None))
    app.state.caller_resolver = CallerResolver(gateway, ttl_seconds=0, clock=Clock())
    app.state.facts_service = FactsService(facts_view, THRESHOLD, now)
    app.state.validate_service = ValidateService(facts_view, THRESHOLD, load_lexicon(), 1000, now)
    app.state.conflicts_service = ConflictsService(conflicts_view, THRESHOLD, now)
    app.state.search_service = SearchService(search_view, FakeEmbedder(), 50, THRESHOLD, now)
    app.state.learn_service = LearnService(writer, 1000)
    app.state.candidate_rules_service = CandidateRulesService(RuleUnit(db_connection), min_support=3)
    return app


def index_issue_model(connection: Connection) -> None:
    """The corpus's Issue model metadata, indexed as a repository build of r-p1 would."""
    parser = GaiaModelMetadataParser()
    result = parser.parse(SourceFile("r-p1", "c1", MODEL_PATH, ISSUE_MODEL.read_text(encoding="utf-8")))
    store = FactStore(connection)
    store.replace_file_facts(IndexedFile("r-p1", MODEL_PATH, "c1", "h", parser.name), result.facts)
    store.finish_build(store.start_build("r-p1", BuildKind.FULL, None, "c1"))


async def both_ways(
    app: FastAPI, tool: str, method: str, path: str, token: str, arguments: dict[str, Any] | None = None, **request: Any
) -> dict[str, Any]:
    """The answer over REST, which the MCP tool must return unchanged (`arguments` where its input differs)."""
    arguments = arguments or request.get("params") or request["json"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **request)
    assert response.status_code == 200, response.text
    result = await call_tool(app, tool, arguments, token)
    assert not result.isError
    assert result.structuredContent == response.json()
    return dict(response.json())


@serving
async def test_v2_scenario(app: FastAPI, bench: ClaimBench, db_connection: Connection) -> None:
    index_issue_model(db_connection)
    bench.gaia.put("issue", "i1", T0, subject="Soft delete", description="`Issue` has `deletedAt`.")
    bench.gaia.put("doc", "d1", T0, title="Retention")
    bench.gaia.put("doccontent", "x1", T0, parent="d1", plainText=DOC_TEXT)
    await build(bench, FakeEmbedder())

    # conflicts: the issue's claim against the metadata fact, and against the doc's claim, each with both sides.
    answer = await both_ways(app, "mnemosyne_conflicts", "GET", "/conflicts", TOKEN, params={"subject": "Issue"})
    by_kind = {item["kind"]: item for item in answer["conflicts"]}
    assert set(by_kind) == {"claim_vs_fact", "claim_vs_claim"}
    against_fact = by_kind["claim_vs_fact"]
    assert [side["role"] for side in against_fact["sides"]] == ["claim", "fact"]
    assert against_fact["sides"][0]["source"]["id"] == "i1"
    assert against_fact["sides"][1]["evidence"][0]["path"] == MODEL_PATH
    against_claim = by_kind["claim_vs_claim"]
    assert [side["role"] for side in against_claim["sides"]] == ["claim", "claim"]
    assert {side["source"]["id"] for side in against_claim["sides"]} == {"i1", "d1"}
    assert all(side["quote"] for side in against_claim["sides"])

    # learn: three edits createdAt -> dateCreated (REST, MCP, REST) make a candidate rule, never a violation.
    def edit(n: int) -> dict[str, Any]:
        return body(suggestionId=f"sg-{n}", docId=f"d-{n}", suggested="| `createdAt` |", kept="| `dateCreated` |")

    async def learn_over_rest(payload: dict[str, Any]) -> None:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/learn", json=payload, headers={"Authorization": f"Bearer {TOKEN}"})
        assert response.status_code == 202, response.text

    await learn_over_rest(edit(1))
    assert not (await call_tool(app, "mnemosyne_learn", edit(2))).isError
    before = await both_ways(app, "mnemosyne_facts", "GET", "/facts", TOKEN, params={"subject": "Issue"})
    assert before["candidateRules"] == []  # two edits are below the minimum support
    await learn_over_rest(edit(3))

    facts = await both_ways(app, "mnemosyne_facts", "GET", "/facts", TOKEN, params={"subject": "Issue"})
    [rule] = facts["candidateRules"]
    assert rule["kind"] == "candidate_rule" and rule["hint"] is True and rule["projectId"] == "p1"
    assert (rule["from"], rule["to"], rule["support"], rule["contradictions"]) == ("createdAt", "dateCreated", 3, 0)
    assert [item["suggestionId"] for item in rule["examples"]] == ["sg-1", "sg-2", "sg-3"]
    assert facts["conventions"] == [] or all("createdAt" not in str(item) for item in facts["conventions"])

    check = {"draft": DRAFT, "subject": "Issue"}
    verdict = await both_ways(app, "mnemosyne_validate", "POST", "/validate", TOKEN, json=check)
    assert verdict["violations"] == [] and "createdAt" not in str(verdict["violations"])

    # search: the doc is found for a project member, not for callers without doc.get or scoped away from docs.
    query = {"q": "retention plan", "types": "doc"}
    found = await both_ways(app, "mnemosyne_search", "GET", "/search", TOKEN, {**query, "types": ["doc"]}, params=query)
    assert [hit["source"]["id"] for hit in found["hits"]] == ["d1"]
    for token in (NO_DOCS_TOKEN, ISSUES_ONLY_TOKEN):
        arguments = {**query, "types": ["doc"]}
        hidden = await both_ways(app, "mnemosyne_search", "GET", "/search", token, arguments, params=query)
        assert hidden["hits"] == []
