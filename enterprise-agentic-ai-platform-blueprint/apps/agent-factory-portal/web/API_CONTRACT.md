# Agent Factory Portal: API contract

This is the hand-off between the web front end in this directory and the portal API. It lists
every request the front end makes. The source of truth for the types is
[`src/api/client.ts`](src/api/client.ts) and [`src/types/index.ts`](src/types/index.ts); the test
`src/api/client.test.ts` fails if the paths or query parameters below change.

## Rules that apply to every endpoint

- **Read-only by default.** With `features.governedActions` off (the default) every request is
  a `GET`: the front end sends no `POST`, `PUT`, `PATCH` or `DELETE` and no request body, and
  the code that could is never downloaded. With it on, the front end additionally calls the
  endpoints of the governed sections below, and writes only to `/registrations...` and to an
  agent's `/containment...`, and, where those are switched on as well, to a cell's
  `/release...` (`features.releaseApproval`) and to `/proposals...`
  (`features.changeProposals`).
- **Base path.** Paths below are relative to `apiBaseUrl` from `/config.json`, which already ends
  in `/api/v1` (for example `GET {apiBaseUrl}/agents` is `GET /api/v1/agents`). The portal
  serves the API on the site's own origin, so `apiBaseUrl` is the path `/api/v1`. An API on
  another origin (a deployment made before the API moved behind the site's distribution) is
  still supported with an absolute `https` URL.
- **Authentication.** Each request carries `Authorization: Bearer <token>` and
  `Accept: application/json`. A write with a body also sends `Content-Type: application/json`.
  No identity header such as `x-user-email` is sent, and no `Content-Type` on a `GET`.
  - `authProvider: "cognito"`: the token is the Cognito **ID token** (`token_use: "id"`), whose
    `aud` is the app client id. The access token is never sent.
  - `authProvider: "entra"`: the token is the Entra **access token** for `entra.apiScope`.
- **Caller header.** To a same-origin API, each request that carries a token also carries
  `X-Portal-Caller`, except the profile read (`GET /users/me`). Its value is the caller key:
  the `caller_key` of the last answer of `GET /users/me` (endpoint 1), sent as it was
  received. The firewall in front of the API counts requests per person by this header. The
  key is a keyed hash that only the API's gateway can make, so nobody else can work out a
  person's key, and the gateway refuses a request whose header is not the key of the verified
  token's subject (403) or is missing (401).
  - **No subject in a header.** The header never carries the token's subject, and the front
    end does not read a token's payload. The key is opaque to it: it is never computed,
    compared or shown.
  - **Memory only.** The key is held by the API client (`src/api/client.ts`) and nowhere
    else: it is not written to session or local storage, and it is taken out of the profile
    the pages are given. A reload reads it again with the profile.
  - **The profile read carries no caller header**, also when a key is held. It is the request
    that hands the key out, so it must work before a key is known and after a key has been
    retired. It also keeps working while the firewall is limiting the person's other requests.
  - **A key the gateway no longer accepts.** On a 403 with the body `{"message":"Forbidden"}`
    to a request that carried a key, the front end reads `/users/me` again once, takes the key
    of that answer, and repeats the request once. A burst of such refusals shares one read.
    The request is repeated only when the key is another one than it carried: with the same
    token and the same key it would be the same request, which the gateway answers from its
    cached refusal. If the repeat is refused too, if the key did not change, or if the profile
    cannot be read, the gateway sentence of the table below is shown. This covers a key that a
    rotation of the gateway's secret retired while the page was open. A write is repeated the
    same way: the gateway refused it before any function of the API ran.
  - **No key, no header.** When the profile carries no `caller_key`, or `null`, or a value
    that is not plain header text (visible ASCII without spaces, at most 256 characters), no
    caller header is sent. That is an API reached without its gateway, or an older API. Such
    an API does not ask for the header.
  - The header is also left out when the API is on another origin (`apiBaseUrl` is an
    absolute URL whose origin is not the page's), whatever its profile carries: such an API
    does not look at the header, its CORS configuration allows only `authorization` and
    `content-type`, so the header would fail the preflight, and a key is not handed to
    another origin. And it is left out of a request without a token.
  - The portal reads the profile before it draws a page ("The profile comes first" below),
    so no page request is sent before the key is known. A gateway that requires the header
    answers 401 to a request without it, which follows the 401 rule below.
- **401.** On a 401 the front end obtains a fresh token and retries the request once. If the retry
  is also refused it reloads the page once, so that the sign-in provider can start over. A
  401 that survives in the page load that this reload started is not answered with another
  reload. It is reported: "Your session could not be verified. The API did not accept it,
  and neither renewing the token nor reloading the page helped. Sign out and sign in again.
  If that does not help either, ask an administrator to check the sign-in configuration: the
  token audience, the requested scope, and the app client or app registration the API
  trusts." The sentence names no single cause, because the page cannot tell a session that
  can no longer be renewed from a token the API rejects. When the refused request is the
  profile read, the sentence is the cause on the profile card, which offers Retry and Sign
  out ("The profile comes first" below). For any other request it is the message of that
  page's own error card, and Sign out is in the profile menu. An API must therefore answer
  401 only for a missing, expired or invalid token (or a missing caller header), and 403 for
  a valid token that lacks permission. The body of a 401 is not read, so the gateway's
  `{"message":"Unauthorized"}` and an API body with a `detail` are handled alike.
  - **What remembers the reload** is a count in session storage (`afp.auth.401count`),
    written before the reload. A page load decides once, on the count it found when it sent
    its first request: a burst of refused requests shares one reload, and a page load that
    the reload started never reloads for a 401 again, whatever else succeeds beside it.
  - **What removes the count**, so that a later 401 gets its one reload again: a sign-in
    that was completed (the sign-in provider removes the count after the redirect back from
    the identity provider, and at no other page start), and a request with a token that
    succeeds on another route than the profile read, in a page load in which no 401 has
    survived. A successful profile read removes nothing, and neither does a page start with
    a session that was already there. Both happen in every page load, also where the profile
    read answers and every other route answers 401 (a distribution that does not forward
    the caller header, or a profile without a caller key behind a gateway that asks for
    one), and the page would then reload without end.
  - **After the sentence** the count stays (it is written back as it was found), so the
    page loaded again by hand shows the sentence at once, without a reload of its own. It
    goes when the person signs in again, or when the API accepts the session again.
  - **The redirect's address loaded a second time (Cognito).** The address stays
    `/auth/callback?code=...&state=...` until the profile has been read, and an
    authorization code can be redeemed once. A page that is loaded again there (the reload
    after a 401 that follows a sign-in at once, the browser's reload, its Back button) uses
    the session the load before left, when that has not expired, opens the start page and
    leaves the count alone. Without such a session, or when the answer of the identity
    provider reports an error, the sign-in page shows the failure as before.
- **Refusals in front of the API.** The layers in front of the API answer without a `detail`,
  and the front end words them itself. None of them is retried, except the gateway's 403 to a
  request that carried a caller key, which is repeated once with the key read again (see
  "Caller header" above).

  | Answer | From | Shown |
  |---|---|---|
  | 403, body `{"message":"Forbidden"}` | the API's gateway (the caller header is not the caller key of the token's subject, or the request did not come through the site's distribution) | after the one repeat described under "Caller header", or at once when the request carried no key: "The portal's gateway refused the request before it reached the API. Reload the page and try again. If it is refused again, ask an administrator to check the portal deployment." |
  | 403, body that is not a JSON object (a page, or empty) | the firewall, when a rule blocks the request | "The request was blocked by the portal's firewall." |
  | 429, body `{"detail": "..."}` | the firewall's rate limit | the sentence of `detail`, as for any API error |
  | 429 without a `detail`, for example `{"message":"Too Many Requests"}` | the gateway's request budget | "Too many requests. Wait a moment and try again." |

  A 403 with a `detail` is the API's own answer and is shown as before. A 403 with any other
  JSON body, and a 5xx without a `detail` (the gateway's `{"message":"Internal Server Error"}`
  included), name the status as before. `Retry-After` is not read.
- **503 when the caller cannot be verified.** The API verifies the caller's token in its
  functions as well as at its gateway. When the identity provider's signing keys cannot be
  fetched, any endpoint answers 503 with a sentence in `detail` and nothing was read or done.
  A page shows that sentence in its error state with Retry, like any failed read, and an
  action shows it under "Nothing was changed". The export (endpoint 37) and the evidence
  document (endpoint 41) ask for a file; when they fail the front end reads the error body
  all the same, so the page shows the sentence after "The export failed." or "The evidence
  could not be downloaded.". An error body that is not JSON, is empty or is larger than
  64 KB is not read, and the page then names the status, as it does for any other request
  whose error carries no `detail`.
- **The profile comes first.** Nothing of the portal is drawn until `/users/me` has answered,
  because the role decides what every page offers. If the read fails with no response, a 429
  or a 5xx, the front end reads again after 1 second and then after 3 seconds, saying
  nothing. After that, or at once for any other status, it shows one card: "Your profile
  could not be read", then the cause on a line of its own (the sentence of `detail`, closed
  with a full stop when it has none), then "Your role decides what the portal offers you, so
  nothing is shown until it is known.", then two buttons side by side inside the card: Retry
  (the primary one, which starts over, quiet re-reads included) and Sign out. A 401 follows
  the rule above and is not read again here. The read carries no caller header.
- **Errors.** A non-2xx response should carry `{ "detail": string }` (type `ApiError`). `detail`
  may also be a list of `{ loc: (string | number)[], msg: string, type?: string }`. The text is
  shown to the user as is, so it must not contain a token, an ARN with an account id, or a
  response body from another service. A request that gets no answer at all (the browser is
  offline, the connection was dropped, the request was blocked on the way) is shown as "The
  portal API could not be reached.", with no status; the transport's own words ("Network
  Error") are not shown. Where a page puts the cause beside a sentence of its own (the
  profile card, the shared accounts section, the two downloads, the runtime status of an
  agent, the two catalog fallbacks, the containment state), a cause that does not end a
  sentence, such as a bare status or an error code, is closed with a full stop
  (`src/components/shared/sentence.ts`). A card that shows the cause alone shows it as it
  arrived.
- **Read scope.** The API may narrow every read to the tenants the caller's groups hold. The
  front end never narrows anything for that itself; it only says what it is told:
  - `read_scope` on `/users/me` (endpoint 1) decides the notice above every page, the wording
    of the lists and whether the "My tenants" switch is offered.
  - `read_scope` on an aggregate document (endpoints 15, 18, 21, 36, 38, 42 and 48) describes
    that answer and wins over the profile for the wording next to it. Lists are bare arrays
    and carry none; their wording follows the profile.
  - The response header `X-Portal-Read-Scope: fleet | tenants` is read on the two downloads
    only (endpoints 37 and 41). Same-origin it is readable as it is. Cross-origin, that needs
    `x-portal-read-scope` in `Access-Control-Expose-Headers`; when the header cannot be read
    the profile stands in.
  - Only the words `fleet` and `tenants` are understood. A missing `read_scope`, or another
    word, is "not said": no notice, the wording of a fleet reader, the switch offered as
    before. An API that does not scope reads therefore needs no change.
  - An item outside the caller's tenants must answer 404 with the body of an unknown id. The
    pages show their one "not found" state and say nothing that hints the item may exist.
- **404.** The detail pages show a "not found" state for a 404 on `GET /agents/{id}`,
  `GET /mcp-servers/{id}`, `GET /registrations/{id}` and `GET /proposals/{id}`. A 404 on `GET /agents/{id}/evals/runs` is shown as "No release
  evidence" and a 404 on `GET /agents/{id}/runtime` as "No runtime is recorded".
- **A read an older API does not serve.** Endpoints 42 to 51 are newer than the rest, and the
  front end must keep working against an API that does not have them. Such an API answers 404,
  and that is the only signal read: no version is compared and nothing is probed at start.
  - 42 (`/catalog/golden-paths`): the Golden paths page says that the catalog is not available
    here; the onboarding intake and the registration form take the golden path as free text;
    an agent's page shows the declared golden path without a support chip.
  - 43 (`/me/agents`): the My agents page says that the list is not available here and points
    to the Agents page.
  - 44 (`/agents/{id}/tool-access`): the Tool subscriptions tab shows no "Effective access per
    tool" section at all, and reads as it did before.
  - 45 (`/mcp-servers/{id}/promotion-check`): the Policies tab shows no promotion check.
  - 46 (`/agents/{id}/posture`) and 47 (`/agents/{id}/data-access`): the agent's Security
    posture and Data access tabs are listed all the same, and each says "... is not available
    here. The API of this deployment does not serve this view."
  - 48 (`/fleet/posture`) and 49 (`/fleet/shared-accounts`): the fleet page shows no "Posture
    sources" and no "Shared accounts" section.
  - 50 (`/cost/summary`): the Cost page says "The cost overview is not available here. The
    API of this deployment does not serve billed cost." The menu lists the page only when
    `/config.json` says `features.cost: true`, which the portal stack writes together with
    the API that serves it.
  - 51 (`/cost/agents/{id}`): the agent's Cost tab shows no "Billed cost" card, and its
    usage reads as it did before.
  - 54 and 55 (`/proposals`, with `features.changeProposals` on): the Proposals page says
    "Change proposals are not available here. The API of this deployment does not serve
    change proposals." A 404 on endpoint 55 is the page's "not found" state.
  - Endpoint 8 without `release_approval`, `pending_approval` and `release_decisions`: the
    Release evidence view shows nothing of a release approval.
  - The fields that came with them are optional: without `Agent.posture_sources` the agent's
    Overview says nothing about security services, and without
    `ContainmentView.shared_account` the Containment tab shows no line about a shared account.

  **Which 404 is a missing route.** Endpoints 44, 46, 47 and 51 carry an agent's id and endpoint
  45 a tool gateway's, and the API answers 404 for them in two ways: `{"detail": "Not Found"}`
  for a path it has no route for (the framework's own answer), and a sentence of its own for
  an item the caller is not shown or is no longer shown (`{"detail": "Agent not found"}`, the
  sentence for an agent that is withheld while its account cannot be read, or
  `{"detail": "MCP server not found"}`). Only the first is read as "not served", together
  with a 404 that carries no `detail` sentence at all, which is what a gateway or a proxy in
  front of the API answers. A 404 with any other `detail` is a failure: the two tabs and the
  tool-access section show "Couldn't load ..." with that sentence and Retry, and the
  promotion card shows "Couldn't run the promotion check" with it, and the Cost tab shows
  "Couldn't load the billed cost" with it in place of the "Billed cost" card. The page has
  loaded the agent or the gateway before any of the five is asked, so this happens when the
  inventory changes in between. The rule is `isRouteNotServed` in `src/api/client.ts`.

  Any other failure of these reads (a 403, a 5xx, no response) is never taken for a missing
  feature. The two pages, the tool-access section, the promotion card, the two tabs and the
  two fleet sections show it as an error with Retry, as for every read. A failed read of
  endpoint 49 says that the state of the tenant-tag guard is not known; nothing is ever shown
  as verified from it. The intake and the registration form, which only use the catalog to
  fill two selects, fall back to free text and say that the catalog could not be read. The
  Cost page and the "Billed cost" card show a failure as one too, with Retry; the one answer
  that is not a failure is the API's own 403 of endpoint 50, which carries a sentence and is
  shown as that sentence, without Retry (see endpoint 50).
- **Unknown fields are ignored.** The API may return more fields than are listed here.
  Optional fields (`?`) may be absent or `null`.
- **Identifiers in paths** are sent through `encodeURIComponent`.
- **Timestamps** are ISO 8601 strings in UTC. **Dates** in query parameters are `YYYY-MM-DD`.

## Endpoint summary

| # | Method | Path | Query parameters | Response type |
|---|--------|------|------------------|---------------|
| 1 | GET | `/users/me` | none | `CurrentUser` |
| 2 | GET | `/agents` | `lifecycle_state?` | `Agent[]` |
| 3 | GET | `/agents/{id}` | none | `Agent` |
| 4 | GET | `/agents/{id}/runtime` | `stage?` | `RuntimeStatus` |
| 5 | GET | `/agents/{id}/deployments` | `stage?`, `limit?` | `Deployment[]` |
| 6 | GET | `/agents/{id}/traces` | `page`, `limit` | `TracePage` |
| 7 | GET | `/agents/{id}/metrics` | `date_from`, `date_to` | `AgentMetrics` |
| 8 | GET | `/agents/{id}/evals/runs` | none | `EvalRuns` |
| 9 | GET | `/agents/{id}/mcp-grants` | none | `AgentMcpGrant[]` |
| 10 | GET | `/mcp-servers` | `lifecycle_state?` | `McpServer[]` |
| 11 | GET | `/mcp-servers/{id}` | none | `McpServer` |
| 12 | GET | `/mcp-servers/{id}/policies` | none | `CedarPolicySet` |
| 13 | GET | `/mcp-servers/{id}/policy-enforcement` | none | `CedarEnforcement` |
| 14 | GET | `/mcp-servers/{id}/grants` | none | `Grant[]` |
| 15 | GET | `/governance-graph` | none | `GovernanceGraph` |
| 16 | GET | `/principals/{id}` | `kind` | `PrincipalDetail` |
| 17 | GET | `/observability/settings` | none | `ObservabilitySettings` |
| 18 | GET | `/observability/metrics` | `scope`, `date_from`, `date_to` | `ScopeMetrics` |
| 19 | GET | `/guardrails` | none | `GuardrailTemplate[]` |
| 20 | GET | `/guardrails/{id}` | none | `GuardrailTemplate` |
| 21 | GET | `/fleet/health` | none | `FleetHealth` |
| 22 | GET | `/catalog/models` | none | `CatalogModel[]` |
| 23 | GET | `/catalog/tools` | none | `CatalogTool[]` |
| 36 | GET | `/fleet/summary` | none | `FleetSummary` |
| 37 | GET | `/agents/export` | `format` | a file (`text/csv` or `application/json`) |
| 38 | GET | `/omni/observed-services` | `hours` | `ObservedServices` |
| 41 | GET | `/agents/{id}/evidence` | none | a file (`application/json`) |
| 42 | GET | `/catalog/golden-paths` | none | `GoldenPathCatalog` |
| 43 | GET | `/me/agents` | none | `MyAgents` |
| 44 | GET | `/agents/{id}/tool-access` | none | `AgentToolAccess` |
| 45 | GET | `/mcp-servers/{id}/promotion-check` | `days` | `PromotionCheck` |
| 46 | GET | `/agents/{id}/posture` | none | `AgentPosture` |
| 47 | GET | `/agents/{id}/data-access` | none | `AgentDataAccess` |
| 48 | GET | `/fleet/posture` | none | `FleetPosture` |
| 49 | GET | `/fleet/shared-accounts` | none | `SharedAccount[]` |
| 50 | GET | `/cost/summary` | none | `CostSummary` |
| 51 | GET | `/cost/agents/{id}` | none | `AgentCost` |

Endpoints 1 to 20 keep the wire shapes of the upstream console the portal is derived from.
Endpoints 21 to 23, 36 to 38 and 41 to 51 are new in the portal. Endpoints 24 to 35, 39 and 40 belong to the governed
actions feature, endpoints 52 and 53 to release approval and endpoints 54 to 60 to change
proposals; each group is listed in its own section. Endpoints 42 to 51 are reads like the
rest and are called with the feature flag on or off.

Which screen calls what:

| Screen | Endpoints |
|--------|-----------|
| Every screen (profile in the sidebar) | 1 |
| My agents | 43 |
| Golden paths | 42 |
| Onboard an agent | 42, and nothing else: the result is built in the browser |
| Fleet | 2, 10, 21, 36, 38, 48, 49 |
| Agents (list) | 2; 37 when Export is used |
| Agent detail: Overview | 3 |
| Agent detail: Tool subscriptions | 9, 44 |
| Agent detail: Deployment | 4, 5 |
| Agent detail: Traces | 6 |
| Agent detail: Cost | 51; 7 (not for an agent in an account with no reader role), and again when the dates are changed |
| Agent detail: Release evidence | 8; with release approval, 52 or 53 when a decision is taken, then 8 again |
| Agent detail: Security posture | 46 (not for an agent in an account with no reader role) |
| Agent detail: Data access | 47 (not for an agent in an account with no reader role) |
| Agent detail: "Download evidence" (every tab) | 41 when the button is used |
| Tool gateways (list) | 10 |
| Tool gateway detail: Overview, Tools | 11 |
| Tool gateway detail: Policies | 12, 13 (not for a gateway no reader read); 45 only while the mode is `log_only`, and again when the window is changed |
| Tool gateway detail: Connected agents | 14, 2 (not for a gateway no reader read) |
| Access graph | 15, 16 (a user or group node is selected), 12 (a policy edge is selected) |
| Observability | 17, 18, 2 |
| Cost | 50 |
| Release evidence | 2, 8; 52 or 53 as on the agent's tab |
| Governance catalog: Agents | 2 |
| Governance catalog: Tools | 23 |
| Governance catalog: Guardrail profiles | 19, 20 (a profile is expanded) |
| Governance catalog: Models | 22 |
| Proposals (list), with change proposals | 54, and again with `status` when a status is chosen |
| Propose a change | 21 (the Workstreams), 10 (the Tool Gateways of the Workstream), 23 (the tools to add), 45 once for each gateway of the Workstream that only logs (a promotion), then 56 |
| Proposal (page) | 55; then 57, 58 or 59 on the matching action, and 55 again. 60 is not called: the page writes the same file from the proposal |

## Shared value types

```ts
type LifecycleState = 'proposed' | 'pending_approval' | 'approved' | 'rejected' | 'deprecated' | 'discovered';
                                   // 'discovered': a runtime found in a cell with no registry record; shown as "Discovered, not registered"
type Platform = string;            // 'aws_bedrock' for Workstream cells; other values are shown as recorded
type DataClassification = 'Public' | 'Internal' | 'Confidential' | 'Restricted';
type Origin = 'Deployed' | 'Registered';
type AuthType = string;            // 'none' | 'aws_iam' | 'custom_jwt'; shown only when inbound_authorizer is absent
type IdentityStatus = 'none' | 'pending' | 'provisioned' | 'failed';
type McpServerKind = 'gateway' | 'standard' | 'runtime';
type CedarEnforcementMode = 'none' | 'log_only' | 'enforce';   // the modes that are worded; 'unknown' and anything else read "Enforcement mode unknown"
```

The front end tolerates values outside these unions: an unknown lifecycle state, platform,
runtime status, deployment outcome, guardrail status or catalog status is displayed as recorded,
and an unknown Cedar enforcement mode is displayed as "Enforcement mode unknown". It never
assumes "healthy", "ready" or "enforcing" for a value it does not recognise.

`auth_type` is displayed only when `inbound_authorizer` is absent: `none` "None recorded",
`aws_iam` "AWS IAM (SigV4)", `custom_jwt` "JSON Web Token (custom authorizer)", `api_key`
"API key"; any other value is shown as recorded. `inbound_authorizer` is displayed as `AWS_IAM`
"AWS IAM (SigV4)", `CUSTOM_JWT` "JSON Web Token (custom authorizer)", `NONE` "None:
unauthenticated calls are accepted"; any other value as recorded.

## 1. `GET /users/me` returns `CurrentUser`

The caller as the API sees them. The API decides the role; the front end only displays it.

```ts
interface CurrentUser {
  email: string;
  role: string;            // displayed, for example "viewer"
  role_level: number;      // 0 viewer, 1 operator, 2 admin
  can_deploy: boolean;     // not used in milestone 1
  oid: string | null;      // not used in milestone 1
  name: string | null;     // display label: name, then email. A value shaped like a UUID is treated as a token subject and not shown
  tenants: UserTenant[];
  groups?: string[] | null; // the caller's own groups as the API read them; listed in the profile menu. Absent or null: no line
  can_register?: boolean;  // governed actions only: may create, edit, submit and delete registrations
  can_approve?: boolean;   // governed actions only: may approve and reject, and sees the Approvals screen
  can_contain?: boolean;   // governed actions only: may contain an agent
  can_release?: boolean;   // governed actions only: may release one, unless they contained it
  can_read_fleet_cost?: boolean;           // is shown the cost of the fleet (endpoint 50); absent from an API without billed cost
  portal_role?: string | null;             // the portal's own role word, for example "approver"; read only to leave out a proposal link (see "Change proposals")
  can_approve_release?: boolean;           // release approval only: the role may answer a production approval, and the deployment takes the decision
  can_propose?: boolean;                   // change proposals only: may propose a change
  can_decide_proposals?: boolean;          // change proposals only: may approve or reject a proposal another person made
  registration_tenants?: string[] | null;  // tenants the caller acts for; ["*"] or null means the UI does not restrict by tenant
  read_scope?: ReadScope | null;           // what the caller is shown; absent from an API that does not scope reads
  caller_key?: string | null;              // the caller's own caller key (43 characters); null or absent: none is sent. Not displayed, not stored
}
interface ReadScope {
  mode: 'fleet' | 'tenants';   // another word is treated as not said
  tenants: string[];           // tenant ids held, sorted; [] for fleet, and for a caller whose groups hold no tenant
}
interface UserTenant {
  id: string;
  name: string;
  line_of_business: string;       // not displayed
  stages: Record<string, unknown>; // not read; may be {}
}
```

Used for: the profile in the sidebar; resolving `tenant_id` values to tenant names on every
screen (an id that is not in `tenants` is shown as the raw id); and `role_level >= 2` offers the
"Platform" scope on the Observability screen. The portal waits for this answer before it draws
any page; see "The profile comes first" under "Rules that apply to every endpoint" for what a failure shows.

`caller_key` is what the front end sends in `X-Portal-Caller` on every other request to a
same-origin API (see "Caller header" under "Rules that apply to every endpoint"). This request
itself carries no caller header. The API client keeps the key in memory and hands the pages
the profile without it, so the type `CurrentUser` in `src/api/client.ts` has no such field.
The key is the person's own, so the answer must not be cached by anything between the API and
the browser (nothing under `/api/` is, see the end of this document). `null`, or no field at
all, is an API reached without its gateway or an older API: no caller header is sent then.

The profile label is `name`, then `email`, then the identity provider's name or email claim.
The token subject is never displayed; if nothing else is known the label is "Signed in".

`groups` is what the profile menu lists as "Groups: ...", in the API's order, for reference:
the groups the API read for the caller on the token it verified, which the role and the
tenants follow from. The front end reads no claim of the token for it. That matters for a
person who signs in through the organization's identity source (workforce sign-in over
SAML): the `cognito:groups` claim of such a token holds the group the user pool keeps for
the identity provider (`<user pool id>_<provider name>`), which is no group of the person,
and the groups the identity provider sent are in `custom:groups`. The API leaves the first
out and lists the second, so the menu shows what the identity provider sent: ids, with AWS
IAM Identity Center. The front end shows the list as sent and filters nothing itself, so an
API that still listed the user pool's own group would have it shown. With Microsoft Entra
ID the list holds the app roles and the groups of the token. An API that sends no `groups`,
or `null`, or an empty list, gets no such line: the menu never falls back on the token. A
list longer than 60 characters (two ids are) is drawn in a part of the menu that is bounded
in height, breaks long values and scrolls when it has to (it takes the keyboard focus), so
that Sign out stays in reach for a person in many groups. A shorter list is a plain line,
as before.

`can_register`, `can_approve`, `can_contain`, `can_release` and `registration_tenants` only
decide which controls are offered. Only the boolean `true` grants an authority. The action endpoints enforce every rule
themselves, and a refusal is displayed.

`can_approve_release`, `can_propose` and `can_decide_proposals` follow the same rule: only
the boolean `true` counts, and each only decides what is offered. For a release the API's
own word about the one approval that waits (`release_approval` of endpoint 8) decides, and
`can_approve_release` stands in only when that answer carries no such word. `portal_role`
is not displayed: it narrows the two proposal words by the kind of change (see "Change
proposals"), and a profile without it, or with a role the front end does not know, is not
narrowed.

`can_read_fleet_cost` decides, together with `features.cost` of `/config.json`, whether the
menu lists the Cost page. The API works it out from every group of the caller, so a member
of a finops group whose role is another one is still listed the page. The boolean decides
whichever way it says; only when the profile carries no such field does `portal_role` stand
in (`finops` and `platform`, which a test holds equal to the API's `COST_OVERVIEW_ROLES`).
`role` is the console's three-level word (`admin`, `operator`, `viewer`) and names neither,
so it is never read for this. It hides or shows a link and nothing more: the page shows the
API's answer, a refusal included.

`registration_tenants` is also the caller's own tenants for the "My tenants" switch on the
agents list. The switch is shown only when the list is not empty and does not hold `"*"`: a
caller who holds every tenant, or for whom the API sends `null`, has nothing to narrow. It is
off by default, is remembered for the browser session, and keeps the agents whose `tenant_id`
is in the list. It works with the feature flag on or off. `tenants` is not used for this: it
is there for showing names, and lists every tenant of the fleet for a fleet reader and only
the tenants held for a caller whose reads are scoped.

`read_scope` says what the caller is shown.

- `mode: "tenants"` with tenants: a notice is shown once above every page, inside the shell:
  "You are shown the agents, Tool Gateways and registrations of: ws1, ws2. Totals count only
  these." A tenant whose `name` in `tenants` differs from its id is written "Name (id)".
- `mode: "tenants"` with an empty list: "No tenant is assigned to your groups, so nothing is
  listed. Ask the platform team to add your group to the tenant map."
- `mode: "tenants"` with a `tenants` value that is not a list: the caller is still told the
  view is scoped, without names.
- `mode: "fleet"`, a missing `read_scope` or an unknown word: no notice.

For a scoped caller the "My tenants" switch is not offered (the API has already narrowed the
list, and a value remembered from an earlier session is ignored), the agents list counts
"N of M agents of your tenants shown", and the subtitles and empty states of the Fleet,
Agents, Tool gateways, Observability, Access graph and Registrations screens say "your
tenants" where they say "every" or "the fleet" for a fleet reader. A fleet reader who holds
some tenants keeps the switch.

## 2. `GET /agents` returns `Agent[]`

Query: `lifecycle_state?: LifecycleState` (server-side filter; omitted for "all").

## 3. `GET /agents/{id}` returns `Agent`

```ts
interface Agent {
  id: string;
  name: string;                       // display name; for a registered agent, its agent id
  record_name?: string | null;        // registry record name; shown under "Record" when present
  purpose?: string;
  sponsor_oid?: string | null;        // not displayed
  sponsor_email?: string | null;      // not displayed
  business_unit?: string | null;      // not displayed
  region?: string | null;             // shown under the account
  data_classification?: DataClassification | null;
  platform?: Platform | null;
  framework?: string | null;
  mcp_server_ids: string[];           // not displayed directly; see endpoint 9
  declared_mcp_server_ids?: string[]; // tool gateways the agent descriptor declares
  origin: Origin;                     // 'Deployed' shows the Deployment tab
  identity_status: IdentityStatus;    // displayed as "Workload identity"
  lifecycle_state: LifecycleState;
  endpoint_url?: string | null;
  auth_type: AuthType;
  agent_arn?: string | null;          // runtime ARN of the most recently deployed environment
  agent_arns?: Record<string, string> | null; // environment -> runtime ARN; keys feed the environment selector
  runtime_handle?: string | null;     // shown when agent_arn is absent
  runtime_kind?: string | null;       // not displayed
  tenant_id?: string | null;          // null is shown as "None"; see "A tenant the tags do not name"
  registration?: string | null;       // 'registered' | 'discovered'; decides whether a contain names the runtime
  inventory_state?: string | null;    // 'registered_and_detected' | 'detected_only' | 'registered_only'
  detection_sources?: string[] | null; // 'cell_reader' "Cell reader", 'organization_registry' "Organization registry"; others as recorded
  flags?: AgentFlags | null;
  risk?: AgentRisk | null;
  obligations_closed?: boolean | null; // true: a retired registration with nothing deployed; see below
  governance?: AgentGovernance | null; // null for an agent that is only detected
  sponsor?: string | null;             // read before governance.sponsor
  review_by?: string | null;           // the effective review date (the latest attestation, else the document's); read before governance.review_by
  last_reviewed_at?: string | null;    // "Last reviewed", for a registered agent; null reads "Not reviewed yet"
  last_reviewed_by?: string | null;    // follows the time: "<time> by <label>"
  account_alias?: string | null;       // shown as "Account" when present
  reader_status?: string | null;       // 'ok' | 'unreachable' | 'none'; see below
  registry_status?: string | null;     // not displayed
  environment?: string | null;         // not displayed here
  inbound_authorizer?: string | null;  // 'AWS_IAM' | 'CUSTOM_JWT' | 'NONE'; shown instead of auth_type when present
  last_invoked_on?: string | null;
  omni_url?: string | null;            // https only; opened in a new tab
  golden_path_support?: string | null; // 'supported' | 'deprecated' | 'unsupported' | 'not_released' | 'not_in_catalog' | 'not_declared'; see below
  posture_sources?: Record<string, string> | null; // source -> state, as in endpoint 46; see below
  created_at: string;
  updated_at: string;
  created_by?: string | null;
}

interface AgentFlags {                 // true, false, or null when it could not be evaluated
  unmanaged?: boolean | null;
  ownerless?: boolean | null;
  review_overdue?: boolean | null;
  inactive?: boolean | null;
  contained?: boolean | null;
}
interface AgentRisk {
  level: string;                       // 'critical' | 'high' | 'medium' | 'low'
  reasons: { code: string; severity: string; detail: string }[];
}
interface AgentGovernance {            // the fields the read screens show
  owner_group?: string | null;         // the accountable owner
  contact?: string | null;
  sponsor?: string | null;             // the accountable person; optional
  review_by?: string | null;           // YYYY-MM-DD
  risk_class?: string | null;          // not displayed
  cost_centre?: string | null;         // not displayed
  golden_path?: { name?: string; version?: string } | null;   // what the registration declares; shown on the Overview
}
```

How the inventory fields are displayed:

- **`golden_path_support`** is the support class of the golden-path version the registration
  declares, from the catalog of endpoint 42. On the agent's Overview the field "Golden path"
  shows `governance.golden_path` as declared, with a chip: `supported` "Supported version",
  `deprecated` "Deprecated version", `unsupported` "Unsupported version", `not_released` "Not
  yet released" (the registration declares a version the catalog announces for a later day,
  and the agent is not counted as on a supported version), `not_in_catalog` "Not in the
  catalog", `not_declared` "No golden path declared". Another word reads "Support not known",
  never "Supported". The My agents table shows the same chip. With a chip the field links to
  the Golden paths page. When
  the field is absent or null (an API without the catalog, a catalog that could not be read,
  or `obligations_closed`), the declared value is shown without a chip and without the link,
  and nothing at all when nothing is declared. In the agents list and the agent's header only
  `deprecated` ("Deprecated golden path") and `unsupported` ("Unsupported golden path") add a
  chip, after the flag chips; it is not a flag, has no filter and changes no risk level.
  `not_released` adds none there: it is said on the agent's page and in the adoption figures.

- **`posture_sources`** is the state of each security service the risk level could draw on
  for this agent (the sources and states of endpoint 46). A source that is not `enabled`
  contributed nothing to the level, so under the risk reasons the Overview says "This level
  rests only on what could be read. Not read for this agent: AWS Security Hub CSPM (not
  enabled), ..." with a link to the Security posture tab. When every source is `not_granted`
  (a cell that did not grant the reads) the line is one sentence instead: "This level draws
  on no security service: the agent's cell has not granted the portal the posture reads."
  `not_applicable` leaves no gap; a
  word the front end does not know counts as a gap and reads "not known". Nothing is said
  when the field is absent, null or empty, when every source was read, for an agent with no
  `risk`, and for `obligations_closed`. The agents list does not show the field.
- **Risk reasons that come from the posture reads** (`THREAT_FINDING_*`, `CONTROL_FAILED_*`,
  `IMAGE_VULNERABILITY_*`, `RESOURCE_POLICY_PUBLIC`, `ROLE_EXTERNAL_ACCESS`) are listed like
  every other reason, with one addition: a link "See Security posture" to that tab. No other
  code gets the link.

- **`inventory_state`**: `registered_and_detected` "Registered"; `detected_only` "Not
  registered"; `registered_only` "Registered, not running". Absent is "State unknown"; any other
  value is shown as recorded. The lifecycle is shown for a registered agent only.
- **`lifecycle_state: "deprecated"`** is shown as "Retired" (badge, filter option, fleet tile).
  On the agent page of a retired registration whose risk reasons hold
  `REGISTRATION_DEPRECATED`, a callout shows that reason's `detail` and what is left to do: the
  runtime must be removed by its pipeline, and the portal removes nothing that is deployed.
- **`flags`**, as chips next to an agent:
  - `ownerless`, `review_overdue` and `inactive` are shown by name when `true`.
  - `unmanaged` is never a chip, because the state and the lifecycle already say it. It is a
    filter ("No approved registration").
  - `contained: true` is the "Contained" badge, wherever the agent appears: the agents list, the
    agent page, the fleet "Needs attention" list, fleet health rows, a tool gateway's connected
    agents, the Observability by-agent table, the release evidence picker, and the access graph
    (see 15).
  - A `null` flag is never treated as `false`. What is shown for it depends on why it is null.
    `reader_status: "none"` shows one chip, "No reader role in this account", and no other;
    `"unreachable"` shows one chip, "Reader role unreachable". Otherwise `contained` and
    `inactive` show "Containment unknown" and "Activity unknown" for an agent that is running,
    and `ownerless` and `review_overdue` show as unknown only for a registered agent: ownership
    and review do not apply to an agent with no registration, and activity and containment do
    not apply to one that is not running.
  - When `flags` itself is null nothing is shown.
- **`risk`**: the level is always shown in words ("High risk"). Absent `risk` is "Risk not
  assessed", never "low". On the agent page each reason is listed with its severity, its
  `detail` sentence and its `code`; a reason with an empty `detail` shows the code spelled out.
- **`obligations_closed: true`** (a retired registration with nothing deployed; only the
  boolean `true` counts). No risk rule applies and the flags `unmanaged`, `ownerless`,
  `review_overdue` and `inactive` are null because they do not apply. Such an agent is shown as
  retired, with no risk badge and no flag chip of any kind, and none of its null flags is
  worded as unknown or not readable. In the agents list its Risk cell reads "Not applicable".
  On its page the retired callout reads that nothing is deployed and nothing is left to do,
  the risk section reads "This registration is retired and nothing is deployed, so no risk
  rule applies.", a missing owner group is stated without a warning, and "Last invoked" reads
  "Not applicable". The filters "Containment not readable" and "Activity not readable" do not
  list it, and neither does any risk filter. `/fleet/summary` counts it under
  `by_risk_level.low`; the fleet page takes such agents out of the "Low risk" tile (it has the
  agents from endpoint 2), so that the tile and the list it links to agree. It is never in the
  fleet's "Needs attention" list.
- **Ownership card**: owner group, sponsor, contact, review date (`review_by`, the effective
  date) and, for a registered agent, when and by whom it was last reviewed. The owner group is the
  accountable owner. When the agent is flagged `ownerless` the field shows the `detail` of the
  risk reason `OWNERLESS` or `OWNER_GROUP_NOT_IN_ROSTER` under the value. The sponsor is
  optional: its absence reads "None recorded" and nothing more. An agent with no registration
  reads "None recorded (no registration)" for both. `business_unit` is not displayed.
- **`reader_status: "none"`** on an agent that names a runtime: the Tool subscriptions (for an
  agent with no registration), Deployment, Traces, Cost, Security posture and Data access
  tabs show "No reader role in this account" with one sentence, and endpoints 4 to 7, 9, 46
  and 47 are not called for that agent. On the Cost tab that card stands under "Usage
  (telemetry)", and the "Billed cost" card above it still asks endpoint 51: the API says
  what there is, or why there is none. The
  Containment tab reads "Not readable" and endpoint 33 is not called. Release evidence still
  calls endpoint 8 and shows its `warnings` as plain sentences when there is no run.
- **Account**: shown as `account_alias`, else as the account id masked to its last four digits
  (from `account_id`, else from the ARN). No page shows an account id in full: `created_by`,
  caller ids in traces and usage, changed values in a registration diff and Cedar policy text
  are masked the same way. `created_by` is shown as the agent's `account_alias` when it equals
  the agent's `account_id`.
- **Names**: an agent name wraps only at hyphens, underscores and spaces. Where a name stands
  alone (fleet "Needs attention", observed agents, a gateway's connected agents, the release
  evidence picker, the containment confirmation, the agent page header) the tenant and the
  account follow it, because two agents can carry one name.
- **Empty values** are written in words ("None", "Not set", "Not recorded"), never as a dash.
- **Empty answers with notes**: when traces or metrics come back empty together with
  `warnings`, the notes are shown and the page says "No traces to show", not "No traces
  recorded yet". The same holds for the Cost tab and the Observability page.
- **Filters** on the agents list run in the browser on these fields, and are kept in the
  address as `?flag=`, `?risk=`, `?state=`, `?lifecycle=` and `?account=` so the fleet tiles
  can link to a filtered list. `flag=contained:unknown` and `flag=inactive:unknown` list agents
  for which that could not be read; `risk=none` those with no `risk`; `lifecycle=awaiting`
  every registered agent that is not approved; `account=` an alias or a masked id. The
  `lifecycle_state` query parameter of endpoint 2 is no longer sent. `/agents` must therefore
  return these fields for every agent in one response.
- **Columns** of the agents list: Agent, State, Risk, Flags, Tenant, Account (with the Region
  under it), Lifecycle. Below 1280 px the tenant is written under the account and the lifecycle
  under the state.
- **A tenant the tags do not name.** For an agent with no registration, `tenant_id` is what
  the tags of its Runtime name, and for a Tool Gateway (endpoints 10 and 11) what its own
  tags name. It is null where they name no tenant: no `tenant-id` tag, and also that key in
  more than one spelling (`tenant-id` beside `Tenant-Id`), whatever the values are. The front
  end shows both as "None", on the lists and on the two pages, as it does for a resource
  with no tag. Below 1280 px the agents list writes no line for the tenant of an agent that
  has none. A registered agent carries the tenant its registration names, whatever the
  tags of its Runtime hold. **The API sends no reason on the agent or on the gateway**, so
  the Overview of neither page says why the tenant is "None". It says the reason in two
  sentences, and the front end shows each as sent, whole, with no wording of its own for
  it: the refusal of a contain or a release (`CON-05-N`, under "Who is offered what" of the
  containment section) and the `detail` of an agent's cost that is not shown
  (`not_attributable`, endpoint 51). An API that sends the sentences without that cause is
  shown the same way.

ARNs are displayed with the account id masked to its last four digits; the copy button copies
the full value. If the full account id should not reach the browser, mask it in the API.

## 4. `GET /agents/{id}/runtime` returns `RuntimeStatus`

Query: `stage?: string`. Sent only when the user picks an environment (a key of
`Agent.agent_arns`); omitted means "the most recently deployed environment". If the API ignores
`stage`, the front end notices that the returned `stage` differs from the requested one and says
so instead of presenting the reading as the requested environment.

```ts
interface RuntimeStatus {
  agent_id: string;
  stage: string;                 // the environment this reading describes
  status: string;                // see below
  runtime_arn?: string | null;
  image_tag?: string | null;
  checked_at: string;
  detail?: string | null;        // short, safe hint; shown as text
}
```

`status` is matched case-insensitively: `ready` or `active` "Ready"; `creating`, `updating`,
`deleting`; `failed`, `create_failed`, `update_failed`; `not_deployed`. Anything else, including
an empty value, is displayed as "Unknown".

## 5. `GET /agents/{id}/deployments` returns `Deployment[]`

Query: `stage?: string` (as for endpoint 4), `limit?: number` (the front end sends `25`).
Newest first. The front end also filters the returned rows by `stage` when an environment is
selected, so an API that ignores `stage` still yields a correct list (within `limit`).

```ts
interface Deployment {
  id: string;
  repo_id: string;                // not displayed
  agent_id?: string | null;       // not displayed
  mcp_server_id?: string | null;  // not displayed
  stage: string;                  // environment
  seq_key: string;                // not displayed
  image_tag: string;
  source_sha?: string | null;     // first 7 characters displayed
  build_id?: string | null;       // not displayed
  outcome: 'started' | 'succeeded' | 'failed';
  actor?: string | null;          // displayed as "@actor" when actor_kind is 'github', else as recorded; absent shows a dash
  actor_kind?: string | null;
  started_at: string;
  completed_at?: string | null;   // not displayed
  error?: string | null;          // short, safe hint; shown as a tooltip on the outcome
}
```

## 6. `GET /agents/{id}/traces` returns `TracePage`

Query: `page: number` (1-based), `limit: number` (the front end sends `20`). `total` is the
number of traces across all pages and drives the pager.

```ts
interface TracePage {
  data: TraceRow[];
  total: number;
  warnings?: string[];           // short, safe notes about gaps in the data; shown above the table
}
interface TraceRow {
  id: string;
  timestamp: string | null;
  name: string | null;           // null is shown as a dash
  user_id: string | null;
  latency_ms: number | null;
  cost_usd: number;              // 0 means "not priced" and is shown as a dash, not as $0.00
  status?: string | null;        // shown as recorded, for example 'ok', 'client_error', 'error'
  total_tokens?: number | null;
}
```

## 7. `GET /agents/{id}/metrics` returns `AgentMetrics`

Query: `date_from: string`, `date_to: string` (`YYYY-MM-DD`, inclusive; default range is the
last 30 days).

```ts
interface MetricTotals { traces: number; cost_usd: number; tokens: number }
interface AgentMetrics {
  cost_available?: boolean;      // false: the source cannot price usage. Absent means true.
  warnings?: string[];           // short, safe notes about gaps in the data; shown above the charts
  totals: MetricTotals;
  daily: { date: string; traces: number; cost_usd: number; tokens: number }[];   // date is YYYY-MM-DD; rows outside the range are dropped
  by_model: { model: string; cost_usd: number; tokens: number }[];
  by_user: { user_id: string; cost_usd: number; traces: number }[];              // may be []
}
```

The "Usage (telemetry)" part of the Cost tab renders from this endpoint: the date range, the
three totals, the daily chart, the breakdown by model and the usage by user. All-zero
`totals` with empty lists renders the "No usage in this window" state. What was billed is a
separate card above it, from endpoint 51, labelled "Billed (AWS Cost Explorer)".

When `cost_available` is `false`, every cost figure is displayed as "Not available" (never as
`$0.00`), a notice says so, and the model breakdown is drawn by tokens instead of cost. The same
applies to endpoint 18. This API always sends `false`: its telemetry counts usage and cannot
price it, which is why the billed figures come from another read.

## 8. `GET /agents/{id}/evals/runs` returns `EvalRuns`

```ts
interface EvalRuns {
  runs: EvalRun[];                     // newest first; the first 10 are displayed
  overrides: PromoteOverride[];        // the first 10 are displayed
  current_digest: string | null;       // image digest of the current build ("sha256:<64 hex>")
  current_build_tag?: string | null;   // used when current_digest is null
  current_run: EvalRun | null;         // the latest run for the current build
  warnings?: string[];                 // short, safe notes; shown above the gate card
  // Release approval. All five are absent on an API without it; see "Release approval" below.
  pending_approval?: PendingApproval | null;     // the production approval that waits; null unless release_approval.state is 'waiting'
  release_evidence?: ReleaseEvidence | null;     // the evidence beside the decision; null unless one waits
  release_approval?: ReleaseApproval | null;     // whether one waits, and what the caller may do about it
  release_decisions?: ReleaseDecisionEvent[] | null;   // the newest decisions taken through the portal, newest first
  release_decisions_truncated?: boolean;         // true: a line under the history says that older entries are not listed
}
interface EvalRun {
  run_id: string;
  repo_id: string;                     // not displayed
  agent_id: string;                    // not displayed
  project_id: string;                  // not displayed
  stage: string;                       // environment
  git_sha?: string | null;
  item_count?: number | null;
  digest?: string | null;
  build_tag?: string | null;
  trigger: 'manual' | 'auto';
  started_by: string;                  // not displayed
  started_at: string;
  finished_at?: string | null;         // not displayed
  status: 'running' | 'passed' | 'failed' | 'error' | 'not_observed' | 'unknown';
  // CodePipeline-backed rows separate the pipeline and evaluation action status. A complete action
  // history with no gate is not_observed; incomplete history or an unrecognized status is unknown.
  // The optional region is that of the CodePipeline read. The web app can open the AWS execution
  // timeline when it has a valid commercial region, pipeline name and matching execution ID.
  pipeline?: { execution_id: string; pipeline_name?: string; pipeline_region?: string | null;
               status: string; evaluation_gate_status?: string | null; trigger_type?: string | null } | null;
  config: EvalConfig;
  summary?: EvalRunSummary | null;
  gate?: { passed: boolean; reasons: string[] } | null;
  baseline?: { run_id: string; build: string; checks_passed: number; checks_total: number; judge_mean: number | null } | null; // not displayed
  regressions?: string[];
}
interface EvalConfig {
  version: 1;
  dataset: string;
  checks: { tools: 'exact' | 'in_order' | 'any_order' | 'off'; args: 'exact' | 'subset' | 'off'; no_error: boolean };
  judges: string[];
  gate: { checks: 'all_pass'; judge_min_mean: number };   // judge_min_mean is the threshold shown next to judge means
}
interface EvalRunSummary {
  items: number;
  checks_passed: number;
  checks_failed: number;
  judge_means: Record<string, number | null>;   // judge id -> mean, null when not scored
}
interface PromoteOverride {
  repo_id: string;
  digest: string | null;
  build_tag?: string | null;
  by: string;                 // displayed when by_name is absent
  by_name?: string | null;
  reason: string;
  at: string;
}
```

How the gate card is derived for the current build (`current_digest || current_build_tag`):

- no current build: "No build to evaluate yet";
- `current_run` is null: "Not evaluated yet";
- `current_run.status` is `running`: "Evaluating" (or "The last run stopped responding" when it
  started more than two hours ago);
- otherwise "Release gate passed" **only if `current_run.gate.passed === true`**; any other
  finished run is "Release gate failed", with `gate.reasons` and `regressions` listed.

Only `config.gate.judge_min_mean` is read from `config`; a run without `config` is tolerated.

## 9. `GET /agents/{id}/mcp-grants` returns `AgentMcpGrant[]`

The tool gateways the agent is subscribed to.

```ts
interface AgentMcpGrant {
  mcp_id: string;       // McpServer.id; compared with Agent.declared_mcp_server_ids
  mcp_name: string;
  role: string;         // displayed as recorded
  assignment_id: string; // not displayed
}
```

Each row is displayed as "Subscribed". An id in `declared_mcp_server_ids` with no row here is
displayed as "Declared, not subscribed"; a row whose `mcp_id` is not declared (when the agent
declares at least one gateway) as "Subscribed, not declared".

## 10. `GET /mcp-servers` returns `McpServer[]`

No query parameter is sent. Displayed as "Tool gateways". The list is searched (by name or by
the account as shown) and filtered (every gateway, those a reader read, those no reader read)
in the browser, so the response must hold every gateway.

Columns: Tool gateway, Tenant, Account (alias, else the id masked to its last four digits,
with the Region under it), Tools, Policy, State. `kind` and `owner_email` are no longer shown:
the API sends one kind and no owner.

A **reference** (`reference: true`, see endpoint 11) is listed with a "Not in your tenants"
chip under its name in place of the endpoint, "Not shown" as its tenant, "N subscribed" as
its tools and its policy mode. One sentence above the list says how many references there
are. A reference counts as read by a reader in the filter.

## 11. `GET /mcp-servers/{id}` returns `McpServer`

```ts
interface McpTool {
  name: string;
  description?: string;
  input_schema: Record<string, unknown>;   // displayed as formatted JSON
  // Also sent, and not read by this build:
  tool_id?: string | null;                 // the catalog tool id; a reference's tools are matched on it
  target_name?: string | null;             // the gateway target that serves the tool; null on a reference
  target_type?: string | null;             // null on a reference
  target_status?: string | null;           // null on a reference
  registered?: boolean;
  owner?: string | null;
  cost_centre?: string | null;
  status?: string | null;
  version?: string | null;
}
interface McpServer {
  id: string;
  name: string;
  description?: string;
  kind: McpServerKind;                     // 'gateway' shows the Policies tab
  owner_oid?: string | null;               // not displayed
  owner_email?: string | null;             // not displayed
  business_unit?: string | null;           // not displayed
  region?: string | null;
  data_classification?: DataClassification | null;
  endpoint_url?: string | null;            // displayed; falls back to gateway_url
  version: string;
  available_tools: McpTool[];
  gateway_arn?: string | null;
  project_id?: string | null;              // not displayed
  repo_id?: string | null;                 // not displayed
  cedar_policy_engine_id?: string | null;
  cedar_policy_engine_arn?: string | null; // not displayed
  cedar_enforcement_mode?: string;         // 'none' | 'log_only' | 'enforce' | 'unknown'; list column and Overview; see endpoint 13
  gateway_id?: string | null;              // not displayed
  gateway_url?: string | null;
  runtime_arn?: string | null;
  identity_status: IdentityStatus;
  lifecycle_state: LifecycleState;
  tenant_id?: string | null;               // null is shown as "None"; see "A tenant the tags do not name" under endpoint 3
  shared?: boolean;                        // true is displayed as "Shared with all tenants"
  created_at: string;                      // the epoch is shown as "Not recorded", never as a date
  updated_at: string;
  created_by?: string | null;
  account_id?: string | null;              // shown masked, when account_alias is absent
  account_alias?: string | null;           // shown as "Account"
  environment?: string | null;             // not displayed; null on a reference
  agent_id?: string | null;                // with tenant_id, the Workstream the gateway's tags name: read by the proposal form, not displayed; null when they name none, and on a reference
  authorizer_type?: string | null;         // "Inbound authorizer": 'AWS_IAM' | 'CUSTOM_JWT' | 'NONE'; others as recorded
  protocol?: string | null;                // "Protocol", as recorded
  detection_sources?: string[] | null;     // "Detected by": 'cell_reader', 'organization_registry'
  reader_status?: string | null;           // 'ok' | 'none' | 'unreachable' | 'not_listed'; absent is read as 'ok'
  detail?: string | null;                  // for a gateway no reader read: the reason; for a reference: what is shown of it. Shown as sent
  reference?: boolean;                     // always sent; true: a gateway of a tenant the caller does not hold; see below
}
```

**A gateway no reader read** (`reader_status` other than `ok`; a value this build does not
know counts as not read). The organization registry detected it and nothing of its tools, its
tenant, its policy engine or its policies is known. None of that is shown as "none":

- **List.** A chip under the name ("No reader role in this account", "Reader role unreachable",
  "Not listed by the reader"), "Not readable" for Tenant, Tools and Policy, the account and
  Region, and the state "Not managed here" (`reader_status: "none"`) or "Detected only" (the
  other reasons). A sentence above the list counts these gateways.
- **Gateway page.** The header shows the account and Region, the same state and the chip, and
  no version. The Overview shows `detail` as sent (the page's own sentence when it is absent)
  and "What was detected": the ARN (account masked), account, Region, what detected it, the
  inbound authorizer, the protocol and the detection time. A value the detection does not
  carry reads "Not recorded". No description, endpoint, tenant, policy engine or data
  classification is shown.
- **Tools, Policies and Connected agents** each show the same title and sentence instead of an
  empty list, and **endpoints 12, 13 and 14 are not called** for such a gateway. Connected
  agents adds that an agent whose registration names the gateway lists it under its own Tool
  subscriptions (endpoint 9).

For a gateway a reader read the Overview also shows the account, what detected it, the inbound
authorizer and the protocol when they are sent.

**A reference** (`reference: true`; only the boolean `true` counts). A gateway of a tenant the
caller does not hold, sent because an agent the caller is shown subscribes to it. The API
sends its name, Region, gateway id and ARN, policy mode, lifecycle state, authorizer, protocol,
detection sources, `reader_status` as read, the two dates and `detail` (the reference
sentence), and in `available_tools` only the tools those agents subscribe to, matched on the
catalog tool id. Each of those tools carries its name, description, input schema and catalog
fields, and null `target_name`, `target_type` and `target_status`: the targets of a reference
are not sent. These fields of the gateway are null: `description`, `endpoint_url`,
`gateway_url`, `tenant_id`, `environment`, `agent_id`, `account_id`, `account_alias`,
`cedar_policy_engine_id` and `cedar_policy_engine_arn`. None of that is shown as "none":

- **Gateway page.** The header shows the chip "Not in your tenants" and no version and no
  "Shared with all tenants". Only the Overview and Tools tabs exist; a `tab=policies` or
  `tab=connected-agents` in the address opens the Overview. The Overview shows `detail` as
  sent (the page's own sentence when it is absent: "This Tool Gateway is not in a tenant you
  hold. Its policy mode and the tools your agents subscribe to are shown; its targets,
  policies and callers are not.") and "What is shown": the ARN (account masked), Cedar
  enforcement, Region, inbound authorizer, protocol, what detected it and the gateway id.
- **Tools** says that only the tools the caller's agents subscribe to are listed, and counts
  them as "N subscribed tools".
- **Endpoints 12, 13 and 14 are not called** for a reference, on the gateway page or from the
  access graph. What the API answers if they are called: endpoint 12 is
  `{ enforcement_mode, engine_id: null, policies: [], editable: false, warnings: [<the reference sentence>] }`
  (`editable` is not read by this build; the policy engine of a reference is not named and its policies are never read for the
  caller); endpoint 13 is the mode with `detail` set to the same sentence; endpoint 14 lists
  only the caller's own agents.

## 12. `GET /mcp-servers/{id}/policies` returns `CedarPolicySet`

```ts
interface CedarPolicySet {
  enforcement_mode: string;        // 'none' | 'log_only' | 'enforce' | 'unknown'
  engine_id?: string | null;       // not displayed; null for a reference (endpoint 11)
  policies: CedarPolicyRow[];
  warnings?: string[];             // short, safe notes; shown above the policy list
}
interface CedarPolicyRow {
  policy_id: string;
  user_oid?: string | null;        // displayed when user_label is absent
  user_label?: string | null;      // principal; absent is displayed as "Any authorised caller"
  tool?: string | null;            // absent is displayed as "All tools"
  effect: string;                  // 'allow' | 'deny' | 'unknown'; see below
  conditions?: { param: string; op: string; value: string; type: string }[];   // only the count is displayed
  managed?: boolean;               // not displayed
  cedar_text: string;              // displayed verbatim on request; empty when the API did not find the statement
  kind?: 'contain' | null;         // not displayed
  agent_app_id?: string | null;    // not displayed
  policy_mode?: string | null;     // the policy's own mode: 'ACTIVE' | 'LOG_ONLY'; see below
}
```

In the default profile a tool gateway authorises the calling workload with AWS IAM and there are
no per-end-user grants, so `user_oid` and `user_label` are expected to be empty.

`effect` is shown in three words, on the Policies tab and in the access graph's drawer:
`deny` (or `forbid`) reads "Forbid"; `allow` (or `permit`) reads "Permit" when the row carries
its source; anything else, `unknown` included, reads "Effect not known" and is never shown as
a permit. A row that says `allow` with an empty `cedar_text` reads "Effect not known" too: an
API that judges the effect from the statement says `allow` for a policy whose statement it
did not find, and such a policy can be a forbid. For a row without source, "Show Cedar" says
that the source was not sent instead of showing an empty box.

`policy_mode` is the enforcement mode of one policy, which is separate from the mode of the
gateway's engine. `LOG_ONLY` adds the chip "Logs only" next to the effect: the policy is
evaluated and its decision is logged, but it is not enforced, whatever the mode of the
gateway. `ACTIVE`, null or absent adds nothing. Another word reads "Policy mode not known".

## 13. `GET /mcp-servers/{id}/policy-enforcement` returns `CedarEnforcement`

```ts
interface CedarEnforcement {
  enforcement_mode: string;        // 'none' | 'log_only' | 'enforce' | 'unknown'
  detail?: string | null;          // why the mode is unknown; shown in the banner
}
```

Drives the enforcement banner on the Policies tab. The front end uses, in order: this response,
`CedarPolicySet.enforcement_mode`, then `McpServer.cedar_enforcement_mode`. The three should
agree. (The upstream console only wrote to this path; the read is new.)

A mode other than `none`, `log_only` or `enforce` is shown as "Enforcement mode unknown", with
`detail` when it is sent, and an empty policy list then reads "The policies of this gateway
could not be read.", not "No Cedar policy is attached". For a gateway no reader read the tab
does not call endpoints 12 and 13 at all (see 11).

## 14. `GET /mcp-servers/{id}/grants` returns `Grant[]`

The agents subscribed to the gateway ("Connected agents").

```ts
interface Grant {
  assignment_id: string;
  principal_id: string;          // linked to an agent when it equals Agent.id
  principal_display: string;     // displayed; falls back to principal_id
  principal_type: 'User' | 'Group' | 'ServicePrincipal';   // not displayed
  role: 'Invoker' | 'Admin';     // displayed as recorded
}
```

## 15. `GET /governance-graph` returns `GovernanceGraph`

```ts
interface GovernanceGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  read_scope?: ReadScope | null;   // see endpoint 1; when scoped, the page adds one sentence under its title
}
interface GraphNode {
  type: 'user' | 'group' | 'agent' | 'mcp';
  id: string;                    // unique within the graph; referenced by edges
  label: string;
  ref_id: string;                // agent: Agent.id; mcp: McpServer.id; user or group: the id for endpoint 16
  metadata: Record<string, unknown>;
}
interface GraphEdge {
  id: string;
  source: string;                // GraphNode.id
  target: string;                // GraphNode.id
  type: 'access' | 'can_call';   // access: principal -> agent; can_call: agent -> tool gateway
  role: string;
  has_policy?: boolean;          // true draws the edge as policy-governed; selecting it calls endpoint 12 for the target gateway
}
```

`metadata` keys read (all optional): for `agent` nodes `origin`, `lifecycle_state`,
`identity_status`, `platform`; for `mcp` nodes `kind`, `enforcement_mode` (the older
`cedar_enforcement_mode` is still read), `tool_count`, `reader_status`, `identity_status`. In
the default profile no `user` or `group` node has an edge to an `mcp` node. An empty graph
(`nodes: []`) renders an empty state.

An `mcp` node with `metadata.reference: true` is a reference (endpoint 11); only the boolean
`true` counts. The API sets `metadata.reference` and `metadata.detail` (the reference
sentence, the same as `McpServer.detail`) on the node of a reference and on no other node,
and sends `metadata.tenant_id` and `metadata.environment` as null on it; the edge to it keeps
`has_policy`. The node is drawn with
the marker "Other tenant"; its detail panel shows its Cedar enforcement, "Tools your agents
subscribe to" and the reference sentence (`metadata.detail` when it is a string, else the
page's own). Selecting an edge to it shows that sentence under "Cedar policy" and does not
call endpoint 12. Without that key the node is drawn as a gateway the caller holds; the edge
panel then calls endpoint 12 and, when the set is empty and carries `warnings`, shows those
sentences in place of "No policy is attached".

An `mcp` node whose `reader_status` is not `ok` is a gateway no reader read. It is drawn with a
dashed outline and the marker "Not read", and its detail panel reads "Reader: No reader role
in this account" (or the other reason), "Cedar enforcement: Not readable", "Tools: Not
readable", and says that no connection to it is drawn because who can call it is not known.

The graph does not say whether an agent is contained, nor which account it is in. The page
therefore also reads endpoint 2 and joins it to the `agent` nodes by `ref_id` = `Agent.id`: an
agent whose `flags.contained` is `true` is marked "Contained" in the drawing, the table view
and the detail panel, and each agent node carries its tenant and account, because two agents
can carry one name. `metadata.contained: true` on a node is honoured too. If endpoint 2 fails
the graph is still drawn, without those two additions.

## 16. `GET /principals/{id}` returns `PrincipalDetail`

Query: `kind: 'user' | 'group'`. `{id}` is the `ref_id` of a `user` or `group` graph node. A 404
(for example for `kind=user` in a deployment that has no user directory) is shown as "Could not
load directory detail".

```ts
interface PrincipalDetail {
  id: string;
  display_name: string;
  kind: 'user' | 'group';
  user_principal_name?: string | null;
  mail?: string | null;
  job_title?: string | null;
  group_names?: string[];
}
```

Note: the upstream console called this at `/governance-graph/principals/{id}`. The portal calls
`/principals/{id}`.

## 17. `GET /observability/settings` returns `ObservabilitySettings`

```ts
interface ObservabilitySettings {
  configured: boolean;   // false renders "Observability not configured" and endpoint 18 is not called
}
```

A failed request is treated as `configured: false`. Any other field in the response is not
read and may be omitted or null.

## 18. `GET /observability/metrics` returns `ScopeMetrics`

Query: `scope: 'platform' | 'tenant'`, `date_from: string`, `date_to: string` (`YYYY-MM-DD`,
inclusive). `scope` is always sent. `tenant` means the caller's own tenants. The front end sends `platform` only when
`CurrentUser.role_level >= 2`; the API must enforce that itself and answer 403 otherwise.

```ts
interface ScopeMetrics extends AgentMetrics {   // see endpoint 7
  read_scope?: ReadScope | null;   // see endpoint 1; typed, not displayed: the screen's wording follows the profile
  by_agent: {
    agent_id: string;
    agent_name: string;
    tenant_id: string | null;
    totals: MetricTotals;
  }[];
}
```

`by_user` is not displayed on this screen.

## 19. `GET /guardrails` returns `GuardrailTemplate[]`

Displayed as "Guardrail profiles". Rows with `status: 'deleted'` are hidden. The list may return
summaries with empty configuration arrays: the list shows only `name`, `description` and `status`,
and the configuration is read from endpoint 20.

## 20. `GET /guardrails/{id}` returns `GuardrailTemplate`

`{id}` is `GuardrailTemplate.template_id`. Called when a profile is expanded.

```ts
type GuardrailFilterStrength = 'NONE' | 'LOW' | 'MEDIUM' | 'HIGH';
type GuardrailFilterType = 'HATE' | 'INSULTS' | 'SEXUAL' | 'VIOLENCE' | 'MISCONDUCT' | 'PROMPT_ATTACK';
type GuardrailPiiAction = 'BLOCK' | 'ANONYMIZE';
type GuardrailStatus = 'draft' | 'creating' | 'active' | 'updating' | 'failed' | 'deleting' | 'deleted';

interface GuardrailTemplate {
  template_id: string;
  name: string;
  description?: string;
  status: GuardrailStatus;
  guardrail_id?: string;             // not displayed
  guardrail_arn?: string;
  guardrail_version?: string;
  content_filters: { type: GuardrailFilterType; input_strength: GuardrailFilterStrength; output_strength: GuardrailFilterStrength }[];
  denied_topics: { name: string; definition: string; examples: string[] }[];          // names displayed
  pii_entities: { type: string; action: GuardrailPiiAction }[];
  sensitive_regexes: { name: string; pattern: string; description?: string; action: GuardrailPiiAction }[];   // names displayed; patterns are not
  word_filter?: { enable_profanity: boolean; blocked_words: string[] };               // the count of blocked words is displayed, not the words
  contextual_grounding?: { enabled: boolean; grounding_threshold: number; relevance_threshold: number };
  status_history: { status: string; timestamp: string; message?: string }[];          // not displayed
  created_by?: string;               // not displayed
  created_at: string;                // not displayed
  updated_at: string;
}
```

The list arrays (`content_filters`, `denied_topics`, `pii_entities`, `sensitive_regexes`) may be
empty but should be present.

## 21. `GET /fleet/health` returns `FleetHealth` (new)

Health of every Workstream cell: one agent in one environment.

```ts
type CellHealthState = 'healthy' | 'needs_attention' | 'critical' | 'no_data';

interface FleetHealth {
  checked_at: string;
  cells: FleetCell[];
  totals: FleetTotals;
  read_scope?: ReadScope | null;   // see endpoint 1; when scoped, the section is headed "Health of your tenants’ cells"
}
interface FleetCell {
  tenant_id: string;
  agent_id: string;        // the agent's id in the cell configuration; shown as the label when agent_ref is absent
  agent_ref?: string | null; // Agent.id; when present the row links to that agent and shows its name
  environment: string;     // for example "nonprod" or "prod"
  account_alias: string;   // a display alias, never an account id
  region: string;
  state: CellHealthState;
  alarms_in_alarm: number; // displayed only when reachable is true
  reachable: boolean;      // false: the cell's telemetry could not be read; state should be 'no_data'
  detail?: string | null;  // optional short, safe explanation; shown as a tooltip on the state
  omni_url?: string | null;  // https only; "Open in Omni" on the row
}
type FleetTotals = Record<CellHealthState, number>;   // { healthy, needs_attention, critical, no_data }
```

`totals` must contain all four state counts as numbers; further counters are ignored. If any of
the four is missing, the front end counts `cells` itself. `(tenant_id, agent_id, environment)`
must be unique per cell. A `state` the front end does not recognise is displayed as "No data".

## 22. `GET /catalog/models` returns `CatalogModel[]` (new)

```ts
interface CatalogModel {
  model_id: string;      // unique; displayed in a monospace font
  provider: string;
  regions: string[];     // AWS Region codes
  status: string;        // displayed as recorded; 'approved', 'active', 'restricted', 'pending', 'deprecated', 'blocked' get a colour
}
```

## 23. `GET /catalog/tools` returns `CatalogTool[]` (new)

Tool records from the registry.

```ts
interface CatalogTool {
  tool_id: string;                 // unique
  name: string;
  description?: string | null;
  owner?: string | null;
  cost_centre?: string | null;
  status: string;                  // displayed as recorded; same colours as CatalogModel.status
  version?: string | null;
  target_arn?: string | null;      // displayed with the account id masked; the copy button copies the full value
}
```

## 36. `GET /fleet/summary` returns `FleetSummary` (new)

```ts
interface FleetSummary {
  generated_at?: string | null;                    // not displayed
  agents_total: number;
  by_inventory_state?: Record<string, number> | null;   // keys as Agent.inventory_state
  by_lifecycle?: Record<string, number> | null;         // 'approved', 'rejected' and 'deprecated' feed the first row of tiles
  by_risk_level?: Record<string, number> | null;        // 'critical' | 'high' | 'medium' | 'low'
  flags?: Record<string, number> | null;                // per flag: agents that have it set
  flags_unknown?: Record<string, number> | null;        // per flag: agents for which it is unknown
  gateways_total?: number | null;                       // "N tool gateways serve these agents"
  gateways_by_policy_mode?: Record<string, number> | null;   // 'enforce' | 'log_only' | 'none' | 'unknown'; added to that sentence
  organization_registry?: string | null;                // 'ok', 'disabled', or an error code
  unreachable_cells?: number | null;
  inactive_days?: number | null;
  omni_url?: string | null;                             // not displayed
  omni_domains?: { account_alias: string; region?: string | null; url?: string | null }[] | null;   // not displayed
  needs_attention?: unknown[] | null;                   // not read; see below
  review_attestations?: string | null;                  // 'ok', 'disabled', or an error code; see below
  warnings?: string[] | null;
  read_scope?: ReadScope | null;                        // see endpoint 1; when scoped, the tiles are headed "Your tenants" in place of "Inventory"
}
```

Tiles, each linking to the agents list filtered to what it counts.

The first row is a partition that adds up to the total: Agents (`agents_total`), Approved
(`by_lifecycle.approved`, zero when the key is absent), Awaiting approval (the total minus
Approved, Not registered and Retired: every registration that is neither approved nor retired,
with the number of rejected ones named in the hint when there are any), Not registered
(`by_inventory_state.detected_only`) and, only when it is not zero, Retired
(`by_lifecycle.deprecated`).

The second row is what needs attention: Contained, Ownerless, Review overdue, Inactive (from
`flags`), and Registered, not running (`by_inventory_state.registered_only`) only when it is
not zero. Then one tile per risk level. A count that is missing is shown as "Unknown", never as
zero. When `flags_unknown.contained` or `flags_unknown.inactive` is above zero that tile also
shows "N not readable", linking to those agents. `flags_unknown.ownerless` and
`flags_unknown.review_overdue` are not shown: they count agents with no registration, for which
ownership and review do not apply. Every entry of `warnings` is shown as a note above the
tiles, as sent. Only when `warnings` is empty are `unreachable_cells` above zero and an
`organization_registry` other than `ok` or `disabled` put into words by the page, so nothing is
said twice. Whenever either holds, one sentence adds that the counts may be incomplete.

The tile hints follow the API's definitions: Ownerless "No owner group, or one that is not in
the owner roster."; Inactive "No invocation in N days." from `inactive_days`.

Under the tiles one sentence counts the tool gateways from `gateways_total` and
`gateways_by_policy_mode`, for example "3 tool gateways serve these agents: 1 enforcing policy,
2 only logging policy decisions." The fleet page no longer calls endpoint 10 for this. When
`unknown` is above zero (gateways no reader read) the sentence reads "12 tool gateways are
known: 1 enforcing policy, 2 only logging policy decisions, 9 whose policy cannot be read.":
such a gateway is never counted as having no policy engine, and is not said to serve these
agents.

The "Needs attention" list is computed in the browser from endpoint 2, not from
`needs_attention`: every agent at critical or high risk, and every agent that is contained,
ownerless or overdue for review, most severe first, with its tenant and account and its risk
reasons. A registration that only waits for approval is not listed for that alone.

The fleet health table names its first column "Cell": a cell need not hold an agent.

The Retired tile links to the agents list filtered to `lifecycle=deprecated`.
`review_attestations` other than `ok` or `disabled` is put into words only when `warnings` is
empty: the counts stand, and every review date shown is then the registration's own.

## 37. `GET /agents/export` returns a file (new)

Query: `format: 'csv' | 'json'`. The response is fetched with the bearer token (a token cannot
be put in a link) and saved by the browser. The file name is read from
`Content-Disposition`; cross-origin, that needs
`Access-Control-Expose-Headers: Content-Disposition`. Only the base name is used, and
characters outside letters, digits, dot, underscore, hyphen and space are replaced. Without a
readable name the file is saved as `agents.csv` or `agents.json`.

A file that holds only the caller's tenants is expected under a name that says so
(`agents-scoped-<date>.<ext>`); the front end uses the name as sent. Whether the file is
scoped is read from its `X-Portal-Read-Scope` header (`tenants` or `fleet`), which needs
`x-portal-read-scope` in `Access-Control-Expose-Headers` cross-origin; when the header is
absent or not readable, `CurrentUser.read_scope` stands in. For a scoped file the page says
"Saved <name>. It holds only the agents of your tenants.", and without a readable name it is
saved as `agents-scoped.csv` or `agents-scoped.json`, never under the name of a whole
inventory.

## 38. `GET /omni/observed-services` returns `ObservedServices` (new)

```ts
interface ObservedServices {
  checked_at?: string | null;       // not displayed
  window_hours?: number | null;     // "over the last N hours"
  services: ObservedService[];      // agents only
  omni_url?: string | null;         // one "Open in CloudWatch Omni" link for the section
  domains?: { account_alias: string; region?: string | null; url?: string | null }[] | null;
                                    // "Observed by CloudWatch Omni in <region> of <account_alias>."
  warnings?: string[] | null;       // shown above the table
  read_scope?: ReadScope | null;    // see endpoint 1; when scoped, the section says "The agents of your tenants that CloudWatch Omni observes"
}
interface ObservedService {
  name: string;
  node_type?: string | null;        // not displayed
  category?: string | null;         // always GEN_AI_AGENT; not displayed
  resource_id?: string | null;      // not displayed
  runtime_arn?: string | null;      // not displayed
  region?: string | null;
  last_observed_at?: string | null; // null is shown as a dash
  signals?: string[] | null;
  registered?: boolean;             // true: "Registered agent"
  detected?: boolean;               // true and not registered: "Detected, not registered"
  matched_agent_id?: string | null; // Agent.id; links to the agent
  inventory_state?: string | null;  // not read: registered and detected decide the label
  omni_region?: string | null;      // not displayed per row; the section names the domains
  account_alias?: string | null;    // not displayed per row
}
```

An agent that is neither `registered` nor `detected` (`inventory_state: "observed_only"`) is
marked "Observed in telemetry only". A null `last_observed_at` reads "Not observed". The
request is sent with `hours` (24, 72 or 168, chosen in the page: 24 hours, 3 days, 7 days) and
without `cell`. An empty list reads "No agent was observed by CloudWatch Omni in the last 24
hours." A warning of the form "<account>: skipped, Omni is read only in the portal's own
account." is not shown as a warning: those accounts are named in one muted line under the list
("Not read: <accounts>. Omni can be read only in the portal's own account."). Every other
warning is shown above the list.

**CloudWatch Omni links.** `omni_url` on an agent (shown next to Traces), on a fleet cell row
and on `ObservedServices` is rendered as a link that opens a new tab with
`rel="noopener noreferrer"`, and only when it is an absolute `https` URL. Nothing is embedded.

## 41. `GET /agents/{id}/evidence` returns a file (new)

One JSON document about one agent, for an auditor. The agent page offers "Download evidence" to
every role, with the feature flag on or off. Like the inventory export it is fetched with the
bearer token and saved by the browser under the name in `Content-Disposition` (cross-origin,
the header must be exposed); without a readable name the file is saved as
`agent-evidence.json`. The document is not parsed or previewed.

The front end only says what the document holds, under the button and on the Documentation
page, from one wording (`src/components/governance/evidenceView.ts`): the agent, its
registration and decisions, reviews, containment, risk, tool gateway policy hashes, the
latest release, security posture, data access, and what could not be read. It adds that the
findings of the security services and the names of the data stores are in the document only
for a caller who is shown them on the agent's tabs (`details_shown` in the `posture` and
`data_access` sections; no role is named, because the API decides it), and, on the
Documentation page, that the document never holds
the body of a finding, the role the Runtime runs as, its container image, the text of a
policy or anything from inside a data store. A test compares the list of sections with the
fields of the API's model of the document (`AgentEvidence`), so a section that the API adds
fails the front end's suite until it is named.

## 42. `GET /catalog/golden-paths` returns `GoldenPathCatalog` (new)

The golden paths the platform publishes, with a support status per version computed by the
API, and how many agents declare each one.

```ts
interface GoldenPathCatalog {
  generated_at?: string | null;        // not displayed; its day is the day the versions are read on
  paths: GoldenPath[];
  adoption?: GoldenPathAdoption | null;
  basis?: string | null;               // 'declared'; see below
  warnings?: string[];                 // short, safe notes; shown above the page
  read_scope?: ReadScope | null;       // what the adoption counts cover
}
interface GoldenPath {
  name: string;                        // the value a registration puts in golden_path.name
  title?: string | null;               // the card's heading; the name when absent
  framework?: string | null;
  kind?: string | null;                // the --kind of `agenticai init`: task | chatbot | langgraph | crewai | multi-agent
  best_fit?: string | null;
  directory?: string | null;           // where the golden path lives in the repository
  versions: GoldenPathVersion[];
}
interface GoldenPathVersion {
  version: string;
  released?: string | null;            // YYYY-MM-DD; absent reads "Not published"; a later day than the catalog's: see below
  supported_until?: string | null;     // YYYY-MM-DD; null reads "No end of support published"
  status: string;                      // 'supported' | 'deprecated' | 'unsupported' | 'not_released' (before the release date)
  latest?: boolean;                    // the version released last; never on, and never shown for, a version that is not released yet
  days_left?: number | null;           // days until the end of support; shown only when it is a number of 0 or more
  notes?: string | null;
  agents?: number | null;              // agents that declare this version; absent reads "Not known"
}
interface GoldenPathAdoption {
  agents_total: number;
  by_class?: Record<string, number> | null;   // supported, deprecated, unsupported, not_released, not_in_catalog, not_declared
  on_supported_version?: number | null;       // supported + deprecated; never the agents on a version that is not released yet
  share_of_all_pct?: number | null;           // of agents_total; null when there is no agent
  share_of_declared_pct?: number | null;      // of the agents that declare a golden path; null when none does
  not_in_catalog?: { agent_id: string; name: string; declared?: { name?: string; version?: string } | null }[];
}
```

- **Golden paths page.** One card per path: title, name, framework, best fit, kind and
  directory, then one row per version with its status, release date, end of support and the
  number of agents that declare it. `status`: `supported` "Supported", `deprecated`
  "Deprecated", `unsupported` "Unsupported", `not_released` "Not yet released"; another word
  reads "Support not known". End of
  support: null reads "No end of support published"; a date reads "Supported until <date>
  (<n> days left)", or "Support ended on <date>" for an unsupported version. No date is ever
  invented by the front end.
- **A version that is not released yet.** The API says so with `status: "not_released"`: the
  catalog announces the version for a later day. The page shows the chip "Not yet released",
  writes "Announced for <date>" in the Released column and never marks it "Latest"; both
  forms label it "<version> (not yet released)"; the intake does not let it be chosen ("This
  version is not released yet. Choose a released version."); and neither form offers it
  first. The API's word decides, also where the page's own day would say otherwise (an
  answer without `generated_at`, a browser clock that is off) and where the version carries
  no `released`.
  - **Against an API that does not send the word** (one that does not look at the release
    date, and calls such a version `supported`) the date still decides: a version whose
    `released` is a later day than the day of `generated_at` (UTC; the browser's clock only
    when the answer names no time) is shown and treated the same way, whatever `status` and
    `latest` say for it. When such an API flags that version as `latest`, "Latest" goes to
    the released version that was released last, the later listed of two released on the
    same day.
  - On its release day a version is a released one. A version with another status and
    without a readable `released` counts as released.
- **The version a form offers first** is the `latest` one when a new agent may start from it
  (released, and not `unsupported`), else the selectable version released last, else the
  first selectable one. The registration form still lists every version, an announced one
  included, because it records what is deployed.
- **Adoption.** Two figures, each with its denominator in words: on a supported version of
  all agents (`share_of_all_pct`, "<on_supported_version> of <agents_total> agents in the
  inventory. Deprecated versions count as supported."), and of the agents that declare a
  golden path (`share_of_declared_pct`, the denominator being `agents_total` less
  `by_class.not_declared`). A null percentage is never shown as 0%: with no agent the first
  reads "No agents", with none declaring a path the second reads "None declared", and a
  percentage the API did not send reads "Not available". Then the count per class: "Supported
  version", "Deprecated version", "Unsupported version", "Not yet released" (`not_released`:
  agents whose registration declares a version the catalog only announces), "Not in the
  catalog" and "No golden path declared". Agents on a version that is not yet released are in
  neither numerator, and when there are some the first figure says so after its denominator:
  "A version that is not yet released does not." The row "Not yet released" is listed when
  `by_class` names that class, also with a count of zero; against an API that does not name
  it there is no such row, because that API has not counted those agents apart. Agents in a
  class of `by_class` that this build does not know are counted in one more row, "Support
  not known", so the rows account for every agent. Then the agents of `not_in_catalog` with
  what they declare. The heading reads "Adoption in your
  tenants" when the document (or, when it says nothing, the profile) is scoped to tenants.
- **Basis.** Under the figures: "Counted from what each registration declares. It is not
  verified against the image that is deployed." for `basis: "declared"` or no basis. Another
  word is not explained away: the page then says the basis is not known to it.
- **Who else reads it.** The onboarding intake (the golden path and version selects, the kind
  and the framework) and the registration form (the two selects). Both fall back to free text
  on a 404, on a failed read and on an empty `paths`.

## 43. `GET /me/agents` returns `MyAgents` (new)

The agents matched to the caller by owner group or by tenant, each with the latest execution
of its Workload pipeline or the reason there is none to show.

```ts
interface MyAgents {
  matched_by: { groups: string[]; tenants: string[] };   // what the caller was matched by
  agents: MyAgent[];
  truncated?: boolean;                 // true: more agents match than are listed
  note?: string | null;                // what the list is and is not; shown as sent
  read_scope?: ReadScope | null;       // not read: the list is a filter either way
}
interface MyAgent {
  agent_id: string;                    // links to the agent's page
  name: string;
  tenant_id?: string | null;
  environment?: string | null;
  lifecycle_state: string;             // 'discovered' shows no lifecycle badge: the inventory state says it
  inventory_state?: string | null;
  risk_level?: string | null;
  contained?: boolean | null;          // only true shows the "Contained" badge
  golden_path?: { name: string; version: string } | null;
  golden_path_support?: string | null; // as on Agent
  pipeline: MyAgentPipeline;
}
interface MyAgentPipeline {
  state: string;                       // 'ok' | 'no_cell' | 'no_pipeline_configured' | 'no_executions' | 'unreadable'
  error_code?: string | null;          // with 'unreadable': the error code only
  pipeline_name?: string | null;       // not displayed
  execution_id?: string | null;        // not displayed
  status?: string | null;              // the pipeline service's own word: Succeeded, Failed, InProgress, Stopped, Stopping, Superseded, Cancelled
  evaluation_gate_status?: string | null;
  started_at?: string | null;
  source_revision?: string | null;     // a commit hash is cut to seven characters
  source_summary?: string | null;      // the tooltip of the revision
}
```

- **Pipeline cell.** `ok` shows the execution `status` (another word as recorded, none as
  "Not known"), when it started, the revision and "Evaluation gate: <status>", or "Evaluation
  gate: not run in this execution" when `evaluation_gate_status` is null. `no_cell`
  reads "No cell configured", `no_pipeline_configured` "No pipeline configured",
  `no_executions` "No executions yet", each with one sentence. `unreadable` reads "Not
  readable" with the error code, and is never worded as "no executions". Another state reads
  "Not known", and its `status` is not shown.
- **Above the table:** `note` as sent, or the front end's own sentence when the API sends
  none ("This list is a filter over the agents you are shown, not an access rule."), and then
  what was looked for: "Looked for owner group <g> and tenant <t>." `matched_by.groups` are
  the caller's groups, any of which may be an agent's owner group; with no tenant the
  sentence adds "Your groups hold no tenant." With `truncated`: "More agents match than are
  listed here. The Agents page lists them all."
- **Empty list:** "No agent is matched to you", with "No agent you are shown has one of your
  groups as its owner group or belongs to one of your tenants." and what was looked for; or,
  with no group and no tenant, "Your sign-in carries no group and holds no tenant, so no
  agent can be matched to you."

## 44. `GET /agents/{id}/tool-access` returns `AgentToolAccess` (new)

What the policy engine of each linked tool gateway decides for this agent, tool by tool. It
is one layer, the policy engine, and not a full IAM evaluation; the page says so and always
lists what was not evaluated.

```ts
interface AgentToolAccess {
  agent_id: string;
  evaluated_at?: string | null;
  runtime_role_known: boolean;         // false: the role the agent runs as could not be read
  gateways: GatewayToolAccess[];       // empty: "No tool gateway is linked to this agent"
  not_evaluated?: string[];            // the layers not covered, as sentences; always shown
}
interface GatewayToolAccess {
  mcp_id: string;                      // links to the gateway's page
  mcp_name: string;
  link_source?: string | null;         // 'registry' | 'runtime_env' | 'tags': how the agent is linked to the gateway
  enforcement_mode: string;            // 'none' | 'log_only' | 'enforce' | 'unknown'
  engine_id?: string | null;           // not displayed
  tools: ToolAccess[];
  declared_not_deployed?: string[];    // tool ids the registration declares that the gateway does not serve
  warnings?: string[];
}
interface ToolAccess {
  tool_name: string;
  qualified_name?: string | null;      // the action name a policy uses: <target>___<tool>
  tool_id?: string | null;             // the tools catalog id, shown under the catalog standing
  target_name?: string | null;
  target_status?: string | null;       // shown as recorded: "Target <name> (<status>)"
  catalogue?: string | null;           // 'approved' | 'deprecated' | 'not_registered' | another record status, as recorded
  declared?: boolean | null;           // in the registration's subscribed tools; null: no registration
  policy: string;                      // 'permit' | 'no_permit' | 'conditional' | 'not_analysed' | 'not_evaluated'
  policy_ids?: string[];
  principal_match?: string | null;     // 'runtime_role' | 'any_oauth_user' | 'oauth_groups' | 'none' | 'unknown'
  groups?: string[];                   // with 'oauth_groups'
  effective: string;                   // 'allowed' | 'conditional' | 'allowed_unenforced' | 'denied' | 'unknown'
  would_be?: string | null;            // 'allowed' | 'conditional' | 'denied' | 'unknown'; set while the engine only logs
  reasons?: { code: string; text: string }[];   // `text` is shown; a reason without text shows its code
}
```

- **Where.** On the agent's Tool subscriptions tab, below the subscriptions, as "Effective
  access per tool". The tab is not mounted for an unregistered agent in an account with no
  reader role, so the endpoint is not called for it.
- **`effective`** (column "Policy engine today"): `allowed` "Allowed", `conditional` "Allowed
  for some users", `allowed_unenforced` "Allowed, not enforced", `denied` "Denied". `unknown`,
  a missing value and any other word read "Not known". Nothing but the word `denied` is ever
  shown as "Denied", and nothing but `allowed` as "Allowed".
- **`would_be`** (column "If enforced", shown while the gateway's mode is `log_only`, or when a
  tool carries a value): "Would be allowed", "Would be allowed for some users", "Would be
  denied"; `unknown`, null and any other word read "Not known".
- **`policy`**: "Permit", "No permit", "Conditional permit", "Not analysed", "Not evaluated";
  another word "Not known". Under it, who the permits name, only for `permit`, `conditional`
  and `no_permit`: `runtime_role` "Names the role this agent runs as", `any_oauth_user` "Names
  any authenticated user", `oauth_groups` "Names users in <groups>", `none` "No permit names
  this agent", anything else "Who the permit names is not known". Then `policy_ids`.
- **`catalogue`** and **`declared`**: "Approved", "Deprecated", "Not in the tools catalog",
  another status as recorded, none "Not known"; "Declared", "Not declared", and "No
  registration" for null.
- **Per gateway:** the mode label of endpoint 13, one sentence on what that mode means for
  every tool (an unknown mode: "The policy mode of this gateway is not known, so nothing is
  said about its tools."), how the agent is linked to it, `declared_not_deployed`, and
  `warnings`.
- **Always shown:** "This is what the gateway's policy engine decides for this agent, tool by
  tool. It is one layer, not a full IAM evaluation." and the list "Not evaluated here" from
  `not_evaluated`. When the API sends no list the front end names five layers itself (the
  identity policy of the role the agent runs as, the resource policy of the gateway, service
  control policies, the resource policy of each tool's alias, the policy evaluated inside a
  tool's own function). With `runtime_role_known: false` a note says that no permit can be
  matched and that each tool that depends on it is shown as not known.
- **Account ids.** A reason may name a role, and a role's ARN names an account. Any account
  id in `reasons`, `warnings` and `not_evaluated` is masked to its last four digits, as on
  every page. If the full id should not reach the browser, mask it in the API.

## 45. `GET /mcp-servers/{id}/promotion-check` returns `PromotionCheck` (new)

Query: `days` (1 to 14; the page offers 1, 7 and 14 and starts at 7).

What the policy engine decided while it only logged, read from its decision metrics. The
metrics name no caller, so no result is worded as "safe".

```ts
interface PromotionCheck {
  gateway_id?: string | null;          // not displayed
  engine_id?: string | null;           // not displayed
  mode: string;                        // the gateway's mode when the check ran; not displayed
  window?: { from?: string | null; to?: string | null; days?: number | null } | null;
  verdict: string;                     // 'clean' | 'would_deny' | 'no_traffic' | 'not_applicable' | 'not_readable'
  totals?: { allow?: number | null; deny?: number | null; no_determining_policy?: number | null; mismatch_errors?: number | null } | null;
  tools?: { tool_name: string; operation?: string | null; allow?: number | null; deny?: number | null; no_determining_policy?: number | null; listed?: boolean | null }[];
  tools_not_exercised?: string[];      // listed tools with no decision in the window
  sources?: { metrics?: string | null; spans?: string | null } | null;   // 'ok' | 'not_readable'; spans also 'none'
  check_sha256?: string | null;        // the first twelve characters are shown as "Check reference"
  warnings?: string[];
  // `samples` (per-decision detail) is not read.
}
```

- **Where and when.** A card on the gateway's Policies tab, "Before enforcing: promotion
  check", rendered only while the mode the tab shows (endpoint 13, then 12, then the gateway)
  is `log_only`. It is not rendered for `enforce`, `none` or an unknown mode, for a gateway no
  reader read, or for a reference. Its one control chooses the window and reads again.
- **`verdict`**: `clean` "No call would have been denied" (with the sentence that this covers
  only the calls that were made); `would_deny` "Some calls would have been denied" (the counts
  name no caller, a person has to decide); `no_traffic` "No tool call was decided in this
  window"; `not_applicable` "Not applicable"; `not_readable` "The decisions could not be read"
  (the reader role may need to be redeployed with the permission to list metrics). Another
  word reads "Result not known". Only `clean` is marked green.
- **Counts** are shown for `clean`, `would_deny` and `no_traffic`: "Allow decisions", "Deny
  decisions", "Denied because no policy applies" and "Requests a policy could not evaluate",
  with the note that a call that no policy applies to may be counted in both denial figures.
  A missing count reads "Not known", never 0. Then one row per `tools` entry: the tool name
  as the metrics give it, the `operation` as the policy engine names it (the column is left
  out when no row has one), its allow and deny counts, and under "Denied because no policy
  applies" its `no_determining_policy` count: the requests on that tool that no policy
  applied to, which enforcing would deny by default. That column is left out when no row
  carries the count (an API that does not count them per tool). A deny count or a
  no-policy count above zero is marked, so the total can be traced to a tool. `listed: false`
  adds "Not a tool this gateway lists". `tools_not_exercised` is listed with "The check says
  nothing about these tools."
- **Footer:** the window, where the counts came from ("Decision metrics: read. Per-decision
  detail from traces: not available."), and the check reference. `warnings` are shown above
  the counts, with any account id masked.
- The check changes nothing and offers no action: the mode is defined as code and applied by
  the pipeline.

## 46. `GET /agents/{id}/posture` returns `AgentPosture` (new)

What the security services hold about this agent in the account and Region of its Runtime,
and whether each of them could be read at all. The portal only reads: nothing on the tab
enables a service or changes a finding, and a finding is cleared in the service that raised
it.

```ts
interface AgentPosture {
  agent_id: string;
  assessed_at?: string | null;         // "Assessed <time>." with the note that a cleared finding can stay listed for a few minutes
  readable: boolean;                   // false: nothing could be read for this agent; `detail` says why
  detail?: string | null;
  details_shown?: boolean;             // true: the caller's role is sent `items`, `role_arn` and `container_image`
  runtime?: PostureRuntime | null;
  sources?: PostureSource[];
}
interface PostureRuntime {
  role_arn?: string | null;            // the role the Runtime runs as; null for a role that is not shown detail
  role_shared_with?: number | null;    // how many other Runtimes, among the agents the caller is shown, run as the same role; 0: none
  artifact?: string | null;            // 'code' | 'container'
  container_image?: string | null;     // shown only for 'container'
  network_mode?: string | null;        // 'PUBLIC' | 'VPC'; another word as recorded
  resource_policy_public?: boolean | null;   // true: a statement allows every principal without a condition; null: not read
  inbound_authorizer?: string | null;  // 'AWS_IAM' | 'CUSTOM_JWT': who authorizes a caller; null: not read. It decides what `true` above means
}
interface PostureSource {
  source: string;                      // 'guardduty' | 'security_hub' | 'inspector' | 'access_analyzer' | 'config'
  state: string;                       // 'enabled' | 'not_enabled' | 'not_granted' | 'not_readable' | 'not_applicable'
  detail?: string | null;              // a sentence to show; with 'not_readable' it can be an error code alone; with 'enabled' it says what the read covers
  features?: Record<string, string> | null;   // guardduty: { ai_protection: 'enabled' | 'not_enabled' }; null for the other sources
  counts?: Record<string, number> | null;     // guardduty, security_hub: critical, high, medium, low; inspector: critical, high; access_analyzer: external_access; config: non_compliant
  truncated?: boolean;                 // true: more exists for this agent than was read, or may exist; it does not say which part was read
  evaluated?: number | null;           // security_hub: how many controls hold a finding on this Runtime; config: how many rules evaluated it; null for the others
  account_findings_not_attributed?: number | null;   // guardduty: the other unarchived findings of the account and Region; one about an agent the caller is not shown is left out
  items?: PostureItem[];               // empty for a role that is not shown detail; for config, the result of every rule, a compliant one too
}
interface PostureItem {
  id?: string | null;                  // shown under the title when it adds to the title and the type
  type?: string | null;                // the source's own type: a GuardDuty finding type, a control id, 'ExternalAccess', 'AWS Config rule'
  title?: string | null;               // null for access_analyzer: the type stands in
  severity?: string | null;            // 'critical' | 'high' | 'medium' | 'low' | 'informational' in any case; another word as recorded; null "Not rated"
  status?: string | null;              // the source's own status word, shown as recorded: FAILED, ACTIVE, COMPLIANT, NON_COMPLIANT
  updated_at?: string | null;
  matched_on?: string | null;          // 'execution_role' | 'runtime' | 'container_image': what ties the finding to the agent
}
```

The API holds its own answers for this endpoint and for endpoints 47 to 49 as files
(`../api/tests/fixtures/wire/*.json`), and its suite keeps them equal to what the application
answers. `src/api/wireFixtures.ts` is a copy of those files in which each answer carries the
type above (`node scripts/sync-wire-fixtures.mjs` writes it). The view tests run on that
copy, `src/api/wireFixtures.test.ts` fails when the copy and the files differ, and the same
test holds the fields named in these four sections equal to the fields the API sends.

- **Where.** The agent's "Security posture" tab, listed for every agent after "Release
  evidence", with the feature flag on or off. For an agent in an account with no reader role
  the tab says so and the endpoint is not called.
- **The state of a source is kept apart from what it found.** `enabled` "Enabled",
  `not_enabled` "Not enabled", `not_granted` "Not granted by the cell", `not_readable` "Not
  readable", `not_applicable` "Not applicable". A missing state and any other word read "Not
  known": never "Enabled" and never "Not enabled". "Enabled" is not coloured as a good
  result, because it says that the service is on and was read, not what it holds.
- **One card per source the API sends**, the five known ones in the order above whatever
  order they arrive in, then any other source under its own word. A source the API does not
  send gets no card. Each card says:
  - `enabled`: what is read from that source for one agent (for GuardDuty: "Unarchived
    findings of the last 30 days that name the role this agent's Runtime runs as."), then
    `detail`, then the lines below.
  - `not_enabled`: `detail`, or the front end's own sentence for that source ("AWS Config is
    not recording in this account and Region."), and then who decides: "Turning it on is a
    decision for the owner of the account. The portal enables no service, and a service
    that is off raises no risk reason." No card carries a link, a button or an address.
  - `not_granted`: `detail`, or "The agent's cell has not granted the portal the posture
    reads, so this source was not read.", and "Granting them is a decision for the owner of
    the cell."
  - `not_readable`: "This source could not be read, so nothing is said about this agent from
    it.", then `detail`: a single word is shown as "Error code: <word>.", a sentence as sent.
  - `not_applicable`: `detail`, or "This source does not apply to this agent."
  - an unknown state: "The API gave a state this portal does not know, so nothing is said
    about this source."
- **Counts** are shown only for an `enabled` source, and only the keys the API sent: the
  severities most severe first, and "External access" (`external_access`) and "Noncompliant"
  (`non_compliant`) under their own word. The heading over them is "Findings about this
  agent", and for AWS Config "Rule results for this Runtime". A source in any other state
  shows no count even when the API sends zeros, and so does a source with `evaluated: 0`:
  nothing was counted, and that is never drawn as zero findings. An `enabled` source should
  therefore always send `counts`, zeros included: a role that is not shown `items` has no
  other way to read "nothing". When it sends none, a role that is shown detail and was sent
  an empty `items` reads "It lists nothing about this agent."
- **Lines of a source that is on.** GuardDuty with `features.ai_protection`: `enabled` "AI
  Protection is enabled: Amazon GuardDuty can raise its AI Protection findings (anomalous
  model invocation, cost harvesting, direct prompt injection) in this account."; `not_enabled`
  the opposite, and that turning it on is a decision for the owner of the account; another
  word "Whether AI Protection is enabled is not known."; no line when the key is absent.
  GuardDuty with `account_findings_not_attributed` above zero: "4 other unarchived findings
  of this account and Region do not name this agent's role and are not counted here." The API
  counts that number among what the caller is shown, so a caller who reads by tenant
  (`read_scope.mode: 'tenants'` on the profile; the answer carries no scope of its own) reads
  one sentence more: "A finding about the role of an agent you are not shown is not in this
  number." Security Hub CSPM with `evaluated`: "3 controls have evaluated this Runtime.", or
  for zero "No control has evaluated this Runtime, so nothing is known of its controls." AWS
  Config with `evaluated`: "2 rules have evaluated this Runtime.", or for zero "No rule has
  evaluated this Runtime, so nothing is known from its rules." (neither is said twice when
  `detail` is sent; `evaluated` on any other source is not shown). `truncated: true`: "More
  findings can exist than were read, so the counts and the list can be incomplete.", and for
  AWS Config "More rule results can exist than were read, so the count and the list can be
  incomplete." Nothing is said about which part was read: the API reads the most severe
  first for some sources only.
- **Findings** are listed (severity, title with type and id, status when a row has one, when
  it was updated, what ties it to the agent) only when `details_shown` is `true` and the
  source is `enabled`. For AWS Config the list is named "Rule results of AWS Config for this
  Runtime" and its column "Rule", because the result of a compliant rule is listed too; for
  every other source "Findings of <source> about this agent" and "Finding". Otherwise nothing
  is listed even if `items` were sent, and the tab says once: "The findings themselves, the
  role and the container image are shown to the security, platform and SRE roles. You are
  shown the state of each source and its counts." That sentence names the API's list of
  roles and must change with it.
- **The Runtime**, above the cards, when `runtime` is sent: the role (a name that was not
  sent reads "Not shown to your role" when `details_shown` is not true, and "Not known" when
  it is); a note when `role_shared_with` is above zero ("1 other Runtime runs as this role. A
  finding about the role says that its credentials were used, not which Runtime used
  them."; for a caller who reads by tenant "1 other Runtime among the agents you are shown
  runs as this role. ..."); what it is deployed from; the container image for `container`;
  the network mode, as a fact with no warning; "Caller authentication" from
  `inbound_authorizer` (`AWS_IAM` "AWS IAM (SigV4)", `CUSTOM_JWT` "JSON Web Token (custom
  authorizer)", null or absent "Not known", another word as recorded); and the resource
  policy, which is read together with the authorizer:
  - `false`: "No statement allows every principal without a condition", worded as no more
    than the check knows. null: "Not read".
  - `true` with `AWS_IAM`: "A statement allows every principal without a condition",
    marked, and under it "AWS IAM authorizes the callers of this Runtime. There the resource
    policy is what can let a principal of another account in, and this statement names every
    principal." This is the one case in which the API raises `RESOURCE_POLICY_PUBLIC`.
  - `true` with `CUSTOM_JWT`: the same fact, not marked, and under it "The callers of this
    Runtime present a JSON Web Token, which is checked before this policy is evaluated. On
    such a Runtime the service accepts no other principal in a statement, so this one lets in
    no caller without a valid token."
  - `true` with an authorizer that is null, absent or another word: the same fact, not
    marked, and "How the callers of this Runtime are authorized is not known, so what this
    statement lets in is not known either."

  Only the role and the image are names kept for the detail roles: `artifact`,
  `network_mode`, `role_shared_with`, `resource_policy_public` and `inbound_authorizer` are
  expected for every role, so a null among them is read as "not known" or "not read", never
  as "not shown".
- **`readable: false`** shows "The security posture of this agent could not be read" with
  `detail`, and below it whatever else the answer carries (the Runtime, the cards).
- **Account ids** in `detail`, in a finding's title and type and in the role's ARN are
  masked to their last four digits. A finding's `id` is what finds the finding in the service
  that raised it, so it is shown as it is, with only the account id of an ARN masked: a run
  of twelve digits inside an id is part of the id, not an account id (an id made of
  hexadecimal characters holds such a run now and then). In the address of the image the
  account id of the registry and one inside the repository's name are masked; the tag and
  the digest are shown as they are. The copy button copies the full value.
- **The GuardDuty window.** The front end states 30 days. If the API reads another window,
  the constant `GUARDDUTY_WINDOW_DAYS` in `src/components/governance/agent-tabs/postureView.ts`
  changes with it. `src/api/wireFixtures.test.ts` holds it equal to the API's own constant
  whenever the API's source is in the tree beside the front end.

## 47. `GET /agents/{id}/data-access` returns `AgentDataAccess` (new)

What the agent's registration declares about data, beside what the identity policies of the
role its Runtime runs as allow it to reach, and the differences as findings. The observed
side is an upper bound read from Allow statements, so what was not evaluated is listed on
every answer.

```ts
interface AgentDataAccess {
  agent_id: string;
  assessed_at?: string | null;         // when the role was read: that read is kept for up to 15 minutes, so it is not the time of the request
  readable: boolean;                   // false: the role's policies could not be read; `detail` says why
  detail?: string | null;
  details_shown?: boolean;             // true: the caller's role is sent `role_arn` and `stores`
  declared?: {
    data_classification?: string | null;   // 'public' | 'internal' | 'confidential' | 'restricted', in any case
    memory_id?: string | null;
    registered?: boolean | null;       // false: the agent has no registration, so nothing is declared
  } | null;
  observed?: {
    basis?: string | null;             // what "observed" rests on: "Observed is taken from <basis>."
    role_arn?: string | null;
    policies_read?: number | null;
    policies_truncated?: boolean;      // true: the role carries more policies than were read
    unbounded?: unknown[];             // the kinds of which the policies allow every store: 's3_bucket' | 'knowledge_base' | 'memory' | 'dynamodb_table' | 'secret'
    stores?: DataStore[];              // listed only to a role that is shown detail
    counts?: Record<string, number> | null;   // stores per kind, for every role
    memory?: ObservedMemory[];
    guardrail?: ObservedGuardrail | null;
  } | null;
  findings?: { code: string; severity: string; detail?: string | null }[];
  comparison?: string | null;          // what an empty `findings` means: 'complete' | 'partial' | 'not_registered'; null with `readable: false`
  limits?: string[];                   // what the comparison does not cover; always shown; its length says nothing: read `comparison`
}
interface DataStore {
  kind: string;                        // 's3_bucket' | 'knowledge_base' | 'memory' | 'dynamodb_table' | 'secret'; another word as recorded
  resource?: string | null;            // the store's ARN
  access?: string | null;              // 'read' | 'write' | 'read_write'; none reads "Not said"
  conditional?: boolean;               // true: granted under a condition, which was not evaluated
  label?: string | null;               // 'code_artifact': the bucket of the Runtime's own code, part of no finding
  classification?: string | null;      // the store's classification tag; null: "No classification tag read"
  declared?: boolean | null;           // the registration names the store; null where it cannot name one
}
interface ObservedMemory {
  memory_id?: string | null;
  resource?: string | null;            // the ARN, used as the name when there is no id
  declared?: boolean | null;           // named by the registration
  granted?: boolean | null;            // granted by the role's policies; null: not every policy was read, so it is not known
  customer_managed_key?: boolean | null;   // null: "Its encryption was not read."
  event_expiry_days?: number | null;
  strategies?: number | null;
  classification?: string | null;
}
interface ObservedGuardrail {
  state: string;                       // 'named' | 'none'; another word ('inference_gateway', 'not_attributable', 'not_readable') is explained by `detail`
  count?: number | null;
  detail?: string | null;
  sensitive_information?: { pii_entity_types?: number | null; blocked?: number | null; anonymized?: number | null; regexes?: number | null } | null;
}
```

- **Where.** The agent's "Data access" tab, after "Security posture", for every agent. For
  an agent in an account with no reader role the tab says so and the endpoint is not called.
- **Declared**, on the left: the data classification ("Public", "Internal", "Confidential",
  "Restricted"; another value as recorded) and the Memory; what the registration leaves out
  reads "None declared". `registered: false` reads once "This agent has no registration, so
  nothing is declared about its data. Only what its role can reach is shown."
- **Observed**, on the right: "Observed is taken from <basis>. It is an upper bound: what
  the policies allow, not what the agent did."; the role (a name that was not sent reads
  "Not shown to you" when `details_shown` is not true, and "Not known" when it is: not "to
  your role", because an approver is sent the names of some agents and not of others); "1
  policy read" (with a note when
  `policies_truncated`); the stores per kind in one sentence ("1 S3 bucket, 2 knowledge
  bases"), from `counts`, else counted from `stores`; and the guardrail. A role that was sent
  neither `counts` nor `stores` reads "Not known", never "none"; "The role's policies name
  no data store." is said only when that is known.
- **`unbounded`**, when not empty: "Not bounded by the role's policies: S3 buckets. The
  policies allow every one of them, so the stores listed here are not the whole reach." Each
  entry is the kind's own word, as in `DataStore.kind`. The front end also reads an entry
  that is an object with `kind` or `service`, and the service words `s3`, `bedrock` and
  `bedrock-agentcore`; the API sends none of these.
- **Guardrail.** `named`: "The role's policies name 1 guardrail."; with
  `sensitive_information`, "A sensitive-information policy is present: 8 types of personal
  data (5 blocked, 3 anonymized) and 3 regular expressions." and "Whether that policy is
  enough for the declared classification is not judged here."; with `sensitive_information:
  null`, "It holds no sensitive-information policy." `none`: "The role's policies name no
  guardrail." Any other state shows `detail` as sent (for example that the guardrail is
  applied at the inference gateway and cannot be attributed from the cell), or "Which
  guardrail applies to this agent could not be worked out from its role." No `guardrail` at
  all reads "Not known".
- **Findings**: severity, the `detail` sentence (the code spelled out when there is none)
  and the code. What an empty list reads follows `comparison`, because nothing compared and
  not everything compared are never worded as nothing found:
  - `readable: false`: "Nothing was compared, because what the role can reach could not be
    read."
  - `not_registered`, or `declared.registered: false` whatever `comparison` says: "Nothing was
    compared, because this agent has no registration to compare with."
  - `partial`, and also `complete` beside `observed.policies_truncated: true`: "No finding was
    raised from what was read, but not everything was read or compared. What was left out is
    listed under “Not covered by this comparison”."
  - `complete`: "No difference was found between what the registration declares and what the
    role's policies allow." This is the only state in which that sentence is said.
  - no `comparison`, or another word (an API that does not send the field): "No finding was
    raised from what was read. The API did not say whether everything was compared: what the
    comparison leaves out is listed under “Not covered by this comparison”."

  Under the list, always: "These findings are worked out for this tab and for the evidence
  document, from what was last read of the role. They are not part of the agent's risk
  level."
- **How old the answer can be.** At the top of the tab, for an answer that was read:
  "Assessed <assessed_at>. What is read of the role is kept for up to 15 minutes, so a finding
  whose cause was removed in that time can stay listed, and a new cause may not show yet."
  The note is shown without the time when the API sends none, and an answer with `readable:
  false` shows the time alone. The 15 minutes are the constant `DATA_ACCESS_KEPT_MINUTES` in
  `src/components/governance/agent-tabs/dataAccessView.ts`; it changes with the API's own
  lifetime of that read (`DATA_ACCESS_TTL_SECONDS`), and `src/api/wireFixtures.test.ts`
  holds the two equal whenever the API's source is in the tree beside the front end.
- **Stores**, as a table (kind, ARN, access, classification tag), only when `details_shown`
  is `true`. Under a store: that it holds the Runtime's own code and takes part in no finding
  (`label: "code_artifact"`, whose classification reads "Not compared"), that a condition was
  not evaluated, and whether the registration names it. Otherwise the tab says once: "The
  names of the role and of the stores are shown to the security, platform and SRE roles for
  every agent, and to an approver only where the approver's groups hold every tenant of the
  agent. Being shown an agent is not enough for that. You are shown what is declared, the
  findings and how many stores of each kind the role can reach." That sentence states the
  API's rule and must change with it: the three roles are the API's
  `DATA_ACCESS_DETAIL_ROLES` without its `DATA_ACCESS_DETAIL_BY_TENANT_ROLES`, and the
  approver is that second list (`api/portal_api/authorities.py`). A test holds the two lists
  of `src/components/governance/agent-tabs/dataAccessView.ts` equal to the API's whenever its
  source is in the tree beside the front end. `details_shown` is therefore per caller and,
  for an approver, per agent: an approver who is shown an agent through another group (one
  that reads the fleet) is not sent its names for that.
- **Memory**: one line per entry of `memory`, with what was read of its settings as
  sentences. A setting the API does not send is left out, never assumed.
- **Limits**, "Not covered by this comparison", are shown on every answer, with or without
  findings and also with `readable: false`: the entries of `limits`, or three sentences of the
  front end's own when the API sends none (Deny statements, conditions, permissions
  boundaries and organization policies; resource policies of the stores and session
  policies; data reached by a tool behind the Tool Gateway). The API's list begins with its
  standing entries, and the front end never counts them: whether the comparison is complete
  is read from `comparison` alone.
- **`readable: false`** shows "What this agent's role can reach could not be read" with
  `detail`; the Observed side then reads "Not read." and nothing of `observed` is shown.
- **Account ids** are masked everywhere, including one inside a bucket's name. The copy
  button copies the full ARN.

## 48. `GET /fleet/posture` returns `FleetPosture` (new)

For each account and Region the portal reads, which security services could be read there.

```ts
interface FleetPosture {               // the rows are also accepted as a bare array
  generated_at?: string | null;        // not displayed
  accounts: FleetPostureAccount[];
  read_scope?: ReadScope | null;       // see endpoint 1
}
interface FleetPostureAccount {
  account_alias?: string | null;
  account_id?: string | null;          // only to derive a masked label when there is no alias
  region?: string | null;
  granted?: boolean | null;            // the portal's configuration says that a cell here granted the reads, so they were asked for
  sources?: Record<string, string> | { source: string; state: string }[] | null;   // the sources and states of endpoint 46; the API sends the map
  source_details?: Record<string, string | null> | null;   // source -> why it is 'not_enabled' or 'not_readable': a sentence, or the error code alone; null otherwise
  ai_protection?: string | null;       // 'enabled' | 'not_enabled'; null when GuardDuty was not read
  findings_attributed?: number | null;       // unarchived GuardDuty findings that name the role of an agent the caller is shown here
  findings_not_attributed?: number | null;   // unarchived GuardDuty findings here that name no agent's role
}
```

- **Where.** The section "Posture sources" on the fleet page, after "Fleet health". The
  section is absent while it loads, on a 404, and when the answer lists no account; any
  other failure shows an error with Retry. The page asks for it for every role, so a caller
  who is shown no account must get an empty answer (200), not a refusal: a 403 would stand
  on that caller's fleet page as a failure.
- **One card per account and Region**, by account and Region: the alias (else the id masked
  to its last four digits), the five sources in the fixed order with their state as in
  endpoint 46, and "GuardDuty AI Protection" under GuardDuty when `ai_protection` is sent. A
  state the row does not carry, or a word the front end does not know, reads "Not known".
- **`granted`** says what the portal's configuration declares, not what the cell's reader
  holds, and is worded that way. `true`: "The portal's configuration says that this cell
  granted the posture reads, so they were asked for." When no read came back (a source is
  `not_readable`, and none is `enabled` or `not_enabled`) it goes on: "None of them could be
  made. A cell whose reader was not deployed with the grant answers this way." `false`: "The
  cell has not granted the portal the posture reads, so nothing was read here." Anything
  else says nothing.
- **Why a source is off or could not be read**: the entry of `source_details` for that
  source, under its state. An error code alone reads "Error code: AccessDeniedException.", a
  sentence is shown as sent, an account id in it is masked. A row without the field, and a
  source whose entry is null, show nothing there.
- **Findings**: "Unarchived GuardDuty findings that name the role of an agent here: 0.
  Unarchived GuardDuty findings here that name no agent's role: 4. They are counted against
  no agent." The second count is not "the rest of the account": a finding about the role of
  an agent the caller is not shown is in neither count. For a scoped answer (or a bare list
  read by a scoped caller) the first sentence reads "... the role of an agent you are shown
  here: 1." A count that is missing is left out, never shown as zero.
- Above the cards: "Which security services the portal could read in each account it reads
  agents in." (for a scoped answer, or a bare list read by a scoped caller: "... in the
  accounts of your tenants' cells."), then "A service that is off is not a finding about an
  agent and raises no risk level. Turning one on is a decision for the owner of the account:
  the portal enables nothing." The section holds no link and no button.

## 49. `GET /fleet/shared-accounts` returns `SharedAccount[]` (new)

The accounts in which the cells of several tenants run, and whether the tenant-tag guard was
found on each. In such an account the `tenant-id` tag on a Runtime decides which tenant an
agent belongs to; the guard is a service control policy that protects that tag.

```ts
interface SharedAccount {
  account_id?: string | null;          // only to derive a masked label when there is no alias
  account_alias?: string | null;
  region?: string | null;
  tenants: string[];                   // shown by name where the profile knows it
  tenant_tag_guard?: TenantTagGuard | null;
}
interface TenantTagGuard {
  state: string;                       // 'verified' | 'not_found' | 'unknown'
  checked_at?: string | null;          // "Checked <time>."
  policy_name?: string | null;         // with 'verified'
  attached_to?: string | null;         // with 'verified': 'account' | 'ou' | 'root'
  detail?: string | null;              // why it was not found, or why it could not be checked
}
```

- **Where.** The section "Shared accounts" on the fleet page, after "Posture sources". The
  section is absent while it loads, on a 404, and when no account is shared. The page asks
  for it for every role, so a caller who is shown no shared account must get an empty list
  (200), not a refusal.
- **`state`**: `verified` "Verified" with "The tenant-tag guard was found: the service
  control policy <policy_name>, attached to this account." (`ou`: "attached to an
  organizational unit above this account", `root`: "attached to the root of the
  organization"; a part that was not sent is left out; `detail`, when sent, follows).
  `not_found` "Not found" with "The tenant-tag guard was not found in a form that binds this
  account.", then `detail`, then "Without the guard, whoever may tag a Runtime or a Tool
  Gateway in this account decides its tenant.", then "The guard is an opt-in that the
  organization's administrators attach from the blueprint's management stage. The portal's
  operator guide says when and how, under “Accounts shared by several tenants”." The API
  answers `not_found` for three reasons, and `detail` says which: a statement is missing or
  was changed; the account is the management account of its organization, which no service
  control policy binds; the statements are attached in a form that matches nothing in the
  account's partition. The three sentences of the front end are the same for all three, and
  none says that nothing is attached. None tells the reader to attach the guard either: they
  say what the state means and what the guard is, and name the section of the operator
  guide (`docs/AGENT_FACTORY_PORTAL.md`) by its title. When and how the guard is attached
  is said there and nowhere in the page. `unknown` "Not checked" with "Whether the
  tenant-tag guard is attached to this account could not be checked." and `detail`, or "The
  API did not say why."
- **Only the word `verified` reads as verified.** A missing guard, a missing state and any
  other word read "Not checked".
- **A failed read** (403, 5xx, no response) shows "Couldn't load the shared accounts" with
  "The accounts that several tenants share could not be read, so whether the tenant-tag
  guard is attached to them is not known.", the API's sentence and Retry. No account is
  listed then, and nothing is shown as verified.
- The state is reported only. It changes nothing about who is offered what, here or on the
  Containment tab (see `shared_account` there). The section holds no link and no button.
- **Account ids** in `detail` are masked to their last four digits.

## 50. `GET /cost/summary` returns `CostSummary` (new)

The billed cost of the fleet, from the snapshot that the API's scheduled collector stores.
The API reads that snapshot and nothing else: no request of the front end can cause a call
to AWS Cost Explorer or to AWS Budgets, so the page may be opened and reloaded freely.

**Who is answered.** A caller one of whose groups gives the finops or the platform role
(`can_read_fleet_cost` of endpoint 1), and who reads the fleet. Every other caller gets 403
with a sentence in `detail` ("The cost overview requires the finops or platform role", or
"The cost overview is of the whole fleet, and you read by tenant"). The page shows that
sentence under "The cost overview is not shown to you", adds "The billed cost of one agent
is on the Cost tab of its page.", and offers no Retry, because asking again changes nothing.
A 403 without a `detail` is a refusal of the gateway or the firewall and is shown as a
failure, as for every read.

```ts
interface CostSummary {
  state: string;                       // 'ok' | 'stale' | 'never_collected' | 'disabled' | 'snapshot_unreadable'
  detail?: string | null;              // why the state is what it is, as a sentence; null for 'ok'
  collected_at?: string | null;        // when the last run of the collector finished
  interval_hours?: number | null;      // how often the collector runs
  month?: string | null;               // YYYY-MM, the current month of the snapshot
  previous_month?: string | null;      // YYYY-MM
  currency?: string | null;            // 'USD'
  metric?: string | null;              // 'UnblendedCost'
  excludes?: string[] | null;          // the record types that are left out: Credit, Refund, Tax
  estimated?: boolean | null;          // the figures of the current month are an estimate; not read: lag_note says it
  lag_note?: string | null;            // how far the figures can lag behind, as a sentence
  accounts?: CostAccount[] | null;
  accounts_without_cost_reader?: string[] | null;   // aliases of the accounts of configured cells that have no cost reader
  tags?: CostTag[] | null;
  totals?: { month_to_date_usd?: number | null; previous_month_usd?: number | null } | null;
  allocation?: Record<string, CostAllocation> | null;   // keys: agent, tenant, application, cost_centre
  by_agent?: CostAgentRow[] | null;
  by_tenant?: CostRow[] | null;
  by_application?: CostRow[] | null;
  by_cost_centre?: CostRow[] | null;
  budgets?: CostBudget[] | null;
  resource_tag_coverage?: ResourceTagCoverage | null;   // filled whatever the state
  truncated?: boolean | null;          // more tag groups exist than were read, or than are kept as rows
  warnings?: string[] | null;          // notes about the answer; shown above the figures
  read_scope?: ReadScope | null;       // always the fleet; not read
}
interface CostAccount {
  account_alias?: string | null;       // the configured alias, else 'account-' and the last four digits
  account?: string | null;             // the account id masked to its last four digits ('********1234'); drawn as '••••1234'
  state: string;                       // 'ok' | 'role_missing' | 'cost_explorer_denied' | 'data_unavailable' | 'error' | 'not_reached' | 'not_collected'
  error_code?: string | null;          // the error code alone
  detail?: string | null;              // why the state is what it is, as a sentence; null for 'ok'
  collected_at?: string | null;        // when this account was read
  month_to_date_usd?: number | null;   // null unless the state is 'ok'
  previous_month_usd?: number | null;
  cells?: string[] | null;             // the cells configured for the account, as tenant/agent/environment
}
interface CostTag {
  key: string;                         // agent-id, tenant-id, application-id, cost-centre, environment
  status: string;                      // 'active' | 'inactive' | 'not_seen' | 'unknown'
  source?: string | null;              // 'payer' | 'inferred' | 'none'
  what_to_do?: string | null;          // for a tag that is not active: what an operator can do, as a sentence
  active_since?: string | null;        // when the payer account activated the tag; null unless it says
  grouped?: boolean | null;            // false for the tag that is reported with its status only (environment)
}
interface CostAllocation {
  tag_key?: string | null;
  available?: boolean | null;          // false when the tag is not active: every figure is then null, which is not zero
  allocated_usd?: number | null;       // cost of the month that carries a value of the tag
  unallocated_usd?: number | null;     // cost that carries none
  not_read_usd?: number | null;        // cost in tag groups that were not read: in neither figure above; 0 when all were read
  coverage_pct?: number | null;        // allocated_usd as a share of the total; null when the total is not above zero
}
interface CostAgentRow {
  agent_tag: string;
  tenant_tag?: string | null;          // null: the cost carries no tenant-id
  account_alias?: string | null;
  agent_ref?: string | null;           // Agent.id of the one agent whose Runtime carries exactly these two tags in that account
  month_to_date_usd?: number | null;
  previous_month_usd?: number | null;
  folded?: boolean | null;             // true for the row that stands for the tagged cost beyond the rows that are kept
}
interface CostRow {
  value: string;
  month_to_date_usd?: number | null;
  previous_month_usd?: number | null;
  folded?: boolean | null;             // as on CostAgentRow
}
interface CostBudget {
  name: string;                        // agenticai-<environment>-<tenant>
  account_alias?: string | null;
  tenant_id?: string | null;
  environment?: string | null;
  state: string;                       // 'ok' | 'not_found' | 'not_permitted' | 'error'
  error_code?: string | null;
  limit_usd?: number | null;
  actual_usd?: number | null;
  forecast_usd?: number | null;
  used_pct?: number | null;            // actual_usd as a share of limit_usd
  filter_tag_key?: string | null;      // the tag key the budget filters on, when it filters on exactly one
  filter_tag_status?: string | null;   // the status of that tag, as CostTag.status; not read: note says what follows from it
  note?: string | null;                // a sentence to show: why there are no figures, or what a figure does not count
}
interface ResourceTagCoverage {
  runtimes_readable?: number | null;   // Runtimes a cell reader read, so that their tags are known
  runtimes_unreadable?: number | null; // Runtimes no cell reader read
  by_key?: Record<string, { tagged?: number | null; untagged?: number | null }> | null;
}
```

The wording is in `src/components/cost/costView.ts`, one function per part of the page, each
tested for every state. Three rules hold throughout:

- **A figure that is not known is never drawn as zero.** A `null` amount reads "Not
  available", with the reason beside it. Zero is an amount that was read, and is drawn as
  `$0.00`. An amount that is not zero and would round to zero reads "less than $0.01".
- **A word this build does not know reads "Not known"**, never "ok", "Read" or "Active".
- **The API's sentences are shown as sent** (`detail`, `what_to_do`, `note`, `lag_note`,
  `warnings`), closed with a full stop and with any account id masked. The front end's own
  sentences stand in only where the API sends none.

What the page shows:

- **The state.** `disabled`: "Billed cost is not collected in this deployment", then
  `detail`, then "There is no figure to show, and none is estimated. An operator switches
  the cost collector on when the portal is deployed (agenticai/portalCost), for the cells
  whose accounts granted it a cost reader role." `never_collected`: "No cost has been
  collected yet", then `detail` (or the front end's sentence, with `interval_hours` when it
  is sent). `snapshot_unreadable`: "The stored cost could not be read", then `detail`, then
  "Nothing is kept of a read that failed, so asking again reads the snapshot again." and a
  Retry button, the only one a state without figures offers. In these
  three states the explanation stands in place of every figure, and no tile, table or tab is
  drawn. What is still shown under it: the accounts without a cost reader, and the tags on
  the Runtimes. `stale`: the figures, under a warning with `detail` ("The last collection
  finished more than 24 hours ago, which is twice the collector's interval, so the figures
  can be out of date."). `ok`: the figures. Another word: the figures as sent, under a
  warning that says the state is not known to this portal.
- **Above the figures:** "Collected <collected_at>. The collector runs every <n> hours.",
  `lag_note`, what the amounts are ("Unblended cost in USD. Not counted: credit, refund and
  tax.", from `metric`, `currency` and `excludes`), and "The portal shows billed cost only
  from a snapshot that a scheduled collector reads from AWS Cost Explorer. Opening a page
  causes no AWS Cost Explorer request." Then `warnings`, each once. The API puts the
  sentence of a stale or unreadable snapshot among its warnings too; the page leaves out a
  warning that repeats `detail`. With `truncated: true` and no warning at all it adds one of
  its own.
- **Four figures.** "Month to date (<month>)" from `totals`, with how many accounts it is
  the sum of and the previous month; "Allocated to an agent", "Unallocated" and "Coverage"
  from `allocation.agent`. The last three read "Not available" with the reason when the
  `agent-id` tag is not an active cost allocation tag ("The agent-id tag is not an active
  cost allocation tag, so no cost is attributed by it."; for `not_seen` and `unknown` their
  own sentences). A split counts as available when `available` is `true` and `tags` does not
  list its tag as not active; an answer that says both is read as not available. Under
  "Unallocated", when `not_read_usd` is above zero: "A further <amount> is in tag groups
  that were not read, so it is not known whether it carries a value." Under "Coverage": that
  100 percent is not the target, because some charges cannot carry a tag and an account can
  host other workloads.
- **Cost allocation tags**, one row per entry of `tags`: the key, the status ("Active", "Not
  active", "Not seen by the payer account", "Not known"), how it is known (`source`), and
  what to do (`what_to_do`; for an active tag "Nothing: the tag is active."). With
  `active_since`: "Active since <day>." What that means for the figures is said by the API,
  among `warnings`, when the day is within the two months of the snapshot. With `grouped: false`: "No figure is grouped by this
  tag: only its status is reported.", unless `what_to_do` already says so.
- **Accounts**, one row per entry of `accounts`: alias and masked id, cells, the state in
  words with `detail` under it and when the account was read, and both months. An account
  whose state is not `ok` shows "Not available" for both months, whatever was sent. Then
  `accounts_without_cost_reader` as one sentence.
- **Cost by tag**, four tabs: by agent (`agent-id`), tenant (`tenant-id`), application
  (`application-id`) and cost centre (`cost-centre`), each with "Allocated <a>, unallocated
  <u>, coverage <c>." and its rows. The value of a tag is drawn as it was sent, also one of
  twelve digits: it is a label and not an account id, and two values that end in the same
  four digits must stay two rows a reader can tell apart. Only the account column of the
  split by agent is masked. A split that is not available shows "Not available."
  and the reason in place of a table, and lists no row even if rows were sent. A row of the
  split by agent links to the agent's Cost tab when `agent_ref` is set. A row with `folded:
  true` reads "Other: the tagged cost of the groups that are not listed" and links to no
  agent. Under the split by application: "The blueprint sets the application-id tag to the
  tenant id, so this split is usually the same as the split by tenant."
- **Budgets**, one row per entry of `budgets`. A budget that was read shows its limit, what
  was spent, the forecast and the share used, "It counts cost that carries the <key> tag."
  and `note`. A budget that is not a monthly one is sent as read with no figure: every
  amount reads "Not available", and `note` says its period. One that was not read shows "Not available" in every amount and says why:
  `note`, else the front end's sentence for the state. The portal creates and changes no
  budget, and the section says so.
- **Tags on the Runtimes**, from `resource_tag_coverage`: how many Runtimes were read, how
  many carry each tag, and that this is counted from the Runtimes and not from billing. It
  is drawn in every state, the three without figures included, and is left out only when
  the API sends no count at all.

## 51. `GET /cost/agents/{id}` returns `AgentCost` (new)

The billed cost of one agent, with the state that says what its figures mean. Like endpoint
50 it is read from the stored snapshot only. It follows the read scope like every read of
an agent: an agent the caller is not shown answers 404 with the body of an unknown id. The
figure is the cost that carries the two tags of the agent's Runtime (`tag`, `tenant_tag`) in
the Runtime's account. What the agent uses in another account is not in it; `basis` says so,
and the front end's own words for it say no more than that.

```ts
interface AgentCost {
  agent_id?: string | null;
  state: string;                       // 'ok' | 'no_spend' | 'disabled' | 'never_collected' | 'snapshot_unreadable' | 'no_runtime' | 'runtime_not_read' | 'no_cost_reader' | 'account_unreadable' | 'not_attributable' | 'untagged' | 'tag_not_active' | 'tag_status_unknown'
  detail?: string | null;              // what the answer rests on, as a sentence; always sent
  collected_at?: string | null;        // when the agent's account was read
  stale?: boolean | null;              // the figures are older than twice the collector's interval
  tag?: { key?: string | null; value?: string | null } | null;          // agent-id and its value on the agent's Runtime
  tenant_tag?: { key?: string | null; value?: string | null } | null;   // tenant-id and its value there
  month?: string | null;               // YYYY-MM
  previous_month?: string | null;
  month_to_date_usd?: number | null;   // null unless the state is 'ok'
  previous_month_usd?: number | null;
  daily?: { date: string; usd?: number | null }[] | null;   // the last 30 days, oldest first; empty without figures
  budget?: CostBudget | null;          // the budget of the agent's tenant in its environment
  basis?: string | null;               // what the figure covers, as a sentence
  lag_note?: string | null;
  tag_shared_with?: number | null;     // other Runtimes the caller reads with the same two tags there; not read: detail says it
}
```

- **Where.** The "Billed cost" card at the top of an agent's Cost tab, labelled "Billed (AWS
  Cost Explorer)", above the usage of endpoint 7, which is labelled "Usage (telemetry)". It
  is asked for every agent, also one in an account with no reader role.
- **`ok`** is the only state that shows amounts: "Month to date (<month>)" and "Previous
  month (<previous_month>)", then `detail` (which says, for example, that other Runtimes
  carry the same tags and that the figure is of all of them), `basis`, "Collected
  <collected_at>." with `lag_note`, the budget, and the daily amounts as a table behind
  "Daily cost of the last <n> days". With `stale: true`: "This figure is from a collection
  that is overdue: it is older than twice the collector's interval." `basis` and `lag_note`
  are shown with `ok` and with `no_spend`, where they say what "nothing" covers and that
  the cost of the last day may not have arrived; no other state shows them.
- **Every other state** shows the state in words and `detail` in place of the amounts, and
  no amount at all, whatever was sent:

  | `state` | Heading |
  |---|---|
  | `no_spend` | No billed cost for this agent |
  | `disabled` | Billed cost is not collected in this deployment |
  | `never_collected` | No cost has been collected yet |
  | `snapshot_unreadable` | The stored cost could not be read |
  | `no_runtime` | No Runtime whose cost could be shown |
  | `runtime_not_read` | The tags of the Runtime are not known |
  | `no_cost_reader` | No cost reader in this agent's account |
  | `account_unreadable` | This agent's cost could not be read from its account |
  | `not_attributable` | This agent's billed cost is not shown to you |
  | `untagged` | The Runtime carries no tag to attribute cost by |
  | `tag_not_active` | The tag is not an active cost allocation tag |
  | `tag_status_unknown` | Not known whether the tag is an active cost allocation tag |
  | another word | The state of the billed cost is not known |

  `no_spend` is an answer and not a gap: the tags are active and nothing was billed. It is
  said in words, with `basis` under it, and not drawn as `$0.00`. `not_attributable` is the
  answer in an account that tenants hold in different Regions when the tags of the Runtime
  do not say that the cost is of tenants the caller holds: a figure is of the whole
  account, so the API sends none and its sentence says why. It has two sentences for the
  one state, and the page tells them apart by nothing but the sentence, which it shows as
  sent: where the `tenant-id` tag names no tenant of the account that the caller holds, or
  the Runtime carries no such tag, "... The
  tenant-id tag of the Runtime names no tenant of that account that you hold, so the cost
  under its tags could be another tenant's. It is not shown to you."; and where the
  Runtime's own tags are why, "... The tags of the Runtime hold the tenant-id key in more
  than one spelling, so they name no tenant, and the cost under its tags could be another
  tenant's. It is not shown to you." The line about the tags (below) follows either
  sentence, with the value the API sends under the key `tenant-id`.
- **The tags.** When neither `detail` nor `basis` names them, the card adds "Its Runtime
  carries agent-id=<value> and tenant-id=<value>.", with the values as they were sent. An
  account id inside a sentence of the API is masked, and so is any other number of twelve
  digits there, which the page cannot tell from one.
- **The budget** is the cell's, not the agent's, and is worded so: "Budget of this agent's
  cell (<name>): <actual> of <limit> spent (<used>). Forecast for the month: <forecast>.",
  then what it counts and `note`; or, for a budget that was not read, why.
- **Failures.** A 404 for the route hides the card (an API without billed cost). Any other
  failure, a 404 that names the agent included, shows "Couldn't load the billed cost" with
  the sentence and Retry in place of the card. The usage below it is not affected.

## Governed registration and approval (only with `features.governedActions: true`)

The endpoints, bodies, status codes and rules are defined by the back end in
[`../api/ACTIONS_CONTRACT.md`](../api/ACTIONS_CONTRACT.md). This section lists exactly what the
front end calls and reads. The client is `src/actions/registrationsClient.ts`, the only module
that issues a write; it is loaded only when the flag is on.

| # | Method | Path | Body | Response |
|---|--------|------|------|----------|
| 24 | GET | `/registrations` | query `status?` | `Registration[]` |
| 25 | GET | `/registrations/{record_id}` | none | `RegistrationDetail` |
| 26 | GET | `/registrations/{record_id}/history` | none | `RegistrationHistory` |
| 27 | POST | `/registrations` | `RegistrationInput` | `ActionResult` |
| 28 | PUT | `/registrations/{record_id}` | `RegistrationInput` | `ActionResult` |
| 29 | POST | `/registrations/{record_id}/submit` | none | `ActionResult` |
| 30 | DELETE | `/registrations/{record_id}` | none | `ActionResult` |
| 31 | POST | `/registrations/{record_id}/approve` | `{ reason, document_sha256 }` | `ActionResult` |
| 32 | POST | `/registrations/{record_id}/reject` | `{ reason, document_sha256 }` | `ActionResult` |
| 39 | POST | `/registrations/{record_id}/retire` | `{ reason }` | `ActionResult` |
| 40 | POST | `/registrations/{record_id}/review` | `{ reason, next_review_by }` | `ActionResult` |

Which screen calls what:

| Screen | Endpoints |
|--------|-----------|
| Registrations (list) | 24 with `status` when a filter is chosen |
| Register agent (new) | 23 (tools to choose from), 42 (golden paths to choose from), 3 when opened from a discovered agent, then 27 |
| Edit registration | 25, 23, 42, then 28 |
| Registration (record page) | 25, 26; then 29, 30, 31, 32, 39 or 40 on the matching action |
| Agent page of a registered agent (the Registration panel) | 25; then 39 or 40, and 25 again |
| Approvals | 24 with `status=PENDING_APPROVAL`, then 25 once per pending record |

What the front end reads and sends:

```ts
interface Registration {
  record_id: string;
  name: string;                    // shown when agent_id is absent
  status: string;                  // registry status; an unknown value is shown as recorded. DEPRECATED is shown as "Retired"
  lifecycle_state?: string;        // not displayed: the label comes from status
  status_reason?: string | null;   // shown as the decision when decision_reason is absent, and as the reason of a retirement
  record_version?: string | null;
  tenant_id?: string | null;
  agent_id?: string | null;
  environment?: string | null;
  document: RegistrationDocument;  // snake_case keys; see ACTIONS_CONTRACT.md
  document_sha256: string;         // sent back with a decision
  created_at?: string | null;
  updated_at?: string | null;
}

interface RegistrationDetail extends Registration {
  created_by_label?: string | null;
  submitted_by_label?: string | null;
  submitted_at?: string | null;
  submitted_by_me?: boolean;       // true hides Approve and Reject and explains why
  decision?: string | null;        // not displayed
  decided_by_label?: string | null;
  decided_at?: string | null;
  decision_reason?: string | null;
  previous_approved?: RegistrationDocument | null;   // the document at the latest approval made through the portal; null when there was none
  last_reviewed_at?: string | null;    // "Last reviewed": the latest review or approval (every approval records a review date)
  last_reviewed_by?: string | null;
  effective_review_by?: string | null; // "Review due"; falls back to document.review_by
}

interface RegistrationHistory {
  record_id: string;
  events_truncated?: boolean;      // true: the API listed the newest events only
  events: {
    event_id: string; request_id: string; at: string;
    phase: 'intent' | 'result'; action: string; outcome: 'allowed' | 'denied' | 'failed' | 'unchanged';
    reason: string; actor_label: string; actor_role?: string | null;
    status_before?: string | null; status_after?: string | null;
    next_review_by?: string | null;  // shown under the action of a review and of an approval (every approval records a review date)
    attested_at?: string | null;     // not displayed
    detail?: string | null;          // not displayed
  }[];
}

interface ActionResult {
  action: string;
  outcome: string;                 // 'unchanged': the retire of a record that was already retired
  reason: string;                  // shown after a retire: the server's sentence about what retirement means
  request_id: string;              // shown as the reference when audit_complete is false
  registration: Registration | null;
  audit_complete: boolean;         // false is shown as a warning
}
```

- **Form fields** (the document's properties): tenant, agent id, environment, owner group,
  sponsor, review date (`review_by`, a date input limited to 366 days ahead in UTC, which the
  form also checks before sending; a past date is allowed), contact, business purpose, risk class, data classification, cost centre, application id,
  framework, golden path name and version, runtime ARN, tool gateway ARN, subscribed tool ids,
  record version. Other properties of an existing document (`memory_id`, `policy_engine_arn`,
  `policy_engine_mode`, `source_revision`, `evaluation`) are sent back unchanged on an update.
- **Golden path.** With a catalog (endpoint 42 answered with at least one path) the name and
  the version are two selects: "None declared", each path of the catalog, and "Other (not in
  the catalog)", which keeps free text. A record that names a path or a version the catalog
  does not list opens with "Other" and its value in the text input, so it stays editable and
  is not rewritten. Every listed version can be chosen, also one whose support has ended: the
  form records what is deployed. Without a catalog the two fields are text inputs, as before;
  a read that failed for another reason than a 404 is said under the name. What is sent is
  unchanged: `golden_path: { name, version }`, both or neither.
- **Started from the onboarding intake.** "Start the registration" on the Onboard an agent
  page opens the new-registration form with the intake's answers (tenant, agent id, owner
  group, cost centre, business purpose, risk class, data classification, golden path name and
  version, framework) carried in the router state, not in the address and not through the API.
  Only those fields are read, only as text, and the form validates them like anything typed
  by hand. Nothing is saved until the draft is saved.
- **Request body** of 27 and 28: the flat `RegistrationInput`, snake_case, without
  `schema_version`. An empty optional field is omitted, never sent as an empty string. On an
  update `record_version` is omitted unless the user raised it.
- **Client-side validation** copies the enums, patterns, lengths and required fields of
  `packages/agent-registry/schemas/agent-governance-1.0.json`. A test reads that file and fails
  if the copy drifts. The server's answer always wins.
- **Locked inputs:** tenant, agent id and environment on any existing record; runtime ARN, tool
  gateway ARN, subscribed tools, risk class and data classification on an `APPROVED` record,
  with the explanation that changing them needs a new registration.
- **Controls offered:** Edit on `DRAFT`, `PENDING_APPROVAL`, `REJECTED`, `APPROVED` (with a
  warning that saving returns the record to Draft); Submit on `DRAFT`; Delete on anything except
  `APPROVED` (so also on a retired record); Approve and Reject on `PENDING_APPROVAL` when
  `can_approve` is true and `submitted_by_me` is not true. Nothing is offered on a record whose
  tenant is outside a restricted `registration_tenants`. Review and retirement are described
  below.
- **History:** one row per action, taken from the `result` events. An `intent` with no `result`
  of the same request and the same action is kept and marked "No result recorded". A 404 is
  shown as "no history". When `events_truncated` is true a line under the table reads "Only the
  newest entries are listed. Older entries exist and are not shown here.".
- **Errors:** a 422 is a list of `{ loc, msg, type }` and is mapped to form fields by the name
  after `"body"` in `loc` (`risk_class`, or `golden_path` then `name`); an item that names no
  form field is shown above the form (for example `policy_engine_arn`, which the form carries
  through unchanged and has no field for, when it begins with another partition than its
  cell's; the same refusal for `runtime_arn` or `gateway_arn` is shown at that field); 403 is
  shown as "You do not hold the authority for this action" with `detail`; 409 as a state
  conflict with `detail` and a Refresh
  button (this also covers the second or so a record spends in `CREATING` or `UPDATING`); 503
  as "Nothing was changed", with an invitation to try again. `hint` and `request_id` are shown
  when present. `request_id` is shown as "Reference:" and nothing more: the API keeps a refusal
  in the history only when the caller has a part in the record or the runtime, and in its log
  otherwise, and the page does not know which.

**Diff.** When `previous_approved` is present, the record page shows the fields that differ
between it and `document`. `record_version` is left out, since the server raises it on every
update. An optional field that was not sent again is shown as "Removed". When
`previous_approved` is null (a record never approved through the portal) no diff is shown. On
an unchanged `APPROVED` record the two are equal and the section is hidden; on a
`PENDING_APPROVAL` record with no differences it says so.

### After approval: review and retirement (endpoints 39 and 40)

Both are in `src/actions/registrationsClient.ts` and are offered on the registration page and,
for a registered agent, in a "Registration" panel on the agent page (a registered agent's `id`
is its `record_id`). They use the approver authority: `can_approve` and a `registration_tenants`
that holds the record's tenant or `"*"`. Retire has no two-person rule. A review cannot be
confirmed by the registration's submitter (`submitted_by_me`), and only once in 24 hours.

Read from `RegistrationDetail` (endpoint 25): `status`, `status_reason`, `effective_review_by`,
`last_reviewed_at`, `last_reviewed_by`, and `document.review_by` as the fallback date.

- **Status wording.** `DEPRECATED` is shown as "Retired" everywhere (registration status,
  agent `lifecycle_state: "deprecated"`, filters, history). The word "Deprecated" is not used.
- **The document's own review date.** The "Governance document" section shows `document.review_by`
  under "Review by", and "Not set" when the document names none. It does not say that the
  registration has no review date: every approval records one, and the date in force is the
  one under "Review due".
- **Periodic review**, on an `APPROVED` registration: "Review due" (`effective_review_by`,
  else `document.review_by`), "Review overdue" when that date is before today in UTC, and "Last
  reviewed" (`last_reviewed_at` by `last_reviewed_by`, else "Not reviewed yet"). "Confirm
  review" opens a form with the next review date and a reason. The date input is limited to
  tomorrow through today plus 366 days, counted in UTC, and defaults to today plus 180 days. The
  form checks the same rules as the server before sending. A 422 whose `loc` names
  `next_review_by` or `reason` is shown at that field (for example `REV-04-N`); 403 and 409 are
  shown with `detail` and `request_id`. After a 200 endpoint 25 and the history are read again.
- **When a review would be refused** "Confirm review" is shown disabled with the reason beside
  it, not hidden and not a button that fails on click. For the submitter (`submitted_by_me`
  true, `REV-05-N`): "You submitted this registration, so you cannot confirm its review.
  Another approver must." Right after a review made on the page (`REV-06-N`): "Its review was
  confirmed just now. Another one can be recorded after 24 hours." The page keeps that only
  until it is left: `last_reviewed_at` does not say whether the latest attestation was a
  review or an approval, so after a reload the button is enabled and the server's refusal is
  shown if it is used too early.
- **Retire**, on every registration that is not `DEPRECATED`: a destructive button. The
  confirmation says "Retiring is permanent: the registration cannot be approved, changed or
  submitted again. To bring the agent back, register it again." and "The runtime keeps running
  until its pipeline removes it. Retiring removes nothing that is deployed." The button is
  disabled until a reason is entered. After a 200 with `outcome: "allowed"` the page shows
  `reason` as sent (the server's sentence); with `outcome: "unchanged"` it shows "The
  registration was already retired. Nothing was changed."
- **A retired registration** shows a "Retired" panel that says why nothing can be done, with
  `status_reason`, and offers no approve, reject, edit, submit, review or retire. Delete is
  still offered to a registrar.
- **History** (endpoint 26): `retire` is labelled "Retire" and `review` "Confirm review". An
  event's `next_review_by` is shown under the action ("Next review by 2027-05-27"), for a
  review and for an approval. Every approval records a review date: the one the document
  names, or the approval date plus 366 days when it names a later one or none. The page reads
  the date from the API and does not compute it. A refusal of the same person by the same
  rule is listed once while the record stays as it is, however often it was repeated, and so
  is the `unchanged` result of a retirement asked for again; each answer still carries its
  own `request_id`, which the page shows as the reference.
- **One more read after an action.** What an action changes elsewhere on the agent (its risk
  and reasons, `obligations_closed`) is assessed by the API only once its cache of the agent
  has expired. After a review, a retirement, a contain or a release made on the agent page,
  the page therefore reads endpoint 3 once more, 35 seconds later. That read is silent: if it
  fails nothing changes on screen. The fields the action settled keep being shown as verified;
  of the flags only those the action settled are overridden, the others follow the API.
- **On the agent page** the review date, "Last reviewed" and the lifecycle come from endpoint 3
  (`review_by`, `last_reviewed_at`, `last_reviewed_by`, `lifecycle_state`), which the API serves
  from a short cache. After a review or a retirement made on that page, endpoint 25 is read
  again (the API reads a registration fresh) and the header and the ownership card show its
  facts until the page is left: `effective_review_by`, `last_reviewed_at`, `last_reviewed_by`
  as recorded, "Review overdue" by the same rule as the API, and "Retired". The page does not
  put the caller's display name there, because the API records a person by an identifier they
  cannot change. If that read fails, the page shows the date it sent and names no reviewer.
  After a refusal on that page endpoint 25 is read again as well.
- With the feature off none of this is offered, endpoint 25 is not called, and the agent page
  shows "Review by" and "Last reviewed" read-only.

## Containment (only with `features.governedActions: true`)

Defined by the back end in [`../api/CONTAINMENT_CONTRACT.md`](../api/CONTAINMENT_CONTRACT.md).
The client is `src/actions/containmentClient.ts`, loaded only when the flag is on. With the flag
off the agent page has no Containment tab and none of these endpoints is called; the
"Contained" badge is still shown, because it comes from `flags.contained` on endpoint 2.

| # | Method | Path | Body | Response |
|---|--------|------|------|----------|
| 33 | GET | `/agents/{id}/containment` | none | `ContainmentView` |
| 34 | POST | `/agents/{id}/containment/contain` | `{ reason, runtime_arn? }` | `ContainmentResult` |
| 35 | POST | `/agents/{id}/containment/release` | `{ reason, runtime_arn? }` | `ContainmentResult` |

What the front end reads:

```ts
interface ContainmentView {
  agent_id: string;
  state: string;                    // 'contained' | 'not_contained' | 'unknown'; anything else is treated as unknown
  runtime_arn?: string | null;      // null: "No runtime to contain"; otherwise not displayed
  enabled?: boolean;                // false: no action is offered, with the reason
  detail?: string | null;           // why the state is unknown; with a known state, a note shown as sent (see below)
  contained_by_label?: string | null;   // incident record: sent only to a role that can contain or release
  contained_at?: string | null;     // sent to every role
  reason?: string | null;           // incident record
  contained_by_me?: boolean;        // true: Release is not offered, with the reason
  partial?: boolean;                // true: says not every session was stopped, until quiet_at is set or the reason is sessions_left
  enforcement_delay_seconds?: number | null;   // contain: "within about 90 seconds"; 90 when absent
  release_delay_seconds?: number | null;       // release: "for about 5 minutes"; 300 when absent
  sweeps?: { scheduled?: number | null; done?: number | null } | null;   // "Background sweeps: 1 of 2 done."
  quiet_at?: string | null;         // "No running session since <time>."
  events?: AuditEvent[] | null;     // incident record: one row per action and per background sweep
  events_truncated?: boolean;       // true: a line under the history says that older entries are not listed
  repeat_reason?: string | null;    // why containing again is worth it; set: "Stop remaining sessions" is offered. See below
  repeat_detail?: string | null;    // the reason as a sentence, shown as sent in the state card, to every role
  repeat_after_seconds?: number | null;   // with a reason: the button is disabled for this long. Ignored without a reason
  shared_account?: boolean;         // true: several tenants share the agent's account and Region; see "Shared account"
  tenant_tag_guard?: string | null; // with shared_account: 'verified' | 'not_found' | 'unknown'; null and any other word read as unknown
}
interface ContainmentResult {
  action: string; outcome: string;  // outcome 'unchanged': see below
  request_id: string;
  state: string;                    // the headline claims containment or release only when this confirms it
  steps?: { id: string; label: string; status: string; detail?: string | null }[] | null;   // listed with status in words
                                    // id 'background' with status 'scheduled' or 'failed': the sweeps a contain leaves behind
  sessions?: {
    discovery: string;              // 'ok' | 'ok; <what was incomplete>' | why nothing was listed or stopped
    sources?: { spans?: number; log_streams?: number } | null;   // only the sources that are present are named
    found?: number; stopped?: number; not_active?: number; failed?: number; not_attempted?: number;
    stop_errors?: string[] | null;
  } | null;
  policy_deleted?: boolean; other_statements_kept?: number; denied_actions?: string[] | null;   // not displayed: the steps say it
  replaced_foreign_statement?: boolean;   // not displayed: the policy step says it
  partial?: boolean;
  enforcement_delay_seconds?: number | null;
  sweeps_scheduled_in_seconds?: number[] | null;   // not displayed: the 'background' step says it
  retry_after_seconds?: number | null;   // contain, 'unchanged': it came too soon and did nothing; see "Stop remaining sessions"
  sweeps_wanted?: number;           // not displayed
  audit_complete?: boolean;         // false is shown as a warning with request_id
}
```

- **Who is offered what** (from `/users/me`): Contain when `can_contain` is true and the state
  is `not_contained`; Release when `can_release` is true, the state is `contained` and
  `contained_by_me` is not true. When `contained_by_me` is true and the caller holds
  `can_release`, Release is shown as a disabled button with "You contained this agent. A
  different person must release it." beside it. Nothing is offered when `enabled` is false or
  the state is unknown. Each case that is not offered says why. The tenant rule is not
  anticipated (the tenant is decided by where the runtime runs): a caller who holds the role
  but not the agent's tenant is offered the action and shown the server's refusal (`CON-04-N`,
  `CON-05-N`). The refusal is shown as sent, whole, under "You do not hold the authority for
  this action". `CON-05-N` can say a cause before the rule: for a Runtime whose tags hold
  the `tenant-id` key in more than one spelling it reads "the Runtime's tags hold the
  tenant-id key in more than one spelling, so they name no tenant; an agent whose tenant
  cannot be determined can be acted on only by the platform role (CON-05-N)". The front end
  reads no rule out of the sentence and has no wording of its own for the rule or the cause,
  so the sentence without a cause, and one with another cause, are shown the same way.
- **Shared account.** When `shared_account` is `true` (only the boolean counts), one line
  under the state card says, to every role: "Several tenants share this agent's account, so
  the tenant-id tag on its Runtime decides which tenant it belongs to, and with that who may
  contain and release it." followed by what was found of the guard: `verified` "The
  tenant-tag guard was found on this account."; `not_found` "The tenant-tag guard was not
  found in a form that binds this account, so the portal saw nothing that keeps a principal
  of another tenant from changing that tag."; `unknown`, null and any other word "Whether a
  tenant-tag guard protects that tag on this account could not be checked." The line is
  information only:
  what is offered, to whom, is decided exactly as without it, and the front end's rules for
  the offers never read the two fields. It stays on screen while the card holds what an
  action verified. Without the field (an older API) nothing is shown.
- **No reader role** (`Agent.reader_status: "none"`): the tab reads "Not readable. The portal
  has no role in this agent's account, so it cannot read its state or contain it." and calls
  nothing.
- **Unknown state.** The state card shows `detail` followed by "Whether the agent can be invoked
  is therefore not known." It is never shown as "Not contained". When `runtime_arn` is null the
  card reads "No runtime to contain" with `detail`. Under an unknown state the note reads "No
  action is offered while the containment state cannot be read." also when `enabled` is false
  (a registration that names its runtime by another spelling of its ARN): the note about the
  cell not having given the portal the authority is kept for a state that was read.
- **`detail` with a known state** is shown under the state, as sent: with `not_contained`, that
  a statement carrying the portal's identifier is in the policy and is not the one the portal
  writes, so it may or may not deny invocation (Contain is still offered, and replaces it);
  with `contained`, that who contained the agent could not be established. In the second case
  the page does not also say that the agent was contained by other means.
- **Confirmation.** Before sending, the page names the agent with its tenant and account, lists
  what will happen ("New invocations of this agent are denied. An occasional call can still get
  through for about 90 seconds.", from the view's `enforcement_delay_seconds`; running sessions
  are stopped; nothing is deleted; it is reversible by a different person) and requires a
  reason: the button is disabled until one is entered, for release as well. For a release it
  says "The agent can be invoked again. Some calls can still be refused for about 5 minutes
  while the change spreads.", from the view's `release_delay_seconds`. When the view carries
  no release delay the page uses 300 seconds, the measured value, and not the contain delay,
  which would promise a faster release than the service gives.
- **State card.** A contained agent reads "Contained" and "Invocations of this agent are
  denied. Nothing was deleted, and it can be released.". An agent that is not contained reads
  "Not contained" and "Invocations of this agent are not denied by the portal.". That is what
  the portal knows: its own statement is not in the policy. The page does not say that the
  agent can be invoked, because a statement in another shape, or one written by other means,
  may deny invocation.
- **Delays in words.** A delay below two minutes is given in seconds and a longer one in
  minutes. After an action the headline uses the result's `enforcement_delay_seconds`:
  "Contained. Invocations are blocked within about 90 seconds." and "Released. Some calls can
  still be refused for about 5 minutes." The page never says "now" and shows no spinner that
  waits for enforcement.
- **Recorded reasons** (`reason` on the view and on events) are shown in two parts: the text
  before the first " [" as the reason, and the bracketed text under it, smaller, without the
  brackets.
- **`runtime_arn`** is sent, from `Agent.agent_arn`, only for an agent with no registration:
  `Agent.registration` is `discovered` (or, when that field is absent, `governance` is null).
- **Partial results.** A result is shown as partial when `partial` is true, when a step's
  status is anything other than `done`, `unchanged`, `skipped` or `scheduled`, or when
  `sessions` reports a failure, sessions that were not attempted, or a `discovery` other than
  `ok`. The headline names what did not complete: "not every running session was stopped"
  (the `sessions` step or the counts), "the background sweeps could not all be scheduled" (the
  `background` step), or both. The steps are always listed with their `detail` sentences. The
  page writes its own sentence about the sessions (counts, where they were found, the stop
  errors, what was incomplete) only when the `sessions` step carries no `detail`.
- **`outcome: "unchanged"`.** For a contain: "The agent was already contained. Its policy was
  not changed." It does not say that nothing happened, because a repeated contain still stops
  the sessions it finds. For a release: "This agent was not contained by the portal. Nothing
  was changed." The API's step under it says what it found, for example that a statement with
  the portal's identifier is there in another shape.
  For the contain sent again by "Stop remaining sessions": "Sessions swept again.", followed
  by what did not complete when something did not.
- **Background sweeps.** A contain can leave sweeps on a queue that run after the request, for
  up to 15 minutes. The state card of a contained agent shows "Background sweeps: `done` of
  `scheduled` done." when `sweeps.scheduled` is above zero. Under it, a role that is sent the
  events sees each sweep of this containment (the `sweep` events at or after `contained_at`,
  oldest first) on one line: "Sweep 2, <time>: 3 checked, 0 stopped, 3 already ended, 0
  failed. Complete." from `sweep`, `at`, `sessions_found`, `sessions_stopped`,
  `sessions_not_active`, `sessions_failed` and `outcome` (`allowed` "Complete", `failed`
  "Incomplete", `skipped` "Skipped"). `sessions_found` is worded "checked": a sweep tries
  every session of the last eight hours, ended or not. While `done` is below `scheduled`
  the tab reads endpoint 33 again every 20 seconds (at most 120 times, and not while the page
  is hidden) and says so. Such a read uses GET only; one that fails changes nothing on screen
  and is tried again. If it finds a different `state` (someone released the agent), the tab
  and the page header follow it. The header is not told while the card holds what an action
  on this page verified (see "The state card follows what the action verified"): a read made
  during that hold can still return the state from before, and the header would keep it. A
  differing read is handed to the header once the hold is over and the card shows it as
  differing. Without sweeps (`scheduled` 0) the card says nothing about them and nothing is
  read again.
- **Quiet.** Once `quiet_at` is set the card reads "No running session since <time>. Every
  session the portal could find has ended or was stopped." and the partial warning is no
  longer shown, because `quiet_at` is the later and stronger statement.
- **Why sessions may be left: the API's reason.** The API works out, for every role and from
  the history it reads, whether containing again is worth it, and sends one word in
  `repeat_reason` with its sentence in `repeat_detail`: `result_missing`,
  `no_background_sweeps`, `sweeps_missing`, `sweep_failed`, `sweep_not_reported`,
  `sessions_left` or `not_confirmed_quiet`. The three fields `repeat_reason`, `repeat_detail`
  and `repeat_after_seconds` are always sent, and are null when the agent is not contained by
  the portal, when `enabled` is false, or when there is nothing to say. With the three fields
  sent the page has no rule of its own any more: it applies no clock to the sweeps, reads no
  event for this, and does not count on `partial`, `quiet_at` or the sweep counts to decide
  (for an API that sends none of the three, see "An API that does not send the reason"). When
  `repeat_reason` is
  set the state card shows `repeat_detail` as sent, in amber, followed by "Invocations are
  denied all the same, including on a session that is still running." (that sentence is not
  repeated when the partial warning, which ends with it, is on the card). Every role reads
  the line, also a role that is not sent the events. A reason with no sentence reads
  "Sessions of this agent may still be running.". A word the page does not know is still a
  reason. For `sessions_left` the page's own partial warning is left out, because the API's
  sentence says the same.
- **Quiet, and then a sweep that failed or never reported.** `quiet_at` is the first time the
  agent was known to be quiet (normally sweep 2) and the API keeps it for the whole
  containment. The sweep after it is there for a session that started late. When
  `repeat_reason` is `sweep_failed` or `sweep_not_reported`, "No running session since"
  would say more than is known, so the card reads instead "A background sweep at <time> left
  no session running." with the API's sentence under the sweeps. Any other reason, or none,
  leaves the quiet line as it is.
- **Stop remaining sessions.** The API's remedy for sessions that may be left is to contain
  again. The tab shows "Stop remaining sessions" to a caller with `can_contain`, on a
  contained agent with `enabled` not false, when `repeat_reason` is set, and in no other
  case when the API sends the three fields. That includes a contain whose sweeps could not be scheduled (`sweeps_missing`) and a
  portal with no sweep queue (`no_background_sweeps`), also after a reload and for another
  person. It sends endpoint 34 with a reason, through a confirmation that says the agent
  stays contained, that its policy is not changed, and that who may release it does not
  change; it adds "Background sweeps are scheduled again." when `sweeps.scheduled` is above
  zero or the reason is `sweeps_missing`. It is shown to the person who contained the agent
  as well.
- **The button waits for as long as the API says.** With a reason set,
  `repeat_after_seconds` is how long a contain would still do nothing more (the rule the
  containment function applies). For that long the button is shown disabled with "Sessions
  can be swept again in about N minutes." beside it (seconds below two minutes), not hidden
  and not a button that fails on click. The front end stamps each view with the browser's
  clock when it arrives (`received_at_ms`, a field the API does not send and that is
  ignored if it does) and counts the wait down as elapsed browser time; it never compares
  the browser's clock with a time the server sent. The note is recounted every 15 seconds
  and is not a live region. One second after the wait ends the tab reads endpoint 33 again
  quietly, so the button comes back on the API's word. `repeat_after_seconds` without a
  reason (right after a clean contain) is ignored. The confirmation no longer warns of a
  contain that can come too soon, because it cannot be opened while a wait holds.
- **A contain that came too soon** (the answer carries `retry_after_seconds`): the headline
  reads "The agent was already contained. Nothing more was done.", the steps are listed with
  the API's sentence as sent (that the background sweeps are still running, or that they ran
  less than about 15 minutes ago, and when to ask again), and `sessions: null` is not read as
  a failure. This can still happen when the view and the containment function read different
  ranges of a long history. The button then waits for the larger of the view's
  `repeat_after_seconds` and the answer's `retry_after_seconds`, each counted down from when
  it arrived. The answer's figure is kept in the page only. The request leaves one `result`
  row in the history for each person who asks ("Contain", "No change"), with no intent
  before it.
- **An API that does not send the reason** (none of `repeat_reason`, `repeat_detail` and
  `repeat_after_seconds` is in the view, which only an older API does; one of them sent as
  null counts as sent). The web and the API ship in one stage, so this is a deployment window
  or a rollback of the API alone, and the page keeps one remedy for it, with no clock and no
  event read: "Stop remaining sessions" is offered to a caller with `can_contain`, on a
  contained agent with `enabled` not false, when `partial` is true and `quiet_at` is null.
  The partial warning is then on the card, and the button is enabled; a contain that comes
  too soon is answered with `retry_after_seconds` and the button waits for that. In every
  other case of such an API the button is not offered, and the same caller reads: "The API
  did not say whether sessions of this agent may still be running, so stopping the remaining
  sessions is not offered on this page." That sentence is never shown beside the button. The
  partial warning and the quiet line are shown from `partial` and `quiet_at` as before. A
  role without `can_contain` is offered nothing and reads no such sentence.
- **The incident record follows the caller's role.** The API sends `contained_by_label`,
  `reason` and `events` only to a role that can contain or release. A caller who holds neither
  `can_contain` nor `can_release`, and was sent none of them, sees "Contained since
  `contained_at`." and, under History, one muted line: "Who contained this agent, why, and the
  history are shown to the security, platform and SRE roles." No table and no "not recorded"
  is shown to them. The state, `partial`, the sweeps and `quiet_at` are shown
  to every role.
- **History rows.** One row per `result` event, and one for an `intent` that has no `result`
  of the same request and the same action. A background sweep (`action: "sweep"`) carries the
  request id of its contain and is a row of its own, labelled "Background sweep", with its
  actor as recorded ("Agent Factory Portal (background sweep)", role `system`). A sweep is not
  a person's decision, so its row is quieter: smaller, muted, and its outcome in words
  ("Complete", "Incomplete", "Skipped") instead of a coloured chip.
- **Errors.** 403, 409 and 503 as for registrations. 502 is shown as "The action failed
  part-way" with `detail`, the `steps` of the error body and `request_id`, and the state is
  read again.
- After every action, successful or not, endpoint 33 and the agent (endpoint 3) are read again.
- **The state card follows what the action verified.** The read that follows an action can be
  slow, can fail, or can still return the state from before. After a contain or release that
  succeeded with `state` `contained` or `not_contained`, the card, the offers and the watch
  on the sweeps therefore follow that result until a read made after the action says the
  same: "Contained" at once, never "Not contained" beside a result that says "Contained".
  Meanwhile the card says "As verified by your action at <time>. The state is being read
  again." and shows only what the result carries (the state, how many sweeps were scheduled
  and, for a contain that began the containment, that the caller contained it and whether
  sessions were left); who, when, why, `quiet_at` and the reason come with the read. A
  contain of an agent that was already contained ("Stop remaining sessions", or an answer
  with `outcome: "unchanged"`) began nothing, so it does not make the caller the holder:
  `contained_by_me` and `partial` stay as they were on the view that already said contained,
  and without such a view an `unchanged` contain claims no holder. Release is therefore not
  shown as blocked ("You contained this agent. A different person must release it.") to a
  different person who only swept the sessions again. While a read fails, is `unknown` or says the opposite,
  the tab reads endpoint 33 again after 2, 4, 8 and 16 seconds, one read after the other
  (GET only). The first read that agrees ends it, and from then on the card follows the
  reads alone. If none returned a state the card keeps what the action verified and says
  "The state could not be read again since your action. What is shown is what the action
  verified.", with the read's error and a Retry button; the result of the action stays on
  screen. If the last of them still says the opposite, the card follows the read and says
  "This state was read after your action and differs from what the action verified. The
  history shows what was done since.", and the page header follows it too. So for about 30
  seconds the card prefers the action over a newer read that says the opposite, which is
  also what it shows if another person reversed the action in that time. An action that
  failed verifies nothing: the card shows what is read.
- **The flag can lag.** `flags.contained` is served from the API's short cache, so the agent read
  right after an action can still carry the old value. On the agent page the "Contained" badge in
  the header therefore follows the `state` the action verified, until the page is left. The
  agents list, the fleet page and the other places that show the badge read `flags.contained`
  and can lag by the cache lifetime.

## Release approval (only with `features.governedActions` and `features.releaseApproval`)

A Workload pipeline stops before production at a manual approval. With release approval, the
Release evidence of an agent (its tab on the agent page, and the Release evidence page) shows
the approval that waits with the evidence beside it, and a person to whom the decision is
open approves or rejects it. The rules are the API's (`../api/portal_api/release.py`); this
section lists what the front end reads and sends. The client is
`src/actions/releaseClient.ts`, loaded only when `features.governedActions` is on and the
answer of endpoint 8 carries something of a release approval. The portal deploys nothing:
an approval lets the pipeline go on, a rejection fails the execution at the approval.

A pipeline can also be paused at a manual approval that is not its production approval: a
hand-off before a stage, or the review of a change set. The front end decides none of those
and sends nothing about them. When the API says that the pipeline is paused at one
(`release_approval.state: 'paused_elsewhere'`), the panel says so with the stage and the
step, and draws no button: that step is answered in the pipeline.

One kind of pipeline takes no approval through the portal: a Workload pipeline with the
managed runtime canary, whose canary takes the production approval only from the approver
the pipeline names, with the release receipt as the approval's summary. An approval given
through the portal would fail that execution. The API tells such a pipeline by its
declaration and says so in `approve_refusal`, with the rule's id `REL-05-N` at the end of
the sentence. The state stays `waiting`, the evidence is shown as for any pipeline, and no
field was added. The panel then draws Approve disabled with the API's sentence, keeps
Reject where the API offers it, says what a rejection is there, and sends nobody to AWS
CodePipeline to approve.

| # | Method | Path | Body | Response |
|---|--------|------|------|----------|
| 52 | POST | `/agents/{cell agent id}/release/approve` | `ReleaseDecisionInput` | `ReleaseDecisionResult` |
| 53 | POST | `/agents/{cell agent id}/release/reject` | `ReleaseDecisionInput` | `ReleaseDecisionResult` |

The id in the path is **`pending_approval.cell.agent_id`**: the Workstream's agent id as the
cell's configuration has it. It is not the `id` of the agent in `/agents`, which is the id the
read (endpoint 8) is asked with.

What the front end reads with endpoint 8, and what it sends:

```ts
interface PendingApproval {
  execution_id: string;              // the pipeline execution that waits; sent back with a decision
  stage?: string | null;             // shown with the action: "ProdGatewayApproval in stage Prod"
  action?: string | null;
  waiting_since?: string | null;     // "since <time>"; null, absent or no time: "When it began to wait is not known."; also held against decided_at of a decision sent from the page (below)
  pipeline_name?: string | null;     // shown; "this agent's Workload pipeline" when absent
  cell?: ReleaseCell | null;         // what a decision is addressed to; without it no decision is offered
  deployed_before?: string[] | null; // what this execution deployed before the approval: the API's sentences, shown as sent; [] none; null not known
}
interface ReleaseCell {
  tenant_id: string;                 // sent in the body of a decision
  agent_id: string;                  // the id in the path of a decision
  environment: string;               // sent in the body of a decision
}
interface ReleaseEvidence {
  agent_id?: string | null;          // shown only when agent_name is absent
  agent_name?: string | null;
  cell?: ReleaseCell | null;         // "Workstream cell ws1/orders-assistant (prod)"
  pipeline_name?: string | null;     // not displayed here: the header names what waits, from pending_approval
  execution_id?: string | null;      // not displayed here
  stage?: string | null;             // not displayed here
  action?: string | null;            // not displayed here
  waiting_since?: string | null;     // not displayed here
  source_revision?: string | null;   // null: "Not known: the execution is not among the newest executions the portal lists."
  source_summary?: string | null;
  evaluation_gate?: ReleaseGate | null;
  registration?: ReleaseRegistration | null;
  risk_level?: string | null;        // shown with a capital; 'high', 'critical' and a missing level are marked
  risk_reasons?: string[] | null;    // the codes, after "Reasons:"
  contained?: boolean | null;        // true "Contained: invocations of the agent are denied.", false "Not contained", null "Not known"
  approved_proposals?: { proposal_id?: string | null; approved_at?: string | null }[] | null;
  proposals_read?: boolean | null;   // false: "Could not be read, so it is not known whether a change was approved.", never "None"
  proposals_window_days?: number | null;   // the row's label: "Changes approved for this Workstream in the last 30 days"
  not_included?: string[] | null;    // sentences, shown as sent under "Not in this evidence"
  evidence_sha256?: string | null;   // 64 hex characters; sent back with a decision; its first 12 are shown as the evidence reference
}
interface ReleaseGate {
  in_pipeline?: boolean | null;      // false: "This pipeline has no evaluation gate. An approval then needs a statement that the evidence was reviewed."
  read?: boolean | null;             // false: "The runs of the gate in this execution could not be read, so its result is not known."
  status?: string | null;            // the pipeline service's word, shown as sent; null: "It did not run in this execution."
  summary?: string | null;
  started_at?: string | null;        // not displayed
  finished_at?: string | null;       // not displayed
}
interface ReleaseRegistration {
  registered?: boolean | null;       // false: "This agent has no registration."
  status?: string | null;            // the registry status, shown with the labels of the registrations ("Approved", "Retired")
  lifecycle_state?: string | null;   // not displayed: the label comes from status
  review_by?: string | null;         // "Review due by 2027-05-01", or "No review date"
  last_reviewed_at?: string | null;  // "Last reviewed 2026-11-01", or "Not reviewed yet"
}
interface ReleaseApproval {
  state: string;                     // 'not_active' | 'no_pipeline' | 'not_readable' | 'none' | 'not_decidable' | 'paused_elsewhere' | 'waiting'; another word reads as not known
  detail?: string | null;            // the API's sentence, shown as sent with 'not_readable' and 'not_decidable', and with 'paused_elsewhere' when paused_at lists no step
  error_code?: string | null;        // with 'not_readable', shown when there is no sentence
  can_approve?: boolean;             // only true offers Approve
  can_reject?: boolean;              // only true offers Reject
  approve_refusal?: string | null;   // why approving is not open, shown as sent (it carries the rule's id, for example REL-03-N)
  reject_refusal?: string | null;    // why no decision is open, shown as sent
  attestation_required?: boolean;    // true: Approve needs the attestation, which the page asks for first
  paused_at?: ReleasePause[] | null; // with 'paused_elsewhere': the steps the pipeline is paused at, listed in the order sent; empty in every other state
  paused_more?: number | null;       // how many more such steps wait than paused_at lists: "2 more manual approvals, which are not listed here."
}
interface ReleasePause {
  stage?: string | null;             // shown with the action: "GatewayPermissionReady in stage RegistryRoles"; never sent back
  action?: string | null;
  execution_id?: string | null;      // shown after the step: "Execution <id>."; left out when null
  since?: string | null;             // ", since <time>" after the step; null, absent or no time: no time is said
}
interface ReleaseDecisionEvent {
  event_id: string; request_id: string; at: string;
  phase: string;                     // 'intent' | 'result'
  action: string;                    // 'release_approve' "Approve release", 'release_reject' "Reject release"
  outcome: string;                   // 'allowed' | 'denied' | 'failed'
  reason?: string | null;
  actor_label?: string | null; actor_role?: string | null;
  status_after?: string | null;      // what became of the approval. 'Approved' | 'Rejected' on a decision the pipeline took: "Pipeline told: ..."; see "History"
  execution_id?: string | null;
  evidence_attested?: boolean | null;   // not displayed
}

interface ReleaseDecisionInput {
  tenant_id: string;                 // pending_approval.cell.tenant_id
  environment: string;               // pending_approval.cell.environment
  execution_id: string;              // pending_approval.execution_id, as it was shown
  reason: string;                    // 10 to 500 characters, trimmed
  evidence_sha256: string;           // release_evidence.evidence_sha256, as it was shown
  evidence_attested?: boolean;       // sent, as true, only with an approval for which the person ticked the attestation
}
interface ReleaseDecisionResult {
  action?: string | null;            // not displayed
  decision?: string | null;          // not displayed: the page knows which button was used
  outcome?: string | null;           // 'allowed' (or absent): the hand-over is claimed. Another word is shown as recorded
  request_id?: string | null;        // shown as "Reference:"
  execution_id?: string | null;      // not displayed: the page shows the execution it sent
  decided_at?: string | null;        // not displayed; held against waiting_since of an approval of the same execution that waits afterwards
  summary?: string | null;           // shown: "The pipeline was given this summary: ..."
  audit_complete?: boolean;          // false is shown as a warning with request_id
}
```

- **When the panel is drawn.** With `features.governedActions` on, when the answer of
  endpoint 8 carries an approval that waits, a state other than `not_active` and
  `no_pipeline`, or at least one release decision. Otherwise the view reads as it did
  before: against an API without release approval, in a deployment that has it switched
  off, and for an agent with no pipeline. An answer that lists no run and explains why in
  `warnings` is drawn as the plain "No release evidence" card only when there is nothing
  of a release approval to draw: an approval that waits is never left out because no run
  is listed.
- **Since when it waits.** The header of an approval that waits reads "<action> in stage
  <stage> of <pipeline> waits for an answer, since <time>. Execution <id>." with
  `pending_approval.waiting_since`. Where the API sends `null` for it (it could not read
  the action executions of the execution, or they do not hold the approval), sends no such
  field, or sends something that is no time, the header reads "... waits for an answer.
  When it began to wait is not known. Execution <id>.": the fact is said in words where the
  time would stand, and what is no time is never drawn as one. Why the time is not known is
  the API's sentence in `warnings`, which the view shows under the panel. The decision is
  offered either way: the time decides nothing but the hold after a decision (below).
- **States.** `waiting` (together with a `pending_approval` that names its execution):
  "Waiting for approval", the evidence and the decision. `none`: "No approval waits. No
  production approval of this agent's pipeline waits for a decision." `not_readable`:
  "Whether a production approval of this agent's pipeline waits could not be read."
  followed by `detail`, or by `error_code` when there is no sentence. `not_decidable`:
  `detail` as sent (an approval is in progress and the pipeline gives no token for it, or
  more than one waits), with the page's own sentence when there is none.
  `paused_elsewhere`: the note below. A state word the
  front end does not know, and `waiting` without an approval, read as not known and offer
  nothing. No state is ever read as "nothing waits" unless it is `none`.
- **A pause at a step the portal does not decide** (`paused_elsewhere`). The panel reads
  "The pipeline is paused at a step the portal does not decide. This agent's pipeline waits
  at a manual approval that is not its production approval:", then one line for each entry
  of `paused_at` in the order sent, "<action> in stage <stage>. Execution <id>." (with
  ", since <time>" after the stage where `since` is a time, and without the execution where
  it is null), then "This step is answered in the pipeline, in AWS CodePipeline, and not in
  the portal. No production approval waits, so there is nothing to decide here." With more
  than one step the three sentences are in the plural, and `paused_more` adds a last line
  "<n> more manual approvals, which are not listed here.". The names are the pipeline's
  own, shown as sent with any account id masked: the front end holds no list of them. An
  entry that names neither a stage nor an action is left out. Where `paused_at` lists no
  step, `detail` is shown as sent, and the page's own sentence when there is none. No
  button, no reason field and no attestation are drawn in this state, whatever
  `can_approve` and `can_reject` say, and no request is built from a step: nothing of it
  is ever sent back. The decisions taken before are listed under the note as in every
  state. An API that does not send `paused_at` (a build before the field) never sends this
  state either.
- **Evidence.** Each fact of `ReleaseEvidence` is a row with fixed wording (above). A fact
  that is not known says so in words, and a list that could not be read is never shown as
  empty. A field the front end has no wording for is shown as a row under its own name, so
  that nothing the API sends is left out. An account id inside a value is masked. The same
  evidence is sent to every person who reads the agent, and the page says so beside the
  evidence reference.
- **Who is offered what.** Approve when `release_approval.can_approve` is `true`, Reject
  when `can_reject` is `true`. When neither is, nothing is offered and the page shows
  `reject_refusal` (else `approve_refusal`) after "No decision on this release is open to
  you:". When only Reject is open, Approve is drawn disabled with `approve_refusal` after
  "Approving is not open to you:" beside it: this is how the two-person rule (`REL-03-N`)
  and a gate that did not succeed (`REL-04-N`) reach the person before a click. When the
  answer carries neither boolean, `can_approve_release` of the profile stands in for both.
  Nothing is offered without `features.releaseApproval` ("the configuration of this portal
  does not switch release approval on"), without a `cell`, or without a well-formed
  `evidence_sha256`, and each case says why.
- **A pipeline that takes its approval only with a release receipt** (`approve_refusal`
  ends in `REL-05-N`). The refusal is about the pipeline and not about the person: its
  canary takes the production approval only from the approver the pipeline names, with
  the release receipt as its summary, or whether it does is not known. Approve is drawn
  disabled with `approve_refusal` after "Approving is not open through the portal:", never
  after "Approving is not open to you:". Under it, tied to the Reject button: "In a
  pipeline that takes its production approval only with a release receipt, a rejection is
  final for the execution: exactly one answer to the approval is taken, so a retry of the
  stage cannot release it either. A release then starts again as a new execution." Without
  `features.releaseApproval` the note for such a pipeline does not say that the approval
  can be answered in AWS CodePipeline. It ends "In AWS CodePipeline an approval of this
  pipeline may be taken only from the approver the pipeline names, with the release
  receipt as its summary." A test holds `REL-05` equal to the id the API's two sentences
  end with, and the wire fixtures of the three cases (the pipeline is of that kind, its
  declaration does not tell, its declaration could not be read) are drawn in a test. The tenant rule is not anticipated beyond what
  the two booleans say.
- **Who may.** Beside every approval that waits, to every reader: "A release is decided by
  the approver, the platform or the security role, by a person who holds the tenant of
  every cell that uses the pipeline." A test holds the three roles equal to the API's
  `RELEASE_APPROVER_ROLES`.
- **Two people.** Beside every decision: "whoever proposed a change that was approved for
  this Workstream in the last 30 days cannot approve the release, because it may carry that
  change. Another person approves it. Rejecting is open to everyone who may decide."
- **Attestation.** With `attestation_required`, a checkbox "I have reviewed the evidence
  above and state so, in place of an evaluation gate." An approval without it is not sent:
  the page says "Tick the statement above to approve: this pipeline has no evaluation
  gate." A rejection needs none and never carries it.
- **What was entered belongs to the approval it was entered for.** The statement is held
  with the execution and the evidence reference it was ticked for, and counts only while
  exactly that evidence is shown: when endpoint 8, read again, shows another execution, or
  other evidence of the same one, the box is empty again and `evidence_attested` is not
  sent until the person states it for what is shown now. The reason is held with its
  execution: it stays while the same execution waits and is empty for another one. Evidence
  that comes back unchanged keeps both.
- **What is said before the decision.** That approving lets the execution go on with what
  follows the approval in the production stage, and that the pipeline deploys; that
  rejecting fails the execution at this approval, that nothing that follows the approval in
  the production stage then runs, and that what the pipeline deployed before the approval
  stays as it is; that an unanswered approval fails in the same way when the pipeline's
  time limit runs out (seven days unless the pipeline sets another); and that the
  pipeline's own record names the function's role with a summary of the portal's
  reference, the role and the reason, while the person is in the portal's audit trail
  under the same reference. The page does not say that a rejection leaves production
  untouched: a rejection takes nothing back, and a pipeline can deploy to the production
  account in a stage before the approval (the Workload pipeline of a Workstream with a Tool
  Gateway deploys the Workstream's production roles before `ProdGatewayApproval`).
- **What this execution deployed before the approval** is said only where the API says it
  (`pending_approval.deployed_before`), under the three sentences: "Before this approval,
  this execution has already done the following, which a rejection does not take back:"
  and the API's sentences, each as sent, closed with a full stop and with any account id
  masked. The API sends one sentence for each deployment action of the execution that
  succeeded in the account of the Workstream's production cell before the approval (for a
  Workstream with a Tool Gateway: the action of the roles stage). With an empty list: "The
  API reports no deployment action of this execution that succeeded in the account of the
  Workstream's production cell before this approval. That says nothing of what a build
  action of the pipeline did." With `null` nothing is said of it: the API could not tell,
  and the page never concludes it from the name of the approval action. After a rejection
  the message repeats what the API had said ("As the API read this execution before the
  decision: ...").
- **An API that does not send `deployed_before`** (a build before the field) is read like
  one that sends `null`: nothing is said. A test holds the release shapes equal to the
  API's models and names this as the one field whose absence there it tolerates.
- **After a 200** the page says "The approval was handed to the pipeline. The execution
  goes on with what follows the approval in the production stage." or "The rejection was
  handed to the pipeline. The execution fails at the approval, and nothing that follows
  the approval in the production stage runs. What the pipeline deployed before the
  approval stays as it is." (then what the API had said was deployed before it, where it
  said), with the execution, `request_id` and `summary`, and reads endpoint 8 again. The message stays while the view is open, also once nothing waits any
  more. If that read of endpoint 8 fails, the message stays above "Couldn't load release
  evidence": a decision the pipeline took is not left looking as if it had failed.
- **No second decision on the approval that was answered.** A read right after a decision
  can still list its approval as waiting. While it does, no decision is offered and the
  page says "A decision on this execution was sent from this page, and the pipeline still
  lists its approval as waiting. Read the evidence again to see whether it still does.",
  with a "Read the evidence again" button. That holds only for the approval that was
  answered: once a read says that nothing waits (`none`), that the pipeline is paused at a
  step the portal does not decide (`paused_elsewhere`: no production approval waits then
  either) or that another execution waits,
  the decision is behind the page, and the same execution is offered again when it waits
  anew (a stage that was retried). It is offered at once when `waiting_since` is later
  than `decided_at` of the answer. A read that does not say whether an approval waits (it
  failed, `not_readable`, `not_decidable`) changes nothing. The hold lasts two minutes at
  most. The API reads the pipeline again when a decision is newer than what it kept of the
  pipeline, so a read is behind a decision only for as long as the pipeline service takes
  to show the answer: a moment, not minutes. A person who uses "Read the evidence again"
  after the hold is offered what waits then. Should the approval have been answered all
  the same, the pipeline refuses the second answer (409) and the page reads again.
- **Errors**, shown with `detail` as sent and `request_id` as the reference:
  - 403: "You do not hold the authority for this action" only where the rule is about who
    asks, by the rule's id at the end of `detail`: `REL-01-N` (the role) and `REL-03-N`
    (the proposer of an approved change). Any other 403 with a `detail` (`REL-04-N`: an
    evaluation gate that did not succeed, a missing attestation; `REL-05-N`: a pipeline
    that takes its production approval only with a release receipt) reads "The API refused
    this request". A 403 without a `detail` (the gateway, the firewall) keeps the heading
    of what was asked for, "The release could not be approved" or "The release could not
    be rejected". A test holds the two rule ids equal to the API's `AUTHORITY_RULES`.
  - 409 "The release changed since this page read it" with "Read again" (another execution
    waits, the approval was answered or has expired, no production approval waits while
    the pipeline is paused at another step, which the API's sentence then names, who
    proposed the approved changes could not be established, or the declaration of the
    pipeline does not tell whether it takes its production approval only with a release
    receipt, `REL-05-N`).
  - 404 "This release was not found" (a cell that is not configured, or one whose pipeline
    belongs to a tenant the caller does not hold: the API answers both alike).
  - 502 "The decision was not confirmed" (the pipeline could not be read, which is its
    state, its declaration or its evaluation gate, it refused the answer, or it did not
    say whether it took it: the sentence says which).
  - 503 "Nothing was changed"; 422 "The API did not accept this decision" with the field
    and the message.
- **After a refusal the evidence is read again at once** when the answer says, or may
  mean, that what waits is no longer what was shown: a 409, a 502, and a 403 or 404 with a
  `detail`. The refusal stays on screen. While endpoint 8 is being read again both buttons
  are disabled and the page says "The evidence is being read again. A decision can be
  taken on what it shows then.", so no decision is taken on an answer the API has just
  contradicted. After any other failure (503, 422, 429, no answer, a refusal by the
  gateway or the firewall) the evidence stays as it is and "Read the evidence again" is
  offered.
- **History.** "Release decisions taken through the portal": one row per decision from
  `release_decisions`, taken from the `result` events; an `intent` with no `result` of the
  same request is kept and marked "No result recorded"; a refusal is a row of its own.
  Under the decision of a row: "Pipeline told: Approved" or "Pipeline told: Rejected" only
  for a `result` that says `allowed` and carries that answer. A failure carries what became
  of the approval instead: `InProgress` reads "The pipeline refused this answer, and the
  approval was left waiting", `unknown` reads "Not known whether the pipeline received
  it", no status at all reads "Nothing was decided by this request" (somebody else
  answered the approval, it expired, or the pipeline no longer has it), and any other word
  reads "Status recorded: <word>". Every caller who reads the agent is shown the rows. Under the
  table: "Only decisions taken through the portal are listed. An approval that was answered
  in the AWS CodePipeline console is not in this history."

## Change proposals (only with `features.governedActions` and `features.changeProposals`)

One person proposes a change of a Workstream's policy mode or of its tool subscriptions, a
second person approves or rejects it, and an approved proposal yields a change descriptor.
**Descriptor only:** the portal holds no repository credential, opens no pull request and
never calls a repository. The client is `src/actions/proposalsClient.ts`, loaded only when
both flags are on.

The API's contract is `../api/PROPOSALS_CONTRACT.md`: the rules (`PRO-01` to `PRO-08`), the
status codes, the descriptor and what the API checks against what is deployed. This section
lists what the front end reads and sends, and what it shows. Tests hold the shapes below to
the API's models (`src/api/decisionContract.test.ts`) and run the page's rules on the answers
the API's own suite records (`src/actions/proposalsWire.test.ts`). The request bodies carry
exactly the fields listed and no other.

| # | Method | Path | Body | Response |
|---|--------|------|------|----------|
| 54 | GET | `/proposals` | none; query `status` when a status is chosen | `Proposal[]`, and the header `X-Portal-List-Truncated` |
| 55 | GET | `/proposals/{proposal_id}` | none | `Proposal` |
| 56 | POST | `/proposals` | `ProposalInput` | `ProposalCreated` (201) |
| 57 | POST | `/proposals/{proposal_id}/approve` | `{ reason }` | `ProposalDecision` |
| 58 | POST | `/proposals/{proposal_id}/reject` | `{ reason }` | `ProposalDecision` |
| 59 | POST | `/proposals/{proposal_id}/withdraw` | `{ reason }` | `ProposalDecision` |
| 60 | GET | `/proposals/{proposal_id}/descriptor` | none | the change descriptor as a file. **Not called by the front end**: it writes the same file from `descriptor` of endpoint 55 |

```ts
interface Proposal {
  proposal_id: string;               // opaque to the front end; it holds dots (see "The address of a proposal")
  tenant_id?: string | null;         // the Workstream: its tenant ...
  agent_id?: string | null;          // ... and its agent id in the cell configuration (not an Agent.id)
  kind: string;                      // 'policy_mode' | 'tool_subscription'; another word is shown as recorded
  change?: ProposalChange | null;
  status: string;                    // 'proposed' | 'approved' | 'rejected' | 'withdrawn'; another word is shown as recorded, never as approved
  reason?: string | null;
  proposed_by_label?: string | null;
  proposed_by_role?: string | null;
  proposed_at?: string | null;
  proposed_by_me?: boolean;          // true: no decision is offered, with the reason; Withdraw is offered instead
  decided_by_label?: string | null;
  decided_by_role?: string | null;
  decided_at?: string | null;
  decision_reason?: string | null;
  withdrawn_at?: string | null;      // set once the proposal is withdrawn: shown in the "Withdrawal" card
  withdrawal_reason?: string | null; // shown there; "No reason was recorded." when absent
  check?: ProposalCheck | null;      // a promotion only: the check when the proposal was made; null in a row of the list
  decision_check?: ProposalCheck | null;  // an approved promotion: the check when it was approved; null in a row of the list
  descriptor?: ChangeDescriptor | null;   // null until the proposal is approved, and in a row of the list
  events?: AuditEvent[] | null;      // endpoint 55 only: the history, newest first (the shape of endpoint 26)
  events_truncated?: boolean;
}
interface ProposalChange {
  from?: string | null;              // policy_mode: 'LOG_ONLY' | 'ENFORCE', the mode the reader reports now
  to?: string | null;                // policy_mode: 'ENFORCE' | 'LOG_ONLY'
  add?: string[] | null;             // tool_subscription: tool ids to subscribe to
  remove?: string[] | null;          // tool_subscription: tool ids to drop
}
interface ProposalCheckTotals {
  allow?: number | null;             // a count that was not sent reads "Not known", never 0
  deny?: number | null;
  no_determining_policy?: number | null;
  mismatch_errors?: number | null;
}
interface ProposalCheck {
  verdict?: string | null;           // 'clean' | 'would_deny' | 'no_traffic' | 'not_readable': of the gateways' verdicts the one that says least; worded as PromotionCheck.verdict (endpoint 45)
  totals?: ProposalCheckTotals | null;
  window?: { from?: string | null; to?: string | null; days?: number | null } | null;   // not displayed
  gateways?: ProposalCheckGateway[] | null;   // which Tool Gateway of the Workstream each verdict is about
  check_sha256?: string | null;      // its first 12 characters are shown as the check reference
  acknowledged?: boolean | null;     // true: "The proposer acknowledged the calls that would have been denied."
}
interface ProposalCheckGateway {
  gateway_id?: string | null;        // shown when gateway_name is absent
  gateway_name?: string | null;
  environment?: string | null;       // shown after the name, in brackets
  verdict?: string | null;           // worded as above
  totals?: ProposalCheckTotals | null;
  check_sha256?: string | null;      // not displayed
  warnings?: string[] | null;        // shown as sent, with any account id masked
}
interface ChangeDescriptor {           // the JSON document of an approved proposal; downloaded as it was sent
  path?: string | null;              // where the descriptor goes in the repository, as a relative path
  sha256?: string | null;            // 64 hex characters; its first 12 are shown as the reference
  [field: string]: unknown;          // everything else is the API's, and is neither read nor changed
}

interface ProposalInput {
  tenant_id: string;
  agent_id: string;
  kind: 'policy_mode' | 'tool_subscription';
  change: { from: string; to: string } | { add: string[]; remove: string[] };   // both lists are always sent; one may be empty
  reason: string;                    // 10 to 500 characters, trimmed
  acknowledge_denies?: boolean;      // sent, as true, only with a promotion for which the proposer ticked the acknowledgement
}
interface ProposalCreated {
  action?: string | null;            // not displayed
  outcome?: string | null;           // not displayed
  proposal_id: string;               // the page opens the proposal's page
  status?: string | null;            // not displayed
  tenant_id?: string | null;         // not displayed
  agent_id?: string | null;          // not displayed
  kind?: string | null;              // not displayed
  note?: string | null;              // not displayed: the pages say what a proposal is in their own words, which a test holds to the pipeline's source
  request_id?: string | null;
  audit_complete?: boolean;          // false is shown as a warning with request_id
}
interface ProposalDecision {
  action?: string | null;            // not displayed
  outcome?: string | null;           // not displayed
  proposal_id?: string | null;       // not displayed: the page knows which proposal it sent
  status?: string | null;            // 'approved' | 'rejected' | 'withdrawn'; another word is shown as recorded
  reason?: string | null;            // not displayed
  descriptor?: ChangeDescriptor | null;   // after an approval; stands in until endpoint 55 carries the proposal's own
  note?: string | null;              // not displayed, as for ProposalCreated
  request_id?: string | null;
  audit_complete?: boolean;
}
```

- **Every page of the feature says what a proposal is.** "A proposal changes nothing that
  is deployed. Once a second person approves it, it is a change descriptor: a file. The
  change takes effect only when the descriptor is merged in the repository and the
  Workload pipeline has run with the new value. Today that pipeline takes the policy mode
  and the subscribed tools from the context values it was deployed with
  (`agenticai/gatewayPolicyEngineMode` and `agenticai/gaRegistryExpectedToolIds`), not from
  a file in the repository, so the person who operates the pipeline applies a merged
  descriptor there." The list and the form show this sentence; a proposal's page and the
  two parts of the form show the one for their kind, which names its one context key. A
  test holds the claim about the pipeline to `pipelines/workload-pipeline-stack.ts`.
- **Who is offered what** (from `/users/me`). The menu lists Proposals when `can_propose`
  or `can_decide_proposals` is `true`. `portal_role` narrows the two by kind: a change of
  the policy mode is proposed and decided by `security` and `platform`; a change of tool
  subscriptions is proposed by `developer` and `platform` and decided by `approver`,
  `security` and `platform`. A profile without `portal_role`, or with a role outside these
  lists, is not narrowed. On a proposal that waits, Approve and Reject are offered when
  the caller may decide its kind, `registration_tenants` holds its tenant (or `"*"`, or is
  null) and `proposed_by_me` is not `true`. A proposer who holds the authority to decide
  is told "You made this proposal, so you cannot approve or reject it. A second person
  must decide."; the proposer, with `can_propose`, is offered Withdraw instead. A decision
  and a withdrawal are never offered to the same caller. Every reader of a proposal that
  waits is told who decides it ("A proposal is decided by a second person: whoever made it
  cannot approve or reject it.", then the roles of each kind and that the decider must
  hold the tenant of the Workstream): a decider with the decision, everyone else on the
  page. A proposal that no longer waits does not say it.
- **A proposal is offered only for a tenant the caller acts for.** A caller can read more
  than they act for: the security role reads the whole fleet and acts for the tenants its
  groups are mapped to (`registration_tenants`). The API answers a proposal for any other
  tenant with 404, as for a Workstream that does not exist. So the form lists only the
  Workstreams of the tenants in `registration_tenants`, and the two links below are drawn
  only on a gateway or an agent of such a tenant. `"*"` in the list, and a profile that
  does not carry the list (`null`), are not narrowed; an empty list offers nothing.
- **Where a proposal starts.** "Propose a change" on the Proposals page; "Propose a change
  of the policy mode" on a Tool Gateway's Policies tab, while its mode is `log_only` or
  `enforce`; "Request a change of tool subscriptions" on an agent's Tool subscriptions tab.
  The two tabs draw a link and call nothing: `/proposals/new?kind=...&tenant=...` with
  `gateway` or `agent` (the `Agent.id`).
- **The form.** The Workstream is chosen from the cells of endpoint 21 (each
  `tenant_id`/`agent_id` once, with its environments), of the tenants the caller acts for.
  It starts with the Workstream the person came from and with no other: from an agent, the
  Workstream whose cells link to it (`agent_ref`); from a Tool Gateway that names its
  Workstream (`tenant_id` and `agent_id` of endpoint 10), that Workstream; else the only
  one of the tenant. An agent no cell links to singles out none, also when its tenant has
  one Workstream, and the form says so ("The agent you came from is linked to no
  Workstream cell you can propose a change for, so no Workstream is chosen here. ..."). A
  change of mode is one of two: `LOG_ONLY` to `ENFORCE`, or `ENFORCE` to `LOG_ONLY`;
  attaching or removing a policy engine cannot be proposed, and the form says so.
- **The Tool Gateways the form shows are the ones the API checks the proposal against.**
  The API applies `PRO-04` (a tool to remove), `PRO-05` and `PRO-08` to the gateways whose
  own tags name the Workstream: `tenant_id` and `agent_id` of endpoint 10. The form lists
  those gateways with their mode ("Tool Gateways of Workstream <tenant>/<agent>"), draws
  the promotion check (endpoint 45) of each of them that only logs, and offers to remove
  the tools with a `tool_id` that one of them serves. A gateway whose `agent_id` is null
  names no Workstream and is not looked at. Only against an API that sends no `agent_id`
  on any gateway of the tenant does the form go by the tenant, and it then says "of tenant
  <tenant>". The form warns when the API would refuse the mode the proposal starts from
  (`PRO-08`): where the gateways are the Workstream's, when not every one of them is in
  that mode, naming the ones that are not; where only the tenant's are known, when none
  is. Tools to add are the catalog tools whose `status` is `APPROVED` (endpoint 23).
- **The acknowledgement** is a checkbox under the promotion check ("I have read the
  promotion check. Where it reports calls that would have been denied, I propose the
  change all the same."). It is let go when the kind, the change of mode or the Workstream
  is chosen anew: it was given for the check that was shown then. The tools chosen to
  remove are let go with the Workstream too. The hint under it says that the API records
  the acknowledgement only with a check that counted such calls: beside a check that
  counted none it acknowledges nothing.
- **The form checks before sending**: a kind, a Workstream, a change, no tool in both
  lists, tool ids of the registration schema's form, and a reason of 10 to 500 characters.
- **Errors**, shown with `detail` as sent and `request_id` as the reference:
  - 422 items are tied to the form's fields by the name in `loc` (`reason`, `add` or
    `remove`, `from` or `to`, `tenant_id` or `agent_id`, `kind`); anything else is shown
    above the form.
  - 404 of endpoint 56: "This Workstream was not found, or you do not act for its tenant".
    It is never worded as a proposal that was not found: none exists yet. A 404 of
    endpoints 57 to 59 reads "This proposal was not found".
  - 403: "You do not hold the authority for this action" only where the rule is about who
    asks, by the rule's id at the end of `detail`: `PRO-01-N` (the role), `PRO-02-N` (the
    tenant), `PRO-03-N` (the caller's own proposal) and `PRO-07-N` (not the proposer). Any
    other 403 with a `detail` (`PRO-04-N` a tool, `PRO-05-N` the promotion check,
    `PRO-06-N` how many proposals wait) reads "The API refused this request": the caller
    holds the authority, and the sentence says what helps. A 403 without a `detail` (the
    gateway, the firewall) keeps the heading of what was asked for. A test holds the four
    rule ids equal to the API's `AUTHORITY_RULES`.
  - A refusal of a promotion that asks for `acknowledge_denies` gets one more line: "To
    propose the change all the same, tick the statement under the promotion check that
    begins “I have read the promotion check”, and send the proposal again."
  - 409, 502 and 503 are worded as for a registration.
- **A deployment that takes no proposals.** A read answered 404 with `detail` "Change
  proposals are not switched on in this deployment." is treated like a route the API does
  not have: the list and a proposal's page say "Change proposals are not available here",
  and a write that meets it is headed so. That is the case only while `/config.json` says
  the feature is on and the API says it is off.
- **The descriptor** of an approved proposal: "Download descriptor" saves `descriptor` as
  indented JSON with a final newline, exactly the fields the API sent. Its place in the
  repository is `descriptor.path` when that is a plain relative path (letters, digits,
  `.`, `_`, `-` and `/`, no `.` or `..` segment, at most 240 characters), else
  `changes/<tenant>/<agent>/<proposal id>.json`. With `onboardingRepository` in
  `/config.json` the page also offers "Open the new-file page in the repository (new
  tab)": the repository host's own page with that path and the descriptor filled in,
  opened under the person's own identity (`rel="noopener noreferrer"`). Without a
  repository, with one whose configuration cannot be used, or when the address would be
  longer than 6,000 characters, no link is offered and the page says why. An approved
  proposal for which the API sent no descriptor says so.
- **The promotion checks** of a promotion: "Promotion check when the proposal was made"
  (`check`) and, once it is approved, "Promotion check when the proposal was approved"
  (`decision_check`), whose counts are the ones the descriptor repeats. Each shows the
  verdict, the four counts, the same for each Tool Gateway of the Workstream (`gateways`),
  the acknowledgement and the check reference.
- **A withdrawn proposal** shows a "Withdrawal" card: `withdrawal_reason` and "Withdrawn by
  the person who made the proposal" with `withdrawn_at`.
- **After a decision** the page shows what the answer said ("The proposal is approved. Its
  change descriptor is below: nothing is changed until it is merged and the pipeline has
  run."), reads endpoint 55 again, and keeps showing the answered status while that read
  still says `proposed`. An answer with another status is reported as it is. After a
  refusal the page reads endpoint 55 again as well.
- **When that read fails**, what the action did stays on screen above the failure of the
  read: the message, a gap in the audit trail with its reference, or the refusal with the
  API's sentence and reference, and after an approval the descriptor the answer carried,
  which can be downloaded at once. Then "Couldn't load the proposal" with Retry, or "This
  proposal was not found". A decision the API took is not left looking as if it had
  failed.
- **History** of a proposal (`events` of endpoint 55): one row per action, taken from the
  `result` events; an `intent` with no `result` of the same request and action is kept and
  marked "No result recorded". The action is worded with or without the prefix `proposal_`
  (`propose` or `create` "Propose", `approve` "Approve", `reject` "Reject", `withdraw`
  "Withdraw"); another word is shown as recorded.
- **The list.** Endpoint 54 is asked without a query for "All statuses", and with
  `status=<the status>` when one is chosen. The API lists at most 500 proposals in one
  answer (the ones that wait first, then the newest) and of each Workstream the newest 100
  and the older ones that wait; a list it cut carries `X-Portal-List-Truncated: true`. The
  page then says "The API left proposals out of this list. It lists at most 500 proposals,
  the ones that wait for a decision first and then the newest, and looks at the newest
  1,000 of each Workstream. Choose a status to list the proposals of that status. A
  proposal that is not listed is still opened by its address." (a test holds the two
  numbers to the API's), and a list that was cut and has no row never says that there is
  no proposal. Under every list, cut or not: "Of each Workstream the list holds the newest
  100 proposals and every older one that still waits for a decision. An older proposal
  that was decided or withdrawn is opened by its address." (the number is the API's
  `LIST_LIMIT`, held by the same test): no header says that an older settled proposal is
  not listed, so the page does not let the list read as the whole history. An answer that
  is not a list is shown as a failure ("Couldn't read the proposals"), never as an empty
  list.
- **The address of a proposal** is `/proposals/<proposal id>/`, with the id's dots as they
  are and a slash after it: `/proposals/ws1.travel-agent.20261130T101500Z-0123456789ab/`.
  The slash keeps the last segment of the path free of a dot, which is what a host tells a
  file by. The address without it opens the same page where the host serves the application
  for it (see "Runtime configuration and sign-in").

## Runtime configuration and sign-in (what infrastructure must provide)

The site must serve `/config.json` next to the bundle:

```json
{
  "apiBaseUrl": "/api/v1",
  "authProvider": "cognito",
  "cognito": {
    "authority": "https://cognito-idp.<region>.amazonaws.com/<userPoolId>",
    "clientId": "<appClientId>",
    "domain": "https://<prefix>.auth.<region>.amazoncognito.com",
    "scopes": ["openid", "email", "profile"]
  },
  "entra": {
    "tenantId": "<tenantId>",
    "clientId": "<spaClientId>",
    "apiScope": "api://<apiAppId>/access_as_user"
  },
  "environment": "nonprod",
  "features": { "readOnly": true, "governedActions": false },
  "onboardingRepository": {
    "provider": "github",
    "webUrl": "https://<host>/<owner>/<repository>",
    "branch": "main",
    "pathTemplate": "onboarding/{tenantId}/{agentId}.json"
  }
}
```

- `apiBaseUrl` is the same-origin path `/api/v1` when the API is served behind the site's
  distribution, which is what the portal stack writes. An absolute `https` URL is accepted
  for an API on another origin (`http` for `localhost` only). A trailing slash is removed.
  The value decides whether `X-Portal-Caller` is sent (see "Caller header" above).
- Only the block named by `authProvider` is required and validated. A value that is empty,
  still contains `<` or `>`, or is an all-zero GUID is rejected and the portal shows a
  configuration error page instead of starting.
- `federatedSignIn` is optional, stands at the top of the file beside `authProvider`, and is
  off unless it is the boolean `true`. The portal stack writes `"federatedSignIn": true`
  when sign-in is Amazon Cognito with the SAML option on
  (`agenticai/portalSamlMetadataUrl`), and no key in every other case; it never writes
  `false`. It says that people sign in at their organization's own identity source and
  that the user pool only passes them on. It decides one thing: the sign-in button reads
  "Sign in with your organization's account" (with a typographic apostrophe) and not
  "Sign in with Amazon Cognito", so that a workforce user is not told of a user pool the
  person never sees. It is read only beside `authProvider: "cognito"`; with `entra` the
  button names Microsoft Entra ID with the key or without it. A file without the key, or
  with any other value, is worded for the provider by name, as before, and is never an
  error. The front end does nothing else with it: the authorization request, the callback
  and the sign-out are made from the `cognito` block, with it and without it. Every label
  of the button begins with "Sign in".
- `cognito.scopes` defaults to `["openid", "email", "profile"]` and must include `openid`.
- `environment` is `nonprod` (default) or `prod`. `features.readOnly` defaults to `true` and is
  informational.
- `features.governedActions` defaults to `false`. Only the boolean `true` turns it on. Off, the
  registration screens, the Containment tab, their routes, navigation entries and code are
  absent and the site issues only `GET` requests. On, a Content Security Policy needs nothing new (`connect-src` already
  covers the API). With a same-origin API nothing else is needed. With an API on another
  origin, CORS on the action endpoints must allow `POST`, `PUT`, `DELETE` and the
  `content-type` request header.
- `features.releaseApproval` and `features.changeProposals` are optional and off unless
  they are the boolean `true`, which the portal stack writes with
  `agenticai/portalReleaseApproval` and `agenticai/portalChangeProposals`, and leaves out
  otherwise. Each counts only together with `features.governedActions`. Without
  `releaseApproval` the Release evidence view offers no decision; without
  `changeProposals` the portal has no `/proposals` routes, no menu entry and no link that
  leads to one. Neither needs a Content Security Policy change. With a same-origin API
  nothing else is needed; with an API on another origin, CORS on the release and proposal
  endpoints must allow `POST` and the `content-type` request header.
- `features.cost` is optional and off unless it is the boolean `true`, which the portal
  stack writes when the deployment collects billed cost (`agenticai/portalCost`), and leaves
  out otherwise. It decides one thing: whether the menu, and the list of screens on the
  Documentation page, hold the Cost page, for a caller the profile says is shown the cost of
  the fleet. The page's route and the "Billed cost" card of an agent's Cost tab exist either
  way and show what the API answers: without the feature that is the state `disabled`, and
  against an API that does not serve the reads a 404. It needs no Content Security Policy
  change and no CORS change: both reads are `GET` requests to the API.
- `onboardingRepository` is optional. Leave the whole block out when no repository receives
  onboarding descriptors; the intake then offers the download only. With it, the intake
  offers a link to the repository host's own new-file page with the path and the descriptor
  filled in. The portal holds no credential for the repository and never calls it: the person
  opens the link signed in to the host as themselves.
  - `provider`: `"github"`, the only value known.
  - `webUrl`: the address of the repository page, `https://<host>/<owner>/<repository>`:
    `https` only, exactly an owner and a repository, no credentials, query, fragment or
    `.git`. A trailing slash is removed. The text itself must be that address and nothing
    else, as the portal stack requires too: a host of letters, digits, `.` and `-` with an
    optional port, and an owner and a repository of letters, digits, `.`, `_` and `-`. A `?`
    or `#` at the end, an encoded character, a backslash or a `..` segment is refused, because
    the link is this text with the path of the new-file page added.
  - `branch`: optional, default `main`. Letters, digits, `.`, `_`, `-` and `/`.
  - `pathTemplate`: optional, default `onboarding/{tenantId}/{agentId}.json`. A relative path
    that contains `{agentId}` and may contain `{tenantId}`; no other placeholder is known.
  - A block that is present and wrong does not stop the portal, unlike every other value of
    the file: it only feeds a link. No link is offered, and the onboarding page names the
    problem next to the download.
- Serve `/config.json` with `Cache-Control: no-cache`; the front end also requests it with
  `cache: 'no-store'`.
- The host must answer every path that is not a file of the bundle with `index.html`
  (single-page application routing), also one whose last segment holds a dot: the id of a
  proposal is `<tenant>.<agent id>.<serial>`. The files are `/index.html`, `/config.json`,
  `/favicon.svg` and what is under `/assets/`.
- The application writes every page address with an id through
  `src/components/shared/pagePaths.ts`: the id is encoded as one segment (a slash in it
  becomes `%2F`), and where it holds a dot the address ends in a slash after it, so that
  the last segment of the path is empty and no host takes the address for a file. A
  proposal's page is `/proposals/<tenant>.<agent id>.<serial>/`; the address without the
  slash opens the same page wherever the host serves the application for it. A dot is not
  percent-encoded: a browser built on Chromium decodes `%2E` in a path to a dot before it
  sends the request (measured with the built bundle), so an encoded dot protects nothing.
  The module also holds what the blueprint's distribution takes for the name of a file
  (the line `const FILE_NAME`: a dot that is not the first character of the last segment,
  then one to sixteen letters and digits to the end). The application's tests hold every
  address against it, and the blueprint's conformance suite reads the line and holds it
  equal to the distribution's own rule, so the line keeps its form.
  The routes that take an id: `/agents/:id`, `/tool-gateways/:id`,
  `/release-evidence/:agentId`, `/catalog/:section`, `/registrations/:id`,
  `/registrations/:id/edit` and `/proposals/:id`. Of their ids only a proposal's holds a
  dot today.
- The bundle fetches the file of most pages when the page is first opened. A site that is
  published without the files of the bundle before it leaves a tab that was opened earlier
  asking for a file that is gone. The page area then says "This page could not be loaded",
  with a button that reloads the portal, while the menu stays; opening another page lets go
  of the failure. Nothing has to be kept for it: the reload fetches the current files.

Identity provider registration:

| | Amazon Cognito | Microsoft Entra ID |
|---|---|---|
| Flow | Authorization code with PKCE, public client (no client secret) | Authorization code with PKCE (MSAL), single-page application |
| Redirect (callback) URL | `https://<site>/auth/callback` | `https://<site>/auth/callback` |
| Sign-out URL | `https://<site>/` (sent as `logout_uri` to `<domain>/logout?client_id=…&logout_uri=…`) | `https://<site>` (post-logout redirect) |
| Scopes | `cognito.scopes` | `entra.apiScope` |
| Token sent to the API | ID token | access token |
| Session renewal | refresh token, on demand | silent renewal by MSAL |

For Cognito, the user pool's OIDC discovery document
(`<authority>/.well-known/openid-configuration`) and token endpoint are called from the browser,
so a Content Security Policy must allow `connect-src` for the `cognito-idp` endpoint and the
hosted UI domain, and for the API: `'self'` covers a same-origin API, an API on another origin
needs its own entry. No claim of the token is read for a person's groups: the profile menu
lists what the API's profile says (`groups` of endpoint 1).

With the SAML option on, the person is passed from the hosted sign-in straight on to the
organization's identity source, because the app client of that mode has that one identity
provider and no local users. The front end does nothing different for it: it starts the
same authorization request, and `federatedSignIn` of `/config.json` only words the button.
Sign-out is the same request to `<domain>/logout` as well. It ends the portal's session
and the user pool's. The front end asks nothing of the organization's identity source, and
the user pool sends it a sign-out request only where the sign-out flow of the identity
provider is turned on, which the portal stack does not do: a session there stays as it is,
and the next sign-in in the same browser may need no credential.

What the front end expects of the path between the browser and a same-origin API:

- `/api/*` reaches the API with the path unchanged. The rule that answers unknown paths with
  `index.html` must not apply to it, and an error answer of the API must not be replaced by a
  page or by another status: the front end reads the status and the JSON body.
- The request headers `Authorization`, `X-Portal-Caller`, `Accept` and `Content-Type` and the
  query string are forwarded, for `GET`, `POST`, `PUT` and `DELETE`.
- The response headers `Content-Disposition` and `X-Portal-Read-Scope` come back unchanged.
- No answer under `/api/` is cached, an error answer included: one caller's 403 or 404 must
  not be served to the next.
- No CORS configuration is needed, and no preflight is sent.
