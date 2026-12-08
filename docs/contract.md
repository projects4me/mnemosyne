# Mnemosyne contract: facts, validate, learn, conflicts and search

The API Mnemosyne serves to agents and to Prometheus. The first consumer is Clio (Ares
`docs/architecture/clio/decisions.md` D-005, D-006): `facts` grounds what Clio writes, `validate` checks a draft
before it is offered, the indexing date on every answer lets Clio label a suggestion **ungrounded** when the
knowledge is missing or stale, and `learn` takes the outcome of each suggestion. Prometheus calls `search` and
`conflicts` from the browser. The decisions behind it are in `docs/architecture/decisions.md` (v1: D-003 access,
D-005 fact model, D-007 staleness, D-008 field roles; v2: D-010 Gaia sources, D-011 their visibility, D-012
claims, D-013 conflicts, D-014 learn, D-015 search, D-016 CORS).

v1 is `facts` and `validate`; v2 adds `learn`, `conflicts`, `search` and `candidateRules` in `facts`, and changes
nothing else in v1's operations. Ids, commits, counts, scores and line numbers in the examples are illustrative,
not measured from Gaia.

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

### Gaia sources (v2)

- `learn`, `conflicts` and `search` also draw on Gaia records: issues, issue comments and docs of projects with AI
  enabled (D-010). A source reference is `{type, id, projectId, field}`: `type` is `issue`, `comment` or `doc`,
  `id` the Gaia record id (for a doc, the `Doc` id), `field` the record field the text comes from (`subject`,
  `description`, `comment`, `title`, `plainText`).
- A caller sees a Gaia record only when its project is in the caller's `projectIds` and Gaia's introspection lists
  the resource and field as readable; anything else is filtered out before ranking, counting and limiting, so it
  is never returned, never counted and leaves no gap (D-011). Hidden answers as absent: 200 with fewer or no
  results, never 403 or 404.
- Answers that draw on Gaia sources carry an `index` entry `{ "source": "gaia", "indexedAt", "stale", "reasons" }`
  next to the repository entries. `indexedAt` is the end of the last successful poll. Its `reasons` are
  `poll_failed` (the last poll failed; the answer is from the poll before it) and `index_old` (the last successful
  poll is older than `MNEMOSYNE_GAIA_STALE_AFTER_MINUTES`, default 30). The top-level `stale` covers it as it covers
  repositories. Before the first successful poll there is no Gaia entry and no Gaia-sourced result.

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
| 400 | `invalid_request` | Missing or malformed parameter or body (e.g. no `subject`, a body without `draft`, an unknown `types` value, a `limit` out of range, an empty `q`) |
| 401 | `invalid_token` | No bearer token, or Gaia reports it inactive (missing, expired, revoked) |
| 403 | `forbidden` | Active token that may not call Mnemosyne at all (a service token of another kind), or `POST /learn` names a `projectId` the caller is not a member of (D-014) |
| 409 | `idempotency_conflict` | `POST /learn` repeats a `suggestionId` with a different body (D-014) |
| 413 | `draft_too_large` | The `validate` draft is longer than the limit |
| 413 | `payload_too_large` | A `learn` `suggested` or `kept` text is longer than `MNEMOSYNE_MAX_LEARN_CHARS` (default 20000) |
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

Response: the facts about the subject, the conventions that apply to subjects of its kind, and (v2)
`candidateRules`: substitutions people keep making to Clio's suggestions in the projects the caller sees (D-014).
`candidateRules` is always present, empty when there are none.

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
  "candidateRules": [],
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
  "candidateRules": [],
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

### Example (v2): candidate rules next to the conventions

`GET /facts?subject=model:Contact`

Candidate rules are hints, not conventions: each has `"hint": true`, comes from people's edits in one project, and
is never used by `validate`. `support` counts suggestions where the substitution was made, `contradictions`
suggestions where `from` was kept or `to` was changed back. `examples` (at most 3) are left out, not emptied of
their text, when the caller may not read the doc's text (D-011); the rule's counts do not change.

