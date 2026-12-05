import pytest

from app.conventions.miner import RoleConventionMiner, role_field
from app.conventions.roles import RoleLexicon, load_lexicon
from app.conventions.sources import ModelSource, RepositoryModels
from app.domain.conventions import FieldRole
from app.domain.facts import Evidence
from app.parsers.gaia_model_reader import read_models
from tests.convention_helpers import COMMIT, field, model, repository
from tests.corpus_helpers import EXPECTED, SOURCES, load_conventions, load_manifest

LEXICON = load_lexicon()


def miner(min_support: float = 0.5) -> RoleConventionMiner:
    return RoleConventionMiner(LEXICON, min_support)


def soft_delete(repo: RepositoryModels, min_support: float = 0.5) -> object:
    return miner(min_support).mine_role(repo, LEXICON[FieldRole.SOFT_DELETE])


def corpus_repository() -> RepositoryModels:
    commit, hashes = load_manifest()
    models = [
        ModelSource(path, metadata)
        for path in sorted(hashes)
        if path.startswith("app/metadata/model/")
        for metadata in read_models((SOURCES / path).read_bytes().decode("utf-8")).models
    ]
    return RepositoryModels("gaia", commit, tuple(models))


def test_on_the_corpus_the_conventions_equal_the_hand_checked_ones() -> None:
    assert miner().mine(corpus_repository()) == tuple(load_conventions(EXPECTED / "conventions.json"))


def test_an_empty_repository_has_no_conventions() -> None:
    assert miner().mine(repository()) == ()


def test_a_role_absent_everywhere_gives_no_convention() -> None:
    repo = repository(model("A", field("deleted", "bool")), model("B", field("id"), field("deleted", "bool")))
    conventions = miner().mine(repo)
    assert [convention.subject for convention in conventions] == ["convention:field_role.soft_delete"]


def test_support_total_exceptions_and_evidence() -> None:
    repo = repository(
        model("Zeta", field("deleted", "bool", line=30)),
        model("Alpha", field("deleted", "bool", line=12)),
        model("Gamma", field("isDeleted", "bool", line=20)),
        model("Beta", field("id")),
        model("Delta", field("deleted", "int", line=8)),
    )
    convention = soft_delete(repo, min_support=0.4)
    assert convention is not None
    assert convention.value == {"role": "soft_delete", "field": "deleted", "type": "bool"}
    assert (convention.support, convention.total, convention.repository) == (2, 5, "repo")
    path = "app/metadata/model/{}.php".format
    assert convention.evidence == (
        Evidence("repo", COMMIT, path("Alpha"), 12, 16),
        Evidence("repo", COMMIT, path("Zeta"), 30, 34),
    )
    assert [(item.subject, item.value, item.evidence) for item in convention.exceptions] == [
        ("model:Beta", {"field": None}, (Evidence("repo", COMMIT, path("Beta"), 1, 40),)),
        ("model:Delta", {"field": "deleted", "type": "int"}, (Evidence("repo", COMMIT, path("Delta"), 8, 12),)),
        ("model:Gamma", {"field": "isDeleted", "type": "bool"}, (Evidence("repo", COMMIT, path("Gamma"), 20, 24),)),
    ]


def test_the_behaviour_without_the_field_is_an_exception_without_a_field() -> None:
    repo = repository(
        model("A", field("deleted", "bool")),
        model("B", field("deleted", "bool")),
        model("C", field("id"), behaviours=("softDeleteBehavior",)),
    )
    convention = soft_delete(repo)
    assert convention is not None
    assert [(item.subject, item.value) for item in convention.exceptions] == [("model:C", {"field": None})]


def test_a_convention_on_a_lexicon_variant_when_no_model_uses_the_framework_name() -> None:
    repo = repository(model("A", field("created_at", "timestamp")), model("B", field("created_at", "timestamp")))
    convention = miner().mine_role(repo, LEXICON[FieldRole.CREATION_TIME])
    assert convention is not None
    assert convention.value == {"role": "creation_time", "field": "created_at", "type": "timestamp"}
    assert (convention.support, convention.total, convention.exceptions) == (2, 2, ())


