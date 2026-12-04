# mnemosyne
The documentation engine that works behind the scene: the Projects4Me workspace knowledge service.

## What it is
Mnemosyne mines the repositories of a Projects4Me workspace into **facts** (models, fields, relations, decisions)
with evidence (repository, commit, path, lines), and into **conventions** (e.g. "the soft-delete field is
`deleted`", with how many models follow it and which don't). Agents ask it for facts and to validate a draft
against them; every answer says when and at which commit it was indexed, so an agent can tell stale or missing
knowledge apart. Each caller sees only facts from repositories of projects they belong to (checked with Gaia).
The first consumer is Clio, the doc agent in Ares.

- Decisions: [`docs/architecture/decisions.md`](docs/architecture/decisions.md)
- API (REST and MCP): [`docs/contract.md`](docs/contract.md)

## v1 scope
- `GET /facts` and `POST /validate`, and the same as MCP tools.
- Access through Gaia token introspection; fail closed when Gaia is down.
- Repository credentials in an encrypted store of its own.
- A nightly incremental build from a change journal, equal to a full rebuild; staleness on every answer.
- Field-role conventions (soft delete, creation time, creator, modification time, modifier).

## Out of scope for v1
- Semantic search (pgvector is enabled, but no vector columns).
- Conflicts between facts or between docs and code.
- `learn` (feedback from Clio's accepted and rejected suggestions).
- Gaia records and events as a source of knowledge (only repositories are mined).
- Deployment.

## Development
- Python 3.11, FastAPI. Install with `pip install -e ".[dev]"`; run with `python -m app`, or `uvicorn app.main:create_app --factory --reload` while developing.
- Checks (as CI): `sh scripts/check.sh`, or in Docker:
  `docker compose -f docker-compose.test.yml up --build --abort-on-container-exit --exit-code-from tests`.
- Configuration: environment variables with the `MNEMOSYNE_` prefix; see `.env.example`.
- `GET /health` returns `{"status": "ok", "version": "<version>"}`.