```json
{
  "subject": "model:Contact",
  "status": "not_found",
  "facts": [],
  "conventions": [],
  "candidateRules": [
    {
      "kind": "candidate_rule",
      "hint": true,
      "projectId": "1a2b…-crm",
      "rule": "identifier_substitution",
      "from": "createdBy",
      "to": "createdUser",
      "support": 4,
      "contradictions": 1,
      "examples": [
        {
          "suggestionId": "sg-7f3e…",
          "docId": "d-41c0…",
          "suggested": "| `createdBy` | varchar | Who created the contact |",
          "kept": "| `createdUser` | varchar | Who created the contact |"
        }
      ],
      "updatedAt": "2026-12-05T14:21:07Z"
    }
  ],
  "index": [
    { "repository": "8f1c…-gaia", "indexedAt": "2026-12-05T02:00:12Z", "indexedCommit": "9d2d788", "stale": false, "reasons": [] }
  ],
  "stale": false
}
```

Candidate rules are not tied to a subject: every `facts` answer lists the rules of the projects the caller sees,
highest `support` first, at most `MNEMOSYNE_MAX_CANDIDATE_RULES` (default 20). They come from `learn`, not from
the index, so they add no `index` entry; `updatedAt` is when the rule was last recomputed. A caller who sees no
project with candidate rules gets `"candidateRules": []`: hidden and absent look the same.

---

## POST /validate

Checks a draft (what Clio is about to suggest) against the conventions. v1 checks field roles (D-008): a field name
written in the draft that is a lexicon variant of a role whose convention uses another name.

### Request

```json
{
  "repository": "8f1c…-gaia",
  "subject": "model:Contact",
  "draft": "| Field | Type |
|---|---|
| `isDeleted` | boolean |
| `createdAt` | datetime |
"
}
```

| Key | Required | Meaning |
|-----|----------|---------|
| `draft` | yes | The suggestion as markdown or HTML text; at most `MNEMOSYNE_MAX_DRAFT_CHARS` characters (default 100000), longer is `413 draft_too_large` |
| `subject` | no | The subject the draft describes; it need not exist yet. Only decides `status` |
| `repository` | no | As in `GET /facts` |

Only names written as names are checked: table cells holding one identifier, code spans (`` `x` ``, `<code>`) and
code blocks (fenced, `<pre>`). Words in prose are never flagged. Each violation carries the `position` of the name
in the draft (`offset` from 0, `line` and `column` from 1, counted in Unicode code points; the length limit applies to the parsed text, not the raw body). In HTML, a `td`/`th` counts only when it holds a single identifier; `code` and `pre` count every name.

### Response: violations found

