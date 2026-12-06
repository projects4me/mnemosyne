"""Candidate rules recomputed after each intake (D-014): real Postgres (a rolled-back connection)."""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Connection, Engine, create_engine, text

from app.config import Settings
from app.domain.candidate_rule import CandidateRule, RuleExample
from app.domain.feedback import Feedback, Mode, Outcome
from app.factories.learn import build_candidate_rules_service
from app.main import create_app
from app.repositories.candidate_rule_store import CandidateRuleStore
from app.repositories.candidate_rule_work import SqlRuleUnitOfWork, SqlRuleWork, lock
from app.repositories.feedback_store import FeedbackStore
from app.services.access import CallerResolver
from app.services.candidate_rules_service import CandidateRulesService
from app.services.learn_service import LearnService
from tests.access_fakes import Clock, FakeGateway, member
from tests.test_learn_api_integration import ConnectionWriter

TOKEN = "caller-token-0123456789"


class ConnectionUnit:
    """The SQL work on the test's rolled-back connection, under the same lock the engine's unit takes."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    @contextmanager
    def begin(self, project_id: str) -> Iterator[SqlRuleWork]:
        lock(self._connection, project_id)
        yield SqlRuleWork(self._connection)


class FailingUnit:
    @contextmanager
    def begin(self, project_id: str) -> Iterator[SqlRuleWork]:
        raise RuntimeError("SECRET-suggestion-text")
        yield  # pragma: no cover


class SpyRules:
    def __init__(self) -> None:
        self.projects: list[str] = []

    def refresh(self, project_id: str) -> None:
        self.projects.append(project_id)


def edited(sid: str, project: str = "p1") -> Feedback:
    return Feedback(sid, project, f"d-{sid}", Mode.REVIEW, Outcome.EDITED, True, "| `isDeleted` |", "| `deleted` |")


def rule_rows(connection: Connection) -> list[Any]:
    return list(connection.execute(text("SELECT * FROM candidate_rules ORDER BY project_id, from_token")))


def test_refresh_stores_the_mined_rules_of_the_project(db_connection: Connection) -> None:
    store = FeedbackStore(db_connection)
    for n in range(3):
        store.add(edited(f"s{n}"), None)
    store.add(edited("x1", project="p2"), None)

    CandidateRulesService(ConnectionUnit(db_connection), min_support=3).refresh("p1")

    (row,) = rule_rows(db_connection)
    assert (row.project_id, row.from_token, row.to_token, row.support, row.contradictions) == (
        "p1",
        "isDeleted",
        "deleted",
        3,
        0,
    )
    assert row.examples[0] == {
        "suggestionId": "s0",
        "docId": "d-s0",
        "suggested": "| `isDeleted` |",
        "kept": "| `deleted` |",
    }
    assert row.updated_at is not None


def test_replace_drops_the_old_rules_of_that_project_only(db_connection: Connection) -> None:
    store = CandidateRuleStore(db_connection)
    example = RuleExample("s1", "d1", "a", "b")
    store.replace("p1", [CandidateRule("p1", "a", "b", 3, 0, (example,))])
    store.replace("p2", [CandidateRule("p2", "c", "d", 4, 1, ())])

    store.replace("p1", [CandidateRule("p2", "ignored", "x", 9, 0, ())])

    assert [(row.project_id, row.from_token) for row in rule_rows(db_connection)] == [("p2", "c")]


def test_below_the_minimum_support_the_project_has_no_rules(db_connection: Connection) -> None:
    FeedbackStore(db_connection).add(edited("s1"), None)
    CandidateRuleStore(db_connection).replace("p1", [CandidateRule("p1", "old", "new", 3, 0, ())])

    CandidateRulesService(ConnectionUnit(db_connection), min_support=3).refresh("p1")

    assert rule_rows(db_connection) == []


def test_a_failed_refresh_is_logged_by_type_only(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    CandidateRulesService(FailingUnit(), min_support=3).refresh("p1")

    assert "RuntimeError" in caplog.text and "SECRET" not in caplog.text


def test_the_engine_unit_locks_and_commits_one_transaction(migrated_engine: Engine) -> None:
    with SqlRuleUnitOfWork(migrated_engine).begin("p-unit-test") as work:
        assert work.outcomes("p-unit-test") == []
        work.replace("p-unit-test", [])


def test_the_factory_needs_a_database() -> None:
    settings = Settings(_env_file=None)
    assert settings.learn_min_support == 3
    assert build_candidate_rules_service(settings, None) is None
    engine = create_engine("postgresql+psycopg://u:p@localhost/db")
    assert isinstance(build_candidate_rules_service(settings, engine), CandidateRulesService)
    engine.dispose()


@pytest.fixture
def app(db_connection: Connection) -> FastAPI:
    gateway = FakeGateway()
    gateway.tokens[TOKEN] = member("p1")
    app = create_app(Settings(_env_file=None))
    app.state.caller_resolver = CallerResolver(gateway, ttl_seconds=0, clock=Clock())
    app.state.learn_service = LearnService(ConnectionWriter(db_connection), 1000)
    app.state.candidate_rules_service = CandidateRulesService(ConnectionUnit(db_connection), min_support=3)
    return app


async def post(app: FastAPI, sid: str, **changes: Any) -> int:
    payload = {
        "suggestionId": sid,
        "projectId": "p1",
        "docId": f"d-{sid}",
        "mode": "review",
        "outcome": "edited",
        "grounded": True,
        "suggested": "| `createdBy` | varchar |",
        "kept": "| `createdUser` | varchar |",
        **changes,
    }
    headers = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/learn", content=json.dumps(payload), headers=headers)
    return response.status_code


async def test_each_new_outcome_recomputes_the_project_rules(app: FastAPI, db_connection: Connection) -> None:
    for n in range(2):
        assert await post(app, f"s{n}") == 202
    assert rule_rows(db_connection) == []

    assert await post(app, "s2") == 202
    assert [(row.from_token, row.to_token, row.support) for row in rule_rows(db_connection)] == [
        ("createdBy", "createdUser", 3)
    ]

    await post(app, "a1", outcome="accepted", suggested="`createdBy`", kept="`createdBy`")
    assert rule_rows(db_connection)[0].contradictions == 1


async def test_a_duplicate_or_refused_outcome_recomputes_nothing(app: FastAPI) -> None:
    spy = SpyRules()
    app.state.candidate_rules_service = spy

    await post(app, "s1")
    await post(app, "s1")
    await post(app, "s1", kept="other")
    await post(app, "s2", projectId="p9")

    assert spy.projects == ["p1"]
