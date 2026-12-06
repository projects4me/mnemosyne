"""GET /conflicts over HTTP: real Postgres (a rolled-back connection), fake Gaia, a controlled clock."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection, text

from app.config import Settings
from app.domain.claims import Claim
from app.domain.sources import RecordKey
from app.main import create_app
from app.repositories.claim_store import ClaimStore
from app.repositories.conflicts_view import SqlConflictsView
from app.repositories.fact_store import BuildKind, FactStore, SourceFile
from app.repositories.registry_store import RegistryStore
from app.repositories.source_store import SourceStore, source_journal
from app.services.access import CallerResolver
from app.services.conflicts_service import MAX_CONFLICTS, ConflictsService
from app.services.registry_sync import RegistrySync
from tests.access_fakes import PROJECTS, REPOSITORIES, Clock, FakeGateway, member
from tests.conflict_helpers import has, lacks, model_facts, typed
from tests.test_facts_api_integration import THRESHOLD, Now

TOKEN = "caller-token-0123456789"
READABLE = {"Doc": frozenset({"title", "plainText"}), "Doccontent": frozenset({"plainText"})}


@pytest.fixture
def gateway() -> FakeGateway:
    fake = FakeGateway()
    fake.repositories = list(REPOSITORIES)
    fake.projects = list(PROJECTS)
    fake.tokens[TOKEN] = member("p1", readable=READABLE)
    return fake


@pytest.fixture
def now() -> Now:
    return Now()


@pytest.fixture
async def app(db_connection: Connection, gateway: FakeGateway, now: Now) -> FastAPI:
    await RegistrySync(gateway).run(RegistryStore(db_connection))
    SourceStore(db_connection).add_projects(["p1", "p2"])

    @contextmanager
    def open_view() -> Iterator[SqlConflictsView]:
        yield SqlConflictsView(db_connection)

    app = create_app(Settings(_env_file=None))
    app.state.caller_resolver = CallerResolver(gateway, ttl_seconds=0, clock=Clock())
    app.state.conflicts_service = ConflictsService(open_view, THRESHOLD, now)
    return app


async def get(app: FastAPI, query: str, token: str | None = TOKEN) -> tuple[int, dict[str, Any]]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/conflicts?{query}", headers=headers)
    return response.status_code, response.json()


def _p1(claim: Claim, *, project_id: str = "p1", source_field: str | None = None) -> Claim:
    """The claim as if read from project `project_id` (the builders default to a project nobody is in)."""
    source = replace(claim.source, project_id=project_id)
    if source_field is not None:
        source = replace(source, field=source_field)
    return replace(claim, source=source)


def index_model(connection: Connection, repository: str, model: str, *fields: tuple[str, str, str | None]) -> None:
    store = FactStore(connection)
    facts = model_facts(model, *fields, repository=repository)
    store.replace_file_facts(SourceFile(repository, f"app/metadata/model/{model}.php", "c1", "h", "php"), facts)
    store.finish_build(store.start_build(repository, BuildKind.FULL, None, "c1"))


def store_claims(connection: Connection, record: str, *claims: Claim, record_type: str = "doc") -> None:
    ClaimStore(connection).replace_record_claims(RecordKey(record_type, record), list(claims))


def build_claims(connection: Connection) -> None:
    store = ClaimStore(connection)
    store.finish_build(store.start_build(BuildKind.FULL))


def ids_of(body: dict[str, Any]) -> list[str]:
    return [item["id"] for item in body["conflicts"]]


async def test_a_claim_against_a_code_fact_comes_with_the_evidence_of_both_sides(
    app: FastAPI, db_connection: Connection
) -> None:
    index_model(db_connection, "r-p1", "Workspace", ("deleted", "bool", None))
    store_claims(db_connection, "d1", _p1(has("Workspace", "isArchived", "d1")))
    build_claims(db_connection)

    status, body = await get(app, "subject=Workspace")

    assert status == 200 and body["status"] == "ok" and body["subject"] == "model:Workspace"
    [conflict] = body["conflicts"]
    assert conflict["kind"] == "claim_vs_fact" and conflict["predicate"] == "has_field"
    claim_side, fact_side = conflict["sides"]
    assert claim_side["role"] == "claim" and claim_side["value"] == {"field": "isArchived"}
    assert claim_side["source"] == {
        "type": "doc",
        "id": "d1",
        "projectId": "p1",
        "field": "plainText",
        "offsetStart": 0,
        "offsetEnd": 7,
    }
    assert claim_side["quote"] == "a claim"
    assert fact_side["role"] == "fact" and fact_side["value"] == {"field": "isArchived", "present": False}
    assert [item["repository"] for item in fact_side["evidence"]] == ["r-p1"]
    assert conflict["possiblyStale"] is False and body["truncated"] is False
    assert [entry.get("source", entry.get("repository")) for entry in body["index"]] == ["r-p1", "gaia"]


async def test_two_claims_against_each_other_are_a_conflict_and_a_field_subject_narrows_it(
    app: FastAPI, db_connection: Connection
) -> None:
    store_claims(db_connection, "d1", _p1(typed("Workspace", "deleted", "boolean", "d1")))
    store_claims(db_connection, "d2", _p1(typed("Workspace", "deleted", "datetime", "d2")))
    store_claims(db_connection, "d3", _p1(has("Workspace", "owner", "d3")), _p1(lacks("Workspace", "owner", "d3")))
    build_claims(db_connection)

    _, whole = await get(app, "subject=model:Workspace")
    _, narrowed = await get(app, "subject=field:Workspace.deleted")
    _, other = await get(app, "subject=field:Workspace.nothing")

    assert [item["kind"] for item in whole["conflicts"]] == ["claim_vs_claim"] * len(whole["conflicts"])
    assert len(whole["conflicts"]) == 1
    assert ids_of(narrowed) == ids_of(whole) and narrowed["conflicts"][0]["subject"] == "field:Workspace.deleted"
    assert other["status"] == "not_found" and other["conflicts"] == []


async def test_a_conflict_whose_other_side_the_caller_cannot_see_is_not_returned(
    app: FastAPI, db_connection: Connection
) -> None:
    store_claims(db_connection, "d1", _p1(typed("Workspace", "deleted", "boolean", "d1")))
    store_claims(db_connection, "d2", _p1(typed("Workspace", "deleted", "datetime", "d2"), project_id="p3"))
    store_claims(db_connection, "d4", _p1(typed("Workspace", "deleted", "int", "d4"), source_field="secret"))
    index_model(db_connection, "r-p3", "Workspace", ("deleted", "datetime", None))
    store_claims(db_connection, "d5", _p1(has("Workspace", "hidden", "d5"), project_id="p3"))
    build_claims(db_connection)

    status, body = await get(app, "subject=model:Workspace")

    assert status == 200 and body["conflicts"] == [] and body["truncated"] is False
    assert body["status"] == "not_found" or body["status"] == "ok"
    assert "r-p3" not in str(body) and "d2" not in str(body) and "d4" not in str(body)


async def test_a_visible_claim_does_not_conflict_with_a_hidden_one_and_a_project_without_ai_is_hidden(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway
) -> None:
    gateway.tokens[TOKEN] = member("p1", "p3", readable=READABLE)
    store_claims(db_connection, "d1", _p1(typed("Workspace", "deleted", "boolean", "d1")))
    store_claims(db_connection, "d2", _p1(typed("Workspace", "deleted", "datetime", "d2"), project_id="p3"))
    build_claims(db_connection)

    _, body = await get(app, "subject=model:Workspace")

    assert body["conflicts"] == []  # p3 has no Projectai switch on: its records are hidden (D-010)

    SourceStore(db_connection).add_projects(["p3"])
    _, body = await get(app, "subject=model:Workspace")

    assert len(body["conflicts"]) == 1


async def test_a_field_the_caller_cannot_read_is_never_used(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway
) -> None:
    gateway.tokens[TOKEN] = member("p1", readable={"Doc": frozenset({"title"}), "Doccontent": frozenset({"html"})})
    store_claims(db_connection, "d1", _p1(typed("Workspace", "deleted", "boolean", "d1")))
    store_claims(db_connection, "d2", _p1(typed("Workspace", "deleted", "datetime", "d2")))
    build_claims(db_connection)

    status, body = await get(app, "subject=model:Workspace")

    assert status == 200 and body["conflicts"] == [] and body["status"] == "not_found"


async def test_repository_limits_the_code_side_but_claims_against_claims_stay(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway
) -> None:
    gateway.tokens[TOKEN] = member("p1", "p2", readable=READABLE)
    index_model(db_connection, "r-p1", "Workspace", ("deleted", "bool", None))
    index_model(db_connection, "r-p2", "Workspace", ("deleted", "bool", None))
    store_claims(db_connection, "d1", _p1(has("Workspace", "owner", "d1")))
    store_claims(db_connection, "d2", _p1(has("Workspace", "x", "d2")), _p1(lacks("Workspace", "x", "d2b")))
    build_claims(db_connection)

    _, both = await get(app, "subject=model:Workspace")
    _, one = await get(app, "subject=model:Workspace&repository=r-p2")
    _, unseen = await get(app, "subject=model:Workspace&repository=r-p3")

    def kinds(body: dict[str, Any]) -> list[str]:
        return sorted(item["kind"] for item in body["conflicts"])

    assert kinds(both) == ["claim_vs_claim"] + ["claim_vs_fact"] * 4
    assert kinds(one) == ["claim_vs_claim", "claim_vs_fact", "claim_vs_fact"]
    assert kinds(unseen) == ["claim_vs_claim"]
    assert {entry["repository"] for entry in one["index"] if "repository" in entry} == {"r-p2"}


async def test_staleness_follows_the_clocks_of_the_repository_and_of_the_gaia_claims(
    app: FastAPI, db_connection: Connection, now: Now
) -> None:
    index_model(db_connection, "r-p1", "Workspace", ("deleted", "bool", None))
    store_claims(db_connection, "d1", _p1(has("Workspace", "isArchived", "d1")))
    build_claims(db_connection)
    built = db_connection.execute(text("select max(finished_at) from claim_builds")).scalar_one()
    now.value = built + timedelta(hours=1)

    _, fresh = await get(app, "subject=Workspace")

    assert fresh["stale"] is False and fresh["conflicts"][0]["possiblyStale"] is False
    assert datetime.fromisoformat(fresh["conflicts"][0]["indexedAt"]) >= built - timedelta(hours=1)

    now.value = built + THRESHOLD + timedelta(seconds=1)
    _, old = await get(app, "subject=Workspace")

    gaia = old["index"][-1]
    assert gaia["source"] == "gaia" and gaia["stale"] is True and gaia["reasons"] == ["index_old"]
    assert old["stale"] is True and old["conflicts"][0]["possiblyStale"] is True


async def test_a_pending_source_change_and_a_failed_claim_build_make_the_gaia_index_stale(
    app: FastAPI, db_connection: Connection, now: Now
) -> None:
    store_claims(db_connection, "d1", _p1(has("Workspace", "a", "d1")), _p1(lacks("Workspace", "a", "d1b")))
    build_claims(db_connection)
    claims = ClaimStore(db_connection)
    claims.finish_build(claims.start_build(BuildKind.INCREMENTAL), error="boom")
    db_connection.execute(
        source_journal.insert().values(type="doc", gaia_id="d1", change="updated", detected_at=now.value)
    )
    built = db_connection.execute(text("select max(finished_at) from claim_builds")).scalar_one()
    now.value = built

    _, body = await get(app, "subject=Workspace")

    gaia = body["index"][-1]
    assert gaia["reasons"] == ["source_changed", "build_failed"] and body["conflicts"][0]["possiblyStale"] is True


async def test_at_most_a_hundred_conflicts_come_back_and_truncated_says_so(
    app: FastAPI, db_connection: Connection
) -> None:
    for number in range(MAX_CONFLICTS + 1):
        store_claims(db_connection, f"a{number}", _p1(has("Workspace", f"f{number}", f"a{number}")))
        store_claims(db_connection, f"b{number}", _p1(lacks("Workspace", f"f{number}", f"b{number}")))
    build_claims(db_connection)

    _, body = await get(app, "subject=Workspace")

    assert len(body["conflicts"]) == MAX_CONFLICTS and body["truncated"] is True


async def test_an_unknown_subject_a_bad_subject_and_a_missing_token(app: FastAPI) -> None:
    status, body = await get(app, "subject=Nothing")
    assert status == 200 and body["status"] == "not_found" and body["conflicts"] == [] and body["index"] == []

    status, body = await get(app, "subject=relation:x")
    assert status == 200 and body["status"] == "not_found"

    assert (await get(app, "subject=%20"))[0] == 400
    assert (await get(app, "subject=field:Workspace"))[0] == 400
    assert (await get(app, "subject=Workspace", token=None))[0] == 401


async def test_without_a_database_the_use_case_is_unavailable(app: FastAPI) -> None:
    app.state.conflicts_service = None

    status, body = await get(app, "subject=Workspace")

    assert status == 503 and body["error"]["code"] == "index_unavailable"
