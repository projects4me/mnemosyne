"""POST /validate over HTTP: real Postgres (a rolled-back connection), fake Gaia, a controlled clock."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection
from sqlalchemy.exc import OperationalError

from app.config import Settings
from app.conventions.roles import load_lexicon
from app.domain.candidate_rule import CandidateRule
from app.domain.conventions import Convention
from app.domain.facts import Evidence
from app.main import create_app
from app.repositories.candidate_rule_store import CandidateRuleStore
from app.repositories.fact_store import BuildKind, FactStore, SourceFile
from app.repositories.facts_view import SqlFactsView
from app.repositories.registry_store import RegistryStore
from app.services.access import CallerResolver
from app.services.registry_sync import RegistrySync
from app.services.validate_service import ValidateService
from tests.access_fakes import PROJECTS, REPOSITORIES, Clock, FakeGateway, member
from tests.test_facts_api_integration import PATH, THRESHOLD, Now, finished_at, workspace_fact

TOKEN = "caller-token-0123456789"
DRAFT = "| Field | Type |\n|---|---|\n| `isDeleted` | boolean |\n| `createdAt` | datetime |\n| name | string |\n"


def role_convention(repository: str, role: str, field: str, support: int, total: int) -> Convention:
    evidence = Evidence(repository, "c1", PATH, 52, 58)
    return Convention(
        subject=f"convention:field_role.{role}",
        repository=repository,
        value={"role": role, "field": field},
        support=support,
        total=total,
        exceptions=(),
        evidence=(evidence,),
    )


def index(connection: Connection, repository: str) -> None:
    store = FactStore(connection)
    store.replace_file_facts(SourceFile(repository, PATH, "c1", "h", "php"), [workspace_fact(repository)])
    store.replace_conventions(
        repository,
        [
            role_convention(repository, "soft_delete", "deleted", 61, 63),
            role_convention(repository, "creation_time", "dateCreated", 63, 63),
        ],
    )
    store.finish_build(store.start_build(repository, BuildKind.FULL, None, "c1"))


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


def service(connection: Connection, now: Now, max_chars: int = 1000) -> ValidateService:
    @contextmanager
    def open_view() -> Iterator[SqlFactsView]:
        yield SqlFactsView(connection)

    return ValidateService(open_view, THRESHOLD, load_lexicon(), max_chars, now)


@pytest.fixture
async def app(db_connection: Connection, gateway: FakeGateway, now: Now) -> FastAPI:
    await RegistrySync(gateway).run(RegistryStore(db_connection))
    app = create_app(Settings(_env_file=None))
    app.state.caller_resolver = CallerResolver(gateway, ttl_seconds=0, clock=Clock())
    app.state.validate_service = service(db_connection, now)
    return app


async def post(app: FastAPI, body: dict[str, Any], token: str | None = TOKEN) -> tuple[int, dict[str, Any]]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/validate", json=body, headers=headers)
    return response.status_code, response.json()


async def test_names_that_break_the_conventions_are_reported_with_support(
    app: FastAPI, db_connection: Connection, now: Now
) -> None:
    index(db_connection, "r-p1")
    now.value = finished_at(db_connection, "r-p1")

    status, body = await post(app, {"draft": DRAFT, "subject": "Contact"})

    assert status == 200
    assert body["subject"] == "model:Contact" and body["status"] == "not_found" and body["valid"] is False
    first, second = body["violations"]
    assert (first["identifier"], first["expected"], first["role"], first["support"], first["total"]) == (
        "isDeleted",
        "deleted",
        "soft_delete",
        61,
        63,
    )
    assert first["position"] == {"offset": 30, "line": 3, "column": 4}
    assert first["rule"] == "field_role_name" and first["repository"] == "r-p1"
    assert first["convention"] == "convention:field_role.soft_delete"
    assert first["message"] == "Soft-delete field is named 'deleted' in 61 of 63 models."
    assert first["evidence"][0]["path"] == PATH
    assert (second["identifier"], second["expected"], second["support"]) == ("createdAt", "dateCreated", 63)
    assert body["stale"] is False and body["index"][0]["repository"] == "r-p1"


async def test_a_draft_that_follows_the_conventions_is_valid(app: FastAPI, db_connection: Connection, now: Now) -> None:
    index(db_connection, "r-p1")
    now.value = finished_at(db_connection, "r-p1")

    _, body = await post(app, {"draft": "Fields: `deleted`, `dateCreated`, `name`.", "subject": "model:Workspace"})

    assert body["valid"] is True and body["violations"] == [] and body["status"] == "ok"


async def test_names_in_prose_are_not_flagged_and_a_subject_is_optional(
    app: FastAPI, db_connection: Connection, now: Now
) -> None:
    index(db_connection, "r-p1")
    now.value = finished_at(db_connection, "r-p1")

    _, body = await post(app, {"draft": "Do not call it isDeleted or createdAt."})

    assert body["valid"] is True and body["violations"] == []
    assert body["subject"] is None and body["status"] == "not_found"


async def test_a_stale_index_is_reported(app: FastAPI, db_connection: Connection, now: Now) -> None:
    index(db_connection, "r-p1")
    now.value = finished_at(db_connection, "r-p1") + THRESHOLD + timedelta(seconds=1)

    _, body = await post(app, {"draft": "`x`"})

    assert body["stale"] is True and body["index"][0]["reasons"] == ["index_old"]


async def test_no_violations_come_from_repositories_the_caller_cannot_see(
    app: FastAPI, db_connection: Connection, now: Now
) -> None:
    index(db_connection, "r-p3")  # workspace w2: p1's caller does not see it
    now.value = datetime.now(UTC)

    _, everything = await post(app, {"draft": DRAFT})
    _, hidden = await post(app, {"draft": DRAFT, "repository": "r-p3"})

    assert everything["valid"] is None and everything["violations"] == [] and everything["index"] == []
    assert hidden == everything


async def test_nothing_indexed_is_not_checked_rather_than_passed(app: FastAPI) -> None:
    _, body = await post(app, {"draft": DRAFT, "subject": "Contact"})

    assert body == {
        "subject": "model:Contact",
        "status": "not_found",
        "valid": None,
        "violations": [],
        "index": [],
        "stale": False,
    }


async def test_an_oversize_draft_is_413(app: FastAPI, db_connection: Connection, now: Now) -> None:
    app.state.validate_service = service(db_connection, now, max_chars=10)

    status, body = await post(app, {"draft": "x" * 11})

    assert status == 413 and body["error"]["code"] == "draft_too_large"
    assert (await post(app, {"draft": "x" * 10}))[0] == 200


@pytest.mark.parametrize("body", [{}, {"draft": 3}, {"subject": "model:X"}])
async def test_a_missing_or_malformed_draft_is_400(app: FastAPI, body: dict[str, Any]) -> None:
    status, answer = await post(app, body)

    assert status == 400 and answer["error"]["code"] == "invalid_request"


async def test_a_kind_prefix_without_a_name_is_400(app: FastAPI) -> None:
    status, answer = await post(app, {"draft": "x", "subject": "model:"})

    assert status == 400 and answer["error"]["code"] == "invalid_request"


async def test_no_token_is_401(app: FastAPI) -> None:
    status, answer = await post(app, {"draft": "x"}, token=None)

    assert status == 401 and answer["error"]["code"] == "invalid_token"


async def test_without_an_index_the_answer_is_503(app: FastAPI) -> None:
    app.state.validate_service = None

    status, answer = await post(app, {"draft": "x"})

    assert status == 503 and answer["error"]["code"] == "index_unavailable"


async def test_an_unreadable_index_is_503(app: FastAPI, now: Now) -> None:
    @contextmanager
    def broken() -> Iterator[SqlFactsView]:
        raise OperationalError("select", {}, Exception("down"))
        yield  # pragma: no cover

    app.state.validate_service = ValidateService(broken, THRESHOLD, load_lexicon(), 100, now)

    status, answer = await post(app, {"draft": "x"})

    assert status == 503 and answer["error"]["code"] == "index_unavailable"


async def test_a_candidate_rule_is_never_a_violation(app: FastAPI, db_connection: Connection, now: Now) -> None:
    index(db_connection, "r-p1")
    now.value = finished_at(db_connection, "r-p1")
    CandidateRuleStore(db_connection).replace("p1", [CandidateRule("p1", "createdBy", "createdUser", 9, 0, ())])

    _, body = await post(app, {"draft": "Fields: `createdBy`, `deleted`, `dateCreated`.", "subject": "model:Workspace"})

    assert body["valid"] is True and body["violations"] == []
