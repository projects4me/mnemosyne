"""GET /facts: what is true about a subject, with sources and staleness (docs/contract.md)."""

from typing import Annotated, Literal

from fastapi import APIRouter, FastAPI, Query, Request
from pydantic import Field, JsonValue
from sqlalchemy.exc import SQLAlchemyError

from app.routers.caller import CurrentCaller
from app.routers.errors import ApiError
from app.routers.models import CamelModel, EvidenceModel, IndexModel, index_model
from app.serialisation.contract_json import candidate_rule_to_json, convention_to_json, fact_to_json
from app.services.access import Caller
from app.services.facts_service import FactsAnswer, FactsService, InvalidSubject

router = APIRouter()


class FactModel(CamelModel):
    subject: str
    predicate: str
    value: JsonValue
    kind: str
    evidence: list[EvidenceModel]


class ExceptionModel(CamelModel):
    subject: str
    value: JsonValue
    evidence: list[EvidenceModel]


class ConventionModel(FactModel):
    repository: str
    support: int
    total: int
    exceptions: list[ExceptionModel]


class RuleExampleModel(CamelModel):
    suggestion_id: str
    doc_id: str
    suggested: str
    kept: str


class CandidateRuleModel(CamelModel):
    kind: Literal["candidate_rule"]
    hint: Literal[True]
    project_id: str
    rule: Literal["identifier_substitution"]
    from_: str = Field(alias="from")
    to: str
    support: int
    contradictions: int
    examples: list[RuleExampleModel]
    updated_at: str | None


class FactsResponse(CamelModel):
    subject: str
    status: Literal["ok", "not_found"]
    facts: list[FactModel]
    conventions: list[ConventionModel]
    candidate_rules: list[CandidateRuleModel]
    index: list[IndexModel]
    stale: bool


def _response(answer: FactsAnswer) -> FactsResponse:
    return FactsResponse(
        subject=answer.subject,
        status=answer.status.value,
        facts=[FactModel.model_validate(fact_to_json(item)) for item in answer.facts],
        conventions=[ConventionModel.model_validate(convention_to_json(item)) for item in answer.conventions],
        candidate_rules=[
            CandidateRuleModel.model_validate(candidate_rule_to_json(item)) for item in answer.candidate_rules
        ],
        index=[index_model(entry) for entry in answer.index],
        stale=answer.stale,
    )


def answer_facts(app: FastAPI, caller: Caller, subject: str, repository: str | None) -> FactsResponse:
    """The facts use case as the contract answers it, shared by REST and MCP; failures are `ApiError`s."""
    service: FactsService | None = app.state.facts_service
    if service is None:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.")
    try:
        return _response(service.facts_about(caller, subject, repository))
    except InvalidSubject as error:
        raise ApiError(400, "invalid_request", str(error)) from None
    except SQLAlchemyError:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.") from None


@router.get("/facts", response_model=FactsResponse, response_model_by_alias=True)
def get_facts(
    request: Request,
    caller: CurrentCaller,
    subject: Annotated[str, Query()],
    repository: Annotated[str | None, Query()] = None,
) -> FactsResponse:
    return answer_facts(request.app, caller, subject, repository)
