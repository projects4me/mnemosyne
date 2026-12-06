"""The embedder on fastembed (ONNX, CPU): the model comes from the settings, nomic-ai/nomic-embed-text-v1.5 by default.

The model is loaded on first use, not at start-up, and `fastembed` is an optional dependency (`pip install
".[embeddings]"`); without it, or when the model cannot be loaded or fails, the embedder raises EmbedderError.
Nomic models want a task prefix: `search_document: ` on chunks, `search_query: ` on queries.
"""

import importlib
from collections.abc import Callable, Iterable, Sequence
from typing import Any, Protocol

from app.adapters.base_embedder import EmbedderError
from app.domain.chunks import EMBEDDING_DIMENSIONS

DOCUMENT_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "


class TextModel(Protocol):
    """The part of fastembed's TextEmbedding that is used."""

    def embed(self, documents: list[str]) -> Iterable[Any]: ...


ModelLoader = Callable[[str], TextModel]


def load_fastembed_model(name: str) -> TextModel:
    try:
        module = importlib.import_module("fastembed")
    except ImportError as error:
        raise EmbedderError("fastembed is not installed (pip install '.[embeddings]')") from error
    model: TextModel = module.TextEmbedding(model_name=name)
    return model


class FastEmbedEmbedder:
    def __init__(
        self,
        model_name: str,
        load: ModelLoader = load_fastembed_model,
        dimensions: int = EMBEDDING_DIMENSIONS,
        document_prefix: str = DOCUMENT_PREFIX,
        query_prefix: str = QUERY_PREFIX,
    ) -> None:
        self.model_name = model_name
        self.dimensions = dimensions
        self._load = load
        self._document_prefix = document_prefix
        self._query_prefix = query_prefix
        self._model: TextModel | None = None

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embed([self._document_prefix + text for text in texts])

    def embed_query(self, text: str) -> list[float]:
        return self._embed([self._query_prefix + text])[0]

    def _embed(self, prefixed: list[str]) -> list[list[float]]:
        try:
            if self._model is None:
                self._model = self._load(self.model_name)
            vectors = [[float(value) for value in vector] for vector in self._model.embed(prefixed)]
        except EmbedderError:
            raise
        except Exception as error:  # a model that cannot be fetched or run: the cause is not one the caller handles
            raise EmbedderError(f"{type(error).__name__}: {error}") from error
        if len(vectors) != len(prefixed) or any(len(vector) != self.dimensions for vector in vectors):
            raise EmbedderError(f"{self.model_name} did not give {self.dimensions}-dimension vectors for each text")
        return vectors
