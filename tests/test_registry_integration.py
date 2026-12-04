"""The repository registry against Postgres: sync from Gaia (new, changed, deleted) and visibility over the mirror."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from sqlalchemy import Connection, text

from app.adapters.gaia_errors import GaiaUnavailable
from app.adapters.gaia_gateway import GaiaProject, GaiaRepository
from app.repositories.registry_store import RegistryStore
from app.services.access import Caller, visible_repository_ids
from app.services.registry_sync import RegistrySync, SyncReport, utc_now
from tests.access_fakes import PROJECTS, REPOSITORIES, FakeGateway

FIRST = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
SECOND = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class Times:
    def __init__(self, *moments: datetime) -> None:
        self._moments = list(moments)

    def __call__(self) -> datetime:
        return self._moments.pop(0)


@pytest.fixture
def gateway() -> FakeGateway:
    gateway = FakeGateway()
    gateway.repositories = list(REPOSITORIES)
    gateway.projects = list(PROJECTS)
    return gateway


@pytest.fixture
def store(db_connection: Connection) -> RegistryStore:
    return RegistryStore(db_connection)


def caller(*project_ids: str, actor_type: str = "user") -> Caller:
    return Caller("u1", actor_type, frozenset(project_ids))


async def test_the_first_sync_adds_every_repository(gateway: FakeGateway, store: RegistryStore) -> None:
    report = await RegistrySync(gateway, Times(FIRST)).run(store)

    assert report == SyncReport(added=("r-p1", "r-p2", "r-p3", "r-w1", "r-w2"))
    assert store.list_repositories() == sorted(REPOSITORIES, key=lambda r: r.id)


async def test_a_later_sync_reports_new_changed_and_deleted_repositories(
    gateway: FakeGateway, store: RegistryStore, db_connection: Connection
) -> None:
    await RegistrySync(gateway, Times(FIRST)).run(store)
    p1, _p2, *others = REPOSITORIES
    gateway.repositories = [
        replace(p1, base_branch="release"),
        *others,
        GaiaRepository("r-new", "w1", "p2", None, None),
    ]

    report = await RegistrySync(gateway, Times(SECOND)).run(store)

    assert report == SyncReport(added=("r-new",), changed=("r-p1",), removed=("r-p2",))
    assert {r.id for r in store.list_repositories()} == {"r-p1", "r-new", "r-p3", "r-w1", "r-w2"}
    assert [r.base_branch for r in store.list_repositories() if r.id == "r-p1"] == ["release"]
    synced = db_connection.execute(text("SELECT DISTINCT synced_at FROM repositories")).scalars().all()
    assert synced == [SECOND]


async def test_an_unchanged_sync_reports_nothing(gateway: FakeGateway, store: RegistryStore) -> None:
    await RegistrySync(gateway, Times(FIRST)).run(store)

    assert await RegistrySync(gateway, Times(SECOND)).run(store) == SyncReport()


async def test_gaia_down_leaves_the_mirror_unchanged(gateway: FakeGateway, store: RegistryStore) -> None:
    await RegistrySync(gateway, Times(FIRST)).run(store)
    gateway.fail_with()

    with pytest.raises(GaiaUnavailable):
        await RegistrySync(gateway, Times(SECOND)).run(store)

    assert len(store.list_repositories()) == len(REPOSITORIES)


async def test_projects_are_mirrored_and_removed(gateway: FakeGateway, store: RegistryStore) -> None:
    await RegistrySync(gateway).run(store)
    assert store.workspaces_of(["p1", "p3", "p-unknown"]) == {"w1", "w2"}

    gateway.projects = [GaiaProject("p1", "w1"), GaiaProject("p4", None)]
    await RegistrySync(gateway).run(store)

    assert store.workspaces_of(["p1", "p3", "p4"]) == {"w1"}
    assert store.workspaces_of([]) == frozenset()


def test_utc_now_is_timezone_aware() -> None:
    assert utc_now().tzinfo is UTC


@pytest.mark.parametrize(
    ("who", "expected"),
    [
        (caller("p1"), {"r-p1", "r-w1"}),
        # Another project of the same workspace: p1's repository hidden, the workspace-wide one visible.
        (caller("p2"), {"r-p2", "r-w1"}),
        (caller(), set()),
        # An agent with a token delegated to one project.
        (caller("p3", actor_type="agent"), {"r-p3", "r-w2"}),
    ],
)
async def test_visibility_over_the_mirror(
    gateway: FakeGateway, store: RegistryStore, who: Caller, expected: set[str]
) -> None:
    await RegistrySync(gateway).run(store)

    assert visible_repository_ids(who, store) == expected


async def test_a_repository_deleted_in_gaia_is_no_longer_visible(gateway: FakeGateway, store: RegistryStore) -> None:
    await RegistrySync(gateway).run(store)
    gateway.repositories = [r for r in REPOSITORIES if r.id != "r-p1"]

    await RegistrySync(gateway).run(store)

    assert visible_repository_ids(caller("p1"), store) == {"r-w1"}
