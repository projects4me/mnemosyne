"""Builders for hand-made claims and facts in the conflict tests (D-012, D-013)."""

from app.domain.claims import Claim, ClaimPredicate, SourceRef, SourceType
from app.domain.facts import Evidence, Fact, JsonValue, Kind

QUOTE = "a claim"


def claim(
    subject: str,
    predicate: ClaimPredicate,
    record: str = "doc-1",
    start: int = 0,
    *,
    project_id: str = "agaia",
    source_type: SourceType = SourceType.DOC,
    source_field: str = "plainText",
    **value: JsonValue,
) -> Claim:
    source = SourceRef(source_type, source_field, start, start + len(QUOTE), gaia_id=record, project_id=project_id)
    return Claim(subject, predicate, value, QUOTE, source)


def has(model: str, field: str, record: str = "doc-1") -> Claim:
    return claim(f"model:{model}", ClaimPredicate.HAS_FIELD, record, field=field)


def lacks(model: str, field: str, record: str = "doc-1") -> Claim:
    return claim(f"model:{model}", ClaimPredicate.LACKS_FIELD, record, field=field)


def typed(model: str, field: str, type_name: str, record: str = "doc-1") -> Claim:
    return claim(f"field:{model}.{field}", ClaimPredicate.FIELD_TYPE, record, field=field, type=type_name)


def role(model: str, role_name: str, field: str, record: str = "doc-1") -> Claim:
    return claim(f"model:{model}", ClaimPredicate.ROLE_NAME, record, role=role_name, field=field)


def evidence(line_start: int, line_end: int | None = None, repository: str = "gaia", path: str = "") -> Evidence:
    return Evidence(repository, "c1", path or "app/metadata/model/Model.php", line_start, line_end or line_start)


def fact(subject: str, predicate: str, value: JsonValue, *where: Evidence) -> Fact:
    kind = Kind(subject.partition(":")[0])
    return Fact(subject, predicate, value, kind, where or (evidence(1),))


def model_facts(model: str, *fields: tuple[str, str, str | None], repository: str = "gaia") -> list[Fact]:
    """A model's `table` fact (line 10) and, per (field, type, role) from line 20 on, its `has_field`, `type` and
    `field_role` facts."""
    path = f"app/metadata/model/{model}.php"
    facts = [fact(f"model:{model}", "table", {"table": model.lower()}, evidence(10, repository=repository, path=path))]
    for k, (name, type_name, role_name) in enumerate(fields):
        where = evidence(20 + 10 * k, 27 + 10 * k, repository=repository, path=path)
        facts.append(fact(f"model:{model}", "has_field", {"field": name, "type": type_name}, where))
        facts.append(fact(f"field:{model}.{name}", "type", {"type": type_name}, where))
        if role_name:
            facts.append(fact(f"field:{model}.{name}", "field_role", {"role": role_name}, where))
    return facts
