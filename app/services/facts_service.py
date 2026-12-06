"""Use case: what is true about a subject, with its sources and how fresh they are (docs/contract.md, GET /facts).

Only repositories the caller sees are read (D-003). A repository parameter the caller does not see is treated as
one that does not exist, so the answer is the same `not_found` either way. Staleness follows D-007.
"""

from collections.abc import Callable, Collection
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol

from app.domain.candidate_rule import CandidateRule
from app.domain.conventions import Convention
from app.domain.facts import Fact, Kind
from app.services.access import Caller, RegistryReader, visible_repository_ids
from app.services.index_freshness import IndexInfo, IndexSource, describe_index
from app.services.source_access import can_read_doc_text


class FactsView(IndexSource, Protocol):
    """Everything the use case reads, from one consistent view of the index (the SQL one is a transaction)."""

    @property
    def registry(self) -> RegistryReader: ...

    def facts_about(self, subject: str, repository_ids: Collection[str]) -> list[Fact]: ...

    def conventions_of(self, repository_ids: Collection[str]) -> list[Convention]: ...

    def candidate_rules(self, project_ids: Collection[str], limit: int) -> list[CandidateRule]: ...


FactsViewOpener = Callable[[], AbstractContextManager[FactsView]]


class InvalidSubject(ValueError):
    """The subject is empty or has a kind prefix without a name."""


class FactsStatus(StrEnum):
    OK = "ok"
    NOT_FOUND = "not_found"


@dataclass(frozen=True)
class FactsAnswer:
    subject: str
    status: FactsStatus
    facts: tuple[Fact, ...]
    conventions: tuple[Convention, ...]
    index: tuple[IndexInfo, ...]
    # Hints from the caller's projects, never conventions; they do not depend on the subject or the index.
    candidate_rules: tuple[CandidateRule, ...] = ()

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
        max_candidate_rules: int = 20,
    ) -> None:
        self._open_view = open_view
        self._stale_after = stale_after
        self._clock = clock
        self._max_candidate_rules = max_candidate_rules

    def facts_about(self, caller: Caller, subject: str, repository: str | None = None) -> FactsAnswer:
        normalised = normalise_subject(subject)
        now = self._clock()
        with self._open_view() as view:
            hints = tuple(view.candidate_rules(caller.project_ids, self._max_candidate_rules))
            visible = visible_repository_ids(caller, view.registry)
            wanted = visible if repository is None else visible & {repository}
            builds = view.latest_successful_builds(wanted)
            indexed = sorted(builds)
            if not indexed:
                return FactsAnswer(normalised, FactsStatus.NOT_FOUND, (), (), (), _readable(caller, hints))
            found = view.facts_about(normalised, indexed)
            is_model = normalised.startswith(f"{Kind.MODEL.value}:")
            applicable = view.conventions_of(indexed) if is_model else []
            index = describe_index(view, builds, self._stale_after, now)
        status = FactsStatus.OK if found else FactsStatus.NOT_FOUND
        return FactsAnswer(normalised, status, tuple(found), tuple(applicable), index, _readable(caller, hints))


def _readable(caller: Caller, rules: tuple[CandidateRule, ...]) -> tuple[CandidateRule, ...]:
    """The rules with their examples left out unless the caller may read doc text; counts stay as they are."""
    if can_read_doc_text(caller):
        return rules
    return tuple(replace(rule, examples=()) for rule in rules)
