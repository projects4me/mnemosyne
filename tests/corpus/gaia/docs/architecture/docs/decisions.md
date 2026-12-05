# Docs Decisions

Agreed decisions for the Docs module in Gaia. Add a new decision whenever behavior is agreed or changed.

| Field | Value |
|-------|-------|
| Status | In progress |
| Scope | Gaia backend, `Doc` resource |
| Primary code | `app/metadata/model/Doc.php`, `app/api/v1/controllers/DocController.php`, `core/mvc/models/behaviors/docBehavior.php`, `core/mvc/models/behaviors/doccontentBehavior.php` |

---

## Architecture decisions

### D-001 — Docs is independent of Wiki

| | |
|---|---|
| Status | Accepted; consequence settled by D-009 (Wiki is dropped, nothing is migrated) |
| Decision | Docs is a new, independent module built from scratch. It shares no code or tables with Wiki, beyond the generic Tag/Tagged tagging. |
| Rationale | Wiki is kept unchanged while Docs is built, so neither module constrains the other. |
| Consequence | Once the Docs module is complete, the Wiki code is retired. Whether existing wiki content is migrated into Docs or dropped is decided at retirement, once the Docs body format is settled. |

### D-002 — The Yjs state in Doccontent is the master copy

| | |
|---|---|
| Status | Accepted |
| Decision | A doc's content lives in its own resource, `Doccontent`. The Yjs state is the master copy. `html` and `plainText` are derived copies for export, search and AI, written by the collab server and never edited directly. The state is base64 in a text column because the REST API is JSON. |
| Rationale | Autosaves are frequent and large. Keeping them off the `Doc` row means they do not rewrite the doc metadata, are not copied into the audit log (`Doccontent` has no `auditBehavior`) and never travel with list queries of docs. |
| Consequence | `Doc` has no body field. Anything that needs the text reads the derived copies, and a change to the state is followed by a rewrite of both. |

### D-003 — Content is written with the connected user's own token

| | |
|---|---|
| Status | Accepted |
| Decision | The collab server saves content with the token of the user who is connected, not with a service account. |
| Rationale | Gaia ACL (`doccontent.*` through the project group) and `modifiedUser` stay authoritative, so the content has the same access rules and audit trail as any other resource. |
| Consequence | A user without `doccontent.update` cannot change content through the collab server either. |

### D-004 — One merged snapshot row per doc, no update log

| | |
|---|---|
| Status | Accepted |
| Decision | A doc has one `Doccontent` row holding the merged Yjs state. Gaia enforces this: a second row for the same `docId` fails validation, and the unique index on `docId` backs it up against concurrent creates. A deleted row still counts, so a doc whose row was deleted cannot get a second one; restoring a deleted row is not part of this resource yet. |
| Rationale | An update log grows without bound and needs compaction. Version history is out of scope for now. |
| Consequence | Version history, if wanted, is a separate resource later. |

### D-005 — A locked doc's content is read-only; only its owner or a project admin changes the lock

| | |
|---|---|
| Status | Accepted |
| Decision | While `Doc.locked` is true, its `Doccontent` row cannot be created or changed (`doccontentBehavior` fails validation, 422) or deleted (its `beforeDelete` cancels the delete before the soft delete runs, 409). Only the doc's stored `ownerId`, or a user whose ACL allows `project.update` (the project admin capability, as in RBAC D-052 privilege is a grant, not a role name), may change `locked`; `docBehavior` fails validation (422) for anyone else. The same rule guards a change of `ownerId`, and the owner is read from the stored row, so an editor cannot make itself the owner and then change the lock. Every other doc write still needs `doc.update`, and content writes `doccontent.update`, like any resource. |
| Rationale | Gaia owns authorization (D-003), so the collab server and the UI cannot be trusted to honor the lock. A validation rule in the model's behaviour holds for every write path, not only REST. |
| Consequence | Outside a request (no ACL loaded, e.g. a workflow) only the owner may change the lock. Under the permissive resolution mode (RBAC D-011) a role with no row for `doc.update` or `doccontent.update` is allowed, so a role meant to only read or create docs needs explicit deny rows. |

### D-006 — Version history is a separate Docversion resource

| | |
|---|---|
| Status | Proposed |
| Decision | A doc's version history lives in its own resource, Docversion. Each version is a full snapshot of the Yjs state, with a kind (auto, named, checkpoint or restore), its author and an optional name. Older versions are thinned over time, so auto versions grow sparser with age while named versions are kept (retention policy: D-010). `Doccontent` stays one merged state. |
| Rationale | Full snapshots restore without replaying anything, and keeping them in their own resource leaves `Doccontent` small and the merged state the single master copy (D-002). |
| Consequence | D-004 is unchanged: Docversion is the "separate resource later" it names. Restoring a version writes its state back into `Doccontent` and records a version of kind restore; like any content write, a restore is refused while the doc is locked (D-005). |

### D-007 — AI changes enter a doc only through the doc server

