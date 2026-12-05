# RBAC Decisions

Agreed authorization decisions for Gaia. This file is the living source of truth for RBAC behavior. When RBAC work is complete enough, test cases will be generated from these decisions.

| Field | Value |
|-------|-------|
| Status | In progress |
| Scope | Gaia backend authorization |
| Primary code | `core/libs/security/Acl.php`, `app/models/Permission.php`, `core/mvc/controllers/RestController.php` |

---

## How to use this file

- Add a new decision whenever behavior is agreed or changed.
- Prefer concrete expected outcomes (request → response) over implementation detail.
- Mark open questions separately so they are not treated as settled policy.
- Do not invent tests from open questions.

---

## Architecture decisions

### D-001 — Split policy from persistence

| | |
|---|---|
| Status | Accepted |
| Decision | Authorization policy lives in `Gaia\Libraries\Security\Acl`. `Permission` is a persistence/query model only. |
| Rationale | Keep REST controllers thin and keep allow/deny logic out of the Active Record model. |
| Implications | RestController wires HTTP context into `Acl` and registers the request-scoped `acl` service in DI. Field filtering uses `Acl`, not `Permission`. |

### D-002 — RestController stays HTTP-focused

| | |
|---|---|
| Status | Accepted |
| Decision | `RestController::authorize()` only authenticates the request, maps the action to a permission flag, and delegates RBAC decisions to `Acl`. |
| Rationale | RBAC rules will grow; controller code should not accumulate policy branches. |
| Implications | Model access, relationship filtering, related-route access, and field ACL are owned by `Acl`. |

### D-003 — Permission model loads effective rows only

| | |
|---|---|
| Status | Accepted |
| Decision | `Permission::loadEffectivePermissions($userId)` loads the effective permission rows keyed by resource entity once per user. It does not throw access exceptions or filter API responses. |
| Rationale | Data loading and policy evaluation are separate concerns. |

---

## Access evaluation decisions

### D-010 — Binary permission flags with legacy normalization

| | |
|---|---|
| Status | Accepted |
| Decision | Runtime flags are treated as allow (`1`) or deny (`0`). Legacy non-zero values and `null` normalize to allow. Empty string normalizes to deny. |
| Rationale | Preserve current stored data behavior until a migration cleans legacy values. |
| Implications | Tests must cover `0`, `1`, `null`, empty string, and legacy values such as `2`. |

### D-011 — Catalog defaults materialize at role create; missing rows follow live mode

| | |
|---|---|
| Status | Accepted |
| Decision | On role create, `RolePermissionSeeder` writes an explicit permission row for every resource in the current ACL catalog (module actions + field get/create/update triples). Seed values come from the then-current `system.acl.resolutionMode`: **permissive** → allow / field `write`; **restrictive** → deny / field `none`. Role **name** does not change the seed (privilege is capability in stored grants, D-052). After seeding, those rows are durable — flipping resolution mode later does **not** rewrite or reinterpret them. If a resource has **no** permission row for the user/role context (catalog growth, unseeded legacy roles, role-less users), access still follows live mode: allow under permissive, deny under restrictive. |
| Rationale | Administrators need each role’s birth catalog to be explicit and durable, while new catalog entries keep the same missing-row backend model until an admin sets them. |
| Implications | Permission unset/delete must become explicit deny / field `none` (D-037), not row removal that resurrects live-mode gaps for formerly seeded resources. Existing roles are not auto-backfilled. |

### D-012 — Direct resource denial returns 403

| | |
|---|---|
| Status | Accepted |
| Decision | When the user is denied the mapped action on the base resource, the API throws `Gaia\Exception\Access` (HTTP 403). |
| Examples | `GET /api/v1/issue` with `Issue.readF = 0` → 403. |

### D-013 — Action mapping for REST verbs

| | |
|---|---|
| Status | Accepted |
| Decision | REST actions map to permission flags as follows: |

| REST action | Permission flag |
|-------------|-----------------|
| `get`, `list`, `related` | `readF` |
| `post` | `createF` |
| `put`, `patch` | `updateF` |
| `delete` | `deleteF` |

### D-014 — Multiple role flags use a selectable resolution mode

| | |
|---|---|
| Status | Accepted |
| Decision | `Acl` combines normalized flags from all applicable roles using an explicit resolution mode. The same mode also seeds catalog defaults at role create (D-011) and resolves missing rows when no grant exists. |
| Permissive | Any applicable role with `1` allows access. Missing rows allow. Access is denied only when permission rows exist and none allow it. |
| Restrictive | Any applicable role with `0` denies access. Missing rows deny. Access is allowed only when permission rows exist, at least one allows it, and none deny it. |
| Default | `permissive`, preserved as `system.acl.resolutionMode`. |
| Configuration | Read from `system.acl.resolutionMode` (server-side config only; not required on the Systemsetting API for clients). Selectable at runtime via the `Acl` constructor or `setPermissionResolutionMode()`. Flipping the mode does **not** rewrite stored permission rows. |
| Developer API | `Acl::RESOLUTION_PERMISSIVE` / `Acl::RESOLUTION_RESTRICTIVE`; `Acl::resolveConfiguredResolutionMode()` reads config; `setPermissionResolutionMode()` overrides in-process. |
| Project scope | `Permission` must return permission rows for every role the user holds in the selected project; `Acl` owns their aggregation. |

---

## Relationship access decisions

### D-020 — Same related-model permission for direct and embedded access

| | |
|---|---|
| Status | Accepted |
| Decision | Relationship data is authorized against the related model's permission for the same action, not against a separate relationship resource. |
| Examples | Project `issues` is authorized with `Issue.readF`. Project `members` (hasManyToMany) is authorized with `User.readF` (secondary/API-visible model). |

### D-021 — Unauthorized eager relationships are omitted, not fatal

| | |
|---|---|
| Status | Accepted |
| Decision | If the user cannot perform the action on a related model requested through `rels` / `include`, that relationship is dropped from the authorized relationship list. The parent resource remains accessible. |
| Examples | User may read Project, may not read Issue. `GET /api/v1/project?rels=issues` → 200 with Project, without `issues` linkage or Issue records in `included`. |

### D-022 — Filter before query construction

| | |
|---|---|
| Status | Accepted |
| Decision | Unauthorized relationships are removed before model query/joins run. |
| Rationale | Avoid unnecessary joins and prevent request parameters from reintroducing denied relationship data. |
| Implications | `getAction` / `listAction` consume `$authorizedRels` from `authorize()` instead of re-parsing raw request params after authorization. |

### D-023 — Related-resource route is direct access

| | |
|---|---|
| Status | Accepted |
| Decision | `GET /api/v1/{resource}/{id}/{relation}` is authorized as direct access to the related model. Denial throws 403. |
| Rationale | That route returns the related model's own data, not an embedded parent relationship payload. |
| Examples | `GET /api/v1/project/{id}/issues` with `Issue.readF = 0` → 403. |

### D-024 — Mixed sibling relationships are filtered independently

| | |
|---|---|
| Status | Accepted |
| Decision | Each requested relationship alias is evaluated independently. Allowed aliases are kept; denied aliases are dropped. |
| Examples | `rels=issues,members` with Issue denied and User allowed → response may include `members`, must not include `issues`. |

### D-025 — Canonical relationship request parsing

| | |
|---|---|
| Status | Accepted |
| Decision | Relationship aliases are parsed once, trimmed, de-duplicated, and action-aware: |
| Details | - `get`: merge `rels` and `include` |
|  | - `list` and other non-related actions: use `rels` only |
|  | - `related`: use the route `relation` segment and authorize it as direct related-model access |

### D-026 — Current loader depth is one relationship level

| | |
|---|---|
| Status | Accepted (current capability) |
| Decision | Gaia currently loads sibling, one-level relationships only. Dotted/chained paths are not supported by the loader and remain invalid. |
| Implications | Relationship ACL authorizes every alias the loader accepts. Nested leakage through multi-level expansion is out of scope until chained loading exists. |

### D-027 — Unauthorized query criteria deny the request

| | |
|---|---|
| Status | Accepted |
| Decision | A model or field referenced in `query`, `sort`, `group`, or `having` must be authorized for the current action. Unauthorized active criteria cause HTTP 403 before query construction. |
| Rationale | Filtering, ordering, or grouping by protected data can disclose it indirectly. Silently removing a criterion can also change boolean query semantics. |
| Behavior | Passive unauthorized `rels` / `include` values are still omitted under D-021. If the same relationship is used by both an eager relationship and an active clause, active usage wins and the request is denied. |
| Error | Use a generic access-denied message that does not identify the protected model or field. |
| Validation | Unknown aliases remain the responsibility of normal query validation; ACL only evaluates the base model and relationships known through metadata. |

---

