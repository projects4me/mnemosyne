from dataclasses import replace

import pytest

from app.domain.conventions import Convention, ConventionException, FieldRole
from app.domain.facts import Evidence, Kind


def evidence(repository: str = "repo-gaia", path: str = "app/metadata/model/Workspace.php") -> Evidence:
    return Evidence(repository=repository, commit="9d2d788", path=path, line_start=52, line_end=58)


def activity_exception() -> ConventionException:
    return ConventionException(
        subject="model:Activity",
        value={"field": None},
        evidence=(evidence(path="app/metadata/model/Activity.php"),),
    )


def soft_delete(**overrides: object) -> Convention:
    convention = Convention(
        subject=FieldRole.SOFT_DELETE.convention_subject,
        repository="repo-gaia",
        value={"role": "soft_delete", "field": "deleted", "type": "boolean"},
        support=61,
        total=63,
        exceptions=(activity_exception(),),
        evidence=(evidence(),),
    )
    return replace(convention, **overrides)


def test_a_convention_is_a_fact_of_kind_convention_with_predicate_uses() -> None:
    convention = soft_delete()

    assert convention.subject == "convention:field_role.soft_delete"
    assert convention.kind is Kind.CONVENTION
    assert convention.predicate == "uses"


def test_every_subject_may_follow_the_convention() -> None:
    assert soft_delete(support=63, exceptions=()).support == 63


@pytest.mark.parametrize(
    "overrides",
    [
        {"subject": "model:Workspace"},
        {"repository": ""},
        {"support": 0},
        {"support": 64},
        {"support": 63},
        {"evidence": ()},
        {"evidence": tuple(evidence(path=f"m{i}.php") for i in range(6))},
        {"evidence": (evidence(repository="repo-prometheus"),)},
    ],
)
def test_an_inconsistent_convention_is_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        soft_delete(**overrides)


def test_a_convention_exception_needs_a_subject_and_evidence() -> None:
    with pytest.raises(ValueError):
        ConventionException(subject="", value=None, evidence=(evidence(),))
    with pytest.raises(ValueError):
        ConventionException(subject="model:Activity", value=None, evidence=())
