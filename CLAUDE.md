# Mnemosyne — Projects4Me workspace knowledge service (Python 3.11, FastAPI)

Mnemosyne holds workspace-scoped knowledge (repositories, Gaia records, decision files, links) and serves it to
agents. Today the repo is the scaffold: settings, `GET /health`, and the test/CI baseline.

## Run
- Tests: `dev-tools/ai/ai test mnemosyne` (from the Pr4M workspace) runs `docker-compose.test.yml`; the `tests`
  service runs `scripts/check.sh` (ruff check, ruff format --check, mypy strict on `app/`, pytest with branch
  coverage and a 90% gate) and its exit code is the verdict. CI (`.github/workflows/ci.yml`) runs the same steps.
- Locally without Docker: `pip install -e ".[dev]"`, then `sh scripts/check.sh`.
- Settings come from the environment with the `MNEMOSYNE_` prefix (`app/config.py`); `.env.example` lists them.
- Serve: `python -m app` (`app/__main__.py` reads the settings once, configures logging, runs uvicorn); while developing, `uvicorn app.main:create_app --factory --reload`. Importing `app.main` has no side effects.

## House rules

These house rules assume the repo is checked out inside the **Pr4M** workspace (https://github.com/projects4me/Pr4M),
which provides `dev-tools/` (the `gaia` MCP server, the shared Agent Odysseus identity, the `ai` workflow CLI, Talos)
and the workspace skills and agents in `.claude/`.

### Workflow
- **Issue first.** Every piece of work has a Projects4Me issue in project **A Mnemosyne**; branch name
  `claude-issue-NNNN`. Log time and record what was done, decisions and what's left on the issue.
- **Branch, PR, merge.** Branch `claude-issue-NNNN` off an up-to-date `main`. Run the full suite before opening the
  PR. Push to the `odysseus` remote and open the PR to `main`. **Never merge**: the reviewer merges.
- **Identity: Agent Odysseus.** Commit, push and open PRs only through `dev-tools/odysseus/odysseus git|gh …` (or
  `dev-tools/ai/ai`). Push only to `odysseus`, never to `origin`. Never change git or gh configuration.
- One issue per PR; log anything else you find as a new issue instead of fixing it in the same PR.
- When docs and code disagree, the code wins; flag the doc in your summary.
- Acceptance criteria unclear? Ask instead of guessing, and write down assumptions in the PR.

### Security
- Never commit secrets (`.env` is ignored); never log or echo credentials, tokens or repository secrets.
- No live external calls in tests or CI (Gaia, Git hosts, LLM providers): use fakes behind the adapter interfaces.
  The test container runs with `network_mode: none`.

### Design (Fowler's layering + SOLID)
- Follow the layering and separation of concerns from Martin Fowler's *Patterns of Enterprise Application
  Architecture*: presentation (`app/routers/`: HTTP routes with their request/response models, no business logic)
  → service layer (`app/services/`: one use case per module) → gateways (`app/adapters/`: one external system each,
  behind an interface), wired by `app/factories/` from `app/config.py`. Dependencies point down only: routers don't
  touch adapters, services depend on adapter interfaces, never a concrete adapter.
- SOLID, especially **Single Responsibility**: one reason to change per module, class or function. Before adding one,
  name its single responsibility; if it needs "and", split it.

### Quality
- "Done" means `scripts/check.sh` passed (lint, format, types, tests, coverage ≥ 90% with branch coverage). Report
  failures as they are, and say what wasn't run.
- A bug fix starts with a test that fails. Never lower the coverage gate or add `# type: ignore`/`noqa` to pass it.
- Dependencies are pinned in `pyproject.toml`; no new dependencies or runtime upgrades without approval.

### PR description
What · Why (issue link) · How tested · Contract impact (API, events) · Migration impact · Out of scope / follow-ups.