```json
{
  "subject": "model:Contact",
  "status": "not_found",
  "valid": false,
  "violations": [
    {
      "identifier": "isDeleted",
      "position": { "offset": 30, "line": 3, "column": 4 },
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
      "identifier": "createdAt",
      "position": { "offset": 56, "line": 4, "column": 4 },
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

## POST /learn (v2)

Takes the outcome of one of Clio's suggestions (Clio D-006, Mnemosyne D-014). Mnemosyne stores it, computes the
diff between `suggested` and `kept` itself, and updates the project's candidate rules asynchronously.

### Request

```json
{
  "suggestionId": "sg-7f3e…",
  "projectId": "1a2b…-crm",
  "docId": "d-41c0…",
  "mode": "review",
  "outcome": "edited",
  "grounded": true,
  "suggested": "| Field | Type |\n|---|---|\n| `isDeleted` | boolean |\n| `createdBy` | varchar |\n",
  "kept": "| Field | Type |\n|---|---|\n| `deleted` | boolean |\n| `createdUser` | varchar |\n"
}
```

| Key | Required | Meaning |
|-----|----------|---------|
| `suggestionId` | yes | Clio's id for the suggestion; the idempotency key |
| `projectId` | yes | The Gaia project of the doc; the caller must be a member |
| `docId` | yes | The Gaia `Doc` id |
| `mode` | yes | `ask`, `review` (Clio D-002) or `proactive` |
| `outcome` | yes | `accepted`, `edited` (edited, then accepted), `rejected` or `expired` (nobody answered before it expired; stored, never feeds candidate rules) |
| `grounded` | yes | `false` when Clio labelled the suggestion ungrounded (Clio D-005) |
| `suggested` | yes | The text Clio offered; at most `MNEMOSYNE_MAX_LEARN_CHARS` characters (default 20000) |
| `kept` | yes | The text the person kept: equal to `suggested` for `accepted`, empty for `rejected` and `expired`; same limit |

`accepted` with `kept` different from `suggested`, `rejected` or `expired` with a non-empty `kept`, or `edited` with `kept`
equal to `suggested` is `400 invalid_request`. Unknown keys are `400`. Nothing else of the doc is sent (Clio D-006).

### Response: stored for learning

`202 Accepted`

```json
{ "suggestionId": "sg-7f3e…", "status": "stored", "duplicate": false }
```

### Response: the same outcome sent again

The same `suggestionId` with an identical body (a retry) is `202` again and is counted once:

```json
{ "suggestionId": "sg-7f3e…", "status": "stored", "duplicate": true }
```

The same `suggestionId` with a different body is `409`:

```json
{ "error": { "code": "idempotency_conflict", "message": "This suggestionId was already sent with a different body." } }
```

### Response: caller not in the project

`403`, when `projectId` is not in the caller's `projectIds`. Only that is checked: whether `docId` is indexed, or
indexed in another project, never changes the answer, so `learn` cannot be used to probe for docs (D-011). The
outcome is stored under the `projectId` sent; one whose doc is indexed in a different project never counts toward
either project's candidate rules.

```json
{ "error": { "code": "forbidden", "message": "You are not a member of this project." } }
```

### Response: too large

`413` when `suggested` or `kept` is longer than the limit:

```json
{ "error": { "code": "payload_too_large", "message": "suggested is longer than 20000 characters." } }
```

When Mnemosyne is off or answers with an error or `503`, Clio drops the outcome and logs it (Clio D-006); `learn`
never blocks a suggestion.

---

## GET /conflicts (v2)

`GET /conflicts?subject=<subject>&repository=<repositoryId>`

Pairs of statements about a subject that cannot both be true: a claim in a Gaia record against a code fact, or
two claims against each other, each with its evidence (D-012, D-013). Claim vs convention is not a conflict:
`validate` reports it.

| Parameter | Required | Meaning |
|-----------|----------|---------|
| `subject` | yes | As in `GET /facts`: `model:Contact`, `field:Contact.deleted`, or a bare model name. A model subject also returns the conflicts of its fields |
| `repository` | no | Limit the code side to one repository the caller sees; claims vs claims are still returned |

A conflict is returned only when the caller sees both sides (the repository of a fact, the project and field of
each claim); one with a hidden side is not returned and not counted.

Each conflict has `kind` (`claim_vs_fact` or `claim_vs_claim`), `predicate`, `sides` (two, each `role` `claim`
or `fact`), `indexedAt` (when the conflict was computed) and `possiblyStale` (a side's repository or the Gaia index
is stale, so a side may have changed). A claim side carries `source` (D-012: type, id, projectId, field, offsets)
and `quote`; a fact side carries the fact and its code evidence. Conflicts are ordered by subject, then
`indexedAt`, newest first, at most 100 per answer; `truncated` is `true` when more conflicts matched than were
returned.

### Example: a doc contradicts the code, and an issue contradicts the doc

`GET /conflicts?subject=model:Workspace`

```json
{
  "subject": "model:Workspace",
  "status": "ok",
  "conflicts": [
    {
      "id": "cf-1b9d…",
      "kind": "claim_vs_fact",
      "subject": "model:Workspace",
      "predicate": "has_field",
      "sides": [
        {
          "role": "claim",
          "predicate": "has_field",
          "value": { "field": "isArchived" },
          "source": { "type": "doc", "id": "d-77aa…", "projectId": "5c3e…-gaia", "field": "plainText", "offsetStart": 412, "offsetEnd": 438 },
          "quote": "isArchived | boolean | Hidden from lists"
        },
        {
          "role": "fact",
          "predicate": "has_field",
          "value": { "field": "isArchived", "present": false },
          "evidence": [
            { "repository": "8f1c…-gaia", "commit": "9d2d788", "path": "app/metadata/model/Workspace.php", "lineStart": 1, "lineEnd": 120 }
          ]
        }
      ],
      "indexedAt": "2026-12-05T14:30:04Z",
      "possiblyStale": false
    },
    {
      "id": "cf-4e02…",
      "kind": "claim_vs_claim",
      "subject": "field:Workspace.deleted",
      "predicate": "field_type",
      "sides": [
        {
          "role": "claim",
          "predicate": "field_type",
          "value": { "field": "deleted", "type": "boolean" },
          "source": { "type": "doc", "id": "d-77aa…", "projectId": "5c3e…-gaia", "field": "plainText", "offsetStart": 520, "offsetEnd": 541 },
          "quote": "deleted | boolean |"
        },
        {
          "role": "claim",
          "predicate": "field_type",
          "value": { "field": "deleted", "type": "datetime" },
          "source": { "type": "issue", "id": "5301", "projectId": "5c3e…-gaia", "field": "description", "offsetStart": 88, "offsetEnd": 120 },
          "quote": "`deleted` is a datetime set when"
        }
      ],
      "indexedAt": "2026-12-05T14:30:04Z",
      "possiblyStale": false
    }
  ],
  "truncated": false,
  "index": [
    { "repository": "8f1c…-gaia", "indexedAt": "2026-12-05T02:00:12Z", "indexedCommit": "9d2d788", "stale": false, "reasons": [] },
    { "source": "gaia", "indexedAt": "2026-12-05T14:30:00Z", "stale": false, "reasons": [] }
  ],
  "stale": false
}
```

A `has_field` fact side whose field is missing in code is written `{ "field": …, "present": false }` with the
model's evidence (the file that defines the model).

### Example: no conflicts, or none the caller may see

When there are no conflicts about the subject, or every conflict has a side the caller does not see (a doc in a
project they are not in, an issue description their role may not read), the answer is the same:

```json
{
  "subject": "model:Workspace",
  "status": "ok",
  "conflicts": [],
  "truncated": false,
  "index": [
    { "repository": "8f1c…-gaia", "indexedAt": "2026-12-05T02:00:12Z", "indexedCommit": "9d2d788", "stale": false, "reasons": [] },
    { "source": "gaia", "indexedAt": "2026-12-05T14:30:00Z", "stale": false, "reasons": [] }
  ],
  "stale": false
}
```

`status` is `ok` when the subject is known (a fact or a visible claim about it), `not_found` otherwise, as in
`GET /facts`; `not_found` always comes with `"conflicts": []`.

### Example: possibly stale

The last Gaia claim build failed, so the doc may have been fixed since the conflict was computed (the `gaia` entry is as old as the last successful claim build; reasons `source_changed`, `index_old`, `build_failed`):

```json
{
  "subject": "model:Workspace",
  "status": "ok",
  "conflicts": [
    {
      "id": "cf-1b9d…",
      "kind": "claim_vs_fact",
      "subject": "model:Workspace",
      "predicate": "has_field",
      "sides": [ "… as above …" ],
      "indexedAt": "2026-12-04T09:10:00Z",
      "possiblyStale": true
    }
  ],
  "truncated": false,
  "index": [
    { "repository": "8f1c…-gaia", "indexedAt": "2026-12-05T02:00:12Z", "indexedCommit": "9d2d788", "stale": false, "reasons": [] },
    { "source": "gaia", "indexedAt": "2026-12-04T09:10:00Z", "stale": true, "reasons": ["build_failed", "index_old"] }
  ],
  "stale": true
}
```

---

## GET /search (v2)

`GET /search?q=<text>&types=<issue,comment,doc>&limit=<n>`

Searches the Gaia sources the caller sees by keyword and by meaning, fused by reciprocal rank (D-015).

| Parameter | Required | Meaning |
|-----------|----------|---------|
| `q` | yes | The query, 1 to 500 characters after trimming |
| `types` | no | Comma-separated subset of `issue`, `comment`, `doc`; default all three. Any other value is `400` |
| `limit` | no | 1 to 50, default 20 |

Each hit is one record (the best-ranked chunk of it stands for the record): `source` (type, id, projectId, and the
`field` the best chunk is in), `title` (issue subject, the commented issue's subject, or doc title, from readable
fields only), `snippet` (plain text from the matched readable field, at most 240 characters, with no HTML),
`score` (the RRF score; only the order means something, not the value) and `indexedAt` (when this record was last
indexed). `mode` is `hybrid`, or `keyword` when the embedding model is unavailable. There is no total and no
paging in v2.

### Example: hybrid results

`GET /search?q=soft%20delete%20workspaces&types=issue,doc&limit=2`

```json
{
  "query": "soft delete workspaces",
  "mode": "hybrid",
  "hits": [
    {
      "source": { "type": "doc", "id": "d-77aa…", "projectId": "5c3e…-gaia", "field": "plainText" },
      "title": "Workspaces: data model",
      "snippet": "Workspaces are never removed: `deleted` is set to 1 and every read filters on it…",
      "score": 0.0325,
      "indexedAt": "2026-12-05T14:30:01Z"
    },
    {
      "source": { "type": "issue", "id": "4892", "projectId": "5c3e…-gaia", "field": "description" },
      "title": "Workspace delete leaves projects visible",
      "snippet": "After deleting a workspace its projects still show in the switcher; the soft-delete flag…",
      "score": 0.0161,
      "indexedAt": "2026-12-03T10:02:44Z"
    }
  ],
  "index": [
    { "source": "gaia", "indexedAt": "2026-12-05T14:30:00Z", "stale": false, "reasons": [] }
  ],
  "stale": false
}
```

### Example: keyword-only, because the embedding model is unavailable

```json
{
  "query": "dateCreated",
  "mode": "keyword",
  "hits": [
    {
      "source": { "type": "comment", "id": "c-90f1…", "projectId": "5c3e…-gaia", "field": "comment" },
      "title": "Contacts: field list",
      "snippet": "Use `dateCreated`, not `createdAt`; that's what every model has.",
      "score": 0.0164,
      "indexedAt": "2026-12-05T11:47:20Z"
    }
  ],
  "index": [
    { "source": "gaia", "indexedAt": "2026-12-05T14:30:00Z", "stale": false, "reasons": [] }
  ],
  "stale": false
}
```

### Example: nothing found, or nothing the caller may see

No match, a caller in no AI-enabled project, a match only in a project the caller is not in, and a match only in a
field the caller may not read (e.g. an issue `description` hidden from their role, when the `subject` does not
match) all give the same answer:

```json
{
  "query": "billing webhook retries",
  "mode": "hybrid",
  "hits": [],
  "index": [
    { "source": "gaia", "indexedAt": "2026-12-05T14:30:00Z", "stale": false, "reasons": [] }
  ],
  "stale": false
}
```

When the field the best chunk is in is hidden but another field of the record matches, the hit is returned with
that field as `source.field` and its snippet; a hidden field never shows in `snippet` or `title` (a comment whose
issue `subject` the caller may not read has `"title": null`).

### Example: stale Gaia index

The last two polls failed; hits are from the last good poll:

```json
{
  "query": "soft delete workspaces",
  "mode": "hybrid",
  "hits": [ "… as in the first example …" ],
  "index": [
    { "source": "gaia", "indexedAt": "2026-12-05T09:00:00Z", "stale": true, "reasons": ["build_failed", "index_old"] }
  ],
  "stale": true
}
```

Before the first successful poll, `hits` and `index` are both empty and `stale` is false, as `facts` answers for a
repository never indexed (D-007).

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
    "draft": { "type": "string", "description": "The suggestion as markdown or HTML text" },
    "subject": { "type": "string", "description": "The subject the draft describes, if any" },
    "repository": { "type": "string", "description": "Gaia Repository id; omit for every repository you can see" }
  },
  "required": ["draft"],
  "additionalProperties": false
}
```