def test_the_evidence_is_a_sample_of_five() -> None:
    repo = repository(*(model(f"M{index}", field("deleted", "bool")) for index in range(7)))
    convention = soft_delete(repo)
    assert convention is not None
    assert (convention.support, len(convention.evidence)) == (7, 5)
    assert convention.evidence[0].path == "app/metadata/model/M0.php"


def test_a_tie_goes_to_the_variant_listed_first() -> None:
    repo = repository(model("A", field("isDeleted", "bool")), model("B", field("deleted", "bool")))
    convention = soft_delete(repo)
    assert convention is not None
    assert convention.value == {"role": "soft_delete", "field": "deleted", "type": "bool"}
    assert [(item.subject, item.value) for item in convention.exceptions] == [
        ("model:A", {"field": "isDeleted", "type": "bool"})
    ]


def test_a_tie_between_types_of_one_name_goes_to_the_type_first_alphabetically() -> None:
    repo = repository(model("A", field("deleted", "int")), model("B", field("deleted", "bool")))
    convention = soft_delete(repo)
    assert convention is not None
    assert convention.value == {"role": "soft_delete", "field": "deleted", "type": "bool"}


def test_a_field_without_type_counts_as_its_own_shape() -> None:
    repo = repository(model("A", field("deleted", None)), model("B", field("deleted", None)), model("C"))
    convention = soft_delete(repo)
    assert convention is not None
    assert convention.value == {"role": "soft_delete", "field": "deleted", "type": None}
    assert convention.support == 2


def test_a_tie_with_a_name_outside_the_lexicon_goes_to_the_lexicon_name() -> None:
    lexicon = RoleLexicon(FieldRole.SOFT_DELETE, ("isDeleted",), ())
    repo = repository(model("A", field("deleted", "bool")), model("B", field("isDeleted", "bool")))
    convention = RoleConventionMiner({**LEXICON, FieldRole.SOFT_DELETE: lexicon}, 0.5).mine_role(repo, lexicon)
    assert convention is not None
    assert convention.value == {"role": "soft_delete", "field": "isDeleted", "type": "bool"}


@pytest.mark.parametrize(("min_support", "emitted"), [(0.5, True), (0.51, False), (1.0, False)])
def test_the_minimum_support_ratio_is_inclusive(min_support: float, emitted: bool) -> None:
    repo = repository(model("A", field("deleted", "bool")), model("B", field("id")))
    assert (soft_delete(repo, min_support) is not None) is emitted


def test_full_support_meets_a_ratio_of_one() -> None:
    repo = repository(model("A", field("deleted", "bool")), model("B", field("deleted", "bool")))
    assert soft_delete(repo, 1.0) is not None


@pytest.mark.parametrize("min_support", [0.0, -0.1, 1.01])
def test_the_minimum_support_ratio_must_be_a_share(min_support: float) -> None:
    with pytest.raises(ValueError):
        RoleConventionMiner(LEXICON, min_support)


def test_the_role_field_prefers_the_framework_field_then_the_first_variant() -> None:
    lexicon = LEXICON[FieldRole.SOFT_DELETE]
    both = model("A", field("deleted_at", "datetime"), field("deleted", "bool"))
    variants = model("B", field("deleted_at", "datetime"), field("isDeleted", "bool"))
    none = model("C", field("id"))
    assert [role_field(source, lexicon) for source in (both, variants, none)] == [
        both.model.fields[1],
        variants.model.fields[1],
        None,
    ]


def test_conventions_follow_the_role_order() -> None:
    repo = repository(
        model(
            "A",
            field("modifiedUser"),
            field("dateModified", "datetime"),
            field("createdUser"),
            field("dateCreated", "datetime"),
            field("deleted", "bool"),
        )
    )
    assert [convention.subject for convention in miner().mine(repo)] == [role.convention_subject for role in FieldRole]
