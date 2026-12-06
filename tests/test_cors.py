"""CORS for the REST routes (D-016): allowed and refused origins, nothing on /health and /mcp, off by default."""

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.config import Settings
from app.main import create_app

ALLOWED = "http://prom.projects4.me"


def settings(origins: str) -> Settings:
    return Settings.model_validate({"cors_origins": origins})


async def request(origins: str, method: str, path: str, origin: str, **headers: str) -> dict[str, str]:
    app = create_app(settings(origins))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(method, path, headers={"Origin": origin, **headers})
    return {key.lower(): value for key, value in response.headers.items()}


async def preflight(origins: str, path: str, origin: str) -> dict[str, str]:
    return await request(
        origins,
        "OPTIONS",
        path,
        origin,
        **{"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "Authorization"},
    )


async def test_an_allowed_origin_gets_the_headers_and_no_credentials() -> None:
    headers = await preflight(f"{ALLOWED}, http://other.test", "/conflicts", ALLOWED)

    assert headers["access-control-allow-origin"] == ALLOWED
    assert "access-control-allow-credentials" not in headers
    assert set(headers["access-control-allow-methods"].replace(" ", "").split(",")) == {"GET", "POST", "OPTIONS"}
    assert "authorization" in headers["access-control-allow-headers"].lower()


async def test_a_refused_origin_gets_no_allow_origin_header() -> None:
    headers = await preflight(ALLOWED, "/conflicts", "http://evil.test")

    assert "access-control-allow-origin" not in headers
    simple = await request(ALLOWED, "GET", "/health", "http://evil.test")
    assert "access-control-allow-origin" not in simple


async def test_a_simple_request_from_an_allowed_origin_is_marked_allowed() -> None:
    headers = await request(ALLOWED, "GET", "/conflicts", ALLOWED)

    assert headers["access-control-allow-origin"] == ALLOWED  # the 401 answer carries it too


async def test_health_and_mcp_send_no_cors_headers() -> None:
    for path in ("/health", "/mcp"):
        headers = await request(ALLOWED, "GET", path, ALLOWED)
        assert "access-control-allow-origin" not in headers


async def test_cors_is_off_when_no_origin_is_listed() -> None:
    headers = await preflight("", "/conflicts", ALLOWED)

    assert "access-control-allow-origin" not in headers


def test_origins_are_read_from_a_comma_separated_environment_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MNEMOSYNE_CORS_ORIGINS", f" {ALLOWED}/ , http://b.test ,")

    assert Settings(_env_file=None).cors_origins == [ALLOWED, "http://b.test"]


def test_a_wildcard_origin_is_refused() -> None:
    with pytest.raises(ValidationError):
        settings("*")
