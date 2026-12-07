"""When each repository was indexed and whether that may be out of date (D-007); shared by facts and validate."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol

from app.repositories.fact_store import Build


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
class GaiaIndexInfo:
    """When the Gaia sources were last built into claims and chunks and whether that may be out of date."""

    indexed_at: datetime
    reasons: tuple[StaleReason, ...]

    @property
    def stale(self) -> bool:
        return bool(self.reasons)


class GaiaIndexSource(Protocol):
    """The Gaia build reads the freshness of the Gaia sources needs."""

    def gaia_built_at(self) -> datetime | None: ...

    def gaia_last_build_failed(self) -> bool: ...

    def gaia_sources_pending(self) -> bool: ...


def describe_gaia_index(source: GaiaIndexSource, stale_after: timedelta, now: datetime) -> GaiaIndexInfo | None:
    """None when no Gaia build has succeeded yet."""
    built_at = source.gaia_built_at()
    if built_at is None:
        return None
    reasons: list[StaleReason] = []
    if source.gaia_sources_pending():
        reasons.append(StaleReason.SOURCE_CHANGED)
    if now - built_at > stale_after:
        reasons.append(StaleReason.INDEX_OLD)
    if source.gaia_last_build_failed():
        reasons.append(StaleReason.BUILD_FAILED)
    return GaiaIndexInfo(built_at, tuple(reasons))


class IndexSource(Protocol):
    """The index reads staleness needs."""

    def latest_successful_builds(self, repository_ids: Collection[str]) -> dict[str, Build]: ...

    def repositories_with_failed_last_build(self, repository_ids: Collection[str]) -> frozenset[str]: ...

    def repositories_with_pending(self, repository_ids: Collection[str]) -> frozenset[str]: ...


def describe_index(
    source: IndexSource, builds: Mapping[str, Build], stale_after: timedelta, now: datetime
) -> tuple[IndexInfo, ...]:
    """One entry per repository in `builds`, ordered by repository id; exactly `stale_after` old is still fresh."""
    indexed = sorted(builds)
    failed = source.repositories_with_failed_last_build(indexed)
    pending = source.repositories_with_pending(indexed)
    return tuple(
        _index_info(builds[repository_id], repository_id in pending, repository_id in failed, stale_after, now)
        for repository_id in indexed
    )


def _index_info(
    build: Build, source_changed: bool, build_failed: bool, stale_after: timedelta, now: datetime
) -> IndexInfo:
    indexed_at = build.finished_at or build.started_at
    reasons: list[StaleReason] = []
    if source_changed:
        reasons.append(StaleReason.SOURCE_CHANGED)
    if now - indexed_at > stale_after:
        reasons.append(StaleReason.INDEX_OLD)
    if build_failed:
        reasons.append(StaleReason.BUILD_FAILED)
    return IndexInfo(build.repository_id, indexed_at, build.to_commit, tuple(reasons))
