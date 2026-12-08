"""GET /search: the Gaia sources the caller sees, by keyword and by meaning (docs/contract.md)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, FastAPI, Query, Request
from sqlalchemy.exc import SQLAlchemyError

from app.routers.caller import CurrentCaller
from app.routers.errors import ApiError
from app.routers.models import CamelModel, GaiaIndexModel, gaia_index_model
from app.services.access import Caller
from app.services.search_service import EmptyQuery, InvalidSearch, SearchAnswer, SearchHit, SearchService

router = APIRouter()


class HitSourceModel(CamelModel):
    type: str
    id: str
    project_id: str
    field: str


class HitModel(CamelModel):
    source: HitSourceModel
    title: str | None
    snippet: str
    score: float
    indexed_at: datetime


class SearchResponse(CamelModel):
    query: str
    mode: str
    hits: list[HitModel]
    index: list[GaiaIndexModel]
    stale: bool


def _hit_model(hit: SearchHit) -> HitModel:
    return HitModel(
        source=HitSourceModel(
            type=hit.source_type,
            id=hit.source_id,
            project_id=hit.project_id,
            field=hit.field,
        ),
        title=hit.title,
        snippet=hit.snippet,
        score=hit.score,
        indexed_at=hit.indexed_at,
    )


def _response(answer: SearchAnswer) -> SearchResponse:
    return SearchResponse(
        query=answer.query,
        mode=answer.mode.value,
        hits=[_hit_model(hit) for hit in answer.hits],
        index=[] if answer.gaia is None else [gaia_index_model(answer.gaia)],
        stale=answer.stale,
    )


def answer_search(
    app: FastAPI, caller: Caller, query: str, types: list[str] | None, limit: int | None
) -> SearchResponse:
    """The search use case as the contract answers it; failures are `ApiError`s."""
    service: SearchService | None = app.state.search_service
    if service is None:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.")
    try:
        return _response(service.search(caller, query, types, limit))
    except EmptyQuery as error:
        raise ApiError(422, "invalid_request", str(error)) from None
    except InvalidSearch as error:
        raise ApiError(400, "invalid_request", str(error)) from None
    except SQLAlchemyError:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.") from None


@router.get("/search", response_model=SearchResponse, response_model_by_alias=True)
def get_search(
    request: Request,
    caller: CurrentCaller,
    q: Annotated[str, Query()],
    types: Annotated[str | None, Query()] = None,
    limit: Annotated[int | None, Query()] = None,
) -> SearchResponse:
    names = None if types is None else [name.strip() for name in types.split(",")]
    return answer_search(request.app, caller, q, names, limit)
