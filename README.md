# mnemosyne
The documentation engine that works behind the scene: the Projects4Me workspace knowledge service.

## Development
- Python 3.11, FastAPI. Install with `pip install -e ".[dev]"`; run with `python -m app`, or `uvicorn app.main:create_app --factory --reload` while developing.
- Checks (as CI): `sh scripts/check.sh`, or in Docker:
  `docker compose -f docker-compose.test.yml up --build --abort-on-container-exit --exit-code-from tests`.
- Configuration: environment variables with the `MNEMOSYNE_` prefix; see `.env.example`.
- `GET /health` returns `{"status": "ok", "version": "<version>"}`.
