# Decisions about votes

### D-900 — Votes keep a soft-delete flag

| | |
|---|---|
| Status | Accepted |
| Decision | Votes are soft-deleted. |

## Votes

| Field | Type |
|---|---|
| deleted | boolean |
| dateCreated | datetime |

`Membership` has `deleted`. The `Scheduletick` model has no `isDeleted` field.
