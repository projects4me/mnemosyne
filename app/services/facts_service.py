"""Use case: what is true about a subject, with its sources and how fresh they are (docs/contract.md, GET /facts).

Only repositories the caller sees are read (D-003). A repository parameter the caller does not see is treated as
one that does not exist, so the answer is the same `not_found` either way. Staleness follows D-007.
"""

from collections.abc import Callable, Collection
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol

from app.domain.conventions import Convention
from app.domain.facts import Fact, Kind
from app.repositories.fact_store import Build
from app.services.access import Caller, RegistryReader, visible_repository_ids


class FactsView(Protocol):
    """Everything the use case reads, from one consistent view of the index (the SQL one is a transaction)."""

    @property
    def registry(self) -> RegistryReader: ...

    def facts_about(self, subject: str, repository_ids: Collection[str]) -> list[Fact]: ...

    def conventions_of(self, repository_ids: Collection[str]) -> list[Convention]: ...

    def latest_successful_builds(self, repository_ids: Collection[str]) -> dict[str, Build]: ...

    def repositories_with_failed_last_build(self, repository_ids: Collection[str]) -> frozenset[str]: ...

    def repositories_with_pending(self, repository_ids: Collection[str]) -> frozenset[str]: ...


FactsViewOpener = Callable[[], AbstractContextManager[FactsView]]


class InvalidSubject(ValueError):
    """The subject is empty or has a kind prefix without a name."""


class FactsStatus(StrEnum):
    OK = "ok"
    NOT_FOUND = "not_found"


class StaleReason(StrEnum):
    SOURCE_CHANGED = "source_changed"
    INDEX_OLD = "index_old"
    BUILD_FAILED = "build_failed"


@dataclass(frozen=True)
class IndexInfo:
    """When and at which commit one repository was indexed, and whether that may be out of date."""

    repository: str
    indexed_at: datetime
    indexed_commit: str
    reasons: tuple[StaleReason, ...]

    @property
    def stale(self) -> bool:
        return bool(self.reasons)


@dataclass(frozen=True)
class FactsAnswer:
    subject: str
    status: FactsStatus
    facts: tuple[Fact, ...]
    conventions: tuple[Convention, ...]
    index: tuple[IndexInfo, ...]

    @property
    def stale(self) -> bool:
        return any(entry.stale for entry in self.index)


def normalise_subject(subject: str) -> str:
    """`Contact` is read as `model:Contact`; a subject with a known kind prefix must have a name."""
    text = subject.strip()
    if not text:
        raise InvalidSubject("A subject is required.")
    prefix, separator, name = text.partition(":")
    if separator and prefix in {kind.value for kind in Kind}:
        if not name.strip():
            raise InvalidSubject(f"The subject needs a name after '{prefix}:'.")
        return text
    return f"{Kind.MODEL.value}:{text}"


class FactsService:
    """Answers GET /facts; the clock is injected so staleness is testable."""

    def __init__(
        self,
        open_view: FactsViewOpener,
        stale_after: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._open_view = open_view
        self._stale_after = stale_after
        self._clock = clock

    def facts_about(self, caller: Caller, subject: str, repository: str | None = None) -> FactsAnswer:
        normalised = normalise_subject(subject)
        now = self._clock()
        with self._open_view() as view:
            visible = visible_repository_ids(caller, view.registry)
            wanted = visible if repository is None else visible & {repository}
            builds = view.latest_successful_builds(wanted)
            indexed = sorted(builds)
            if not indexed:
                return FactsAnswer(normalised, FactsStatus.NOT_FOUND, (), (), ())
            found = view.facts_about(normalised, indexed)
            is_model = normalised.startswith(f"{Kind.MODEL.value}:")
            applicable = view.conventions_of(indexed) if is_model else []
            failed = view.repositories_with_failed_last_build(indexed)
            pending = view.repositories_with_pending(indexed)
        index = tuple(
            self._index_info(builds[repository_id], repository_id in pending, repository_id in failed, now)
            for repository_id in indexed
        )
        status = FactsStatus.OK if found else FactsStatus.NOT_FOUND
        return FactsAnswer(normalised, status, tuple(found), tuple(applicable), index)

    def _index_info(self, build: Build, source_changed: bool, build_failed: bool, now: datetime) -> IndexInfo:
        indexed_at = build.finished_at or build.started_at
        reasons: list[StaleReason] = []
        if source_changed:
            reasons.append(StaleReason.SOURCE_CHANGED)
        if now - indexed_at > self._stale_after:
            reasons.append(StaleReason.INDEX_OLD)
        if build_failed:
            reasons.append(StaleReason.BUILD_FAILED)
        return IndexInfo(build.repository_id, indexed_at, build.to_commit, tuple(reasons))
