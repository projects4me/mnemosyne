"""JSON form of facts, evidence and conventions, as docs/contract.md shows them (camelCase keys).

Used by the fixture corpus' expected files and the API. Reading raises `SerialisationError` on anything that is
not a valid domain object, so a malformed expected file or row fails loudly instead of yielding a partial fact.
"""

from collections.abc import Callable, Mapping
from typing import TypeGuard, TypeVar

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


def convention_to_json(convention: Convention) -> dict[str, JsonValue]:
    return {
        "subject": convention.subject,
        "repository": convention.repository,
        "predicate": convention.predicate,
        "value": convention.value,
        "kind": convention.kind.value,
        "support": convention.support,
        "total": convention.total,
        "exceptions": [_exception_to_json(item) for item in convention.exceptions],
        "evidence": [evidence_to_json(item) for item in convention.evidence],
    }


def _exception_to_json(exception: ConventionException) -> dict[str, JsonValue]:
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


def convention_from_json(data: object) -> Convention:
    obj = _object(data, "convention")
    if _str(obj, "kind") != Kind.CONVENTION.value:
        raise SerialisationError("convention: kind must be 'convention'")
    if _str(obj, "predicate") != CONVENTION_PREDICATE:
        raise SerialisationError("convention: predicate must be 'uses'")
    exceptions = tuple(_exception_from_json(item) for item in _list(obj, "exceptions"))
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


def _exception_from_json(data: object) -> ConventionException:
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
