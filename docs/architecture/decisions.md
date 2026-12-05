# Mnemosyne decisions

Agreed decisions for Mnemosyne, the Projects4Me workspace knowledge service. Add a new decision whenever
Mnemosyne's behaviour is agreed or changed.

| Field | Value |
|-------|-------|
| Status | Proposed |
| Scope | Mnemosyne v1: the service, its database, who may read what, repository credentials, the fact model, the build and staleness, field-role conventions |
| Primary code | `app/` (scaffold: settings, `GET /health`, database adapter); the API is specified in `docs/contract.md` |

---

## How to use this file

- Record Mnemosyne-owned choices only. Gaia owns repositories, workspaces, projects, service clients and token
  introspection (Gaia `docs/architecture/rbac/decisions.md` D-065, D-079; `docs/architecture/workspaces/decisions.md`
  D-003, D-015). Clio, the first consumer, is Ares's (Ares `docs/architecture/clio/decisions.md` D-005, D-006).
- Every later Mnemosyne issue is checked against these decisions; a change to one of them is a new or amended
  record here first.
- Mark open questions separately so they are not treated as settled policy.

---

## Architecture decisions

### D-001 — Python 3.11 + FastAPI, layered as Ares

| | |
|---|---|
| Status | Proposed |
| Decision | Mnemosyne is a Python 3.11 FastAPI service, layered as Ares: routers (`app/routers/`: HTTP routes and their request/response models, no business logic) → services (`app/services/`: one use case per module) → adapters and repositories (`app/adapters/`: one external system or table group each, behind an interface), wired by factories (`app/factories/`) from the settings (`app/config.py`). Dependencies point down only. Its dependencies are SQLAlchemy Core (no ORM) + Alembic + psycopg 3 for the database, `cryptography` for the credential store (D-004), `httpx` for Gaia and Git hosts, the MCP Python SDK for the MCP tools (`docs/contract.md`), and pytest + hypothesis for tests (hypothesis for the incremental-equals-full invariant, D-006). The dependencies already in `pyproject.toml` are pinned there; the others are pinned by the first issue that uses each. |
| Rationale | One stack and one layering across the Python services means agents and reviewers read Mnemosyne the way they read Ares. SQLAlchemy Core keeps queries explicit (facts are rows, not objects with behaviour) and Alembic is already the migration tool of the scaffold. Property tests are the cheapest way to show that an incremental build matches a full one over many change sequences. |
| Implications | `cryptography`, the MCP SDK and `hypothesis` are not in `pyproject.toml` yet; each is added, pinned, by the first issue that uses it, which this record approves. No other new dependency without approval. Adapters are faked in tests; the test container has no network. |

---

### D-002 — Mnemosyne owns its Postgres, with pgvector enabled and no vector columns until search

| | |
|---|---|
| Status | Proposed |
| Decision | Mnemosyne stores its data (facts, evidence, conventions, the change journal, build state, credentials) in a Postgres database of its own, never in Gaia's. The image is Postgres with pgvector, and the baseline migration enables the `vector` extension. No table gets a vector column until semantic search is built. Schema changes are Alembic migrations only. |
| Rationale | Mined knowledge is derived, rebuildable data with its own life cycle; keeping it out of Gaia keeps Gaia's schema and backups free of it, and lets Mnemosyne be dropped and rebuilt. Enabling the extension now means search does not need a new database image later, while leaving vector columns out keeps v1's schema free of a feature that is out of scope. |
| Implications | Deployment needs a second database (out of scope for v1). A full rebuild (D-006) may truncate fact tables, never the credential store. |

---

### D-003 — Identity and access: service kind `mnemosyne`, caller tokens introspected, fail closed

| | |
|---|---|
| Status | Proposed |
| Decision | Mnemosyne signs in to Gaia as a service client of kind `mnemosyne` (Gaia D-079: `token.introspect`, `repository.get`, `workspace.get`, `project.get`, `serviceclient.rotate`). Every caller sends its own bearer token (a user's, an agent's or a delegated one); Mnemosyne introspects it with its service token (Gaia D-065) and reads `projectIds`. A caller sees a repository when the repository's `projectId` is in the caller's `projectIds`, or, for a workspace-wide repository (`projectId` null, Gaia D-015), when any project of that repository's workspace is in the caller's `projectIds`. Facts, conventions and validation use only the repositories the caller sees. An inactive or missing token is 401. When Gaia cannot be reached (introspection or repository reads fail or time out), the request fails with 503; Mnemosyne never answers with unfiltered facts and never caches a "visible" answer past a short TTL from settings. |
| Rationale | Facts quote code (paths, lines, values), so a fact from a repository is as sensitive as the repository. Gaia owns membership; asking it per caller keeps one source of truth for who sees what. Failing closed is the only safe answer when that source is down: a wrong "allowed" leaks code, a 503 only delays an agent. |
| Implications | Mnemosyne reads all live repositories, workspaces and projects (Gaia D-079) and matches them itself. A token whose `projectIds` is empty sees nothing: its reads are 200 with no facts and a `not_found` status, not 403 (`docs/contract.md`), so a caller cannot probe which repositories exist; 403 is kept for a token that is active but not allowed to call Mnemosyne at all (a service token of another kind). The introspection and visibility TTL comes from env and defaults to seconds, not minutes, so a removed membership takes effect quickly. |

