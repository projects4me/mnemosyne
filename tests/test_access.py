"""CallerResolver and visible_repository_ids: who calls, what they see, and failing closed (D-003)."""

import logging
from collections.abc import Iterable

import pytest

from app.adapters.gaia_errors import GaiaAuthError, GaiaConfigError, GaiaError, GaiaRequestRejected, GaiaUnavailable
from app.adapters.gaia_gateway import GaiaRepository
from app.config import Settings
from app.factories.access import build_caller_resolver
from app.services.access import (
    AccessUnavailable,
    Caller,
    CallerResolver,
    InvalidToken,
    visible_repository_ids,
)
from tests.access_fakes import PROJECTS, REPOSITORIES, Clock, FakeGateway, member

TOKEN = "caller-token-0123456789"


class FakeRegistry:
    def __init__(self, repositories: list[GaiaRepository] = REPOSITORIES) -> None:
        self.repositories = repositories
        self.workspaces = {project.id: project.workspace_id for project in PROJECTS}

    def list_repositories(self) -> list[GaiaRepository]:
        return list(self.repositories)

    def workspaces_of(self, project_ids: Iterable[str]) -> frozenset[str]:
        return frozenset(w for p in project_ids if (w := self.workspaces.get(p)) is not None)


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def resolver(gateway: FakeGateway, clock: Clock) -> CallerResolver:
    return CallerResolver(gateway, ttl_seconds=30, clock=clock)


def caller(*project_ids: str) -> Caller:
    return Caller("u1", "user", frozenset(project_ids))


# --- resolving the caller ---


async def test_an_active_token_resolves_to_its_caller(gateway: FakeGateway, resolver: CallerResolver) -> None:
    gateway.tokens[TOKEN] = member("p1", "p2", sub="u7")

    result = await resolver.resolve(TOKEN)

    assert result == Caller("u7", "user", frozenset({"p1", "p2"}))


async def test_an_inactive_token_is_invalid(gateway: FakeGateway, resolver: CallerResolver) -> None:
    with pytest.raises(InvalidToken):
        await resolver.resolve(TOKEN)


@pytest.mark.parametrize("token", ["", "   "])
async def test_an_empty_token_is_invalid_without_asking_gaia(
    gateway: FakeGateway, resolver: CallerResolver, token: str
) -> None:
    with pytest.raises(InvalidToken):
        await resolver.resolve(token)

    assert gateway.introspections == []


