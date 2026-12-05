"""POST /validate: check a draft against the conventions (docs/contract.md)."""

from typing import Literal

from fastapi import APIRouter, FastAPI, Request
from sqlalchemy.exc import SQLAlchemyError

from app.routers.caller import CurrentCaller
from app.routers.errors import ApiError
from app.routers.models import CamelModel, EvidenceModel, IndexModel, index_model
from app.serialisation.contract_json import evidence_to_json
from app.services.access import Caller
from app.services.facts_service import InvalidSubject
from app.services.validate_service import DraftTooLarge, ValidateAnswer, ValidateService, Violation

router = APIRouter()


class ValidateRequest(CamelModel):
    draft: str
    subject: str | None = None
    repository: str | None = None


class PositionModel(CamelModel):
    offset: int
    line: int
    column: int


class ViolationModel(CamelModel):
    identifier: str
    position: PositionModel
    rule: str
    role: str
    expected: str
    message: str
    convention: str
    repository: str
    support: int
    total: int
    evidence: list[EvidenceModel]


class ValidateResponse(CamelModel):
    subject: str | None
    status: Literal["ok", "not_found"]
    valid: bool | None
    violations: list[ViolationModel]
    index: list[IndexModel]
    stale: bool


def _violation_model(item: Violation) -> ViolationModel:
    return ViolationModel(
        identifier=item.identifier,
        position=PositionModel(offset=item.position.offset, line=item.position.line, column=item.position.column),
        rule=item.rule,
        role=item.role.value,
        expected=item.expected,
        message=item.message,
        convention=item.convention,
        repository=item.repository,
        support=item.support,
        total=item.total,
        evidence=[EvidenceModel.model_validate(evidence_to_json(entry)) for entry in item.evidence],
    )


def _response(answer: ValidateAnswer) -> ValidateResponse:
    return ValidateResponse(
        subject=answer.subject,
        status=answer.status.value,
        valid=answer.valid,
        violations=[_violation_model(item) for item in answer.violations],
        index=[index_model(entry) for entry in answer.index],
        stale=answer.stale,
    )


def answer_validate(
    app: FastAPI, caller: Caller, draft: str, subject: str | None, repository: str | None
) -> ValidateResponse:
    """The validate use case as the contract answers it, shared by REST and MCP; failures are `ApiError`s."""
    service: ValidateService | None = app.state.validate_service
    if service is None:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.")
    try:
        return _response(service.validate(caller, draft, subject, repository))
    except DraftTooLarge as error:
        raise ApiError(413, "draft_too_large", str(error)) from None
    except InvalidSubject as error:
        raise ApiError(400, "invalid_request", str(error)) from None
    except SQLAlchemyError:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.") from None


@router.post("/validate", response_model=ValidateResponse, response_model_by_alias=True)
def post_validate(request: Request, caller: CurrentCaller, body: ValidateRequest) -> ValidateResponse:
    return answer_validate(request.app, caller, body.draft, body.subject, body.repository)
