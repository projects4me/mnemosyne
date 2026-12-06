"""Claims (D-012): validation of sources and claims, the stable identity and the JSON round trip."""

from dataclasses import replace
from typing import Any

import pytest

from app.domain.claims import Claim, ClaimPredicate, SourceRef, SourceType
from app.serialisation.contract_json import SerialisationError, claim_from_json, claim_to_json, source_from_json

QUOTE = "Doc has title."


def doc_source(start: int = 10, **changes: Any) -> SourceRef:
    base = SourceRef(SourceType.DOC, "plainText", start, start + len(QUOTE), gaia_id="doc-1", project_id="agaia")
    return replace(base, **changes)


def has_field(source: SourceRef | None = None, quote: str = QUOTE) -> Claim:
    return Claim("model:Doc", ClaimPredicate.HAS_FIELD, {"field": "title"}, quote, source or doc_source())


@pytest.mark.parametrize(
    "changes",
    [
        {"gaia_id": None},
        {"project_id": None},
        {"path": "docs/x.md"},
        {"field": ""},
        {"offset_start": -1},
        {"offset_end": 10},
    ],
)
def test_a_gaia_source_must_be_complete_and_have_a_valid_range(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        doc_source(**changes)


def test_a_decision_source_has_a_path_and_no_gaia_ids() -> None:
    source = SourceRef(SourceType.DECISION, "text", 0, 5, path="decisions/D-012.md")
    assert source.record == "decisions/D-012.md"
    with pytest.raises(ValueError):
        SourceRef(SourceType.DECISION, "text", 0, 5, gaia_id="1", project_id="p")
    with pytest.raises(ValueError):
        SourceRef(SourceType.DECISION, "text", 0, 5)


@pytest.mark.parametrize(
    ("subject", "predicate", "value"),
    [
        ("field:Doc.title", ClaimPredicate.HAS_FIELD, {"field": "title"}),
        ("model:", ClaimPredicate.HAS_FIELD, {"field": "title"}),
        ("model:Doc", ClaimPredicate.HAS_FIELD, {"field": "title", "type": "varchar"}),
        ("model:Doc", ClaimPredicate.HAS_FIELD, {"field": ""}),
        ("model:Doc", ClaimPredicate.FIELD_TYPE, {"field": "title", "type": "varchar"}),
        ("field:Doc.name", ClaimPredicate.FIELD_TYPE, {"field": "title", "type": "varchar"}),
        ("field:.title", ClaimPredicate.FIELD_TYPE, {"field": "title", "type": "varchar"}),
        ("model:Doc", ClaimPredicate.ROLE_NAME, {"field": "createdAt"}),
    ],
)
def test_a_claim_with_a_wrong_subject_or_value_is_refused(
    subject: str, predicate: ClaimPredicate, value: dict[str, str]
) -> None:
    with pytest.raises(ValueError):
        Claim(subject, predicate, dict(value), QUOTE, doc_source())


def test_a_quote_is_as_long_as_its_offsets_and_at_most_300_characters() -> None:
    with pytest.raises(ValueError):
        has_field(quote="")
    with pytest.raises(ValueError):
        has_field(quote="Doc has title")
    long = "x" * 301
    with pytest.raises(ValueError):
        has_field(doc_source(0, offset_end=301), quote=long)


def test_the_identity_ignores_offsets_and_quote_but_not_statement_or_source() -> None:
    claim = has_field()
    moved = has_field(doc_source(40, offset_end=43), quote="Doc")
    assert claim.identity == moved.identity
    other_field = Claim("model:Doc", ClaimPredicate.HAS_FIELD, {"field": "owner"}, QUOTE, doc_source())
    other_doc = has_field(doc_source(gaia_id="doc-2"))
    other_record_field = has_field(doc_source(field="title"))
    assert len({claim.identity, other_field.identity, other_doc.identity, other_record_field.identity}) == 4


def test_the_identity_ignores_the_key_order_of_the_value() -> None:
    first = Claim(
        "model:Doc", ClaimPredicate.ROLE_NAME, {"role": "creator", "field": "createdUser"}, QUOTE, doc_source()
    )
    second = Claim(
        "model:Doc", ClaimPredicate.ROLE_NAME, {"field": "createdUser", "role": "creator"}, QUOTE, doc_source()
    )
    assert first.identity == second.identity


def test_claims_round_trip_through_json_for_every_source_type() -> None:
    sources = [
        doc_source(),
        doc_source(type=SourceType.ISSUE, field="description"),
        doc_source(type=SourceType.COMMENT, field="comment", gaia_id="3648:2"),
        SourceRef(SourceType.DECISION, "text", 10, 10 + len(QUOTE), path="decisions/D-012.md"),
    ]
    for source in sources:
        claim = has_field(source)
        assert claim_from_json(claim_to_json(claim)) == claim
    typed = Claim(
        "field:Doc.locked", ClaimPredicate.FIELD_TYPE, {"field": "locked", "type": "bool"}, QUOTE, doc_source()
    )
    assert claim_from_json(claim_to_json(typed)) == typed


def test_json_uses_camel_case_and_the_path_only_for_decisions() -> None:
    assert claim_to_json(has_field())["source"] == {
        "type": "doc",
        "id": "doc-1",
        "projectId": "agaia",
        "field": "plainText",
        "offsetStart": 10,
        "offsetEnd": 10 + len(QUOTE),
    }
    decision = SourceRef(SourceType.DECISION, "text", 0, 5, path="decisions/D-012.md")
    assert claim_to_json(has_field(decision, "Doc h"))["source"] == {
        "type": "decision",
        "path": "decisions/D-012.md",
        "field": "text",
        "offsetStart": 0,
        "offsetEnd": 5,
    }


@pytest.mark.parametrize(
    "mutate",
    [
        lambda data: data.pop("quote"),
        lambda data: data.update(predicate="has_method"),
        lambda data: data.update(value=["title"]),
        lambda data: data.update(value={"field": "title", "extra": "x"}),
        lambda data: data["source"].update(type="wiki"),
        lambda data: data["source"].pop("projectId"),
        lambda data: data["source"].update(offsetEnd="12"),
        lambda data: data.update(source="doc-1"),
    ],
)
def test_malformed_claim_json_fails_loudly(mutate: Any) -> None:
    data = claim_to_json(has_field())
    mutate(data)
    with pytest.raises(SerialisationError):
        claim_from_json(data)


def test_malformed_source_json_names_the_problem() -> None:
    with pytest.raises(SerialisationError, match="unknown type"):
        source_from_json({"type": "x"})
    with pytest.raises(SerialisationError, match="expected a JSON object"):
        source_from_json([])
