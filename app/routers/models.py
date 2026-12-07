"""Response models shared by the routers: camelCase JSON, evidence and the index entry (docs/contract.md)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from app.services.index_freshness import GaiaIndexInfo, IndexInfo


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class EvidenceModel(CamelModel):
    repository: str
    commit: str
    path: str
    line_start: int
    line_end: int


class IndexModel(CamelModel):
    repository: str
    indexed_at: datetime
    indexed_commit: str
    stale: bool
    reasons: list[str]


def index_model(entry: IndexInfo) -> IndexModel:
    return IndexModel(
        repository=entry.repository,
        indexed_at=entry.indexed_at,
        indexed_commit=entry.indexed_commit,
        stale=entry.stale,
        reasons=[reason.value for reason in entry.reasons],
    )


class GaiaIndexModel(CamelModel):
    source: Literal["gaia"]
    indexed_at: datetime
    stale: bool
    reasons: list[str]


def gaia_index_model(gaia: GaiaIndexInfo) -> GaiaIndexModel:
    return GaiaIndexModel(
        source="gaia", indexed_at=gaia.indexed_at, stale=gaia.stale, reasons=[reason.value for reason in gaia.reasons]
    )
