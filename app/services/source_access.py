"""Use case: which Gaia source records and fields a caller sees (decisions D-010, D-011). Fails closed.

visible_source_scope(caller, ai_projects) gives the projects and the (source type, field) units the caller may see,
for the stores to put in their SQL WHERE clause before ranking or counting.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

from app.services.access import Caller


class AiProjectReader(Protocol):
    """The mirrored Projectai switches (D-010), as the source visibility rule reads them."""

    def ai_enabled_among(self, project_ids: Iterable[str]) -> frozenset[str]: ...


# Source type (docs/contract.md) -> source field -> the Gaia resources the caller must be able to read, the first
# being the one whose readable fields must list the source field; the others must list at least one readable field.
# A doc's body is Doccontent.plainText, but its source is the Doc: without doc.get the body stays hidden too.
_SOURCE_FIELDS: dict[str, dict[str, tuple[str, ...]]] = {
    "issue": {"subject": ("Issue",), "description": ("Issue",)},
    "comment": {"comment": ("Comment",)},
    "doc": {"title": ("Doc",), "plainText": ("Doccontent", "Doc")},
}


@dataclass(frozen=True)
class SourceScope:
    """What a caller sees of the Gaia sources: per source type, the projects and the fields. Every query on Gaia
    sources filters on both in SQL, before ranking, counting or limiting (D-011). Empty means nothing."""

    project_ids: Mapping[str, frozenset[str]]
    fields: Mapping[str, frozenset[str]]

    def units(self) -> frozenset[tuple[str, str]]:
        """The (source type, field) pairs the caller may read, for a `(type, field) IN (...)` condition."""
        return frozenset((source, name) for source, names in self.fields.items() for name in names)

    def allows(self, source: str, project_id: str | None, field_name: str) -> bool:
        return project_id in self.project_ids.get(source, frozenset()) and field_name in self.fields.get(
            source, frozenset()
        )

    @property
    def empty(self) -> bool:
        return not self.fields


def visible_source_scope(caller: Caller, ai_projects: AiProjectReader) -> SourceScope:
    """The Gaia sources the caller sees (D-010, D-011): records of its projects that have AI on, and of those only
    the fields introspection lists as readable. A resource or field Gaia did not list is hidden (fails closed)."""
    readable = {resource.lower(): names for resource, names in caller.readable.items()}
    if not caller.project_ids or not readable:
        return SourceScope({}, {})
    projects = ai_projects.ai_enabled_among(caller.project_ids) & caller.project_ids
    if not projects:
        return SourceScope({}, {})
    fields: dict[str, frozenset[str]] = {}
    for source, source_fields in _SOURCE_FIELDS.items():
        names = frozenset(
            name
            for name, resources in source_fields.items()
            if name in readable.get(resources[0].lower(), frozenset())
            and all(readable.get(resource.lower()) for resource in resources[1:])
        )
        if names:
            fields[source] = names
    return SourceScope({source: projects for source in fields}, fields)


def can_read_doc_text(caller: Caller) -> bool:
    """Whether the caller may read a doc's text (the Doc title or body fields, and the Doccontent behind it), the
    condition for showing the changed text of a candidate-rule example (D-011)."""
    readable = {resource.lower(): names for resource, names in caller.readable.items()}
    return "plainText" in readable.get("doccontent", frozenset()) and bool(readable.get("doc"))
