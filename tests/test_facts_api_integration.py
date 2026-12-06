"""GET /facts over HTTP: real Postgres (a rolled-back connection), fake Gaia, a controlled clock."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection
from sqlalchemy.exc import OperationalError

from app.config import Settings
from app.domain.candidate_rule import CandidateRule, RuleExample
from app.domain.facts import Evidence, Fact, Kind
from app.domain.journal import ChangeStatus, FileChange
from app.main import create_app
from app.repositories.candidate_rule_store import CandidateRuleStore
from app.repositories.fact_store import BuildKind, FactStore, SourceFile
from app.repositories.facts_view import SqlFactsView
from app.repositories.journal_store import JournalStore
from app.repositories.registry_store import RegistryStore
from app.services.access import CallerResolver
from app.services.facts_service import FactsService
from app.services.registry_sync import RegistrySync
from tests.access_fakes import PROJECTS, REPOSITORIES, Clock, FakeGateway, member
from tests.test_fact_store_integration import convention

TOKEN = "caller-token-0123456789"
PATH = "app/metadata/model/Workspace.php"
THRESHOLD = timedelta(hours=36)


class Now:
    def __init__(self) -> None:
        self.value = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.value


def workspace_fact(repository: str) -> Fact:
    evidence = Evidence(repository, "c1", PATH, 52, 58)
    return Fact("model:Workspace", "has_field", {"field": "deleted"}, Kind.MODEL, (evidence,))


def index(store: FactStore, repository: str, commit: str = "c1") -> int:
    store.replace_file_facts(SourceFile(repository, PATH, commit, "h", "php"), [workspace_fact(repository)])
    store.replace_conventions(repository, [convention(repository)])
    build = store.start_build(repository, BuildKind.FULL, None, commit)
    store.finish_build(build)
    return build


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
    return app


async def get(app: FastAPI, query: str, token: str | None = TOKEN) -> tuple[int, dict[str, object]]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/facts?{query}", headers=headers)
    return response.status_code, response.json()


def finished_at(connection: Connection, repository: str) -> datetime:
    build = FactStore(connection).latest_successful_builds([repository])[repository]
    assert build.finished_at is not None
    return build.finished_at


async def test_a_known_model_comes_back_with_sources_and_freshness(
    app: FastAPI, db_connection: Connection, now: Now
) -> None:
    index(FactStore(db_connection), "r-p1")
    now.value = finished_at(db_connection, "r-p1") + timedelta(hours=1)

    status, body = await get(app, "subject=model:Workspace&repository=r-p1")

    assert status == 200
    assert body["status"] == "ok" and body["subject"] == "model:Workspace"
    assert body["facts"] == [
        {
            "subject": "model:Workspace",
            "predicate": "has_field",
            "value": {"field": "deleted"},
            "kind": "model",
            "evidence": [{"repository": "r-p1", "commit": "c1", "path": PATH, "lineStart": 52, "lineEnd": 58}],
        }
    ]
    [entry] = body["index"]
    assert entry["repository"] == "r-p1" and entry["indexedCommit"] == "c1"
    assert datetime.fromisoformat(entry["indexedAt"]) == finished_at(db_connection, "r-p1")
    assert entry["stale"] is False and entry["reasons"] == []
    assert body["stale"] is False
    [applicable] = body["conventions"]
    assert applicable["support"] == 2 and applicable["total"] == 3 and len(applicable["exceptions"]) == 1


async def test_a_bare_name_is_a_model_and_an_unknown_model_gets_the_conventions(
    app: FastAPI, db_connection: Connection, now: Now
) -> None:
    index(FactStore(db_connection), "r-p1")
    now.value = finished_at(db_connection, "r-p1")

    status, body = await get(app, "subject=Contact")

    assert status == 200
    assert body["subject"] == "model:Contact" and body["status"] == "not_found" and body["facts"] == []
    assert [item["subject"] for item in body["conventions"]] == ["convention:field_role.soft_delete"]
    assert len(body["index"]) == 1


async def test_a_subject_of_another_kind_has_no_model_conventions(app: FastAPI, db_connection: Connection) -> None:
    index(FactStore(db_connection), "r-p1")

    _, body = await get(app, "subject=decision:x.md%23D-001")

    assert body["status"] == "not_found" and body["conventions"] == []


@pytest.mark.parametrize(
    ("offset", "stale"),
    [(THRESHOLD - timedelta(microseconds=1), False), (THRESHOLD, False), (THRESHOLD + timedelta(microseconds=1), True)],
)
async def test_index_old_at_the_threshold(
    app: FastAPI, db_connection: Connection, now: Now, offset: timedelta, stale: bool
) -> None:
    index(FactStore(db_connection), "r-p1")
    now.value = finished_at(db_connection, "r-p1") + offset

    _, body = await get(app, "subject=model:Workspace")

    assert body["stale"] is stale
    assert body["index"][0]["reasons"] == (["index_old"] if stale else [])


async def test_an_unconsumed_change_is_source_changed_until_a_build_consumes_it(
    app: FastAPI, db_connection: Connection, now: Now
) -> None:
    store = FactStore(db_connection)
    journal = JournalStore(db_connection)
    index(store, "r-p1")
    now.value = finished_at(db_connection, "r-p1")
    journal.append("r-p1", "c1", "c2", [FileChange(ChangeStatus.MODIFIED, PATH)], datetime.now(UTC))

    _, body = await get(app, "subject=model:Workspace")
    assert body["index"][0]["reasons"] == ["source_changed"] and body["stale"] is True

    entries = journal.entries("r-p1")
    journal.mark_consumed([entry.id for entry in entries], index(store, "r-p1", "c2"))
    now.value = finished_at(db_connection, "r-p1")
    _, body = await get(app, "subject=model:Workspace")
    assert body["stale"] is False


async def test_a_failed_last_build_is_build_failed_and_keeps_the_facts(
    app: FastAPI, db_connection: Connection, now: Now
) -> None:
    store = FactStore(db_connection)
    index(store, "r-p1")
    store.finish_build(store.start_build("r-p1", BuildKind.INCREMENTAL, "c1", "c2"), "boom")
    now.value = finished_at(db_connection, "r-p1")

    _, body = await get(app, "subject=model:Workspace")

    assert body["status"] == "ok"
    assert body["index"][0]["reasons"] == ["build_failed"] and body["stale"] is True


async def test_all_reasons_together_in_contract_order(app: FastAPI, db_connection: Connection, now: Now) -> None:
    store = FactStore(db_connection)
    index(store, "r-p1")
    store.finish_build(store.start_build("r-p1", BuildKind.INCREMENTAL, "c1", "c2"), "boom")
    JournalStore(db_connection).append("r-p1", "c1", "c2", [FileChange(ChangeStatus.ADDED, "x")], datetime.now(UTC))
    now.value = finished_at(db_connection, "r-p1") + THRESHOLD + timedelta(seconds=1)

    _, body = await get(app, "subject=model:Workspace")

    assert body["index"][0]["reasons"] == ["source_changed", "index_old", "build_failed"]


async def test_a_repository_the_caller_cannot_see_answers_like_one_that_does_not_exist(
    app: FastAPI, db_connection: Connection
) -> None:
    index(FactStore(db_connection), "r-p3")  # workspace w2: p1's caller does not see it

    hidden = await get(app, "subject=model:Workspace&repository=r-p3")
    missing = await get(app, "subject=model:Workspace&repository=r-nope")
    everything = await get(app, "subject=model:Workspace")

    assert hidden == missing == everything
    assert hidden[1]["status"] == "not_found" and hidden[1]["facts"] == [] and hidden[1]["index"] == []


async def test_a_caller_without_projects_gets_nothing(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway
) -> None:
    index(FactStore(db_connection), "r-p1")
    gateway.tokens["nobody"] = member()

    status, body = await get(app, "subject=model:Workspace", "nobody")

    assert status == 200 and body["facts"] == [] and body["conventions"] == [] and body["index"] == []


async def test_a_repository_never_indexed_is_not_found_not_stale(app: FastAPI) -> None:
    _, body = await get(app, "subject=model:Workspace&repository=r-p1")

    assert body["status"] == "not_found" and body["index"] == [] and body["stale"] is False


@pytest.mark.parametrize("query", ["", "subject=", "subject=%20%20", "subject=model:"])
async def test_a_missing_or_empty_subject_is_400(app: FastAPI, query: str) -> None:
    status, body = await get(app, query)

    assert status == 400 and body["error"]["code"] == "invalid_request"


async def test_no_token_is_401_and_an_inactive_one_is_401(app: FastAPI) -> None:
    assert (await get(app, "subject=Contact", None))[0] == 401
    status, body = await get(app, "subject=Contact", "unknown")
    assert status == 401 and body["error"]["code"] == "invalid_token"


async def test_gaia_down_is_503(app: FastAPI, gateway: FakeGateway) -> None:
    gateway.fail_with()

    status, body = await get(app, "subject=Contact")

    assert status == 503 and body["error"]["code"] == "gaia_unavailable"


async def test_without_a_database_the_index_is_unavailable(app: FastAPI) -> None:
    app.state.facts_service = None

    status, body = await get(app, "subject=Contact")

    assert status == 503 and body["error"]["code"] == "index_unavailable"


async def test_a_database_error_is_503(app: FastAPI) -> None:
    @contextmanager
    def broken() -> Iterator[SqlFactsView]:
        raise OperationalError("select", {}, Exception("down"))
        yield  # pragma: no cover

    app.state.facts_service = FactsService(broken, THRESHOLD)

    status, body = await get(app, "subject=Contact")

    assert status == 503 and body["error"]["code"] == "index_unavailable"
    assert "down" not in str(body)


def rule(project: str, source: str, support: int, contradictions: int = 0, examples: bool = True) -> CandidateRule:
    shown = (RuleExample("sg-1", "d-1", f"`{source}`", "`kept`"),) if examples else ()
    return CandidateRule(project, source, "kept", support, contradictions, shown)


DOC_READER = member("p1", readable={"Doc": frozenset({"title"}), "Doccontent": frozenset({"plainText"})})


async def test_candidate_rules_of_visible_projects_come_back_apart_from_conventions(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway, now: Now
) -> None:
    gateway.tokens[TOKEN] = DOC_READER
    index(FactStore(db_connection), "r-p1")
    now.value = finished_at(db_connection, "r-p1")
    CandidateRuleStore(db_connection).replace("p1", [rule("p1", "createdBy", 4, 1)])

    _, body = await get(app, "subject=model:Workspace")

    [item] = body["candidateRules"]
    assert item["kind"] == "candidate_rule" and item["hint"] is True and item["projectId"] == "p1"
    assert item["rule"] == "identifier_substitution" and item["from"] == "createdBy" and item["to"] == "kept"
    assert (item["support"], item["contradictions"]) == (4, 1)
    assert item["examples"] == [{"suggestionId": "sg-1", "docId": "d-1", "suggested": "`createdBy`", "kept": "`kept`"}]
    assert item["updatedAt"].endswith("Z")
    assert [c["subject"] for c in body["conventions"]] == ["convention:field_role.soft_delete"]
    assert "createdBy" not in str(body["conventions"]) and "createdBy" not in str(body["facts"])


async def test_rules_of_a_hidden_project_never_appear(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway
) -> None:
    gateway.tokens[TOKEN] = DOC_READER
    CandidateRuleStore(db_connection).replace("p3", [rule("p3", "secretName", 9)])
    CandidateRuleStore(db_connection).replace("p1", [rule("p1", "shown", 3)])

    status, body = await get(app, "subject=model:Nothing")
    _, nobody = await get(app, "subject=model:Nothing", "nobody")

    assert status == 200 and [item["from"] for item in body["candidateRules"]] == ["shown"]
    assert "secretName" not in str(body)
    assert nobody.get("candidateRules") is None  # the unauthenticated error body has no rules


async def test_rules_are_ordered_by_support_and_limited(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway
) -> None:
    gateway.tokens[TOKEN] = DOC_READER
    CandidateRuleStore(db_connection).replace("p1", [rule("p1", "a", 3), rule("p1", "b", 7), rule("p1", "c", 5)])
    app.state.facts_service._max_candidate_rules = 2

    _, body = await get(app, "subject=model:Nothing")

    assert [item["from"] for item in body["candidateRules"]] == ["b", "c"]


async def test_examples_are_left_out_for_a_caller_who_cannot_read_doc_text(
    app: FastAPI, db_connection: Connection
) -> None:
    CandidateRuleStore(db_connection).replace("p1", [rule("p1", "createdBy", 4, 1)])

    _, body = await get(app, "subject=model:Nothing")

    [item] = body["candidateRules"]
    assert item["examples"] == [] and (item["support"], item["contradictions"]) == (4, 1)
    assert "`createdBy`" not in str(body)


@pytest.mark.parametrize(
    "readable",
    [
        {"Doc": frozenset({"title"})},
        {"Doccontent": frozenset({"plainText"})},
        {"Doc": frozenset({"title"}), "Doccontent": frozenset({"other"})},
        {"Doc": frozenset({"plainText"}), "Doccontent": frozenset({"other"})},
    ],
)
async def test_examples_stay_hidden_for_a_partial_doc_grant(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway, readable: dict[str, frozenset[str]]
) -> None:
    gateway.tokens[TOKEN] = member("p1", readable=readable)
    CandidateRuleStore(db_connection).replace("p1", [rule("p1", "createdBy", 4, 1)])

    _, body = await get(app, "subject=model:Nothing")

    assert body["candidateRules"][0]["examples"] == []


async def test_no_rules_is_an_empty_list(app: FastAPI) -> None:
    _, body = await get(app, "subject=model:Nothing")

    assert body["candidateRules"] == []
