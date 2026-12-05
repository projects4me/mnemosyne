"""The v1 acceptance scenario, end to end through the real pieces; only Gaia is faked.

A temporary git repository holding the frozen Gaia corpus is registered through the fake Gaia, its credential is set
through the CLI, then one poll and one build run on the real scheduler jobs. What a caller asks over REST and MCP is
checked against what the corpus holds (tests/corpus/README.md): the field-role conventions with their support counts
and source files, the draft check, access by project, and staleness after a commit that changes a metadata file.
"""

import io
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import Engine

from app.adapters.database import create_db_engine
from app.adapters.gaia_gateway import GaiaRepository
from app.adapters.git_subprocess import SubprocessGitGateway
from app.cli import EXIT_OK
from app.cli import main as cli
from app.config import Settings
from app.factories.builder import build_builder
from app.factories.credentials import build_secret_box
from app.main import create_app
from app.repositories.unit_of_work import SqlUnitOfWork
from app.security.redaction import SecretRedactor
from app.services.access import CallerResolver
from app.services.maintenance import Maintenance
from app.services.poller import RepositoryPoller
from app.services.registry_sync import RegistrySync
from tests.access_fakes import PROJECTS, Clock, FakeGateway, member
from tests.conftest import alembic_config
from tests.corpus_helpers import SOURCES
from tests.credential_helpers import keys_spec, new_key, new_secret_value
from tests.git_helpers import Origin
from tests.test_mcp_integration import BASE, TOKEN, call_tool, serving

REPOSITORY_ID = "r-corpus"
OTHER_TOKEN = "other-project-token-0123456789"
DRAFT = "| Field | Type |\n|---|---|\n| `isDeleted` | boolean |\n| `createdAt` | datetime |\n| name | string |\n"
ROLE_FIELDS = {
    "convention:field_role.soft_delete": ("deleted", 58),
    "convention:field_role.creation_time": ("dateCreated", 66),
    "convention:field_role.creator": ("createdUser", 59),
}
MODEL_DIR = "app/metadata/model/"


