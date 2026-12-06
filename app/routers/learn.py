"""POST /learn: take the outcome of a Clio suggestion (docs/contract.md)."""

from fastapi import APIRouter, Request
from pydantic import ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from app.domain.feedback import Feedback, Mode, Outcome
from app.routers.caller import CurrentCaller
from app.routers.errors import ApiError
from app.routers.models import CamelModel
from app.services.learn_service import (
    IdempotencyConflict,
    InvalidOutcome,
    InvalidText,
    LearnService,
    NotAMember,
    PayloadTooLarge,
)

router = APIRouter()


class LearnRequest(CamelModel):
    model_config = ConfigDict(extra="forbid")

    suggestion_id: str = Field(min_length=1, max_length=200)
    project_id: str = Field(min_length=1, max_length=200)
    doc_id: str = Field(min_length=1, max_length=200)
    mode: Mode
    outcome: Outcome
    grounded: bool
    suggested: str
    kept: str


class LearnResponse(CamelModel):
    suggestion_id: str
    status: str
    duplicate: bool


@router.post("/learn", response_model=LearnResponse, response_model_by_alias=True, status_code=202)
def post_learn(request: Request, caller: CurrentCaller, body: LearnRequest) -> LearnResponse:
    service: LearnService | None = request.app.state.learn_service
    if service is None:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.")
    item = Feedback(
        body.suggestion_id,
        body.project_id,
        body.doc_id,
        body.mode,
        body.outcome,
        body.grounded,
        body.suggested,
        body.kept,
    )
    try:
        learned = service.learn(caller, item)
    except NotAMember:
        raise ApiError(403, "forbidden", "You are not a member of this project.") from None
    except PayloadTooLarge as error:
        raise ApiError(413, "payload_too_large", str(error)) from None
    except (InvalidOutcome, InvalidText) as error:
        raise ApiError(400, "invalid_request", str(error)) from None
    except IdempotencyConflict:
        raise ApiError(
            409, "idempotency_conflict", "This suggestionId was already sent with a different body."
        ) from None
    except SQLAlchemyError:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.") from None
    return LearnResponse(suggestion_id=learned.suggestion_id, status="stored", duplicate=learned.duplicate)