## Authorization group decisions

### D-028 — Module-level authorization groups

| | |
|---|---|
| Status | Accepted |
| Decision | A model may declare authorization groups in metadata. Access to the model requires the requested `{module}.{action}` **and** `{group}.get` for every listed group. |
| Marker | `'acl' => ['group' => true]` marks a model as an authorization group (initially `Project`, `Conversationroom`). |
| Dependencies | `'acl' => ['groups' => ['Project', ...]]` lists required groups on dependent models. |
| Evaluation | Centralized in `Acl::isModelActionAllowed()` — no record/parent-ID checks; no FK auto-discovery. |
| Examples | Issue/Wiki/Milestone (and other project child modules from Prometheus `app.project.*`) with `groups => ['Project']`: `{module}.get=1` and `project.get=0` → deny. Comment with `groups => ['Project', 'Conversationroom']`: all three of `comment.*`, `conversationroom.get`, and `project.get` must allow. |
| Relationships | Eager `rels` omit a related alias when the related model or any of its groups fails. Related routes and active query clauses deny (403) under the same rule. |

---

## Field access decisions

### D-030 — Field denial omits attributes; it does not 403 the resource

| | |
|---|---|
| Status | Accepted |
| Decision | Denied field resources use action-based identity `{module}.{field}.{action}` (e.g. `issue.subject.get`). On read with a default/full select, denied attributes are **omitted** from the JSON:API attributes object (key absent, not set to `null`). They do not deny the parent resource. |
| Owner | `Acl::filterAuthorizedFields()` (pre-query SELECT discard) and response preparation (`applyACLOnFields` / `filterFieldsByACL` as defense-in-depth). |
| Legacy | Do not keep `Model.field` (e.g. `Issue.subject`) as a long-term identity. |

### D-031 — Field identity and allowed field actions

| | |
|---|---|
| Status | Accepted |
| Decision | Field resource names are `{module}.{field}.{action}` with actions limited to `get`, `create`, and `update`. There is no field-level `delete` (module `*.delete` only). Catalog entries are **business attributes** from model metadata for ACL-allowed models. |
| Catalog exclusions | Structural linkage (D-035); fields with `'acl' => false`; `'secure' => true`; `'linkedTo'` derived/display fields. |
| Storage | Same `permissions` table (`resourceName` + `allowed` + `roleId`). |

### D-032 — Module action is a prerequisite for field access

| | |
|---|---|
| Status | Accepted |
| Decision | Field access requires the matching module action first: e.g. `issue.get` before any `issue.*.get`, `issue.create` before any `issue.*.create`, `issue.update` before any `issue.*.update`. |
| Implications | `Acl::isFieldActionAllowed` checks module then field resource. |

### D-033 — Denied fields in `fields=` are omitted (not 403)

| | |
|---|---|
| Status | Accepted |
| Decision | When the client names fields in `fields=`, each field is authorized with `get` the same as a default select: **allowed fields are kept; denied fields are dropped from the SELECT**. The request is **not** denied with HTTP 403 for field ACL. |
| Rationale | Field denial must not surface as Access Denied; silent omit is consistent for default select and explicit `fields=`. |
| Owner | `Acl::filterAuthorizedFields()` via `Query::filterFieldsByAcl()`. |
| Contrast | Unauthorized fields in `query` / `sort` / `group` / `having` still 403 (D-036) — those change result membership/order. |

### D-034 — Denied field in write body is discarded

| | |
|---|---|
| Status | Accepted |
| Decision | When a denied field attribute is present in a POST (`create`), PUT, or PATCH (`update`) body, that attribute is **removed** before assign/save. The request continues for allowed fields. HTTP 403 is reserved for module-level action denial (`issue.create` / `issue.update`), not field denial on write. |

### D-035 — id and linkage FKs bypass field ACL

| | |
|---|---|
| Status | Accepted |
| Decision | Structural linkage fields always remain selectable and are not subject to field deny (catalog omit + runtime bypass). Includes: `{Model}.id`; fields marked `identifier` / `relatedIdentifier`; belongsTo/hasOne `primaryKey` FKs; and any attribute whose name ends in `Id` (e.g. `roleId`, `projectId`, `typeId`) even when relationship metadata is incomplete. |
| Owner | `AclMapCatalog::getStructuralFieldNames()` / `isStructuralFieldName()`; `Acl::isStructuralField()` delegates to the same rules. |
| Rationale | Relationship wiring must not depend on field-ACL grants. Incomplete metadata previously leaked FKs like `permission.roleId` and `issuetype.projectId` into the permission UI. |

### D-036 — Field denial in query clauses returns 403

| | |
|---|---|
| Status | Accepted |
| Decision | A field referenced in `query`, `sort`, `group`, or `having` must be authorized for field `get` (in addition to the related module action). Unauthorized active field criteria cause HTTP 403. Criteria are never silently removed. |
| Relationships | Extends D-027 to cover field-level resources. |

### D-037 — Field access modes (None / Read Only / Write + Read)

| | |
|---|---|
| Status | Accepted |
| Decision | Field ACL is administered as one of three modes per field, not as independent get/create/update toggles. Modes expand to stored `{module}.{field}.{action}` flags: **None** → get/create/update = 0; **Read Only** → get = 1, create/update = 0; **Write + Read** → get/create/update = 1. There is no write-only mode — write always includes read. |
| API surface | Clients see/write one permission per field: `resourceName = {module}.{field}` (e.g. `issue.subject`) with `allowed` ∈ `''` \| `none` \| `read` \| `write`. Direct writes to `{module}.{field}.{get\|create\|update}` are rejected. |
| Storage | Same action triples in `permissions` (`issue.subject.get`, `…create`, `…update`). `Permission::expandFieldAccessMode` / `deriveFieldAccessMode` and `PermissionController` own collapse/expand. Unset (`allowed=''`) and DELETE coerce to **`none`** (triples = 0) — rows are never removed so live mode cannot reinterpret a cleared grant. |
| Evaluation | If create or update is **explicitly** allowed (`allowed = 1`), field `get` is also allowed (write⇒read). Missing write rows do not promote get (preserves D-011 / explicit deny). |
| Implications | After PATCH/POST, no special read-after-write path is required: a writable field is always readable under this combo. Frontend sends one request per field mode change. |

---

## Administration and bootstrap decisions

### D-050 — Retire the "Global" default role

