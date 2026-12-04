import json
from typing import Any

import pytest

from app.domain.conventions import Convention, ConventionException, FieldRole
from app.domain.facts import Evidence, Fact, Kind
from app.serialisation.contract_json import (
    SerialisationError,
    convention_from_json,
    convention_to_json,
    evidence_from_json,
    evidence_to_json,
    fact_from_json,
    fact_to_json,
)

WORKSPACE = Evidence(
    repository="repo-gaia", commit="9d2d788", path="app/metadata/model/Workspace.php", line_start=52, line_end=58
)
ACTIVITY = Evidence(
    repository="repo-gaia", commit="9d2d788", path="app/metadata/model/Activity.php", line_start=1, line_end=40
)
FACT = Fact(
    subject="model:Workspace",
    predicate="has_field",
    value={"field": "deleted", "type": "boolean", "role": "soft_delete", "tags": [1, 2.5, True, None]},
    kind=Kind.MODEL,
    evidence=(WORKSPACE,),
)
CONVENTION = Convention(
    subject=FieldRole.SOFT_DELETE.convention_subject,
    repository="repo-gaia",
    value={"role": "soft_delete", "field": "deleted", "type": "boolean"},
    support=61,
    total=63,
    exceptions=(ConventionException(subject="model:Activity", value={"field": None}, evidence=(ACTIVITY,)),),
    evidence=(WORKSPACE,),
)


def through_text(data: object) -> Any:
    return json.loads(json.dumps(data))


def test_a_fact_survives_a_round_trip_through_json_text() -> None:
    restored = fact_from_json(through_text(fact_to_json(FACT)))

    assert restored == FACT
    assert restored.identity == FACT.identity


def test_a_convention_survives_a_round_trip_through_json_text() -> None:
    assert convention_from_json(through_text(convention_to_json(CONVENTION))) == CONVENTION


def test_the_json_form_matches_the_contract() -> None:
    assert evidence_to_json(WORKSPACE) == {
        "repository": "repo-gaia",
        "commit": "9d2d788",
        "path": "app/metadata/model/Workspace.php",
        "lineStart": 52,
        "lineEnd": 58,
    }
    convention = convention_to_json(CONVENTION)
    assert list(convention) == [
        "subject",
        "repository",
        "predicate",
        "value",
        "kind",
        "support",
        "total",
        "exceptions",
        "evidence",
    ]
    assert convention["kind"] == "convention"
    assert convention["predicate"] == "uses"
    assert convention["exceptions"] == [
        {"subject": "model:Activity", "value": {"field": None}, "evidence": [evidence_to_json(ACTIVITY)]}
    ]
    assert fact_to_json(FACT)["kind"] == "model"


def fact_json(**changes: object) -> dict[str, object]:
    data: dict[str, object] = dict(fact_to_json(FACT))
    data.update(changes)
    return data


@pytest.mark.parametrize(
    "data",
    [
        [],
        fact_json(kind="behaviour"),
        fact_json(kind=3),
        fact_json(subject=None),
        fact_json(predicate="field_role"),
        fact_json(evidence=[]),
        fact_json(evidence={}),
        fact_json(evidence=["x"]),
        fact_json(evidence=[{**evidence_to_json(WORKSPACE), "lineStart": "52"}]),
        fact_json(evidence=[{**evidence_to_json(WORKSPACE), "lineStart": True}]),
        fact_json(evidence=[{**evidence_to_json(WORKSPACE), "lineEnd": 1}]),
        fact_json(value={1: "non-string key"}),
        fact_json(value=[object()]),
        {key: value for key, value in fact_to_json(FACT).items() if key != "value"},
    ],
)
def test_a_malformed_fact_raises_a_serialisation_error(data: object) -> None:
    with pytest.raises(SerialisationError):
        fact_from_json(data)


def convention_json(**changes: object) -> dict[str, object]:
    data: dict[str, object] = dict(convention_to_json(CONVENTION))
    data.update(changes)
    return data


@pytest.mark.parametrize(
    "data",
    [
        "not an object",
        convention_json(kind="model"),
        convention_json(predicate="has_field"),
        convention_json(support=64),
        convention_json(exceptions="none"),
        convention_json(exceptions=[{"subject": "model:Activity", "value": None, "evidence": []}]),
        convention_json(exceptions=[[]]),
    ],
)
def test_a_malformed_convention_raises_a_serialisation_error(data: object) -> None:
    with pytest.raises(SerialisationError):
        convention_from_json(data)


def test_a_serialisation_error_names_what_was_malformed() -> None:
    with pytest.raises(SerialisationError, match="evidence: evidence lines 5-4"):
        evidence_from_json({**evidence_to_json(WORKSPACE), "lineStart": 5, "lineEnd": 4})