Output: the `POST /validate` response body.

### `mnemosyne_learn` (v2)

Input schema:

```json
{
  "type": "object",
  "properties": {
    "suggestionId": { "type": "string", "description": "Clio's id for the suggestion; the idempotency key" },
    "projectId": { "type": "string", "description": "Gaia project id of the doc" },
    "docId": { "type": "string", "description": "Gaia Doc id" },
    "mode": { "type": "string", "enum": ["ask", "review", "proactive"] },
    "outcome": { "type": "string", "enum": ["accepted", "edited", "rejected", "expired"] },
    "grounded": { "type": "boolean" },
    "suggested": { "type": "string", "maxLength": 20000 },
    "kept": { "type": "string", "maxLength": 20000 }
  },
  "required": ["suggestionId", "projectId", "docId", "mode", "outcome", "grounded", "suggested", "kept"],
  "additionalProperties": false
}
```

Output: the `POST /learn` response body. `maxLength` shows the default limit; the server enforces
`MNEMOSYNE_MAX_LEARN_CHARS`.

### `mnemosyne_conflicts` (v2)

Input schema:

```json
{
  "type": "object",
  "properties": {
    "subject": { "type": "string", "description": "Subject such as model:Contact, field:Contact.deleted, or a bare model name" },
    "repository": { "type": "string", "description": "Gaia Repository id to limit the code side to; omit for every repository you can see" }
  },
  "required": ["subject"],
  "additionalProperties": false
}
```

