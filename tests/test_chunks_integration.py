"""Chunks against real Postgres: they follow the source changes and deletions like the claims do, incremental equals
full, unchanged text is not embedded twice, an embedder failure leaves keyword search working and the next run retries,
and decision records are chunked by the fact build."""

from collections.abc import Iterable
from pathlib import Path

import pytest
from sqlalchemy import Connection, func, select, text

from app.adapters.fake_embedder import FakeEmbedder
from app.domain.chunks import Chunk
from app.domain.claims import SourceRef, SourceType
from app.domain.sources import RecordKey
from app.repositories.chunk_store import ChunkStore, chunks
from app.services.chunk_embedding import ChunkEmbedding
from tests.build_helpers import BuildBench
from tests.claim_helpers import ClaimBench
from tests.git_helpers import Origin

T0 = "2026-12-02 10:00:00"
T1 = "2026-12-02 11:00:00"


def texts(found: Iterable[Chunk]) -> set[tuple[str | None, str, str]]:
    return {(chunk.source.gaia_id, chunk.source.field, chunk.text) for chunk in found}


@pytest.fixture
def bench(db_connection: Connection) -> ClaimBench:
    bench = ClaimBench.create(db_connection)
    bench.gaia.enable("p1")
    bench.gaia.enable("p2")
    return bench


def issue_chunk(text_: str, ordinal: int = 0) -> Chunk:
    return Chunk(SourceRef(SourceType.ISSUE, "description", 0, len(text_), "i1", "p1"), ordinal, text_)


async def test_chunks_follow_the_sources_through_changes_and_deletions(bench: ClaimBench) -> None:
    gaia = bench.gaia
    gaia.put("issue", "i1", T0, subject="Votes", description="First paragraph.\n\nSecond paragraph.")
    gaia.put("comment", "c1", T0, project=None, parent="i1", comment="A comment.")
    gaia.put("doc", "d1", T0, project="p2", title="Doc title")
    gaia.put("doccontent", "x1", T0, project="p2", parent="d1", plainText="# Body\n\nDoc text.")
    await bench.sync()
    bench.incremental()
    assert texts(bench.chunks.gaia_chunks()) == {
        ("i1", "subject", "Votes"),
        ("i1", "description", "First paragraph.\n\nSecond paragraph."),
        ("c1", "comment", "A comment."),
        ("d1", "title", "Doc title"),
        ("d1", "plainText", "# Body\n\nDoc text."),
    }

    gaia.put("issue", "i1", T1, subject="Votes", description="Changed.")
    gaia.put("comment", "c1", T1, project=None, parent="i1", deleted=True)
    gaia.enable("p2", enabled=False)
    await bench.sync()
    bench.incremental()

    assert texts(bench.chunks.gaia_chunks()) == {("i1", "subject", "Votes"), ("i1", "description", "Changed.")}
    assert bench.chunks.gaia_chunks() == _full_rebuild_chunks(bench)


def _full_rebuild_chunks(bench: ClaimBench) -> list[Chunk]:
    savepoint = bench.connection.begin_nested()
    try:
        assert bench.full().error is None
        return bench.chunks.gaia_chunks()
    finally:
        savepoint.rollback()


async def test_a_full_build_drops_the_chunks_of_sources_that_are_gone_and_keeps_embeddings(bench: ClaimBench) -> None:
    bench.gaia.put("issue", "i1", T0, subject="Keep", description="Stays the same.")
    bench.gaia.put("issue", "i2", T0, subject="Go", description="Will go.")
    await bench.sync()
    bench.incremental()
    fake = FakeEmbedder()
    ChunkEmbedding(fake).run(bench.chunks)
    embedded = len(fake.embedded)
    assert embedded == 4

    bench.connection.execute(text("DELETE FROM gaia_sources WHERE gaia_id = 'i2'"))
    bench.full()

    assert {chunk.source.gaia_id for chunk in bench.chunks.gaia_chunks()} == {"i1"}
    assert bench.chunks.unembedded(10) == []  # the full build kept the embeddings of unchanged text
    ChunkEmbedding(fake).run(bench.chunks)
    assert len(fake.embedded) == embedded


async def test_unchanged_text_is_not_embedded_again_and_changed_text_is(bench: ClaimBench) -> None:
    bench.gaia.put("issue", "i1", T0, subject="Title", description="Stays the same.")
    await bench.sync()
    bench.incremental()
    fake = FakeEmbedder()
    assert ChunkEmbedding(fake).run(bench.chunks) == 2

    bench.gaia.put("issue", "i1", T1, subject="Title", description="Now different.")
    await bench.sync()
    bench.incremental()
    assert ChunkEmbedding(fake).run(bench.chunks) == 1
    assert fake.embedded == ["Title", "Stays the same.", "Now different."]
    assert bench.chunks.embedding_count() == 2


