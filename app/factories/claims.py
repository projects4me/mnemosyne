"""Builds the claim extraction from the settings: the rule-based claim extractor with the field-role lexicon, and the
Gaia claim builder that uses it."""

from collections.abc import Iterable

from app.claims.extractor import ClaimExtractor, ExtractorFor
from app.conventions.roles import load_lexicon
from app.services.claim_build import GaiaClaimBuilder


def build_extractor_for() -> ExtractorFor:
    lexicon = load_lexicon()

    def extractor_for(known_models: Iterable[str]) -> ClaimExtractor:
        return ClaimExtractor(known_models, lexicon)

    return extractor_for


def build_claim_builder() -> GaiaClaimBuilder:
    return GaiaClaimBuilder(build_extractor_for())
