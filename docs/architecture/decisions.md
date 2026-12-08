# Mnemosyne decisions

Agreed decisions for Mnemosyne, the Projects4Me workspace knowledge service. Add a new decision whenever
Mnemosyne's behaviour is agreed or changed.

| Field | Value |
|-------|-------|
| Status | Proposed |
| Scope | Mnemosyne v1: the service, its database, who may read what, repository credentials, the fact model, the build and staleness, field-role conventions. v2 (D-010 to D-016): Gaia records as sources, their visibility, claims, conflicts, learn and search |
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
| Implications | Deployment needs a second database (out of scope for v1). A full rebuild (D-006) may truncate fact tables, never the credential store. Amended by D-015: search adds the first vector column (the search chunks' embeddings); no other table gets one. |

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
| Implications | Subjects and predicates are a closed vocabulary defined in code (`docs/contract.md` lists v1's); a new one is a contract change. Line ranges are 1-based and inclusive. A convention's `support`/`total` is computed by the build, never edited by hand; learned conventions (Clio D-006) are out of scope for v1. What `learn` produces instead is a candidate rule, a hint that never becomes a fact or a convention (D-014). Claims read from Gaia records are not facts either: they have no code evidence and live apart (D-012). |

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

### D-010 — Gaia sources: issues, issue comments and docs of AI-enabled projects, polled by `dateModified`

| | |
|---|---|
| Status | Proposed |
| Decision | Besides repositories, Mnemosyne indexes three kinds of Gaia records: **issues** (`Issue`: subject and description), **issue comments** (`Comment` with `relatedTo = issues`; comments on conversation rooms are not read) and **docs** (`Doc` for the title, `Doccontent.plainText` for the body). Only records of projects whose `Projectai.enabled` is true are read; a project without a `Projectai` row counts as disabled. Each kind is polled through Gaia's REST list endpoints, ordered by `dateModified` then `id`, from a per-kind cursor (the last `dateModified` and `id` stored), with a small overlap window from env (`MNEMOSYNE_GAIA_POLL_OVERLAP_SECONDS`) so rows saved in the same second are not missed; rows already seen at the same `dateModified` are skipped by id. Deleted rows are read too (`deleted = 1`): a deleted record leaves the index, with its claims, conflicts and the learn outcomes of a deleted doc. `Projectai` rows are polled the same way; a project that turns AI off has all its records removed from the index at the next poll, and one that turns it on is read from the start. The poll interval is env (`MNEMOSYNE_GAIA_POLL_SECONDS`). Gaia calls go through one gateway (`app/adapters/gaia_records.py`, interface `gaia_records_gateway.py`) with Mnemosyne's service token (D-009). |
| Rationale | Issues, their comments and docs are where people write down what the code is supposed to be; they are what conflicts (D-013) and search (D-015) need. `Projectai.enabled` is the project's existing switch for AI features, so a project that has not opted in is never read by an AI-facing service. Polling by `dateModified` needs nothing new from Gaia (no events, no webhooks) and catches every change, including soft deletes, as long as deleted rows are part of the read. |
| Implications | **Gaia request (agaia):** the `mnemosyne` service kind (Gaia D-079) needs `issue.get`, `comment.get`, `doc.get`, `doccontent.get` and `projectai.get`, reading every project's rows (`ignoreGroups`) including deleted ones, as it already does for projects. Until Gaia grants them, the Gaia sources stay empty and the endpoints that use them answer as with nothing indexed. A row Gaia hard-deletes is not seen by the poll; a periodic full re-read from env (`MNEMOSYNE_GAIA_FULL_READ_DAYS`) drops rows that are no longer listed. Poll failures keep the previous index, marked stale (`poll_failed`, `docs/contract.md`). Layering: the Gaia gateway (`app/adapters`) only reads pages; an ingest service (`app/services`) owns the cursors, `Projectai` switching and deletes; embedding (D-015) is a separate step behind an embedder interface, so each changes for one reason. |

---

### D-011 — Visibility of Gaia sources: introspection `projectIds` plus `readable`, applied in SQL before ranking or counting

| | |
|---|---|
| Status | Proposed |
| Decision | A caller sees a Gaia-sourced record when its `projectId` is in the caller's introspected `projectIds` (D-003) **and** the caller may read the record's resource, and of that record only the fields the caller may read. Readability comes from introspection: **Gaia request (agaia):** `TokenIntrospection` (Gaia D-065) gains `readable`, a map of resource → readable field names (e.g. `{"Issue": ["subject", "description", …], "Comment": [...], "Doc": [...], "Doccontent": [...]}`) computed from the caller's ACL and token scopes; a resource the caller may not read is absent. Mnemosyne indexes each readable unit separately (one row per record and field, e.g. issue 5416's `subject`, its `description`), and every query (search, conflicts, candidate-rule examples) filters on `projectId IN (…)` and on `(resource, field) IN (…readable…)` in the SQL `WHERE` clause, before full-text or vector ranking, before `count`, before `LIMIT`. When the introspection answer has no `readable` key (a Gaia without the request), the caller sees no Gaia-sourced record at all; repository facts keep D-003's rule. The visibility TTL of D-003 applies to `readable` too. |
| Rationale | Project membership alone is not Gaia's rule: roles and scopes can hide a resource or a field (an agent token scoped to issues must not read docs). Asking Gaia for the readable set keeps Gaia the one source of truth for who reads what, without Mnemosyne copying ACL logic. Filtering before ranking and counting is what keeps a hidden row from leaking through a score, a rank gap, a total or an empty page; filtering after would. Indexing per field is what lets a field-level rule be a `WHERE` clause. |
| Implications | A hit, a conflict side or an example from a field the caller may not read is never returned and never counted; when the only match was in a hidden field there is no hit. Snippets and quotes come only from readable fields. Hidden is indistinguishable from absent: answers are 200 with fewer or no results, never 403. Writes (`learn`) are the exception and answer 403 when the caller names a project they are not in (D-014). |

---

### D-012 — Claims: what Gaia records say about the code, extracted with rules

| | |
|---|---|
| Status | Proposed |
| Decision | A **claim** is one statement a Gaia record makes about a subject of the code: `subject` (the D-005 subject forms, `model:<Name>` or `field:<Model>.<field>`), `predicate` (`has_field`, `lacks_field`, `role_name`, `field_type`), `value` (JSON: `{field}`, `{field}`, `{role, field}`, `{field, type}`), and its `source`: `type` (`issue`, `comment`, `doc`), `id`, `projectId`, `field` (the record field it was read from) and `offsetStart`/`offsetEnd` (0-based, end exclusive, in Unicode code points of that field's plain text), plus `quote` (the text at those offsets, at most 300 characters). Claims are extracted by deterministic rules, not an LLM: field tables under a heading or caption naming a model (a `Field`/`Name` column, an optional `Type` column), code spans next to fixed phrases (`` `Contact` has `deleted` ``, "no `isDeleted` field", "`dateCreated` is a datetime"), and the field-role lexicon of D-008 for `role_name`. A sentence the rules do not recognise gives no claim. Claims live in their own table, keyed by source, and are re-extracted whenever their source row changes (D-010). |
| Rationale | Rules are deterministic, so the same text always gives the same claims and the incremental-equals-full invariant (D-006) extends to Gaia sources; they cost nothing per record and need no provider or prompt. Precision matters more than recall: a false claim makes a false conflict, which people learn to ignore. The predicates are the ones the grounding experiment (aa-5259) showed drafts get wrong: missing or invented fields, role names, types. |
| Implications | Claims are never facts (D-005) and never returned by `facts`; they feed conflicts (D-013). Their precision and recall are measured on a frozen corpus of real Gaia issues and docs with hand-checked claims (am-5422) before conflicts are served. A new predicate or rule is a contract change noted in the PR. Offsets refer to the plain text Mnemosyne indexed (`Doccontent.plainText`, issue and comment text with HTML stripped), not to HTML. Claims are built with the facts (am-5425): a repository build re-reads the claims of every decision record file at its head; the Gaia claims are rebuilt for the sources the source journal names after each Gaia poll, and in full after the nightly build; incremental equals a full rebuild, tested with hypothesis. Subjects resolve against the models indexed when the claim is read; each claim build records that model set, and when it changed (a model indexed or removed) the next Gaia claim build runs in full, so a model indexed later re-resolves the Gaia claims at the next poll. A doc's body is read from its `Doccontent` (`plainText`, with `html` for the structure) and points at the doc. |

---

### D-013 — Conflicts: claim vs code fact and claim vs claim, with the evidence of both sides

| | |
|---|---|
| Status | Proposed |
| Decision | A **conflict** is a pair of statements about the same subject that cannot both be true. v2 has two kinds: `claim_vs_fact` (a claim contradicts a code fact of D-005: `has_field` where the indexed model has no such field, `lacks_field` where it has one, `field_type` with another type, `role_name` naming another field than the field the code gives that role) and `claim_vs_claim` (two claims from different sources on the same subject and predicate with incompatible values, e.g. `has_field deleted` and `lacks_field deleted`, or two types for one field). Each conflict carries both sides with their evidence: code evidence (D-005) for a fact, the claim's source, offsets and quote for a claim. Conflicts are computed when claims or facts change, stored, and served by `GET /conflicts`. Each carries `indexedAt` (when it was computed) and `possiblyStale`: true when a side's repository is stale (D-007) or the Gaia index is stale (last poll failed or older than the threshold), so a side may have changed since. A **claim vs convention** (a doc that names `isDeleted` where the convention is `deleted`) is not a conflict: `validate` already reports it. |
| Rationale | Docs and issues drift from the code; showing where, with the exact quote and the exact code lines on both sides, is what lets a person decide which side is wrong. Code is not assumed right: a conflict shows both sides and never says which one wins. Keeping conventions in `validate` avoids reporting the same thing twice under two names. |
| Implications | A conflict is returned only when the caller sees both sides: the repository of a fact (D-003) and the project and field of each claim (D-011); a conflict with a hidden side is neither returned nor counted, so it cannot reveal the hidden record. A model the code does not have yet (a doc describing a planned model) gives no `claim_vs_fact`. When a source is edited or deleted, its claims and their conflicts are recomputed at the next poll. |

---

### D-014 — Learn: outcomes in, diffs computed by Mnemosyne, candidate rules out as hints only

| | |
|---|---|
| Status | Proposed |
| Decision | Clio sends each suggestion's outcome to `POST /learn` (Clio D-006): `suggestionId`, `projectId`, `docId`, `mode` (`ask`, `review` or `proactive`), `outcome` (`accepted`, `edited`, `rejected`, `expired`), `grounded`, `suggested` (the text Clio offered) and `kept` (the text the person kept; empty for a rejection or an expiry, equal to `suggested` for a plain accept). Mnemosyne computes the diff itself, token by token over identifiers, so every client gets the same diff. A **candidate rule** is a substitution `from → to` of an identifier (e.g. `isDeleted → deleted`) that appears in edited outcomes of at least `MNEMOSYNE_LEARN_MIN_SUPPORT` (default 3) distinct suggestions in a project; it carries `support` (suggestions with the substitution), `contradictions` (suggestions where `from` was kept unchanged or `to` was changed back to `from`) and up to 3 `examples` (suggestion id, doc id and the changed text around it). Candidate rules are per project and are returned by `facts` as `candidateRules`, marked `hint: true`, separate from `conventions`. They are **hints only**: `validate` never reports them as violations, and there is no promotion path: a candidate rule never becomes a convention or a fact; only code evidence makes a convention (D-005, D-008). An `expired` outcome (nobody answered before the suggestion expired) is stored but never feeds candidate rules. `suggestionId` is the idempotency key: the same id with the same body is accepted again without counting twice; the same id with another body is `409 idempotency_conflict`. |
| Rationale | Sending the two texts and diffing in Mnemosyne keeps Clio simple and the diff consistent when the rules change (outcomes can be re-diffed). People's repeated corrections are a real signal, but a few edits by a few people are not workspace truth: showing them as hints with their support and contradictions lets Clio use them without enforcing them, and keeping conventions code-only keeps `validate` explainable by code evidence. Clio D-006 leaves "when a learned convention becomes a fact" to Mnemosyne; the answer is never. |
| Implications | `learn` answers `202` (stored; the rule update is asynchronous) and `403 forbidden` when `projectId` is not in the caller's `projectIds`, and only then: whether `docId` is indexed, or indexed in another project, never changes the answer, so a write cannot probe for docs and D-003/D-011 hold. The outcome is stored under the `projectId` sent; one whose doc is indexed in a different project never counts toward either project's candidate rules. `suggested` and `kept` are each at most `MNEMOSYNE_MAX_LEARN_CHARS` (default 20000) characters, larger is `413 payload_too_large`. Outcomes are kept for `MNEMOSYNE_LEARN_RETENTION_DAYS` (default 180) and removed with their doc (D-010); candidate rules are recomputed from what is kept. Examples are shown only to callers who see the project and may read `Doccontent.plainText` (D-011). Rejections and accepts count toward contradictions, never toward support. Expired outcomes count toward neither. |

---

### D-015 — Search: Postgres full-text plus pgvector, fused by reciprocal rank, with a local embedding model

| | |
|---|---|
| Status | Proposed |
| Decision | `GET /search` searches the Gaia sources (D-010) by keyword and by meaning and fuses the two lists with **reciprocal rank fusion** (score = Σ 1 / (60 + rank) over the lists a hit appears in). Keyword search is Postgres full-text (`tsvector` with the `simple` configuration so identifiers are not stemmed, ranked by `ts_rank_cd`); semantic search is pgvector cosine distance over an HNSW index. Each indexed unit (D-011: record × field, long text split into chunks of about 1000 characters on paragraph boundaries) has one row with its text, `tsvector` and a `vector(768)` embedding. Embeddings come from **fastembed** running `nomic-ai/nomic-embed-text-v1.5` in process (ONNX, CPU), as Ares does, with the model's `search_document:`/`search_query:` prefixes; the model id is env (`MNEMOSYNE_EMBEDDING_MODEL`) and must give 768 dimensions. When the model is unavailable (not downloaded, fails to load, embedding errors), search runs keyword-only and says so (`mode: "keyword"`); rows not embedded yet are still found by keyword and are embedded by the embedding step (D-010). Visibility is applied in both lists' SQL before ranking (D-011). |
| Rationale | Keyword search finds exact identifiers (`dateCreated`, `am-5416`) that embeddings blur; embeddings find the issue that says the same thing in other words. RRF fuses ranks without calibrating two unrelated score scales. Using Ares's model and library keeps one embedding stack in the workspace, needs no provider or network per query, and its 768 dimensions fit pgvector's HNSW limits. Degrading to keyword-only keeps search useful when the model is missing, as Clio's ungrounded label does. |
| Implications | New runtime dependency **fastembed**: this record proposes it, it is not approved here; the issue that adds it asks the reviewer for explicit approval and pins it; the model files are downloaded at image build or first start, never in tests (a fake embedder). Amends D-002: the search chunks are the only vector column. Changing the model or its dimension re-embeds every row (a migration plus a background re-embed). Code facts are not searched in v2; `facts` serves them. |

---

### D-016 — CORS for Prometheus, origins from env

| | |
|---|---|
| Status | Proposed |
| Decision | The REST routes answer cross-origin requests only from the origins listed in `MNEMOSYNE_CORS_ORIGINS` (comma-separated, exact matches, no wildcards; empty by default, which turns CORS off). Allowed methods are `GET`, `POST` and `OPTIONS`, allowed request headers `Authorization` and `Content-Type`; credentials (cookies) are not allowed, since callers send bearer tokens. `/mcp` and `/health` get no CORS headers. |
| Rationale | Prometheus calls `search` and `conflicts` from the browser with the user's token, so its origin must be allowed; listing origins in env keeps local, test and production apart without code changes, and an empty default keeps a fresh deployment closed. |
| Implications | Access is still decided by the bearer token (D-003, D-011); CORS only lets the browser make the call. |

---

## Open questions

- How repository credentials are entered and by whom (D-004): admin API, CLI, or a Gaia-side flow that never stores them.
- Whether `validate` should also check relations and field types in v1, or only field roles.
- The exact shape of `readable` in Gaia's introspection (D-011) is Gaia's to settle in the agaia request; Mnemosyne needs resource → readable field names, and treats a missing key as "nothing readable".