| | |
|---|---|
| Status | Accepted |
| Decision | There is no default role automatically created or assigned on user creation. The *GlobalroleComponent* behavior (`app/api/v1/controllers/components/`, removed in #170) is removed, along with its wiring on `UserController::$uses`. Existing `Global` role memberships, its permission rows, and the role itself are removed through data/ops cleanup (a dedicated CLI cleanup task is deferred). |
| Rationale | Role assignment is explicit (userrole API / role detail UI / optional role picker on user create). An implicit default membership is a silent, unaudited access grant that no longer matches the action-based RBAC model. |
| Implications | A newly created user has zero roles unless one is explicitly assigned. Under D-011 (missing permission row means allow), a role-less user is not automatically locked out of anything — this is unchanged legacy behavior and is tracked as an open question below, not solved by this decision. |

### D-051 — "Admin" is a bootstrap role, not a policy bypass

| | |
|---|---|
| Status | Accepted |
| Decision | A role named `Admin` is the conventional bootstrap full-catalog administration role in baseline dump / ops data. It is **not** privileged by name at create or evaluation time: `RolePermissionSeeder` seeds it like any other role from the then-current resolution mode, and `Acl` never treats a role name as an automatic allow. Admin-capable access is exactly what `permissions` rows grant (D-052). Existing Admin grants remain dump/ops managed for pre-existing installs; no automatic backfill. |
| Rationale | Keeps a single enforcement path (`Acl` + `permissions` rows). Avoids a second, implicit definition of "administrator" living in role names or outside the permission store. |
| Implications | Creating or renaming a role to `Admin` under restrictive mode does not grant power — operators must raise grants (or create under permissive) like any other role. Catalog growth gaps follow live mode (D-011) until refreshed. Renaming, editing, or deleting the bootstrap `Admin` role is permitted subject to D-052. |

### D-052 — Security-core lockout invariant (capability-based, not a role flag)

| | |
|---|---|
| Status | Accepted |
| Decision | No *isSystem* (or similar) column exists on `roles`. Instead, a role is **admin-capable** when it has no explicit deny (`allowed` normalizing to `0`, including `''`) for any of the fifteen lockout-covered resource names `{permission,role,userrole}.{get,create,update,delete}` plus `user.{create,update,delete}` (`user.get` is out of scope) — a missing row is capable under the default permissive resolution mode (mirrors `Acl::isResourceAllowed()`/D-011/D-014). The system must always have at least one non-deleted role that is admin-capable **and** has at least one **usable** `user_roles` membership (non-deleted assignment whose user is non-deleted and `accountStatus` is `Active`, case-insensitive). `Gaia\Libraries\Security\AclLockoutGuard` (`core/libs/security/AclLockoutGuard.php`) is the single implementation of this predicate. |
| Enforced at | `RoleController::deleteAction()` (role delete), `PermissionController::assertAclLockoutSafe()` (a lockout-covered resource write that would set an explicit deny), `UserroleController::deleteAction()` (removing the last usable membership of the last capable role), `UserController::patchAction()` / `deleteAction()` (deactivating or deleting the last usable member of the last capable role). Each simulates the pending change and rejects with `Gaia\Exception\Permission` (422) when no role would remain capable-with-a-usable-member. |
| Rationale | Consistent with action-based RBAC: capability lives in `permissions` rows, not in role metadata. Supports renaming/replacing/deleting the bootstrap `Admin` role, or having multiple admin-capable roles, as long as the invariant holds. Avoids a second, role-flag-based source of privilege alongside the permission store. Includes `user` write actions so the last capable role cannot lose the ability to create/update/delete users while still administering ACL. Membership must be *usable* so deactivating (`accountStatus` away from Active) or deleting the sole active admin cannot lock operators out while a dormant `user_roles` row still exists. |
| Non-goals | Granting/removing access to modules *other than* `permission`, `role`, `userrole`, and `user` write actions is never blocked by this invariant. `user.get` and field ACL on these modules are out of scope for the predicate. Only `accountStatus` Active (case-insensitive) counts as usable; other statuses (`invited`, `Inactive`, etc.) do not. This decision assumes the default `RESOLUTION_PERMISSIVE` mode; if restrictive mode is ever exposed through configuration (Phase 3 of the implementation plan), the predicate must be revisited. |
| Examples | Two roles both admin-capable with Active members → deleting one succeeds. One capable role with one Active member → deleting it, demoting its `permission.delete` or `user.delete` to `0`, removing its last `userrole` membership, or setting that member's `accountStatus` to a non-Active value are all rejected (422) with a message naming the requirement, not the specific role. Denying only `user.get` does not remove capability. Inactive/`invited` memberships never satisfy the invariant. |

### D-053 — Optional role assignment on user create

| | |
|---|---|
| Status | Accepted |
| Decision | Role assignment on user creation remains optional on both frontend (Prometheus `prometheus/app/controllers/app/user/create.js`) and backend (no implicit role created). A user may exist with zero `user_roles` memberships. |
| Rationale | Matches retiring the Global default (D-050); administrators choose roles explicitly through the existing optional picker or later assignment via the role detail page. |
| Implications | Default-allow vs default-deny for missing permission rows (D-011) still determines what a role-less user can do; that remains an open question, not resolved here. |

### D-054 — ACL administration authorized like any other module

| | |
|---|---|
| Status | Accepted |
| Decision | *AclAdminController* and its role-name-based *checkAdminAccess()* bypass are removed. `PermissionController` extends `RestController` directly and is authorized the same way as every module: through `RestController::authorize()` resolving `permission.{get\|create\|update\|delete}` against the requesting user's effective permissions. |
| Rationale | Removes a second, disabled admin gate (`return true;`) in favor of the one enforcement path the rest of RBAC already relies on. A role only administers permissions if it actually holds `permission.*` grants (as `Admin` does via D-051). |
| Implications | Any role granted `permission.*` / `role.*` / `userrole.*` / `user.{create,update,delete}` can administer security-critical modules — by design (D-052 guards against losing every such role, not against there being more than one). |

---

## Testing posture

### D-040 — Defer comprehensive RBAC tests until RBAC surface is more complete

| | |
|---|---|
| Status | Accepted |
| Decision | Do not build the full unit/api-tester matrix yet. Continue RBAC implementation, keep this decisions file current, then generate tests from the final set of decisions. |
| Rationale | Nearby RBAC work will still change boundaries (project scope, row-level rules, more route cases). Early broad tests would churn. |

### D-041 — Future test generation source

| | |
|---|---|
| Status | Accepted |
| Decision | This markdown file is the source for later test generation. Each accepted decision with concrete request/response examples should become one or more automated cases. |

---

## Expected scenarios already agreed

These scenarios are settled and should become tests later:

1. **Direct Issue read denied**
   - Given `Issue.readF = 0`
   - `GET /api/v1/issue` → 403

2. **Project with unauthorized issues relationship**
   - Given `Project.readF = 1`, `Issue.readF = 0`
   - `GET /api/v1/project?rels=issues` → 200 Project, no `issues`, no Issue in `included`

3. **Project with authorized issues relationship**
   - Given `Project.readF = 1`, `Issue.readF = 1`
   - `GET /api/v1/project?rels=issues` → 200 Project including issues data when present

4. **Related route denied**
   - Given `Issue.readF = 0`
   - `GET /api/v1/project/{id}/issues` → 403

5. **Mixed relationships**
   - Given Issue denied, User allowed
   - `GET /api/v1/project/{id}?rels=issues,members` → members may appear; issues must not

6. **Unauthorized relationship used by a query clause**
   - Given `Issue.readF = 0`
   - A Project request filtering, sorting, grouping, or applying `having` through `issues.*` → 403

7. **Unauthorized field used by a query clause**
   - Given the related model is readable but its referenced field is denied (`{module}.{field}.get = 0`)
   - A request using that field in `query`, `sort`, `group`, or `having` → 403

8. **Denied field on default read**
   - Given `issue.subject.get = 0` and `issue.get = 1`
   - `GET /api/v1/issue/{id}` → 200; `subject` attribute key omitted

9. **Denied field in `fields=` is omitted**
   - Given `issue.subject.get = 0`, `issue.description` readable
   - `GET /api/v1/issue?fields=Issue.subject,Issue.description` → 200; `subject` omitted, `description` kept

10. **Denied field in PATCH body**
    - Given `issue.subject.update = 0` and `issue.update = 1`
    - `PATCH /api/v1/issue/{id}` with `subject` (and other attrs) in attributes → 200; `subject` discarded, other attrs saved

11. **Module prerequisite for field access**
    - Given `issue.get = 0` (module denied)
    - Field resources under `issue.*` are not usable; parent resource request → 403

12. **Missing field permission row**
    - Given no row for `issue.subject.get` and permissive resolution
    - Field is allowed (D-011)

---

## Record scope decisions

### D-060 — Project.get record scopes (none / all / members)

| | |
|---|---|
| Status | Accepted |
| Decision | `project.get` uses numeric record scopes in `permissions.allowed`: **`0` = none**, **`1` = all**, **`2` = members**. Other module actions remain binary `0`/`1`. UI labels for `project.get` are None / All / Members (`system.acl.scopedApiOptions`); default modules keep Allow / None (`apiOptions`). |
| Boolean gate | Scope `1` or `2` allows the module action; `0` denies (403). Unknown non-zero values on scoped resources do **not** allow. |
| Members filter | Scope `2` restricts Project rows to `memberships` for the current user, and cascades to models with `acl.groups` containing `Project` via `acl.groupKeys` (direct `projectId` or path metadata for Comment/Activity). Scope `1` applies no row filter. |
| Aggregation | Under permissive mode, privilege rank is `1 (all) > 2 (members) > 0 (none)` — not raw numeric max. |
| Seeding | Permissive `RolePermissionSeeder` seeds `project.get` as **`2` (members)**. Existing stored `1` continues to mean all (no migration). Bootstrap Admin dumps that need org-wide access keep/set `1`. |
| Writes | Create/update/delete on Project-grouped models assert the target `projectId` (and existing record) are in scope when `project.get` is members. Creating a Project under members scope remains allowed when `project.create` is granted (onboard membership follows). |
| Implications | `system.acl.scopedResources` lists scoped resource names (`project.get`). RestController applies `Acl::applyRecordScope` / `assertRecordIdInScope` / `assertWriteInScope`. Membership predicates and project-id resolution live on `Gaia\MVC\Models\Project`; `Acl` only orchestrates when to filter/deny. |

---

## Session decisions

### D-061 — Session expiry is per session and sliding

| | |
|---|---|
| Status | Accepted |
| Decision | A session is the chain of refresh tokens that starts at one password sign-in. Each refresh token stores its own window in `oauth_refresh_tokens` (`rememberMe`, `sessionExpires`); a refresh is refused once the presented token's `sessionExpires` has passed. The window **slides**: a password sign-in opens it, and every refresh opens a new one of `sessionTimeoutForRememberMe` (Remember Me) or `sessionTimeout` days from the time of the refresh, carrying the session's Remember Me flag. A session ends only after that many days without a refresh. |
| Rationale | One expiry per user let any later sign-in without Remember Me (another browser, a tool signing in as the same user) cut every Remember Me session to one day. A sliding window keeps an active sign-in alive for as long as it is used. |
| Implications | `SessionExpiry` owns the window rule; `OAuthServer` checks and slides it, and the OAuth storage (`core/libs/oauth2.0/storage/pdo.php`) writes it with each refresh token. Revoking a user (soft-disable, D-052) still ends every session, because it deletes the user's tokens and the refresh grant rejects inactive accounts. Refresh tokens issued before this change have no `sessionExpires` and fall back to `users.sessionExpires` until they rotate, and keep Remember Me when that expiry lies beyond a normal `sessionTimeout` window. That user column is no longer written at sign-in, but soft-disable still sets it to the past and the legacy fallback still reads it; it is left for removal in a later change. |

---

## Client identity decisions

### D-062 — Every OAuth client has a kind, and client_credentials branches on it

| | |
|---|---|
| Status | Accepted |
| Decision | `oauth_clients.kind` is `app` (people sign in through it with the password grant), `agent` (an agent's client, issued by `AgentCredentials`) or `service` (a `Serviceclient`). The client_credentials grant (`ClientCredentialsGrant`) reads the kind (`ClientKind`) once the secret checks out. A `service` client must pass `ServiceClientGuard`: no user on the oauth client and a live, active `Serviceclient`; its token has **no user_id** and the client's scopes (a requested scope must be part of them). Every other client must pass `AgentLoginGuard::assertClientCredentialsAllowed()`, as before: bound to an active agent user, the token is that user's. An `app` client has no agent user, so it gets nothing, and the agent guard refuses a `service` client whatever user it names. A disabled or deleted service client gets nothing. |
| Rationale | Services (Talos runtimes, Hermes, later Ares) need an identity of their own that can never be taken for an agent, which is a user. Branching on a stored kind, not on whether a user is bound, keeps the two paths apart. |
| Implications | The column defaults to `app`; `db/seeds/oauth_client_kinds.sql` (idempotent) marks existing agent clients `agent`, and `AgentCredentials::issue()` sets it on every issue or rotation. Agent clients not yet marked keep working, because only `service` takes the service path. What a service token may reach on the CRUD resources is D-066. Service secrets are stored hashed like agent secrets: `core/libs/oauth2.0/storage/pdo.php` already checks a secret stored with PHP's password_hash. |

### D-063 — Service clients are not users and are administered by admins only

| | |
|---|---|
| Status | Accepted |
| Decision | A `Serviceclient` (name, kind, status, scopes, last use, oauth client id) has no row in `users`, so it is in no user list or picker. Its kind is a configured kind of service (`config/serviceclients.php`: `runtime`, `hermes`); a client created without scopes gets its kind's defaults (`ServiceClientScopes::defaultsFor()`). The API lists, reads and changes the status (active or disabled) of a client; any other change is refused (400), kind and oauth client id never change (`serviceClientBehavior`), and clients are created by enrollment, not POST. Disabling a client deletes its access tokens. The permissions are granted to admins by hand (no seed). |
| Rationale | A service is infrastructure, not a person or an agent: modelling it as a user would put it in assignment pickers and under user-scoped ACL. |
| Implications | Enrollment, secret rotation and what service tokens may access are later issues. |

### D-064 — Token scopes narrow the actor's ACL

| | |
|---|---|
| Status | Accepted |
| Decision | Effective access is the actor's ACL **and** the access token's scope. A scope word that names a permission (`issue.get`, `comment.create`) or a pattern of them with `*` wildcards within one segment (`issue.*`, `*.get`) narrows the token to the action resources one of its patterns covers. The requested action, related reads (`GET /resource/{id}/{relation}`, D-020) and included relationships (D-021, omitted when not covered) are all held to it. A scoped token can never reach the hard exclusions, whatever its scope: `agentcredential.*`, `serviceclient.*`, enrollment resources (`enrollment*.*`, `serviceenrollment.*`), `role.*`, `userrole.*`, `permission.*` and `agent.create` / `agent.update` / `agent.delete`. Scope words without a dot are not permissions and do not narrow: a token whose scope is empty or only such words (every token today carries the legacy OAuth default scope `application`) keeps the actor's full ACL. |
| Rationale | Delegated agent tokens must never do more than their scopes allow, even when the agent's roles would. Scopes only narrow, so they can never grant what the ACL denies, and the exclusions keep a scoped token away from credentials and the security core (D-052) even under `*.*`. Reusing the permission names as the scope vocabulary means one catalog to read and no mapping to keep in step. |
| Implications | `TokenScope` (`core/libs/security/TokenScope.php`) owns parsing, matching and the exclusion list. `RestController::authorize()` hands the token's scope to `Acl::setTokenScope()` after `verifyResourceRequest`; `Acl::isModelActionAllowed()` and `Acl::checkAccess()` consult it, so every module-action check made through the request's Acl (action, related, rels, clause usage, field prerequisite) is narrowed. Authorization-group checks (`{group}.get`) are not: a token scoped to `issue.get` still reads issues of projects the actor can see without `project.get` in scope. Endpoints outside `RestController::authorize()` (the token endpoint, uploads, previews) are not narrowed. Issuing scoped tokens is a later change; the api-tester `aclScopedToken` profile uses a seeded client whose `scope` column carries the patterns. |

### D-065 — Services introspect any token with a service token

| | |
|---|---|
| Status | Accepted |
| Decision | `POST /api/v1/introspect` accepts a service bearer token: no user, an active service client (`ServiceClientGuard`) and the scope word `token.introspect` itself (`IntrospectionCallerGuard`; a pattern such as `token.*` does not count). Such a caller gets `TokenIntrospection` of the posted token: `active`, `token_type`, `clientId`, `scope`, `exp`, `sub` (user id), `actorType` (`user`, `agent` or `service`), `act` (the service's client id when a service holds a token of an agent, i.e. a delegated token), `projectIds` (memberships, for users and agents) and `serviceKind` (the kind of the service client, for service and delegated tokens). Every active response has these keys (null or empty when they do not apply); an agent's token also carries `agent` and `toolGrants` as before. A missing, expired or revoked token, a disabled or deleted user, agent or service client, an agent token from a client that is not the agent's own, and a service token that names a person are `{"active": false}` with no detail. The `X-Ares-Secret` door (`AresCallerGuard`, `AgentTokenIntrospection`) is unchanged and is taken whenever that header is sent. |
| Rationale | Hermes checks socket tokens with its own service token instead of the user's token and a membership query, so it needs the actor and its projects in one call. Requiring the exact scope word keeps introspection to services granted it (the `hermes` kind's default). |
| Implications | Hermes (A Hermes) switches its socket auth to this response; Ares keeps the shared secret until it signs in as a service client. Delegated tokens (a service client with a user) are issued by the delegation grant; introspection already reports them. |

### D-066 — Service tokens reach only resources that opt in, deny by default

| | |
|---|---|
| Status | Accepted |
| Decision | A token without a user is a service token. `RestController::authorize()` sends it down a path of its own: the token's client must still be an active service client (`ServiceClientGuard::assertServiceTokenAllowed()`, so a disabled or deleted client's tokens fail with 401 even before they are revoked), the client's `lastUsedAt` is stamped, there is **no current user**, and the request is judged by `ServiceAcl` instead of `Acl`. `ServiceAcl` never reads roles, permission rows or the resolution mode. An action resource is allowed only when its model opted in through `acl.service` in its metadata (`actions`, `kinds` of service client) **and** the token's scope covers it (D-064); a service token whose scope names no permission reaches nothing, and the D-064 exclusions still apply. Authorization groups must be open to the service the same way; related reads and includes follow the related model's opt-in; fields of a readable resource are readable (secure fields stay masked). Only `get` may be opened (`ServiceAccess::ACTIONS`); D-068 adds a filtered `update`. Membership record scopes do not apply; a resource may set `acl.service.filter`, a PHQL condition, to limit the rows a service sees (list and get through `aclWhere`, related reads through `assertRecordIdInScope`). Every denial is 401 `Access Denied`; a CSV export is refused (an export belongs to a user). |
| Rationale | Runtimes must read a few things as themselves (delegable agents, specs, grants) without being users. Giving services roles would mix them into RBAC and the resolution mode; an explicit opt-in per resource keeps what they can reach visible in the metadata, and requiring the scope as well keeps each client to what it was issued. Writes stay closed because the write behaviours (`createdUserBehavior`, `modifiedUserBehavior`, `auditBehavior`) stamp a user. |
| Implications | `ServiceAccess` (`core/libs/security/ServiceAccess.php`) reads the opt-ins; `ServiceAcl` (`core/libs/security/ServiceAcl.php`) extends `Acl` and replaces the permission, scope, record-scope and denial steps. With no current user, `currentUserBehavior` sets an empty `gaia.current_user_id`, `LiveEventEnvelope` sends no actor, and `trackLastActivity` does not run. No real resource opts in yet; that is per-resource work. Opening writes to services needs a decision on who the write is stamped as. |

### D-067 — Runtimes act as agents through the agent-delegation grant

| | |
|---|---|
| Status | Accepted |
| Decision | A runtime (a service client, D-063) gets a token acting as an agent through the grant `urn:projects4me:params:oauth:grant-type:agent-delegation`, authenticating with its own client credentials and naming `agent_id` and an optional `scope`. The runtime must be an active service client whose scopes list `agent.delegate` by name (a pattern such as `agent.*` does not count). The agent must be live, its user an active agent, and its `delegationScopes` non-empty. `Agent.delegationScopes` is a JSON list of permission patterns in the token scope vocabulary (D-064); every pattern must contain a dot, and an empty list means the agent cannot be delegated. The requested scope must be covered by the agent's patterns (each requested pattern, read as a name, matches one of them, so `issue.get` and `issue.*` fit under `issue.*` but `*.get` does not); without one the token gets all of them. The token carries the agent user's email as `user_id`, the runtime's `client_id` and the granted scope, lives one hour (`access_lifetime`) and has no refresh token. |
| Rationale | Talos runs Gaia-declared agents and must not hold their secrets: the runtime proves who it is and Gaia decides what it may do as the agent. The scope is always permission patterns, so a delegated token is always narrowed (D-064) and never reaches the hard exclusions; a dot-less word would leave it unscoped, which is why the stored list must not hold one. Keeping the token rows (no purge) leaves a record of which runtime acted for which agent and when. |
| Implications | Amended by D-073: a runtime acts only for the agents of the workspaces bound to it. `AgentDelegationGrant` (`core/libs/authorization/AgentDelegationGrant.php`) is registered in `OAuthServer`; `AgentDelegationGuard` (`core/libs/security/AgentDelegationGuard.php`) checks the runtime and the agent; `AgentDelegationScopes` (`core/libs/agents/AgentDelegationScopes.php`) reads the stored list and works out the granted scope. A service client may use the grant whatever its `grant_types` list (`OAuthServer` gives the storage `kind_grant_types`, read by `Gaia\Libraries\Oauth\Storage\Pdo::checkRestrictedGrantType`), so its scopes alone decide. `delegationScopes` is checked by `agentConfigBehavior` and is writable by holders of `agent.update`; an agent cannot change its own (`AgentEscalationGuard::assertNotOwnAgent`), and scoped tokens never reach `agent.update` (D-064). Disabling a runtime still deletes its tokens (D-063). Any runtime with `agent.delegate` may act for any delegable agent: `agent.delegate` is granted only to runtime clients by admins (D-063), each agent's exposure is bounded by its own `delegationScopes`, and every token row names the runtime. Per-step scopes and binding a runtime to the agents it may run are out of scope. |

### D-069 — Runtimes read the agents they may run

| | |
|---|---|
| Status | Accepted |
| Decision | The `runtime` kind opts in (D-066, `acl.service`, action `get`) on `Agent`, `Agenttool`, `Agentskill` and `Skill`; `GET /agentspec/{agentId}` follows `Agent`'s opt-in (`ServiceAccess::VIEWS`). Each carries a record filter: an Agent is visible only when live, with `delegationScopes` neither empty nor `[]`, and an active (Active or Invited) agent user, the rule of `AgentDelegationGuard::assertAgentDelegable()`; Agenttool and Agentskill rows only for such agents; Skill rows only when such an agent holds them. The runtime kind's default scopes add `agent.get`, `agentspec.get`, `agenttool.get`, `agentskill.get` and `skill.get`. Agentcredential, Useridentity and every other model do not opt in, so they stay denied; a `hermes` token is refused everywhere. |
| Rationale | A runtime discovers its agents from Gaia instead of naming them locally, and sees nothing it could not delegate to anyway. |
| Implications | The filters are literal PHQL in the metadata, because metadata files are also loaded by tools without the autoloader. Skill files (`Upload`, relatedTo `skill`) are not opened: `Upload` is authorized through the `Project` group, which services cannot reach; the skill's `content` is readable. Follow-up if runtimes need the files. |

---

### D-066 — Services enroll themselves; only the request and the poll are anonymous

| | |
|---|---|
| Status | Accepted |
| Decision | No service secret is copied by hand. A service enrolls in the device-authorization style (RFC 8628) through the standard `serviceenrollment` resource: an anonymous `POST` (name, kind) makes a pending `Serviceenrollment` and returns its id, a short `userCode` (`XXX-XXX`, no look-alike characters), `expiresAt` (15 minutes) and a `pollToken`, shown once and stored only as a SHA-256 hash. An admin finds the request with the code the service shows and `PATCH`es its `status` to `approved` or `denied` (only `status` may change; `approvedBy` records who decided). The service polls with an anonymous `GET /serviceenrollment/{id}?pollToken=`; once the request is approved, that poll creates the `Serviceclient` (its kind's default scopes) and its `oauth_clients` row (`ServiceClientCredentials`) and returns `clientId`, `clientSecret` and `serviceClientId` (the `Serviceclient` record id, which the service keeps to rotate its own secret, D-068) this once, and the request becomes `delivered`. The states are `pending → approved | denied | expired` and `approved → delivered | expired` (`ServiceEnrollmentStatus`); a pending or approved request past `expiresAt` is expired and can no longer be approved, denied or delivered. An unknown id and a wrong poll token get the same 404. One IP address may make at most 5 requests in 15 minutes (429 with Retry-After, `EnrollmentRequestLimit`). Anonymous access is per action: a controller lists the actions that need no token in `RestController::$anonymousActions` (here `post` and `get`); its other actions (list, related reads, PATCH) are authorized as usual, so listing and deciding need `serviceenrollment.get` / `serviceenrollment.update`, granted to admins by hand. |
| Rationale | A secret pasted from an admin screen into a service's config is a secret seen by a person and left in shell history and tickets. With enrollment the secret goes from Gaia straight to the service, and the admin only compares a short code. `$authorization = false` is controller-wide, so it would have made listing and approving anonymous too; a per-action list keeps the anonymous surface to the two actions that must be open, inside the standard CRUD routes. |
| Implications | Anonymous writes are saved as the system user (`User::getSystemUser()`); the delivered client is created as the approving admin (`ActingUser`). The rate limit counts by the connection's address (Phalcon's client address, i.e. REMOTE_ADDR; `X-Forwarded-For` is not trusted, so it cannot be spoofed, but callers behind one proxy share a limit), and it counts stored requests before inserting, so concurrent requests from one address may overshoot it by a few: accepted for a limit whose purpose is to stop floods of codes. The poll is a `GET` that changes state (delivery), so clients and proxies must not cache it or retry it blindly; a second poll after delivery returns `delivered` without the secret. The poll token travels in the query string, as the issue asked; callers should not log request URLs. Admins read a request through the list (`GET /serviceenrollment?query=...`), because `GET` by id is the service's poll. Scoped tokens can never reach `serviceenrollment.*` (D-064). Expired requests stay `pending` in storage until polled, so the list shows `expiresAt` for the admin to judge. Enrollment tokens (pre-approved enrollment) and a UI are later issues. |

---

### D-068 — A service rotates its own secret with its service token

| | |
|---|---|
| Status | Accepted |
| Decision | A service replaces its own secret: `PATCH /api/v1/serviceclient/{id}` with only `rotateSecret: true`, sent with its service token, on its own record. The response carries the new secret once (`clientSecret`) and `previousSecretExpiresAt`; the previous secret stays valid for 10 minutes (`ServiceClientSecrets::GRACE_SECONDS`), then is refused. A user cannot rotate a service's secret (403); a service cannot change anything else on the record (401). To allow this, `acl.service` gains three keys and `update` joins `ServiceAccess::ACTIONS`: `filter` may name the calling client with the bound placeholder `:serviceClientId:`; a write action is open only together with a `filter`, and its record must match it (`ServiceAcl::assertWriteInScope()`); `fields` lists the only fields a service may write; `scopes` maps an action to the one scope word that grants it (`TokenScope::names()`, an exact match, so `*.*` or `serviceclient.*` never grant it and the D-064 exclusion of `serviceclient.*` still holds for patterns). Serviceclient opts in with `update`, every kind, `Serviceclient.clientId = :serviceClientId:`, `rotateSecret` and `serviceclient.rotate`, and every kind's default scopes (`config/serviceclients.php`) include `serviceclient.rotate`. |
| Rationale | No service secret should live forever, and nobody should have to hand a new one over: the service already holds a token that proves who it is. The grace period covers a crash between the rotation and the service storing its new secret. Exposing the secret to an admin would defeat the point, so rotation is the service's alone. A dedicated scope word keeps rotation out of broad scopes. |
| Implications | The previous hash and its expiry (UTC) live on the `oauth_clients` row (`previous_client_secret`, `previous_secret_expires`); `core/libs/oauth2.0/storage/pdo.php` accepts the previous secret until it expires. A second rotation inside the grace period retires the first secret. The client's access tokens are kept (they expire on their own). The write does not go through the generic CRUD save, so the write behaviours never run without a user: `ServiceclientController` delegates to `ServiceClientSecrets::rotate()`. Clients created before this keep their stored scopes and need `serviceclient.rotate` added to rotate. When to rotate is each service's decision. |

---

### D-070 — An enrollment token lets a deployed service enroll without waiting for approval

| | |
|---|---|
| Status | Accepted |
| Decision | An admin issues a single-use token with `POST /api/v1/serviceenrollmenttoken` (kind, name); the response carries the `token` once, and only its SHA-256 hash (`tokenHash`) is stored. The token expires after 15 minutes. `GET` lists tokens and `DELETE` revokes one (soft delete); there is no PUT or PATCH. A `Serviceenrollment` request that carries `enrollmentToken` is approved at once, with `approvedBy` set to the admin who issued the token, when the token is unused, unexpired, not revoked and of the same kind; the token is marked used in the same transaction. Any other token is refused with one error (`The enrollment token is not valid.`), whatever the reason. |
| Rationale | A deploy pipeline has no admin to read a code to. The token carries the admin's approval ahead of time, limited to one use, one kind and a short time, so a leaked token is worth little. The secret still goes from Gaia to the service by the poll, never through the pipeline. One error for every failure keeps the endpoint from telling an attacker whether a token existed. |
| Implications | `ServiceEnrollmentTokens` (`core/libs/authorization`) issues and redeems tokens; `ServiceEnrollments::request()` calls it inside a transaction with a row lock on the token, so two requests cannot spend one token. `serviceEnrollmentTokenBehavior` checks kind and name and keeps everything but `usedAt` fixed. `serviceenrollmenttoken.*` is excluded from scoped tokens (`TokenScope`). Permissions for the new module are granted by hand. |

---

### D-071 — System fields are invisible and read-only through the API, and never audited

| | |
|---|---|
| Status | Accepted |
| Decision | A field flagged `'system' => true` in model metadata is managed by the system (e.g. a search embedding, the text it was made from, its hash). Through the REST API it is never selected or serialized (the record, its includes, `fields=` and CSV export; a requested system field is silently omitted, like D-033), a system field in a POST/PUT/PATCH body is discarded (like D-034), and naming one in `query`, `sort`, `group` or `having` fails with HTTP 400 `Invalid query: unknown field`, the same as a field that does not exist. It has no field-ACL resource in the permission catalog, and the audit diff leaves it out (a change to system fields only writes no audit row). |
| Rationale | No role should be able to read or set these columns, so they sit outside field ACL rather than relying on grants; answering 400 rather than 403 (D-036) does not tell a client the column exists. The flag lives in metadata so a module adds such columns without touching the controller. |
| Implications | `Manager::getSystemFields()` lists a model's system fields (`Manager::systemFieldsOf()` for loaded metadata). `Acl::isFieldActionAllowed()` denies every action on them before the structural bypass (D-035), so `Acl::filterAuthorizedFields()`, `Acl::applyACLOnFields()` and `Acl::authorizeWritableFields()` drop them; `Acl::authorizeClauseUsage()` and `WhereFieldValidator::assertValid()` reject them as unknown; `Query::getModelFields()` leaves them out of the default select; `AclMapCatalog::isFieldCatalogEligible()` skips them; `auditBehavior` filters them from the changed fields. There is no generic bypass: internal code that needs a system field reads and writes it through the model directly, and a resource may open listed system fields to one service kind only (D-072, the Ares search columns). |

### D-072 — The Ares service reads the semantic text and writes the embedding for the current hash only, unstamped

| | |
|---|---|
| Status | Accepted |
| Decision | A model with semantic search fields is opened to service kind `ares` from its search block (`SearchBlock::apply()` injects `acl.service`; such a model may not declare its own): `get` and a filtered `update` on records that are not deleted, whatever the record's authorization groups (`ignoreGroups`, an exception to D-066: Ares indexes the issues of every project and is no member). A resource may open system fields (D-071) to the kinds it lists: `systemFields` for get, `fields` for update. For `ares` these are `searchSemanticText`, `searchDesiredHash`, `searchActualHash`, `searchEmbeddedAt` through `fields=` (never the default select; the service may also `sort` by them, but a `query` filter on them stays 400 because `WhereFieldValidator` reads every system field as unknown, D-071), and `searchEmbedding`, `searchActualHash` for update. `searchDesiredHash` is the hash of the current `searchSemanticText`; `searchActualHash` is the hash of the text the stored `searchEmbedding` was made from, so a record needs embedding when it is null or differs from `searchDesiredHash`. Users and other kinds still never reach them. A PATCH by the service carries `searchEmbedding` (768 numbers within the single-precision range pgvector stores) and `searchActualHash` alone, else 400; in one transaction the row is locked (`SELECT ... FOR UPDATE`) and the hash compared with the stored `searchDesiredHash`: if they differ the answer is 409 and nothing is written, otherwise the vector, the hash and `searchEmbeddedAt` (now) are stored. A missing or deleted record is 404. The body names the record (`data.id`), as every Gaia PATCH does. The collection PATCH is refused (400). The write is a bound UPDATE of the three columns, stamped by no one: no audit, created/modified user, dateModified, live event or search behaviour. |
| Rationale | D-066 left service writes closed until it was decided whom they are stamped as. An embedding is derived data, not a change to the record, so it is stamped as no one rather than as a user or a system account, and the record's audit and dateModified stay the user's. Events reach Ares out of order; comparing the hash under the row lock means a slow, older embedding can never overwrite a newer one, and a 409 tells Ares its text is out of date. |
| Implications | `ServiceAccess::opensSystemField()` and `ignoresGroups()` read the opt-ins; `Acl::isSystemField()` takes the action and `ServiceAcl` overrides it. `RestController::patchAction()` sends a PATCH judged by `ServiceAcl` on a semantic model to `patchSearchEmbedding()`: `EmbeddingWrite` validates the body and `SearchEmbeddings` locks, compares and stores. `Gaia\Exception\Conflict` answers 409. Kind `ares` in `config/serviceclients.php` gets `issue.get`, `issue.update` and `serviceclient.rotate` (it may rotate its secret, D-068); a second searchable model needs its scopes added there too. |

### D-073 — A runtime acts only for the agents of the workspaces bound to it

| | |
|---|---|
| Status | Accepted (amends D-067) |
| Decision | A workspace may be bound to one runtime: `Workspace.runtimeId` holds the record id of a service client (D-063) that is live, `active` and of kind `runtime`, else 422 on `runtimeId` when it is set or changed. Setting it needs `workspace.update` (or `workspace.create` on create); an empty value means no binding. A runtime may serve several workspaces. In addition to the D-067 checks, the agent-delegation grant requires the agent's workspace to be live and bound to the calling runtime's service client; otherwise it fails with the same 401 as a non-delegable agent. An agent without a workspace cannot be delegated. |
| Rationale | D-067 let any runtime with `agent.delegate` act for any delegable agent and left binding a runtime to its agents out of scope. A workspace already groups an agent's projects and environment (Workspaces D-006), so binding the runtime to the workspace bounds each runtime to the agents it was set up for without a per-agent list. |
| Implications | `WorkspaceRuntime` (`core/libs/workspaces/WorkspaceRuntime.php`) holds the rule; `workspaceRuntimeBehavior` checks a binding as it is saved, and `AgentDelegationGuard::assertAgentDelegable()` takes the runtime `assertRuntimeAllowed()` returned. Only a changed binding is checked, so disabling or deleting a runtime leaves the binding in place, but its delegation then fails at the client check and its tokens are deleted (D-063). `Workspace` has a `runtime` relation. The runtime read filters (D-069) and the Hermes `runtimes` room are unchanged: a runtime still sees every delegable agent and every run request, but only the bound runtime gets a token. Agents created before workspaces (no `workspaceId`) need one before they can be delegated again. |

### D-074 — A runtime reads only its bound workspaces, their repositories, agents, grants and skills

| | |
|---|---|
| Status | Accepted (amends D-069) |
| Decision | The D-069 runtime read filters gain a workspace condition: a runtime sees an `Agent` (and `GET /agentspec/{agentId}`), and its `Agenttool` and `Agentskill` rows only when the agent's workspace is bound to it; a `Skill` is read when its own workspace is bound to it (the D-069 "held by a delegable agent" condition is dropped, so a runtime also reads the workspace's skills not yet granted). Bound means `Workspace.runtimeId` holds its service client record (D-073), found through `Serviceclient.clientId = :serviceClientId:`. `Workspace` and `Repository` opt in for kind `runtime`, action `get`, with the same "bound to me" filter (a repository through its workspace). The runtime kind's default scopes add `workspace.get` and `repository.get`. An unbound runtime reads none of these. |
| Rationale | D-073 lets a runtime act only for the agents of its bound workspaces; reading should follow the same boundary, and a runtime needs its workspace and repositories to do the work. |
| Implications | The filters stay literal PHQL in the metadata (D-069). Runtimes enrolled before this need `workspace.get` and `repository.get` added to their scopes by hand. Skill files (`Upload`) and any write access stay closed to runtimes. |

