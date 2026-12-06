# Frozen records corpus

The Gaia records and decision records the claim extractor (am-5423) and the conflict detector are measured against,
with the claims a person decided each one states. Nothing here is produced by the code under test. Claim model:
`app/domain/claims.py` (decision D-012); JSON form: `app/serialisation/contract_json.py`.

## Contents

- `sources/` (byte-exact, hashed in `MANIFEST.json`; `.gitattributes` keeps it out of line-ending normalisation):
  - `issues/<number>.json`: 30 **real** records (23 A Gaia, 7 A Prometheus): subject, description and comments as plain
    text (HTML stripped, as Mnemosyne indexes them). Author names are not stored.
  - `docs/<slug>.html`, `docs/<slug>.txt`, `docs/index.json`: 26 **written samples**, not real records (Gaia had no
    usable doc records for this). `html` and `plainText` come from the real renderer, deltos `editorExtensions()` →
    `generateHTML` / `generateText`, which is what Hermes writes to `Doccontent` on save, and are used byte for byte.
    Each doc is written against the Gaia models of the am-5352 corpus (commit `e9288af`); `index.json` has the project
    (`agaia` or `aprom`), title and what the doc tests.
  - `decisions/D-005.md`, `D-008`, `D-010`, `D-012`, `D-013`: five decision records, copied section by section from
    `docs/architecture/decisions.md` at Mnemosyne commit `a660c3a`.
- `expected-claims/<kind>/<name>.json`: the hand-checked claims of each source, one file per source (`[]` when it
  states none), in the claim JSON of `claim_to_json`.
- `expected-conflicts.json`: the conflicts (D-013, am-5424) among all the hand-checked claims and the hand-checked
  facts of `../expected/models/`. Each side is `{"role": "claim" | "fact", …}` with the claim JSON or the fact JSON;
  a `has_field` fact side for a field the model lacks is `{"field": …, "present": false}` with the model's evidence.
  Each one was checked against the doc text and the model file: `Upload.fileSize` is a `varchar` in `uploads-limits` and
  an `int` in `uploads-old`; `wiki-locking` says `Wiki` has `locked`, `wiki-cleanup-plan` that it has not; the
  `Membership` creation time is `dateCreated` in the code and `createdAt` in `roles-and-permissions`. The six
  `workspace-counters` fields are true to the facts but not to the code: `Workspace.php` declares them under
  `computed`, which the v1 model parser does not read, so they have no `has_field` fact. `boolean` for `bool` in the
  same doc is a synonym, not a conflict, and the docs about models the corpus facts lack (`Milestone`, `Savedsearch`,
  `Notificationrule`, …) give no `claim_vs_fact`.
- `MANIFEST.json`: the sha256 of every file under `sources/`.

## How the sources were selected

- Issues: the A Gaia issues whose subject contains "field" and A Prometheus issues about fields and models, from the
  oldest (one-line, empty description) to the newest (long, with code spans), so that rules see both. The
  `tests/test_claims_corpus.py` manifest test fixes the set.
- Ids: an issue's `id` is its issue number as the stand-in for Gaia's id, and `projectId` is the project short code
  (`agaia`, `aprom`); a comment would be `<number>:<k>` (k from 1). People's names are `Person A` to `Person D`; the
  test checks that no name from a list of hashes is present and that only those placeholders occur.
- Docs: written to cover the cases D-012 names (tables with and without a Type column under a heading or a bold
  caption; has, lacks, type and role phrases; list forms and pronouns; stale docs; a planned model; a negative-control
  doc; emoji, Urdu and German text for code-point offsets; a field named `type`; a field named like its model;
  task-list items; a markdown table pasted as text). Two pairs are `claim_vs_claim` for D-013, one across two projects
  (`wiki-locking` in `aprom`, `wiki-cleanup-plan` in `agaia`).
- Decision records: those that talk about records, fields and roles, including D-012, whose own examples
  (`` `Contact` has `deleted` ``) are examples and not claims.

## How the claims were checked

1. The doc author listed the intended claims per doc (`intendedClaims`, with whether each agrees with the am-5352
   corpus models, contradicts them or concerns a model the code does not have); a script compared them with the
   corpus model files. That is the author's intent and was not copied as is.
2. For each doc I read the `plainText` and, where the structure matters, the `html` (tables, code spans, task items) and
   decided for every sentence and table row whether it states a claim by D-012's fixed phrases, then set its quote and
   offsets. The quote is the sentence (prose) or the cell text from the field to its type (table). A helper located the
   quote in the text; it is not part of the repository.
3. `tests/test_claims_corpus.py` checks that every file loads as claims, that `text[offsetStart:offsetEnd]` equals the
   quote for all 189 claims (code points, so the emoji doc catches a UTF-16 count), and that a claim is unique per
   statement and source.
4. The 30 issues and 5 decision records were read in full and searched for the fixed phrases (`has`, `no … field`,
   `is a <type>`); none states a claim in one (`expected-claims/issues` and `decisions` are all `[]`). Real records say
   "Add X field to Y model": a task, not a statement. Those are the precision test of the corpus, and the docs hold the
   positives.

## Decisions on the open points (they bind the extractor, am-5423)

- **A table row**: every row under a heading naming a model gives `has_field`, and `field_type` when there is a Type
  column. A table without a Type column (`project-fields-no-types`) gives only `has_field`.
- **Types are as written** (`boolean` in `workspace-counters`, `json` in `dashboard-widgets`): `value.type` is the
  word in the text, the vocabulary is open. Whether `boolean` equals Gaia's `bool` is for the conflict step (am-5424), so
  the extractor does not normalise and does not drop them.
- **Unchecked task items** give no claim (`wordCount` in `release-checklist-tasks`): they state a to-do. Checked ones do.
- **Two subjects in one sentence** (`` `Issue` and `Milestone` have `startDate` `` in `ambiguous-subjects`): no claim.
  Precision comes first; only the qualified form `Issue.statusId is a varchar` is certain there.
- **A pasted markdown table** (`markdown-paste`): no claim; the backticks are plain characters, not code marks.
- **Workspace-wide role sentences** with no model (`field-role-conventions`, "Soft delete uses `deleted`"): no claim.
  They are convention material (D-008), and claim vs convention is not a conflict (D-013). A role sentence about one
  model (`Comment` … `createdAt`) is a `role_name` claim.
- **Sentence and quote**: when several claims come from one sentence they share its quote and offsets.
- Because `plainText` loses code marks and flattens tables to cells, an extractor has to read code spans and rows from
  `html` and map them to `plainText` offsets.
