"""The pgvector `vector(n)` column type for SQLAlchemy core: lists of floats in and out, without the pgvector
Python package (the driver passes the text form `[0.1,0.2]`)."""

from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import cast
from sqlalchemy.engine import Dialect
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.types import UserDefinedType


class Vector(UserDefinedType[list[float]]):
    cache_ok = True

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    def get_col_spec(self, **kw: Any) -> str:
        return f"vector({self.dimensions})"

    def bind_processor(self, dialect: Dialect) -> Callable[[Sequence[float] | None], str | None]:
        def process(value: Sequence[float] | None) -> str | None:
            return None if value is None else "[" + ",".join(repr(float(item)) for item in value) + "]"

        return process

    def bind_expression(self, bindvalue: Any) -> ColumnElement[Any]:
        return cast(bindvalue, self)

    def result_processor(self, dialect: Dialect, coltype: object) -> Callable[[str | None], list[float] | None]:
        def process(value: str | None) -> list[float] | None:
            return None if value is None else [float(item) for item in value.strip("[]").split(",") if item]

        return process
