"""Use case: the conflicts about a subject, with both sides' evidence and how fresh they are (docs/contract.md,
GET /conflicts; decisions D-011, D-013).

The detector only ever sees what the caller sees: the facts of the repositories the caller sees (D-003) and the
claims of the Gaia fields and projects the caller may read, plus the decision records of those repositories (D-011).
A conflict with a hidden side therefore never forms, so it is neither returned nor counted. Staleness follows D-007;
the Gaia index is as old as the last successful claim build.
"""

from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol

from app.conflicts.detector import ConflictDetector
from app.conflicts.names import field_of, same_name
from app.domain.claims import Claim
from app.domain.conflicts import Conflict
from app.domain.facts import Fact, Kind
from app.repositories.claim_store import StoredClaim
from app.services.access import Caller, RegistryReader, visible_repository_ids
from app.services.facts_service import InvalidSubject, normalise_subject
from app.services.index_freshness import IndexInfo, IndexSource, StaleReason, describe_index
from app.services.source_access import AiProjectReader, visible_source_scope

MAX_CONFLICTS = 100


class ConflictsView(IndexSource, AiProjectReader, Protocol):
    """Everything the use case reads, from one consistent view of the index (the SQL one is a transaction)."""

    @property
    def registry(self) -> RegistryReader: ...

    def facts_of_model(self, model: str, repository_ids: Collection[str]) -> list[Fact]: ...

    def visible_claims(
        self,
        model: str,
        project_ids: Mapping[str, Collection[str]],
        fields: Mapping[str, Collection[str]],
        repository_ids: Collection[str],
    ) -> list[StoredClaim]: ...

    def gaia_built_at(self) -> datetime | None: ...

    def gaia_last_build_failed(self) -> bool: ...

    def gaia_sources_pending(self) -> bool: ...


ConflictsViewOpener = Callable[[], AbstractContextManager[ConflictsView]]


class ConflictsStatus(StrEnum):
    OK = "ok"
    NOT_FOUND = "not_found"


@dataclass(frozen=True)
class GaiaIndexInfo:
    """When the Gaia claims were last built and whether that may be out of date."""

    indexed_at: datetime
    reasons: tuple[StaleReason, ...]

    @property
    def stale(self) -> bool:
        return bool(self.reasons)


@dataclass(frozen=True)
class ServedConflict:
    conflict: Conflict
    indexed_at: datetime
    possibly_stale: bool


@dataclass(frozen=True)
class ConflictsAnswer:
    subject: str
    status: ConflictsStatus
    conflicts: tuple[ServedConflict, ...]
    truncated: bool
    index: tuple[IndexInfo, ...]
    gaia: GaiaIndexInfo | None

    @property
    def stale(self) -> bool:
        return any(entry.stale for entry in self.index) or (self.gaia is not None and self.gaia.stale)


@dataclass(frozen=True)
class _Target:
    """The model a subject is about and, for a field subject, the field (both in their `same_name` form)."""

    model: str
    field: str | None


def _target_of(subject: str) -> _Target | None:
    """What a normalised subject asks about; None for a kind that has no claims or conflicts."""
    kind, _, name = subject.partition(":")
    if kind == Kind.MODEL.value:
        return _Target(name.strip(), None)
    if kind == Kind.FIELD.value:
        model, dot, field = name.partition(".")
        if not model.strip() or not dot or not field.strip():
            raise InvalidSubject("A field subject is 'field:<Model>.<field>'.")
        return _Target(model.strip(), field.strip())
    return None


def _field_named(item: Claim | Fact) -> str | None:
    value = item.value
    name = value.get("field") if isinstance(value, dict) else None
    return same_name(name) if isinstance(name, str) else None


def _about_field(item: Claim | Fact, field: str) -> bool:
    """Whether a claim or fact is about the field (the subject of a field fact, or the `field` of a value)."""
    if item.subject.startswith(f"{Kind.FIELD.value}:") and field_of(item.subject) == field:
        return True
    return _field_named(item) == field


