"""Which texts of a Gaia source row the claim extractor reads, and where their claims point."""

import pytest

from app.claims.gaia_sources import claim_sources
from app.domain.claims import SourceType
from app.domain.sources import SourceRecord


def test_an_issue_gives_its_non_empty_subject_and_description() -> None:
    record = SourceRecord("issue", "i1", "p1", None, {"subject": "S", "description": None})
    (source,) = claim_sources(record)
    assert (source.type, source.field, source.text, source.gaia_id, source.project_id) == (
        SourceType.ISSUE,
        "subject",
        "S",
        "i1",
        "p1",
    )


def test_a_doc_content_points_at_its_doc_and_one_without_a_doc_or_text_gives_nothing() -> None:
    fields = {"plainText": "body", "html": "<p>body</p>"}
    (source,) = claim_sources(SourceRecord("doccontent", "x1", "p1", "d1", fields))
    expected = (SourceType.DOC, "plainText", "d1", "<p>body</p>")
    assert (source.type, source.field, source.gaia_id, source.html) == expected
    assert claim_sources(SourceRecord("doccontent", "x1", "p1", None, fields)) == []
    assert claim_sources(SourceRecord("doccontent", "x1", "p1", "d1", {"plainText": ""})) == []


def test_an_unknown_source_type_is_refused() -> None:
    with pytest.raises(ValueError, match="not a Gaia source type"):
        claim_sources(SourceRecord("wiki", "w1", "p1", None, {}))
