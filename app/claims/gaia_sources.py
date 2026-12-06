"""Which texts of a Gaia source row the claim extractor reads, and where their claims point (D-010, D-012).

An issue gives its subject and description, a comment its text and a doc its title, each under its own id. A doc's
body is its doc content row: the claims point at the doc (the content's parent) and its `plainText`, and the
content's `html`, when Gaia sent it, gives the structure (tables, code spans) offsets are mapped back from. A doc
content without a doc, and an empty field, give nothing.
"""

from app.claims.extractor import ClaimSource
from app.domain.claims import SourceType
from app.domain.sources import SourceRecord

# source row type -> (claim source type, the fields read as text)
_READ: dict[str, tuple[SourceType, tuple[str, ...]]] = {
    "issue": (SourceType.ISSUE, ("subject", "description")),
    "comment": (SourceType.COMMENT, ("comment",)),
    "doc": (SourceType.DOC, ("title",)),
}
DOC_BODY_FIELD = "plainText"


def claim_sources(record: SourceRecord) -> list[ClaimSource]:
    if record.type == "doccontent":
        text = record.fields.get(DOC_BODY_FIELD)
        if not text or not record.parent_id:
            return []
        html = record.fields.get("html") or None
        return [
            ClaimSource(
                SourceType.DOC, DOC_BODY_FIELD, text, html=html, gaia_id=record.parent_id, project_id=record.project_id
            )
        ]
    if record.type not in _READ:
        raise ValueError(f"{record.type!r} is not a Gaia source type")
    source_type, fields = _READ[record.type]
    return [
        ClaimSource(source_type, name, text, gaia_id=record.gaia_id, project_id=record.project_id)
        for name in fields
        if (text := record.fields.get(name))
    ]