---

### D-004 — Repository credentials live in Mnemosyne's encrypted store

| | |
|---|---|
| Status | Proposed |
| Decision | Credentials Mnemosyne needs to clone or fetch a repository (a token or a deploy key) are stored only in Mnemosyne's own database, encrypted with AES-GCM (`cryptography`), one random nonce per value. The key comes from env (`MNEMOSYNE_CREDENTIAL_KEYS`, a set of key id → key) and each stored value records the key id it was encrypted with; new values use the current key id (`MNEMOSYNE_CREDENTIAL_KEY_ID`), so a key is rotated by adding a new one and re-encrypting. Credentials are never stored in Gaia (Gaia D-003 refuses URLs with credentials), and never appear in logs, error messages, API responses or process arguments: git gets them through an askpass helper or environment, not the command line. |
| Rationale | Gaia owns the repository record but deliberately not its secrets. AES-GCM authenticates as well as encrypts, so a tampered value fails to decrypt instead of producing a wrong secret. Key ids let the key change without a flag day. Process arguments are visible to other processes, so a token on the git command line leaks. |
| Implications | Losing the key loses the credentials (they are re-entered, the facts are rebuilt). A value whose key id is unknown is a build failure for that repository (`build_failed`, D-007), not a crash. How credentials are entered (an admin API or CLI) is decided by the issue that builds the store. |

---

### D-005 — The fact model: facts with evidence, and conventions with support and exceptions