class ConflictsService:
    """Answers GET /conflicts; the clock is injected so staleness is testable."""

    def __init__(
        self,
        open_view: ConflictsViewOpener,
        stale_after: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        detector: ConflictDetector | None = None,
    ) -> None:
        self._open_view = open_view
        self._stale_after = stale_after
        self._clock = clock
        self._detector = detector or ConflictDetector()

    def conflicts_about(self, caller: Caller, subject: str, repository: str | None = None) -> ConflictsAnswer:
        normalised = normalise_subject(subject)
        target = _target_of(normalised)
        now = self._clock()
        with self._open_view() as view:
            visible = visible_repository_ids(caller, view.registry)
            wanted = visible if repository is None else visible & {repository}
            builds = view.latest_successful_builds(wanted)
            index = describe_index(view, builds, self._stale_after, now)
            gaia = self._gaia_index(view, now)
            if target is None:
                return ConflictsAnswer(normalised, ConflictsStatus.NOT_FOUND, (), False, index, gaia)
            scope = visible_source_scope(caller, view)
            stored = view.visible_claims(target.model, scope.project_ids, scope.fields, visible)
            facts = view.facts_of_model(target.model, sorted(builds))
        claims = [item.claim for item in stored]
        if target.field is not None:
            claims = [item for item in claims if _about_field(item, target.field)]
            facts = [item for item in facts if _about_field(item, target.field)]
        found = self._detector.detect(claims, facts)
        if target.field is not None:
            found = tuple(item for item in found if any(_about_field(side, target.field) for side in item.sides))
        known = bool(claims or facts)
        served = _in_answer_order(_serve(found, stored, index, gaia))
        truncated = len(served) > MAX_CONFLICTS
        status = ConflictsStatus.OK if known else ConflictsStatus.NOT_FOUND
        return ConflictsAnswer(normalised, status, served[:MAX_CONFLICTS], truncated, index, gaia)

    def _gaia_index(self, view: ConflictsView, now: datetime) -> GaiaIndexInfo | None:
        built_at = view.gaia_built_at()
        if built_at is None:
            return None
        reasons: list[StaleReason] = []
        if view.gaia_sources_pending():
            reasons.append(StaleReason.SOURCE_CHANGED)
        if now - built_at > self._stale_after:
            reasons.append(StaleReason.INDEX_OLD)
        if view.gaia_last_build_failed():
            reasons.append(StaleReason.BUILD_FAILED)
        return GaiaIndexInfo(built_at, tuple(reasons))


def _serve(
    conflicts: Iterable[Conflict], stored: list[StoredClaim], index: tuple[IndexInfo, ...], gaia: GaiaIndexInfo | None
) -> list[ServedConflict]:
    claim_times: dict[str, datetime] = {}
    for item in stored:
        claim_times[item.claim.identity] = max(item.indexed_at, claim_times.get(item.claim.identity, item.indexed_at))
    repositories = {entry.repository: entry for entry in index}
    gaia_stale = gaia is not None and gaia.stale
    served = []
    for conflict in conflicts:
        times: list[datetime] = []
        stale = False
        for side in conflict.sides:
            if isinstance(side, Claim):
                times.append(claim_times[side.identity])
                stale = stale or gaia_stale
            else:
                entries = [repositories[item.repository] for item in side.evidence if item.repository in repositories]
                times.extend(entry.indexed_at for entry in entries)
                stale = stale or any(entry.stale for entry in entries)
        served.append(ServedConflict(conflict, max(times), stale))
    return served


def _in_answer_order(served: list[ServedConflict]) -> tuple[ServedConflict, ...]:
    """By subject, then newest first, then by id so the order is stable."""
    by_id = sorted(served, key=lambda item: item.conflict.identity)
    by_time = sorted(by_id, key=lambda item: item.indexed_at, reverse=True)
    return tuple(sorted(by_time, key=lambda item: item.conflict.subject))