Output: the `GET /conflicts` response body.

### `mnemosyne_search` (v2)

Input schema:

```json
{
  "type": "object",
  "properties": {
    "q": { "type": "string", "minLength": 1, "maxLength": 500, "description": "What to search for" },
    "types": {
      "type": "array",
      "items": { "type": "string", "enum": ["issue", "comment", "doc"] },
      "description": "Record types to search; omit for all"
    },
    "limit": { "type": "integer", "minimum": 1, "maximum": 50, "default": 20 }
  },
  "required": ["q"],
  "additionalProperties": false
}
```

Output: the `GET /search` response body. `types` is an array here and a comma-separated string in REST.

---

## CORS (v2)

REST routes answer cross-origin requests only from the origins in `MNEMOSYNE_CORS_ORIGINS` (comma-separated exact
origins, e.g. `http://prom.projects4.me`; empty by default, which turns CORS off) (D-016). Allowed methods: `GET`,
`POST`, `OPTIONS`; allowed request headers: `Authorization`, `Content-Type`; no credentials (cookies). `/mcp` and
`/health` send no CORS headers. A preflight from another origin gets no `Access-Control-Allow-Origin`, and the
browser blocks the call; access is still decided by the bearer token.

---

## Review against Clio (Ares `docs/architecture/clio/decisions.md`)

