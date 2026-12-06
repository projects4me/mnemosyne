"""Claims: what a Gaia record or a decision record says about the code (decision D-012, docs/contract.md).

A claim is never a fact (D-005): it has no code evidence, only the source text and the offsets it was read from.
"""

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum

from app.domain.facts import JsonValue

MAX_QUOTE_LENGTH = 300


class SourceType(StrEnum):
    ISSUE = "issue"
    COMMENT = "comment"
    DOC = "doc"
    DECISION = "decision"  # a decision record file in a repository: no Gaia id or project, a repository path


class ClaimPredicate(StrEnum):
    HAS_FIELD = "has_field"
    LACKS_FIELD = "lacks_field"
    ROLE_NAME = "role_name"
    FIELD_TYPE = "field_type"


# The keys of `value` per predicate (D-012): the shape is part of the contract, a new one is a contract change.
VALUE_KEYS: dict[ClaimPredicate, frozenset[str]] = {
    ClaimPredicate.HAS_FIELD: frozenset({"field"}),
    ClaimPredicate.LACKS_FIELD: frozenset({"field"}),
    ClaimPredicate.ROLE_NAME: frozenset({"role", "field"}),
    ClaimPredicate.FIELD_TYPE: frozenset({"field", "type"}),
}


@dataclass(frozen=True)
class SourceRef:
    """Where in a record a claim was read: the text of `field` at [offset_start, offset_end) (D-012).

    Offsets are 0-based, end exclusive, in Unicode code points of the plain text. A Gaia record has `gaia_id` and
    `project_id`; a decision record has `path` (relative to its repository) and neither of the others.
    """

    type: SourceType
    field: str
    offset_start: int
    offset_end: int
    gaia_id: str | None = None
    project_id: str | None = None
    path: str | None = None

    def __post_init__(self) -> None:
        if self.type is SourceType.DECISION:
            if not self.path or self.gaia_id is not None or self.project_id is not None:
                raise ValueError("a decision source has a path and no Gaia id or project id")
        elif not self.gaia_id or not self.project_id or self.path is not None:
            raise ValueError(f"a {self.type.value} source has a Gaia id and a project id and no path")
        if not self.field:
            raise ValueError("a source needs the name of the field it was read from")
        if self.offset_start < 0 or self.offset_end <= self.offset_start:
            raise ValueError(f"offsets {self.offset_start}-{self.offset_end} are not a 0-based, end-exclusive range")

    @property
    def record(self) -> str:
        """The record the text belongs to, without the offsets: its Gaia id or its path."""
        return self.gaia_id or self.path or ""


@dataclass(frozen=True)
class Claim:
    """One statement a record makes about a subject of the code (D-012)."""

    subject: str
    predicate: ClaimPredicate
    value: dict[str, JsonValue]
    quote: str
    source: SourceRef

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", dict(self.value))  # the claim owns its value: the caller's dict is not shared
        if set(self.value) != VALUE_KEYS[self.predicate]:
            raise ValueError(
                f"value of a {self.predicate.value} claim has the keys {sorted(VALUE_KEYS[self.predicate])}"
            )
        if not all(isinstance(item, str) and item for item in self.value.values()):
            raise ValueError("every value of a claim is a non-empty string")
        self._require_subject()
        if not self.quote or len(self.quote) > MAX_QUOTE_LENGTH:
            raise ValueError(f"a quote has 1 to {MAX_QUOTE_LENGTH} characters")
        if len(self.quote) != self.source.offset_end - self.source.offset_start:
            raise ValueError("the quote is the text between the offsets, so it is as long as they are apart")

    def _require_subject(self) -> None:
        if self.predicate is ClaimPredicate.FIELD_TYPE:
            model, dot, field = self.subject.removeprefix("field:").partition(".")
            if not self.subject.startswith("field:") or not model or not dot or field != self.value["field"]:
                raise ValueError(f"subject {self.subject!r} is not 'field:<Model>.<field>' of the claimed field")
        elif not self.subject.startswith("model:") or len(self.subject) == len("model:"):
            raise ValueError(f"subject {self.subject!r} is not of the form 'model:<Name>'")

    @property
    def identity(self) -> str:
        """Stable id: the same statement read from the same field of the same record has the same id.

        It hashes subject, predicate, value, source type, record and field. It ignores the offsets and the quote
        (they move when the text around the claim is edited) and the key order of the value.
        """
        canonical = json.dumps(
            {
                "subject": self.subject,
                "predicate": self.predicate.value,
                "value": self.value,
                "source": [self.source.type.value, self.source.record, self.source.field],
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
