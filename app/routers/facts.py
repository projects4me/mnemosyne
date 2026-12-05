"""GET /facts: what is true about a subject, with sources and staleness (docs/contract.md)."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, JsonValue
from pydantic.alias_generators import to_camel
from sqlalchemy.exc import SQLAlchemyError

from app.routers.caller import CurrentCaller
from app.routers.errors import ApiError
from app.serialisation.contract_json import convention_to_json, fact_to_json
from app.services.facts_service import FactsAnswer, FactsService, IndexInfo, InvalidSubject

router = APIRouter()


class _Model(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class EvidenceModel(_Model):
    repository: str
    commit: str
    path: str
    line_start: int
    line_end: int


class FactModel(_Model):
    subject: str
    predicate: str
    value: JsonValue
    kind: str
    evidence: list[EvidenceModel]


class ExceptionModel(_Model):
    subject: str
    value: JsonValue
    evidence: list[EvidenceModel]


class ConventionModel(FactModel):
    repository: str
    support: int
    total: int
    exceptions: list[ExceptionModel]


class IndexModel(_Model):
    repository: str
    indexed_at: datetime
    indexed_commit: str
    stale: bool
    reasons: list[str]


class FactsResponse(_Model):
    subject: str
    status: Literal["ok", "not_found"]
    facts: list[FactModel]
    conventions: list[ConventionModel]
    index: list[IndexModel]
    stale: bool


def _index_model(entry: IndexInfo) -> IndexModel:
    return IndexModel(
        repository=entry.repository,
        indexed_at=entry.indexed_at,
        indexed_commit=entry.indexed_commit,
        stale=entry.stale,
        reasons=[reason.value for reason in entry.reasons],
    )


def _response(answer: FactsAnswer) -> FactsResponse:
    return FactsResponse(
        subject=answer.subject,
        status=answer.status.value,
        facts=[FactModel.model_validate(fact_to_json(item)) for item in answer.facts],
        conventions=[ConventionModel.model_validate(convention_to_json(item)) for item in answer.conventions],
        index=[_index_model(entry) for entry in answer.index],
        stale=answer.stale,
    )


@router.get("/facts", response_model=FactsResponse, response_model_by_alias=True)
def get_facts(
    request: Request,
    caller: CurrentCaller,
    subject: Annotated[str, Query()],
    repository: Annotated[str | None, Query()] = None,
) -> FactsResponse:
    service: FactsService | None = request.app.state.facts_service
    if service is None:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.")
    try:
        return _response(service.facts_about(caller, subject, repository))
    except InvalidSubject as error:
        raise ApiError(400, "invalid_request", str(error)) from None
    except SQLAlchemyError:
        raise ApiError(503, "index_unavailable", "The index is not available; try again later.") from None
