"""Chunks: the pieces of a source text that search indexes, by keyword and by meaning (decision D-012's sources).

A chunk is a slice of one field of one record (a Gaia record or a decision record file); its source reference says
where, with offsets in code points of the field's text, so an answer can point back at the text.
"""

import hashlib
from dataclasses import dataclass

from app.domain.claims import SourceRef

EMBEDDING_DIMENSIONS = 768


@dataclass(frozen=True)
class Chunk:
    source: SourceRef  # the field and the [start, end) slice of its text this chunk is
    ordinal: int  # 0-based position among the chunks of the field
    text: str

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("a chunk has text")
        if self.ordinal < 0:
            raise ValueError("a chunk's ordinal is not negative")
        if len(self.text) != self.source.offset_end - self.source.offset_start:
            raise ValueError("the text is the slice between the offsets, so it is as long as they are apart")

    @property
    def content_hash(self) -> str:
        """Same text, same hash: a chunk whose text did not change keeps its embedding."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()
