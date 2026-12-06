"""JSON form of facts, evidence, conventions and claims, as docs/contract.md shows them (camelCase keys).

Used by the fixture corpus' expected files and the API. Reading raises `SerialisationError` on anything that is
not a valid domain object, so a malformed expected file or row fails loudly instead of yielding a partial fact.
"""

from collections.abc import Callable, Mapping
from datetime import UTC
from typing import TypeGuard, TypeVar

from app.domain.candidate_rule import CandidateRule, RuleExample
from app.domain.claims import Claim, ClaimPredicate, SourceRef, SourceType
from app.domain.conventions import Convention, ConventionException
from app.domain.facts import CONVENTION_PREDICATE, Evidence, Fact, JsonValue, Kind

T = TypeVar("T")


class SerialisationError(ValueError):
    """JSON that does not describe a valid fact, evidence or convention."""


def evidence_to_json(evidence: Evidence) -> dict[str, JsonValue]:
    return {
        "repository": evidence.repository,
        "commit": evidence.commit,
        "path": evidence.path,
        "lineStart": evidence.line_start,
        "lineEnd": evidence.line_end,
    }


def fact_to_json(fact: Fact) -> dict[str, JsonValue]:
    return {
        "subject": fact.subject,
        "predicate": fact.predicate,
        "value": fact.value,
        "kind": fact.kind.value,
        "evidence": [evidence_to_json(item) for item in fact.evidence],
    }


def source_to_json(source: SourceRef) -> dict[str, JsonValue]:
    data: dict[str, JsonValue] = {"type": source.type.value}
    if source.type is SourceType.DECISION:
        data["path"] = source.path
    else:
        data["id"] = source.gaia_id
        data["projectId"] = source.project_id
    data["field"] = source.field
    data["offsetStart"] = source.offset_start
    data["offsetEnd"] = source.offset_end
    return data


def claim_to_json(claim: Claim) -> dict[str, JsonValue]:
    return {
        "subject": claim.subject,
        "predicate": claim.predicate.value,
        "value": dict(claim.value),
        "quote": claim.quote,
        "source": source_to_json(claim.source),
    }


def convention_to_json(convention: Convention) -> dict[str, JsonValue]:
    return {
        "subject": convention.subject,
        "repository": convention.repository,
        "predicate": convention.predicate,
        "value": convention.value,
        "kind": convention.kind.value,
        "support": convention.support,
        "total": convention.total,
        "exceptions": [exception_to_json(item) for item in convention.exceptions],
        "evidence": [evidence_to_json(item) for item in convention.evidence],
    }


def exception_to_json(exception: ConventionException) -> dict[str, JsonValue]:
    return {
        "subject": exception.subject,
        "value": exception.value,
        "evidence": [evidence_to_json(item) for item in exception.evidence],
    }


def evidence_from_json(data: object) -> Evidence:
    obj = _object(data, "evidence")
    return _build(
        "evidence",
        lambda: Evidence(
            repository=_str(obj, "repository"),
            commit=_str(obj, "commit"),
            path=_str(obj, "path"),
            line_start=_int(obj, "lineStart"),
            line_end=_int(obj, "lineEnd"),
        ),
    )


def fact_from_json(data: object) -> Fact:
    obj = _object(data, "fact")
    kind_name = _str(obj, "kind")
    try:
        kind = Kind(kind_name)
    except ValueError:
        raise SerialisationError(f"fact: unknown kind {kind_name!r}") from None
    evidence = _evidence_list(obj)
    return _build(
        "fact",
        lambda: Fact(
            subject=_str(obj, "subject"),
            predicate=_str(obj, "predicate"),
            value=_value(obj),
            kind=kind,
            evidence=evidence,
        ),
    )


def source_from_json(data: object) -> SourceRef:
    obj = _object(data, "claim source")
    type_name = _str(obj, "type")
    try:
        source_type = SourceType(type_name)
    except ValueError:
        raise SerialisationError(f"claim source: unknown type {type_name!r}") from None
    is_decision = source_type is SourceType.DECISION
    return _build(
        "claim source",
        lambda: SourceRef(
            type=source_type,
            field=_str(obj, "field"),
            offset_start=_int(obj, "offsetStart"),
            offset_end=_int(obj, "offsetEnd"),
            gaia_id=None if is_decision else _str(obj, "id"),
            project_id=None if is_decision else _str(obj, "projectId"),
            path=_str(obj, "path") if is_decision else None,
        ),
    )


