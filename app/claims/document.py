"""The format-neutral reading of a record's text: blocks with offsets into the plain text claims point at.

The HTML and markdown readers produce it; the claim rules read only this, so they do not depend on the format.
Every offset is a 0-based, end-exclusive index in Unicode code points of `Document.text`.
"""

from dataclasses import dataclass, field
from enum import StrEnum


@dataclass(frozen=True)
class Span:
    start: int
    end: int


@dataclass(frozen=True)
class CodeSpan:
    """A code span: `outer` with its delimiters (markdown backticks), `inner` the code itself (the same in HTML)."""

    outer: Span
    inner: Span


class BlockKind(StrEnum):
    HEADING = "heading"
    CAPTION = "caption"  # a paragraph that is only bold text, such as "Table 1: Timelog fields"
    PROSE = "prose"


@dataclass(frozen=True)
class TextBlock:
    kind: BlockKind
    span: Span
    code: tuple[CodeSpan, ...] = ()


@dataclass(frozen=True)
class TableBlock:
    """A table's rows of cell spans, the first row being the header row."""

    rows: tuple[tuple[Span, ...], ...]


Block = TextBlock | TableBlock


@dataclass(frozen=True)
class ClaimDiagnostic:
    """Why (part of) a text gave no claims; `offset` points into the plain text when there is a place to point at."""

    message: str
    offset: int | None = None


@dataclass(frozen=True)
class Document:
    text: str
    blocks: tuple[Block, ...] = ()
    diagnostics: tuple[ClaimDiagnostic, ...] = field(default=())


def decode_text(data: bytes) -> tuple[str, ClaimDiagnostic | None]:
    """UTF-8 text from bytes; bytes that are not UTF-8 are read as U+FFFD and reported."""
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError as error:
        text = data.decode("utf-8", errors="replace")
        return text, ClaimDiagnostic(f"bytes that are not valid UTF-8 from byte {error.start} (read as U+FFFD)")
