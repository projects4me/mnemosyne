"""Use case: give the chunks that have no embedding one, a batch at a time.

Builds write chunks with the text indexed for keyword search and reuse the embedding of text that did not change;
this step embeds the rest. When the embedder fails the chunks stay without an embedding, keyword search keeps
working, and the next run tries again. Embeddings another model made are dropped first, so the vectors of one
column always come from one model.
"""

import logging
from collections.abc import Mapping, Sequence
from typing import Protocol

from app.adapters.base_embedder import Embedder, EmbedderError

logger = logging.getLogger(__name__)


class EmbeddingStore(Protocol):
    """The chunks as this step reads and fills them; ChunkStore is the Postgres implementation."""

    def invalidate_other_models(self, model_name: str) -> int: ...

    def unembedded(self, limit: int) -> list[tuple[int, str]]: ...

    def set_embeddings(self, model_name: str, vectors: Mapping[int, Sequence[float]]) -> None: ...


class ChunkEmbedding:
    def __init__(self, embedder: Embedder, batch_size: int = 32) -> None:
        if batch_size < 1:
            raise ValueError("a batch has at least one chunk")
        self._embedder = embedder
        self._batch_size = batch_size

    def run(self, store: EmbeddingStore, max_batches: int | None = None) -> int:
        """Embeds the chunks without an embedding, at most `max_batches` batches (all when None), and returns
        how many it did; stops at the first batch the embedder fails on (those chunks are tried again next run)
        or when a batch leaves the same chunks unembedded."""
        model = self._embedder.model_name
        store.invalidate_other_models(model)
        done = 0
        batches = 0
        previous: list[int] | None = None
        while (max_batches is None or batches < max_batches) and (batch := store.unembedded(self._batch_size)):
            ids = [chunk_id for chunk_id, _ in batch]
            if ids == previous:
                logger.warning("Embedding made no progress on %d chunk(s); stopped", len(ids))
                break
            previous = ids
            batches += 1
            try:
                vectors = self._embedder.embed_documents([text for _, text in batch])
                if len(vectors) != len(batch):
                    raise EmbedderError(f"{len(vectors)} vectors for {len(batch)} texts")
            except EmbedderError as error:
                logger.warning(
                    "Embedding %d chunk(s) failed, keyword search only until the next run: %s", len(batch), error
                )
                break
            store.set_embeddings(
                model, {chunk_id: vector for (chunk_id, _), vector in zip(batch, vectors, strict=True)}
            )
            done += len(batch)
        return done
