"""Chunking, the embedders and the embedding step, without a database or a model."""

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import pytest

from app.adapters.base_embedder import EmbedderError
from app.adapters.fake_embedder import FakeEmbedder
from app.adapters.fastembed_embedder import DOCUMENT_PREFIX, QUERY_PREFIX, FastEmbedEmbedder, load_fastembed_model
from app.chunks.chunker import Chunker
from app.claims.extractor import ClaimSource
from app.domain.chunks import Chunk
from app.domain.claims import SourceRef, SourceType
from app.services.chunk_embedding import ChunkEmbedding


def chunk_texts(text: str, max_chars: int = 100) -> list[str]:
    source = ClaimSource(SourceType.ISSUE, "description", text, gaia_id="i1", project_id="p1")
    chunks = Chunker(max_chars).chunks(source)
    for chunk in chunks:  # the offsets always point at the chunk's text
        assert text[chunk.source.offset_start : chunk.source.offset_end] == chunk.text
    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))
    return [chunk.text for chunk in chunks]


def test_paragraphs_are_packed_up_to_the_limit() -> None:
    assert chunk_texts("one\n\ntwo\n\nthree", 10) == ["one\n\ntwo", "three"]
    assert chunk_texts("one\n\ntwo\n\nthree", 100) == ["one\n\ntwo\n\nthree"]


def test_a_heading_starts_a_new_chunk_and_keeps_its_paragraph() -> None:
    text = "intro\n\n# Fields\n\nthe fields\n## More\nmore text"
    assert chunk_texts(text) == ["intro", "# Fields\n\nthe fields", "## More\nmore text"]


def test_a_block_longer_than_the_limit_is_cut_at_whitespace_and_then_anywhere() -> None:
    assert chunk_texts("aaa bbb ccc ddd", 7) == ["aaa bbb", "ccc ddd"]
    assert chunk_texts("x" * 25, 10) == ["x" * 10, "x" * 10, "x" * 5]


def test_blank_text_and_surrounding_whitespace_give_no_empty_chunks() -> None:
    assert chunk_texts("") == []
    assert chunk_texts(" \n\n \n") == []
    assert chunk_texts("\n\n  hello  \n\n") == ["hello"]


def test_offsets_count_code_points() -> None:
    assert chunk_texts("é😀 first\n\n😀 second", 12) == ["é😀 first", "😀 second"]


def test_the_limit_must_be_positive() -> None:
    with pytest.raises(ValueError):
        Chunker(0)


def test_a_chunk_is_checked() -> None:
    source = SourceRef(SourceType.ISSUE, "description", 0, 3, "i1", "p1")
    assert Chunk(source, 0, "abc").content_hash == Chunk(source, 5, "abc").content_hash
    for bad in (Chunk.__call__,):
        with pytest.raises(ValueError):
            bad(source, -1, "abc")
        with pytest.raises(ValueError):
            bad(source, 0, "  ")
        with pytest.raises(ValueError):
            bad(source, 0, "abcd")


def test_the_fake_embedder_is_deterministic_and_close_for_shared_words() -> None:
    fake = FakeEmbedder()
    [a, b, c] = fake.embed_documents(["vote deleted field", "vote deleted flag", "unrelated words only"])
    assert fake.embed_query("vote deleted field") == a
    assert len(a) == fake.dimensions == 768
    assert math.isclose(sum(x * x for x in a), 1.0)

    def dot(x: list[float], y: list[float]) -> float:
        return sum(i * j for i, j in zip(x, y, strict=True))

    assert dot(a, b) > dot(a, c)
    fake.failing = True
    with pytest.raises(EmbedderError):
        fake.embed_documents(["x"])
    with pytest.raises(EmbedderError):
        fake.embed_query("x")


class StubModel:
    def __init__(self, size: int = 768, short: bool = False) -> None:
        self.seen: list[list[str]] = []
        self._size, self._short = size, short

    def embed(self, documents: list[str]) -> Iterable[Any]:
        self.seen.append(documents)
        return [[0.5] * self._size for _ in documents[: len(documents) - 1 if self._short else None]]


def test_fastembed_prefixes_texts_and_loads_the_model_once() -> None:
    model, loads = StubModel(), []

    def load(name: str) -> StubModel:
        loads.append(name)
        return model

    embedder = FastEmbedEmbedder("some/model", load)
    assert len(embedder.embed_documents(["a", "b"])) == 2
    assert len(embedder.embed_query("q")) == 768
    assert model.seen == [[DOCUMENT_PREFIX + "a", DOCUMENT_PREFIX + "b"], [QUERY_PREFIX + "q"]]
    assert loads == ["some/model"]
    assert embedder.model_name == "some/model"


@pytest.mark.parametrize("model", [StubModel(size=3), StubModel(short=True)])
def test_fastembed_rejects_vectors_of_the_wrong_shape(model: StubModel) -> None:
    with pytest.raises(EmbedderError):
        FastEmbedEmbedder("m", lambda name: model).embed_documents(["a", "b"])


def test_fastembed_turns_any_model_failure_into_an_embedder_error() -> None:
    def broken(name: str) -> StubModel:
        raise OSError("no network")

    with pytest.raises(EmbedderError, match="OSError: no network"):
        FastEmbedEmbedder("m", broken).embed_query("q")


def test_without_fastembed_installed_the_default_loader_says_so() -> None:
    with pytest.raises(EmbedderError, match="fastembed"):
        load_fastembed_model("m")


class MemoryStore:
    def __init__(self, texts: Sequence[str]) -> None:
        self.todo = dict(enumerate(texts))
        self.vectors: dict[int, Sequence[float]] = {}
        self.models: list[str] = []

    def invalidate_other_models(self, model_name: str) -> int:
        self.models.append(model_name)
        return 0

    def unembedded(self, limit: int) -> list[tuple[int, str]]:
        return [(i, t) for i, t in self.todo.items() if i not in self.vectors][:limit]

    def set_embeddings(self, model_name: str, vectors: Mapping[int, Sequence[float]]) -> None:
        self.vectors.update(vectors)


def test_the_embedding_step_embeds_everything_in_batches() -> None:
    store, fake = MemoryStore(["a", "b", "c", "d", "e"]), FakeEmbedder()
    assert ChunkEmbedding(fake, batch_size=2).run(store) == 5
    assert len(store.vectors) == 5
    assert store.models == [fake.model_name]
    assert ChunkEmbedding(fake, batch_size=2).run(store) == 0


def test_an_embedder_failure_stops_the_step_without_raising() -> None:
    store, fake = MemoryStore(["a", "b"]), FakeEmbedder()
    fake.failing = True
    assert ChunkEmbedding(fake).run(store) == 0
    assert store.vectors == {}


def test_a_short_answer_is_a_failure() -> None:
    class Short(FakeEmbedder):
        def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            return super().embed_documents(texts)[:-1]

    store = MemoryStore(["a", "b"])
    assert ChunkEmbedding(Short()).run(store) == 0
    with pytest.raises(ValueError):
        ChunkEmbedding(FakeEmbedder(), batch_size=0)
