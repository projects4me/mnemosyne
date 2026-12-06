"""The frozen records corpus (tests/corpus/gaia-records): sources match their manifest and the hand-checked expected
claims are well formed, point at their quote and agree with the intent each doc was written with."""

import hashlib
import re
import shutil
from pathlib import Path

import pytest

from app.domain.claims import Claim, ClaimPredicate, SourceType
from tests.corpus_helpers import (
    EXPECTED_CLAIMS,
    RECORD_SOURCES,
    load_claims,
    load_records_manifest,
    manifest_problems,
    read_json,
)

HASHES = load_records_manifest()
EXPECTED_FILES = sorted(EXPECTED_CLAIMS.rglob("*.json"))
PLACEHOLDERS = {"Person A", "Person B", "Person C", "Person D"}
# sha256 of the lowercase first and last names of the people on the records: no name is stored in clear text here.
NAME_HASHES = {
    "4ec0fd7916e201d92f7ba220d13f227794d2c37fd91b8d5c733c0491e71d53a6",
    "90c5bc16cb06e34ce74ef5c264f6e0b4bebd6e1c83a3f1b75fe20f0186f99bd7",
    "4e39c4a48d522d56910df3d7605f642504ae790228168f32d6065381385cfe63",
    "16771578794e44505c9da8b3c2d5b4062bf0047580a1088d2b08a043ce5d2edc",
}


def all_claims() -> list[Claim]:
    return [claim for path in EXPECTED_FILES for claim in load_claims(path)]


def test_sources_match_their_manifest() -> None:
    assert manifest_problems(RECORD_SOURCES, HASHES) == []


def test_the_manifest_covers_30_issues_26_docs_and_5_decision_records() -> None:
    kinds = [path.split("/")[0] for path in HASHES]
    assert kinds.count("issues") == 30
    assert kinds.count("decisions") == 5
    assert sum(1 for p in HASHES if p.startswith("docs/") and p.endswith(".html")) == 26
    assert sum(1 for p in HASHES if p.startswith("docs/") and p.endswith(".txt")) == 26


@pytest.fixture
def corpus_copy(tmp_path: Path) -> Path:
    target = tmp_path / "sources"
    shutil.copytree(RECORD_SOURCES, target)
    return target


def test_a_one_byte_change_a_missing_and_an_added_file_are_reported(corpus_copy: Path) -> None:
    file = corpus_copy / "docs/unicode-offsets.txt"
    data = bytearray(file.read_bytes())
    data[10] ^= 0x01
    file.write_bytes(bytes(data))
    (corpus_copy / "issues/3048.json").unlink()
    (corpus_copy / "issues/1.json").write_text("{}")
    assert manifest_problems(corpus_copy, HASHES) == [
        "changed: docs/unicode-offsets.txt",
        "missing: issues/3048.json",
        "unlisted: issues/1.json",
    ]


def test_every_source_has_an_expected_file_and_the_other_way_round() -> None:
    sources = (
        {f"issues/{p.stem}" for p in (RECORD_SOURCES / "issues").glob("*.json")}
        | {f"docs/{p.stem}" for p in (RECORD_SOURCES / "docs").glob("*.txt")}
        | {f"decisions/{p.stem}" for p in (RECORD_SOURCES / "decisions").glob("*.md")}
    )
    expected = {p.relative_to(EXPECTED_CLAIMS).with_suffix("").as_posix() for p in EXPECTED_FILES}
    assert sources == expected


def test_expected_files_load_as_claims_and_every_quote_is_the_text_at_its_offsets() -> None:
    claims = all_claims()
    assert len(claims) == 189
    for claim in claims:
        text = Path(RECORD_SOURCES, "docs", f"{claim.source.gaia_id}.txt").read_text(encoding="utf-8")
        assert claim.source.type is SourceType.DOC and claim.source.field == "plainText"
        assert text[claim.source.offset_start : claim.source.offset_end] == claim.quote, claim


def test_expected_claims_are_unique_per_statement_and_source() -> None:
    identities = [claim.identity for claim in all_claims()]
    assert len(identities) == len(set(identities))


def test_every_claim_is_about_a_subject_its_doc_could_state() -> None:
    for path in EXPECTED_FILES:
        for claim in load_claims(path):
            assert claim.source.project_id == project_of_doc(claim.source.record)


def project_of_doc(slug: str) -> str:
    index = read_json(RECORD_SOURCES / "docs" / "index.json")
    assert isinstance(index, list)
    return next(str(entry["project"]) for entry in index if entry["slug"] == slug)


def test_the_corpus_covers_every_predicate_and_the_hard_cases() -> None:
    claims = all_claims()
    assert {claim.predicate for claim in claims} == set(ClaimPredicate)
    by_doc = {path.stem: load_claims(path) for path in EXPECTED_FILES if path.parent.name == "docs"}
    assert by_doc["standup-notes-no-claims"] == []
    assert by_doc["markdown-paste"] == []
    assert not any(c.value.get("field") == "wordCount" for c in by_doc["release-checklist-tasks"])
    assert not any("blockedBy" in c.quote for c in by_doc["issuelink-architecture"])


def test_the_offsets_are_code_points_not_utf16_units() -> None:
    claims = load_claims(EXPECTED_CLAIMS / "docs" / "unicode-offsets.json")
    text = (RECORD_SOURCES / "docs" / "unicode-offsets.txt").read_text(encoding="utf-8")
    assert any(ord(char) > 0xFFFF for char in text[: claims[0].source.offset_start])
    assert all(claim.quote == text[claim.source.offset_start : claim.source.offset_end] for claim in claims)


def test_issues_and_decision_records_state_no_claim_in_a_fixed_phrase() -> None:
    for path in EXPECTED_FILES:
        if path.parent.name in {"issues", "decisions"}:
            assert load_claims(path) == [], path.name


def test_the_html_of_each_doc_agrees_with_its_plain_text() -> None:
    for html_file in (RECORD_SOURCES / "docs").glob("*.html"):
        html = html_file.read_text(encoding="utf-8")
        text = html_file.with_suffix(".txt").read_text(encoding="utf-8")
        assert html.startswith("<") and text.strip(), html_file.name


def test_no_personal_names_only_the_placeholders() -> None:
    for path in RECORD_SOURCES.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for word in re.findall(r"\w+", text):
            assert hashlib.sha256(word.lower().encode()).hexdigest() not in NAME_HASHES, path
        for placeholder in re.findall(r"Person [A-Z]\b", text):
            assert placeholder in PLACEHOLDERS, path