| | |
|---|---|
| Status | Proposed |
| Decision | A **fact** is one statement about the workspace: `subject` (what it is about, e.g. `model:Contact`, `field:Contact.dateCreated`), `predicate` (e.g. `has_field`, `field_role`, `has_relation`), `value` (JSON), `kind` (`model`, `field`, `relation`, `decision`, `convention`) and its `evidence`: one or more `{repository, commit, path, lineStart, lineEnd}` pointing at the code that shows it. A **convention** is a fact of kind `convention` that holds across many subjects (e.g. "the soft-delete field is `deleted`"), with `support` (how many subjects follow it), `total` (how many subjects it applies to) and `exceptions` (each subject that does not follow it, with its own evidence). A fact without evidence is never stored. |
| Rationale | Evidence is what lets an agent (and a person reviewing it) trust or check a fact, and what lets an incremental build know which facts a changed file touches (D-006). Support and total make a convention's strength visible instead of a yes/no, so Clio can tell "always" from "usually", and exceptions show where the workspace itself breaks the rule. |
| Implications | Subjects and predicates are a closed vocabulary defined in code (`docs/contract.md` lists v1's); a new one is a contract change. Line ranges are 1-based and inclusive. A convention's `support`/`total` is computed by the build, never edited by hand; learned conventions (Clio D-006) are out of scope for v1. |

---

### D-006 — Change journal and nightly incremental build; incremental equals full rebuild

| | |
|---|---|
| Status | Proposed |
| Decision | Each build records, per repository, the commit it indexed. A nightly build fetches every repository, diffs the indexed commit against the head of its base branch (Gaia `Repository.baseBranch`), writes the changed paths to a change journal, and re-mines only the facts whose evidence is in a changed path, then recomputes the conventions that depend on them. A full rebuild mines every file from scratch. The invariant: for any sequence of commits, the facts and conventions after an incremental build are equal to those of a full rebuild at the same commit. It is tested with hypothesis-generated change sequences. |
| Rationale | Mining a whole workspace every night does not scale; mining only what changed does, but only if it gives the same answer. Stating the invariant and testing it is what makes the incremental build safe to rely on. |
| Implications | Every parser must be deterministic and must report all the paths a fact depends on (a fact drawn from two files lists both as evidence). A force-pushed or rewritten base branch (indexed commit no longer an ancestor) falls back to a full rebuild of that repository. A repository whose build fails keeps its previous facts, marked stale (`build_failed`, D-007). The schedule comes from env. |

---

### D-007 — Staleness: every answer carries when and at which commit it was indexed

| | |
|---|---|
| Status | Proposed |
| Decision | Every answer of `facts` and `validate` carries, per repository it draws on, `indexedAt` (ISO 8601 UTC) and `indexedCommit`, and a `stale` flag with `reasons`: `source_changed` (the repository's base branch has commits after `indexedCommit`), `index_old` (`indexedAt` is older than `MNEMOSYNE_STALE_AFTER_HOURS`, default 36) and `build_failed` (the last build of the repository failed; the facts are from the build before it). An answer is stale when any repository it draws on is. |
| Rationale | Clio decides what is stale and labels the suggestion ungrounded (Clio D-005); it needs the date and the reason, not just a boolean. The reasons tell an operator what to fix: wait for the nightly build, look at a broken build, or re-run it. |
| Implications | `source_changed` needs the head commit of the base branch; it is the one recorded by the last fetch, so Mnemosyne does not call the Git host per request. The threshold is env, never code. A repository that has never been indexed has no facts: answers about it are `not_found`, not stale. |

---

### D-008 — Field roles: conventions per role from behaviour evidence and a variant lexicon

| | |
|---|---|
| Status | Proposed |
| Decision | Mnemosyne assigns fields to **roles**: `soft_delete`, `creation_time`, `creator`, `modification_time` and `modifier`. A field gets a role from **behaviour evidence** first (code that sets it on create or update, filters on it when reading, or the framework metadata that declares it, e.g. Gaia's `deleted`, `dateCreated`, `createdUser`, `dateModified`, `modifiedUser`), and only when there is none from a **variant lexicon** of names (e.g. `isDeleted`, `deleted_at`, `createdAt`, `created_by`, `updatedAt`). Per role the build keeps one convention per repository: the field name most subjects use, with support, total and exceptions (D-005). `validate` reports a field in a draft whose name is a lexicon variant of a role whose convention uses another name (e.g. `isDeleted` where the convention is `deleted`). |
| Rationale | Names alone mislead (a `deleted` column that nobody filters on is not a soft delete); behaviour is what makes a field play a role. The lexicon catches what drafts get wrong most: the grounding experiment (aa-5259) failed on `isDeleted`/`createdAt` instead of Gaia's `deleted`/`dateCreated`. |
| Implications | The lexicon is data in code, versioned with the parsers; adding a variant changes `validate`'s answers and is noted in the PR. A role with no convention (no subject has it) gives no violation. Roles beyond these five are a new decision. |

---

### D-009 — Mnemosyne enrolls itself with Gaia and keeps its credential in a sealed file

| | |
|---|---|
| Status | Accepted |
| Decision | Mnemosyne gets its Gaia identity (service client of kind `mnemosyne`) through Gaia's `serviceenrollment` resource (Gaia RBAC D-066), as Hermes does (Hermes D-019). A fixed `MNEMOSYNE_GAIA_CLIENT_ID`/`_SECRET` wins when either is set: the service then never enrolls. Otherwise, when Gaia and the credential keys are set and `MNEMOSYNE_GAIA_ENROLL` is not `false`, it loads `MNEMOSYNE_DATA_DIR/gaia-service-client.json`; only when there is no file does it enroll: with `MNEMOSYNE_GAIA_ENROLLMENT_TOKEN` Gaia approves the request at once (Gaia D-070); without one Mnemosyne logs the user code once for an admin to approve in Settings > Services and polls `GET /api/v1/serviceenrollment/{id}?pollToken=…` until the secret is delivered. The file holds `clientId` and `serviceClientId` in clear and the secret sealed with the repository credential keys (D-004, AES-256-GCM bound to the client id); it is written to a new mode-600 temp file, synced and renamed. A secret sealed with an older key is sealed again with the current one when loaded. Gaia calls go through `app/adapters/gaia_enrollment.py` (interface `enrollment_gateway.py`), the file through `app/repositories/service_credential_file.py`, the polling and retries through `app/services/enrollment.py`, and `app/services/service_identity.py` decides which credential is used and when it is ready. |
| Rationale | Gaia creates service clients only through enrollment, so a fixed id and secret must be copied by hand from somewhere; enrolling sends the secret straight from Gaia to Mnemosyne. Sealing it with the keys Mnemosyne already holds keeps the file useless without them. Keeping the fixed settings first changes nothing for existing setups. |
| Implications | The scheduler starts only once the credential exists; introspection before then fails closed (503 `gaia_unavailable`, D-003). `GET /health` keeps answering and reports `gaiaIdentity`: `ready`, `pending`, `failed` (stored file unreadable; status `degraded`) or `not_configured`. Enrollment failures never stop the service: they are logged (error type and status only) and retried after `MNEMOSYNE_GAIA_ENROLL_RETRY_SECONDS`; network, 5xx and 429 poll answers count as still pending; any other 4xx, `denied`, `expired` or 16 minutes without approval (Gaia's requests live 15) file a new request. The enrollment token is single use: only the first request sends it, and a refused token falls back to approval. A delivered credential is used at once and its save retried until it succeeds, so a failed save never causes a second enrollment while the service runs. An unreadable file (wrong keys, tampered) is not replaced by a new enrollment: the operator fixes the keys or deletes the file. The secret, the enrollment token and the poll token are never logged; the poll token travels in the query string because Gaia's contract puts it there, so `httpx` request logging is kept at WARNING. Secret rotation (Gaia D-068) and deployment are out of scope. |

---

## Open questions

- How repository credentials are entered and by whom (D-004): admin API, CLI, or a Gaia-side flow that never stores them.
- Whether `validate` should also check relations and field types in v1, or only field roles.
