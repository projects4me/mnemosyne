import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from app.adapters.gaia_auth import GaiaAuth
from app.adapters.gaia_client import GaiaClient
from app.adapters.gaia_errors import GaiaAuthError, GaiaConfigError, GaiaRequestRejected, GaiaUnavailable
from app.adapters.gaia_gateway import GaiaProject, GaiaRepository, Introspection
from app.config import Settings
from app.factories.gaia import build_gaia_client

SECRET = "s3cr3t-client-secret"
TOKEN = "service-token-abc"
CALLER = "caller-token-xyz"
BASE = "http://gaia.test"


class FakeGaia:
    """A fake Gaia behind httpx.MockTransport: records requests, answers from per-path handlers."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.sign_ins = 0
        self.token_status = 200
        self.token_body: Any = None
        self.handlers: dict[str, Callable[[httpx.Request], httpx.Response]] = {}
        self.tokens_issued: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/api/v1/token":
            self.sign_ins += 1
            if self.token_body is not None:
                return httpx.Response(self.token_status, json=self.token_body)
            token = f"{TOKEN}-{self.sign_ins}"
            self.tokens_issued.append(token)
            return httpx.Response(self.token_status, json={"access_token": token, "expires_in": 3600})
        return self.handlers[path](request)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def gaia() -> FakeGaia:
    return FakeGaia()


@pytest.fixture
def clock() -> Clock:
    return Clock()


def make(gaia: FakeGaia, clock: Clock | None = None, secret: str = SECRET) -> tuple[GaiaClient, GaiaAuth]:
    http = httpx.AsyncClient(transport=httpx.MockTransport(gaia))
    auth = GaiaAuth(http, BASE + "/", "mnemosyne", secret, clock or Clock())
    return GaiaClient(http, auth), auth


def page(ids: list[str], more: bool, attrs: dict[str, Any] | None = None) -> httpx.Response:
    body: dict[str, Any] = {"data": [{"id": i, "attributes": attrs or {}} for i in ids], "meta": {"links": {}}}
    if more:
        body["meta"]["links"]["next"] = {"href": "/api/v1/x?page=2"}
    return httpx.Response(200, json=body)


async def test_sign_in_sends_client_credentials_and_caches_the_token(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/project"] = lambda r: page(["p1"], False)
    client, auth = make(gaia)

    await client.list_projects()
    await client.list_projects()

    assert gaia.sign_ins == 1
    form = parse_qs(gaia.requests[0].content.decode())
    assert form["grant_type"] == ["client_credentials"]
    assert form["client_id"] == ["mnemosyne"]
    assert gaia.requests[1].headers["Authorization"] == f"Bearer {gaia.tokens_issued[0]}"
    assert SECRET not in repr(auth)


async def test_token_is_refreshed_shortly_before_expiry(gaia: FakeGaia, clock: Clock) -> None:
    gaia.handlers["/api/v1/project"] = lambda r: page([], False)
    client, _ = make(gaia, clock)

    await client.list_projects()
    clock.now = 3600 - 61
    await client.list_projects()
    assert gaia.sign_ins == 1
    clock.now = 3600 - 59
    await client.list_projects()
    assert gaia.sign_ins == 2


async def test_a_401_signs_in_again_once_and_retries(gaia: FakeGaia) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.headers["Authorization"])
        return httpx.Response(401) if len(calls) == 1 else page(["p1"], False)

    gaia.handlers["/api/v1/project"] = handler
    client, _ = make(gaia)

    assert await client.list_projects() == [GaiaProject(id="p1", workspace_id=None)]
    assert gaia.sign_ins == 2
    assert calls[0] != calls[1]


async def test_a_second_401_is_an_auth_error_and_drops_the_token(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/project"] = lambda r: httpx.Response(401)
    client, _ = make(gaia)

    with pytest.raises(GaiaAuthError):
        await client.list_projects()
    assert gaia.sign_ins == 2
    with pytest.raises(GaiaAuthError):
        await client.list_projects()
    assert gaia.sign_ins == 4


async def test_403_is_an_auth_error(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/repository"] = lambda r: httpx.Response(403)
    client, _ = make(gaia)

    with pytest.raises(GaiaAuthError) as e:
        await client.list_repositories()
    assert e.value.status == 403


async def test_invalidate_ignores_a_token_already_replaced(gaia: FakeGaia) -> None:
    _, auth = make(gaia)
    first = await auth.token()
    await auth.invalidate("someone-elses-token")
    assert await auth.token() == first


@pytest.mark.parametrize("url,id_,secret", [("", "mnemosyne", SECRET), (BASE, "", SECRET), (BASE, "m", "")])
async def test_missing_configuration_is_a_config_error(gaia: FakeGaia, url: str, id_: str, secret: str) -> None:
    auth = GaiaAuth(httpx.AsyncClient(transport=httpx.MockTransport(gaia)), url, id_, secret)

    with pytest.raises(GaiaConfigError):
        await auth.token()
    assert gaia.requests == []


async def test_refused_sign_in_is_an_auth_error_without_the_secret(gaia: FakeGaia) -> None:
    gaia.token_status = 401
    gaia.token_body = {"error": "invalid_client"}
    client, _ = make(gaia)

    with pytest.raises(GaiaAuthError) as e:
        await client.list_projects()
    assert "invalid_client" in str(e.value)
    assert SECRET not in str(e.value)


@pytest.mark.parametrize("body", [{}, {"access_token": ""}])
async def test_sign_in_without_a_token_is_an_auth_error(gaia: FakeGaia, body: Any) -> None:
    gaia.token_body = body
    client, _ = make(gaia)

    with pytest.raises(GaiaAuthError):
        await client.list_projects()


async def test_sign_in_with_unreadable_reply_is_unavailable() -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")))
    auth = GaiaAuth(http, BASE, "m", SECRET)

    with pytest.raises(GaiaUnavailable):
        await auth.token()


@pytest.mark.parametrize("url", ["gaia:8080", "ftp://gaia.test"])
async def test_a_url_without_http_scheme_is_a_config_error(url: str) -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    auth = GaiaAuth(http, url, "m", SECRET)

    with pytest.raises(GaiaConfigError):
        await auth.token()


async def test_concurrent_requests_sign_in_once(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/project"] = lambda r: page(["p1"], False)
    client, _ = make(gaia)

    await asyncio.gather(*(client.list_projects() for _ in range(5)))

    assert gaia.sign_ins == 1


async def test_introspect_keeps_only_string_project_ids(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/introspect"] = lambda r: httpx.Response(
        200, json={"active": True, "projectIds": [None, {}, "p1"]}
    )
    client, _ = make(gaia)

    assert (await client.introspect(CALLER)).project_ids == ("p1",)


async def test_credentials_are_trimmed(gaia: FakeGaia) -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(gaia))
    auth = GaiaAuth(http, BASE, " mnemosyne ", SECRET + " ")

    await auth.token()

    form = parse_qs(gaia.requests[0].content.decode())
    assert form["client_id"] == ["mnemosyne"]
    assert form["client_secret"] == [SECRET]


@pytest.mark.parametrize("status", [500, 503, 429])
async def test_sign_in_5xx_is_unavailable(gaia: FakeGaia, status: int) -> None:
    gaia.token_status = status
    gaia.token_body = {"error": "x"}
    client, _ = make(gaia)

    with pytest.raises(GaiaUnavailable) as e:
        await client.list_projects()
    assert e.value.status == status


async def test_sign_in_timeout_is_unavailable() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout(f"timed out sending {SECRET}", request=request)

    auth = GaiaAuth(httpx.AsyncClient(transport=httpx.MockTransport(boom)), BASE, "m", SECRET)

    with pytest.raises(GaiaUnavailable) as e:
        await auth.token()
    assert SECRET not in str(e.value)


@pytest.mark.parametrize("expires_in", ["x", -5, None])
async def test_a_bad_lifetime_falls_back_to_an_hour(gaia: FakeGaia, clock: Clock, expires_in: Any) -> None:
    gaia.token_body = {"access_token": "t", "expires_in": expires_in}
    gaia.handlers["/api/v1/project"] = lambda r: page([], False)
    client, _ = make(gaia, clock)

    await client.list_projects()
    clock.now = 3539
    await client.list_projects()
    assert gaia.sign_ins == 1
    clock.now = 3541
    await client.list_projects()
    assert gaia.sign_ins == 2


async def test_introspect_returns_the_active_token_details(gaia: FakeGaia) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"active": True, "actorType": "user", "sub": "u1", "projectIds": ["p1", 2], "extra": 1}
        )

    gaia.handlers["/api/v1/introspect"] = handler
    client, _ = make(gaia)

    result = await client.introspect(CALLER)

    assert result == Introspection(active=True, actor_type="user", sub="u1", project_ids=("p1",))
    assert parse_qs(seen[0].content.decode()) == {"token": [CALLER]}
    assert seen[0].headers["Authorization"] == f"Bearer {gaia.tokens_issued[0]}"


async def test_introspect_inactive_token(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/introspect"] = lambda r: httpx.Response(200, json={"active": False})
    client, _ = make(gaia)

    assert await client.introspect(CALLER) == Introspection(active=False)


async def test_introspect_tolerates_missing_optional_fields(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/introspect"] = lambda r: httpx.Response(200, json={"active": True, "projectIds": "x"})
    client, _ = make(gaia)

    assert await client.introspect(CALLER) == Introspection(active=True)


async def test_introspect_unreadable_reply_is_unavailable(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/introspect"] = lambda r: httpx.Response(200, text="nope")
    client, _ = make(gaia)

    with pytest.raises(GaiaUnavailable):
        await client.introspect(CALLER)


async def test_introspect_rejected_request(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/introspect"] = lambda r: httpx.Response(400, json={"error": CALLER})
    client, _ = make(gaia)

    with pytest.raises(GaiaRequestRejected) as e:
        await client.introspect(CALLER)
    assert CALLER not in str(e.value)


async def test_list_repositories_reads_every_page(gaia: FakeGaia) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["limit"] == "100"
        if request.url.params["page"] == "1":
            return page(["r1"], True, {"workspaceId": "w1", "projectId": "p1", "url": "u1", "baseBranch": "main"})
        return page(["r2"], False, {"workspaceId": "", "url": "u2"})

    gaia.handlers["/api/v1/repository"] = handler
    client, _ = make(gaia)

    assert await client.list_repositories() == [
        GaiaRepository("r1", "w1", "p1", "u1", "main"),
        GaiaRepository("r2", None, None, "u2", None),
    ]


async def test_list_projects_pages(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/project"] = lambda r: (
        page(["a"], True, {"workspaceId": "w"}) if r.url.params["page"] == "1" else page(["b"], False)
    )
    client, _ = make(gaia)

    assert await client.list_projects() == [GaiaProject("a", "w"), GaiaProject("b", None)]


@pytest.mark.parametrize("status", [500, 502, 503, 429])
async def test_5xx_is_unavailable(gaia: FakeGaia, status: int) -> None:
    gaia.handlers["/api/v1/repository"] = lambda r: httpx.Response(status)
    client, _ = make(gaia)

    with pytest.raises(GaiaUnavailable) as e:
        await client.list_repositories()
    assert e.value.status == status


async def test_a_timeout_is_unavailable_without_the_token(gaia: FakeGaia) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timeout {request.headers['Authorization']}", request=request)

    gaia.handlers["/api/v1/introspect"] = handler
    client, _ = make(gaia)

    with pytest.raises(GaiaUnavailable) as e:
        await client.introspect(CALLER)
    assert "ReadTimeout" in str(e.value)
    assert TOKEN not in str(e.value) and CALLER not in str(e.value)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=[1]),
        httpx.Response(200, json={"data": {"id": "x"}}),
        httpx.Response(200, json={"data": [{"attributes": {}}]}),
        httpx.Response(200, json={"data": ["x"]}),
    ],
)
async def test_a_malformed_list_is_unavailable(gaia: FakeGaia, response: httpx.Response) -> None:
    gaia.handlers["/api/v1/project"] = lambda r: response
    client, _ = make(gaia)

    with pytest.raises(GaiaUnavailable):
        await client.list_projects()


async def test_a_list_that_never_ends_stops(gaia: FakeGaia, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.adapters.gaia_client.MAX_PAGES", 3)
    gaia.handlers["/api/v1/project"] = lambda r: page(["a"], True)
    client, _ = make(gaia)

    with pytest.raises(GaiaUnavailable):
        await client.list_projects()


async def test_a_record_without_attributes_still_lists(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/project"] = lambda r: httpx.Response(200, json={"data": [{"id": "a"}]})
    client, _ = make(gaia)

    assert await client.list_projects() == [GaiaProject("a", None)]


async def test_neither_secret_nor_tokens_are_logged(gaia: FakeGaia, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    gaia.handlers["/api/v1/introspect"] = lambda r: httpx.Response(200, json={"active": True})
    gaia.handlers["/api/v1/project"] = lambda r: httpx.Response(500)
    client, _ = make(gaia)

    await client.introspect(CALLER)
    with pytest.raises(GaiaUnavailable) as e:
        await client.list_projects()

    text = caplog.text + str(e.value) + json.dumps(caplog.messages)
    for secret in (SECRET, CALLER, *gaia.tokens_issued):
        assert secret not in text
    assert "Signed in to Gaia as mnemosyne" in caplog.text


async def test_aclose_closes_the_pool(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/project"] = lambda r: page([], False)
    client, _ = make(gaia)
    await client.aclose()

    with pytest.raises(RuntimeError):
        await client.list_projects()


async def test_the_factory_builds_a_client_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MNEMOSYNE_GAIA_URL", BASE)
    monkeypatch.setenv("MNEMOSYNE_GAIA_CLIENT_ID", "mnemosyne")
    monkeypatch.setenv("MNEMOSYNE_GAIA_CLIENT_SECRET", SECRET)
    monkeypatch.setenv("MNEMOSYNE_GAIA_TIMEOUT_SECONDS", "2.5")
    settings = Settings(_env_file=None)

    client = build_gaia_client(settings)

    assert client._http.timeout.read == 2.5
    assert SECRET not in repr(settings)
    await client.aclose()
