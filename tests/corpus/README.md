# Frozen Gaia corpus

A byte-exact copy of the real Gaia sources every parser and the convention miner are tested against, with expected
facts that were checked by hand. Nothing here is produced by the code under test.

## Contents

- `gaia/`: Gaia files at the commit in `MANIFEST.json` (`e9288af005664c0a79dc68270d298031db164af5`, branch `dev`):
  - all 87 `app/metadata/model/*.php`;
  - `docs/architecture/rbac/decisions.md` and `docs/architecture/docs/decisions.md`;
  - `db/manual/workspaces_default.sql`.
- `MANIFEST.json`: the Gaia commit and the sha256 of every file under `gaia/`.
- `expected/`: the hand-checked facts (fact-model JSON as in `docs/contract.md`, read with
  `app.serialisation.contract_json`):
  - `models/<Model>.json`: `table`, `has_field`, `has_relation` (model) and `type`, `field_role` (field),
    `relation_type`, `target` (relation) facts for ten models: Repository, Issue, Doc, Workspace, Scheduletick,
    Agentcredential, Workspacemember (a view), Membership and Vote (no `deleted`), Project (hasOne, hasMany and
    hasManyToMany relations);
  - `decisions.json`: `title` and `status` facts of ten decision records (five from each file, including a status that
    is a sentence: Docs D-001);
  - `conventions.json`: the five field-role conventions with support, total and every exception;
  - `sql_workspaces_default.json`: the tables and columns the SQL file reads or writes (not fact-model JSON: the v1
    vocabulary has no SQL predicate yet; the SQL parser issue decides how it becomes facts).
- `.gitattributes` keeps `gaia/` out of line-ending normalisation: some Gaia files (10 at this commit, e.g. `Converser.php`) have CRLF endings
  and the manifest hashes bytes.

## Conventions used in the expected files

- Values are the raw metadata: `type` is Gaia's (`varchar`, `bool`, `datetime`, `int`, `text`), so `bool`, not the
  contract example's illustrative `boolean`. A field has `role` in `has_field` and a `field_role` fact when its name
  is one of Gaia's role fields (`deleted`, `dateCreated`, `createdUser`, `dateModified`, `modifiedUser`).
- A relation value is `{relation, type, target}` with the model name after the last `\` of `relatedModel`.
- Evidence lines are 1-based and inclusive: a field is its `'name' => array(` to closing `),`; `table` is the
  `tableName` line; a relation is its block under `relationships`; a decision is its `### D-NNN` heading to its
  `| Status |` row; a convention exception without the field is the model's declaration (`$models[...]` to the end of
  `fields`). A convention's `evidence` is the first five supporting models alphabetically.
- Conventions count all 87 models, views included. `support` counts the models that have the field **with the
  dominant type**; every other model is an exception (`{"field": null}` when absent; the field and its type when the
  type differs: `Userecentactivity.dateCreated` is `varchar`).

| Role | Field | Support / total | Exceptions |
|------|-------|-----------------|------------|
| soft_delete | `deleted` | 58 / 87 | 29 |
| creation_time | `dateCreated` | 66 / 87 | 21 (20 without it, 1 varchar) |
| creator | `createdUser` | 59 / 87 | 28 |
| modification_time | `dateModified` | 56 / 87 | 31 |
| modifier | `modifiedUser` | 51 / 87 | 36 |

The issue's first estimate (deleted 53/82, dateCreated 62/82, createdUser 55/82) was from an older Gaia; these are
the counts at the pinned commit. The counts use the **metadata field**. D-008 prefers behaviour evidence: at this
commit `softDeleteBehavior` is listed by 54 models, four fewer than have the field (Docassist, Docversion,
Docversionstate, Scheduletick have `deleted` without it), so the miner issue must decide which basis it counts.

## How the expected files were checked

1. Each fact was read against the source file: the model files and decision records opened and the lines compared with
   the evidence ranges (`sed -n 'A,Bp'`).
2. The conventions were counted two independent ways that agree: a throwaway script over the field blocks and
   `grep -lE "^ {8}'deleted' =>"` (and the other four names) over the model files. The `behaviors` lists were
   compared with the fields for the note above.
3. The decision titles and status rows were read from the files by eye. The SQL columns were read from the statements.
4. `tests/test_corpus.py` checks the shape and that every evidence path, commit and line range fits the corpus.

The throwaway script is not part of the repo: it only helped with the volume of line numbers, and the expected files
are the artefact that was reviewed.

## Refreshing the corpus

A new Gaia commit is a reviewed PR of its own:

1. Copy the same file set from the new Gaia commit into `gaia/` (delete what Gaia deleted).
2. Regenerate `MANIFEST.json` (new commit, sha256 of every file under `gaia/`).
3. Re-check every expected file by hand against the new sources (line numbers move, counts change) and replace the
   `commit` in their evidence.
4. Run `tests/test_corpus.py`: it fails on any file that differs from the manifest, goes missing or is not listed.