| | |
|---|---|
| Status | Proposed |
| Decision | Agents never write `Doccontent`, its `html` or its `plainText` directly. They send intents to the doc server, which applies them to the doc as suggestions or notes that a person accepts or rejects (Hermes D-027). |
| Rationale | The doc server holds the live Yjs state, so only it can merge an AI change with what people are typing at the same moment. Making every AI change a suggestion keeps a person in charge of what the doc says. |
| Consequence | No agent or service needs write access to `Doccontent`. An accepted suggestion is saved like any other edit, with the accepting user's token (D-003) and under the doc lock (D-005). |

### D-008 — Docassist is a request log and budget

| | |
|---|---|
| Status | Proposed |
| Decision | Docassist records each AI request on a doc. Gaia checks access, rate and budget, records who the agent acted for, forwards the request to Ares and answers 202. The result arrives in the doc live, through the doc server (D-007). Docassist never returns content for the browser to apply. |
| Rationale | Gaia owns authorization and accounting, so the request is checked and logged there. Returning content to the browser would give the AI a second write path that bypasses the doc server. |
| Consequence | The browser shows a pending request until the suggestion appears in the doc. The log gives the rate and budget checks their counts and keeps an audit trail of who asked for what. Ares taking the request moves the row to sent; Ares unavailable or refusing it moves the row to failed (ares_unavailable, ares_refused) and the create answers 502, never success. |

### D-009 — Wiki is dropped

| | |
|---|---|
| Status | Proposed |
| Decision | Wiki is retired without migrating its content into Docs. |
| Rationale | A migration would need a converter from wiki markup to the Yjs state (D-002). Dropping the content keeps the retirement a clean removal. |
| Consequence | This settles the open question in D-001's consequence; D-001's decision text is left as written, and only its Status points here. The Wiki code and tables are removed when Docs is complete. |

### D-010 — Version retention thins old versions with a hard delete

| | |
|---|---|
| Status | Proposed |
| Decision | The `docs.reconcile` schedule thins each doc's versions, with ages from `dateCreated` in UTC. Named and restore versions are always kept. Auto and checkpoint versions under 24 hours are all kept; from 24 hours to 7 days one per clock hour is kept; from 7 to 90 days one per day; over 90 days one per ISO week. In each bucket the latest is kept, auto and checkpoint together. Docversionstate rows no Docversion points at and older than 1 hour (the second create failed) are removed too. Thinned versions and their states are hard-deleted, in batches of 500 versions, one transaction per batch. A version a restore points at is also kept. |
| Rationale | Version history must not grow without bound, and the goal of thinning is to reclaim space, which a soft delete would not do. The selection is a pure function of a doc's versions and the time, and repeating it finds nothing more, so the handler needs no stored progress and stops at the deadline. |
| Consequence | This is a deliberate exception to Gaia's soft-delete rule, limited to Docversion and Docversionstate rows. A removed version cannot be restored. |

### D-011 — A Docassist request over a project limit is saved as rejected and answered 429

| | |
|---|---|
| Status | Proposed |
| Decision | A Docassist create checks the project's Projectai limits in the order user_rate, project_rate, user_budget, project_budget; an empty limit is skipped and a limit is hit when the usage has reached it. A rate counts the requests of the rolling last hour, rejected ones not counted; a budget sums `costUsd` of the current calendar month in UTC. A request over a limit is still saved, with status `rejected` and the limit's code as `reason`, and the create answers 429 naming the reason, the limit and the Docassist id; it is never forwarded to Ares. Access refusals (no edit permission, a locked doc, AI off) stay plain errors with no row. The check lives in `DocassistLimits`, called from `docassistBehavior`; `DocassistController` only turns the rejected row into the 429. The count and the insert run in one transaction under a per-project advisory lock (`pg_advisory_xact_lock`), taken in `DocassistUsage`. |
| Rationale | Saving refused requests keeps usage and abuse in one log. Not counting rejected rows for a rate means retries while blocked do not extend the block. The lock stops two requests at once from both taking the last free slot. |
| Consequence | A budget is soft by the requests in flight: their cost is only known when they finish, so requests accepted under the budget can together end up over it. A limit of 0 refuses every request. |

### D-012 — A Docassist ask may carry the person's selection as blockIds

| | |
|---|---|
| Status | Proposed |
| Decision | `Docassist.blockIds` is optional: a JSON list of 1 to 50 editor block ids (12 characters of `[0-9a-z]`, Hermes contract §2.1), consecutive blocks in doc order as the client sends them. It is only for kind `ask`; on `review` a non-empty list is refused with 422. Gaia validates the format and count only and stores it unchanged, an empty list as null. It is fixed after create. The forward to Ares (`POST /clio/requests`) adds `blockIds`; omitted or empty means no selection. |
| Rationale | Clio's Ask rewrites what the person selected and needs to know where to put the answer. Existence of the blocks is the collab server's to check, as it owns the doc state (D-007). |
| Consequence | Ares and Gaia change together: Ares accepts the field. The Prometheus Ask menu that sends it comes later (aprom-4540). |
