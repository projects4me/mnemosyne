"""The Gaia source sync against real Postgres and a fake Gaia: the copy, the journal, the cursor and the purge."""

from collections.abc import Iterator
from contextlib import AbstractContextManager
from typing import Any, cast

import pytest
from alembic import command
from sqlalchemy import Engine, select

from app.adapters.database import create_db_engine
from app.adapters.gaia_gateway import ChangeCursor, ChangedRecord, GaiaAiProject
from app.domain.sources import SourceChange
from app.repositories.source_store import SourceStore, gaia_cursors, gaia_sources, source_journal
from app.repositories.unit_of_work import SqlUnitOfWork
from app.security.redaction import SecretRedactor
from app.services.maintenance import Maintenance
from app.services.source_sync import SourceSync, SourceWriter
from tests.conftest import alembic_config
from tests.credential_helpers import box_with, new_key


class FakeGaia:
    """Lists the records at or after the cursor's dateModified in (dateModified, id) order, as the gateway does."""

    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ChangedRecord] = {}
        self.ai: list[GaiaAiProject] = []
        self.reads: list[tuple[str, ChangeCursor | None]] = []

    def enable(self, project_id: str, enabled: bool = True) -> None:
        self.ai = [row for row in self.ai if row.project_id != project_id]
        self.ai.append(GaiaAiProject(f"ai-{project_id}", project_id, enabled, False, "2026-12-01 00:00:00"))

    def put(
        self,
        resource: str,
        record_id: str,
        modified: str,
        *,
        project: str | None = "p1",
        parent: str | None = None,
        deleted: bool = False,
        **fields: str,
    ) -> None:
        self.records[(resource, record_id)] = ChangedRecord(
            resource, record_id, project, parent, modified, deleted, dict(fields)
        )

    async def list_changed(
        self, resource: str, since: ChangeCursor | None = None, overlap_seconds: int = 0
    ) -> list[ChangedRecord]:
        self.reads.append((resource, since))
        rows = [r for (kind, _), r in self.records.items() if kind == resource]
        if since is not None:
            rows = [r for r in rows if r.date_modified >= since.date_modified]
        return sorted(rows, key=lambda r: (r.date_modified, r.id))

    async def list_ai_projects(self) -> list[GaiaAiProject]:
        return list(self.ai)


class Boom(Exception):
    pass


class FlakyUow:
    """A unit of work whose transactions fail from the n-th `begin` on, to stop a sync between batches."""

    def __init__(self, inner: SqlUnitOfWork) -> None:
        self._inner = inner
        self.fail_from: int | None = None
        self.begins = 0

    def begin(self) -> AbstractContextManager[Any]:
        self.begins += 1
        if self.fail_from is not None and self.begins >= self.fail_from:
            raise Boom
        return self._inner.begin()

    def writer(self) -> AbstractContextManager[SourceWriter]:
        return _Sources(self)


class _Sources:
    def __init__(self, uow: FlakyUow) -> None:
        self._uow = uow
        self._cm: AbstractContextManager[Any] | None = None

    def __enter__(self) -> SourceWriter:
        self._cm = self._uow.begin()
        return cast(SourceWriter, self._cm.__enter__().sources)

    def __exit__(self, *exc: object) -> bool | None:
        assert self._cm is not None
        return self._cm.__exit__(*exc)


