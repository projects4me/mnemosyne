"""Use case: check a draft against the conventions of the repositories the caller sees (POST /validate).

A written name that is a lexicon variant of a field role (D-008) while the repository's convention for that role uses
another name is a violation. Conventions are per repository and never merged (D-008); only repositories the caller
sees are read (D-003).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.conventions.roles import RoleLexicon
from app.domain.conventions import Convention, FieldRole
from app.domain.facts import Evidence, Kind
from app.services.access import Caller, visible_repository_ids
from app.services.draft_identifiers import extract_identifiers
from app.services.facts_service import FactsStatus, FactsViewOpener, normalise_subject
from app.services.index_freshness import IndexInfo, describe_index

RULE_FIELD_ROLE_NAME = "field_role_name"
_ROLE_LABELS = {
    FieldRole.SOFT_DELETE: "Soft-delete",
    FieldRole.CREATION_TIME: "Creation-time",
    FieldRole.CREATOR: "Creator",
    FieldRole.MODIFICATION_TIME: "Modification-time",
    FieldRole.MODIFIER: "Modifier",
}


class DraftTooLarge(ValueError):
    """The draft is longer than the configured limit."""


@dataclass(frozen=True)
class Position:
    """Where a name starts in the draft: `offset` counts characters from 0, `line` and `column` from 1."""

    offset: int
    line: int
    column: int


@dataclass(frozen=True)
class Violation:
    identifier: str
    position: Position
    rule: str
    role: FieldRole
    expected: str
    message: str
    convention: str
    repository: str
    support: int
    total: int
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class ValidateAnswer:
    subject: str | None
    status: FactsStatus
    valid: bool | None
    violations: tuple[Violation, ...]
    index: tuple[IndexInfo, ...]

    @property
    def stale(self) -> bool:
        return any(entry.stale for entry in self.index)


class ValidateService:
    """Answers POST /validate; the clock is injected so staleness is testable."""

    def __init__(
        self,
        open_view: FactsViewOpener,
        stale_after: timedelta,
        lexicon: Mapping[FieldRole, RoleLexicon],
        max_draft_chars: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._open_view = open_view
        self._stale_after = stale_after
        self._roles = {name: role for role, entry in lexicon.items() for name in entry.variants}
        self._max_draft_chars = max_draft_chars
        self._clock = clock

    def validate(
        self, caller: Caller, draft: str, subject: str | None = None, repository: str | None = None
    ) -> ValidateAnswer:
        if len(draft) > self._max_draft_chars:
            raise DraftTooLarge(f"The draft is longer than {self._max_draft_chars} characters.")
        normalised = normalise_subject(subject) if subject is not None and subject.strip() else None
        now = self._clock()
        with self._open_view() as view:
            visible = visible_repository_ids(caller, view.registry)
            wanted = visible if repository is None else visible & {repository}
            builds = view.latest_successful_builds(wanted)
            if not builds:
                return ValidateAnswer(normalised, FactsStatus.NOT_FOUND, None, (), ())
            indexed = sorted(builds)
            known = bool(normalised and view.facts_about(normalised, indexed))
            conventions = view.conventions_of(indexed)
            index = describe_index(view, builds, self._stale_after, now)
        violations = tuple(self._violations(draft, conventions))
        status = FactsStatus.OK if known else FactsStatus.NOT_FOUND
        return ValidateAnswer(normalised, status, not violations, violations, index)

    def _violations(self, draft: str, conventions: list[Convention]) -> list[Violation]:
        by_role = [(role, convention) for convention in conventions if (role := _role_of(convention)) is not None]
        found: list[Violation] = []
        for identifier in extract_identifiers(draft):
            role = self._roles.get(identifier.name)
            if role is None:
                continue
            position = Position(identifier.offset, identifier.line, identifier.column)
            for convention_role, convention in by_role:
                expected = _expected_field(convention)
                if convention_role is role and expected is not None and expected != identifier.name:
                    found.append(_violation(identifier.name, position, role, expected, convention))
        return found


def _role_of(convention: Convention) -> FieldRole | None:
    prefix = f"{Kind.CONVENTION.value}:field_role."
    if not convention.subject.startswith(prefix):
        return None
    try:
        return FieldRole(convention.subject.removeprefix(prefix))
    except ValueError:
        return None


def _expected_field(convention: Convention) -> str | None:
    value = convention.value
    field = value.get("field") if isinstance(value, dict) else None
    return field if isinstance(field, str) and field else None


def _violation(name: str, position: Position, role: FieldRole, expected: str, convention: Convention) -> Violation:
    message = f"{_ROLE_LABELS[role]} field is named '{expected}' in {convention.support} of {convention.total} models."
    return Violation(
        identifier=name,
        position=position,
        rule=RULE_FIELD_ROLE_NAME,
        role=role,
        expected=expected,
        message=message,
        convention=convention.subject,
        repository=convention.repository,
        support=convention.support,
        total=convention.total,
        evidence=convention.evidence,
    )
