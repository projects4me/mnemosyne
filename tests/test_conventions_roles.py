import copy
import json
from importlib import resources

import pytest

from app.conventions.roles import RoleLexicon, lexicon_from_data, load_lexicon
from app.domain.conventions import FieldRole
from app.parsers.gaia_model_reader import ROLE_FIELDS


def shipped_data() -> dict[str, dict[str, list[str]]]:
    data = json.loads(resources.files("app.conventions").joinpath("roles.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_the_shipped_lexicon_covers_every_role_with_gaias_field_first() -> None:
    lexicon = load_lexicon()
    assert set(lexicon) == set(FieldRole)
    for name, role in ROLE_FIELDS.items():
        assert lexicon[role].variants[0] == name


@pytest.mark.parametrize(
    ("role", "names", "behaviour"),
    [
        (FieldRole.SOFT_DELETE, ("deleted", "isDeleted", "is_deleted", "deleted_at"), "softDeleteBehavior"),
        (FieldRole.CREATION_TIME, ("dateCreated", "createdAt", "created_at", "creationDate"), "dateCreatedBehavior"),
        (FieldRole.CREATOR, ("createdUser", "createdBy", "created_by"), "createdUserBehavior"),
        (FieldRole.MODIFICATION_TIME, ("dateModified", "updatedAt", "modifiedAt"), "dateModifiedBehavior"),
        (FieldRole.MODIFIER, ("modifiedUser", "modifiedBy", "updatedBy"), "modifiedUserBehavior"),
    ],
)
def test_the_shipped_lexicon_knows_the_common_variants(role: FieldRole, names: tuple[str, ...], behaviour: str) -> None:
    entry = load_lexicon()[role]
    assert all(entry.rank(name) is not None for name in names)
    assert behaviour in entry.behaviours


def test_rank_is_the_position_among_the_variants() -> None:
    entry = RoleLexicon(FieldRole.SOFT_DELETE, ("deleted", "isDeleted"), ())
    assert (entry.rank("deleted"), entry.rank("isDeleted"), entry.rank("removed")) == (0, 1, None)


@pytest.mark.parametrize("variants", [(), ("deleted", "deleted")])
def test_a_role_needs_distinct_variants(variants: tuple[str, ...]) -> None:
    with pytest.raises(ValueError):
        RoleLexicon(FieldRole.SOFT_DELETE, variants, ())


def test_behaviours_are_optional() -> None:
    data = shipped_data()
    del data["creator"]["behaviours"]
    assert lexicon_from_data(data)[FieldRole.CREATOR].behaviours == ()


def _broken(change: str) -> object:
    data: dict[str, object] = copy.deepcopy(shipped_data())
    if change == "not an object":
        return ["soft_delete"]
    if change == "missing role":
        del data["modifier"]
    elif change == "unknown role":
        data["archived"] = {"variants": ["archived"]}
    elif change == "role not an object":
        data["creator"] = ["createdUser"]
    elif change == "variants not a list":
        data["creator"] = {"variants": "createdUser"}
    elif change == "empty name":
        data["creator"] = {"variants": ["createdUser", ""]}
    elif change == "shared name":
        data["modifier"] = {"variants": ["modifiedUser", "createdUser"]}
    return data


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ("not an object", "not an object"),
        ("missing role", "exactly the roles"),
        ("unknown role", "exactly the roles"),
        ("role not an object", "role creator is not an object"),
        ("variants not a list", "not a list of names"),
        ("empty name", "not a list of names"),
        ("shared name", "listed for both creator and modifier"),
    ],
)
def test_a_malformed_lexicon_is_rejected(change: str, fragment: str) -> None:
    with pytest.raises(ValueError, match=fragment):
        lexicon_from_data(_broken(change))
