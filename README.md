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

## Next: v2 (decided, not built yet)
Decisions D-010 to D-016 and the v2 sections of the contract cover what comes after v1:
- Gaia issues, issue comments and docs of AI-enabled projects as sources, polled by `dateModified`.
- Visibility of those records from Gaia's introspection (`projectIds` and readable resources and fields), applied
  in SQL before anything is ranked or counted.
- Claims read from those records with rules, and `GET /conflicts` (claim vs code fact, claim vs claim).
- `POST /learn` for Clio's suggestion outcomes, and candidate rules in `facts` as hints only.
- `GET /search`: Postgres full-text plus pgvector with a local fastembed model, keyword-only when it is missing.
- CORS for Prometheus, origins from env.

## Development
- Python 3.11, FastAPI. Install with `pip install -e ".[dev]"`; run with `python -m app`, or `uvicorn app.main:create_app --factory --reload` while developing.
- Checks (as CI): `sh scripts/check.sh`, or in Docker:
  `docker compose -f docker-compose.test.yml up --build --abort-on-container-exit --exit-code-from tests`.
- Configuration: environment variables with the `MNEMOSYNE_` prefix; see `.env.example`.
- `GET /health` returns `status`, `version`, `database`, `repositories` and `gaiaIdentity` (`ready`, `pending` while
  enrollment waits, `failed` when the stored credential cannot be read, or `not_configured`).

## Running it locally
With Docker (starts Mnemosyne and its own pgvector Postgres, migrated on start; data survives restarts in named volumes):
`docker compose up -d --build`. No host ports are published: the service is `mnemosyne-dev:8000` on the external network
`backend` (the one p4m uses; set `MNEMOSYNE_NETWORK` to join another, it must already exist), so the stack's proxy
reaches it there. Every `MNEMOSYNE_*` setting is passed through from the environment (see `.env.example`); set the Gaia
and credential-key ones in your shell or a compose `.env` file. Check: `docker compose ps` shows both healthy.

The manual way:

1. Start your own Postgres with pgvector (image `pgvector/pgvector:pg16`, port 5432 published; the test compose file is
   not for local runs, its network is internal), create a database and set `MNEMOSYNE_DATABASE_URL` to it.
2. Migrate: `alembic upgrade head`.
3. Generate a credential key (see `.env.example`), set `MNEMOSYNE_CREDENTIAL_KEYS` and `MNEMOSYNE_CREDENTIAL_KEY_ID`.
4. Set `MNEMOSYNE_GAIA_URL`. Mnemosyne enrolls itself with Gaia as a `mnemosyne` service client on first start
   (decision D-009): with `MNEMOSYNE_GAIA_ENROLLMENT_TOKEN` (a single-use token from Gaia) it is approved at once;
   without one it logs a user code for an admin to approve in Settings > Services and polls until Gaia delivers the
   secret. The credential is kept in `MNEMOSYNE_DATA_DIR/gaia-service-client.json`, sealed with the credential keys,
   so restarts reuse it; delete the file to enroll again. A fixed `MNEMOSYNE_GAIA_CLIENT_ID`/`_SECRET` still wins
   when set. With Gaia, the database and the keys all set, the app runs the scheduler once the credential exists:
   registry sync and poll every `MNEMOSYNE_POLL_SECONDS`, an incremental build at `MNEMOSYNE_BUILD_AT` (and a full one
   when a poll asks for it).
5. Store a repository's credential (secret on stdin only): `python -m app.cli credentials set <repositoryId> < secret.txt`.
6. Serve: `python -m app`. Ask with a Gaia token: `GET /facts?subject=Contact`, `POST /validate`, or the MCP tools at `/mcp`.

## Acceptance scenario (v1)
`tests/acceptance/test_v1.py` runs it with everything real except Gaia (a fake gateway):
1. A temporary git repository holding the frozen Gaia corpus (`tests/corpus`) is registered in the fake Gaia; its
   credential is set through the CLI.
2. One registry sync, one poll and one build run through the scheduler's jobs.
3. Over REST and MCP (same answers), `facts(Contacts)` is `not_found` but returns the model conventions `deleted`,
   `dateCreated` and `createdUser` with their support counts (58, 66, 59 of 87) and source files.
4. `validate` flags a draft that uses `isDeleted` and `createdAt`.
5. A caller from another project gets no facts, conventions or index, and `valid: null` from `validate`.
6. A commit that changes a metadata file makes the answer stale with `source_changed` until the next build.

`dev-tools/ai/ai test mnemosyne` (from the Pr4M workspace) runs the whole suite, including it; for this scenario alone use `pytest tests/acceptance` with `DATABASE_URL` set.
