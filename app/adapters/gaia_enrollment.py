"""Gaia service enrollment over HTTP (Gaia RBAC D-066 "Services enroll themselves", D-070 enrollment tokens).

- request_enrollment: POST /api/v1/serviceenrollment, unauthenticated; with a valid enrollment token Gaia approves
  the request at once.
- poll_enrollment: GET /api/v1/serviceenrollment/{id}?pollToken=..., which delivers the credential once.

Each call opens its own short-lived HTTP client: enrollment happens a handful of times in the service's life, so
it needs no connection pool to close. Failures raise the errors in gaia_errors. Neither the enrollment token, the
poll token nor the delivered secret appears in an error; request URLs are never logged here (the poll token
travels in the query string because Gaia's contract puts it there).
"""

from typing import Any

import httpx

from app.adapters import gaia_transport as transport
from app.adapters.enrollment_gateway import EnrollmentPoll, EnrollmentRequest
from app.adapters.gaia_errors import GaiaConfigError, GaiaUnavailable
from app.domain.service_credential import ServiceCredential
from app.security.secret import Secret

ENROLLMENT_PATH = "serviceenrollment"
HEADERS = {"Accept": "application/json"}


class GaiaEnrollmentClient:
    """The HTTP gateway to Gaia's serviceenrollment resource."""

    def __init__(
        self, base_url: str, timeout_seconds: float, transport_: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self._timeout = timeout_seconds
        self._transport = transport_

    def __repr__(self) -> str:
        return f"GaiaEnrollmentClient(base_url={self._base_url!r})"

    async def request_enrollment(self, name: str, kind: str, enrollment_token: Secret | None) -> EnrollmentRequest:
        attributes: dict[str, str] = {"name": name, "kind": kind}
        if enrollment_token is not None:
            attributes["enrollmentToken"] = enrollment_token.reveal()
        body = {"data": {"type": ENROLLMENT_PATH, "attributes": attributes}}
        response = await self._send("POST", ENROLLMENT_PATH, json=body, headers={**HEADERS})
        data = _data(response)
        attrs = _attributes(data)
        request_id = _text(data.get("id"))
        poll_token = _text(attrs.get("pollToken"))
        if request_id is None or poll_token is None:
            raise GaiaUnavailable("Gaia's enrollment request returned no id or poll token", response.status_code)
        return EnrollmentRequest(
            id=request_id,
            status=_text(attrs.get("status")),
            user_code=_text(attrs.get("userCode")),
            expires_at=_text(attrs.get("expiresAt")),
            poll_token=Secret(poll_token),
        )

    async def poll_enrollment(self, request_id: str, poll_token: Secret) -> EnrollmentPoll:
        response = await self._send(
            "GET",
            f"{ENROLLMENT_PATH}/{request_id}",
            params={"pollToken": poll_token.reveal()},
            headers={**HEADERS, "Cache-Control": "no-store"},
        )
        attrs = _attributes(_data(response))
        client_id = _text(attrs.get("clientId"))
        client_secret = _text(attrs.get("clientSecret"))
        credential = None
        if client_id is not None and client_secret is not None:
            credential = ServiceCredential(client_id, Secret(client_secret), _text(attrs.get("serviceClientId")))
        return EnrollmentPoll(status=_text(attrs.get("status")), credential=credential)

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """The request; `path` names the call in errors, never the URL (it may hold the poll token)."""
        if not self._base_url.startswith(("http://", "https://")):
            raise GaiaConfigError("The Gaia URL must start with http:// or https:// to enroll")
        label = path.split("/", 1)[0]
        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as http:
                response = await http.request(method, self._base_url + transport.API_PREFIX + path, **kwargs)
        except httpx.InvalidURL:
            raise GaiaConfigError("The Gaia URL is not a valid URL") from None
        except httpx.HTTPError as e:
            raise GaiaUnavailable(f"Gaia {method} {label} failed: {type(e).__name__}") from None
        transport.raise_for_status(response, method, label)
        return response


def _data(response: httpx.Response) -> dict[str, Any]:
    data = transport.json_body(response).get("data")
    return data if isinstance(data, dict) else {}


def _attributes(data: dict[str, Any]) -> dict[str, Any]:
    attrs = data.get("attributes")
    return attrs if isinstance(attrs, dict) else {}


def _text(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, str | int) or value == "":
        return None
    return str(value)
