"""Which model a heading or caption names (as Ares `clio_subjects.py` picks subjects).

A word names a model when, singularised, it is a model the code has, a name the text itself uses as a model
(`` `Notificationrule` has … ``) or a CamelCase word. A heading naming no model, or more than one, gives none:
precision comes first.
"""

import re
from collections.abc import Iterable

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_CAMEL = re.compile(r"[a-z0-9][A-Z]")


def singular(word: str) -> str:
    """Workspaces -> Workspace, Categories -> Category, Addresses -> Address; Status, Class and Analysis stay."""
    lower = word.lower()
    if len(word) > 4 and lower.endswith("ies"):
        return word[:-3] + ("Y" if word[-3].isupper() else "y")
    if len(word) > 5 and lower.endswith("sses"):
        return word[:-2]
    if len(word) > 3 and lower.endswith("s") and not lower.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


class SubjectNames:
    """The model names a text can use as subjects: the code's models plus the ones the text itself names."""

    def __init__(self, known_models: Iterable[str], named_in_text: Iterable[str] = ()) -> None:
        self._names = frozenset(known_models) | frozenset(named_in_text)

    def model_in(self, heading: str) -> str | None:
        """The one model `heading` names, or None when it names none or several."""
        models = {model for model in (self._model(word) for word in _WORD.findall(heading)) if model}
        return next(iter(models)) if len(models) == 1 else None

    def _model(self, word: str) -> str | None:
        if not word[0].isupper():
            return None
        name = singular(word)
        return name if name in self._names or _CAMEL.search(word) else None
