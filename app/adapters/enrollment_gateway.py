"""The Gaia service-enrollment interface the services depend on, and the records it returns."""

from dataclasses import dataclass
from typing import Protocol

from app.domain.service_credential import ServiceCredential
from app.security.secret import Secret


@dataclass(frozen=True)
class EnrollmentRequest:
    """An enrollment request Gaia filed: the poll token is a Secret, the user code is shown to an admin."""

    id: str
    status: str | None
    user_code: str | None
    expires_at: str | None
    poll_token: Secret


@dataclass(frozen=True)
class EnrollmentPoll:
    """One poll's answer; the credential is there only on the poll that delivers it."""

    status: str | None
    credential: ServiceCredential | None = None


class EnrollmentGateway(Protocol):
    """What the enrollment use case needs from Gaia; GaiaEnrollmentClient is the HTTP implementation."""

    async def request_enrollment(self, name: str, kind: str, enrollment_token: Secret | None) -> EnrollmentRequest: ...

    async def poll_enrollment(self, request_id: str, poll_token: Secret) -> EnrollmentPoll: ...