async def test_the_same_text_in_another_record_reuses_the_embedding(bench: ClaimBench) -> None:
    bench.gaia.put("issue", "i1", T0, subject="Same", description="Different one.")
    await bench.sync()
    bench.incremental()
    fake = FakeEmbedder()
    ChunkEmbedding(fake).run(bench.chunks)

    bench.gaia.put("issue", "i2", T1, subject="Same", description="Different two.")
    await bench.sync()
    bench.incremental()

    assert [text_ for _, text_ in bench.chunks.unembedded(10)] == ["Different two."]


async def test_an_embedder_failure_keeps_keyword_search_and_the_next_run_retries(bench: ClaimBench) -> None:
    bench.gaia.put("issue", "i1", T0, subject="Title", description="Votes can be deleted.")
    await bench.sync()
    bench.incremental()
    fake = FakeEmbedder()
    fake.failing = True

    assert ChunkEmbedding(fake).run(bench.chunks) == 0

    found = (
        bench.connection.execute(
            select(chunks.c.text).where(chunks.c.tsv.op("@@")(func.plainto_tsquery("english", "deleting votes")))
        )
        .scalars()
        .all()
    )
    assert found == ["Votes can be deleted."]
    assert bench.chunks.embedding_count() == 0

    fake.failing = False
    assert ChunkEmbedding(fake).run(bench.chunks) == 2
    assert bench.chunks.embedding_count() == 2


def test_embeddings_are_stored_as_vectors_and_found_by_distance(db_connection: Connection) -> None:
    store, fake = ChunkStore(db_connection), FakeEmbedder()
    store.replace_record_chunks(RecordKey("issue", "i1"), [issue_chunk("vote deleted flag", 0)])
    store.replace_record_chunks(RecordKey("comment", "c1"), [issue_chunk("unrelated words only", 0)][:0])
    ChunkEmbedding(fake).run(store)
    near = db_connection.execute(
        select(chunks.c.text)
        .where(chunks.c.embedding.is_not(None))
        .order_by(chunks.c.embedding.op("<=>")(fake.embed_query("vote deleted")))
        .limit(1)
    ).scalar_one()
    assert near == "vote deleted flag"


def test_a_change_of_model_drops_the_embeddings_the_other_model_made(db_connection: Connection) -> None:
    store = ChunkStore(db_connection)
    store.replace_record_chunks(RecordKey("issue", "i1"), [issue_chunk("some text")])
    ChunkEmbedding(FakeEmbedder(model_name="model-a")).run(store)
    assert store.embedding_count() == 1

    other = FakeEmbedder(model_name="model-b")
    ChunkEmbedding(other).run(store)

    assert store.embedding_count() == 1
    assert other.embedded == ["some text"]


def test_a_store_keeps_each_kind_of_owner_to_its_own_chunks(db_connection: Connection) -> None:
    store = ChunkStore(db_connection)
    decision = Chunk(SourceRef(SourceType.DECISION, "body", 0, 4, path="docs/d.md"), 0, "text")
    with pytest.raises(ValueError):
        store.replace_record_chunks(RecordKey("issue", "i1"), [decision])
    with pytest.raises(ValueError):
        store.replace_repository_chunks("repo-1", [issue_chunk("text")])
    store.replace_repository_chunks("repo-1", [decision])
    store.replace_repository_chunks("repo-2", [decision])
    store.replace_repository_chunks("repo-1", [])
    assert store.repository_chunks("repo-1") == []
    assert store.repository_chunks("repo-2") == [decision]


@pytest.fixture
def build_bench(db_connection: Connection, tmp_path: Path) -> BuildBench:
    origin = Origin(tmp_path / "origin")
    (origin.path / "docs/architecture").mkdir(parents=True)
    (origin.path / "docs/architecture/decisions.md").write_text(
        "# Decisions\n\nIntro text.\n\n## D-001\n\nWe decided something.\n", encoding="utf-8"
    )
    origin.commit("first")
    return BuildBench.create(db_connection, origin, tmp_path / "data", "repo-1")


def test_decision_records_are_chunked_by_the_fact_build_and_follow_the_file(build_bench: BuildBench) -> None:
    build_bench.poll()
    build_bench.incremental()
    store = ChunkStore(build_bench.connection)
    first = store.repository_chunks("repo-1")
    assert [chunk.text for chunk in first] == ["# Decisions\n\nIntro text.", "## D-001\n\nWe decided something."]
    assert {chunk.source.path for chunk in first} == {"docs/architecture/decisions.md"}

    (build_bench.origin.path / "docs/architecture/decisions.md").write_text(
        "# Decisions\n\nOnly this.\n", encoding="utf-8"
    )
    build_bench.origin.commit("shorter")
    build_bench.poll()
    build_bench.incremental()
    assert [chunk.text for chunk in store.repository_chunks("repo-1")] == ["# Decisions\n\nOnly this."]

    build_bench.origin.remove("docs/architecture/decisions.md")
    build_bench.origin.commit("gone")
    build_bench.poll()
    build_bench.incremental()
    assert store.repository_chunks("repo-1") == []