def claim_from_json(data: object) -> Claim:
    obj = _object(data, "claim")
    predicate_name = _str(obj, "predicate")
    try:
        predicate = ClaimPredicate(predicate_name)
    except ValueError:
        raise SerialisationError(f"claim: unknown predicate {predicate_name!r}") from None
    value = _value(obj)
    if not isinstance(value, dict):
        raise SerialisationError("claim: 'value' must be a JSON object")
    source = source_from_json(_field(obj, "source"))
    return _build(
        "claim",
        lambda: Claim(
            subject=_str(obj, "subject"), predicate=predicate, value=value, quote=_str(obj, "quote"), source=source
        ),
    )


def convention_from_json(data: object) -> Convention:
    obj = _object(data, "convention")
    if _str(obj, "kind") != Kind.CONVENTION.value:
        raise SerialisationError("convention: kind must be 'convention'")
    if _str(obj, "predicate") != CONVENTION_PREDICATE:
        raise SerialisationError("convention: predicate must be 'uses'")
    exceptions = tuple(exception_from_json(item) for item in _list(obj, "exceptions"))
    evidence = _evidence_list(obj)
    return _build(
        "convention",
        lambda: Convention(
            subject=_str(obj, "subject"),
            repository=_str(obj, "repository"),
            value=_value(obj),
            support=_int(obj, "support"),
            total=_int(obj, "total"),
            exceptions=exceptions,
            evidence=evidence,
        ),
    )


def exception_from_json(data: object) -> ConventionException:
    obj = _object(data, "convention exception")
    evidence = _evidence_list(obj)
    return _build(
        "convention exception",
        lambda: ConventionException(subject=_str(obj, "subject"), value=_value(obj), evidence=evidence),
    )


def _build(what: str, make: Callable[[], T]) -> T:
    try:
        return make()
    except SerialisationError:
        raise
    except ValueError as error:
        raise SerialisationError(f"{what}: {error}") from error


def _object(data: object, what: str) -> Mapping[str, object]:
    if not isinstance(data, dict):
        raise SerialisationError(f"{what}: expected a JSON object")
    return data


def _field(obj: Mapping[str, object], key: str) -> object:
    if key not in obj:
        raise SerialisationError(f"missing key {key!r}")
    return obj[key]


def _str(obj: Mapping[str, object], key: str) -> str:
    value = _field(obj, key)
    if not isinstance(value, str):
        raise SerialisationError(f"{key!r} must be a string")
    return value


def _int(obj: Mapping[str, object], key: str) -> int:
    value = _field(obj, key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise SerialisationError(f"{key!r} must be an integer")
    return value


def _list(obj: Mapping[str, object], key: str) -> list[object]:
    value = _field(obj, key)
    if not isinstance(value, list):
        raise SerialisationError(f"{key!r} must be a list")
    return value


def _value(obj: Mapping[str, object]) -> JsonValue:
    value = _field(obj, "value")
    if not _is_json(value):
        raise SerialisationError("'value' must be JSON (objects with string keys, lists, scalars)")
    return value


def _is_json(value: object) -> TypeGuard[JsonValue]:
    if value is None or isinstance(value, str | bool | int | float):
        return True
    if isinstance(value, list):
        return all(_is_json(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and _is_json(item) for key, item in value.items())
    return False


def _evidence_list(obj: Mapping[str, object]) -> tuple[Evidence, ...]:
    return tuple(evidence_from_json(item) for item in _list(obj, "evidence"))


def candidate_rule_to_json(rule: CandidateRule) -> dict[str, JsonValue]:
    return {
        "kind": "candidate_rule",
        "hint": True,
        "projectId": rule.project_id,
        "rule": "identifier_substitution",
        "from": rule.source,
        "to": rule.target,
        "support": rule.support,
        "contradictions": rule.contradictions,
        "examples": [_rule_example_to_json(item) for item in rule.examples],
        "updatedAt": rule.updated_at.astimezone(UTC).isoformat().replace("+00:00", "Z") if rule.updated_at else None,
    }


def _rule_example_to_json(example: RuleExample) -> dict[str, JsonValue]:
    return {
        "suggestionId": example.suggestion_id,
        "docId": example.doc_id,
        "suggested": example.suggested,
        "kept": example.kept,
    }


def conflict_side_to_json(side: Claim | Fact) -> dict[str, JsonValue]:
    """One side of a conflict: a claim keeps its source and quote (D-012), a fact its code evidence (D-005)."""
    if isinstance(side, Claim):
        return {
            "role": "claim",
            "predicate": side.predicate.value,
            "value": dict(side.value),
            "source": source_to_json(side.source),
            "quote": side.quote,
        }
    return {
        "role": "fact",
        "predicate": side.predicate,
        "value": side.value,
        "evidence": [evidence_to_json(item) for item in side.evidence],
    }
