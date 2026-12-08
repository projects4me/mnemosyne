"""POST /learn over HTTP: real Postgres (a rolled-back connection) and a fake Gaia."""

import json
import logging
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection, text

from app.config import Settings
from app.domain.feedback import Feedback
from app.main import create_app
from app.repositories.feedback_store import FeedbackStore
from app.services.access import CallerResolver
from app.services.learn_service import FeedbackWriter, LearnService
from tests.access_fakes import Clock, FakeGateway, member

TOKEN = "caller-token-0123456789"
SECRET_TEXT = "ZZ-secret-suggestion-text"
LIMIT = 50


class ConnectionWriter:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def add(self, item: Feedback, caller_sub: str | None) -> Feedback | None:
        return FeedbackStore(self._connection).add(item, caller_sub)


def body(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "suggestionId": "sg-1",
        "projectId": "p1",
        "docId": "d-1",
        "mode": "review",
        "outcome": "edited",
        "grounded": True,
        "suggested": "| `isDeleted` |",
        "kept": "| `deleted` |",
    }
    base.update(changes)
    return base


@pytest.fixture
def gateway() -> FakeGateway:
    fake = FakeGateway()
    fake.tokens[TOKEN] = member("p1")
    return fake


@pytest.fixture
def app(db_connection: Connection, gateway: FakeGateway) -> FastAPI:
    app = create_app(Settings(_env_file=None))
    app.state.caller_resolver = CallerResolver(gateway, ttl_seconds=0, clock=Clock())
    writer: FeedbackWriter = ConnectionWriter(db_connection)
    app.state.learn_service = LearnService(writer, LIMIT)
    return app


async def post(app: FastAPI, payload: dict[str, Any], token: str | None = TOKEN) -> tuple[int, dict[str, Any]]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/learn", json=payload, headers=headers)
    return response.status_code, response.json()


