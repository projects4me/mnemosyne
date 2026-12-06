"""When two names or two types written differently mean the same thing, for the conflict detector (D-013).

Names compare without case and without underscores, so `is_archived`, `isArchived` and `IsArchived` are one name.
Types compare without case and through a few synonyms people write for Gaia's types (`boolean` for `bool`): a
synonym is not a contradiction, and a false conflict is the precision failure D-012 warns about. Type parameters
are left out (`decimal(10, 2)` is `decimal`, `varchar(255)` is `varchar`): prose names the base type.
"""

TYPE_SYNONYMS: dict[str, str] = {"boolean": "bool", "integer": "int", "string": "varchar"}


def same_name(name: str) -> str:
    """The form under which names that differ only in case or snake/camel spelling are equal."""
    return name.replace("_", "").lower()


def same_type(type_name: str) -> str:
    """The form under which a type and its synonyms are equal."""
    lower = type_name.partition("(")[0].strip().lower()
    return TYPE_SYNONYMS.get(lower, lower)


def model_of(subject: str) -> str:
    """The model of `model:<Model>` or `field:<Model>.<field>`, in its `same_name` form."""
    _, _, name = subject.partition(":")
    return same_name(name.partition(".")[0])


def field_of(subject: str) -> str:
    """The field of `field:<Model>.<field>`, in its `same_name` form."""
    return same_name(subject.partition(".")[2])
