"""What the Gaia gateway reads of issues, comments, docs, doc contents and Projectai rows (D-010): which attributes
each resource supplies, the query that asks for the rows changed since a cursor, and the parsing of one row into
a record. A row Gaia sent malformed raises GaiaMalformedReply; nothing here logs or carries a credential."""

from datetime import datetime, timedelta
from typing import Any

from app.adapters.gaia_errors import GaiaMalformedReply
from app.adapters.gaia_gateway import ChangeCursor, ChangedRecord, GaiaAiProject

# resource -> (Gaia model name, text attributes read, attribute naming the project, attribute naming the parent)
_SHAPES: dict[str, tuple[str, tuple[str, ...], str | None, str | None]] = {
    "issue": ("Issue", ("subject", "description"), "projectId", None),
    # A comment has no projectId: its project is the one of the issue it relates to.
    "comment": ("Comment", ("comment",), None, "relatedId"),
    "doc": ("Doc", ("title",), "projectId", None),
    "doccontent": ("Doccontent", ("plainText", "html"), "projectId", "docId"),
}
CHANGED_RESOURCES = tuple(_SHAPES)


def changed_params(resource: str, since: ChangeCursor | None, overlap_seconds: int) -> dict[str, str]:
    """The list query for the rows modified at or after the cursor minus the overlap, in (dateModified, id) order.

    Deleted rows are part of the read. Comments are limited to those on issues."""
    if resource not in _SHAPES:
        raise ValueError(f"Not a Gaia source resource: {resource}")
    model = _SHAPES[resource][0]
    clauses: list[str] = []
    if resource == "comment":
        clauses.append("(Comment.relatedTo : issues)")
    if since is not None:
        clauses.append(f"({model}.dateModified >: '{_shift(since.date_modified, overlap_seconds)}')")
    params = {"sort": f"{model}.dateModified,{model}.id", "order": "ASC"}
    if clauses:
        params["query"] = "(" + " AND ".join(clauses) + ")"
    return params


def parse_changed(resource: str, record_id: str, attrs: dict[str, Any]) -> ChangedRecord:
    _model, text_attrs, project_attr, parent_attr = _SHAPES[resource]
    project_id = _required(resource, record_id, attrs, project_attr) if project_attr else None
    parent_id = _required(resource, record_id, attrs, parent_attr) if parent_attr else None
    return ChangedRecord(
        resource=resource,
        id=record_id,
        project_id=project_id,
        parent_id=parent_id,
        date_modified=_required(resource, record_id, attrs, "dateModified", text_only=True),
        deleted=_flag(resource, record_id, "deleted", attrs.get("deleted"), missing=False),
        fields={name: attrs[name] if isinstance(attrs.get(name), str) else None for name in text_attrs},
    )


def parse_ai_project(record_id: str, attrs: dict[str, Any]) -> GaiaAiProject:
    enabled = _flag("projectai", record_id, "enabled", attrs.get("enabled"), missing=None)
    return GaiaAiProject(
        id=record_id,
        project_id=_required("projectai", record_id, attrs, "projectId"),
        enabled=enabled,
        deleted=_flag("projectai", record_id, "deleted", attrs.get("deleted"), missing=False),
        date_modified=_required("projectai", record_id, attrs, "dateModified", text_only=True),
    )


def _required(
    resource: str, record_id: str, attrs: dict[str, Any], name: str | None, *, text_only: bool = False
) -> str:
    value = attrs.get(name) if name else None
    accepted = str if text_only else str | int
    if isinstance(value, bool) or not isinstance(value, accepted) or value == "":
        raise GaiaMalformedReply(f"Gaia's {resource} {record_id} has no usable {name}")
    return str(value)


def _flag(resource: str, record_id: str, name: str, value: Any, *, missing: bool | None) -> bool:
    """A 0/1 flag as Gaia stores it (a number, a numeric string or a bool); anything else is malformed."""
    if value is None and missing is not None:
        return missing
    if isinstance(value, bool):
        return value
    if isinstance(value, int | str) and str(value).lower() in ("0", "1", "true", "false"):
        return str(value).lower() in ("1", "true")
    raise GaiaMalformedReply(f"Gaia's {resource} {record_id} has an unusable {name} value")


def _shift(date_modified: str, overlap_seconds: int) -> str:
    """The cursor's timestamp moved back by the overlap window, in the format it came in."""
    try:
        moment = datetime.fromisoformat(date_modified)
    except ValueError:
        raise GaiaMalformedReply("The poll cursor holds a timestamp that is not ISO 8601") from None
    if overlap_seconds <= 0:
        return date_modified
    return (moment - timedelta(seconds=overlap_seconds)).isoformat(sep=" " if " " in date_modified else "T")