### D-075 — A resource can authorize its actions by another resource's permission (permission map)

| | |
|---|---|
| Status | Accepted |
| Decision | Model metadata may declare `acl.permissions`, a map of ACL action (`get`, `create`, `update`, `delete`) to the `{resource}.{action}` permission that authorizes it, e.g. `'permissions' => ['get' => 'doc.get', 'create' => 'doccontent.update']`. A mapped action is authorized by the named permission instead of `{resource}.{action}` everywhere the action permission is checked: the REST action (list, detail and related reads are all `get`), related reads (`authorizeRelated`), included relationships (`filterAuthorizedRelationships`), query clauses on the related alias, and token scopes (D-064: a scoped token must cover the mapped permission). Unmapped actions keep `{resource}.{action}`. The named permission is checked as it is; a map on the named resource is not followed. Fields of a mapped action are readable or writable whenever the mapped action is allowed: the resource has no field permissions of its own for that action (system and computed fields keep their rules, D-071, Workspaces D-013). Record scope is unchanged: authorization groups (D-028) and project scopes still decide which rows are visible. The map is validated when the metadata is loaded (`core/libs/meta/PermissionMap.php`): a key outside the four actions, a value that is not `{resource}.{action}`, a resource without a model metadata file, or a map on an authorization group (`acl.group`, whose record scope and member prerequisite check the group's own `get`, D-028) fails at once. |
| Rationale | Some resources are only parts of another one (doc versions belong to a doc) and should not need permissions an admin must grant separately. Workspacemember and Workspacemilestone asked for the same (Workspaces D-014, D-020). A declarative map keeps this open/closed: no resource-specific code in the ACL or the controller. |
| Implications | Services ignore the map (`ServiceAcl`): a service reaches a resource only through its own `acl.service` opt-in, scope and fields (D-066), since the map borrows role permissions, which never apply to services. `gaia-dev acl <resource>` shows the map and the ACL matrix reads a mapped action's cell from the mapped permission. The map's own `{resource}.{action}` rows, and its `{resource}.{field}.{action}` field rows for a mapped action, stay in the permission catalog but no longer decide anything: a resource should be mapped only when it has no field it must hide from holders of the mapped permission. Mapping a list separately from a detail read is not possible: both are the `get` action. |

### D-076 — Services create on resources that opt in and stamp no user

| | |
|---|---|
| Status | Accepted (amends D-066, D-068) |
| Decision | `create` joins `ServiceAccess::ACTIONS`: a service token may `POST /api/v1/{resource}` when the resource lists `create` in `acl.service.actions` for the client's kind and the token's scope covers `{resource}.create` (D-064), or names the word the resource's `scopes` sets for it (D-068). Unlike update, create needs no `filter`. A service writes only the fields listed in `acl.service.fields`, on create as on update; other fields in the body are discarded (D-034). On create this includes linkage ids, structural fields and nested relationship payloads that are not listed, since no filter bounds a create. A resource may open create to services only if it uses none of the behaviours that stamp the current user (`createdUserBehavior`, `modifiedUserBehavior`, `auditBehavior`); this is checked when the metadata is loaded (`core/libs/meta/ServiceCreate.php`), and a resource that breaks it fails at once with a message naming the behaviour. A resource may declare the field `serviceClientId`, which must be a system field (D-071, else it fails at load); a row a service creates then records the calling client's oauth client id in it, whatever the body says. Everything else about service tokens is unchanged: no roles, no current user, 401 on any denial, no export, and delete stays closed. |
| Rationale | Hermes posts schedule ticks to Gaia with its service token (D-063, D-066). D-066 and D-068 kept writes closed because the write behaviours stamp a user a service does not have. A resource built for service writes needs no user stamp, so the rule moves from "never" to "only where nothing stamps a user", and checking it at load keeps a mistake from reaching a request. Recording the client is the service's equivalent of `createdUser`; naming the field like the filter placeholder lets `{Model}.serviceClientId = :serviceClientId:` limit a service to the rows it created. |
| Implications | `ServiceAccess::FIELD_WRITE_ACTIONS` lists the actions limited to `fields`; `WRITE_ACTIONS` (update) still needs a filter. `RestController::postAction()` calls two `Acl` hooks on a create: `assertCreateInScope()` (a user's project scope; for a service, the resource must open create to the kind) and `stampCreate()` (nothing for a user; for a service, `serviceClientId` when `ServiceAccess::recordsClient()` says the resource declares it). An update with no record id stays denied to services. As a system field, `serviceClientId` is hidden from reads unless the resource opens it in `systemFields` (D-072). The client id is the oauth `client_id` (as bound to `:serviceClientId:`), not the Serviceclient record id. A kind's default scopes (`config/serviceclients.php`) must add `{resource}.create` for new enrollments; existing clients need it added by hand. |

### D-077 — A resource may close itself to users and agents

| | |
|---|---|
| Status | Accepted (agaia-5292) |
| Decision | Model metadata `'acl' => ['users' => false]` closes the resource to every user and agent token: `Acl::isModelActionAllowed()` refuses each action (403) before any permission row is read, so neither a role nor the permissive resolution mode opens it. `ServiceAcl` overrides `isModelClosedToActor()`, so services keep their `acl.service` opt-in (D-066, D-076). Such a resource's controller sets `$aclAllowed = false`, which keeps it out of the permission catalog, so no role is offered or seeded its permissions. The first such resource is `Scheduletick` (Schedules D-001). |
| Rationale | A resource built only for services (Hermes posting schedule ticks) had no way to refuse users: with no permission rows the permissive mode allows the action, so any user, admins included, could post ticks. A flag in the metadata keeps the rule declarative and next to `acl.service`, instead of a check in one controller. |
| Implications | The check covers every REST action and the related reads that go through `isModelActionAllowed()`. A resource without the key, or with `users` true, is unchanged. |

### D-078 — A resource's service access is one rule per service kind

| | |
|---|---|
| Status | Accepted (amends D-066; agaia-5346) |
| Decision | `acl.service` may be a list of rules, each with its own `kinds`, `actions`, `filter`, `fields`, `systemFields`, `scopes` and `ignoreGroups`. The single-rule form stays valid and means a list of that one rule, so existing metadata is unchanged. Every question `ServiceAccess` answers (`allows`, `allowsFieldWrite`, `opensSystemField`, `ignoresGroups`, `requiredScope`, `recordFilter`) is answered by the rule that names the calling client's kind; `ServiceAcl` passes the kind to each. A kind named by no rule reaches nothing (D-066). A kind may be named in one rule of a model only: a model naming it twice fails when its metadata is loaded, with a message naming the model and the kind (`core/libs/meta/ServiceRules.php`). A malformed `acl.service` fails at load too: it must be one rule or a non-empty list of rules, and every rule must name its `kinds` as a non-empty list of strings, so a typo cannot silently deny a kind. The search block checks the model's own rules before it adds the `ares` rule, so a malformed value is not overwritten. The create check (D-076) applies when any rule opens `create`. A semantic search block (D-072) adds its `ares` rule to the model's own rules instead of refusing them; a model that names `ares` itself still fails at load. |
| Rationale | Each kind needs its own row filter: `Workspace` and `Repository` are filtered to the workspaces bound to the calling runtime (D-074), and a second reader kind (Mnemosyne) must see different rows. One shared filter cannot serve both without bending it. Rejecting a kind named twice keeps the answer from depending on the order of the rules. |
| Implications | `ServiceRules::of()` reads either form; `ServiceRules::forKind()` picks a kind's rule. `ServiceAccess::recordsClient()` depends on the model's fields, not on a rule, so it takes no kind. A semantic model with its own rules carries them as a list with the `ares` rule last; one without keeps the single-rule form. Graph and docs show `acl.service` as declared (an object or a list). |

### D-079 — The Mnemosyne service kind reads repositories, workspaces and projects

| | |
|---|---|
| Status | Accepted (amends D-066, D-074; agaia-5347) |
| Decision | Service kind `mnemosyne` with scopes `token.introspect`, `repository.get`, `workspace.get`, `project.get` and `serviceclient.rotate`. `Repository`, `Workspace` and `Project` each get a second `acl.service` rule (D-078) for the kind: action `get`, filter `{Model}.deleted = false` (`= 0` for Project, whose column is a smallint), `ignoreGroups`. The runtime rules are unchanged. Nothing else opens to the kind: issues, comments, credentials and every write stay denied (401). |
| Rationale | Mnemosyne answers agents with facts mined from repositories and must never return facts from a repository or project the caller cannot see. It introspects the caller's token (D-065, `projectIds`) and matches it against every repository (`projectId`, or workspace-wide when null), so it needs all live rows of the three resources, not the rows of bound workspaces. `Project.workspaceId` lets it resolve workspace-wide repositories. |
| Implications | Enrolls like Hermes and Talos (D-066, D-070). Projects are read whatever their authorization groups (`ignoreGroups`); membership scoping stays with user tokens. |

## Open questions

Track unsettled policy here. Do not generate tests from these until accepted.

- [ ] Should missing permission rows eventually become default-deny? *(Partially addressed by D-011 materialization: birth catalog is explicit; missing rows still follow live mode for catalog growth / unseeded roles.)*
- [x] How should project-scoped permissions interact with global/system memberships for relationship filtering? *(D-060: membership filters which projects; roles remain global via `user_roles`.)*
- [x] Is row-level / ownership-based access in scope for the next RBAC phase? *(Membership record scope for `project.get` accepted in D-060; assignee/`own` rules remain out of scope.)*
- [ ] Should denied eager relationships appear as empty linkage (`data: []` / `null`) instead of being omitted entirely?
- [ ] Exact behavior for unauthorized fields inside already-authorized included records under all serializer paths
- [ ] Now that Global is retired (D-050) and role assignment is optional (D-053), a user can have zero roles. Under current permissive default (D-011) this does not restrict them. Revisit if/when default-allow becomes default-deny.
- [ ] Separating the automation/system identity (`User::getSystemUser()`, currently keyed off the role name `Admin`) from the human-administered `Admin` role is deferred.
- [ ] Audit records for permission/role/userrole changes remain unimplemented (Phase 5 objective).
- [ ] Who may grant permissions they do not themselves hold is still unrestricted; only the ACL lockout invariant (D-052 / `AclLockoutGuard`) is enforced today.

---

## Change log

| Date | Change |
|------|--------|
| 2026-12-05 | D-079: service kind `mnemosyne` (introspects tokens; reads live repositories, workspaces and projects of every workspace) |
| 2026-12-05 | D-078: `acl.service` may be a list of rules, one per service kind (own actions, filter, fields, scopes); each question is answered by the calling kind's rule; a kind in two rules fails at metadata load; a semantic search block appends its `ares` rule |
| 2026-12-03 | D-077: `acl.users` false closes a resource to user and agent tokens (403 whatever the roles and resolution mode); its controller sets `$aclAllowed = false` so the catalog publishes no permission for it |
| 2026-12-03 | D-076: services may create on resources that list `create` in `acl.service` (scope and kind as before, no filter needed, only the listed `fields`); such a resource may not use a user-stamping behaviour (checked at metadata load) and records the creating client in a `serviceClientId` system field when it declares one |
| 2026-12-03 | D-075: `acl.permissions` maps an action to another resource's permission (REST action, related reads, includes, token scopes; fields follow the mapped action); validated at metadata load; services ignore it |
| 2026-11-21 | D-074 (amends D-069): a runtime reads only the agents, grants, skills, workspaces and repositories of the workspaces bound to it; `workspace.get` and `repository.get` join the runtime kind's default scopes |
| 2026-11-21 | D-073 (amends D-067): a workspace is bound to one runtime (`Workspace.runtimeId`, an active service client of kind `runtime`, 422 otherwise); the agent-delegation grant requires the agent's workspace to be bound to the calling runtime, and an agent without a workspace cannot be delegated |
| 2026-11-20 | D-072: the hash columns are named after the state they record: `searchDesiredHash` (current semantic text) and `searchActualHash` (the stored embedding's text); an existing database renames them in place |
| 2026-11-19 | D-072: service kind `ares`; a semantic model opens get (stored search text and hashes through `fields=`) and an embedding-only PATCH to it, whatever its groups; the PATCH locks the row and stores only for the current semantic hash (409 otherwise, 404 when missing or deleted), as a bound UPDATE stamped by no one |
| 2026-11-09 | D-066: the delivering poll also returns `serviceClientId`, the Serviceclient record id, so a service can rotate its own secret (D-068) |
| 2026-11-17 | D-071: model metadata `'system' => true` hides a field from the API (never selected, serialized, written, filtered or sorted on; 400 as an unknown field in clauses), keeps it out of the permission catalog and out of the audit diff |
| 2026-11-09 | D-070: single-use enrollment tokens (`POST /api/v1/serviceenrollmenttoken`, 15-minute expiry, stored hashed, revoked by DELETE); an enrollment request carrying a valid token of the same kind is approved at once as the issuing admin. |
| 2026-11-09 | D-067: agent-delegation grant for runtimes (service clients with `agent.delegate`); `Agent.delegationScopes` bounds the delegated token's scope; one-hour token, no refresh token, rows kept |
| 2026-11-09 | D-066: service tokens (no user) take a deny-by-default path: a resource opts in through `acl.service` (actions, kinds, optional row filter) and the token scope must cover it; reads only; denials are 401 |
| 2026-11-09 | D-065: services with a `token.introspect` service token introspect any token: actor type (user, agent, service), client, delegation (`act`), scope and project ids; the Ares shared-secret door stays |
| 2026-11-09 | D-066: services enroll themselves (anonymous request and poll, admin approval by user code, secret delivered once to the service); per-action anonymous access through `RestController::$anonymousActions` |
| 2026-11-09 | D-064: token scopes (permission names with `*` wildcards) narrow the actor's ACL; hard exclusions for credentials, enrollment, roles, permissions and agent writes; words without a dot (legacy `application`) do not narrow |
| 2026-11-09 | D-062, D-063: OAuth client kinds (app, agent, service); client_credentials branches on the kind; service clients get tokens without a user and are administered by admins only |
| 2026-10-28 | D-061: session expiry stored per refresh token (`rememberMe`, `sessionExpires`) and sliding on refresh; a later sign-in no longer shortens other sessions |
| 2026-09-15 | D-060: `project.get` scopes 0/1/2 (none/all/members); membership cascade via `groupKeys`; seed default members |
| 2026-08-11 | D-011 revised: full-catalog materialization at role create via `RolePermissionSeeder`, seeded from resolution mode only (no role-name force-allow; privilege stays capability-based, D-052); missing rows still follow live resolution mode (catalog growth). D-014: `system.acl.resolutionMode` is create-time seed + aggregation + missing-row policy; flips do not rewrite rows. D-037: unset/DELETE → explicit `none`/deny (no row delete) |
| 2026-08-10 | D-052: usable membership = Active `accountStatus` (case-insensitive); enforced on user deactivate/delete via `UserController`; `roleMemberCount` joins users and ignores non-Active/deleted members |
| 2026-08-10 | Removed deferred *AclTask* CLI (ensureAdmin / cleanupGlobalRole); D-050/D-051 now describe dump/ops seeding instead of that task |
| 2026-08-10 | D-052: renamed implementation to `AclLockoutGuard` (`getLockoutResources`, `findLockoutPermissionRows`, `isAdminCapableRole`, `systemRetainsAdminPath`); capability also requires `user.{create,update,delete}` (`user.get` out of scope); resource set is fifteen |
| 2026-08-09 | D-050–D-054: retire Global default role; Admin is a bootstrap full-catalog role (no Acl bypass); capability-based security-core lockout invariant (no *isSystem* flag); optional userrole on create; *AclAdminController* bypass removed, `PermissionController` authorized like any other module |
| 2026-08-04 | D-037: Permission API collapses/expands field modes; clients use `{module}.{field}` + none\|read\|write only |
| 2026-08-04 | D-033 revised: denied `fields=` entries are omitted (not 403); clause field denial still 403 |
| 2026-08-03 | D-037: field ACL administered as None / Read Only / Write + Read; write implies read |
| 2026-08-03 | D-034 revised: denied write fields are discarded; 403 reserved for module action ACL |
| 2026-08-03 | Field ACL: action-based identity, omit (not null), full metadata catalog, explicit fields=/body/clause 403, module prerequisite, id/FK bypass (D-030–D-036) |
| 2026-07-21 | Initial decisions from relationship data-level ACL work and Acl/Permission refactor |
