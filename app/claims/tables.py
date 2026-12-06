"""The table rule of D-012: a field table under a heading or caption naming a model.

The header row has a `Field` or `Name` column and optionally a `Type` column. Every row whose field cell is a field
name gives `has_field` (quote: the field cell) and, with a Type column, `field_type` (quote: from the field cell to
the type cell). The type is the word as written: the vocabulary is open.
"""

import re
from dataclasses import dataclass

from app.claims.document import ClaimDiagnostic, Span, TableBlock
from app.claims.statements import FIELD_NAME, Statement
from app.domain.claims import ClaimPredicate

_FIELD_HEADERS = frozenset({"field", "name"})
_TYPE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


@dataclass(frozen=True)
class TableReading:
    statements: tuple[tuple[Statement, Span], ...] = ()
    diagnostic: ClaimDiagnostic | None = None


def read_field_table(text: str, table: TableBlock, model: str) -> TableReading:
    """The statements of a table under a heading naming `model`, each with the span of its quote."""
    header = [text[cell.start : cell.end].strip().lower() for cell in table.rows[0]] if table.rows else []
    field_column = next((i for i, name in enumerate(header) if name in _FIELD_HEADERS), None)
    if field_column is None:
        offset = table.rows[0][0].start if table.rows and table.rows[0] else None
        return TableReading(
            diagnostic=ClaimDiagnostic(
                f"a table under {model} has no Field or Name column; its rows give no claims", offset
            )
        )
    type_column = next((i for i, name in enumerate(header) if name == "type"), None)
    statements: list[tuple[Statement, Span]] = []
    for row in table.rows[1:]:
        if field_column >= len(row):
            continue
        cell = row[field_column]
        field = text[cell.start : cell.end]
        if not FIELD_NAME.fullmatch(field):
            continue
        statements.append((Statement(model, ClaimPredicate.HAS_FIELD, {"field": field}), cell))
        if type_column is None or type_column >= len(row):
            continue
        type_cell = row[type_column]
        type_name = text[type_cell.start : type_cell.end]
        if _TYPE_NAME.fullmatch(type_name):
            quote = Span(min(cell.start, type_cell.start), max(cell.end, type_cell.end))
            statements.append((Statement(model, ClaimPredicate.FIELD_TYPE, {"field": field, "type": type_name}), quote))
    return TableReading(tuple(statements))