async def post_raw(app: FastAPI, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Posts JSON with every non-ASCII character escaped, so a lone surrogate reaches the server."""
    headers = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/learn", content=json.dumps(payload).encode("ascii"), headers=headers)
    return response.status_code, response.json()


def rows(connection: Connection) -> list[Any]:
    return list(connection.execute(text("SELECT * FROM feedback ORDER BY id")))


@pytest.mark.parametrize(
    "changes",
    [
        {"outcome": "accepted", "kept": "| `isDeleted` |"},
        {"outcome": "edited"},
        {"outcome": "rejected", "kept": ""},
        {"outcome": "expired", "kept": ""},
    ],
)
async def test_each_outcome_is_stored(app: FastAPI, db_connection: Connection, changes: dict[str, Any]) -> None:
    status, answer = await post(app, body(**changes))

    assert status == 202
    assert answer == {"suggestionId": "sg-1", "status": "stored", "duplicate": False}
    (row,) = rows(db_connection)
    assert (row.project_id, row.doc_id, row.mode, row.outcome, row.grounded, row.caller_sub) == (
        "p1",
        "d-1",
        "review",
        changes["outcome"],
        True,
        "u1",
    )
    assert row.received_at is not None


async def test_the_same_body_again_is_a_duplicate_stored_once(app: FastAPI, db_connection: Connection) -> None:
    await post(app, body())
    status, answer = await post(app, body())

    assert status == 202 and answer["duplicate"] is True
    assert len(rows(db_connection)) == 1


async def test_a_different_body_for_the_same_id_is_409_and_changes_nothing(
    app: FastAPI, db_connection: Connection
) -> None:
    await post(app, body())
    status, answer = await post(app, body(kept="| `other` |"))

    assert status == 409 and answer["error"]["code"] == "idempotency_conflict"
    assert [row.kept for row in rows(db_connection)] == ["| `deleted` |"]


async def test_a_project_the_caller_is_not_in_is_403_and_stores_nothing(
    app: FastAPI, db_connection: Connection
) -> None:
    status, answer = await post(app, body(projectId="p2"))

    assert status == 403 and answer["error"]["code"] == "forbidden"
    assert rows(db_connection) == []


@pytest.mark.parametrize("field", ["suggested", "kept"])
async def test_an_oversize_text_is_413(app: FastAPI, db_connection: Connection, field: str) -> None:
    status, answer = await post(app, body(outcome="edited", **{field: "x" * (LIMIT + 1)}))

    assert status == 413 and answer["error"]["code"] == "payload_too_large"
    assert field in answer["error"]["message"] and rows(db_connection) == []


async def test_a_text_of_exactly_the_limit_is_stored(app: FastAPI) -> None:
    status, _ = await post(app, body(suggested="x" * LIMIT))

    assert status == 202


async def test_the_same_id_in_another_project_is_a_separate_row(
    app: FastAPI, db_connection: Connection, gateway: FakeGateway
) -> None:
    gateway.tokens[TOKEN] = member("p1", "p2")
    await post(app, body())
    status, answer = await post(app, body(projectId="p2", kept="| `other` |"))

    assert status == 202 and answer["duplicate"] is False
    assert [row.project_id for row in rows(db_connection)] == ["p1", "p2"]


@pytest.mark.parametrize("field", ["suggested", "kept"])
@pytest.mark.parametrize("bad", ["a\x00b", "a\ud800b"])
async def test_a_text_the_store_cannot_hold_is_400(
    app: FastAPI, db_connection: Connection, field: str, bad: str
) -> None:
    status, answer = await post_raw(app, body(outcome="edited", **{field: bad}))

    assert status == 400 and answer["error"]["code"] == "invalid_request"
    assert rows(db_connection) == []


@pytest.mark.parametrize("key", ["suggestionId", "projectId", "docId"])
@pytest.mark.parametrize("value", ["", "x" * 201])
async def test_an_empty_or_overlong_id_is_400(app: FastAPI, db_connection: Connection, key: str, value: str) -> None:
    status, _ = await post(app, body(**{key: value}))

    assert status == 400 and rows(db_connection) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"mode": "proactive", "outcome": "accepted", "kept": "| `isDeleted` |"},
        {"mode": "proactive", "outcome": "edited"},
        {"mode": "proactive", "outcome": "rejected", "kept": ""},
        {"mode": "proactive", "outcome": "expired", "kept": ""},
    ],
)
async def test_proactive_mode_stores_every_outcome(
    app: FastAPI, db_connection: Connection, changes: dict[str, Any]
) -> None:
    status, _ = await post(app, body(**changes))

    assert status == 202
    (row,) = rows(db_connection)
    assert (row.mode, row.outcome) == (changes["mode"], changes["outcome"])


@pytest.mark.parametrize(
    "changes",
    [
        {"outcome": "accepted"},  # kept differs from suggested
        {"outcome": "edited", "kept": "| `isDeleted` |"},  # kept equals suggested
        {"outcome": "rejected"},  # kept not empty
        {"outcome": "expired"},  # kept not empty
        {"outcome": "ignored"},
        {"mode": "chat"},
        {"unknown": 1},
        {"grounded": "maybe"},
    ],
)
async def test_an_invalid_body_is_400(app: FastAPI, db_connection: Connection, changes: dict[str, Any]) -> None:
    status, answer = await post(app, body(**changes))

    assert status == 400 and answer["error"]["code"] == "invalid_request"
    assert rows(db_connection) == []


@pytest.mark.parametrize(
    "missing", ["suggestionId", "projectId", "docId", "mode", "outcome", "grounded", "suggested", "kept"]
)
async def test_a_missing_key_is_400(app: FastAPI, missing: str) -> None:
    payload = body()
    del payload[missing]

    assert (await post(app, payload))[0] == 400


async def test_an_invalid_token_is_401(app: FastAPI) -> None:
    assert (await post(app, body(), token="nope"))[0] == 401
    assert (await post(app, body(), token=None))[0] == 401


async def test_gaia_down_is_503(app: FastAPI, gateway: FakeGateway) -> None:
    gateway.fail_with()

    status, answer = await post(app, body())

    assert status == 503 and answer["error"]["code"] == "gaia_unavailable"


async def test_without_a_database_it_is_503(app: FastAPI) -> None:
    app.state.learn_service = None

    status, answer = await post(app, body())

    assert status == 503 and answer["error"]["code"] == "index_unavailable"


async def test_the_suggestion_text_is_never_logged(app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    await post(app, body(suggested=SECRET_TEXT, kept="x"))  # edited
    await post(app, body(suggested=SECRET_TEXT, kept="y"))  # conflict
    await post(app, body(projectId="p9", suggested=SECRET_TEXT))  # forbidden

    assert SECRET_TEXT not in caplog.text
