from httpx import ASGITransport, AsyncClient

from app import __version__
from app.config import Settings
from app.main import create_app


async def test_health_reports_ok_and_the_running_version() -> None:
    app = create_app(Settings(_env_file=None))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}