@pytest.fixture
def engine(scratch_database_url: str) -> Iterator[Engine]:
    command.upgrade(alembic_config(scratch_database_url), "head")
    engine = create_db_engine(scratch_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def origin(tmp_path: Path) -> Origin:
    """A git repository on `main` holding the Gaia corpus files."""
    origin = Origin(tmp_path / "origin")
    shutil.copytree(SOURCES, origin.path, dirs_exist_ok=True)
    origin.commit("the corpus")
    return origin


@pytest.fixture
def gateway(origin: Origin) -> FakeGateway:
    fake = FakeGateway()
    fake.projects = list(PROJECTS)
    fake.repositories = [GaiaRepository(REPOSITORY_ID, "w1", "p1", origin.url, "main")]
    fake.tokens[TOKEN] = member("p1")
    fake.tokens[OTHER_TOKEN] = member("p3")
    return fake


@pytest.fixture
def settings(scratch_database_url: str, tmp_path: Path) -> Settings:
    # model_copy, because the DATABASE_URL in the test environment wins over a database_url keyword.
    return Settings(_env_file=None).model_copy(
        update={
            "database_url": scratch_database_url,
            # No Gaia settings, whatever the shell exports: create_app then builds no scheduler of its own.
            "gaia_url": "",
            "gaia_client_id": "",
            "gaia_client_secret": SecretStr(""),
            "credential_keys": SecretStr(keys_spec(k1=new_key())),
            "credential_key_id": "k1",
            "data_dir": tmp_path / "data",
        }
    )


@pytest.fixture
def maintenance(engine: Engine, settings: Settings, gateway: FakeGateway, tmp_path: Path) -> Maintenance:
    """The scheduler's jobs, run on demand, on the real poller, builder and stores."""
    git = SubprocessGitGateway(tmp_path / "mirrors")
    uow = SqlUnitOfWork(engine, build_secret_box(settings), SecretRedactor())
    return Maintenance(uow, RegistrySync(gateway), RepositoryPoller(git), build_builder(settings, git))


@pytest.fixture
def app(settings: Settings, gateway: FakeGateway) -> FastAPI:
    app = create_app(settings)
    app.state.caller_resolver = CallerResolver(gateway, ttl_seconds=0, clock=Clock())
    return app


async def rest(app: FastAPI, method: str, path: str, token: str = TOKEN, **kwargs: Any) -> dict[str, Any]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as client:
        response = await client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()


async def facts_both_ways(app: FastAPI, subject: str, token: str = TOKEN) -> dict[str, Any]:
    """The facts answer over REST, which the MCP tool must return unchanged."""
    answer = await rest(app, "GET", "/facts", token, params={"subject": subject})
    result = await call_tool(app, "mnemosyne_facts", {"subject": subject}, token)
    assert not result.isError
    assert result.structuredContent == answer
    return answer


def only_index(answer: dict[str, Any]) -> dict[str, Any]:
    assert len(answer["index"]) == 1
    return answer["index"][0]


@serving
async def test_v1_scenario(app: FastAPI, maintenance: Maintenance, settings: Settings, origin: Origin) -> None:
    # The credential goes in through the CLI, on stdin only.
    assert cli(["credentials", "set", REPOSITORY_ID], io.StringIO(new_secret_value()), settings) == EXIT_OK

    # One registry sync, one poll (first sight asks for a full build) and one build.
    await maintenance.sync_registry()
    await maintenance.poll()
    await maintenance.build_requested()
    built_at = origin.head()

    # facts(Contacts): no such model, so not_found, but the model conventions apply, with support and sources.
    answer = await facts_both_ways(app, "Contacts")
    assert answer["status"] == "not_found" and answer["facts"] == []
    conventions = {item["subject"]: item for item in answer["conventions"]}
    for subject, (field, support) in ROLE_FIELDS.items():
        convention = conventions[subject]
        assert convention["value"]["field"] == field
        assert convention["support"] == support and convention["total"] == 87
        assert convention["repository"] == REPOSITORY_ID
        assert 0 < len(convention["evidence"]) <= 5
        for evidence in convention["evidence"]:
            assert evidence["commit"] == built_at
            assert evidence["path"].startswith(MODEL_DIR) and (SOURCES / evidence["path"]).is_file()
    assert only_index(answer)["indexedCommit"] == built_at
    assert answer["stale"] is False

    # validate flags the draft's role names with the conventions' counts, over REST and over MCP.
    body = {"draft": DRAFT, "subject": "Contact"}
    verdict = await rest(app, "POST", "/validate", json=body)
    assert verdict["valid"] is False
    flagged = {item["identifier"]: item for item in verdict["violations"]}
    assert set(flagged) == {"isDeleted", "createdAt"}
    assert flagged["isDeleted"]["expected"] == "deleted" and flagged["isDeleted"]["support"] == 58
    assert flagged["createdAt"]["expected"] == "dateCreated" and flagged["createdAt"]["support"] == 66
    assert (await call_tool(app, "mnemosyne_validate", body)).structuredContent == verdict

    # A caller from another project gets neither facts nor a check.
    nothing = await facts_both_ways(app, "Contacts", OTHER_TOKEN)
    assert nothing["status"] == "not_found"
    assert nothing["facts"] == [] and nothing["conventions"] == [] and nothing["index"] == []
    unchecked = await rest(app, "POST", "/validate", OTHER_TOKEN, json=body)
    assert unchecked["valid"] is None and unchecked["violations"] == [] and unchecked["index"] == []

    # A commit that changes a metadata file: possibly stale (source_changed) until the next build.
    workspace = SOURCES / MODEL_DIR / "Workspace.php"
    origin.write(MODEL_DIR + "Workspace.php", workspace.read_text(encoding="utf-8") + "\n// touched\n")
    changed_at = origin.commit("touch Workspace")
    await maintenance.poll()
    stale = await facts_both_ways(app, "Contacts")
    assert stale["stale"] is True
    assert only_index(stale)["reasons"] == ["source_changed"]
    assert only_index(stale)["indexedCommit"] == built_at

    await maintenance.build_nightly(datetime.now(UTC) + timedelta(days=1))
    fresh = await facts_both_ways(app, "Contacts")
    assert fresh["stale"] is False
    assert only_index(fresh)["indexedCommit"] == changed_at
