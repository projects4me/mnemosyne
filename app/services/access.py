"""Use case: who is calling and which repositories they may get facts from (decision D-003). Fails closed.

- CallerResolver turns a bearer token into a Caller through Gaia introspection, cached per token hash for a short
  TTL (never more than MAX_CACHE_SECONDS). An inactive or empty token raises InvalidToken; a Gaia failure raises
  AccessUnavailable, never a guess.
- visible_repository_ids(caller, registry) applies the visibility rule to the mirrored registry.
"""

import hashlib
import logging
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from app.adapters.gaia_errors import GaiaError
from app.adapters.gaia_gateway import GaiaGateway, GaiaRepository

logger = logging.getLogger(__name__)

MAX_CACHE_SECONDS = 30.0


@dataclass(frozen=True)
class Caller:
    """An active caller as Gaia introspection describes it."""

    sub: str | None
    actor_type: str | None
    project_ids: frozenset[str]
    # Gaia resource (as introspection names it, e.g. "Issue") -> the field names the caller may read (D-011).
    readable: Mapping[str, frozenset[str]] = field(default_factory=dict)


class InvalidToken(Exception):
    """No bearer token, or Gaia reports it inactive (missing, expired, revoked)."""


class AccessUnavailable(Exception):
    """Gaia could not answer, so access cannot be checked; the request must fail, not go unfiltered."""


@dataclass(frozen=True)
class _Cached:
    caller: Caller
    expires_at: float


class CallerResolver:
    """Introspects bearer tokens with Gaia; only active answers are cached, keyed by the token's SHA-256."""

    def __init__(
        self,
        gateway: GaiaGateway,
        ttl_seconds: float = MAX_CACHE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not 0 <= ttl_seconds <= MAX_CACHE_SECONDS:
            raise ValueError(f"The caller cache TTL must be between 0 and {MAX_CACHE_SECONDS:g} seconds")
        self._gateway = gateway
        self._ttl = ttl_seconds
        self._clock = clock
        self._cache: dict[str, _Cached] = {}

    async def resolve(self, token: str) -> Caller:
        if not token.strip():
            raise InvalidToken("No bearer token")
        key = hashlib.sha256(token.encode()).hexdigest()
        now = self._clock()
        cached = self._cache.get(key)
        if cached is not None and now < cached.expires_at:
            return cached.caller
        try:
            introspection = await self._gateway.introspect(token)
        except GaiaError as error:
            logger.warning("Could not introspect a caller token: %s (status %s)", type(error).__name__, error.status)
            raise AccessUnavailable("Access could not be checked; try again later.") from None
        if not introspection.active:
            self._cache.pop(key, None)
            raise InvalidToken("The token is not active")
        caller = Caller(
            introspection.sub,
            introspection.actor_type,
            frozenset(introspection.project_ids),
            {resource: frozenset(names) for resource, names in introspection.readable.items()},
        )
        self._forget_expired(now)
        if self._ttl > 0:
            self._cache[key] = _Cached(caller, now + self._ttl)
        return caller

    def _forget_expired(self, now: float) -> None:
        for key in [key for key, entry in self._cache.items() if entry.expires_at <= now]:
            del self._cache[key]


class RegistryReader(Protocol):
    """The mirrored registry, as the visibility rule reads it; RegistryStore is the Postgres implementation."""

    def list_repositories(self) -> list[GaiaRepository]: ...

    def workspaces_of(self, project_ids: Iterable[str]) -> frozenset[str]: ...


def visible_repository_ids(caller: Caller, registry: RegistryReader) -> frozenset[str]:
    """The repositories the caller sees: its projects' repositories, plus the workspace-wide repositories (no
    project) of every workspace one of its projects belongs to. A caller without projects sees none."""
    if not caller.project_ids:
        return frozenset()
    workspaces = registry.workspaces_of(caller.project_ids)
    return frozenset(
        repository.id
        for repository in registry.list_repositories()
        if (repository.project_id is not None and repository.project_id in caller.project_ids)
        or (
            repository.project_id is None
            and repository.workspace_id is not None
            and repository.workspace_id in workspaces
        )
    )
