"""GET /health: liveness, the running version and database reachability."""

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.services.health_check import HealthCheck

router = APIRouter()


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    database: Literal["ok", "unavailable", "not_configured"]


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    health_check: HealthCheck = request.app.state.health_check
    report = health_check.report()
    return HealthResponse(status=report.status, version=report.version, database=report.database)
