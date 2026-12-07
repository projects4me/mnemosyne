"""The pure parts of search: the snippet and reciprocal rank fusion."""

from app.repositories.search_store import Candidate
from app.services.search_service import RRF_K, SNIPPET_CHARS, fuse, snippet_of


def cand(record_id: str, text: str = "t") -> Candidate:
    return Candidate("issue", record_id, "p1", "description", text)


def test_a_snippet_is_plain_text_of_at_most_the_limit() -> None:
    assert snippet_of("<p>A &amp; B</p>\n\n<b>c</b>") == "A & B c"
    long = snippet_of("word " * 200)
    assert len(long) == SNIPPET_CHARS and long.endswith("…")
    assert snippet_of("x" * SNIPPET_CHARS) == "x" * SNIPPET_CHARS


def test_fusion_adds_reciprocal_ranks_and_shows_the_first_lists_chunk() -> None:
    fused = fuse([cand("a", "kw"), cand("b")], [cand("b", "vec"), cand("c")])
    assert [(c.source_id, round(score, 6)) for c, score in fused] == [
        ("b", round(1 / (RRF_K + 2) + 1 / (RRF_K + 1), 6)),
        ("a", round(1 / (RRF_K + 1), 6)),
        ("c", round(1 / (RRF_K + 2), 6)),
    ]
    assert fused[0][0].text == "t"  # b's chunk from the keyword list


def test_fusion_of_nothing_is_nothing() -> None:
    assert fuse([], []) == []
