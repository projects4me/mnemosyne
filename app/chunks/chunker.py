"""Cuts the text of a source field into chunks: markdown headings and blank lines separate blocks, blocks are packed
into a chunk up to a size limit, a heading starts a new chunk, and a block longer than the limit is cut at whitespace.

Every chunk is a slice of the field's text (stripped at both ends), so its offsets point back at it exactly.
"""

import re
from dataclasses import dataclass

from app.claims.document import Span
from app.claims.extractor import ClaimSource
from app.domain.chunks import Chunk

_HEADING = re.compile(r"\s{0,3}#{1,6}\s")


@dataclass(frozen=True)
class _Block:
    start: int
    end: int
    heading: bool


class Chunker:
    """Splits the text of one source field; `max_chars` is the most characters a chunk holds."""

    def __init__(self, max_chars: int) -> None:
        if max_chars < 1:
            raise ValueError("a chunk holds at least one character")
        self._max = max_chars

    def chunks(self, source: ClaimSource) -> list[Chunk]:
        text = source.text
        spans = self._pack(self._blocks(text))
        return [
            Chunk(source.ref(Span(start, end)), ordinal, text[start:end]) for ordinal, (start, end) in enumerate(spans)
        ]

    def _blocks(self, text: str) -> list[_Block]:
        """The runs of non-blank lines, each heading line starting a run of its own."""
        blocks: list[_Block] = []
        run: tuple[int, int, bool] | None = None  # start, end, begins with a heading
        position = 0
        for line in text.splitlines(keepends=True):
            line_start, position = position, position + len(line)
            heading = _HEADING.match(line) is not None
            if not line.strip() or heading:
                if run is not None:
                    blocks.extend(self._cut(text, *run))
                run = None
            if not line.strip():
                continue
            end = line_start + len(line.rstrip())
            run = (
                (run[0], end, run[2])
                if run is not None
                else (line_start + len(line) - len(line.lstrip()), end, heading)
            )
        if run is not None:
            blocks.extend(self._cut(text, *run))
        return blocks

    def _cut(self, text: str, start: int, end: int, heading: bool) -> list[_Block]:
        """The block, or when it is longer than the limit, pieces cut at the last whitespace within it."""
        pieces: list[_Block] = []
        while end - start > self._max:
            cut = max(text.rfind(" ", start, start + self._max), text.rfind("\n", start, start + self._max))
            if cut <= start:
                cut = start + self._max
            pieces.append(_Block(start, len(text[:cut].rstrip()), heading))
            heading = False
            start = cut
            while text[start].isspace():
                start += 1
        pieces.append(_Block(start, end, heading))
        return pieces

    def _pack(self, blocks: list[_Block]) -> list[tuple[int, int]]:
        packed: list[tuple[int, int]] = []
        current: tuple[int, int] | None = None
        for block in blocks:
            if current is not None and not block.heading and block.end - current[0] <= self._max:
                current = (current[0], block.end)
                continue
            if current is not None:
                packed.append(current)
            current = (block.start, block.end)
        if current is not None:
            packed.append(current)
        return packed