@pytest.mark.parametrize(
    "error",
    [
        GaiaUnavailable("down"),
        GaiaAuthError("refused", 401),
        GaiaConfigError("not configured"),
        GaiaRequestRejected("bad request", 400),
    ],
)
async def test_any_gaia_failure_is_unavailable_never_an_answer(
    gateway: FakeGateway, resolver: CallerResolver, error: GaiaError, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    gateway.fail_with(error)

    with pytest.raises(AccessUnavailable) as raised:
        await resolver.resolve(TOKEN)

    assert TOKEN not in str(raised.value)
    assert TOKEN not in caplog.text


async def test_an_active_caller_is_cached_until_the_ttl_ends(
    gateway: FakeGateway, resolver: CallerResolver, clock: Clock
) -> None:
    gateway.tokens[TOKEN] = member("p1")
    await resolver.resolve(TOKEN)

    clock.now += 29.9
    gateway.tokens[TOKEN] = member("p2")
    assert (await resolver.resolve(TOKEN)).project_ids == {"p1"}
    assert len(gateway.introspections) == 1

    clock.now += 0.1
    assert (await resolver.resolve(TOKEN)).project_ids == {"p2"}
    assert len(gateway.introspections) == 2


async def test_a_revoked_token_is_refused_once_the_cache_expires(
    gateway: FakeGateway, resolver: CallerResolver, clock: Clock
) -> None:
    gateway.tokens[TOKEN] = member("p1")
    await resolver.resolve(TOKEN)

    del gateway.tokens[TOKEN]
    clock.now += 30

    with pytest.raises(InvalidToken):
        await resolver.resolve(TOKEN)


async def test_gaia_down_after_the_cache_expires_is_unavailable(
    gateway: FakeGateway, resolver: CallerResolver, clock: Clock
) -> None:
    gateway.tokens[TOKEN] = member("p1")
    await resolver.resolve(TOKEN)

    gateway.fail_with()
    clock.now += 30

    with pytest.raises(AccessUnavailable):
        await resolver.resolve(TOKEN)


async def test_inactive_answers_are_not_cached(gateway: FakeGateway, resolver: CallerResolver) -> None:
    with pytest.raises(InvalidToken):
        await resolver.resolve(TOKEN)
    gateway.tokens[TOKEN] = member("p1")

    assert (await resolver.resolve(TOKEN)).project_ids == {"p1"}


async def test_the_cache_is_per_token(gateway: FakeGateway, resolver: CallerResolver) -> None:
    gateway.tokens[TOKEN] = member("p1")
    gateway.tokens["other-token"] = member("p3")

    assert (await resolver.resolve(TOKEN)).project_ids == {"p1"}
    assert (await resolver.resolve("other-token")).project_ids == {"p3"}


async def test_expired_entries_are_dropped_and_the_cache_never_holds_a_token(
    gateway: FakeGateway, resolver: CallerResolver, clock: Clock
) -> None:
    gateway.tokens[TOKEN] = member("p1")
    gateway.tokens["other-token"] = member("p3")
    await resolver.resolve(TOKEN)
    clock.now += 31

    await resolver.resolve("other-token")

    cache = resolver._cache
    assert len(cache) == 1
    assert TOKEN not in repr(cache) and "other-token" not in repr(cache)


async def test_a_zero_ttl_asks_gaia_every_time(gateway: FakeGateway, clock: Clock) -> None:
    resolver = CallerResolver(gateway, ttl_seconds=0, clock=clock)
    gateway.tokens[TOKEN] = member("p1")

    await resolver.resolve(TOKEN)
    await resolver.resolve(TOKEN)

    assert len(gateway.introspections) == 2


@pytest.mark.parametrize("ttl", [-1, 30.5, 600])
def test_a_ttl_outside_0_to_30_seconds_is_refused(gateway: FakeGateway, ttl: float) -> None:
    with pytest.raises(ValueError, match="between 0 and 30"):
        CallerResolver(gateway, ttl_seconds=ttl)


def test_the_factory_uses_the_ttl_setting(gateway: FakeGateway) -> None:
    resolver = build_caller_resolver(Settings(_env_file=None, access_cache_seconds=5), gateway)

    assert resolver._ttl == 5


# --- which repositories a caller sees ---


def test_a_member_sees_their_projects_repositories_and_their_workspaces_shared_ones() -> None:
    assert visible_repository_ids(caller("p1"), FakeRegistry()) == {"r-p1", "r-w1"}


def test_a_member_of_another_project_of_the_same_workspace_sees_only_the_workspace_wide_repository() -> None:
    visible = visible_repository_ids(caller("p2"), FakeRegistry())

    assert "r-p1" not in visible
    assert "r-w1" in visible


def test_a_member_of_no_project_sees_nothing() -> None:
    assert visible_repository_ids(caller(), FakeRegistry()) == frozenset()


def test_a_delegated_agent_token_limited_to_one_project_sees_only_that_projects_reach() -> None:
    agent = Caller("agent-1", "agent", frozenset({"p3"}))

    assert visible_repository_ids(agent, FakeRegistry()) == {"r-p3", "r-w2"}


def test_unknown_projects_grant_nothing() -> None:
    assert visible_repository_ids(caller("p-gone"), FakeRegistry()) == frozenset()


def test_a_deleted_repository_is_not_visible() -> None:
    registry = FakeRegistry([r for r in REPOSITORIES if r.id != "r-p1"])

    assert visible_repository_ids(caller("p1"), registry) == {"r-w1"}


def test_a_repository_without_project_or_workspace_is_visible_to_nobody() -> None:
    registry = FakeRegistry([GaiaRepository("r-orphan", None, None, None, None)])

    assert visible_repository_ids(caller("p1", "p2", "p3"), registry) == frozenset()
