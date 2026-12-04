# Security remediation: compatibility and migration

These notes describe the local patches accompanying the November 25, 2026 scan.
Applying the source changes does not rotate existing credentials or deploy AWS resources.

## Web fetch tools

The shared deployed web-tool template now connects to an address from the public DNS
answer that it validated. HTTP Host and HTTPS certificate verification retain the
requested hostname. Mixed public/private answers and redirects are rejected.
Responses are limited to 256 KiB before decoding; the returned page excerpt remains
8,000 characters. Page fetches share one deadline across connection, TLS, response
reads and retries. Each socket read uses the remaining time, so trickling bytes
cannot continually reset the timeout. Fixed-host weather and Wikipedia helpers
also cap response bytes and retry budgets.

Redeploy existing dynamic-tool Lambdas, generated standalone MCP servers, and
downloaded CloudFormation bundles so their embedded template includes the change.

## Workflow edits and ACL revocation

Every workflow save uses the revision on which its authorization and document were
built, including clients that omit `expectedRevision` and Git-sync operations.
An ACL change between authorization and persistence produces HTTP 409 and preserves
the newer ACL. Writes also require the original server-created row and owner:
deleting or reimporting the same identifier cannot authorize an old save even
when the replacement starts at revision zero. Reload the workflow and recheck
access before retrying. Internal callers must build updates from the authorized
stored model, preserving its owner and creation timestamp.

## Identity secret references

User-authored canvas `clientSecretRef` fields require a complete Secrets Manager
ARN. Bare names are ambiguous with secret values and are removed before durable
flow, workflow, and registry persistence or export. The frontend also rejects
ambiguous values in the external identity editor.

Replace existing short names with full ARNs obtained from Secrets Manager. Keep
the secret itself in Secrets Manager; never paste its value into the reference
field. Historical canvases remain readable with an invalid reference removed so
the owner can replace it. Deployment requires the missing reference to be repaired
and verified against its owning deployment. Rotate any value previously saved as
a reference and remove historical
copies or backups according to the organization's retention process.
Trusted runtime credential records retain their separate owner-bound resolver.

## Shared EventBridge and S3 subscriptions

Subscriptions to the account's shared event bus require the server-resolved
`admin` scope, regardless of optional advisory RBAC flags. Normal builders retain
cron and webhook triggers. Runtime ownership remains required for administrators.
This is an administrator-managed source model: administrators must review which
source patterns and S3 buckets may be delivered to each runtime.

New approved rows carry a server-written boolean `event_source_authorized`.
Request bodies cannot grant this authority. Provisioning and dispatch reject
historical shared-source rows without that exact boolean. Review and recreate
approved subscriptions through the administrator route, and remove unwanted
historical rules. Do not mark old rows approved without reviewing their sources.
