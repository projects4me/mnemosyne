"""The interface to a text embedding model, the gateway search embeds chunks and queries through."""

from collections.abc import Sequence
from typing import Protocol


class EmbedderError(Exception):
    """The model could not be loaded or did not answer; chunks keep their keyword search and are retried later."""


class Embedder(Protocol):
    """Turns text into vectors of a fixed length. Documents and queries are embedded differently, as retrieval
    models expect (a model's prefixes); both give vectors of `dimensions` floats."""

    @property
    def model_name(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...
