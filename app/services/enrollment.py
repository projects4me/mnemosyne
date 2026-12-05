"""Use case: enroll Mnemosyne with Gaia as a `mnemosyne` service client until a credential is delivered (D-009).

With an enrollment token Gaia approves the request at once (Gaia RBAC D-070); the token is single use, so only the
first request sends it and later ones ask an admin to approve the user code in Settings > Services. A request is
polled until Gaia delivers the credential, ends it (denied, expired) or it outlives Gaia's 15 minutes; then a new
request is filed after the retry delay. Gaia being unreachable never ends the loop: every failure is logged (error
type and status only) and retried. The enrollment token, the poll token and the secret are never logged; the user
code is logged once per request, because an admin needs it.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from app.adapters.enrollment_gateway import EnrollmentGateway, EnrollmentRequest
from app.adapters.gaia_errors import GaiaError, GaiaRequestRejected, GaiaUnavailable
from app.domain.service_credential import ServiceCredential
from app.security.secret import Secret

logger = logging.getLogger(__name__)

SERVICE_KIND = "mnemosyne"
# Gaia's enrollment requests live 15 minutes; one more and a request still pending is given up.
REQUEST_LIFETIME_SECONDS = 16 * 60.0
ENDED_STATUSES = frozenset({"denied", "expired", "delivered"})

Sleeper = Callable[[float], Awaitable[None]]


class Enroller:
    """Files enrollment requests and polls them until one delivers a credential."""

    def __init__(
        self,
        gateway: EnrollmentGateway,
        name: str,
        enrollment_token: Secret | None,
        poll_seconds: float,
        retry_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Sleeper = asyncio.sleep,
    ) -> None:
        self._gateway = gateway
        self._name = name
        self._enrollment_token = enrollment_token
        self._poll_seconds = poll_seconds
        self._retry_seconds = retry_seconds
        self._clock = clock
        self._sleeper = sleeper

    async def enroll(self) -> ServiceCredential:
        """Retries until Gaia delivers a credential; only cancelling the task ends it otherwise."""
        while True:
            try:
                credential = await self._attempt()
            except GaiaError as error:
                logger.warning(
                    "Enrollment with Gaia failed: %s (status %s); retrying in %ss",
                    error,
                    error.status,
                    self._retry_seconds,
                )
            else:
                if credential is not None:
                    return credential
            await self._sleeper(self._retry_seconds)

    async def _attempt(self) -> ServiceCredential | None:
        """One enrollment request, polled to its end; None when it ended without a credential."""
        token, self._enrollment_token = self._enrollment_token, None
        try:
            request = await self._gateway.request_enrollment(self._name, SERVICE_KIND, token)
        except GaiaUnavailable:
            # Gaia never answered, so the token was not used: keep it for the next request.
            self._enrollment_token = token
            raise
        except GaiaRequestRejected as error:
            if token is None:
                raise
            logger.warning(
                "Gaia refused the enrollment token (status %s); the next request asks an admin for approval",
                error.status,
            )
            return None
        if request.status == "pending":
            logger.warning(
                "Mnemosyne enrollment waits for approval: an admin approves user code %s in Settings > Services "
                "(expires %s)",
                request.user_code,
                request.expires_at,
            )
        return await self._poll_until_ended(request)

    async def _poll_until_ended(self, request: EnrollmentRequest) -> ServiceCredential | None:
        give_up_at = self._clock() + REQUEST_LIFETIME_SECONDS
        while self._clock() < give_up_at:
            try:
                polled = await self._gateway.poll_enrollment(request.id, request.poll_token)
            except GaiaUnavailable as error:
                # Network errors, 5xx and 429 count as still pending.
                logger.info("Polling the enrollment request failed (%s); polling again", error.status)
            else:
                if polled.credential is not None:
                    logger.info("Mnemosyne enrolled with Gaia as %s", polled.credential.client_id)
                    return polled.credential
                if polled.status in ENDED_STATUSES:
                    logger.warning("The enrollment request ended (%s); filing a new one", polled.status)
                    return None
            await self._sleeper(self._poll_seconds)
        logger.warning("The enrollment request was not approved in time; filing a new one")
        return None
