"""Builds the claim extraction from the settings: the rule-based claim extractor with the field-role lexicon, and the
Gaia claim builder that uses it."""

from collections.abc import Iterable

from app.adapters.base_embedder import Embedder
from app.adapters.fastembed_embedder import FastEmbedEmbedder
from app.chunks.chunker import Chunker
from app.claims.extractor import ClaimExtractor, ExtractorFor
from app.config import Settings
from app.conventions.roles import load_lexicon
from app.services.chunk_embedding import ChunkEmbedding
from app.services.claim_build import GaiaClaimBuilder


def build_extractor_for() -> ExtractorFor:
    lexicon = load_lexicon()

    def extractor_for(known_models: Iterable[str]) -> ClaimExtractor:
        return ClaimExtractor(known_models, lexicon)

    return extractor_for


def build_chunker(settings: Settings) -> Chunker:
    return Chunker(settings.chunk_max_chars)


def build_claim_builder(settings: Settings) -> GaiaClaimBuilder:
    return GaiaClaimBuilder(build_extractor_for(), build_chunker(settings).chunks)


def build_embedder(settings: Settings) -> Embedder | None:
    """The configured embedding model, loaded on first use; None when embeddings are turned off."""
    if settings.embedder == "off":
        return None
    return FastEmbedEmbedder(settings.embedding_model)


def build_chunk_embedding(settings: Settings) -> ChunkEmbedding | None:
    embedder = build_embedder(settings)
    return None if embedder is None else ChunkEmbedding(embedder, settings.embedding_batch_size)
