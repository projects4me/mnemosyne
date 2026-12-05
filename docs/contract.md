# Mnemosyne contract (v1): facts and validate

The API Mnemosyne serves to agents. The first consumer is Clio (Ares `docs/architecture/clio/decisions.md` D-005):
`facts` grounds what Clio writes, `validate` checks a draft before it is offered, and the indexing date on every
answer lets Clio label a suggestion **ungrounded** when the knowledge is missing or stale. The decisions behind it
are in `docs/architecture/decisions.md` (D-003 access, D-005 fact model, D-007 staleness, D-008 field roles).

Clio's `learn` feedback (Clio D-006) is not part of v1. Ids, commits, counts and line numbers in the examples are
illustrative, not measured from Gaia.

## Common rules

- Base path: `/` (no version prefix in v1). JSON in and out, UTF-8, camelCase keys.
- Every request sends `Authorization: Bearer <token>`: the caller's own token (user, agent, or delegated to a
  service). Mnemosyne introspects it with Gaia (Gaia D-065) and answers only from repositories the caller sees
  (D-003).
- `repository` is a Gaia `Repository` id. When it is omitted, every repository the caller sees is used.
- Every answer carries `index`: one entry per repository it drew on, with `indexedAt` (ISO 8601 UTC),
  `indexedCommit`, `stale` and `reasons` (`source_changed`, `index_old`, `build_failed`), plus a top-level `stale`
  that is true when any entry is (D-007).
- `status` is one of:
  - `ok`: facts about the subject were found;
  - `not_found`: nothing is known about the subject in the repositories the caller sees, including when the caller
    sees none or none is indexed yet.

  `not_found` is a 200, not a 404, so a caller cannot tell a repository it may not see from one that has no such
  subject. In `validate`, `not_found` with `valid: null` means there is no index to check against; `not_found` with
  `valid: true` or `false` means the subject is new but the draft was checked against the conventions.
- Conventions are per repository (D-008): each convention carries the `repository` it was computed from, so an
  answer drawing on several repositories may return one convention per repository for the same topic. They are
  never merged across repositories.
- Evidence: `{repository, commit, path, lineStart, lineEnd}`, lines 1-based and inclusive (D-005).

### Subjects, predicates and kinds (v1)

| Kind | Subject form | Predicates |
|------|--------------|------------|
| `model` | `model:<Name>` | `has_field`, `has_relation`, `table` |
| `field` | `field:<Model>.<field>` | `type`, `field_role` |
| `relation` | `relation:<Model>.<name>` | `relation_type`, `target` |
| `decision` | `decision:<file>#<D-NNN>` | `title`, `status` |
| `convention` | `convention:<topic>` (e.g. `convention:field_role.soft_delete`) | `uses` |

## Errors

| Status | `error.code` | When |
|--------|--------------|------|
| 400 | `invalid_request` | Missing or malformed parameter or body (e.g. no `subject`, a draft without `fields`) |
| 401 | `invalid_token` | No bearer token, or Gaia reports it inactive (missing, expired, revoked) |
| 403 | `forbidden` | Active token that may not call Mnemosyne at all (a service token of another kind) |
| 503 | `gaia_unavailable` | Gaia could not be reached to introspect the token or read repositories; never unfiltered facts (D-003) |
| 503 | `index_unavailable` | The index (Postgres) is not configured or cannot be read |

```json
{ "error": { "code": "gaia_unavailable", "message": "Access could not be checked; try again later." } }
```

Error messages never contain tokens, credentials or repository URLs with secrets (D-004).

---

## GET /facts

`GET /facts?subject=<subject>&repository=<repositoryId>`

| Parameter | Required | Meaning |
|-----------|----------|---------|
| `subject` | yes | A subject (`model:Contact`) or a bare name (`Contact`, read as `model:Contact`) |
| `repository` | no | Limit to one repository the caller sees; one it does not see answers as `not_found` |

Response: the facts about the subject, and the conventions that apply to subjects of its kind.

### Example: subject not found, with the model conventions

`GET /facts?subject=Contact&repository=8f1c…-gaia`

```json
{
  "subject": "model:Contact",
  "status": "not_found",
  "facts": [],
  "conventions": [
    {
      "subject": "convention:field_role.soft_delete",
      "repository": "8f1c…-gaia",
      "predicate": "uses",
      "value": { "role": "soft_delete", "field": "deleted", "type": "boolean" },
      "kind": "convention",
      "support": 61,
      "total": 63,
      "exceptions": [
        {
          "subject": "model:Activity",
          "value": { "field": null },
          "evidence": [
            { "repository": "8f1c…-gaia", "commit": "9d2d788", "path": "app/metadata/model/Activity.php", "lineStart": 1, "lineEnd": 40 }
          ]
        }
      ],
      "evidence": [
        { "repository": "8f1c…-gaia", "commit": "9d2d788", "path": "app/metadata/model/Workspace.php", "lineStart": 52, "lineEnd": 58 }
      ]
    },
    {
      "subject": "convention:field_role.creation_time",
      "repository": "8f1c…-gaia",
      "predicate": "uses",
      "value": { "role": "creation_time", "field": "dateCreated", "type": "datetime" },
      "kind": "convention",
      "support": 63,
      "total": 63,
      "exceptions": [],
      "evidence": [
        { "repository": "8f1c…-gaia", "commit": "9d2d788", "path": "app/metadata/model/Workspace.php", "lineStart": 30, "lineEnd": 35 }
      ]
    }
  ],
  "index": [
    { "repository": "8f1c…-gaia", "indexedAt": "2026-12-05T02:00:12Z", "indexedCommit": "9d2d788", "stale": false, "reasons": [] }
  ],
  "stale": false
}
```