| Clio decision | What it needs | Where this contract gives it |
|---------------|---------------|------------------------------|
| D-005: facts and validate ground a suggestion | `facts` for what the doc touches, `validate` before offering | `GET /facts`, `POST /validate`, unchanged by v2; `candidateRules` is a new key Clio may ignore |
| D-005: missing or stale knowledge is labelled ungrounded, never a pause | An "indexed as of" date on every answer; Clio decides what is stale | `index` (`indexedAt`, `indexedCommit`, `stale`, `reasons`) on every read, a `gaia` entry for Gaia sources; `not_found` and `valid: null` for no knowledge; `possiblyStale` on conflicts |
| D-005: Clio does not mine repositories or Gaia records | Mnemosyne reads them | Repositories (D-006) and Gaia issues, comments and docs (D-010) |
| D-006: accept, edit and reject outcomes go to `learn` | The suggestion, what the person kept, the outcome, the mode, grounded | `POST /learn` with exactly those keys plus `suggestionId`, `projectId`, `docId` |
| D-006: when Mnemosyne is off, outcomes are dropped and Clio keeps working | `learn` never blocks | `202` with asynchronous rule updates; any error or `503` means "drop and log" for Clio |
| D-006: what `learn` does and when a learned convention becomes a fact is Mnemosyne's decision | A stated policy | Candidate rules, hints only, never violations, never promoted (D-014) |
| D-006: feedback carries no more of the doc than the suggestion and its edited form | No doc body in `learn` | Only `suggested` and `kept`; size-limited; removed with the doc and after the retention period (D-014) |
