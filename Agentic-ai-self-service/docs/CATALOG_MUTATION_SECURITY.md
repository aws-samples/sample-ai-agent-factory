# Catalog mutation security

Prompt and agent-registry mutations use the exact entry the API authorized.
The store checks its owner, `entry_id` and `revision` in the same DynamoDB call
that writes or deletes the item. A name being reused by another publisher, or
even recreated by the same owner, does not transfer an earlier request's
authorization. Concurrent edits return HTTP 409 so the client can reload and
retry. Existing cross-owner requests continue to return HTTP 404.

Create requests use `attribute_not_exists` unless the API already authorized an
existing entry for replacement. An unchanged registry republish still retains
approval only when the stored canvas and review provenance match. Admin review
and delete remain supported, but are bound to the entry the admin actually
read. Prompt versions are appended to the authorized revision; concurrent
version additions no longer silently lose history.

`entry_id` is a server-generated opaque identifier. `revision` advances on
catalog content, metadata or review mutations. Both are internal store fields;
the public create/update request and response models do not change. The
DynamoDB and LiteLLM sidecar providers propagate `expected_entry` through every
write. Custom providers must implement that contract rather than discard it.

Clone usage counts are incidental telemetry. They compare the clone-authorized
entry and skip the update when the item disappeared, was replaced or changed
revision. They never create an absent item. A failed/stale telemetry update does
not fail an otherwise authorized clone. Counting usage does not change a
catalog revision, so browsing and cloning do not invalidate ordinary author
edits.

## Rollout and existing rows

Deploy all prompt/registry handlers and provider implementations together and
drain old Lambda versions or aliases that can write these tables. An old writer
that does not advance revisions cannot participate in the new compare-and-set
protocol. Keep legacy writers disabled after cutover.

Valid preexisting entries need no bulk migration. Missing or explicitly empty
`entry_id`, and absent or zero `revision`, are compared as legacy state. Their
first successful mutation receives a fresh identifier; content mutations also
advance the revision. Every newly created entry receives a fresh identifier.
The same rules preserve valid legacy approval records.

The former telemetry upsert could already have left rows containing only table
keys and `usage_count`. Catalog queries automatically isolate records that fail
model validation, preserving valid organization browse, owner/public listings
and the pending-review queue. They emit a count-only operator warning without
record keys, owner/provenance, raw content or validation details. Database query
failures still propagate; they are never treated as invalid individual rows.

Read isolation leaves persistence untouched, and the usage fence prevents new
malformed records. Neither control repairs a live table. An authorized operator
should inspect and back up any isolated malformed entries. Reconstruct a row
only from an authenticated publisher record with verified ownership and
content. Otherwise quarantine the malformed record and condition its removal
on the exact backed-up attributes, so a valid concurrently published entry
cannot be deleted by cleanup. Do not infer an owner from the slug or a user's
request, and do not delete rows merely because a read failed.

The regression suite uses deterministic interpositions and moto's DynamoDB
condition evaluator. It covers foreign-owner and same-owner replacement,
write-time recreation, concurrent metadata changes, legacy state, admin review,
deleted/malformed-row telemetry, historical-row read isolation, confidential
diagnostics, and valid owner/shared-consumer behavior. Live AWS cutover and table
repair require separate deployment evidence.