`evidence` on a convention lists a sample of supporting subjects (at most 5); `support`/`total` count all of them.

### Example: subject found, but stale

`GET /facts?subject=model:Workspace`

```json
{
  "subject": "model:Workspace",
  "status": "ok",
  "facts": [
    {
      "subject": "model:Workspace",
      "predicate": "has_field",
      "value": { "field": "deleted", "type": "boolean", "role": "soft_delete" },
      "kind": "model",
      "evidence": [
        { "repository": "8f1c…-gaia", "commit": "4a7e1b0", "path": "app/metadata/model/Workspace.php", "lineStart": 52, "lineEnd": 58 }
      ]
    },
    {
      "subject": "model:Workspace",
      "predicate": "table",
      "value": { "table": "workspaces" },
      "kind": "model",
      "evidence": [
        { "repository": "8f1c…-gaia", "commit": "4a7e1b0", "path": "app/metadata/model/Workspace.php", "lineStart": 5, "lineEnd": 5 }
      ]
    }
  ],
  "conventions": [],
  "index": [
    {
      "repository": "8f1c…-gaia",
      "indexedAt": "2026-12-02T02:00:09Z",
      "indexedCommit": "4a7e1b0",
      "stale": true,
      "reasons": ["source_changed", "index_old"]
    }
  ],
  "stale": true
}
```

---

## POST /validate

Checks a draft (what Clio is about to suggest) against the facts and conventions. v1 checks fields: field roles
(D-008) and, for an existing subject, field names and types that contradict its facts.

### Request

```json
{
  "repository": "8f1c…-gaia",
  "draft": {
    "subject": "model:Contact",
    "fields": [
      { "name": "id", "type": "uuid" },
      { "name": "name", "type": "string" },
      { "name": "isDeleted", "type": "boolean" },
      { "name": "createdAt", "type": "datetime" }
    ]
  }
}
```

| Key | Required | Meaning |
|-----|----------|---------|
| `repository` | no | As in `GET /facts` |
| `draft.subject` | yes | The subject the draft describes; it need not exist yet |
| `draft.fields` | yes | `name` required, `type` optional |

### Response: violations found

```json
{
  "subject": "model:Contact",
  "status": "not_found",
  "valid": false,
  "violations": [
    {
      "field": "isDeleted",
      "rule": "field_role_name",
      "role": "soft_delete",
      "expected": "deleted",
      "message": "Soft-delete field is named 'deleted' in 61 of 63 models.",
      "convention": "convention:field_role.soft_delete",
      "support": 61,
      "total": 63,
      "evidence": [
        { "repository": "8f1c…-gaia", "commit": "9d2d788", "path": "app/metadata/model/Workspace.php", "lineStart": 52, "lineEnd": 58 }
      ]
    },
    {
      "field": "createdAt",
      "rule": "field_role_name",
      "role": "creation_time",
      "expected": "dateCreated",
      "message": "Creation-time field is named 'dateCreated' in 63 of 63 models.",
      "convention": "convention:field_role.creation_time",
      "support": 63,
      "total": 63,
      "evidence": [
        { "repository": "8f1c…-gaia", "commit": "9d2d788", "path": "app/metadata/model/Workspace.php", "lineStart": 30, "lineEnd": 35 }
      ]
    }
  ],
  "index": [
    { "repository": "8f1c…-gaia", "indexedAt": "2026-12-05T02:00:12Z", "indexedCommit": "9d2d788", "stale": false, "reasons": [] }
  ],
  "stale": false
}
```

`status` says whether the subject itself is known (`not_found` here: Contact is a new model); conventions still
apply. The only `rule` value in v1 is `field_role_name` (a lexicon variant of a role whose convention uses another
name, D-008); other rules wait on the open question in `docs/architecture/decisions.md`. A draft with no violations
answers `"valid": true, "violations": []`.

### Response: nothing to validate against

When the caller sees no indexed repository, `validate` cannot check anything; it says so instead of passing the
draft:

```json
{
  "subject": "model:Contact",
  "status": "not_found",
  "valid": null,
  "violations": [],
  "index": [],
  "stale": false
}
```

`valid: null` means "not checked"; Clio labels the suggestion ungrounded (Clio D-005), as it does when `stale` is
true.

---

## MCP tools

Mnemosyne also serves the same operations as MCP tools (MCP Python SDK, streamable HTTP at `/mcp`), with the same
bearer token, the same access rules and the same errors (an error is a tool error with `error.code` as above).

### `mnemosyne_facts`

Input schema:

```json
{
  "type": "object",
  "properties": {
    "subject": { "type": "string", "description": "Subject such as model:Contact, or a bare model name" },
    "repository": { "type": "string", "description": "Gaia Repository id; omit for every repository you can see" }
  },
  "required": ["subject"],
  "additionalProperties": false
}
```

Output: the `GET /facts` response body.

### `mnemosyne_validate`

Input schema:

```json
{
  "type": "object",
  "properties": {
    "repository": { "type": "string" },
    "draft": {
      "type": "object",
      "properties": {
        "subject": { "type": "string" },
        "fields": {
          "type": "array",
          "items": {
            "type": "object",
            "properties": { "name": { "type": "string" }, "type": { "type": "string" } },
            "required": ["name"],
            "additionalProperties": false
          }
        }
      },
      "required": ["subject", "fields"],
      "additionalProperties": false
    }
  },
  "required": ["draft"],
  "additionalProperties": false
}
```

Output: the `POST /validate` response body.
