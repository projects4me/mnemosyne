"""What the claim rules say before it is tied to its source, and the names they recognise."""

import re
from dataclasses import dataclass

from app.domain.claims import ClaimPredicate

MODEL_NAME = re.compile(r"[A-Z][A-Za-z0-9_]*")
FIELD_NAME = re.compile(r"[a-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class Statement:
    """What a sentence or a table row says, before it is tied to its source."""

    model: str
    predicate: ClaimPredicate
    value: dict[str, str]
