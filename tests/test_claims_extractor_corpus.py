"""The claim extractor on the frozen records corpus (tests/corpus/gaia-records): it gives exactly the hand-checked
claims, so precision and recall are both 100%, and the real issues and decision records give none."""

import json
from pathlib import Path

import pytest

from app.claims.extractor import ClaimExtractor, ClaimSource, Extraction
from app.conventions.roles import load_lexicon
from app.domain.claims import SourceType
from app.serialisation.contract_json import claim_to_json
from tests.corpus_helpers import EXPECTED_CLAIMS, RECORD_SOURCES, SOURCES, read_json

KNOWN_MODELS = sorted(path.stem for path in (SOURCES / "app/metadata/model").glob("*.php"))
EXTRACTOR = ClaimExtractor(KNOWN_MODELS, load_lexicon())
DOCS = read_json(RECORD_SOURCES / "docs" / "index.json")
assert isinstance(DOCS, list)
ISSUES = sorted((RECORD_SOURCES / "issues").glob("*.json"))
DECISIONS = sorted((RECORD_SOURCES / "decisions").glob("*.md"))


def keyed(claims: list[dict[str, object]]) -> set[str]:
    return {json.dumps(claim, sort_keys=True, ensure_ascii=False) for claim in claims}


def extract_doc(slug: str, project: str) -> Extraction:
    folder = RECORD_SOURCES / "docs"
    return EXTRACTOR.extract(
        ClaimSource(
            SourceType.DOC,
            "plainText",
            (folder / f"{slug}.txt").read_text(encoding="utf-8"),
            html=(folder / f"{slug}.html").read_text(encoding="utf-8"),
            gaia_id=slug,
            project_id=project,
        )
    )


@pytest.mark.parametrize("doc", DOCS, ids=lambda doc: str(doc["slug"]))
def test_each_doc_gives_exactly_its_hand_checked_claims(doc: dict[str, str]) -> None:
    extraction = extract_doc(doc["slug"], doc["project"])
    expected = read_json(EXPECTED_CLAIMS / "docs" / f"{doc['slug']}.json")
    assert isinstance(expected, list)
    got = keyed([claim_to_json(claim) for claim in extraction.claims])
    assert sorted(got - keyed(expected)) == [], "false claims (precision)"
    assert sorted(keyed(expected) - got) == [], "missed claims (recall)"
    assert len(extraction.claims) == len(expected)
    assert extraction.diagnostics == ()


def test_precision_and_recall_over_the_corpus_are_both_100_percent() -> None:
    got = expected = 0
    for doc in DOCS:
        got += len(extract_doc(doc["slug"], doc["project"]).claims)
        claims = read_json(EXPECTED_CLAIMS / "docs" / f"{doc['slug']}.json")
        assert isinstance(claims, list)
        expected += len(claims)
    assert got == expected == 189


def issue_sources(path: Path) -> list[ClaimSource]:
    record = read_json(path)
    assert isinstance(record, dict)
    project = str(record["project"])
    sources = [
        ClaimSource(SourceType.ISSUE, name, record[name], gaia_id=path.stem, project_id=project)
        for name in ("subject", "description")
        if record.get(name)
    ]
    sources += [
        ClaimSource(SourceType.COMMENT, "comment", comment, gaia_id=f"{path.stem}:{k}", project_id=project)
        for k, comment in enumerate(record["comments"], start=1)
        if comment
    ]
    return sources


@pytest.mark.parametrize("path", ISSUES, ids=lambda path: path.stem)
def test_real_issues_and_their_comments_state_no_claim(path: Path) -> None:
    for source in issue_sources(path):
        assert EXTRACTOR.extract(source).claims == (), source.gaia_id


@pytest.mark.parametrize("path", DECISIONS, ids=lambda path: path.stem)
def test_decision_records_state_no_claim(path: Path) -> None:
    source = ClaimSource(
        SourceType.DECISION, "body", path.read_text(encoding="utf-8"), path=f"docs/architecture/{path.name}"
    )
    extraction = EXTRACTOR.extract(source)
    assert extraction.claims == ()
    assert extraction.diagnostics == ()


def test_the_same_text_always_gives_the_same_claims() -> None:
    first = extract_doc("issue-model-reference", "agaia")
    second = extract_doc("issue-model-reference", "agaia")
    assert [claim_to_json(c) for c in first.claims] == [claim_to_json(c) for c in second.claims]
