"""The field-name casing convention (`convention:field_casing`): the casing most field names of a repository use.

A one-word lower-case name (`id`, `name`) fits camelCase and snake_case alike, so it is not counted: `total` is the
fields whose name shows a casing, `support` the ones in the dominant casing, and every other one is an exception.
"""

import re
from collections import Counter

from app.conventions.sources import RepositoryModels, meets_support, require_ratio
from app.domain.conventions import MAX_EVIDENCE_SAMPLE, Convention, ConventionException
from app.domain.facts import Evidence, JsonValue, Kind

CASING_SUBJECT = f"{Kind.CONVENTION.value}:field_casing"

CAMEL = "camelCase"
SNAKE = "snake_case"
PASCAL = "PascalCase"
OTHER = "other"
# The tie-break order when two casings have as many fields.
CASINGS = (CAMEL, SNAKE, PASCAL, OTHER)

_PATTERNS = (
    (re.compile(r"[a-z][a-z0-9]*"), None),
    (re.compile(r"[a-z][a-z0-9]*(?:[A-Z][a-z0-9]*)+"), CAMEL),
    (re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+"), SNAKE),
    (re.compile(r"[A-Z][a-zA-Z0-9]*"), PASCAL),
)


def casing_of(name: str) -> str | None:
    """The casing a field name shows, or None when it fits more than one (a single lower-case word)."""
    for pattern, casing in _PATTERNS:
        if pattern.fullmatch(name):
            return casing
    return OTHER


class FieldCasingMiner:
    """Mines the field-name casing convention from a repository's models."""

    def __init__(self, min_support: float) -> None:
        self.min_support = require_ratio(min_support)

    def mine(self, repository: RepositoryModels) -> Convention | None:
        named: list[tuple[str, str, str, Evidence]] = []
        for source in repository.by_name():
            for field in sorted(source.model.fields, key=lambda item: item.name):
                casing = casing_of(field.name)
                if casing is not None:
                    subject = f"{Kind.FIELD.value}:{source.model.name}.{field.name}"
                    named.append((subject, field.name, casing, repository.evidence(source, field.lines)))
        counts = Counter(casing for _, _, casing, _ in named)
        if not counts:
            return None
        dominant = min(counts, key=lambda casing: (-counts[casing], CASINGS.index(casing)))
        if not meets_support(counts[dominant], len(named), self.min_support):
            return None
        exceptions = tuple(
            ConventionException(subject, self._value(name, casing), (evidence,))
            for subject, name, casing, evidence in named
            if casing != dominant
        )
        supporting = [evidence for _, _, casing, evidence in named if casing == dominant]
        return Convention(
            subject=CASING_SUBJECT,
            repository=repository.repository,
            value={"casing": dominant},
            support=counts[dominant],
            total=len(named),
            exceptions=exceptions,
            evidence=tuple(supporting[:MAX_EVIDENCE_SAMPLE]),
        )

    @staticmethod
    def _value(name: str, casing: str) -> dict[str, JsonValue]:
        return {"field": name, "casing": casing}
