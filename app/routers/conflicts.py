"""GET /conflicts: the claims that disagree with each other or with the code, with evidence on both sides
(docs/contract.md)."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, FastAPI, Query, Request
from pydantic import JsonValue
from sqlalchemy.exc import SQLAlchemyError

from app.routers.caller import CurrentCaller
from app.routers.errors import ApiError
from app.routers.models import CamelModel, IndexModel, index_model
from app.serialisation.contract_json import conflict_side_to_json
from app.services.access import Caller
from app.services.conflicts_service import ConflictsAnswer, ConflictsService, GaiaIndexInfo, ServedConflict
from app.services.facts_service import InvalidSubject

router = APIRouter()


class ConflictModel(CamelModel):
    id: str
    kind: Literal["claim_vs_fact", "claim_vs_claim"]
    subject: str
    predicate: str
    sides: list[dict[str, JsonValue]]
    indexed_at: datetime
    possibly_stale: bool


class GaiaIndexModel(CamelModel):
    source: Literal["gaia"]
    indexed_at: datetime
    stale: bool
    reasons: list[str]


class ConflictsResponse(CamelModel):
    subject: str
    status: Literal["ok", "not_found"]
    conflicts: list[ConflictModel]
    truncated: bool
    index: list[IndexModel | GaiaIndexModel]
    stale: bool


def _conflict_model(served: ServedConflict) -> ConflictModel:
    conflict = served.conflict
    return ConflictModel(
        id=f"cf-{conflict.identity}",
        kind=conflict.kind.value,
        subject=conflict.subject,
        predicate=conflict.predicate.value,
        sides=[conflict_side_to_json(side) for side in conflict.sides],
        indexed_at=served.indexed_at,
        possibly_stale=served.possibly_stale,
    )


def _gaia_model(gaia: GaiaIndexInfo) -> GaiaIndexModel:
    return GaiaIndexModel(
        source="gaia",
        indexed_at=gaia.indexed_at,
        stale=gaia.stale,
        reasons=[reason.value for reason in gaia.reasons],
    )


def _response(answer: ConflictsAnswer) -> ConflictsResponse:
    index: list[IndexModel | GaiaIndexModel] = [index_model(entry) for entry in answer.index]
    if answer.gaia is not None:
        index.append(_gaia_model(answer.gaia))
    return ConflictsResponse(
        subject=answer.subject,
        status=answer.status.value,
        conflicts=[_conflict_model(item) for item in answer.conflicts],
        truncated=answer.truncated,
        index=index,
        stale=answer.stale,
    )


def answer_conflicts(app: FastAPI, caller: Caller, subject: str, repository: str | None) -> ConflictsResponse:
    """The conflicts use case as the contract answers it; failures are `ApiError`s."""
    service: ConflictsService | None = app.state.conflicts_service
    if service is None:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.")
    try:
        return _response(service.conflicts_about(caller, subject, repository))
    except InvalidSubject as error:
        raise ApiError(400, "invalid_request", str(error)) from None
    except SQLAlchemyError:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.") from None


@router.get("/conflicts", response_model=ConflictsResponse, response_model_by_alias=True)
def get_conflicts(
    request: Request,
    caller: CurrentCaller,
    subject: Annotated[str, Query()],
    repository: Annotated[str | None, Query()] = None,
) -> ConflictsResponse:
    return answer_conflicts(request.app, caller, subject, repository)
