"""The field-role lexicon (D-008): per role, the field names that play it and the behaviours that imply it.

The lexicon is data (`roles.json`), versioned with the parsers; adding a variant changes `validate`'s answers.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources

from app.domain.conventions import FieldRole


@dataclass(frozen=True)
class RoleLexicon:
    """One role's known field names (the framework's own name first) and the behaviours that imply the role."""

    role: FieldRole
    variants: tuple[str, ...]
    behaviours: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.variants:
            raise ValueError(f"role {self.role.value} needs at least one field name")
        if len(set(self.variants)) != len(self.variants):
            raise ValueError(f"role {self.role.value} lists a field name twice")

    def rank(self, field: str) -> int | None:
        """The position of `field` among the variants (0 is the first listed), or None when it is not one."""
        return self.variants.index(field) if field in self.variants else None


def _strings(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{what} is not a list of names")
    return tuple(value)


def lexicon_from_data(data: object) -> dict[FieldRole, RoleLexicon]:
    """Every v1 role's lexicon from `{role: {"variants": [...], "behaviours": [...]}}`; a missing or unknown role,
    or a name that two roles share, is an error."""
    if not isinstance(data, Mapping):
        raise ValueError("the role lexicon is not an object")
    known = {role.value for role in FieldRole}
    if set(data) != known:
        raise ValueError(f"the role lexicon must list exactly the roles {sorted(known)}, not {sorted(data)}")
    lexicon: dict[FieldRole, RoleLexicon] = {}
    for role in FieldRole:
        entry = data[role.value]
        if not isinstance(entry, Mapping):
            raise ValueError(f"role {role.value} is not an object")
        variants = _strings(entry.get("variants"), f"role {role.value} variants")
        behaviours = _strings(entry.get("behaviours", []), f"role {role.value} behaviours")
        lexicon[role] = RoleLexicon(role, variants, behaviours)
    seen: dict[str, FieldRole] = {}
    for role, entry in lexicon.items():
        for name in entry.variants:
            if name in seen:
                raise ValueError(f"field name {name!r} is listed for both {seen[name].value} and {role.value}")
            seen[name] = role
    return lexicon


def load_lexicon() -> dict[FieldRole, RoleLexicon]:
    """The lexicon shipped in `roles.json`."""
    text = resources.files("app.conventions").joinpath("roles.json").read_text(encoding="utf-8")
    return lexicon_from_data(json.loads(text))
