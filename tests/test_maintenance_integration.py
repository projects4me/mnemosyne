"""The scheduled jobs against Postgres: the per-repository advisory lock keeps two instances from double-building."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from alembic import command
from sqlalchemy import Engine

from app.adapters.database import create_db_engine
from app.adapters.gaia_gateway import GaiaRepository
from app.repositories.registry_store import RegistryStore
from app.repositories.unit_of_work import SqlUnitOfWork
from app.security.redaction import SecretRedactor
from app.services.builder import BuildOutcome, BuildStatus, BuildUnit
from app.services.maintenance import Maintenance
from tests.conftest import alembic_config
from tests.credential_helpers import box_with, new_key

SLOT = datetime(2026, 12, 5, 2, 0, tzinfo=UTC)


class CountingBuilder:
    def __init__(self) -> None:
        self.built: list[str] = []

    def incremental(self, repository_id: str, unit: BuildUnit) -> BuildOutcome:
        self.built.append(repository_id)
        return BuildOutcome(repository_id, BuildStatus.UP_TO_DATE)


@pytest.fixture
def engine(scratch_database_url: str) -> Iterator[Engine]:
    command.upgrade(alembic_config(scratch_database_url), "head")
    engine = create_db_engine(scratch_database_url)
    with engine.begin() as connection:
        RegistryStore(connection).replace_repositories(
            [GaiaRepository("r1", "w1", "p1", "u", "main"), GaiaRepository("r2", "w1", "p1", "u", "main")], SLOT
        )
    yield engine
    engine.dispose()


def instance(engine: Engine, builder: CountingBuilder) -> tuple[SqlUnitOfWork, Maintenance]:
    uow = SqlUnitOfWork(engine, box_with("k1", k1=new_key()), SecretRedactor())
    return uow, Maintenance(uow, cast(Any, None), cast(Any, None), cast(Any, builder))


async def test_a_repository_another_instance_is_building_is_skipped(engine: Engine) -> None:
    first_uow, _ = instance(engine, CountingBuilder())
    builder = CountingBuilder()
    _, second = instance(engine, builder)

    with first_uow.begin() as holder:
        assert holder.try_lock("r1")
        await second.build_nightly(SLOT)

    assert builder.built == ["r2"]


async def test_the_lock_is_released_when_the_transaction_ends(engine: Engine) -> None:
    first_uow, _ = instance(engine, CountingBuilder())
    builder = CountingBuilder()
    _, second = instance(engine, builder)

    with first_uow.begin() as holder:
        assert holder.try_lock("r1")
    await second.build_nightly(SLOT)

    assert builder.built == ["r1", "r2"]


def test_two_instances_do_not_share_a_lock_on_different_repositories(engine: Engine) -> None:
    uow_a, _ = instance(engine, CountingBuilder())
    uow_b, _ = instance(engine, CountingBuilder())

    with uow_a.begin() as a, uow_b.begin() as b:
        assert a.try_lock("r1")
        assert not b.try_lock("r1")
        assert b.try_lock("r2")


async def test_a_failing_build_does_not_stop_the_other_repositories(engine: Engine) -> None:
    class Broken(CountingBuilder):
        def incremental(self, repository_id: str, unit: BuildUnit) -> BuildOutcome:
            super().incremental(repository_id, unit)
            if repository_id == "r1":
                raise RuntimeError("boom")
            return BuildOutcome(repository_id, BuildStatus.FAILED, error="x")

    builder = Broken()
    _, maintenance = instance(engine, builder)

    await maintenance.build_nightly(SLOT)

    assert builder.built == ["r1", "r2"]


async def test_requested_builds_only_cover_repositories_a_poll_asked_for(engine: Engine) -> None:
    builder = CountingBuilder()
    uow, maintenance = instance(engine, builder)
    with uow.begin() as work:
        work.journal.record_head("r2", "abc", SLOT, request_full_build=True)

    await maintenance.build_requested()

    assert builder.built == ["r2"]
