"""A secret value that never shows itself in repr, str, format or logs."""

from typing import NoReturn

MASK = "***"


class Secret:
    """Wraps a secret string; only `reveal()` returns the value, every other rendering is `***`."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not value:
            raise ValueError("A secret cannot be empty")
        self._value = value

    def reveal(self) -> str:
        """The plain value; call it only where the secret is actually used."""
        return self._value

    def __repr__(self) -> str:
        return f"Secret({MASK})"

    def __str__(self) -> str:
        return MASK

    def __format__(self, format_spec: str) -> str:
        return MASK

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and other._value == self._value

    def __hash__(self) -> int:
        return hash((Secret, self._value))

    def __reduce__(self) -> NoReturn:
        raise TypeError("A Secret cannot be pickled")
