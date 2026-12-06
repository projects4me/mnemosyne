"""A deterministic embedder for tests: the vector of a text is made of its word hashes, so texts that share words
are close and no model is loaded. It can be told to fail, to count what it embedded."""

import hashlib
import math
from collections.abc import Sequence

from app.adapters.base_embedder import EmbedderError
from app.domain.chunks import EMBEDDING_DIMENSIONS


class FakeEmbedder:
    model_name = "fake-embedder"

    def __init__(self, dimensions: int = EMBEDDING_DIMENSIONS, model_name: str | None = None) -> None:
        self.dimensions = dimensions
        if model_name is not None:
            self.model_name = model_name
        self.failing = False
        self.embedded: list[str] = []  # every document text embedded, in order

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if self.failing:
            raise EmbedderError("the fake embedder is told to fail")
        self.embedded.extend(texts)
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        if self.failing:
            raise EmbedderError("the fake embedder is told to fail")
        return self._vector(text)

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in text.lower().split():
            digest = hashlib.sha256(word.encode("utf-8")).digest()
            vector[int.from_bytes(digest[:4], "big") % self.dimensions] += 1.0
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]