@pytest.fixture
def engine(scratch_database_url: str) -> Iterator[Engine]:
    command.upgrade(alembic_config(scratch_database_url), "head")
    engine = create_db_engine(scratch_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def gaia() -> FakeGaia:
    fake = FakeGaia()
    fake.enable("p1")
    return fake


@pytest.fixture
def uow(engine: Engine) -> FlakyUow:
    return FlakyUow(SqlUnitOfWork(engine, box_with("k1", k1=new_key()), SecretRedactor()))


def sync_for(gaia: FakeGaia, batch_size: int = 200) -> SourceSync:
    return SourceSync(cast(Any, gaia), overlap_seconds=2, batch_size=batch_size)


def journal(engine: Engine) -> list[tuple[str, str, str]]:
    with engine.connect() as connection:
        rows = connection.execute(select(source_journal).order_by(source_journal.c.id))
        return [(r.type, r.gaia_id, r.change) for r in rows]


def sources(engine: Engine) -> dict[tuple[str, str], Any]:
    with engine.connect() as connection:
        return {(r.type, r.gaia_id): r for r in connection.execute(select(gaia_sources))}


async def test_create_update_and_delete_are_stored_and_journaled(engine: Engine, gaia: FakeGaia, uow: FlakyUow) -> None:
    sync = sync_for(gaia)
    gaia.put("issue", "i1", "2026-12-02 10:00:00", subject="Title", description="<p>one</p>")
    gaia.put("comment", "c1", "2026-12-02 10:01:00", project=None, parent="i1", comment="hello")
    report = await sync.run(uow.writer)
    assert (report.created, report.updated, report.deleted) == (2, 0, 0)

    gaia.put("issue", "i1", "2026-12-03 10:00:00", subject="Title", description="<p>two</p>")
    gaia.put("comment", "c1", "2026-12-03 10:01:00", project=None, parent="i1", comment="hello", deleted=True)
    report = await sync.run(uow.writer)

    assert (report.created, report.updated, report.deleted) == (0, 1, 1)
    assert journal(engine) == [
        ("issue", "i1", "created"),
        ("comment", "c1", "created"),
        ("issue", "i1", "updated"),
        ("comment", "c1", "deleted"),
    ]
    stored = sources(engine)
    assert stored[("issue", "i1")].fields == {"subject": "Title", "description": "<p>two</p>"}
    assert stored[("issue", "i1")].title == "Title"
    assert stored[("comment", "c1")].deleted is True
    assert stored[("comment", "c1")].project_id == "p1"


async def test_an_update_without_a_content_change_journals_nothing(
    engine: Engine, gaia: FakeGaia, uow: FlakyUow
) -> None:
    sync = sync_for(gaia)
    gaia.put("issue", "i1", "2026-12-02 10:00:00", subject="T", description="d")
    await sync.run(uow.writer)
    gaia.put("issue", "i1", "2026-12-04 10:00:00", subject="T", description="d")
    report = await sync.run(uow.writer)

    assert (report.created, report.updated, report.deleted) == (0, 0, 0)
    assert journal(engine) == [("issue", "i1", "created")]
    assert sources(engine)[("issue", "i1")].date_modified == "2026-12-04 10:00:00"


async def test_a_deleted_record_that_was_never_stored_is_ignored_and_a_restored_one_is_created(
    engine: Engine, gaia: FakeGaia, uow: FlakyUow
) -> None:
    sync = sync_for(gaia)
    gaia.put("doc", "d1", "2026-12-02 10:00:00", title="Doc", deleted=True)
    await sync.run(uow.writer)
    assert journal(engine) == []

    gaia.put("doc", "d1", "2026-12-03 10:00:00", title="Doc")
    await sync.run(uow.writer)
    gaia.put("doc", "d1", "2026-12-04 10:00:00", title="Doc", deleted=True)
    await sync.run(uow.writer)
    gaia.put("doc", "d1", "2026-12-05 10:00:00", title="Doc")
    await sync.run(uow.writer)

    assert [change for _, _, change in journal(engine)] == ["created", "deleted", "created"]


async def test_rows_tied_on_date_modified_across_batches_all_arrive(
    engine: Engine, gaia: FakeGaia, uow: FlakyUow
) -> None:
    sync = sync_for(gaia, batch_size=2)
    for number in range(5):
        gaia.put("issue", f"i{number}", "2026-12-02 10:00:00", subject=f"S{number}", description="d")
    await sync.run(uow.writer)
    # A row saved later in the same second as the cursor is still read.
    gaia.put("issue", "i9", "2026-12-02 10:00:00", subject="late", description="d")
    await sync.run(uow.writer)

    assert {key for key in sources(engine) if key[0] == "issue"} == {("issue", f"i{n}") for n in (0, 1, 2, 3, 4, 9)}
    assert len(journal(engine)) == 6
    with engine.connect() as connection:
        cursor = connection.execute(select(gaia_cursors).where(gaia_cursors.c.type == "issue")).one()
    assert (cursor.date_modified, cursor.gaia_id) == ("2026-12-02 10:00:00", "i9")


async def test_switching_ai_off_purges_the_project_and_journals_the_deletions(
    engine: Engine, gaia: FakeGaia, uow: FlakyUow
) -> None:
    sync = sync_for(gaia)
    gaia.put("issue", "i1", "2026-12-02 10:00:00", subject="T", description="d")
    gaia.put("issue", "i2", "2026-12-02 10:00:00", project="p2", subject="Other", description="d")
    gaia.enable("p2")
    await sync.run(uow.writer)

    gaia.enable("p1", False)
    report = await sync.run(uow.writer)

    assert report.purged_projects == 1
    assert set(sources(engine)) == {("issue", "i2")}
    assert ("issue", "i1", "deleted") in journal(engine)
    assert ("issue", "i2", "deleted") not in journal(engine)


async def test_a_project_switched_on_later_is_read_from_the_start(
    engine: Engine, gaia: FakeGaia, uow: FlakyUow
) -> None:
    sync = sync_for(gaia)
    gaia.put("issue", "old", "2026-12-01 10:00:00", project="p2", subject="Old", description="d")
    gaia.put("issue", "new", "2026-12-03 10:00:00", subject="New", description="d")
    await sync.run(uow.writer)
    assert set(sources(engine)) == {("issue", "new")}

    gaia.enable("p2")
    await sync.run(uow.writer)

    assert set(sources(engine)) == {("issue", "new"), ("issue", "old")}
    assert journal(engine).count(("issue", "new", "created")) == 1


async def test_a_comment_on_an_issue_of_a_disabled_project_is_not_stored(
    engine: Engine, gaia: FakeGaia, uow: FlakyUow
) -> None:
    gaia.put("issue", "i1", "2026-12-02 10:00:00", project="p9", subject="T", description="d")
    gaia.put("comment", "c1", "2026-12-02 10:01:00", project=None, parent="i1", comment="x")
    await sync_for(gaia).run(uow.writer)

    assert sources(engine) == {}


async def test_a_crash_between_batches_resumes_without_loss_or_duplicates(
    engine: Engine, gaia: FakeGaia, uow: FlakyUow
) -> None:
    sync = sync_for(gaia, batch_size=2)
    for number in range(6):
        gaia.put("issue", f"i{number}", f"2026-12-02 10:00:0{number}", subject=f"S{number}", description="d")

    # begins: align (1), cursor (2), batch 1 (3), batch 2 (4); the third batch is the one that fails.
    uow.fail_from = 5
    with pytest.raises(Boom):
        await sync.run(uow.writer)
    assert len(sources(engine)) == 4

    uow.fail_from = None
    await sync.run(uow.writer)

    assert len(sources(engine)) == 6
    assert sorted(g for _, g, _ in journal(engine)) == [f"i{n}" for n in range(6)]


async def test_the_maintenance_poll_runs_the_source_sync(engine: Engine, gaia: FakeGaia, uow: FlakyUow) -> None:
    gaia.put("issue", "i1", "2026-12-02 10:00:00", subject="T", description="d")
    inner = SqlUnitOfWork(engine, box_with("k1", k1=new_key()), SecretRedactor())
    poller = cast(Any, type("P", (), {"run": lambda self, *a: None})())
    maintenance = Maintenance(inner, cast(Any, None), poller, cast(Any, None), sync_for(gaia))

    await maintenance.poll()

    assert ("issue", "i1") in sources(engine)


async def test_a_failing_repository_poll_still_runs_the_source_sync_and_is_raised(
    engine: Engine, gaia: FakeGaia
) -> None:
    gaia.put("issue", "i1", "2026-12-02 10:00:00", subject="T", description="d")
    inner = SqlUnitOfWork(engine, box_with("k1", k1=new_key()), SecretRedactor())

    def fail(self: object, *args: object) -> None:
        raise Boom

    poller = cast(Any, type("P", (), {"run": fail})())
    maintenance = Maintenance(inner, cast(Any, None), poller, cast(Any, None), sync_for(gaia))

    with pytest.raises(Boom):
        await maintenance.poll()

    assert ("issue", "i1") in sources(engine)


async def test_the_delete_of_a_comment_whose_issue_is_deleted_is_journaled(
    engine: Engine, gaia: FakeGaia, uow: FlakyUow
) -> None:
    sync = sync_for(gaia)
    gaia.put("issue", "i1", "2026-12-02 10:00:00", subject="T", description="d")
    gaia.put("comment", "c1", "2026-12-02 10:01:00", project=None, parent="i1", comment="x")
    await sync.run(uow.writer)

    gaia.put("issue", "i1", "2026-12-03 10:00:00", deleted=True)
    gaia.put("comment", "c1", "2026-12-03 10:01:00", project=None, parent="i1", deleted=True)
    await sync.run(uow.writer)

    assert ("comment", "c1", "deleted") in journal(engine)


async def test_a_doccontent_takes_its_project_from_its_doc(engine: Engine, gaia: FakeGaia, uow: FlakyUow) -> None:
    gaia.put("doc", "d1", "2026-12-02 10:00:00", title="Doc")
    gaia.put("doccontent", "dc1", "2026-12-02 10:01:00", project=None, parent="d1", plainText="text")
    await sync_for(gaia).run(uow.writer)

    assert set(sources(engine)) == {("doc", "d1"), ("doccontent", "dc1")}


async def test_a_source_moved_to_a_disabled_project_is_dropped(engine: Engine, gaia: FakeGaia, uow: FlakyUow) -> None:
    sync = sync_for(gaia)
    gaia.put("issue", "i1", "2026-12-02 10:00:00", subject="T", description="d")
    await sync.run(uow.writer)

    gaia.put("issue", "i1", "2026-12-03 10:00:00", project="p9", subject="T", description="d")
    await sync.run(uow.writer)

    assert ("issue", "i1", "deleted") in journal(engine)


def test_the_store_reads_back_a_cursor(engine: Engine) -> None:
    with engine.begin() as connection:
        store = SourceStore(connection)
        assert store.cursor("issue") is None
        store.set_cursor("issue", ChangeCursor("2026-12-02 10:00:00", "i1"))
        assert store.cursor("issue") == ChangeCursor("2026-12-02 10:00:00", "i1")
        assert SourceChange.CREATED.value == "created"
