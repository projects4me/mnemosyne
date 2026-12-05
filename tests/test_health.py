import pytest
from httpx import ASGITransport, AsyncClient

from app import __version__
from app.config import Settings
from app.main import create_app


async def get_health(monkeypatch: pytest.MonkeyPatch, database_url: str | None) -> dict[str, str]:
    monkeypatch.delenv("MNEMOSYNE_DATABASE_URL", raising=False)
    if database_url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", database_url)
    app = create_app(Settings(_env_file=None))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200
    return dict(response.json())


async def test_health_without_a_database_url_reports_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    body = await get_health(monkeypatch, None)

    assert body == {
        "status": "ok",
        "version": __version__,
        "database": "not_configured",
        "repositories": [],
        "gaiaIdentity": "not_configured",
    }


async def test_health_reports_database_ok_when_reachable(monkeypatch: pytest.MonkeyPatch) -> None:
    # SQLite is not used by the service; here it only stands in for "a database that answers".
    body = await get_health(monkeypatch, "sqlite://")

    assert body == {
        "status": "ok",
        "version": __version__,
        "database": "ok",
        "repositories": [],
        "gaiaIdentity": "not_configured",
    }


async def test_health_reports_degraded_when_the_database_is_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    body = await get_health(monkeypatch, "postgresql+psycopg://u:p@127.0.0.1:1/none")

    assert body == {
        "status": "degraded",
        "version": __version__,
        "database": "unavailable",
        "repositories": [],
        "gaiaIdentity": "not_configured",
    }
