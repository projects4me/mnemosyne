"""GET /health: liveness, the running version, database reachability and the Gaia service identity state."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.services.health_check import HealthCheck

router = APIRouter()


class RepositoryActivityResponse(BaseModel):
    repositoryId: str
    lastPolledAt: datetime | None
    lastPollError: str | None
    lastBuildAt: datetime | None
    lastBuildStatus: str | None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    database: Literal["ok", "unavailable", "not_configured"]
    repositories: list[RepositoryActivityResponse]
    gaiaIdentity: Literal["ready", "pending", "failed", "not_configured"]


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    health_check: HealthCheck = request.app.state.health_check
    report = health_check.report()
    return HealthResponse(
        status=report.status,
        version=report.version,
        database=report.database,
        repositories=[
            RepositoryActivityResponse(
                repositoryId=item.repository_id,
                lastPolledAt=item.last_polled_at,
                lastPollError=item.last_poll_error,
                lastBuildAt=item.last_build_at,
                lastBuildStatus=item.last_build_status,
            )
            for item in report.repositories
        ],
        gaiaIdentity=report.gaia_identity,
    )
