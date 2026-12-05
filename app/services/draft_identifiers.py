"""Candidate field names in a draft written as markdown or HTML, with where they stand.

Only places where a field name is written as a name count: table cells holding just one identifier, code spans and
code blocks. Words in prose never do, so `the isDeleted flag` in a sentence is not a candidate.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_FENCE = re.compile(r"^[ \t]*(```|~~~)[^\n]*\n(.*?)(?:^[ \t]*\1[ \t]*$|\Z)", re.DOTALL | re.MULTILINE)
_BACKTICK_RUN = re.compile(r"`+")
_TABLE_ROW = re.compile(r"^[ \t]*\|.*\|[ \t]*$", re.MULTILINE)
_HTML_OPEN = re.compile(r"<(code|pre|td|th)(?:\s[^<>]*)?>", re.IGNORECASE)
_HTML_CLOSE = {tag: re.compile(rf"</{tag}\s*>", re.IGNORECASE) for tag in ("code", "pre", "td", "th")}
_HTML_TAG = re.compile(r"<[^<>]*>")
_TABLE_RULE = re.compile(r"[\s|:\-]*")


@dataclass(frozen=True)
class DraftIdentifier:
    """A candidate name and where it starts: `offset` counts characters from 0, `line` and `column` from 1."""

    name: str
    offset: int
    line: int
    column: int


def _blank(text: str, start: int, end: int) -> str:
    """`text` with [start, end) replaced by spaces (newlines kept), so offsets stay valid."""
    hidden = re.sub(r"[^\n]", " ", text[start:end])
    return text[:start] + hidden + text[end:]


def _tokens(text: str, start: int, end: int) -> Iterator[tuple[str, int]]:
    for match in _IDENTIFIER.finditer(text, start, end):
        yield match.group(), match.start()


def _fenced_blocks(text: str) -> Iterator[tuple[int, int]]:
    for match in _FENCE.finditer(text):
        yield match.start(2), match.end(2)


def _code_spans(text: str) -> Iterator[tuple[int, int]]:
    """Inline code spans: a backtick run closes at the next run of the same length (one pass, linear)."""
    runs = [(match.start(), match.end() - match.start()) for match in _BACKTICK_RUN.finditer(text)]
    upcoming: dict[int, list[int]] = {}
    for index in range(len(runs) - 1, -1, -1):
        upcoming.setdefault(runs[index][1], []).append(index)
    index = 0
    while index < len(runs):
        start, length = runs[index]
        later = upcoming[length]
        while later and later[-1] <= index:
            later.pop()
        if not later:
            index += 1
            continue
        closing = later[-1]
        yield start + length, runs[closing][0]
        index = closing + 1


def _table_cells(text: str) -> Iterator[tuple[int, int]]:
    for row in _TABLE_ROW.finditer(text):
        if _TABLE_RULE.fullmatch(row.group()):
            continue
        position = row.start()
        for cell in row.group().split("|"):
            cell_start = position
            position += len(cell) + 1
            stripped = cell.strip().strip("`")
            if _IDENTIFIER.fullmatch(stripped):
                offset = cell_start + cell.index(stripped)
                yield offset, offset + len(stripped)


def _html_regions(text: str) -> Iterator[tuple[str, int, int]]:
    """Contents of code, pre, td and th elements; an opening tag without a closing one is skipped."""
    position = 0
    unclosed: set[str] = set()
    while match := _HTML_OPEN.search(text, position):
        tag = match.group(1).lower()
        close = None if tag in unclosed else _HTML_CLOSE[tag].search(text, match.end())
        if close is None:
            unclosed.add(tag)
            position = match.end()
            continue
        yield tag, match.end(), close.start()
        position = close.end()


def _without_tags(text: str) -> str:
    return _HTML_TAG.sub(lambda tag: " " * len(tag.group()), text)


def extract_identifiers(draft: str) -> list[DraftIdentifier]:
    """The candidates of a markdown or HTML draft in the order they appear, each place once."""
    regions: list[tuple[int, int]] = list(_fenced_blocks(draft))
    unfenced = draft
    for match in _FENCE.finditer(draft):
        unfenced = _blank(unfenced, match.start(), match.end())
    regions += _code_spans(unfenced)
    regions += _table_cells(unfenced)
    found: dict[int, str] = {}
    for start, end in regions:
        for name, offset in _tokens(draft, start, end):
            found.setdefault(offset, name)
    markup = _without_tags(draft)
    for tag, start, end in _html_regions(draft):
        if tag in ("td", "th") and not _IDENTIFIER.fullmatch(markup[start:end].strip().strip("`")):
            continue
        for name, offset in _tokens(markup, start, end):
            found.setdefault(offset, name)
    return [_located(draft, name, offset) for offset, name in sorted(found.items())]


def _located(draft: str, name: str, offset: int) -> DraftIdentifier:
    line = draft.count("\n", 0, offset) + 1
    column = offset - (draft.rfind("\n", 0, offset) + 1) + 1
    return DraftIdentifier(name, offset, line, column)
