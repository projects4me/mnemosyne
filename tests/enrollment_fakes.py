"""A fake Gaia for the enrollment tests: the serviceenrollment resource and the token endpoint behind MockTransport."""

import json
from collections.abc import Callable
from typing import Any

import httpx

BASE = "http://gaia.test"
ENROLLMENT_TOKEN = "enrol-tok-6f1c2b9a7d"
POLL_TOKEN = "poll-tok-91ab3cd27e"
CLIENT_ID = "mnemosyne-client-1"
CLIENT_SECRET = "svc-secret-58e1f0a4c9b7"
SERVICE_CLIENT_ID = "sc-0001"
USER_CODE = "WXYZ-1234"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Sleeps:
    """Records each wait and moves the clock on by it, instead of sleeping."""

    def __init__(self, clock: Clock | None = None) -> None:
        self.waits: list[float] = []
        self._clock = clock

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)
        if self._clock is not None:
            self._clock.now += seconds


Handler = Callable[[httpx.Request], httpx.Response]


class FakeEnrollmentGaia:
    """Answers enrollment requests and polls from queues; the last poll answer repeats."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.enrollment_bodies: list[dict[str, Any]] = []
        self.request_answers: list[Handler | httpx.Response] = []
        self.poll_answers: list[Handler | httpx.Response] = [delivered()]
        self.sign_ins: list[dict[str, str]] = []
        self.next_id = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/api/v1/token":
            form = dict(httpx.QueryParams(request.content.decode()))
            self.sign_ins.append(form)
            return httpx.Response(200, json={"access_token": "service-token", "expires_in": 3600})
        if path == "/api/v1/introspect":
            return httpx.Response(200, json={"active": False})
        if request.method == "POST" and path == "/api/v1/serviceenrollment":
            self.enrollment_bodies.append(json.loads(request.content))
            if self.request_answers:
                return _answer(self.request_answers.pop(0), request)
            self.next_id += 1
            status = "approved" if "enrollmentToken" in self.enrollment_bodies[-1]["data"]["attributes"] else "pending"
            return filed(f"enr-{self.next_id}", status)
        if request.method == "GET" and path.startswith("/api/v1/serviceenrollment/"):
            answer = self.poll_answers.pop(0) if len(self.poll_answers) > 1 else self.poll_answers[0]
            return _answer(answer, request)
        return httpx.Response(404)

    @property
    def polls(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == "GET" and "serviceenrollment" in r.url.path]


def _answer(answer: Handler | httpx.Response, request: httpx.Request) -> httpx.Response:
    return answer(request) if callable(answer) else answer


def filed(request_id: str = "enr-1", status: str = "pending") -> httpx.Response:
    attributes = {"status": status, "userCode": USER_CODE, "expiresAt": "2026-12-05T12:15:00Z", "pollToken": POLL_TOKEN}
    return httpx.Response(201, json={"data": {"type": "serviceenrollment", "id": request_id, "attributes": attributes}})


def polled(status: str) -> httpx.Response:
    attributes = {"status": status}
    return httpx.Response(200, json={"data": {"type": "serviceenrollment", "id": "enr-1", "attributes": attributes}})


def delivered(service_client_id: str | None = SERVICE_CLIENT_ID) -> httpx.Response:
    attributes: dict[str, Any] = {"status": "delivered", "clientId": CLIENT_ID, "clientSecret": CLIENT_SECRET}
    if service_client_id is not None:
        attributes["serviceClientId"] = service_client_id
    return httpx.Response(200, json={"data": {"type": "serviceenrollment", "id": "enr-1", "attributes": attributes}})


def unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)
