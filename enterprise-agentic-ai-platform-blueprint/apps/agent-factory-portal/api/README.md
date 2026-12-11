# Agent Factory Portal API

Back end of the Agent Factory Portal, the product surface for the
blueprint's planes (developer experience, platform control, assurance and
operations). It serves blueprint data in the response shapes the portal front
end (`../web`) already uses.

Each Lambda function in the bundle has its own IAM role.

| Handler | Purpose |
| --- | --- |
| `handler.handler` | The read API. Every route is a `GET` |
| `registry_cache_handler.handler` | Refreshes the private Fleet descriptor cache from the configured registries on a schedule. The read API can look up cached rows. Only the refresh function can write them. |
| `registrar_handler.handler` | Create, update, submit and delete agent records |
| `approver_handler.handler` | Approve or reject a submitted agent record; retire a record; attest its periodic review |
| `containment_handler.handler` | Contain or release an agent's Runtime |
| `sweep_handler.handler` | The sweeper: stops the sessions a contained Runtime still has, in the background. The sweep queue invokes it; it serves no route. Its role, and the role it assumes in a cell, cannot write a resource policy |
| `authorizer_handler.handler` | The gateway authorizer: Amazon API Gateway asks it before it counts a request against a route budget or invokes a function. It checks that the request came through the portal's distribution, that the token is good, and that `X-Portal-Caller` is the caller key of the token's subject. On the profile read it asks for no caller key and makes the person's own instead, which the read API hands to them. It serves no route and decides nothing about roles ([The gateway authorizer](#the-gateway-authorizer)) |
| `cost_handler.handler` | The cost collector: on a schedule it reads billed cost and budgets through the cost reader role of each account that deployed one, and stores a snapshot. It is the only function that asks AWS Cost Explorer or AWS Budgets anything; it serves no route, and no request to the portal reaches it ([Billed cost](#billed-cost)) |
| `release_approver_handler.handler` | The release approver: it hands a Workload pipeline a person's answer to its production approval, `Approved` or `Rejected`, and records the decision. It exists only where release approval is switched on, and it is the only function that writes anything to a pipeline ([Release approval](#release-approval)) |
| `proposer_handler.handler` | The proposer: it records a change that a person proposes for a Workstream (the policy mode of its Tool Gateways, or its tool subscriptions), and its withdrawal by that person. It exists only where change proposals are switched on, and it changes nothing that is deployed ([Change proposals](#change-proposals)) |
| `change_approver_handler.handler` | The change approver: it records a second person's approval or rejection of a proposed change. An approval yields a change descriptor, a JSON document, and nothing else: the function holds no credential of any repository and opens no pull request. It exists only where change proposals are switched on ([Change proposals](#change-proposals)) |

The read API is read-only by construction:

- Every route is a `GET`. Any other method is answered with `405` before a
  route or dependency runs.
- Its code calls only list, get, describe and query operations, plus
  `logs:StartQuery` to run read-only CloudWatch Logs Insights queries, and it
  does not import the action code. `tests/test_readonly.py` enforces this and
  keeps [IAM_ACTIONS.md](IAM_ACTIONS.md) exact for every role.
- Workstream cells are changed only by their pipelines. The portal reads each
  cell through a reader role, so central visibility does not become central
  write access.
- Every read is made for the caller's read scope: the whole fleet for the
  central roles, the tenants the caller's groups hold for a product team. See
  [Read scope](#read-scope).
- It asks AWS Cost Explorer and AWS Budgets nothing, and does not import the
  code that does. Billed cost is served from a snapshot that a scheduled
  collector stores, so no request causes a billed request
  ([Billed cost](#billed-cost)).

## Endpoints

All under `/api/v1`. Everything except `/health` requires an authenticated
caller with a mapped role. What the routes about agents, Tool Gateways,
registrations, cells and telemetry return depends on the caller's
[read scope](#read-scope); the catalog routes (`/guardrails*`,
`/catalog/models`, `/catalog/tools`, `/observability/settings`) return the
same to every caller. `/catalog/golden-paths` returns the same golden paths
and versions to every caller, with adoption counts for the caller's scope.

Deployed, the API is reached through the portal's distribution, and Amazon
API Gateway asks the [gateway authorizer](#the-gateway-authorizer) before any
route: a request needs the origin header the distribution adds, and every
route except `/health` needs the token. Every route except `/health` and
`GET /users/me` also needs `X-Portal-Caller`, the caller's own
[caller key](#the-caller-key), which the answer of `GET /users/me` hands to
the signed-in person (`caller_key`). So a client reads `/users/me` first,
without that header, and sends the key it was handed on every other request.
Run locally there is no authorizer, neither header is needed, and
`caller_key` is `null`.

| Path | Source |
| --- | --- |
| `/health` | Liveness only. No authentication, no data, no configuration |
| `/users/me` | The claims of the caller's token, which the function verified itself, `PORTAL_GROUP_ROLE_MAP`, and what the caller reads (`read_scope`). `groups` lists the person's own groups: the group a user pool keeps for an identity provider is not among them ([Identity](#identity)). `can_approve_release` is true where release approval is switched on and the caller's role may decide a release. `can_propose` and `can_decide_proposals` are true where change proposals are switched on and the caller's role may propose, or decide, a change of some kind. Also `caller_key`, the caller's own [caller key](#the-caller-key) as the gateway authorizer made it for the request, or `null` where no such authorizer stands in front of the function. The answer is sent with `Cache-Control: no-store` |
| `/agents`, `/agents/{id}` | AWS Agent Registry records with the `agenticai.agent-governance/1.0` document, merged with Amazon Bedrock AgentCore runtimes found in cell accounts. A runtime that no record references is returned with `lifecycle_state` and `registration` set to `discovered`. A registered agent's `name` is its agent id; the registry record name is in `record_name` |
| `/agents/{id}/runtime` | Runtime status from the cell account |
| `/agents/{id}/deployments` | Runtime versions of the agent's runtime |
| `/agents/{id}/traces` | CloudWatch Logs Insights over the `aws/spans` log group of the cell account, one row per trace |
| `/agents/{id}/metrics` | `GetMetricData` on `AWS/Bedrock-AgentCore` (invocations, errors, throttles, latency) and token usage read from spans |
| `/agents/{id}/evals/runs` | Release evidence: recent executions of the cell's Workload pipeline with the `EvaluationGate` action result. Where release approval is switched on, also whether the pipeline's production approval waits, for which execution and since when, what that execution deployed in production before the approval, the evidence that stands beside a decision, what the caller may do about it, and the newest release decisions of the Workstream. See [Release approval](#release-approval) |
| `/agents/{id}/mcp-grants` | Derived, read-only edges from the agent to Tool Gateways |
| `/agents/{id}/tool-access` | What the policy engine of each Tool Gateway the agent is linked to decides for a call by this agent, tool by tool. One layer of what decides a call, with the other layers named; `unknown` for any policy that is not one of the permits the blueprint compiles. See [Policy views](#policy-views) |
| `/mcp-servers`, `/mcp-servers/{id}` | One per AgentCore Gateway that a cell reader read or the organization registry detected. Tools are the gateway targets joined with registry tool records (`agenticai.tool-governance/1.0`). A gateway that no reader read has `reader_status` other than `ok` and no tools; see "Gateways no reader read" |
| `/mcp-servers/{id}/policies` | Policies of the gateway's AgentCore Policy Engine. Each policy's statement is returned as stored (`cedar_text`) and marked not editable, with the form its definition holds it in (`definition_form`: `cedar`, or `policy` for a statement in the service's own policy language; null, with an empty text, when the definition holds no statement). `effect` is read from every statement the policy holds: `deny` when one of them is a forbid, `allow` when every one of them is a permit, `unknown` when no statement was read or the text is not permit and forbid statements. A policy is never shown as a permit because its statement was not found. Each policy carries `policy_mode`, its own enforcement mode as the service returns it (`ACTIVE`, or `LOG_ONLY` for a policy that is logged and never enforced; null when the service does not say). For a gateway no reader read: no policies, and `warnings` says why |
| `/mcp-servers/{id}/policy-enforcement` | `none`, `log_only` or `enforce`, from the gateway's policy engine configuration. `unknown`, with a `detail` sentence, for a gateway no reader read |
| `/mcp-servers/{id}/grants` | The same derived edges, seen from the gateway. Empty for a gateway no reader read |
| `/mcp-servers/{id}/promotion-check` | For a gateway whose policy engine only logs: what the engine decided in the last `days` days (1 to 14, 7 by default), from its decision metrics in Amazon CloudWatch. Counts, with no caller named. `not_applicable` for every other gateway. See [Policy views](#policy-views) |
| `/governance-graph` | Nodes `group`, `agent`, `mcp`; edges `access` (owner group to agent) and `can_call` (agent to gateway). No `user` nodes in the default profile |
| `/principals/{id}`, `/governance-graph/principals/{id}` | Detail of an owner group that appears in the graph |
| `/observability/settings`, `/observability/metrics` | CloudWatch back end marker; fleet metrics per agent |
| `/guardrails`, `/guardrails/{id}` | Amazon Bedrock guardrails in the platform account. Filtered to those that carry the configured tag when one is set; otherwise all of them |
| `/fleet/dashboard` | Initial Fleet view with `summary`, `agents`, `health`, `posture`, and the 24-hour `observed` telemetry from one caller-scoped inventory. An unavailable section is `null` with an entry in `errors`. Cell health can still be returned when registry reads fail. |
| `/fleet/health` | Per cell: CloudWatch alarms by name prefix, reduced to `healthy`, `needs_attention`, `critical` or `no_data`. An unreachable cell is reported, not fatal |
| `/fleet/summary` | Counts of agents by inventory state, lifecycle, risk level and flag, and of gateways by policy mode (`gateways_by_policy_mode`: `enforce`, `log_only`, `none`, and `unknown` for the gateways no reader read) |
| `/fleet/posture` | For each account and Region of the cells the caller reads: whether the cell granted the posture reads, the state of each of five security services there, GuardDuty AI Protection, and two counts of GuardDuty findings. See [Security posture](#security-posture) |
| `/fleet/shared-accounts` | The accounts that cells of several tenants share, and whether the tenant-tag guard was found on each. An empty list for a caller who is shown none. See [Accounts that several tenants share](#accounts-that-several-tenants-share) |
| `/agents/export` | The inventory the caller reads as a CSV or JSON download. The file is named `agents-<date>` for a fleet reader and `agents-scoped-<date>` for a caller who reads by tenant; the columns are the same. A column is only ever added at the end, so the position of a column never changes |
| `/agents/{id}/containment` | Whether the agent's Runtime is contained, by whom, and the containment events |
| `/agents/{id}/evidence` | One JSON document about the agent for an auditor, as a download |
| `/agents/{id}/posture` | What the security services of the agent's account hold about the agent, source by source, and whether each could be read. See [Security posture](#security-posture) |
| `/agents/{id}/data-access` | What the agent's registration declares about data, beside what the role its Runtime runs as can reach, and the differences as findings. See [Data access, declared and observed](#data-access-declared-and-observed) |
| `/omni/observed-services` | Services the CloudWatch Omni Context Graph observes in the portal's own account, marked registered or not |
| `/catalog/models` | `PORTAL_MODEL_ALLOWLIST` |
| `/catalog/tools` | Registry tool records |
| `/catalog/golden-paths` | The golden-path catalog the package was built with: every version with its support status today, and how the agents the caller reads spread over the support classes. See [Golden paths and "my agents"](#golden-paths-and-my-agents) |
| `/me/agents` | The caller's own agents among those the caller reads, each with the newest execution of its cell's Workload pipeline or the reason there is none to show |
| `/cost/summary` | The billed cost of the fleet, from the snapshot the cost collector stored: by account, by allocation tag, with the status of each tag, the budgets and the tag coverage of the Runtimes. For the `finops` and the `platform` role; `403` for every other. See [Billed cost](#billed-cost) |
| `/cost/agents/{id}` | The billed cost of one agent the caller reads, from the same snapshot, with a state that says what its figures mean |
| `/registrations` | Agent governance records in the registry, with `status` and `tenant_id` filters |
| `/registrations/{record_id}` | One record, with who created, submitted, decided and last reviewed it (from the audit trail), and its effective review date |
| `/registrations/{record_id}/history` | The newest 200 events of the record's audit trail, newest first, and whether there are older ones |
| `/proposals` | The change proposals of the Workstreams the caller reads, newest first, with `tenant_id`, `agent_id` and `status` filters: what was proposed, by whom, and what a second person decided. Of each Workstream its newest 100 and the older ones that still wait, at most 500 rows in all; a row holds no history, no check and no descriptor, and an answer that left proposals out carries the header `X-Portal-List-Truncated: true`. Only where change proposals are switched on; `404` with a sentence that says so otherwise. See [Change proposals](#change-proposals) |
| `/proposals/{proposal_id}` | One proposal, with its history, its promotion checks and, once it is approved, its change descriptor |
| `/proposals/{proposal_id}/descriptor` | The change descriptor of an approved proposal as a JSON download: the file a person adds to the repository. It changes nothing by itself. `404` with a sentence for a proposal that is not approved |

**How fresh a read is.** The lists are served from an inventory that is
cached in the process for `PORTAL_CACHE_TTL_SECONDS` (30 by default), so a
list can be that far behind a decision. The list of agents stays as it was
cached. Three reads do not wait for the cache. `/agents/{id}/containment`
reads the Runtime's policy when it is asked, and `/registrations/{record_id}`
reads the record itself. `GET /agents/{agent_id}` reflects a decision about
that agent that was taken a moment ago: a person who has just retired a
registration or contained an agent opens the agent's page and is not shown
the state from before. For that it asks the audit trail first, with one
request for each of the agent's two histories (its registration's and its
Runtime's containment), for the newest 20 events of each. When one of them
is the result of a decision that was carried out (outcome `allowed` or
`unchanged`) and is newer than the inventory, the inventory is loaded again
and the answer comes from that. A refusal, a failure, an intent and a
background sweep change nothing, so they cause no load. The load reads every
cell, so it happens at most once in 15 seconds per execution environment, a
limit this read shares with the evidence document. Inside that time the
audit trail is not asked and the answer is the cached one, as it is when the
trail cannot be read or the load fails. A registration that was made a
moment ago, which the cached inventory does not hold yet, is found the same
way, by its own id.

Inventory states. Every agent carries `inventory_state` and `detection_sources`:

| `inventory_state` | Meaning |
| --- | --- |
| `registered_and_detected` | A registration whose Runtime at least one source detects |
| `registered_only` | A registration whose Runtime nothing detects, or that names no Runtime |
| `detected_only` | A Runtime with no registration. Its `lifecycle_state` stays `discovered` |

The sources are `cell_reader` (the reader role of a configured cell listed the
Runtime) and `organization_registry` (a record of the discovery registry names
it). The join is on the Runtime ARN, so a Runtime seen by both is one agent. A
Runtime that only the discovery registry sees is listed with its ARN, account,
Region, name (from the ARN) and inbound authorizer. This is the normal case
for an account the portal has no cell in. Such an agent has
`reader_status: "none"`, and every per-cell read degrades instead of failing:
its Runtime status is `unknown`, its traces, metrics and containment state
answer with "There is no reader in this agent's account, ...", and its
`inactive` and `contained` flags are null. `account_alias` is the configured
alias of the agent's account, or null when none is configured (`account_id`
is always there). If the discovery registry cannot be read, the inventory is
still served from the cell readers.

Gateways no reader read. The organization registry also detects Tool
Gateways. One that a cell reader read as well is one gateway, with both
sources in `detection_sources`. One that only the registry detected is listed
with what the detection says and nothing more:

- **What it has:** its id and ARN, a name taken from the ARN, the account
  (`account_id`, and `account_alias` when one is configured), the Region, and
  the authorizer type and protocol from the detection's provenance (null when
  the registry's record does not carry them). `detection_sources` is
  `["organization_registry"]` and `lifecycle_state` is `discovered`.
- **What it does not have:** targets, a tenant, a status, a policy engine.
  `cedar_enforcement_mode` is `unknown`, never `none`: "no policy engine" is
  not claimed for a gateway whose policy cannot be read. The fleet summary
  counts it under `unknown`, and an agent that names it is not given the
  `GATEWAY_POLICY_NONE` reason.
- **Why, in `reader_status` and in a sentence (`detail`):** `none` ("There is
  no reader role in this gateway's account, so its targets, its policy engine
  and its policies cannot be shown."), `unreachable` (the reader role could
  not be used) or `not_listed` (the reader works but did not list it; it may
  have been deleted since it was detected). A gateway a reader read has
  `reader_status: "ok"`.
- **It never takes the place of a gateway a reader read.** A detection is
  keyed by an ARN that whoever registered it wrote. One that carries the id
  of a listed gateway under another ARN (another spelling, another account)
  is left out: what a reader read stands, in the list and under
  `/mcp-servers/{id}`.
- **Its three sub-resources answer 200, never an error:** `/policies` with no
  policies and the sentence in `warnings`, `/policy-enforcement` with
  `unknown` and the sentence in `detail`, `/grants` with an empty list.
- **In the governance graph** it is a node (its metadata carries
  `reader_status` and `enforcement_mode: "unknown"`), and no edge is drawn to
  it, even when a registration names it: an edge says who can call a gateway
  and whether a policy stands between, and neither is known. The agent's own
  `/agents/{id}/mcp-grants` still lists the gateway its registration names.

Things to know about the data:

- Cost is not available from CloudWatch. Every `cost_usd` is `0` and metrics
  responses carry `cost_available: false`. That is usage telemetry, and it
  stays as it is. Billed cost is a read of its own
  ([Billed cost](#billed-cost)).
- Trace and metric queries wait a bounded time. If a query is still running,
  the response carries what is available and a `warnings` list.
- Grants are derived, not stored. A registered agent links to the gateway named
  in its record. A discovered runtime links to a gateway only when its
  configured gateway URL, or its tenant, agent and environment tags, match one.
- The default Tool Gateway authorizes with AWS IAM, so there are no per-user
  grants to show.
- `/observability/metrics` with `scope=platform` (the default) requires the
  `platform` role and is `403` otherwise. `scope=tenant` is open to every
  mapped role. Whatever `scope` is asked for, the answer holds the agents the
  caller reads (see [Read scope](#read-scope)), and its `read_scope` says
  which.
- `stage` on `/agents/{id}/runtime` and `/agents/{id}/deployments` selects an
  environment. An agent has one environment, so any other value answers
  `not_deployed` or an empty list.
- `/fleet/health` shows `accountAlias` from the cell configuration. Without
  one it shows a masked label (`account-` and the last four digits), never the
  full account id. `agent_ref` is the `Agent.id` to link to, when known.

The agent governance document is defined in
[schemas/agent-governance-1.0.json](schemas/agent-governance-1.0.json), the
golden-path catalog in
[schemas/golden-paths-1.0.json](schemas/golden-paths-1.0.json), and the
onboarding descriptor in
[schemas/agent-onboarding-1.0.json](schemas/agent-onboarding-1.0.json).

## Read scope

Every read is made for a scope that is derived from the caller. A product
team reads its own tenants; the central roles read the fleet. Reading wide
gives no authority: every action is still bound to the tenants the caller
holds.

| Portal role | Reads |
| --- | --- |
| `platform`, `security`, `sre`, `finops` | The fleet |
| `developer`, `approver` | The tenants of the caller's groups in `PORTAL_GROUP_TENANT_MAP` |
| `readonly` | The tenants of the caller's groups. The fleet when one of its groups is mapped to `"*"`, which is how an auditors' group reads everything and can do nothing |

A caller in several groups reads the widest of what they give. The portal
role is the single highest one (`PORTAL_ROLES` orders them), and the read
scope is decided on every group: a member of a `finops` group who is also in
an `approver` group has the role `approver` and still reads the fleet. The
authority stays that of the role and of the tenants the groups hold.

`PORTAL_READ_SCOPE` chooses the mode for the deployment: `tenant` (the
default, also when the variable is not set) applies the table; `fleet` makes
every mapped role read the fleet, which is right for an organization with
one tenant or one that wants an open inventory. Any other value is a
configuration error. With `tenant` and no tenant map, a role that reads by
tenant holds no tenant and reads nothing, and so does a caller whose groups
the map does not name: nothing is silently wide.

**Whose an item is.** The rules are pure and live in
`portal_api/read_scope.py`.

| Item | Belongs to | Read by |
| --- | --- | --- |
| Agent with a Runtime in a place that has cells | The tenant of the place: the tenant of the cells configured for the Runtime's account and Region, and in an account several tenants share, the Runtime's own `tenant-id` tag when it names one of them. This is `authorities.tenant_for`, the rule that also decides who may contain the agent. When the tag does not say (no tag, the key in more than one spelling, a tenant the place does not host, a Runtime that was not read), every tenant hosted there. Together with the tenant its registration claims, when it is registered | A caller who holds every one of them |
| Agent with no Runtime, or a Runtime ARN in an account with no cell where nothing detected a Runtime | The tenant its registration claims | A caller who holds it |
| Runtime that was detected in an account with no cell (by the organization registry), registered or not | No tenant | Fleet readers alone. When a registration names it, the tenant that registration claims reads the registration as an agent with nothing of the Runtime: `inventory_state` `registered_only`, no detection source, no authorizer. That is the answer a registration gets whose Runtime nobody detected, so it does not say whether a Runtime exists at that ARN |
| Tool Gateway | The tenant of its place, by the same rule and its own tag. None in an account with no cell | A caller who holds it; fleet readers alone when it has none |
| Registration (`/registrations*`) | The `tenantId` of its document | A caller who holds it |
| Registration history | The tenants its events name. It works for a deleted record | A caller who holds every tenant named, when at least one is named |
| Cell (`/fleet/health`, the Omni domains of `/fleet/summary`) | The cell's tenant | A caller who holds it |
| Posture sources of an account and Region (`/fleet/posture`) | The tenants whose cells run there | A caller who holds one of them. The two counts of findings are of the agents the caller reads there |
| Account that several tenants share (`/fleet/shared-accounts`, `shared_account` on the containment view) | The tenants whose cells run there | A caller who holds more than one of them, and is told of those alone |
| Node of the Omni Context Graph | The agent it matches | A caller who reads that agent. A node that matches no agent of the fleet is shown when its Runtime runs in a place that hosts exactly one tenant, which the caller holds. A node with no Runtime ARN is shown to fleet readers alone |
| Billed cost of an agent (`/cost/agents/{id}`) | The agent | A caller who reads that agent. The answer holds the cost that carries the two tags of the agent's Runtime and the budget of its own tenant, and nothing else of the account |
| Cost of the fleet (`/cost/summary`) | Every account with a cost reader | A caller one of whose groups gives the `finops` or the `platform` role. Both read the fleet; a view that reads by tenant is refused |
| Production approval of a pipeline and its evidence (`/agents/{id}/evals/runs`) | The agent whose cell names the pipeline | A caller who reads that agent, like the executions beside it. What the caller may do about it follows the tenants the caller holds, never what the caller reads: a fleet reader who does not hold the pipeline's tenant is shown the approval and cannot decide it |
| Release decisions and approved proposals of a Workstream | The tenant of the cell | A caller who reads an agent of that cell. Another Workstream's are never read for the caller, except to say whether the caller proposed a change the same pipeline releases |
| Change proposal (`/proposals*`) | The tenant of its Workstream, as the cells' configuration gives it: a proposal's id names the Workstream | A caller who holds it. Only the proposals of such Workstreams are read, so what a caller is sent does not depend on what another tenant proposed |

So a registration that claims tenant A for a Runtime in the cell of tenant B
is read as an agent only by someone who holds both, and an untagged Runtime
in a shared account only by someone who holds every tenant there. The
registration itself stays readable to tenant A under `/registrations`: it is
A's record, and it holds only what A wrote.

**A tag in more than one spelling names no tenant.** The portal takes the
tenant of a Runtime or of a Tool Gateway from its own tags in one place
(`tenant_tag` in `portal_api/authorities.py`): the value of the key
`tenant-id`, in that spelling and in no other. A resource whose tags hold
the key in more than one spelling, compared without regard to case
(`tenant-id` beside `Tenant-Id`, say), names no tenant, whatever the values
are and also when they are equal. It is then treated exactly as a resource
that carries no such tag:

- in a place several tenants share it is read by the fleet readers and by
  a caller who holds every tenant of the place, and by nobody who holds one
  of them. It answers "Agent not found" to everybody else and is not
  announced, as an untagged Runtime is not;
- it is shown under no tenant (`tenant_id` is `null` on a Runtime that has
  no registration and on a Tool Gateway), and is linked to no cell and to
  no Tool Gateway by its tags;
- only the `platform` role contains and releases it, and the refusal says
  why ([Containment](#containment));
- it is no Workstream's Tool Gateway for a change proposal;
- the billed cost under its tags is shown only to a caller who holds every
  tenant of its account ([The billed cost of one agent](#the-billed-cost-of-one-agent)).

In a place of one tenant, who reads the resource and who contains and
releases it do not change: the place says whose it is. The rest of the
list holds there too, because it follows the tags: `tenant_id` is `null`,
the tags link it to no cell and to no Tool Gateway, it is no Workstream's
Tool Gateway, and where another tenant holds the account in another
Region its cost is shown only to a caller who holds every tenant of the
account. The key in another spelling alone (`Tenant-Id` and no
`tenant-id`) named no tenant before and names none.

Why: AWS IAM reads a tag key in a condition key without regard to case
(IAM User Guide, "IAM JSON policy elements: Condition"). Measured on
2026-11-30, with the statements of the tenant-tag guard as an identity
policy: where a request or a resource holds `tenant-id` and another
spelling of it, IAM read the tenant from the other spelling. The portal
read the key as it is spelled, so one resource named two tenants, one for
IAM and one for the portal. The statements of the guard refuse a tag
request, and the create of a Runtime, a harness or a Tool Gateway, that
names the tag under another spelling, so that a request the guard binds
makes no such resource (what was measured of them is said where the guard
is defined, `packages/organizations/src/scps/scp-14-tenant-tag-guard.ts`).
This rule is the second line behind them, and the only one for a resource
that carries a second spelling from before the guard was attached, or in
an account without it. Remove the other spelling from such a resource:
until then only `platform` acts on it. Do that before the guard is
attached to the resource's account. Under an attached guard its spelling
statement refuses a removal of the other spelling alone to everybody the
policy binds. There, a principal of the tenant that the other spelling
names removes both keys in one request, and a principal without a tenant
tag assigns the tenant again once that removal is seen; or the guard is
detached for the repair. On a resource that carries both spellings that
removal follows from the statements and from which spelling IAM was
measured to read; it was not sent.

**An agent answers under its Runtime's id too.** An agent's id is its
registration's record id, or its Runtime's id while it has no registration.
A Runtime that was detected first and registered afterwards keeps answering
under the Runtime id it was known by, on `/agents/{id}` and every route
under it; the `id` in the answer is the record id. Only an agent the caller
reads is found that way: for anyone else that id is 404 as before.

**An agent that is left out because its account could not be read.** In an
account several tenants share, a Runtime belongs to the tenant its
`tenant-id` tag names. When the reader of that account fails, the tag is not
known, so an agent registered there is read only by a caller who holds every
tenant of the account: a caller who holds only the tenant the registration
claims does not see it for as long as the cached inventory lasts. That is
said, to that caller and to nobody else:

- `/fleet/summary` adds to `warnings`: "N registered agent(s) of your
  tenants are not listed: the account their Runtime runs in could not be
  read, so it is not known which tenant each Runtime belongs to. Their
  registrations are still listed."
- `/agents/{id}` and every route under it answer 404 with `detail` "This
  agent is not shown for now: the account its Runtime runs in could not be
  read, so it is not known which tenant the Runtime belongs to. Its
  registration can still be read."

It tells the caller nothing new: the account hosts a tenant the caller
holds, so its failure is already among the unreachable accounts of the
caller's summary, and the registration is the caller's own. `/agents` is a
bare list and carries no warning; the summary does. An agent that is left
out because of what its tag says while the account is read (no tag, the
key in more than one spelling, or another tenant's) is not announced, and
answers "Agent not found". A reader
role that cannot read tags at all leaves every Runtime of a shared account
untagged for good; that is a permission to fix, and it is not announced
either.

**Reference gateways.** A Tool Gateway of a tenant the caller does not hold,
which an agent the caller reads links to, is returned as a reference:
`reference: true`, and `detail` is "This Tool Gateway is not in a tenant you
hold. Its policy mode and the tools your agents subscribe to are shown; its
targets, policies and callers are not."

- **Kept:** id, name, Region, gateway id and ARN, policy mode, lifecycle
  state, status, authorizer type, protocol, detection sources,
  `reader_status`, and the two dates.
- **Tools:** only the tools the caller's agents subscribe to
  (`subscribed_tool_ids` of their registrations, matched on the catalog's
  tool id), each without its target name, type and status.
- **Not kept:** description, endpoint and gateway URL, tenant, agent and
  environment, account id and alias, policy engine id and ARN.
- **Its sub-resources:** `/policies` answers an empty set with the sentence
  in `warnings` and no engine id, and the gateway's cell is not asked for
  anything. `/policy-enforcement` gives the mode and the sentence. `/grants`
  lists the caller's agents that link to it, as it does for every gateway.
  `/promotion-check` reads nothing either: the decision counts of a gateway
  are those of every caller of it, so a reference whose engine only logs
  answers `not_readable` with a sentence, and no engine id
  ([Policy views](#policy-views)).
- **In `/agents/{id}/tool-access`** it is listed with its policy mode and the
  tools the agent subscribes to. Its policies are not read: each tool carries
  what the mode alone says, and no engine id, target or action name.
- **Elsewhere:** the governance graph keeps the node (no tenant in its
  metadata; `metadata.reference: true` and `metadata.detail` with the
  sentence, two keys no other node carries) and the edge, with `has_policy`
  as it is. `/fleet/summary` does
  not count it as a gateway. In the evidence document it contributes its
  name and policy mode and a line in `limitations`, and no policy hashes.
- A link comes from what a registration claims, so naming a gateway never
  yields more than this. A gateway nobody the caller reads links to is
  absent, and answers 404.
- A link counts for the gateway whose ARN it names, never for one that only
  shares its id. A registration can name a gateway ARN in an account with no
  cell, and such an ARN can end in the id of a listed gateway of another
  tenant. That link is kept on the agent under the ARN it wrote
  (`mcp_server_ids`, the graph's edge and an unresolved node, the grants of
  the agent) and resolves to nothing: no reference, no policy mode, no
  tools, and no part in the agent's risk (`unmistakable` in
  `portal_api/mappers/graph.py`, applied once when the inventory is loaded,
  for fleet readers as well).

**An item outside the scope answers as one that does not exist.** `404` with
the body an unknown id gets ("Agent not found", "MCP server not found",
"Principal not found", "Registration not found", "No history for this
registration", "Cell not found", "Proposal not found"), on the item's route
and on every route under it. A filter (`tenant_id=`) never widens the scope.

**How an answer says it is scoped.**

- Header `X-Portal-Read-Scope: fleet | tenants` on every answer to a caller
  with a mapped role, including a 404, the export and the evidence download.
  It is absent on `/health`, on 401, and on the 403 of an identity with no
  mapped group. It is exposed to cross-origin scripts.
- `read_scope: { mode: "fleet" | "tenants", tenants: string[] }` in
  `/users/me` and in the aggregate documents: `/fleet/summary`,
  `/fleet/health`, `/fleet/posture`, `/governance-graph`,
  `/observability/metrics`, `/omni/observed-services`,
  `/catalog/golden-paths`, `/me/agents`, `/cost/summary`, and
  `generated_by.read_scope` of the evidence document. `tenants` is sorted,
  and empty for `fleet` (not limited to any)
  and for a caller who holds none. Lists stay bare arrays and rely on the
  header.
- `/users/me` also cuts `tenants` (the name list) to the tenants the caller
  reads.
- Totals are those of the scope. No answer counts, or hints at, what the
  scope leaves out.

**One choke point.** The routes get the service through one dependency
(`portal_api.deps.Service`), which binds it to the caller's scope.
`PortalService.inventory()` narrows the cached fleet inventory to that
scope, and every agent, gateway, graph, summary, export, metrics,
evidence, golden-path adoption, "my agents", tool access, promotion
check, security posture, data access and billed cost read goes through it. The
reads that do not (registrations, their
history, fleet health, the Omni hand-off, the change proposals) apply the
scope themselves. A
service that is bound to no scope refuses every one of these reads
(`ScopeRequired`, answered 500 "Portal configuration error"), so a route
that reached the service another way would serve nothing, not the fleet.
The cache always holds the fleet, whoever asked first, and risk is assessed
on the fleet: the risk of an agent can depend on the policy mode of a
gateway the caller sees only as a reference.

`tests/test_read_scope_routes.py` walks every GET route of the application.
A new route fails it until it is classified in
`tests/read_scope_world.py::ROUTE_SCOPE` as `tenant`, `global`, `self` or
`public`, and a new public method of `PortalService` fails
`tests/test_read_scope.py` until it is classified as scoped, global or a
loader.

Things to know:

- **A registration can hide a Runtime from its own tenant.** A record of
  tenant A that names a Runtime in the cell of tenant B makes that agent
  readable only to someone who holds both, so tenant B no longer sees it in
  `/agents`. The registrar and the approver refuse such a record
  (`REG-13-N`); one written into the registry by other means has this
  effect. Fleet readers see it, with both tenants.
- **In a shared account the `tenant-id` tag decides who reads** a Runtime's
  traces, metrics and incident state, as it decides who may contain it.
  Protect the tag as "Containment" says. Whether the blueprint's guard of
  the tag is attached to such an account is reported
  ([Accounts that several tenants share](#accounts-that-several-tenants-share)).
  A Runtime or Tool Gateway that carries the key in more than one spelling
  names no tenant, as said above.
- **A by-id read of an agent outside the scope still asks the audit trail**
  when the id has the shape of a record id, as it does for an id that does
  not exist ("How fresh a read is"). Nothing of it is returned.
- **What is counted beyond one agent is counted as the caller reads.** Three
  numbers and one fact of the posture reads and the shared accounts are
  about more than the agent asked for: the other Runtimes on its role, the
  account's other findings, the findings of a row of `/fleet/posture`, and
  whether an account is shared. Each is worked out over what the caller
  reads, by one rule for every caller, so none of them changes with a
  tenant the caller does not hold. A finding about the role of an agent the
  caller does not read is in no count the caller is sent, and a caller who
  holds one tenant of a shared account is not told that others are there.
  The posture snapshot of an account is read once for all of its Runtimes,
  whoever asked first, and cut for each caller.

## Golden paths and "my agents"

Two reads for product teams. Neither needs an AWS resource or an IAM action
of its own.

### The golden-path catalog

A golden path is a template a Platform team publishes for product teams,
with versions and a support window for each. The catalog is one file. In the
blueprint it is `blueprints/golden-paths.json`, and [`build.sh`](#build) puts
it in the package as `dist/catalog/golden-paths.json`:

```json
{
  "schema": "agenticai.golden-paths/1.0",
  "paths": [
    {
      "name": "agenticai-task-agent",
      "title": "Task agent",
      "framework": "strands",
      "kind": "task",
      "bestFit": "Deterministic business task",
      "directory": "blueprints/agenticai-task-agent",
      "versions": [
        { "version": "1.0.0", "released": "2026-01-15", "supportedUntil": null, "deprecated": false, "notes": "" }
      ]
    }
  ]
}
```

- `name` is the value a registration puts in `golden_path.name`, and
  `version` the value it puts in `golden_path.version`. Both are compared as
  written, letter for letter.
- `kind` is the `--kind` of `agenticai init`: `task`, `chatbot`,
  `langgraph`, `crewai` or `multi-agent`.
- `released` is the day the version is released. A day that has not come
  yet announces the version: until then its status is `not_released`, it
  is never the latest of its path, and a registration that declares it is
  not on a supported version.
- `supportedUntil` is the last day of support. `null`, or no such field,
  means that no end of support is published. `deprecated` and `notes` are
  optional.
- It is a file and not an environment variable, because AWS Lambda limits
  the environment of a function to 4 KB in total, and `PORTAL_CELLS` already
  takes a part of that which grows with every cell.

The contract is [schemas/golden-paths-1.0.json](schemas/golden-paths-1.0.json).
The reader (`portal_api/golden_paths.py`) applies the same rules, and also
refuses what a JSON Schema cannot state: a date that is not a day of the
calendar, an end of support before the release date, a golden path listed
twice, a version listed twice in one golden path, and a directory that leaves
the repository (a `..` segment). The file may hold at most 100 golden paths
of at most 100 versions each, in at most 256 KB.

`GET /catalog/golden-paths` answers:

```ts
interface GoldenPathCatalog {
  generated_at: string;
  paths: {
    name: string; title: string; framework: string; kind: string; best_fit: string; directory: string;
    versions: {
      version: string;
      released: string;                 // YYYY-MM-DD
      supported_until: string | null;   // YYYY-MM-DD; null: no end of support is published
      status: 'supported' | 'deprecated' | 'unsupported' | 'not_released';
      latest: boolean;                  // the version of this path that was released last, as of today. Never one that is not released yet
      days_left: number | null;         // days until the end of support, 0 on its last day; null without a published end, after it, and before the release
      notes: string;
      agents: number;                   // agents the caller reads that declare this version
    }[];
  }[];
  adoption: {
    agents_total: number;
    by_class: Record<'supported' | 'deprecated' | 'unsupported' | 'not_released' | 'not_in_catalog' | 'not_declared', number>;
    on_supported_version: number;         // supported + deprecated
    share_of_all_pct: number | null;      // of agents_total, one decimal; null when there is no agent
    share_of_declared_pct: number | null; // of the agents that declare a golden path; null when none does
    not_in_catalog: { agent_id: string; name: string; declared: { name: string; version: string } }[]; // at most 50
  };
  basis: 'declared';
  warnings: string[];
  read_scope: { mode: 'fleet' | 'tenants'; tenants: string[] };
}
```

The status of a version is worked out for the day of the request, in UTC,
which is the day `generated_at` carries. In this order:

| `status` | When |
| --- | --- |
| `not_released` | The version's `released` date is after today: the catalog announces it, and it is not there yet, whatever else the catalog says of it. On its release day it is a released version |
| `unsupported` | The end of support has passed: a version is `unsupported` once `supportedUntil` has passed. The last day of support is still supported |
| `deprecated` | The catalog flags the version `deprecated`, and its end of support has not passed. A deprecated version is still supported |
| `supported` | Every other version, also one with no end of support published |

`latest` marks the version of a path with the newest `released` date among
the versions that are released (of two released on one day, the one listed
later), whatever its status. A version that is not released yet is never
the latest, however far ahead its date: a form that offers the latest
version first must not offer one nobody can start from. A path whose
versions are all announced for later has no latest version. `days_left` is
null when no end of support is published, when it has passed, and for a
version that is not released yet.

**The support class of an agent.** Every agent (`/agents`, `/agents/{id}`)
carries `golden_path_support`, the class of what its registration declares in
`governance.golden_path`:

| `golden_path_support` | Meaning |
| --- | --- |
| `supported` | The declared version is in the catalog and supported |
| `deprecated` | The declared version is in the catalog, still supported, and flagged for replacement |
| `unsupported` | The declared version is in the catalog and its end of support has passed |
| `not_released` | The declared version is in the catalog, and its release date has not come yet. It is not counted as a supported version |
| `not_in_catalog` | The registration declares a golden path or a version the catalog does not list |
| `not_declared` | The agent has no registration, or its registration declares no golden path |

It is `null` on an agent whose `obligations_closed` is true (the class does
not apply to a retired registration with nothing deployed), and on every
agent when the catalog of the deployment cannot be read. It is declared, not
verified: it says what the registration, or the pipeline that publishes the
record, states. Nothing checks it against the image that is deployed, and
`basis: "declared"` says so in the answer. The class does not enter the risk
of an agent.

**Adoption.** The counts are over the agents the caller reads, and
`read_scope` says which those are. Agents whose obligations are closed are
not counted, as the fleet summary does not count their flags: `agents_total`
is the caller's own list of agents (`/agents`) without them, and the six
classes add up to it. `on_supported_version` counts `supported` and
`deprecated`, and no agent that declares a version that is not released
yet. The two shares have different denominators: all the agents
counted, and the agents that declare a golden path (every class but
`not_declared`). Each is `null` when its denominator is zero, never `0`.
`not_in_catalog` names at most 50 agents, and a line in `warnings` says when
there are more. `warnings` also carries the sentences of the fleet summary
when a source of the inventory was not read (a cell account, the
organization registry, or an agent withheld for an unread account), followed
by "Agents known only from a source that was not read are missing from the
adoption counts."

**When the catalog cannot be read.** `/catalog/golden-paths` answers `500`
with the reason, before any cell is read: "Portal configuration error: the
golden-path catalog (catalog/golden-paths.json) is not in the package. Build
the API with build.sh" for a package without one, and for a file that breaks
the contract a sentence that names the place, for example "Portal
configuration error: the golden-path catalog is invalid:
paths[0].versions[1].released is not a day of the calendar". Nothing else
fails with it: the inventory is served, every agent has
`golden_path_support: null`, and the reason is logged at each inventory
load. `build.sh` refuses to build a package with such a catalog, so this is
what a package built another way shows. The catalog is read once per
execution environment.

**Export.** `/agents/export` ends with three columns, `golden_path_name`,
`golden_path_version` and `golden_path_support`: what the registration
declares, as written, and its class. They are empty for an agent that
declares nothing, and the class is empty where it is `null`. They were added
after `review_by` and `last_reviewed_at`, at the end.

### My agents

`GET /me/agents` lists the caller's own agents among those the caller reads:

```ts
interface MyAgents {
  matched_by: { groups: string[]; tenants: string[] };
  agents: {
    agent_id: string; name: string; tenant_id: string | null; environment: string | null;
    lifecycle_state: string; inventory_state: string; risk_level: string; contained: boolean | null;
    golden_path: { name: string; version: string } | null;
    golden_path_support: string | null;
    pipeline: {
      state: 'ok' | 'no_cell' | 'no_pipeline_configured' | 'no_executions' | 'unreadable';
      error_code: string | null;        // with unreadable: the error code and nothing else
      pipeline_name: string | null;
      execution_id: string | null;
      status: string | null;            // the pipeline service's own word: Succeeded, Failed, InProgress, ...
      evaluation_gate_status: string | null;
      started_at: string | null;
      source_revision: string | null;
      source_summary: string | null;    // the beginning of the revision's summary, at most 200 characters
    };
  }[];                                  // at most 50, by name
  truncated: boolean;                   // more agents match than are listed
  note: string;
  read_scope: { mode: 'fleet' | 'tenants'; tenants: string[] };
}
```

An agent is the caller's own when one of these holds:

- its registration's `owner_group` is one of the caller's groups, as the
  token carries them (`matched_by.groups`);
- it belongs to the tenants those groups hold by name in
  `PORTAL_GROUP_TENANT_MAP` (`matched_by.tenants`). Whose an agent is, is
  decided by the rule that decides what a tenant reads
  ([Read scope](#read-scope), "Whose an item is"): where its Runtime runs,
  together with the tenant its registration claims.

So a caller who reads by tenant gets every agent it reads, and a caller who
reads the fleet gets the agents it would read by tenant, plus the ones its
groups own. `"*"` names no tenant: a `platform` group, or an auditors'
group, that holds every tenant matches nothing by tenant, or the list would
be the fleet. The list is a filter over what the caller reads and never an
access rule: an owner group does not bring an agent of another tenant into
the view of a caller who reads by tenant. `note` says this in a sentence:
"This list is a filter over the agents you are shown, not an access rule. It
holds the agents whose owner group is one of your groups, and the agents of
the tenants your groups hold by name." An empty list still carries
`matched_by`, so the page can say what was looked for.

The pipeline of a row is the Workload pipeline of the agent's cell
(`pipelineName` in `PORTAL_CELLS`), read in the platform account with the
two AWS CodePipeline actions `/agents/{id}/evals/runs` uses. A pipeline is
two requests: the list of its ten most recent executions, and the actions of
the one that started last, for its `EvaluationGate` action. The newest is
chosen by its start time and not by its place in that list, because the
service does not document the order of the list.

| `pipeline.state` | Meaning |
| --- | --- |
| `ok` | The newest execution is shown. `evaluation_gate_status` is null when the `EvaluationGate` action did not run in it |
| `no_cell` | No configured cell has this agent's tenant, agent id and environment, so the portal does not know its pipeline |
| `no_pipeline_configured` | The agent's cell names no pipeline |
| `no_executions` | The pipeline has no execution to show |
| `unreadable` | One of the two requests failed. `error_code` holds the error code of the failure, for example `AccessDeniedException`, `ThrottlingException` or `PipelineNotFoundException`, and no message. An execution whose actions could not be read is `unreadable`, never an execution whose gate did not run |

Bounds: at most 50 agents are listed, in the order of `/agents`, and
`truncated` says when more match. Only the pipelines of the listed agents'
cells are read, four at a time, and a pipeline that cannot be read never
fails the list. On a cold cache one request therefore makes, for each
distinct pipeline among the rows, one `ListPipelineExecutions` call and one
`ListActionExecutions` call (one more for each further page of the newest
execution's actions): about 100 calls for 50 rows with a pipeline each, and
none for `PORTAL_CACHE_TTL_SECONDS` afterwards. A failed read is not kept.
The release evidence of an agent keeps its own read of the pipeline, which
holds every recent execution.

Not in this list, because the portal holds no source repository credential:
pull requests, checks and anything else of the repository behind a pipeline.

### The onboarding descriptor

[schemas/agent-onboarding-1.0.json](schemas/agent-onboarding-1.0.json) is the
contract of the file the portal's onboarding intake builds in the browser: the
tenant, agent and workstream ids, the golden path and its version, the kind
to scaffold, the owner group, cost centre, business purpose, risk class and
data classification, and who asked and when. The person downloads it, or
opens a pull request for it under their own identity in the repository host.
No API receives it and nothing here reads it: the schema is shipped so that
an adopter can check such a pull request. Its identifier patterns are those
of `agenticai init`, and its classes and lengths are those of the agent
governance document, so a descriptor can become a registration.

## Policy views

Two reads about the policy engine of a Tool Gateway. Both are analysis: they
read what the cell reader reads and change nothing. The policy mode of a
gateway and the tools an agent subscribes to are defined as code and applied
by the cell's pipeline.

### Effective access per tool

`GET /agents/{id}/tool-access` says, for each Tool Gateway the agent is
linked to and each tool of it, what the gateway's policy engine decides for
a call by this agent.

**One layer, and the others are named.** The policy engine is one of the
things that decide whether a call succeeds. The answer always lists the
ones it does not look at, in `not_evaluated`:

- the identity policy of the role the agent's Runtime runs as;
- the resource policy of the Tool Gateway;
- service control policies of the organization (SCP-10 in the blueprint);
- the resource policy of each tool's Lambda alias;
- the policy a tool's own function evaluates (the in-Lambda Cedar wrapper).

So `allowed` means that the policy engine permits the call, not that the
call succeeds.

**Nothing is guessed.** The policy engine denies by default, and a forbid
overrides every permit. A verdict is therefore given only when every policy
that decides is a permit this code reads in full. Those are the three forms
that `composeAgentCorePolicyDefinitions` compiles
(`packages/platform-tool-catalogue/src/tool-catalogue.ts`), ported strictly
as `parse_permit` in `portal_api/mappers/tool_access.py`:

| Principal clause of the permit | It applies to |
| --- | --- |
| `principal == AgentCore::IamEntity::"arn:<partition>:sts::<account>:assumed-role/<role>"` | A caller that runs as that role |
| `principal is AgentCore::OAuthUser` | Every user the gateway authenticates |
| The same, with `when { ... }` holding one or more `(principal.hasTag("cognito:groups") && principal.getTag("cognito:groups") like "*\"<group>\"*")` joined by `\|\|` | Users in one of those groups |

Each with `action == AgentCore::Action::"<target>___<tool>"` and
`resource == AgentCore::Gateway::"<gateway ARN>"`, and a statement may hold
several such permits. White space between tokens is free, as it is in Cedar;
everything else is exact. One policy that is anything else makes every tool
of its gateway `not_analysed` and `unknown`, and the reason names the
policy: a forbid, a permit of another shape, any other condition, a comment
or an annotation, a policy that is not in status `ACTIVE`, a policy that is
not stored as Cedar, a statement longer than 100,000 characters.

A policy is stored as Cedar when its definition holds the statement under
`cedar` (`definition_form: "cedar"` on `/mcp-servers/{id}/policies`). The
service also stores a statement under `policy`, in its own policy language,
which has conditions Cedar does not (`when guardrails { }`,
`when temporal { }`). Such a statement is shown on the policies read with
its text and its effect, and it is never analysed here, also when its text
reads like one of the three permits: the blueprint's compiler writes Cedar,
and a policy in the other form is one somebody else wrote.

**How a tool is decided.**

| Case | `policy` (`principal_match`) | `effective` |
| --- | --- | --- |
| The link resolves to no gateway of the inventory, or no reader read the gateway | No tool is listed. `enforcement_mode` is `unknown`, and `warnings` says why | |
| The gateway has no policy engine | `not_evaluated` | `allowed_unenforced` |
| A policy of the engine is not read as a permit | `not_analysed` | `unknown` |
| The policies could not be read: the error code is in `warnings` | `not_evaluated` | `unknown` |
| The tool's target does not list its tools (no inline tool schema), so no action name is known | `not_evaluated` | `unknown` |
| No permit names the tool's action on this gateway | `no_permit` (`none`) | `denied` |
| AWS IAM gateway, and a permit names the role the agent's Runtime runs as | `permit` (`runtime_role`) | `allowed` |
| AWS IAM gateway, and the permits name other roles only | `no_permit` (`none`) | `denied` |
| AWS IAM gateway, permits name roles, and the Runtime's role is not known | `permit` (`unknown`) | `unknown` |
| JWT gateway, and a permit is for every user | `permit` (`any_oauth_user`) | `allowed` |
| JWT gateway, and the permits are for groups only | `conditional` (`oauth_groups`, with `groups`) | `conditional` |
| A permit is for a kind of caller this gateway's authorizer does not produce, and no other permit allows the call | `permit` (`unknown`) | `unknown` |
| The gateway's authorizer is neither AWS IAM nor a JWT, and a permit names the action | `permit` (`unknown`) | `unknown` |

While the engine only logs (`log_only`) nothing is blocked: `effective` is
`allowed_unenforced`, and the verdict of the table is in `would_be`
(`allowed`, `conditional`, `denied` or `unknown`). In every other mode
`would_be` is null.

Things to know:

- **Which permits can apply follows from the gateway's authorizer.** A
  gateway that authorizes with AWS IAM presents its caller to the policies
  as `AgentCore::IamEntity`, whose id is the caller's ARN without the session
  name. One that authorizes with a JWT presents an `AgentCore::OAuthUser`.
  So a permit for users is never counted for an agent on an IAM gateway,
  and a permit for a role never on a JWT gateway. It is not counted against
  it either: unless another permit allows the call the answer is `unknown`.
- **On a JWT gateway the verdict is about users, not about this agent.**
  `allowed` means every authenticated user, `conditional` the users in
  `groups`. Which user an agent calls for is not known here.
- **The role the Runtime runs as** is `roleArn` in the answer of
  `GetAgentRuntime`, which the cell reader reads for the inventory anyway.
  It is kept in the inventory, matched against the roles the permits name,
  and never returned. The name a gateway knows a caller by is
  `arn:<partition>:sts::<account>:assumed-role/<role name>`: the ARN of a
  role session never holds the role's path, so a role with a path is
  matched by its last segment. `runtime_role_known` is false when the role
  was not read (no Runtime, a Runtime that only the organization registry
  detected, a reader that may not call `GetAgentRuntime`): a tool that
  permits name roles for is then `unknown`, and a tool that no permit names
  is still `denied`, whoever calls.
- **A policy that is only logged is not a permit.** A policy whose own
  enforcement mode is `LOG_ONLY` is evaluated and logged by the service and
  never changes a decision. It is left out whatever it says, and `warnings`
  says how many were. A policy for which the service names no mode is
  `ACTIVE`, which is the service's default.
- **`declared`** says whether the agent's registration lists the tool in
  `subscribed_tool_ids` (matched on the tool's catalog id, or on its name
  when the catalog has no record of it). It is null for an agent with no
  registration: not known, not "not declared". `declared_not_deployed`
  holds the ids the registration lists that no tool of the gateway carries.
- **No sentence names an account.** Reasons and warnings speak of "the role
  this agent's Runtime runs as" and name policies by their name. A policy
  name is whatever its author chose.
- **Read scope.** An agent the caller does not read answers 404 as an
  unknown id does. A gateway of a tenant the caller does not hold (a
  reference) is listed with its policy mode and the tools the agent
  subscribes to, and its policies are never read for the caller: each tool
  is `not_evaluated`, with `allowed_unenforced` where the mode alone says
  so and `unknown` otherwise, and `engine_id`, `qualified_name`,
  `target_name` and `declared_not_deployed` are empty.
- **What it costs.** One `ListPolicies` for each linked gateway whose engine
  logs or enforces, kept for `PORTAL_CACHE_TTL_SECONDS` and shared with
  `/mcp-servers/{id}/policies`. A failure to read them is said on the
  gateway (`warnings`, and `not_evaluated` on its tools) and is not kept.

```ts
interface AgentToolAccess {
  agent_id: string;
  evaluated_at: string;
  runtime_role_known: boolean;
  gateways: {
    mcp_id: string; mcp_name: string;
    link_source: "registry" | "runtime_env" | "tags" | null;
    enforcement_mode: "none" | "log_only" | "enforce" | "unknown";
    engine_id: string | null;
    tools: {
      tool_name: string;
      qualified_name: string | null;        // <target>___<tool>
      tool_id: string | null; target_name: string | null; target_status: string | null;
      catalogue: string | null;             // approved | deprecated | <another record status> | not_registered
      declared: boolean | null;
      policy: "permit" | "conditional" | "no_permit" | "not_analysed" | "not_evaluated";
      policy_ids: string[];
      principal_match: "runtime_role" | "any_oauth_user" | "oauth_groups" | "none" | "unknown";
      groups: string[];
      effective: "allowed" | "conditional" | "denied" | "allowed_unenforced" | "unknown";
      would_be: "allowed" | "conditional" | "denied" | "unknown" | null;
      reasons: { code: string; text: string }[];   // one reason for each tool
    }[];
    declared_not_deployed: string[];
    warnings: string[];
  }[];
  not_evaluated: string[];                  // always the five layers above
}
```

Reason codes: `PERMIT_RUNTIME_ROLE`, `PERMIT_OTHER_ROLE`, `ROLE_NOT_KNOWN`,
`PERMIT_ANY_USER`, `PERMIT_GROUPS`, `NO_PERMIT`,
`PRINCIPAL_TYPE_NOT_COVERED`, `POLICY_NOT_ANALYSED`, `POLICIES_NOT_READ`,
`NO_POLICY_ENGINE`, `TOOLS_NOT_LISTED`, `REFERENCE`.

### The pre-promotion check

`GET /mcp-servers/{id}/promotion-check?days=7` says what a policy engine
that only logs decided in the last `days` days (1 to 14), so that a person
can judge what switching it to `ENFORCE` would block.

**Where the decisions are.** Gateway application logs do not include policy
decisions. A policy engine publishes them, by default, as Amazon CloudWatch
metrics in the namespace `AWS/Bedrock-AgentCore`: `AllowDecisions`,
`DenyDecisions`, `NoDeterminingPolicies` (requests denied because no policy
applied) and `MismatchErrors` (requests that at least one policy could not
be evaluated for), with the dimensions `PolicyEngine`, `TargetResource` (the
gateway), `ToolName` (`<target>___<tool>`), `OperationName`
(`AuthorizeAction` or `PartiallyAuthorizeActions`) and `Mode` (`LOG_ONLY` or
`ENFORCE`). Per-decision detail is in the gateway's spans, and only when
trace delivery is on for the gateway. This check does not read it:
`sources.spans` is always `none`.

**The read**, through the cell reader
(`policy_decision_metrics` in `portal_api/aws/cloudwatch.py`):

1. `ListMetrics`, once for each of the four metrics, for the series the
   gateway's policy engine has published. This is how a tool name is found
   that the gateway's configuration does not list.
2. Of those, only the series with exactly the five dimensions above are
   counted, where `Mode` is `LOG_ONLY` and `TargetResource` is this gateway.
   A metric is also published under fewer dimensions, as totals of the same
   requests: those are not added. The decisions of the same engine on
   another gateway, and of this gateway while its engine enforced, are not
   counted.
3. For every tool and operation of which one of the three decision metrics
   (`AllowDecisions`, `DenyDecisions`, `NoDeterminingPolicies`) was found
   that way, the other two are read as well, under the same dimension
   values, whether `ListMetrics` lists them or not. A tool that has only
   ever been allowed has one series, and its first denial is a new metric:
   `ListMetrics` can take 15 minutes to list it, and `GetMetricData`
   returns it at once.
4. `GetMetricData` sums each of them by the hour over the window, 500 series
   to a request. Each series comes back with a status, and only `Complete`
   says that every data point of the window is there.

The window is whole hours in UTC and ends with the running hour:
`window.from`, `window.to`, `window.days`.

**The verdict**, in this order:

| `verdict` | When |
| --- | --- |
| `not_applicable` | The gateway's mode is not `log_only`: it enforces, has no policy engine, or was not read by a reader (the mode is then `unknown`, and `warnings` says why). Nothing is read |
| `not_readable` | The decisions could not be read, not in a way that lets them be counted for this gateway, or not completely. `warnings` says why |
| `no_traffic` | The window holds no decision of the operation `AuthorizeAction`, which decides a single action |
| `would_deny` | Any decision of the window was a denial, of either operation: a `DenyDecisions` or a `NoDeterminingPolicies` count above zero |
| `clean` | Otherwise: decisions on single actions were counted, and none of either operation was a denial. `warnings` says what such a window cannot see (Timing, below) |

- `totals` sums both operations. `tools` has one row for each tool and
  operation that counted something, with `listed: false` for a tool name
  that no target of the gateway lists. `tools_not_exercised` holds the
  listed tools with no decision of either operation.
- `MismatchErrors` above zero is a warning and changes no verdict. So are
  tools that were not exercised, and tool names that are not listed.
- `check_sha256` is the SHA-256 of the answer as canonical JSON (sorted
  keys, no white space) without that field. It is set for `clean`,
  `would_deny` and `no_traffic`, so that two people can tell whether they
  looked at the same check: it is the same for the same gateway, window and
  counts, within the same hour.

**What the check cannot say.** The metrics name no caller. A denial that a
test made on purpose cannot be told from a caller that would break, and
`clean` covers only the requests that were made in the window: a caller or
a tool that was quiet is not covered. The check states counts, and a person
decides. A denial that no policy applied to may be counted in both
`DenyDecisions` and `NoDeterminingPolicies`, so the two totals are not to be
added.

**A count that was not read is never taken for zero.**

- A decision metric that the engine publishes, and by no series with
  exactly the five dimensions, cannot be told apart by gateway, mode and
  tool. The verdict is then `not_readable`, and the warning names the
  metric and the dimensions it was found with. The same for
  `MismatchErrors` leaves only `totals.mismatch_errors` null, with a
  warning.
- At most 2,000 series of one metric are listed for an engine. Beyond that
  the verdict is `not_readable` (for `MismatchErrors`: that total is null),
  and the warning says so.
- A series whose data Amazon CloudWatch did not return whole is not a
  series that counted nothing: a status other than `Complete`
  (`InternalError`, `PartialData` when no further page completes it,
  `Forbidden`), or no result at all. For one of the three decision metrics
  the verdict is then `not_readable`, with "Amazon CloudWatch did not
  return all the data of DenyDecisions for the window, so the check has no
  result." For `MismatchErrors` that total is null, with a warning. Such a
  read is not kept: the next request asks again.
- A read that fails gives `not_readable` with the error code, never an error
  answer. With an access denial the warning adds that the cell's reader
  role needs `cloudwatch:ListMetrics` and is to be redeployed: a reader
  that was deployed before this check existed lacks it.
- A policy engine outside the gateway's account and Region is not read:
  `not_readable`, with a sentence.

**When nothing is read at all.** For a gateway whose engine does not only
log, and for a gateway of a tenant the caller does not hold (a reference):
its decision counts are those of every caller of the gateway. A reference
whose engine only logs answers `not_readable` with "This Tool Gateway is not
in a tenant you hold. Its decision counts cover every caller of the gateway,
so they are not shown to you.", and no engine id. A gateway the caller does
not read at all answers 404 as an unknown id does.

**Timing.** `ListMetrics` returns no metric that has reported nothing in the
past two weeks, which is why the window is 14 days at most, and a new metric
can take up to 15 minutes to be listed. A tool's first denial is such a
metric, so the read does not wait for the list where it need not: it asks
for the denials of every tool and operation it found (step 3). What it
cannot find is a tool and operation of which nothing is listed yet: the
first decision of any kind on it. So `clean` and `no_traffic`, the two
verdicts that rest on what was not seen, both carry the warning "A tool
that was decided on for the first time in the last 15 minutes may not be in
the metrics yet: its decisions, a denial included, are then not counted
here." A check is kept for `PORTAL_CACHE_TTL_SECONDS`, by gateway and
window; a failed read is not kept, and neither is one in which data did not
come back whole.

```ts
interface PromotionCheck {
  gateway_id: string;
  engine_id: string | null;
  mode: "none" | "log_only" | "enforce" | "unknown";
  window: { from: string; to: string; days: number } | null;   // null: no window was read
  verdict: "clean" | "would_deny" | "no_traffic" | "not_applicable" | "not_readable";
  totals: { allow: number; deny: number; no_determining_policy: number; mismatch_errors: number | null } | null;
  tools: { tool_name: string; operation: string; allow: number; deny: number; no_determining_policy: number; listed: boolean }[];
  tools_not_exercised: string[];
  sources: { metrics: "ok" | "not_readable"; spans: "none" } | null;   // null: no source was asked
  check_sha256: string | null;
  warnings: string[];
}
```

### What rests on documentation, and what is to be measured

Read in the Amazon Bedrock AgentCore developer guide and the Amazon
CloudWatch API reference:

- The four metrics, their namespace, the dimensions and their values, and
  that gateway application logs carry no policy decision.
- `ACTIVE` and `LOG_ONLY` as a policy's own enforcement mode, that
  `ListPolicies` and `GetPolicy` return it, and that a `LOG_ONLY` policy
  never changes a decision. That an engine denies by default and that a
  forbid overrides every permit.
- That a policy's definition is one of three (`cedar`, `policy`,
  `policyGeneration`), that `cedar` and `policy` each hold one `statement`
  and `policyGeneration` holds none, that `policy` holds a statement in
  Dogwood, the policy language of Policy in AgentCore, which is compatible
  with Cedar and adds `when guardrails { }` and `when temporal { }`, and
  that a guardrail or temporal policy is a `permit` or a `forbid` rule like
  any other.
- That the principal type follows from the gateway's authorizer, and that
  the id of an `AgentCore::IamEntity` is the caller's ARN without the
  session name.
- That `ListMetrics` returns up to 500 results a call, takes up to 15
  minutes to show a new metric, and returns no metric without data in the
  past two weeks; that `GetMetricData` takes up to 500 metrics a request,
  shows the statistics of a new metric sooner than `ListMetrics` lists it,
  and answers each series with a status (`Complete`, `PartialData`,
  `InternalError`, `Forbidden`) of which `Complete` alone says that every
  data point of the time range was returned.

Not documented, and to be measured on a gateway whose engine only logs
before the wording is relied on:

- That decisions made in `LOG_ONLY` are published under the five dimensions
  with `Mode=LOG_ONLY`, as was observed for `ENFORCE`, and that
  `TargetResource` holds the gateway's id and `PolicyEngine` the engine's
  id. If a decision metric is published another way the check answers
  `not_readable` and names what it found.
- Whether a denial that no policy applied to is counted in `DenyDecisions`,
  in `NoDeterminingPolicies`, or in both. Either makes `would_deny`.
- Which requests the two operations count. The verdict takes
  `AuthorizeAction` for the decision on a call, as its name says.
- How long a decision takes to appear in the metrics.
- Whether the service publishes a zero for `DenyDecisions` and
  `NoDeterminingPolicies` with every allow. If it does, those metrics are
  listed from a tool's first call on, and reading them unlisted (step 3 of
  the read) changes nothing; if it does not, that step is what finds a
  first denial.
- That an enforcing engine decides as the analysis says: a tool shown as
  `denied` is refused, and one shown as `allowed` is not.

## Flags and risk

Every agent carries `flags`, `risk` and `obligations_closed`. Each flag is
`true`, `false`, or `null` when it cannot be known. On an agent whose
`obligations_closed` is true (a retired registration with nothing deployed,
see below) the flags `unmanaged`, `ownerless`, `review_overdue` and `inactive`
are null because they do not apply, not because they could not be read.

| Flag | True when | Null when |
| --- | --- | --- |
| `unmanaged` | The agent has no registration in status APPROVED (including every `detected_only` agent) | never |
| `ownerless` | The registration names no owner group, or `PORTAL_OWNER_GROUPS` is set and the owner group is not in it. The accountable owner is the owner group; `sponsor` and `contact` are optional and do not enter this flag | the agent has no registration |
| `review_overdue` | The effective review date is before today (UTC): the date of the latest review attestation, else the registration's `review_by`. No date means not overdue. Always false for a retired registration, which can no longer be reviewed | the agent has no registration |
| `inactive` | The Runtime had no invocation in the last `PORTAL_INACTIVE_DAYS` days (default 30), from its CloudWatch invocation metric read through the cell reader | the metric could not be read, or no cell reader covers the Runtime |
| `contained` | The Runtime's resource policy holds the portal's containment statement | the policy could not be read, or no cell reader covers the Runtime |

`risk` is `{ level, reasons: [{ code, severity, detail }] }`. It is computed by
one pure function, `portal_api/risk.py`, from facts the API already has. There
are no weights and no scores:

- Each rule below looks at one fact (two for the rules that also need a Runtime to be known, and for `RESOURCE_POLICY_PUBLIC`, which also looks at the Runtime's inbound authorizer). When it applies it adds one reason with a fixed severity.
- Every reason shown is true of that agent. A rule names the cause it found: an agent nobody registered (`UNREGISTERED`, high) and a registration that waits for an approver (`REGISTRATION_NOT_APPROVED`, medium) are different findings. The `unmanaged` flag is true for both; it is a count for the fleet tile, not a reason.
- `level` is the highest severity among the reasons (`critical` beats `high` beats `medium` beats `low`), and `low` when no rule applies.
- A fact that is not known triggers no rule, so an unknown never raises or lowers the level.
- Reasons are listed most severe first, and in the order of this table within a severity.
- One guard stands before the table (`closed` in `portal_api/risk.py`, the one place the condition is written). A retired registration with no Runtime known is closed: no rule applies to it, its level is `low` and it has no reasons. Retirement is terminal, so a finding about what the record says (its owner group, its sponsor, its evaluation) could never be cleared, and the agent would stay in the attention list until someone deleted the record. With nothing deployed there is nothing left to do. Such an agent has `obligations_closed: true`, the four flags above are null for it, the fleet summary counts none of its flags (neither as set nor as unknown), and it is not in `needs_attention`.
- Closed takes an agent off every list that asks for attention, so it is not granted while the portal is blind for a passing reason. When the reader of the Runtime's account exists and could not be used for this inventory (`reader_status: "unreachable"`), a retired registration is not closed: the rules apply to it as to any registered agent whose Runtime could not be read, and the fleet summary already says that a cell could not be read. When the reader answers again it is closed if no Runtime is found, and gets `REGISTRATION_DEPRECATED` if one is. An account with no reader at all, and a registration that names no Runtime, do not keep an agent open: nothing would ever close it.
- The guard does not cover the two neighbouring cases. A retired registration whose Runtime is still deployed keeps `REGISTRATION_DEPRECATED` (high) and every other rule, because someone still has to remove the Runtime. A rejected registration keeps its findings too: it can be corrected and submitted again.

| Code | Severity | Applies when |
| --- | --- | --- |
| `RISK_CLASS_UNACCEPTABLE` | critical | The registration's risk class is `unacceptable` |
| `INBOUND_AUTH_NONE` | critical | The Runtime's inbound authorizer is `NONE` (unauthenticated calls) |
| `THREAT_FINDING_CRITICAL` | critical | Amazon GuardDuty holds an unarchived finding, updated in the last 30 days, that names the role the Runtime runs as, and the most severe such finding is critical |
| `UNREGISTERED` | high | The agent has no registration at all (every `detected_only` agent) |
| `REGISTRATION_REJECTED` | high | The registration's status is `REJECTED` and a detection source still sees its Runtime |
| `REGISTRATION_DEPRECATED` | high | The registration is retired (status `DEPRECATED`) and a detection source still sees its Runtime |
| `RISK_CLASS_HIGH` | high | The registration's risk class is `high` |
| `DATA_RESTRICTED` | high | The data classification is `restricted` |
| `OWNERLESS` | high | The registration names no owner group |
| `OWNER_GROUP_NOT_IN_ROSTER` | high | `PORTAL_OWNER_GROUPS` is set and the registration's owner group is not in it |
| `EVALUATION_FAILED` | high | The recorded evaluation verdict is `failed` |
| `CELL_HEALTH_CRITICAL` | high | The fleet-health state of the agent's cell is `critical` |
| `THREAT_FINDING_HIGH` | high | As `THREAT_FINDING_CRITICAL`, and the most severe such finding is high |
| `RESOURCE_POLICY_PUBLIC` | high | The Runtime authorizes its callers with AWS IAM, and a statement of its resource policy allows every principal without a condition |
| `ROLE_EXTERNAL_ACCESS` | high | IAM Access Analyzer holds an active external-access finding on the role the Runtime runs as |
| `CONTROL_FAILED_HIGH` | high | An AWS Security Hub CSPM control of high or critical severity fails for the Runtime |
| `IMAGE_VULNERABILITY_CRITICAL` | high | Amazon Inspector holds an active critical finding on the container image the Runtime is deployed from |
| `REGISTRATION_NOT_APPROVED` | medium | The registration exists but is not approved yet: `DRAFT`, `PENDING_APPROVAL`, or being created or updated |
| `GATEWAY_POLICY_NONE` | medium | A Tool Gateway the agent is linked to has no policy engine |
| `GUARDRAIL_NOT_CONFIGURED` | medium | The Runtime's configuration names neither a guardrail nor the inference gateway |
| `DATA_CONFIDENTIAL` | medium | The data classification is `confidential` |
| `REVIEW_OVERDUE` | medium | The `review_overdue` flag is true |
| `EVALUATION_NOT_RUN` | medium | The verdict is `not_run`, or a registered agent has no recorded verdict |
| `CELL_HEALTH_NEEDS_ATTENTION` | medium | The fleet-health state of the agent's cell is `needs_attention` |
| `THREAT_FINDING_MEDIUM` | medium | As `THREAT_FINDING_CRITICAL`, and the most severe such finding is medium |
| `CONTROL_FAILED_MEDIUM` | medium | The most severe AWS Security Hub CSPM control that fails for the Runtime is of medium severity |
| `IMAGE_VULNERABILITY_HIGH` | medium | Amazon Inspector holds an active high finding on that image, and no critical one |
| `SPONSOR_MISSING` | low | The registration names neither a `sponsor` nor a `contact` |
| `GATEWAY_POLICY_LOG_ONLY` | low | The weakest policy mode among the agent's Tool Gateways is `log_only` |
| `INACTIVE` | low | The `inactive` flag is true |

Notes on the facts: the Tool Gateway policy mode is the weakest among the
gateways the agent is linked to (`none`, then `log_only`, then `enforce`), and
is unknown for an agent with no linked gateway. `contained` is a flag only and
does not change the risk level.

Nine of the rules rest on what security services hold about the agent
(`risk.POSTURE_RULES`), described under
[Security posture](#security-posture):

- **Eight need a cell that granted the posture reads.** Their facts come
  from Amazon GuardDuty, AWS Security Hub CSPM, Amazon Inspector and IAM
  Access Analyzer, and each is known only when its source is on and was
  read for this agent. A source that is off, that the cell did not grant,
  that could not be read, or that could not be tied to the agent leaves its
  fact unknown: no rule applies, and the level is what it would be without
  the source. A service that is off is never a reason, and there is no rule
  for AWS Config, for a GuardDuty finding of low severity, or for a finding
  of the account that does not name the agent's role.
- **Of each source the most severe finding decides**, so an agent carries
  one `THREAT_FINDING_*` reason, one `CONTROL_FAILED_*` and one
  `IMAGE_VULNERABILITY_*` at most.
- **`RESOURCE_POLICY_PUBLIC` needs no grant.** Its fact is worked out, in
  every cell, from the resource policy the reader already reads for
  `contained`: true when a statement has `Effect: Allow`, names every
  principal (`"*"`, or `"*"` among the values of `AWS`) and carries no
  condition (`allows_any_principal` in `portal_api/containment_policy.py`).
  The portal's own containment statement is a `Deny` and is not reported. A
  policy that could not be read or parsed leaves the fact unknown.
- **It is a reason only where AWS IAM authorizes the caller.** For such a
  Runtime the resource policy is what lets a principal of another account
  in, so a statement for every principal opens it to every account. A
  Runtime whose callers sign in with a JWT is different: the service
  requires `"*"` as the principal of every statement of its policy and
  checks the caller's token before it evaluates the policy, so the same
  statement opens nothing there. The fact is still shown on the posture
  view, beside the authorizer (`runtime.resource_policy_public`,
  `runtime.inbound_authorizer`), and no reason is raised. An authorizer
  that was not read raises none either.
- **Every agent says which sources its level could draw on.**
  `posture_sources` on an agent is the state of each of the five sources
  for it (`enabled`, `not_enabled`, `not_granted`, `not_readable`,
  `not_applicable`), or null for an agent whose Runtime no cell reader
  read. The export gains no column.
- **A reason clears in the service that owns it**, and the portal follows
  within the lifetime of what it read (300 seconds, and the inventory's).

Guardrail coverage is derived from the names of the Runtime's environment
variables, read through the cell reader. In the blueprint a guardrail is
applied to every model call at the inference gateway, so a Runtime counts as
covered when its configuration names either of these with a non-empty value:

- a guardrail: any variable whose name contains `GUARDRAIL`, for example
  `AGENTCORE_GUARDRAIL_ID` (set by the blueprint's generated agent) or
  `GUARDRAIL_ID`;
- the inference gateway: `AGENTCORE_INFERENCE_GATEWAY_URL`, the one name the
  blueprint uses for the platform inference gateway URL.

A Runtime that names neither gets `GUARDRAIL_NOT_CONFIGURED`. The fact is
unknown, and the rule silent, when the Runtime's configuration cannot be read.
Only names and emptiness are looked at: no environment value is ever returned
or logged.

`GET /fleet/dashboard` returns up to five landing-page sections. Inventory-derived sections use one scoped snapshot. Cell health and the separate shared-accounts card have independent sources. The reader measures the escaped JSON body and reserves space for the Lambda proxy envelope. If a section would exceed the response budget, its value is `null`, `errors` explains the omission and `oversized_sections` names it. The response retains complete sections that fit, prioritizing cell health and totals.

`GET /agents` returns the full scoped array when it fits and HTTP 413 when it exceeds the response budget. `GET /fleet/agents-page` serves up to 25 agent IDs and display names per page. Search by name or ID with `q`. The Agents view also supports its existing tenant, flag, risk, inventory state, lifecycle and account filters. Pass `next_after` as `after` with the same filters to read the next page. A `null` cursor ends the list. Each page evaluates current tenant scope and Registry membership.

`GET /fleet/agent-contexts` serves up to 250 scoped agents per page for release selectors, MCP connections, the governance graph and observability. Each row contains the agent ID, name, tenant and account identifiers, account alias, ARN and containment state. It uses the same response budget and cursor convention. An agent's release evidence can be opened directly while the selector is loading or unavailable.

`GET /fleet/agent-contexts` returns the fields used by the release selector, access graph, gateway connections and observability views: agent ID and name, tenant, account ID and alias, Runtime ARN and containment state. Each page reads the caller's current scope, returns up to 250 records in ID order and fits the buffered Lambda response limit. Pass `next_after` as `after` until it is `null`. A page whose inventory is temporarily unavailable returns 503. A single projected record that exceeds the transport limit returns 413. The release evidence for a selected agent can load independently of the selector.

The Registry remains authoritative for membership and lifecycle status. On each inventory refresh the reader lists the configured registries and checks the current revision of each needed descriptor. A revision includes the Registry ARN, record ID, version, type, status and update time. Changing one makes the reader fetch the new revision. A previous decision or deleted registration cannot be restored by a cache hit.

The scheduled function refreshes changed descriptors every 15 minutes in the table configured with `PORTAL_REGISTRY_CACHE_TABLE`. The reader uses batches of up to 100 keys across Lambda instances. Cached descriptor supplements expire after 24 hours. A few cache misses fall back to `GetRegistryRecord`. When a dashboard would need more than eight live record reads, it returns a retry message and independently available cell health. This also applies when a large working set cannot be served during a cache outage. The dashboard shares a 23-second read budget across its sources, reduced when the Lambda has less time left. Its SDK clients use one attempt per call, a one-second connection timeout and a two-second read timeout. When a Runtime policy read hits a connection or read timeout, the dashboard retries `GetResourcePolicy` once if the remaining budget covers another call. If that retry fails, the policy facts stay unknown. Remaining sections receive an explicit retry message when the budget runs out. Requests to the individual routes retain their live fallback. If the warming message persists, check the refresh Lambda’s Errors alarm and the time of the last `PORTAL_REGISTRY_CACHE_REFRESH_COMPLETE` marker. Skipped rows, failed reads or writes, and time-limited passes emit `PORTAL_REGISTRY_CACHE_REFRESH_INCOMPLETE`. The next run reuses rows stored by those passes. Large descriptor supplements use bounded compression. An unreadable or oversized item uses the same live-read fallback as a cache miss.

`GET /fleet/summary` counts agents by inventory state, lifecycle and risk
level, counts each flag (and for how many agents it is unknown), counts
gateways by policy mode, and lists the agents at risk level high or critical
(`needs_attention`, at most 20, most severe first). Counts are never null: a
flag that could not be evaluated for an agent is counted in `flags_unknown`.
An agent whose `obligations_closed` is true is counted among the agents, in
its inventory state, its lifecycle and at risk level `low`, and in no flag
count at all.

`GET /agents/export?format=csv|json` returns one row per agent as a download.
The last two columns are `review_by` (the effective review date) and
`last_reviewed_at`; new columns are added at the end so that existing positions
do not move. The row of a retired registration with nothing deployed has
`lifecycle_state` `deprecated`, no `runtime_arn`, risk level `low` and empty
flag cells, which there mean "does not apply".
In CSV, a cell that starts with `=`, `+`, `-`, `@` or a tab is prefixed with a
single quote so that a spreadsheet does not run it as a formula; lists are
joined with `;`; an unknown flag is an empty cell. The export never contains a
raw account id outside an ARN: accounts appear as the cell's `accountAlias` or
a masked label. The response exposes `Content-Disposition` to cross-origin
scripts so the front end can read the file name.

## Security posture, data access and shared accounts

Three reads about what surrounds an agent: what the security services of
its account hold about it, what the role its Runtime runs as can reach
beside what its registration declares, and whether the tag that says whose
a Runtime is, is guarded. All three only read. The portal enables no
service, archives or suppresses no finding, reads nothing inside a data
store and attaches no policy.

The first two need reads the cell's reader role does not hold by default
([IAM_ACTIONS.md](IAM_ACTIONS.md), sections 2a and 2b), so a cell opts in
to each: its fleet-reader stage attaches the policy, and its entry of
`PORTAL_CELLS` says so (`"posture": true`, `"dataAccess": true`). The grant
is on the reader role, which the cells of one account and Region share, so
one of them saying so says it for that account and Region. A cell that
does not say so is asked for nothing, and the answer says `not_granted`. A
cell that says so without the policy answers `not_readable` with the error
code. Neither is ever shown as "nothing found".

### Security posture

`GET /agents/{id}/posture` says, for five security services of the agent's
account, whether each could be read and what it holds about this agent.
`GET /fleet/posture` says which of them could be read in each account.

**The state of a source is kept apart from what it found.** One vocabulary,
in the API, the front end and the evidence document:

| `state` | Meaning |
| --- | --- |
| `enabled` | The service is on and was read |
| `not_enabled` | The service is off in the account and Region, or does not cover what the agent runs. `detail` says which |
| `not_granted` | The agent's cell has not granted the posture reads, so nothing was asked |
| `not_readable` | The read failed, or nothing can be tied to this agent. `detail` is the AWS error code alone, or a sentence |
| `not_applicable` | The source does not apply to this agent: Amazon Inspector, for a Runtime that is deployed from code |

Only an `enabled` source says anything about an agent: its `counts`, and a
fact for the risk rules. In every other state `counts` is null, `items` is
empty and the fact is unknown, which triggers no rule
([Flags and risk](#flags-and-risk)). So a source that says nothing about an
agent is never shown as clear, and a service that is off is never a finding
about an agent: whether to turn it on is a decision for the owner of the
account.

**What is read, and how a finding is tied to an agent.**

| `source` | What is read | Tied to the agent by (`matched_on`) | `counts` |
| --- | --- | --- | --- |
| `guardduty` (Amazon GuardDuty) | In the detector of the cell's Region: whether it is enabled, and whether its feature AI Protection is (`features.ai_protection`). The unarchived findings that were updated in the last 30 days and name the role of a Runtime, attack sequences included | The role the Runtime runs as (`execution_role`): the finding's identity is an assumed role with that role's name, in the Runtime's own account. For an attack sequence: one of the identities in the sequence is | `critical`, `high`, `medium`, `low` |
| `security_hub` (AWS Security Hub CSPM) | The active findings of Security Hub's own controls whose resource is a Runtime | The Runtime's ARN among the finding's resources (`runtime`) | The controls that fail, per severity. `evaluated` is how many controls hold a finding on the Runtime |
| `inspector` (Amazon Inspector) | For a Runtime that is deployed from a container image in the registry of its own account and Region: whether the image is scanned, and its active critical and high findings | The image (`container_image`), by its repository and its digest, or by its tag when the address names no digest | `critical`, `high` |
| `access_analyzer` (IAM Access Analyzer) | The active external-access findings on IAM roles of one analyzer that is active in the account and Region | The ARN of the role the Runtime runs as (`execution_role`) | `external_access` |
| `config` (AWS Config) | Whether the recorder is recording. For one agent also the results of the rules that evaluated its Runtime | The Runtime's id (`runtime`) | `non_compliant`. `evaluated` is how many rules evaluated the Runtime |

Things to know:

- **GuardDuty names an identity, not a Runtime.** A finding is the agent's
  when its identity is an assumed role whose name is the name of the role
  the Runtime runs as, and the finding belongs to the Runtime's account.
  GuardDuty's AI Protection findings name the identity that invoked the
  model in the same way. Severity is GuardDuty's number as a word: 9.0 and
  above `critical`, 7.0 to 8.9 `high`, 4.0 to 6.9 `medium`, below that
  `low`. A role that several Runtimes share ties one finding to each of
  them: the finding says that the role's credentials were used, not which
  Runtime used them. `runtime.role_shared_with` says how many other
  Runtimes run as the role.
- **An attack sequence names its identities inside the sequence.**
  GuardDuty's attack sequences (`AttackSequence:IAM/CompromisedCredentials`
  and four more types) are its only findings of critical severity, and
  where AI Protection is on its signals are correlated there. Such a
  finding has no access key of its own: the roles are the actors of the
  sequence, each with the account it belongs to, or, in a sequence that
  lists no actor, the access keys among its resources. No filter of
  `ListFindings` reads inside a sequence, so they are listed by their
  finding type, before the findings about one identity, and kept when an
  identity is a role of a Runtime in the Runtime's own account. One
  sequence can name several roles and is then a finding of each agent,
  and one finding of the account.
- **One Region's detector.** GuardDuty is a Regional service, and the
  detector that is read is the one of the cell's Region. A finding about
  the role's credentials being used in another Region is in that Region's
  detector and is not read. The source says so in its `detail` whenever it
  was read: "The detector of the Runtime's Region was read. A finding that
  Amazon GuardDuty raised in another Region is not listed here."
- **A control that has not looked is not a control that passes.** Security
  Hub CSPM is counted from the findings of its own controls (their product
  ARN ends with `product/aws/securityhub`). A control fails for a Runtime
  when its finding's compliance status is `FAILED` and its workflow status
  is `NEW` or `NOTIFIED`: a finding that was suppressed or resolved there
  is not a failure here. With `evaluated: 0` nothing was counted: `counts`
  is null and `detail` is "No control has evaluated this Runtime."
- **An image, not a Runtime.** Amazon Inspector is asked only about the
  image of a Runtime that is deployed from a container image, and only
  when the image is in the registry of the Runtime's own account and
  Region. An image that Inspector does not list as covered, or lists and
  does not scan, is `not_enabled` with the reason. An image in another
  account or Region is `not_readable` ("The image is in a registry the
  portal has no reader in."). An address with neither a tag nor a digest
  names the tag `latest`.
- **One analyzer.** IAM Access Analyzer is read through one external-access
  analyzer that is active in the cell's account and Region: the account's
  own when there is one, else one of the organization that lives in this
  account. `detail` says which zone of trust was read. An analyzer in
  another account is not read, and with none here the source is
  `not_enabled`.
- **AWS Config is shown and raises no reason.** Its managed rules for a
  Runtime arrive as Security Hub CSPM controls, and a custom rule carries
  no severity. The source says whether the recorder is recording, and for
  one agent which rules evaluated the Runtime, each as an item with the
  rule's name and its result as `status` (`COMPLIANT`, `NON_COMPLIANT`).
  On `/agents` and in `/fleet/posture` its state is the recorder's alone.
- **What an item holds.** The finding's id, its type (a GuardDuty finding
  type, a control id, `ExternalAccess`, "AWS Config rule"), its title, its
  severity as a lower-case word, the source's own status word, when it was
  last updated, and `matched_on`. Never the finding's body. Items are
  listed most severe first, and the one updated last first within a
  severity.
- **`truncated`** is true when more exists for this agent than was read,
  or may exist (the bounds are under "What it costs"). The counts and the
  list can then be incomplete, and where nothing was read for an agent its
  risk fact is unknown, never "none". It does not say that what was read
  is the most severe part. That holds for Amazon Inspector (asked most
  severe first, and a critical finding is looked for when the page was
  cut) and for GuardDuty (a role's findings are listed most severe first,
  and at most 20 are kept for one role). It does not hold for Security Hub
  CSPM (its pages come unsorted), for IAM Access Analyzer (no severity) or
  for AWS Config (the first 50 results). It is true of one agent for what
  is read about that agent: the roles, Runtimes and images of other agents
  of the account do not make it true ("What is read about one agent",
  below). The one exception is an account with more GuardDuty attack
  sequences than are read, which is said for every role of it.
- **Two numbers count beyond the agent.** `runtime.role_shared_with`
  counts the other Runtimes, among the agents the caller reads, that run as
  the same role ([Read scope](#read-scope)).
  `account_findings_not_attributed`, on the GuardDuty source, counts the
  account's other unarchived findings of the window: those that name the
  role of another agent, and those that name no agent's role at all, such
  as a finding about an operator. A finding that names two roles is one
  finding wherever it is counted. It is null when the account's total
  could not be read, or when more findings exist than were read.
- **A count of the account is for a caller who reads the fleet.**
  `account_findings_not_attributed`, and `findings_not_attributed` of
  `/fleet/posture`, are null for every caller who reads by tenant. Which
  findings name no agent's role changes with the Runtimes of the account:
  a finding about a role leaves that count when a Runtime starts to run as
  the role, and comes back when the Runtime is gone. In an account several
  tenants share, a caller of one tenant could tell from the number when
  another tenant's Runtime is created or deleted, and how many findings
  its role has. The count is null for such a caller in an account of one
  tenant too: were it sent there, its absence elsewhere would say that the
  account hosts other tenants, which no answer tells a caller who holds
  one of them ([Accounts that several tenants share](#accounts-that-several-tenants-share)).
  `findings_attributed` stays for every caller: it counts the findings
  that name the role of an agent the caller reads.

**Who is sent what.** Every mapped role that reads the agent is sent the
state of each source with its `detail`, `counts`, `evaluated`, `truncated`
and `features`, and of the Runtime what it is deployed from, its network
mode, its inbound authorizer, `role_shared_with` and
`resource_policy_public`. The findings
themselves (`items`), the role the Runtime runs as (`runtime.role_arn`) and
its container image (`runtime.container_image`) are sent only to
`security`, `platform` and `sre` (`authorities.POSTURE_DETAIL_ROLES`), and
`details_shown` says which answer this is. The risk reasons that rest on
these reads are on the agent, for everyone who reads the agent, as every
other reason is.

**An agent about which nothing can be read answers 200**, with
`readable: false` and the reason in `detail`, never an error. An agent the
caller does not read answers 404, as on every route.

| Case | `detail` | `runtime` and `sources` |
| --- | --- | --- |
| The agent has no Runtime | "This agent has no Runtime." | null, and empty |
| The Runtime's account has no reader | "There is no reader in this agent's account, so its security posture cannot be read." | null, and empty |
| The reader could not be used for this inventory | "The reader of this agent's account could not be used (<error code>), so its security posture was not read." | null, and empty |
| The reader works and did not list the Runtime | "The agent's Runtime was not found by the reader of its account, so its security posture was not read." | null, and empty |
| The cell has not granted the reads | "The agent's cell has not granted the posture reads." | What the reader's own calls say of the Runtime, and five sources in state `not_granted` |
| The cell granted the reads and nothing could be asked of its services | "The security services of this agent's account could not be read (<error code>)." | The same, and five sources in state `not_readable` |

One source that fails does not make the answer unreadable: that source is
`not_readable` with its error code, and the others say what they hold.

**What it costs, and how fresh it is.** The sources of one account and
Region are read once for all of its Runtimes, side by side, when the
inventory is loaded, and the snapshot is kept in the process for 300
seconds. It outlives the inventory (`PORTAL_CACHE_TTL_SECONDS`), and a
decision in the portal that makes a request load the inventory afresh does
not read it again: nothing the portal decides changes what a security
service holds. A snapshot is kept under the Runtimes it was read for, with
their roles and images, so a Runtime that appears is read for at once and
is never judged by a snapshot that did not ask about it. A snapshot in
which a source failed is kept only as long as the inventory. `assessed_at`
is when the sources were read: a finding that was archived or resolved
since can stay listed, and keep its risk reason, for up to 300 seconds and
the lifetime of the inventory.

Every read is bounded, whatever the account holds:

| Source | Requests for one account and Region |
| --- | --- |
| GuardDuty | One for the detectors and one for the detector. One list of finding ids for the attack sequences, then one for each 50 role names, each read to 200 ids, most severe first. Where more findings match a list of role names than that: one more list, read to 20 ids, for each of those roles that holds no more than 20 of what was listed. Each finding is fetched once, 50 to a request. At most 20 findings are kept for one role, its most severe. One request for the account's count |
| Security Hub CSPM | One for each 20 Runtime ARNs, and at most 5 pages of 100 findings of each. Where that is cut: each Runtime of that request again on its own, with the same 5 pages. With no Runtime, one request for one finding, which says whether the service is on |
| Inspector | At most 20 distinct images for the Runtimes of one tenant. For each, in the account of its registry: at most 5 pages of what is covered in its repository, one page of 100 findings, and one more request, for a critical finding, when more exist than were read and none of those read is critical |
| IAM Access Analyzer | The analyzers, and at most 10 pages of 100 findings about roles. Where that is cut: the roles of the Runtimes by their ARNs, 20 to a request with 10 pages of each, and a role on its own where such a request is cut |
| AWS Config | One for the recorder. The rule results of one Runtime (at most 50) are read when that agent's posture or evidence is asked for, and kept for `PORTAL_CACHE_TTL_SECONDS` |

That is about nine requests for an account whose Runtimes are deployed
from code, with every service on. A source that fails is logged with its
error code and never fails the inventory.

**What is read about one agent does not depend on what the account holds
about another.** An account can host several tenants. A bound that every
Runtime of the account shares would let one tenant's findings or images
push another tenant's out of what is read: its agent would lose a risk
reason and its counts, and would be told that more exists than was read.
So a list that several agents share is never the last word:

- **GuardDuty.** The roles are asked for 50 names to a list. When more
  findings match than the list is read to, what was listed is the most
  severe of those roles together, and a role with few findings can be
  missing from it. Each role that does not hold more than its share of
  what was listed is then listed on its own. At most 20 findings are kept
  for one role, its most severe, whether a list was cut or not, so what a
  role is shown is the same either way; a role with more says so
  (`truncated`). Each list of 50 names has a bound of its own.
- **Security Hub CSPM.** When a request for 20 Runtimes is cut, each of
  them is asked for on its own. A Runtime is `truncated` only when its own
  findings are more than the pages that are read.
- **IAM Access Analyzer.** The analyzer's list is of every role of the
  account. When it is cut, the roles of the Runtimes are asked for by
  their ARNs (`resource` is a filter key of the operation), and a role is
  `truncated` only when its own findings are more than is read. If the
  analyzer refuses to be asked by resource, the answer is what the first
  list held, and `truncated` is true for every role.
- **Amazon Inspector.** The bound on images is kept for the Runtimes of one
  tenant: a Runtime is its account's tenant's, and in an account several
  tenants share it is the tenant's that its own `tenant-id` tag names;
  Runtimes whose tenant nothing says (no tag, or the key in more than one
  spelling) share one bound of their own. An
  image beyond the 20 of its tenant is `not_readable`, with "This image is
  beyond the container images that are read in one pass for one tenant, so
  it was not read.", which says nothing about what else runs in the
  account.

One bound stays shared, because the service cannot be asked otherwise:
the list of GuardDuty attack sequences, which name their identities inside
the finding. With more than 200 of them in the window, `truncated` is true
for every role of the account, and a role with nothing read has no fact.

Both Amazon Inspector requests name the account of the image's registry.
An account that is the delegated administrator of Amazon Inspector for an
organization also lists what its member accounts hold, where a repository
can carry the same name and tag: without the account a member's image
would be taken for the Runtime's.

**How a reason clears**, each in the service that owns it: archive the
finding in GuardDuty; resolve or suppress the finding in Security Hub CSPM,
or disable the control; rebuild the image through the cell's pipeline; fix
the role's trust policy, or archive the finding in IAM Access Analyzer;
remove the statement from the Runtime's resource policy. The portal's level
is therefore as good as the upkeep of those services, by design: the
decision about a finding belongs to the service that raised it.

```ts
interface AgentPosture {
  agent_id: string;
  assessed_at: string | null;      // when the sources were read
  readable: boolean;               // false: nothing could be read for this agent, and detail says why
  detail: string | null;
  details_shown: boolean;          // the caller's role is sent items, role_arn and container_image
  runtime: {
    role_arn: string | null;       // detail roles only
    role_shared_with: number | null;   // other Runtimes on the same role, among the agents the caller reads; null: the role is not known
    artifact: "code" | "container" | null;
    container_image: string | null;    // detail roles only, and only for a container Runtime
    network_mode: string | null;       // PUBLIC | VPC, as the service says it
    resource_policy_public: boolean | null;   // a statement allows every principal without a condition; null: the policy was not read or could not be parsed
    inbound_authorizer: "AWS_IAM" | "CUSTOM_JWT" | null;   // with CUSTOM_JWT such a statement is the form the service requires and opens nothing; null: not read
  } | null;
  sources: {                       // always in this order: guardduty, security_hub, inspector, access_analyzer, config
    source: string;
    state: "enabled" | "not_enabled" | "not_granted" | "not_readable" | "not_applicable";
    detail: string | null;         // why the state is what it is. With enabled: what the read covers (guardduty: one Region; access_analyzer: the zone of trust)
    features: { ai_protection: "enabled" | "not_enabled" } | null;   // guardduty; null for the other sources
    counts: Record<string, number> | null;   // zeros included; null when nothing was counted
    truncated: boolean;            // more exists, or may exist, than was read. Not a statement about what was read first
    evaluated: number | null;      // security_hub: controls that hold a finding on the Runtime. config: rules that evaluated it (items then hold every result, the compliant ones too)
    account_findings_not_attributed: number | null;   // guardduty. Null for a caller who reads by tenant: it is a count of the account
    items: {                       // empty for a role that is not shown detail
      id: string | null; type: string | null; title: string | null;
      severity: string | null;     // critical | high | medium | low | informational; null when the source rates nothing
      status: string | null; updated_at: string | null;
      matched_on: "execution_role" | "runtime" | "container_image" | null;
    }[];
  }[];
}
```

`GET /fleet/posture` returns one row for each account and Region in which a
cell of a tenant the caller reads runs, by account and then Region:

```ts
interface FleetPosture {
  generated_at: string;
  accounts: {
    account_alias: string | null;
    account_id: string;
    region: string;
    granted: boolean;              // the portal's configuration says that a cell of this account and Region granted the posture reads. Not that the cell's reader holds them: see source_details
    sources: Record<string, string>;   // source -> state
    source_details: Record<string, string | null>;   // source -> why it is not_enabled or not_readable: a sentence, or the AWS error code alone. Null for every other state
    ai_protection: "enabled" | "not_enabled" | null;   // null when GuardDuty was not read
    findings_attributed: number | null;       // unarchived GuardDuty findings of the window that name the role of an agent the caller reads here; null when GuardDuty was not read
    findings_not_attributed: number | null;   // those that name no agent's role at all; null for a caller who reads by tenant, when the account's total is not known, or when more exist than were read
  }[];
  read_scope: { mode: "fleet" | "tenants"; tenants: string[] };
}
```

Four states of a row are of the account. Amazon Inspector is read image by
image, so its state in a row is what it is for the agents the caller reads
there: `enabled` when the image of one of them is covered, else
`not_enabled` when one runs an image that is not, else `not_readable`, else
`not_applicable` (none of them is deployed from a container image). A
caller who is shown no account gets an empty list, not a refusal.

`granted` is what `PORTAL_CELLS` declares, and the reads are made because
of it. It does not say that the cell deployed the grant. A cell whose
reader stage was not deployed with the posture policy answers `granted:
true` with its sources `not_readable`, and `source_details` then holds the
error code of each (`AccessDeniedException` for a read the reader may not
make). `source_details` has an entry for every source: the sentence or the
code of one that is `not_enabled` or `not_readable`, and null otherwise.
What Amazon Inspector says of one image is not said of the account, so its
entry is null unless none of its reads could be made. Every caller who is
shown the row is sent it: it holds no name and nothing of another tenant.

### Data access, declared and observed

`GET /agents/{id}/data-access` puts what the agent's registration declares
about data (`data_classification` and `memory_id`) beside what the role its
Runtime runs as can reach, and lists the differences as findings.

**What "observed" means.** It has one basis, which the answer states
(`observed.basis`): the identity policies of the role the Runtime runs as,
inline and attached. They are the only place where a Runtime is tied to a
bucket, a knowledge base or a Memory. It is an upper bound read from their
`Allow` statements (`portal_api/data_reach.py`, pure). Not evaluated:
`Deny` statements, conditions, permissions boundaries, organization
policies, the resource policies of the stores and session policies. No
policy simulator is called, and nothing inside a store is ever read: no
object, no document, no memory event and no secret. `limits` says what was
not covered, on every answer, with or without findings, and also when
nothing could be read. Its first four entries are always the same. The
fourth names the five kinds of store that are recognised and says that
data the role reaches in any other kind of store is not listed.

**How a statement is read.** For each `Allow` statement: what its actions
can do to the data of each kind of store, and what its resources name.

| The resource names | Result |
| --- | --- |
| One store by its ARN. A bucket also by an ARN with a key, a secret also with the wildcard for the characters the service adds | The store is listed, with `access` `read`, `write` or `read_write` |
| Every store of a kind (`*`, `arn:aws:s3:::*`, `.../knowledge-base/*`, `.../memory/*`, `.../table/*`) | The kind is in `unbounded`, so the stores that are listed are not the whole reach. For a bucket, a knowledge base and a Memory it is also the finding `DATA_REACH_UNBOUNDED` |
| Some stores by a pattern (`arn:aws:s3:::team-*`) | Counted, and said under `limits`. Neither listed nor compared, with one exception: a pattern that covers the Memory the registration names lists that Memory |
| An Amazon S3 access point | Counted, and said under `limits`: the bucket behind an access point is not in the policy, so it is neither listed nor compared |

- **"Every" is decided from the part that names the store, and from
  nothing behind it.** That part must be a wildcard and nothing else:
  `arn:aws:s3:::*/reports/*` names every bucket whatever keys it names, and
  a name family such as `arn:aws:s3:::team-*` or `.../memory/team*` is a
  pattern, whatever names it happens to cover.
- **A Memory named by its family.** The id of a Memory ends in ten
  characters the service adds, so a role that is made before its Memory can
  only name the family (`.../memory/<name>-*`), which is what the
  blueprint's own Runtime role does. When such a pattern covers the Memory
  the registration names, in the Runtime's account and Region, that Memory
  is listed, read and compared exactly as one named by its ARN: `granted`
  is true and the findings about its key and its classification apply.
  What a registration names as its Memory is free text. It is compared
  with a pattern only when it has the form of a Memory id. A pattern of
  Memory resources that covers no Memory the registration names raises no
  finding: whether the role can use a Memory that is not declared cannot
  be told from a pattern, and `limits` says so.

- Five kinds are recognised: `s3_bucket`, `knowledge_base`, `memory`,
  `dynamodb_table` and `secret`. The last two are listed, and said to be
  unbounded when every one of them is allowed, and are never classified or
  compared: they are part of no finding, and `limits` says so when the
  policies reach one. Which actions read or write the data of a kind is a
  fixed list for each (`_DATA_ACTIONS`), matched as IAM matches an action:
  with `*` and `?`, in any case. Only an action that IAM authorizes against
  the store itself is on a list. `bedrock:RetrieveAndGenerate` is not: IAM
  gives it no resource, so it can only be allowed on `*`, and which
  knowledge base it retrieves from is decided by `bedrock:Retrieve`. A role
  with `RetrieveAndGenerate` on `*` and `Retrieve` on one knowledge base,
  which is the policy the Amazon Bedrock User Guide gives, reaches that one
  knowledge base.
- `NotAction` is read as every action, and `NotResource` as every resource.
  Both are upper bounds, as everything here is.
- A statement with a `Condition` is read like any other. A store that only
  such statements grant is marked `conditional`.
- The bucket that holds the Runtime's own code is labelled `code_artifact`
  and takes part in no finding.

**What else is read**, about what the policies name, and only in the
Runtime's own account and Region:

- The classification tag of each bucket and knowledge base. The tag key is
  `PORTAL_DATA_CLASSIFICATION_TAG` (`data-classification` unless set), and
  its value is compared, in any case, with the four values of the
  registration schema: `public`, `internal`, `confidential`, `restricted`.
  Any other value counts as no classification, and `limits` says so. A
  knowledge base's tags are read from the Agents for Amazon Bedrock API
  (the SDK client `bedrock-agent`), which is the API a knowledge base is
  made with: the operation of the same name of the Amazon Bedrock control
  plane serves models, guardrails and jobs, and not a knowledge base.
- Of each AgentCore Memory the policies name: whether it is encrypted with
  a customer managed key, its event expiry, the number of its strategies
  and its classification tag. No event and no record. The Memory the
  registration names is read when the policies grant it: by its ARN, by a
  pattern that covers it, or with every Memory.
- **A Memory that is declared and not granted is asked nothing**, whether
  it exists or not. Its entry carries `declared: true`, `granted: false`
  and no ARN and no settings, and `limits` says "The Memory the
  registration names is not granted by the role's policies, so nothing was
  read of it." When a policy of the role was not read, `granted` is null
  and the sentence is "The Memory the registration names is not granted by
  the policies of the role that were read, so nothing was read of it." A
  registration is written by the people it governs, and the cell's reader
  can read the settings of every Memory of its account, which in an
  account several tenants share includes another tenant's. So what a
  registration names never decides what is read: only the role's own
  policies do. The answer is the same whatever that Memory is, and whether
  there is one.
- Of each guardrail that a `bedrock:ApplyGuardrail` statement names by ARN:
  whether its working draft holds a sensitive-information policy, with how
  many types of personal data it blocks or anonymizes and how many regular
  expressions. Never a pattern, and never a judgement of whether the
  policy is enough for a classification.

A store in another account or Region than the Runtime is listed and not
read, and `limits` says so.

**In an account several tenants share**, what the role's own policies name
is read, whoever's it is. A role whose policy names a bucket, a knowledge
base, a Memory or a guardrail of another tenant of the account is shown
that store's classification tag and settings, and so is a role that is
allowed every Memory while its registration names another tenant's: the
upper bound says that the role can reach it, and a permissions boundary
that would stop the role itself is not evaluated. Such a policy takes an
IAM deployment in the account. A registration takes none, and a
registration alone reads nothing.

**The findings.** Each names its cause, and what is not known raises none
and is said under `limits`: a tag that could not be read, a guardrail that
cannot be attributed, an agent with no registration, a policy of the role
that was not read. They are listed most severe first.

| Code | Severity | True when |
| --- | --- | --- |
| `DATA_REACH_UNBOUNDED` | high | The role's policies allow access to every S3 bucket, every knowledge base or every AgentCore Memory, so what the agent can reach is not bounded by its registration. Raised for an agent with no registration too |
| `DATA_CLASSIFICATION_EXCEEDED` | high | A store the role can reach carries a classification above the one the registration declares |
| `MEMORY_NOT_DECLARED` | medium | The role can use a Memory that the registration does not name |
| `SENSITIVE_DATA_WITHOUT_PII_POLICY` | medium | The registration declares `confidential` or `restricted`, the role names one or more guardrails, every one of them was read, and none holds a sensitive-information policy |
| `MEMORY_WITHOUT_CUSTOMER_KEY` | medium | The registration declares `confidential` or `restricted`, and a Memory the role can use is not encrypted with a customer managed key |
| `DATA_STORE_UNCLASSIFIED` | low | The registration declares a classification, and stores the role can reach carry no classification tag, so they could not be compared |
| `MEMORY_DECLARED_NOT_GRANTED` | low | The registration names a Memory that the role's policies do not grant |

Two of them rest on what the policies do not name:
`SENSITIVE_DATA_WITHOUT_PII_POLICY` and `MEMORY_DECLARED_NOT_GRANTED`.
Neither is raised when a policy of the role could not be read, or when the
role carries more policies than are read: the policy that was not read can
name the Memory, or a guardrail that holds such a policy. `granted` of the
declared Memory is then null, and `limits` says that nothing was concluded
from what the policies do not name.

**What an empty list of findings means** is said by `comparison`, on every
answer that was read:

| `comparison` | Meaning | What the reader is told |
| --- | --- | --- |
| `complete` | Every comparison was made, and nothing but the four standing limits applies | No difference was found between what the registration declares and what the role's policies allow |
| `partial` | Something was not read or not compared, and `limits` says what: a tag that could not be read, a store named by a pattern, a policy that was not read, a kind that is never compared | No finding was raised from what was read. It is not "no difference": what was not compared is listed |
| `not_registered` | The agent has no registration, so nothing was compared with one. Only `DATA_REACH_UNBOUNDED` can be raised | Nothing was compared, because the agent has no registration |
| null | `readable` is false: nothing was read | The reason in `detail` |

The findings are worked out when this route or the evidence document is
asked for, from what was read of the role. That read is kept for 900
seconds (see "What it costs"), and `assessed_at` is when it was made, not
when the route was asked: a finding whose cause was removed since then
stays listed until the role is read again. They are not part of the
agent's risk level, and the export has no column for them.

**The guardrail.** `observed.guardrail.state` is one of:

| `state` | Meaning |
| --- | --- |
| `named` | The policies name `count` guardrails by ARN. `sensitive_information` holds the counts (`pii_entity_types`, `blocked`, `anonymized`, `regexes`), or is null when every one of them was read and none holds such a policy |
| `none` | The policies name no guardrail |
| `inference_gateway` | They name none, and the Runtime's configuration names the platform inference gateway. The guardrail is applied there and cannot be attributed from the cell; `detail` says so, and no finding is raised |
| `not_attributable` | A statement allows `bedrock:ApplyGuardrail` on every guardrail, or on guardrails named by a pattern, so which one applies cannot be told from the policies |
| `not_readable` | Guardrails the role names could not be read, and no other one holds a policy, so whether one applies is not known. A guardrail in another account or Region is not read |

**Who is sent what.** Every mapped role that reads the agent is sent what
is declared, the findings, the limits, `observed.counts` (how many stores
of each kind), `unbounded`, the guardrail and the settings of each Memory.
The names are `observed.role_arn`, the stores with their ARNs, and the ARN
of each Memory. They are sent to `security`, `platform` and `sre` for every
agent, and to an `approver` for the agents it may decide on
(`authorities.DATA_ACCESS_DETAIL_ROLES`): an approver decides on the data
classification of a registration, for the tenants its groups hold by name
in `PORTAL_GROUP_TENANT_MAP`, which is the rule of the approve action
itself. So an approver is sent the names of an agent when it holds every
tenant the agent belongs to ([Read scope](#read-scope), "Whose an item
is"). What the caller reads plays no part: an approver of one tenant who
is also in a group that reads the fleet (a finops group, an auditors'
group) reads the agents of the other tenants and is sent no name of
theirs, as neither group alone would be. Where the read function is given
no tenant map (`PORTAL_READ_SCOPE` is `fleet` and `PORTAL_GROUP_TENANT_MAP`
is not set), an approver holds no tenant there and is sent no names; the
map the action functions decide with is the one to hand to the read
function too. `details_shown` says which answer this is, for this caller
and this agent. The id of a Memory is sent to everyone when it is the
one the registration names, which whoever reads the agent reads there. The
id of any other is a name the policies hold, and follows the stores. No
sentence of a finding or of a limit names a store, a role or an account.

**An agent whose role cannot be read answers 200** with `readable: false`,
`observed: null`, no findings, `comparison: null`, what the registration
declares, the four standing limits, and the reason in `detail`:

| Case | `detail` |
| --- | --- |
| The agent has no Runtime | "This agent has no Runtime." |
| The Runtime's account has no reader | "There is no reader in this agent's account, so what its role can reach cannot be read." |
| The reader could not be used for this inventory | "The reader of this agent's account could not be used (<error code>), so what its role can reach was not read." |
| The reader works and did not list the Runtime | "The agent's Runtime was not found by the reader of its account, so what its role can reach was not read." |
| The cell has not granted the reads | "The agent's cell has not granted the data-access reads." |
| The Runtime's role was not read | "The role this agent's Runtime runs as is not known, so its policies were not read." |
| The role is in another account than the Runtime | "The role this agent's Runtime runs as is in another account, where its policies were not read." |
| The role's policies could not be listed | "The policies of the role this agent's Runtime runs as could not be read (<error code>)." |

**What it costs.** Nothing when the inventory is loaded. The reads are made
when this route or the evidence document is asked for, for the one role,
and are kept in the process for 900 seconds for each role, whoever asked:
the answer is then cut to what the caller's role is sent. At most 20
policy documents, 25 buckets, 25 knowledge bases, 10 Memory resources and
5 guardrails are read for a role, and what was not read is said under
`limits`. The role's policies are the one read that must succeed. Every
other read fails on its own, as a sentence under `limits` with the error
code, and an observation in which something failed is kept only for
`PORTAL_CACHE_TTL_SECONDS`. A failure to list the policies is not kept.

```ts
interface AgentDataAccess {
  agent_id: string;
  assessed_at: string | null;      // when the role's policies were read (kept for up to 900 seconds), not when this was asked. With readable false: when the answer was made
  readable: boolean;               // false: what the role can reach could not be read, and detail says why
  detail: string | null;
  details_shown: boolean;          // the caller is sent role_arn, the stores and the ARN of each Memory: by its role, and an approver only for an agent of the tenants it holds
  declared: {
    data_classification: string | null;   // public | internal | confidential | restricted, as the registration says it
    memory_id: string | null;      // the id, also when the registration gives the Memory's ARN
    registered: boolean;           // false: the agent has no registration, so nothing is declared
  };
  observed: {
    basis: string;                 // "the identity policies of the role the Runtime runs as"
    role_arn: string | null;       // detail roles only
    policies_read: number | null;
    policies_truncated: boolean;   // the role carries more policies than were read, or one of them could not be read
    unbounded: ("s3_bucket" | "knowledge_base" | "memory" | "dynamodb_table" | "secret")[];   // the kinds of which every store is allowed
    stores: {                      // detail roles only; empty for every other role
      kind: "s3_bucket" | "knowledge_base" | "memory" | "dynamodb_table" | "secret";
      resource: string | null;     // the store's ARN
      access: "read" | "write" | "read_write" | null;
      conditional: boolean;
      label: "code_artifact" | null;
      classification: string | null;   // one of the four values; null when none was read
      declared: boolean | null;    // a Memory: the registration names it. Null for every other kind, and without a registration
    }[];
    counts: Record<string, number>;   // stores per kind, for every role
    memory: {
      memory_id: string | null; resource: string | null;   // resource: null for a declared Memory that is not granted, of which nothing is read
      declared: boolean | null;
      granted: boolean | null;     // false: no policy grants it, and every policy was read. Null: not known, a policy of the role was not read
      customer_managed_key: boolean | null;   // null: its encryption was not read
      event_expiry_days: number | null; strategies: number | null;
      classification: string | null;
    }[];
    guardrail: {
      state: "named" | "none" | "inference_gateway" | "not_attributable" | "not_readable";
      count: number | null; detail: string | null;
      sensitive_information: { pii_entity_types: number; blocked: number; anonymized: number; regexes: number } | null;
    } | null;
  } | null;                        // null when nothing was read
  findings: { code: string; severity: "high" | "medium" | "low"; detail: string }[];
  comparison: "complete" | "partial" | "not_registered" | null;   // what an empty findings list means; null when nothing was read
  limits: string[];                // what the comparison does not cover; on every answer. The first four are always the same
}
```

### Accounts that several tenants share

In an account and Region for which `PORTAL_CELLS` names more than one
tenant, the account does not say whose a Runtime is: the Runtime's own
`tenant-id` tag does (`authorities.tenant_for`), for who reads it and for
who may contain it. The tag is then an authority, and the blueprint guards
it with a service control policy, the tenant-tag guard (SCP-14 of the
management stage), attached to the accounts the operator names. The read
API reports whether the guard is there.

`GET /fleet/shared-accounts` returns a list, by account and then Region:

```ts
interface SharedAccount {
  account_id: string;
  account_alias: string | null;
  region: string;
  tenants: string[];               // in order, always more than one
  tenant_tag_guard: {
    state: "verified" | "not_found" | "unknown";
    checked_at: string;
    policy_name: string | null;    // with verified: the policy that holds the statements, or most of them
    attached_to: "account" | "ou" | "root" | null;   // with verified: where that policy is attached
    detail: string | null;         // why it was not found, or why it could not be checked
  };
}
```

| `state` | Meaning |
| --- | --- |
| `verified` | Every statement of the guard was found in a service control policy attached to the account or to one of its parents, in the form that matches resources of the account's partition, and the account is one a service control policy binds. A `Deny` on any of them applies to the account, so the statements may be spread over several policies, and `detail` then says over how many |
| `not_found` | The policies were read, and one statement or more is not among them, or the guard cannot have an effect on this account. `detail` says how many were found, which are missing, which were found under the guard's name and differ, and which name resources of another partition; or that the account is the management account of its organization |
| `unknown` | The policies could not be read, or the portal's package holds no usable copy of the guard's statements. `detail` says why. It is never shown as `not_found` |

- **What `verified` says, and what it does not.** It says that the
  statements of the guard are attached where they bind this account. It
  does not say that no tenant can act as another. What the guard itself
  leaves open is listed where it is defined
  (`packages/organizations/src/scps/scp-14-tenant-tag-guard.ts`, "What it
  does not close"). One thing no service control policy can close: a
  session tag wins over a role's tag, and a service control policy binds
  only the account's own principals. A role that a tenant creates or
  re-trusts for a principal outside the account (another account, or an
  OIDC or SAML provider) can be assumed with `tenant-id` set to another
  tenant, and that session passes the guard's statements as that tenant.
- **Where the statements come from.** The API holds no copy of them. They
  are one file, written from the TypeScript that renders the policy
  (`tenantTagGuardStatements()` in `packages/organizations`) by the
  blueprint's conformance suite, which also holds the file equal to that
  TypeScript. `build.sh` puts it in the package as
  `guard/tenant-tag-guard.json` (see [Build](#build)), and in a source
  checkout the blueprint's own file is read. So a change of the policy
  reaches the portal with the next build of the API, with no change here,
  and a portal that runs an older build reports an account that carries
  the newer policy as `not_found` until it is built and deployed again.
  The file is the vector the conformance suite writes (an object with
  `schema` `agenticai.tenant-tag-guard/1.x` and `statements`, and beside
  them scalars or lists of scalars) or the statements alone as a JSON
  array. A file that holds any other object (a second group of
  statements, say), a statement that is not a `Deny`, or two equal
  statements is refused, and so is one written for another tag key than
  `tenant-id`, and one that holds a name twice in one object: the state is
  then `unknown` for every account. The portal never reports `verified`
  from a file it does not wholly understand.
- **A statement counts only when it is equal to the guard's:** the same
  effect, actions, resources and conditions. Its name (`Sid`) is not
  compared, action names are compared in any case, a value given once or
  as a list of one is the same, and so is the order of a list. A
  statement may have `Action` or `NotAction`, `Resource` or `NotResource`,
  and a condition or none: each form is looked for like any other, and
  none is left out of what is required. A statement that carries the
  guard's name and differs (an exemption that was added, another tag key,
  one resource of two) is not the guard's, and `detail` says so.
- **What is compared is the content, as it is written.** The order of a
  statement's elements, of the operators and keys of its condition and of
  the values of a list says nothing, and neither does white space or how
  a character is escaped in the policy's text. Everything else is
  compared character for character: a resource (`runtime/??*` is not
  `runtime/*`), a condition operator, a condition key, and every value.
  The reader reads nothing into a value. A policy variable
  (`${aws:ResourceTag/tenant-id}`) is the guard's only as that text, under
  the key and the operator the guard has it under: the variable of
  another tag, the same text without its braces and the two variables of
  a statement under each other's key each make another statement. A list
  of patterns (`T?????-??`) is the guard's only when it holds exactly the
  guard's patterns, each in its own case: one pattern fewer, one more and
  one in another case each make another statement. Action names are
  compared in any case only in the letters A to Z, as IAM names them: a
  name written with a letter outside ASCII that looks like one of them is
  another name. A value written as a JSON boolean or number stands for
  its text.
- **One statement fewer is not the guard.** With one statement missing
  the state is `not_found` and `detail` names it, whichever statement it
  is and wherever the policy is attached. For a statements file of ten:
  "9 of the guard's 10 statements were found in the 1 service control
  policy that was read. Not found: " and the name of the missing one. How
  many statements there are and what they are called is the file's to
  say: the API fixes neither.
- **A policy text that holds a name twice** in one object (`Condition`
  twice in a statement, say) has no one reading: the reader here would
  keep the last, and which one is evaluated is not documented. Such a
  policy is counted among those that could not be parsed, and nothing of
  it is the guard's: `detail` ends "1 of the policies could not be
  parsed." The guard in another policy beside it is still found.
- **The policy's `Version` is not read.** A variable in a condition value
  is read as a variable only in a policy of the version `2012-10-17`, and
  every service control policy carries that version (IAM User Guide,
  "Troubleshoot IAM policies"; AWS Organizations User Guide, "SCP
  syntax").
- **The partition of the account.** The statements are rendered for the
  `aws` partition: `arn:aws:bedrock-agentcore:*:*:runtime/*` names no
  Runtime whose ARN begins `arn:aws-us-gov:`. For an account of another
  partition a statement counts when its resources name that partition (or
  a pattern that covers it, or `*`). The statements as rendered, attached
  there, match nothing and are reported as `not_found`, and `detail` names
  them.
- **The management account.** A service control policy has no effect on
  the users and roles of the organization's management account. A shared
  account that is the management account is `not_found` whatever is
  attached to it or above it, and `detail` says why. Which account that is
  is read from the ARN of the policies, which names the management
  account: no further read and no further permission.
- **How it is read.** From AWS Organizations, with the read function's own
  role ([IAM_ACTIONS.md](IAM_ACTIONS.md), section 1a): the account's
  parents up to the root (at most seven levels), the service control
  policies attached to the account and to each parent, and the content of
  each. A policy that the list marks as AWS managed is skipped. AWS
  Organizations serves these reads to the management account and to a
  delegated administrator, and to no other account. A portal whose account
  is neither reports every shared account as `unknown` with that reason,
  and so does an account that is not in the portal's organization.
- **It is a report and nothing else.** Who may contain an agent, who may
  release it and who reads it do not depend on the answer, and the action
  functions do not read it.
- **Shared is said as the caller reads.** An account is shared, for a
  caller, when cells of more than one tenant that the caller reads run
  there, and `tenants` lists those. That another tenant runs in the same
  account is a fact about that tenant: a caller who holds one tenant of an
  account is not told that others are there and gets an empty list, and
  AWS Organizations is asked for nothing on that caller's behalf. The roles
  that read the fleet are told of every shared account.
- **On the containment view**, `shared_account` and `tenant_tag_guard` (the
  state alone) say the same for the agent's own account
  ([CONTAINMENT_CONTRACT.md](CONTAINMENT_CONTRACT.md)).
- **How fresh.** The state is kept in the process for 15 minutes for each
  account, and an `unknown` for one minute.
- **Without a shared account** the list is empty, nothing is asked of AWS
  Organizations, and the read role needs none of the three reads.

### What these reads rest on, and what is to be measured

Read in the user guides, the API references and the Service Authorization
Reference of the services. The requests are also checked against the
pinned SDK's own models in the tests:

- Amazon GuardDuty: the severity ranges; that an AI Protection finding
  names the invoking identity as an access key resource; the names of the
  filter criteria, at most 50 values for one attribute and 50 findings for
  one request; that `findingStatisticTypes` is deprecated in favour of
  `groupBy`.
- AWS Security Hub CSPM: at most 20 values for one filter attribute; that
  an account which is not subscribed answers `InvalidAccessException`; the
  values of the compliance and workflow status; the product ARN of a
  control finding.
- Amazon Inspector: the filters of `ListCoverage` and `ListFindings`.
- IAM Access Analyzer: that `ListFindingsV2` is authorized by the IAM
  action `access-analyzer:ListFindings`; that a finding on an IAM role is
  shown in each Region in which an analyzer is enabled.
- AWS Organizations: which accounts may call the three reads, and that
  `ListPoliciesForTarget` lists only what is attached directly. That a
  service control policy has no effect on users and roles of the
  management account (User Guide, "SCP effects on permissions"), and the
  form of a policy's ARN in the answer of `ListPoliciesForTarget`.
- IAM: that a wildcard may stand in the partition segment of a resource
  ARN, and that `*` at the end of a segment reaches beyond it (User Guide,
  "IAM JSON policy elements: Resource").
- IAM: that the name of a context key is not case-sensitive, and neither
  is the tag key in `aws:ResourceTag/<key>` and `aws:RequestTag/<key>`
  (User Guide, "IAM JSON policy elements: Condition"). A resource that
  carries the tag in two spellings therefore has two readings. That a
  variable in a condition value is read as one only in a policy of the
  version `2012-10-17` (User Guide, "Troubleshoot IAM policies"), and that
  every service control policy carries that version (AWS Organizations
  User Guide, "SCP syntax").
- Amazon Bedrock: that there are two sets of tagging operations and that a
  resource made with the Agents for Amazon Bedrock API, as a knowledge
  base is, is served by that API's `ListTagsForResource` (User Guide,
  "Tagging Amazon Bedrock resources"); that the one IAM action
  `bedrock:ListTagsForResource` authorizes it and names `knowledge-base`
  as a resource type; that `bedrock:RetrieveAndGenerate` has no resource
  type and `bedrock:Retrieve`, `IngestKnowledgeBaseDocuments`,
  `DeleteKnowledgeBaseDocuments` and `StartIngestionJob` take
  `knowledge-base`; that every data action of an AgentCore Memory on the
  list takes `memory` (Service Authorization Reference, read on
  2026-11-29). The pinned SDK's own model refuses a knowledge base's ARN
  for the control plane's operation, which a test holds.
- Amazon GuardDuty attack sequences: the five finding types and their
  critical severity; that `type` is an attribute `ListFindings` can be
  asked by and nothing inside a sequence is; the fields of a sequence
  (`Service.Detection.Sequence.Actors[].User`, `.Resources[].Data.AccessKey`),
  which a test holds against the pinned SDK's model of a finding. That
  GuardDuty is a Regional service whose findings stay in the Region where
  the underlying data was generated.
- Amazon Inspector: that the delegated administrator of an organization
  views the findings of its member accounts, and the filters `accountId`
  (`ListCoverage`) and `awsAccountId` (`ListFindings`).
- Amazon Bedrock AgentCore: that `GetAgentRuntime` returns the role, the
  artifact and the network mode, and what `GetMemory` returns. That a
  Runtime with OAuth authentication must use the wildcard principal in its
  resource policy, and that its tokens are validated before the policy is
  evaluated, so that an unauthenticated request never reaches it.
- For every action of sections 1a, 2a and 2b of
  [IAM_ACTIONS.md](IAM_ACTIONS.md), whether the reference names a resource
  type for it.

Measured on 2026-11-30 in an account several tenants share, with the
statements of the tenant-tag guard as an identity policy of probe roles
and no service control policy attached: Amazon Bedrock AgentCore keeps a
tag key in two spellings on a Runtime and on a Tool Gateway (through
`TagResource` and `CreateGateway`; `CreateAgentRuntime` refuses them), and
AWS IAM then reads the tenant of the request and of the resource from the
spelling that is not `tenant-id`. The rule that such a resource names no
tenant rests on that.

Measured on 2026-12-01 with the guard attached to that account as a
service control policy, once, for 37 minutes (the build of commit
`a946825`, one Region): the portal reported the account as `verified` at
its read 14 minutes 14 seconds after the attachment, and as `not_found`
again at its read 30 seconds after the detachment. The portal's account is
a delegated administrator of an AWS service in that organization and not
its management account, so the three reads worked under the read
function's own role there: a refusal of any of them is reported as
`unknown`. Read the same day under credentials of that account: the ARN of
a policy in the answer of `ListPoliciesForTarget` names the management
account, as the reader takes it to. That the reader finds the statements
of the build in a policy's text is also held by
`tests/test_tenant_guard.py`. An attachment that stays, and one made by
the management stage itself, have not been measured.

Measured on a deployed portal on 2026-11-30 (the build of commit
`dc8da49`), on 2026-12-01 (the build of commit `a946825`) and on
2026-12-05 (the builds of commits `061831e` and `b54004e`), for a
Runtime of a cell that granted the posture reads: AWS Security Hub CSPM
held a control finding on the Runtime, found by the Runtime's ARN in
`Resources[].Id`, and AWS Config held the result of a rule that evaluated
it, found by its Runtime id (`evaluated` was 1 for both sources).

Not documented, and to be measured in an account before the wording is
relied on:

- What is evaluated of a policy whose text holds a name twice in one
  object, and whether AWS Organizations takes such a text at all. The
  reader counts it as a policy that could not be parsed.
- What the portal shows of a Runtime or Tool Gateway that carries the tag
  in two spellings in a deployed account. The rule is held by the tests,
  on the shapes that were measured.
- That GuardDuty lists finding ids most severe first when asked to, and
  that the account's count from `GetFindingsStatistics` is the number
  `ListFindings` returns for the same criteria.
- That the id of what Amazon Inspector lists as covered holds the image's
  digest, which is how an image named by a digest is found.
- What `GetMemory` needs for a Memory that is encrypted with a customer
  managed key, and that `view=without_decryption` returns its settings.
- That every action is accepted under the deployed reader role with the
  resources of [IAM_ACTIONS.md](IAM_ACTIONS.md).
- That IAM Access Analyzer raises no external-access finding for a role
  whose trust policy names the AgentCore service principal alone, which is
  what every Runtime's role does. If it does, `ROLE_EXTERNAL_ACCESS` would
  be raised on every agent of a cell with an analyzer.
- A GuardDuty finding that names the role of a Runtime cannot be provoked
  on demand. That path rests on the unit tests, built from the shape of a
  finding, and on the filter criteria being accepted.
- The shape of an attack sequence as the service returns it. It is taken
  from the pinned SDK's model and the user guide. A sample finding
  (`CreateSampleFindings` for `AttackSequence:IAM/CompromisedCredentials`)
  shows whether the service also fills `Resource.AccessKeyDetails` on one,
  when the owner of the account agrees to make it.
- One read of a tagged knowledge base under the deployed reader role: that
  the Agents for Amazon Bedrock endpoint returns its tags, under the
  `bedrock:ListTagsForResource` statement the cell already grants.
- That Amazon Inspector accepts the two account filters under the
  deployed reader role, in an account that is and in one that is not a
  delegated administrator.

## Billed cost

Opt-in. What an agent costs comes from AWS Cost Explorer, grouped by the
cost allocation tags the blueprint puts on a cell's resources. The read API
never asks AWS Cost Explorer anything. A scheduled collector does, and the
read API serves what it stored:

- Every request to the AWS Cost Explorer API is billed (0.01 USD for each
  request in the public price list), and each page of an answer counts as a
  request (AWS Cost Explorer pricing and FAQ, read on 2026-11-30). A
  signed-in person can send the portal as many requests as the edge lets
  through. So no request path may reach that API, and none does: the read
  API imports no code that calls it, its role holds no action for it, and
  `tests/test_cost_routes.py` sends the cost routes a flood and counts not
  one request more to it.
- AWS Cost Explorer refreshes its data at least once every 24 hours, billing
  data is updated up to three times a day, and the user guide recommends a
  caching layer for an application ("Best practices for the AWS Cost
  Explorer API"). Asking more often reads the same figures again.

Without `PORTAL_COST_TABLE` the feature is off, and both routes say so
(`disabled`). **A figure that is not known is `null`, never `0`**: zero is
an amount that was read. Every amount is US dollars, rounded to six decimal
places.

### The collector

`cost_handler.handler` (`portal_api/cost/collector.py`). Its schedule
invokes it; it serves no route and no request to the portal reaches it. It
takes nothing from the event that invokes it: whoever may invoke the
function starts exactly the run the schedule starts, and each run is billed
like any other. One run:

1. For each account whose cells name a cost reader role (`costRoleArn`), it
   assumes that role with the external id of the account's cells (session
   name `portal-cost`) and asks AWS Cost Explorer three things about the
   account's own cost:

   | Reading | Granularity | Period | Grouped by the tags |
   | --- | --- | --- | --- |
   | By agent | `MONTHLY` | The first day of the previous month to tomorrow (UTC): the previous month, and the current month to date | `agent-id`, `tenant-id` |
   | By application | `MONTHLY` | The same | `application-id`, `cost-centre` |
   | Daily | `DAILY` | The last 30 days, today included | `agent-id`, `tenant-id` |

   Every request asks for the metric `UnblendedCost` and carries one
   filter: the linked account is the account itself, and the record type is
   none of `Credit`, `Refund`, `Tax`. In a member account the first part
   changes nothing. In the management account of an organization the same
   request without it returns the cost of every account (API reference), so
   an account is always read for its own cost alone. A request groups by
   two tags at most, which is the service's limit and the reason for three
   readings. A grouped answer carries no total: the account's total is the
   sum of the groups of the first reading, so there is no fourth request.
2. With the same role it asks AWS Budgets for the budget of each cell of
   the account, by its exact name `agenticai-<environment>-<tenant id>`
   (`DescribeBudget`; the list of an account's budgets is never asked for).
   That is the budget the Workload stack creates when it is given a
   notification address. The budgets are read whatever AWS Cost Explorer
   answered.
3. It reads which cost allocation tags are active from the payer account,
   through the billing tag reader when one is configured
   (`ListCostAllocationTags` for the five keys `agent-id`, `tenant-id`,
   `application-id`, `cost-centre`, `environment`). A member account is
   refused that list (measured).
4. It stores one item for each account, as soon as that account was read
   and before any other account is waited for, and one for the run at the
   end.

**Bounds.** A reading follows at most 5 pages. When the reading by agent
still names a next page after that, one more request, without groups, asks
for the account's total, and what the groups did not cover is stored as not
read: it is in the total and in no tagged or untagged amount. So one run
sends at most 16 requests for an account, 3 when every answer fits in one
page, and one more to the payer account. **Each of them is sent once.** The
clients that use a cost reader role or the billing tag reader are made
without the SDK's retries (`portal_api/aws/session.py`,
`ONE_ATTEMPT_CONFIG`): a request the SDK sent again after a timeout, a
server error or a throttle would be a billed request that this bound and
the stored count (`requests`) leave out. A request that fails is the
account's state until the next run, which is the retry; the function's own
clients (the snapshot table, the request that assumes a role) keep their
retries. A daily reading that was cut keeps
no series at all, so a gap never looks like a day without cost. An
account's item keeps the 500 largest groups of each monthly reading and the
200 largest daily series; the sums over every group that was read are kept
beside them, so no total and no allocation figure changes with what is
kept. An item above 350,000 bytes is not written and nothing is cut to make
it fit: the account is stored as `error` with `SnapshotTooLarge`, and the
run fails.

**Time.** The function's time is watched before every request. With 45
seconds or less left nothing more is asked of an account: no account is
begun, no budget is asked for, and no request, and no further page of a
reading, is sent to AWS Cost Explorer. Such an account is stored as
`not_reached`, with the budgets it had read and the requests it had sent; a
budget that was not asked for says `RunEnded`. A request is sent once and
ends within the client's timeouts (3 seconds to connect, 10 to read), which
is what the 45 seconds are kept back for, beside the tag status and the
writes. With 20 seconds or less left the tag status of the payer account is
not asked for either (`RunEnded`), and the run is stored with what the
accounts' own readings say. Each run begins half the list of accounts
further on than the run before (`run_order`), so the accounts one run did
not come to are the first of the next, and no account is last at every
run.

**How the read of an account went** is a state of the account, never a
failure of the run, and one account never stops another. Each account's
item is written as soon as that account was read, on the account's own
thread: a slow account cannot keep back what was read for the others, and
when the function's time runs out on it they are already stored.

| Account state | When |
| --- | --- |
| `ok` | The three readings were read. Only this state carries figures |
| `role_missing` | The cost reader role could not be assumed (`AccessDenied`): the account has not deployed it, or its trust names another collector role or external id |
| `cost_explorer_denied` | The role was assumed and AWS Cost Explorer answered `AccessDeniedException`. The error does not say why, so the sentence names the three causes: the role lacks `ce:GetCostAndUsage`, AWS Cost Explorer has not been enabled for the account, or the payer account switched off Cost Explorer access for member accounts (which refuses the API "regardless of the IAM actions", AWS Cost Management policy examples) |
| `data_unavailable` | `DataUnavailableException`: AWS Cost Explorer has no data to give yet. After it is enabled, the current month appears in about 24 hours |
| `error` | Anything else, with the error code alone. Also `UnitNotUSD` (the account is answered for in another currency, which is never added to dollars or shown as dollars), `MalformedAnswer` (an answer that is not of the documented form is used for nothing) and `SnapshotTooLarge` |
| `not_reached` | The function's time ran out before the account was read whole. Nothing more was asked of it, and the next run begins with it |

**The status of a tag.** Only the payer account can say whether a tag is an
active cost allocation tag, and from a member account an inactive tag and
an active tag with no tagged cost look alike: one group with no value that
holds the whole total (measured). So:

| Tag status | Source | When |
| --- | --- | --- |
| `active` | `payer` | The payer account lists the key as `Active`. `active_since` is the time it gives for the last change |
| `inactive` | `payer` | The payer account lists the key as `Inactive` |
| `not_seen` | `payer` | The payer account does not list the key: it has not seen it on a billed resource yet |
| `active` | `inferred` | No billing tag reader, or its read failed, and a value of the tag came back with the cost of some account. An inactive tag returns none |
| `unknown` | `none` | No billing tag reader, or its read failed, and no value came back. Either the tag is not activated, or nothing that carries it has been billed yet. Never `inactive` |

`environment` is reported with its status only (`grouped: false`): no
reading is grouped by it, so without the payer account it is always
`unknown`. When the read of the payer account fails, the run stores the
error code and the fleet answer carries a warning. A cost allocation tag is
not retroactive: cost from before its activation carries no value of it,
unless a backfill is requested in the payer account. When a tag became
active inside the two months that are shown, the answers say so.

**What is stored.** Two kinds of item in the snapshot table
(`PORTAL_COST_TABLE`), each replaced whole by the next run. Nothing is kept
beside them: AWS Cost Explorer is the history.

| Item | `pk` | `sk` | Holds |
| --- | --- | --- | --- |
| One account | `COST#ACCOUNT#<account id>` | `LATEST` | How its read went, the total of the two months, the groups of the two monthly readings, the daily series, the budgets, and when it was read |
| The last run | `COST#RUN` | `LATEST` | When it ran, the interval it is run at, the status of each tag, how the read of the payer account went, and the outcome of each account |

An item carries its document as one JSON string (`data`), the name of the
document's form (`schema`) and the time it describes (`at`). Amounts are
stored as the decimal text AWS Cost Explorer sent. Every write is a
`PutItem` with the condition `attribute_not_exists(#at) OR #at < :at`: an
item is replaced only by one that describes a later moment, so a run that
was overtaken never puts an older reading over a newer one. The collector
never reads the table back, never updates a part of an item and never
deletes one (`portal_api/cost/snapshot_writer.py` holds its one write). The
snapshot table is not the audit table, and no audit record is ever
replaced.

**When a run fails.** A run that could not store an item raises, after it
stored what it could, so that the function's error alarm reports it. So
does a function whose configuration is refused. A run is not tried again at
once: the next scheduled run is the retry, and until then the read API goes
on showing the snapshot it has and says how old that is.

### The cost of the fleet

`GET /cost/summary`. Answered to a caller one of whose groups gives the
`finops` or the `platform` role, and refused to every other with `403` "The
cost overview requires the finops or platform role", before anything of the
snapshot is read. The rule is decided on every group and not on the single
highest role, as the read scope is: a member of a `finops` group who is
also in an `approver` group has the role `approver` and is still shown the
overview. `can_read_fleet_cost` on `/users/me` says the same to a client.
Both roles read the fleet, and the figures are of whole accounts, so a view
that reads by tenant is refused as well: no aggregate is handed to a caller
who does not read everything it counts.

```ts
interface CostSummary {
  state: 'ok' | 'stale' | 'never_collected' | 'disabled' | 'snapshot_unreadable';
  detail: string | null;             // why the state is what it is; null for ok
  collected_at: string | null;       // when the last run finished
  interval_hours: number | null;     // the interval the collector is run at
  month: string | null;              // YYYY-MM: the current month of the snapshot
  previous_month: string | null;
  currency: 'USD';
  metric: 'UnblendedCost';
  excludes: string[];                // ['Credit', 'Refund', 'Tax']
  estimated: boolean;                // the figures of the current month are an estimate
  lag_note: string;
  accounts: {
    account_alias: string;           // the configured alias, else "account-" and the last four digits
    account: string;                 // the account id masked to its last four digits
    state: 'ok' | 'role_missing' | 'cost_explorer_denied' | 'data_unavailable' | 'error' | 'not_reached' | 'not_collected';
    error_code: string | null;
    detail: string | null;           // a sentence; null for ok
    collected_at: string | null;     // when this account was read
    month_to_date_usd: number | null;  // null unless the state is ok
    previous_month_usd: number | null;
    cells: string[];                 // tenant/agent/environment of the cells configured for the account
  }[];
  accounts_without_cost_reader: string[];  // aliases of the accounts of configured cells that have none
  tags: {
    key: string;
    status: 'active' | 'inactive' | 'not_seen' | 'unknown';
    source: 'payer' | 'inferred' | 'none';
    what_to_do: string | null;       // for a tag that is not active
    active_since: string | null;     // when the payer account activated it
    grouped: boolean;                // false for environment: its status only
  }[];
  totals: { month_to_date_usd: number | null; previous_month_usd: number | null };
  allocation: Record<'agent' | 'tenant' | 'application' | 'cost_centre', {
    tag_key: string;
    available: boolean;              // false when the tag is not active: every figure is then null
    allocated_usd: number | null;    // cost of the current month that carries a value of the tag
    unallocated_usd: number | null;  // cost that carries none
    not_read_usd: number | null;     // cost in groups that were not read; 0 when every group was
    coverage_pct: number | null;     // allocated_usd as a share of the total, one decimal
  }>;
  by_agent: {
    agent_tag: string; tenant_tag: string | null; account_alias: string;
    agent_ref: string | null;        // Agent.id of the one agent whose Runtime carries these two tags there
    month_to_date_usd: number; previous_month_usd: number;
    folded: boolean;                 // true for the row "other" of an account
  }[];
  by_tenant: CostRow[]; by_application: CostRow[]; by_cost_centre: CostRow[];
  budgets: CostBudget[];
  resource_tag_coverage: {
    runtimes_readable: number; runtimes_unreadable: number;
    by_key: Record<string, { tagged: number; untagged: number }>;
  };
  truncated: boolean;
  warnings: string[];
  read_scope: { mode: 'fleet' | 'tenants'; tenants: string[] };
}
interface CostRow { value: string; month_to_date_usd: number; previous_month_usd: number; folded: boolean }
interface CostBudget {
  name: string; account_alias: string; tenant_id: string; environment: string;
  state: 'ok' | 'not_found' | 'not_permitted' | 'error';
  error_code: string | null;
  limit_usd: number | null; actual_usd: number | null; forecast_usd: number | null;
  used_pct: number | null;           // actual_usd as a share of limit_usd, one decimal
  filter_tag_key: string | null;     // the tag the budget filters on, when it filters on exactly one
  filter_tag_status: string | null;  // the status of that tag
  note: string | null;
}
```

| `state` | When | What the answer holds |
| --- | --- | --- |
| `disabled` | The deployment names no snapshot table | No account, no tag, no figure. `resource_tag_coverage` is filled |
| `never_collected` | No run has been stored yet | `accounts_without_cost_reader` and `resource_tag_coverage` |
| `ok` | A run is stored and is not older than twice its interval | Everything |
| `stale` | The last run finished more than twice its interval ago | Everything, and `detail` and `warnings` say that it can be out of date |
| `snapshot_unreadable` | The run could not be read, or what is stored is not a run of the stored form | `detail` with the error code alone, or `SnapshotNotReadable` |

- **Accounts.** One row for each account of the last run, then one
  (`not_collected`) for each account whose cells say `cost` that the last
  run did not read. Whatever is stored for such an account is of an earlier
  collection, which the collector cannot remove, and nothing of it is
  shown: not its figures, which can be of any month, and not its budgets.
  An account whose item cannot be read, or is not there, is `error` with
  `SnapshotNotReadable` or `SnapshotMissing`. An account of the last run
  whose item is of other months than that run's (the run could not store
  it across the end of a month) is `error` with `SnapshotOfOtherMonths`:
  no figure is counted under a month it is not of. An account that gave no
  figures is in no total, and a warning counts those accounts.
  `accounts_without_cost_reader` names the accounts of configured cells
  that have no cost reader. An account is shown by its alias and the last
  four digits of its id, never by the id.
- **Totals** are the sum of the accounts that were read. They need no tag.
- **Allocation.** For each of the four tags cost is grouped by: the cost of
  the current month that carries a value of the tag (`allocated_usd`), the
  cost that carries none (`unallocated_usd`), and `coverage_pct`. The three
  amounts add up to the total. A dimension whose tag is not `active` has no
  figure at all: `available` is false and every amount is `null`. Some
  charges cannot carry a tag, so 100 percent is not the target, and an
  account that hosts unrelated workloads has a large unallocated amount
  (the blueprint's guide says the same of whole-account cost).
- **Rows.** `by_agent` is one row for each pair of `agent-id` and
  `tenant-id` values in each account, largest first. `agent_ref` links a
  row to the one agent whose Runtime runs in that account with exactly
  those two tags; it is `null` when there is none, or more than one. A row
  whose `tenant_tag` is `null` carries the agent's id and no tenant.
  `by_tenant`, `by_application` and `by_cost_centre` add the accounts up by
  one tag. `application-id` is set to the tenant id by the blueprint's
  constructs unless a cell names an application, so the two often show the
  same split. A list is empty when its tag is not active.
- **Truncated.** `truncated` is true when a reading was cut at its page
  limit, or an account has more groups than are kept as rows. The tagged
  cost of the groups that are not listed is one row named `other`
  (`folded: true`), and cost in groups that were not read is in
  `not_read_usd`. A reading that was cut lists no group at all: a group
  that was read holds 0 for a month whose group was not, so no row of it is
  a figure. Its tagged cost is in the allocation and in the rows `other`.
- **Budgets.** One for each tenant and environment of the cells of an
  account with a cost reader. `not_found` is a state, with a sentence: the
  account has no budget of that name. A budget that filters on a tag that
  is not an active cost allocation tag carries the note "The budget filters
  on a tag that is not an active cost allocation tag, so AWS Budgets counts
  no spend against it." Only a monthly budget is shown with figures
  (`TimeUnit` `MONTHLY`, which is what the blueprint creates): every figure
  of these answers is of a month. A budget of another period under the
  blueprint's name is `ok` with no figure and a note that says its period
  ("The budget is not a monthly one: its period is a quarter. ..."). The
  portal never creates or changes a budget.
- **Tag coverage of the Runtimes** (`resource_tag_coverage`) is read from
  the Runtimes of the inventory, not from billing: how many of the Runtimes
  a cell reader read carry each of the five tags. It needs no cost reader
  and is filled whatever the state.

### The billed cost of one agent

`GET /cost/agents/{id}`. Open to every mapped role, like the other reads of
an agent, and scoped the same way: an agent the caller does not read
answers `404` as one that does not exist, before anything of the snapshot
is read. The answer is the same for every caller who reads the agent, with
one exception: `not_attributable` (below) is said to a caller who reads by
tenant, where a caller who holds every tenant of the account is shown the
figure.

```ts
interface AgentCost {
  agent_id: string;
  state: 'ok' | 'no_spend' | 'disabled' | 'never_collected' | 'snapshot_unreadable' | 'no_runtime'
       | 'runtime_not_read' | 'no_cost_reader' | 'account_unreadable' | 'untagged' | 'not_attributable'
       | 'tag_not_active' | 'tag_status_unknown';
  detail: string;                    // why the state is what it is, as a sentence to show
  collected_at: string | null;       // when the agent's account was read
  stale: boolean;                    // older than twice the collector's interval
  tag: { key: 'agent-id'; value: string | null };        // as the agent's Runtime carries it
  tenant_tag: { key: 'tenant-id'; value: string | null };
  month: string | null; previous_month: string | null;   // YYYY-MM
  month_to_date_usd: number | null;  // null unless the state is ok
  previous_month_usd: number | null;
  daily: { date: string; usd: number }[];  // the last 30 days, oldest first; empty unless the state is ok
  budget: CostBudget | null;         // the budget of the agent's tenant in its environment
  basis: string;                     // what the figure covers
  lag_note: string;
  tag_shared_with: number | null;    // other Runtimes the caller reads with the same two tags in that account
}
```

| `state` | When |
| --- | --- |
| `disabled` | The deployment names no snapshot table |
| `never_collected` | No run has been stored yet, or the agent's account has a cost reader that no run has read yet |
| `snapshot_unreadable` | The snapshot could not be read |
| `no_runtime` | The agent has no Runtime: there are no tags to attribute cost by |
| `runtime_not_read` | The agent names a Runtime that no cell reader read (no reader in its account, a reader that failed, or a Runtime the reader did not list), so its tags are not known |
| `no_cost_reader` | The account of the agent's Runtime has no cost reader role |
| `account_unreadable` | The account has one and gave no figures: the sentence is the account's own. Also when the account's reading by agent was cut at its page limit (no group of it is a figure, whether the agent's was read or not), and when the account has more groups than are kept and the agent's is not among them: neither is "no spend" |
| `untagged` | The Runtime carries no `agent-id` tag |
| `not_attributable` | The account of the Runtime holds cells of more than one tenant, in any Region, and the Runtime's `tenant-id` tag does not say that the cost under its tags is of tenants the caller holds. No figure, and no word about whether a row exists. `detail` has two forms: one for a Runtime whose tag names no tenant of the account that the caller holds, and one for a Runtime whose tags hold the key in more than one spelling ("The tags of the Runtime hold the tenant-id key in more than one spelling, so they name no tenant, ...") |
| `tag_not_active` | `agent-id`, or `tenant-id` when the Runtime carries one, is `inactive` or `not_seen` in the payer account |
| `tag_status_unknown` | The status of one of them is `unknown` |
| `no_spend` | The tags are active and no cost carries them in the two months |
| `ok` | The tags are active and cost carries them |

Only `ok` carries figures. `no_spend` and `tag_status_unknown` are told
apart on purpose: with active tags, no row means no cost; without a known
status, no row means nothing.

**Whose a row of cost is.** A row is an agent's when the agent's Runtime
runs in that account and carries exactly the row's two tag values: the same
`agent-id`, and the same `tenant-id` or none on both.

- The tags are those the cell reader read on the Runtime, never those a
  registration claims: a registration is written by the people it governs,
  and cannot bring another tenant's cost into its writer's view.
- Cost that carries the agent's `agent-id` and another `tenant-id`, or no
  `tenant-id` where the Runtime carries one, is not the agent's. In an
  account several tenants share it can be another tenant's resource with
  the same agent id.
- **Who is shown a row.** A snapshot is of a whole account, in every
  Region (the request filters on the linked account and on nothing else),
  and the read scope decides whose a Runtime is by its account and Region.
  The two differ in an account that tenants hold in different Regions:
  there a Runtime in one tenant's Region can carry the tags of another
  tenant's cost, or none that says whose the cost is. So a caller who reads
  by tenant is shown the cost under a Runtime's tags only when it is of
  tenants the caller holds, judged on every tenant with a cell in the
  account, whatever the Region (`portal_api/read_scope.py`,
  `cost_tenants`): with one tenant in the account, that tenant; with
  several, the tenant the Runtime's own `tenant-id` tag names when it is
  one of them, else every one of them. Otherwise the answer is
  `not_attributable`, with no figure. That answer does say that the account
  holds another tenant. The tenant is the one the Runtime's tags name
  (`tenant_tag` in `portal_api/authorities.py`), which is none for a
  Runtime that carries the key in more than one spelling: the cost under
  its tags is then shown only to a caller who holds every tenant of the
  account, and `detail` says that the spellings are why. Which row is
  looked up is another matter: it is the row with the value under the
  exact key `tenant-id`, the key the collector asks AWS Cost Explorer to
  group by. How AWS Cost Explorer groups the cost of a resource that
  carries the key in two spellings was not measured. In an account of one
  tenant nothing is withheld, and a caller who reads the fleet is shown
  every row. What another tenant bills in an account changes nothing a
  caller of one tenant is sent
  (`tests/test_cost_routes.py` for tenants in one Region,
  `tests/test_review_wave5_cost.py` for tenants in two).
- The figure is of the tag pair. When several Runtimes carry the same pair
  in one account, each of them shows the same figure, and
  `tag_shared_with` and `detail` say how many others the caller reads.
- The budget is the one of the agent's cell, a tenant the caller holds.
  Nothing else of the account is in the answer: no total of the account,
  and no row or budget of another tenant.
- **What is not in the figure.** The cost of an agent is what is billed in
  the account of its Runtime. What the agent uses in another account is not
  in it: with centralized governance (the D-03 topology of the blueprint)
  the Tool Gateway and the application inference profile of a cell live in
  the Platform account, so an agent's model use is billed there. `basis`
  says so on every answer.
  The fleet answer lists those rows under the Platform account when that
  account has a cost reader. Credits, refunds and tax are left out.

### What rests on documentation, and what is to be measured

Read in the AWS documentation on 2026-11-30:

- A request to the AWS Cost Explorer API costs 0.01 USD and each page of a
  paginated answer counts as a request (pricing page, FAQ).
- `GetCostAndUsage` groups by two keys at most; a group key is
  `<key>$<value>` and cost with no value is under `<key>$`; the start of a
  period is inclusive and its end exclusive; the management account of an
  organization is given the cost of all member accounts (API reference).
- AWS Cost Explorer updates its data at least once every 24 hours; after it
  is enabled the current month is available in about 24 hours; it cannot be
  enabled through the API (user guide).
- Unchecking "Linked Account Access" in the payer account's Cost Explorer
  preferences denies member accounts the Cost Explorer API whatever their
  IAM permissions (AWS Cost Management policy examples).
- A user-defined tag can take up to 24 hours to appear for activation and
  up to 24 hours to activate; member accounts have no access to the cost
  allocation tags of the payer account; `LastUpdatedDate` of a tag is "the
  last date that the tag was either activated or deactivated".
- `DescribeBudget` is authorized by `budgets:ViewBudget`, whose resource
  type is the budget (`arn:aws:budgets::<account>:budget/<name>`);
  `ce:GetCostAndUsage` has one optional resource type, a billing view;
  `ce:ListCostAllocationTags` has none (Service Authorization Reference).
- The two endpoints: `ce.us-east-1.amazonaws.com` and
  `budgets.amazonaws.com` for the `aws` partition, as the pinned SDK
  resolves them.
- The time unit of a budget is one of `DAILY`, `MONTHLY`, `QUARTERLY`,
  `ANNUALLY` and `CUSTOM` (AWS Budgets API reference).

Measured in the three accounts of the validation organization (2026-11-28
and 2026-11-29): `GetCostAndUsage` answers in every account; a member
account is refused `ListCostAllocationTags`; an inactive tag and an active
tag with no tagged cost come back alike; the five tags were activated in
the payer account on 2026-11-29 at 00:15 UTC; no budget exists.

Measured in the cell account that deployed a cost reader, on 2026-11-30
(the live run on the build of commit `dc8da49`), on 2026-12-01 (the one
on the build of commit `a946825`) and on 2026-12-05 (the ones on the
builds of commits `061831e` and `b54004e`): a request for the account's
totals with the collector's filter and the same request without the
linked-account part of that filter came back alike, to the cent. On
2026-11-30 and on 2026-12-05 that was so for the previous month and for
the month to date. On 2026-12-01 it was so for the previous month: the
month had just begun, and both answers held nothing for it.

Held by the tests against the pinned SDK, with no request sent: a client
made with `ONE_ATTEMPT_CONFIG` sends a request that is answered with a
server error once, and a client made with the configuration every other
function uses sends it four times (`tests/test_review_wave5_cost.py`).

Not documented, and to be measured before relying on it:

- How many groups one page of `GetCostAndUsage` holds, so how many agents
  an account can have before a reading is cut at five pages.
- Whether a request to AWS Cost Explorer that is throttled, or that fails
  with a server error, is billed. The collector sends each request once, so
  the question does not change what a run can cost.
- That the number of `GetCostAndUsage` events AWS CloudTrail holds for one
  run under the session `portal-cost` is the run's stored `requests`.
- What `GetCostAndUsage` answers in an account for which AWS Cost Explorer
  was never enabled. The portal reports any `AccessDeniedException` as
  `cost_explorer_denied` and names the three causes.
- That a member account's grouped reading answers the same with a
  `LINKED_ACCOUNT` filter on itself as without it. The two requests that
  were compared (above) asked for the totals of one account, with no
  grouping.
- That `DescribeBudget` is authorized against the named budget's ARN under
  a statement scoped by name, and whether it returns the tag filter of a
  budget created with `CostFilters` in `CostFilters`, in `FilterExpression`
  (asked for with `ShowFilterExpression`), or in both. Both are read.
- Whether a `ListCostAllocationTags` request is billed.
- How soon after an activation the first tagged cost comes back, and what
  the record types look like in an account with Savings Plans or
  reservations (their discount lines are not among the three that are left
  out).
- How AWS Cost Explorer groups the cost of a resource that carries a tag
  key in two spellings (`tenant-id` beside `Tenant-Id`). The portal looks
  up the row with the value under the exact key, and shows it only to a
  caller who holds every tenant of the account.

## Release approval

Specified for the front end in [RELEASE_CONTRACT.md](RELEASE_CONTRACT.md).
An opt-in of the deployment: without `PORTAL_RELEASE_APPROVAL` the read API
reads nothing of a pipeline's state and says `not_active`, and the release
approval function does not exist.

- **What it is.** A Workload pipeline stops before production at a manual
  approval. The portal shows that approval on the agent's release evidence,
  beside what it reads about the release, and a person who may decide it
  approves or rejects it with a reason. The release approval function then
  hands the pipeline the answer and records the decision. The approval in
  the AWS CodePipeline console is untouched: whoever may answer it there
  still can, and such an answer is not in the portal's audit trail.
- **What is decided is named by configuration.** The pipeline is the one the
  agent's cell names (`pipelineName` in `PORTAL_CELLS`). The stage is `Prod`
  and the action `ProdGatewayApproval` or `ProdApproval`, the names the
  Workload pipeline gives its production approval
  (`portal_api/release.py`). The request names a cell and the execution
  that was reviewed, and nothing else: no pipeline, no stage, no action.
- **Who may decide** (`portal_api/release.py`, pure rules):

  | Rule | What it asks |
  | --- | --- |
  | REL-01 | The role is `approver`, `security` or `platform`, and the caller holds the tenant of every cell that names the pipeline |
  | REL-02 | A production approval waits, and it is for the execution the caller reviewed |
  | REL-05 | Approve only, and asked third: the pipeline does not take its production approval only with a release receipt, and its declaration tells. It is about the pipeline and the same for everybody, the `platform` role and the proposer of a change included |
  | REL-03 | Approve only: the caller did not propose a change that was approved for the Workstream in the last 30 days. The `platform` role does not bypass it |
  | REL-04 | Approve only: the `EvaluationGate` action of that execution succeeded. A pipeline with no such action is approved only with `evidence_attested` |

  They are applied in the order of the table. Anyone who passes the first
  two may reject.
- **The read** (`GET /agents/{id}/evals/runs`). `release_approval.state` is
  `not_active`, `no_pipeline`, `not_readable` (with the error code), `none`,
  `not_decidable` (an approval is in progress and the pipeline gives no
  token for it, or more than one waits), `paused_elsewhere` (no production
  approval waits, and the pipeline is paused at a manual approval the portal
  does not decide) or `waiting`. With `waiting`,
  `pending_approval` names the execution, the stage, the action, since when
  it waits, and the cell a decision is addressed to, and `release_evidence`
  holds what stands beside the decision: the revision, the evaluation gate
  of that execution, the agent's registration, risk and containment, and
  the proposals that were approved for the Workstream, with a list of what
  it does not hold. The evidence depends on nothing of the caller, and its
  `evidence_sha256` is the SHA-256 of the document as canonical JSON.
  `can_approve`, `can_reject` and the two refusal sentences say what the
  function would decide for the caller, by the same rules.
- **Since when it waits, and what preceded it.** Two of the reads of the
  pipeline say it: the state of its stages, which says which approval waits, and, while one
  does, the action executions of that execution
  (`portal_api/aws/pipeline_state.py`). The state holds no time for an
  approval that still waits (measured on a deployed pipeline), so
  `waiting_since` is the start of the approval's own action execution. From
  the same list comes `pending_approval.deployed_before`: one sentence for
  each deployment action of the execution that succeeded before the
  approval in the account of the Workstream's production cell. A rejection
  fails the execution at the approval and takes none of that back. The
  Workload pipeline of a Workstream with a Tool Gateway
  (`ProdGatewayApproval`) deploys the Workstream's production roles in a
  stage before the approval; the one without (`ProdApproval`) deploys
  nothing to production before it. The read concludes neither from the name
  of the action: it says what the pipeline service recorded, an empty list
  when no such deployment preceded the approval, and `null` when it cannot
  tell. When the action executions cannot be read, the approval is still
  shown, both are `null`, `warnings` says why, and the next request asks
  again.
- **A pause at a step the portal does not decide.** A Workload pipeline
  holds more manual approvals than its production approval: the hand-off
  after the roles stage (`GatewayPermissionReady`) and, in the pipeline of a
  generated agent, a hold at the end of the stage `Assets` and a review of
  each production change set before it is executed. The portal decides none
  of them, and its roles can answer none of them. When no production
  approval waits and such an action is in progress, the read says
  `paused_elsewhere`, lists the stage and the action of each in
  `paused_at`, in the pipeline's order, and offers nothing. The names are
  taken from the pipeline's state: `portal_api/release.py` holds no list of
  them, and takes any action in progress that holds an approval token, other
  than the production approval, for such a step. Only whether the state
  holds the token is looked at. `since` is the time the state gives, which
  for an approval that still waits is usually none. A production approval
  that waits comes first: the answer is then `waiting`, as without the
  pause. Everyone who reads the agent is told, and a caller who does not
  read it is answered 404 before anything of the pipeline is read. A
  decision sent while the pipeline is paused and no production approval
  waits is refused by REL-02 with 409, and the sentence says where the
  pipeline is paused. The read role needs nothing new for this: it is the
  one answer of `GetPipelineState` it already reads with the opt-in.
- **A pipeline that takes its approval only with a release receipt.** With
  the managed runtime canary (`agenticai/runtimeCanary`) the canary deploy
  of a Workload pipeline takes the production approval only from the IAM
  user the pipeline names, with the pointer to the release receipt as the
  approval's summary, and it takes exactly one attempt of the approval in
  an execution (`pipelines/runtime_canary_publication.py`). The function
  answers with its own role and its own summary, so an approval through
  the portal would fail that execution, and a retry of the stage would not
  release it. The portal therefore takes no approval of such a pipeline
  (REL-05) and takes a rejection. What it reads to tell is the declaration
  of the pipeline (`GetPipeline`), while a production approval waits and
  at no other time, and one thing in it: whether the stage `Prod` holds an
  action `CanaryDeploy` whose setting `EnvironmentVariables` names
  `CANARY_PIPELINE_EXECUTION_ID`, which the pipeline's source sets only
  with the managed canary (`portal_api/release.py`, `declares_receipt`).
  Nothing else of the declaration is kept, sent or logged, but for the
  number of its version in the function (below). The state stays
  `waiting` and the evidence is what it is for any pipeline. For a caller
  who may decide, `can_approve` is false with the sentence of REL-05 and
  `can_reject` is unchanged. The function answers an approval 403. When
  the declaration was read and does not tell, the read says that it is not
  known and the function answers an approval 409, both with REL-05. The
  function also answers 409, with the same sentence, when the declaration
  is not of the version of the pipeline whose state it read
  (`pipelineVersion` of the state, `version` of the declaration, or one of
  them missing): the pipeline was changed between its two reads. Only the
  function compares, and it writes the two versions to its log. When
  the declaration could not be read, the read says the same, adds a
  warning with the error code and does not keep the answer, and the
  function, whose own read failed, answers 502 and decides nothing. A
  rejection reads no declaration and is taken in every case. In such a
  pipeline it is final for the execution: exactly one attempt of the
  approval is taken, so a release starts again as a new execution.
- **The decision** (`POST /agents/{agent_id}/release/approve` and
  `/reject`, release approval function). `agent_id` is the agent id of the
  cell (`pending_approval.cell.agent_id`), not a registration's record id:
  the function reads no registry and no cell account, and decides on what
  its own configuration names. It reads the state of the pipeline and, for
  an approval, its declaration, applies the rules, writes an `intent` event, sends the answer once, and writes a
  `result` event. A role that may not decide is refused with 403 before
  anything is looked up. A cell of a tenant the caller does not hold
  answers 404, as a cell that is not configured does.
- **What the pipeline records.** The function's role, and the summary
  `Agent Factory Portal request <request id>; role <portal role>; <reason>`.
  It names no person. The person, the full reason and the hash of the
  evidence are in the audit trail under the same request id
  (`RELEASE#<tenant>/<agent id>`).
- **An outcome that is not known.** The answer is sent once. When the
  pipeline service does not reply, or replies with a server error, the
  decision is recorded as `failed` with `status_after: "unknown"` and the
  answer is 502 with a sentence that says to look at the pipeline: when the
  answer was taken, the approval is answered and its summary names that
  request id.
- **The token of an approval** is in no answer, no log line and no audit
  event. The read API drops it where it reads the state
  (`portal_api/aws/pipeline_state.py`), and keeps nothing that holds one.
  The token of a manual approval the portal does not decide is not taken
  from the state at all, by the read or by the function.
  The SDK would write the whole answer of the pipeline service to the log
  at `DEBUG`, so its loggers are never set below `INFO`
  (`PORTAL_LOG_LEVEL`).
- **How fresh the read is.** The state of a pipeline is kept for
  `PORTAL_CACHE_TTL_SECONDS`, like the executions, and with it what its
  declaration said while an approval waited. The release decisions are
  read when they are asked for, and a decision that is newer than what was
  kept of the pipeline makes it be read again, once. So a decision taken in
  the portal shows on the next read, and an answer given in the console
  shows after the cache's lifetime. The approved proposals of a Workstream
  are kept that long too: a proposal that was approved a moment ago can be
  missing from the evidence for that time, while the release approval
  function, which reads them when it is asked, already refuses its proposer.
- **Tenants.** The release evidence follows the read scope like every read
  of an agent. A decision needs the tenant of the pipeline, which is the
  tenant of the cells that name it in the configuration and never one a
  registration claims.

What this rests on, read in the AWS CodePipeline API reference and the
Service Authorization Reference, and what is still to be measured on a
deployed portal, is listed at the end of
[RELEASE_CONTRACT.md](RELEASE_CONTRACT.md). The actions each role needs are
in [IAM_ACTIONS.md](IAM_ACTIONS.md), sections 1c and 15.

The pause at a step the portal does not decide (`paused_elsewhere`) is
held by tests on a stand-in of the pipeline service. The live module
(`tests/integration/test_agent_factory_portal_release.py` of the blueprint)
holds one check for it, the first of its run, which runs only when
`PORTAL_RELEASE_HOLD_STAGE` and `PORTAL_RELEASE_HOLD_ACTION` name a second
manual approval of the fixture pipeline, in a stage before `Prod`
(`PORTAL_RELEASE_OTHER_APPROVAL=<stage>/<action>` says the same). That
check ran on 2026-12-05, on the builds of commits `061831e` and `b54004e`,
against a fixture that holds one such step, and what it measured is at the
end of [RELEASE_CONTRACT.md](RELEASE_CONTRACT.md). Not validated live: any
of the five manual approvals of the blueprint's Workload pipeline that the
portal does not decide, a pause while a production approval waits, and two
pauses at once.

The refusal of an approval of a pipeline that takes it only with a release
receipt (REL-05) is held by tests on a stand-in that declares a pipeline as
the pinned SDK's model describes a declaration. The live module holds a
check for it, which runs only when `PORTAL_RELEASE_RECEIPT=1` says that the
fixture pipeline holds a marker action: an action `CanaryDeploy` behind its
approval, with that environment variable, of a build project that does not
exist. That check ran on 2026-12-05 as well, on the same two builds, and
what it measured is in the same place. It says what the portal does with a
pipeline that declares the mark. No canary runs in it, and that a real
canary refuses an approval given through the portal rests on the
blueprint's source, which a conformance test holds
(`tests/conformance/phase-34-portal-governed-decisions.test.ts`). Not
validated live: a Workload pipeline with the managed runtime canary, and a
declaration that does not tell or that cannot be read. On a
fixture that holds the marker the module has no production approval taken
by any path, with that variable and without it, and ends with a rejection
through the portal. An approval that it sends to be refused goes without
the statement that the evidence was reviewed, and only after the read has
said, for the execution that waits, that the statement is required.

## Change proposals

Specified for the front end in [PROPOSALS_CONTRACT.md](PROPOSALS_CONTRACT.md).
An opt-in of the deployment: without `PORTAL_CHANGE_PROPOSALS` the read API
reads nothing of a proposal and answers 404 with "Change proposals are not
switched on in this deployment.", and the two proposal functions do not
exist.

- **What it is.** Two things about a Workstream can be proposed: the mode of
  the policy engine of its Tool Gateways (`LOG_ONLY` to `ENFORCE`, or back),
  and the tools it subscribes to. One person proposes, and can take the
  proposal back while it waits. A second person approves or rejects it.
- **An approval yields a change descriptor and nothing else.** A JSON
  document that says what to change and who agreed, by role. The portal
  holds no credential of any repository, opens no pull request and changes
  nothing that is deployed. The page offers the descriptor as a download,
  and a link to the repository host's own new-file page where the deployment
  names a repository.
- **A descriptor takes effect only when it is merged in the repository and
  the Workload pipeline of the Workstream has run with the new value.**
  Today that pipeline takes both values from CDK context its stack was
  deployed with (`agenticai/gatewayPolicyEngineMode`,
  `agenticai/gaRegistryExpectedToolIds`), and no file of the repository sets
  either. So the person who operates the pipeline deploys the Workload
  pipeline stack again with the new value. Every descriptor says so, and
  names the two source files that carry the value into the Synth step
  (`portal_api/proposals.py`, `EFFECT` and `PIPELINE_SOURCE`; a test holds
  the sentences to those files).
- **Who may do what** (`portal_api/proposals.py`, pure rules;
  `portal_api/authorities.py` for the roles):

  | Rule | What it asks |
  | --- | --- |
  | PRO-01 | The role may propose, or decide, a change of this kind. Policy mode: `security` or `platform` propose and decide. Tool subscriptions: `developer` or `platform` propose; `approver`, `security` or `platform` decide |
  | PRO-02 | The caller holds the tenant of the Workstream, as the cells' configuration gives it. Otherwise the answer is 404, as for a Workstream or a proposal that does not exist |
  | PRO-03 | The person who made a proposal does not decide it. The `platform` role does not bypass it |
  | PRO-04 | A tool to add is an `APPROVED` record of the Platform Registry; a tool to remove is served by a Tool Gateway of the Workstream now |
  | PRO-05 | A promotion to `ENFORCE`: the promotion check of every Tool Gateway of the Workstream was read. `clean` passes, `would_deny` only with the proposer's acknowledgement, `no_traffic` and `not_readable` never. An acknowledgement is of denials that were counted: sent with a check that counted none, it is not recorded and stands for nothing later |
  | PRO-06 | A Workstream holds at most 10 proposals that wait, and one change of the policy mode among them. They are counted over the Workstream's newest 1,000 proposals, not over the hundred a list shows; a Workstream that holds more takes no further proposal |
  | PRO-07 | Only the person who made a proposal takes it back |
  | PRO-08 | A change of mode starts from the mode every Tool Gateway of the Workstream is in now |

  PRO-04, PRO-05 and PRO-08 are asked when a proposal is made and again when
  it is approved. A rejection and a withdrawal need none of them.
- **Two functions, two roles.** The proposer function records a proposal
  and its withdrawal under `PROPOSAL-REQUESTS#<tenant>/<agent id>` of the
  audit table. The change approver function records a decision under
  `PROPOSALS#<tenant>/<agent id>`. Each role can write its own partition and
  not the other's, so the function that records a proposal cannot record
  its approval. With one role for both, the two-person rule would hold in
  code alone.
- **A proposal is settled once.** It is four items that are each written
  once: the proposal, the claim of a withdrawal, the claim of a decision,
  and the confirmation that the decision stands. No write spans the two
  partitions, so each function claims first and then looks for the other's
  claim with a strongly consistent read. A proposal is never both withdrawn
  and decided; when both were claimed at the same moment and neither was
  told that it stands, the proposal reads `withdrawn`
  (`portal_api/proposals.py`, `State`).
- **What is checked against what is deployed.** The tool records of the
  Platform Registry, with the function's own role. The Tool Gateways of the
  Workstream and their promotion check, through the reader role of the
  Workstream's cells, and only where the cell's account lets the two
  functions in (`proposalChecks` in `PORTAL_CELLS`). A cell that did not is
  asked nothing, and the request is refused with a sentence that names the
  switch. A gateway is a Workstream's when it runs in the account and Region
  of one of its cells and its own `tenant-id` and `agent-id` tags name it.
  One whose tags hold the `tenant-id` key in more than one spelling names
  no tenant, so it is no Workstream's.
  A read that fails decides nothing and records nothing (502).
- **The reads** (`GET /proposals`, `GET /proposals/{proposal_id}` and
  `GET /proposals/{proposal_id}/descriptor`). They read the audit table when
  they are asked and keep nothing, so a proposal shows as soon as it is
  made. A proposal's id names its Workstream
  (`<tenant>.<agent id>.<serial>`), so one proposal costs four reads by key
  however long the history is, and one of a tenant the caller does not read
  is answered 404 before anything is read. The third serves the descriptor
  of an approved proposal as a download: the proposal's own document as
  indented JSON, the same file for every reader.
- **The size of the list.** A row of `GET /proposals` holds neither the
  proposal's two checks nor its descriptor (they are `null`, as the history
  is; the proposal's own read and the download carry them). Of each
  Workstream the newest 100 proposals are listed and every older one that
  still waits, and one answer holds at most 500 rows: beyond that the
  proposals that wait are kept and the oldest settled ones are left out. An
  answer that left proposals out says so in the header
  `X-Portal-List-Truncated: true`, and the filters `tenant_id`, `agent_id`
  and `status` get a caller under the bound. With the largest rows the API
  takes, 500 rows are under 5 MB, and a function may answer 6 MB.
- **What release approval reads.** The approval of a proposal is an event
  `proposal_approve` under `PROPOSALS#<tenant>/<agent id>` that names who
  proposed. `REL-03` reads it there: the proposer of a change that was
  approved in the last 30 days does not approve the release.
- **What a refusal leaves.** A refusal of a person who has a part in the
  Workstream's proposals (the role for the kind, and the tenant) is written
  to its history once for each person, rule and state, in a range of its
  own. Any other refusal is logged with a request id and written nowhere.

What this rests on, read in the Amazon DynamoDB Developer Guide and the
Service Authorization Reference, and what is still to be measured on a
deployed portal, is listed at the end of
[PROPOSALS_CONTRACT.md](PROPOSALS_CONTRACT.md). The actions each role needs
are in [IAM_ACTIONS.md](IAM_ACTIONS.md), sections 2c, 16 and 17.

## Containment

Specified for the front end in [CONTAINMENT_CONTRACT.md](CONTAINMENT_CONTRACT.md).

- **What it changes.** One statement, Sid `AgenticAIPortalContainment`, in the
  Runtime's resource policy: `Effect: Deny`, `Principal: "*"`, and `Resource`
  set to exactly the Runtime's ARN (the service accepts only a single resource
  equal to the policy's own). An invocation through any endpoint is authorized
  against the Runtime as well, and an explicit deny wins, so the one statement
  covers every endpoint.
- **What counts as contained.** The statement is recognised by all of it,
  not by its Sid (`is_containment` in `portal_api/containment_policy.py`):
  the portal's Sid, `Effect: Deny`, `Principal: "*"`, `Resource` the
  Runtime's ARN, `Action` a list that holds the two core invoke actions and
  nothing but invoke actions, and no other element (no `Condition`,
  `NotAction`, `NotPrincipal`, `NotResource`). Whoever can write a Runtime's
  policy can put a statement under the portal's Sid that denies nothing, and
  a check of the Sid alone would then report the Runtime as contained and a
  contain as already done. A statement under the Sid in any other shape is
  not containment by the portal, whether it denies nothing or denies
  invocation in a form of its own; the portal does not try to tell which,
  and its sentence says only that it is not the statement the portal
  writes. The read
  side says `not_contained` with that sentence, a contain replaces it and says
  so (`replaced_foreign_statement`), a release leaves it and says that it is
  there, and a sweep stops nothing. `Principal` must be the plain `"*"`: it
  is the one form that covers a Runtime whose callers sign in with OAuth
  tokens. `state` in that module is the one function that reads a policy
  this way; contain, release, the read API, the sweeper and the evidence
  document all go through it.
- **Which actions it denies.** The six invoke actions the service documents
  for a Runtime policy: `InvokeAgentRuntime`, `InvokeAgentRuntimeCommand` and
  the per-user, shell and WebSocket variants. The service accepts that list
  (measured live). Should it ever reject it, the function writes the statement
  with the two core actions (`InvokeAgentRuntime`,
  `InvokeAgentRuntimeCommand`) instead, and the response and audit event say
  so (`denied_actions`).
- **Enforcement takes time, and the two directions differ.** The service
  applies a policy change host by host. Measured on a live Runtime under
  steady calls: after contain an occasional invocation still succeeded for up
  to 52 seconds; after release, calls were still refused for about four and
  a half minutes. Responses report the new state once the statement is
  verified and carry `enforcement_delay_seconds` (90 for contain, 300 for
  release; `portal_api/containment_timing.py`). The function never invokes
  the Runtime to test the block; its role cannot.
  Every other statement is kept as it was (`portal_api/containment_policy.py`,
  pure functions). Release removes exactly that statement and deletes the
  policy only if nothing else remains.
- **Sessions.** No API lists a Runtime's sessions, so the session ids of the
  last eight hours (the maximum session lifetime) come from the names of its
  session log streams, `runtime-logs-<session id>` in
  `/aws/bedrock-agentcore/runtimes/<runtime id>-<endpoint>` for each of the
  Runtime's endpoints. Any agent that writes output has them, and no log event
  is read. A cell can opt in to a second source (`containmentSpans` on the
  cell): the Runtime's spans (`attributes.session.id`), which finds a session
  of an instrumented agent that wrote no output. It is off by default because
  it needs a Logs Insights query permission on the cell's containment role,
  and a role that can run a query can read span content. Each session is
  stopped, most recent first, at most 1000 per action and within a time
  budget. A list that a limit cut never reads as complete: the result is
  partial and says that more sessions may be running. A session that is
  unknown or already ended counts as needing no stop. With both sources, if
  one cannot be read the other is used and the response names the one that
  failed; if no source can be read, containment still holds and the response
  and audit event say that the stop was not performed and why.
- **Background sweeps.** A request has seconds, so a contain also leaves up
  to three messages on a queue (`PORTAL_SWEEP_QUEUE_URL`), and the sweeper
  function runs one sweep per message: at once (only when the request left
  something undone), after 120 seconds (past the 90 seconds a host can take
  to apply the deny) and after 900 seconds (the longest delay a queue message
  can have). The delays and the stop rate are in
  `portal_api/containment_timing.py`. A sweep
  (`portal_api/actions/sweeper.py`) first reads the Runtime's policy and
  stops nothing unless the portal's statement is there, so a release cancels
  nothing and a late sweep is harmless. It then lists every session of the
  lookback window (no limit on their number, only on the 15 minutes the
  function has), stops them at no more than 20 per second, and writes one
  `sweep` event with the counts and the time it took. While it stops
  sessions it reads the policy again every 30 seconds, so a release also
  ends a sweep that is running. The message
  (`portal_api/sweeps.py`, pure) holds a Runtime ARN, the agent id, the
  sweep number and the contain's request id, and the sweeper treats it as
  untrusted input: it checks the shape, finds the cell and its containment
  role in its own configuration, accepts the Runtime's ARN only as the portal
  builds it for that cell, and never takes a role, an account or a Region
  from the message. It runs under a role of its own and assumes a role of
  its own in the cell, the cell's `sweepRoleArn`, never the cell's
  containment role. That role allows only what a sweep does (read the
  policy, list endpoints and log streams, stop a session, and the two query
  actions in a cell with the spans option) and trusts the sweeper's role
  alone. So IAM, not the sweeper's code, keeps it from writing or deleting a
  resource policy. The session policy it also passes (`session_policy` in
  `portal_api/actions/sweeper.py`) repeats that list as a second layer.
  A cell that has not deployed the sweep role yet can still be contained and
  released; each background sweep there stops nothing and leaves one
  `failed` event that says to redeploy the cell's containment stage. Each
  function assumes its role in a cell
  under a session name of its own (`portal-reader`, `portal-containment`,
  `portal-sweeper`), so the cell's CloudTrail tells their calls apart. A
  message it cannot validate is logged and dropped, and leaves no event.
  A valid message proves nothing either, since whoever can invoke the
  function writes any request id and sweep number into one. So before a
  sweep is run the sweeper reads the Runtime's history back to the contain
  the message names: that contain must be on record and have scheduled
  sweeps, this sweep must be due (it is run no earlier than 30 seconds
  before) and must not have left its event, and no later containment may
  have taken that contain's place. It then claims the sweep with one
  conditional write (`claim_sweep` in `portal_api/actions/audit_writer.py`),
  so that a second delivery or a second invocation at the same moment cannot
  run it as well. That is one event for each sweep that the contain
  scheduled, whoever sends or replays messages or invokes the function: a
  history is never shortened. A sweep's event and its claim are written
  into a partition of the sweeper's own, `SWEEP#<Runtime ARN>`, the only one
  its role may write under (the event with a sort key that begins with
  `OTHER#`); a release never reads it (see "Two ranges" below). Which sweeps a contain scheduled is in its result event
  (`sweeps_scheduled_numbers`), and no other number is admitted; a first
  sweep that is here before that result waits for it, for up to 40 seconds.
  The sweep's event carries the agent id of its contain, not of the message.
  One invocation runs exactly one message: an invocation with any other
  number of records is logged and nothing in it is run. The worst a forged
  or replayed message can do is start, at the time it is due, a sweep that a
  contain scheduled. The containment view
  reports `sweeps` (scheduled, done) and `quiet_at`, the end of the first
  complete sweep that started after the 90 seconds. Without the queue
  variable the feature is off and a contain is exactly what it was.
- **What a sweep costs.** No API says which sessions of a Runtime are live,
  so every sweep calls stop once for every session of the lookback window,
  ended or not. Measured on a live Runtime with about 430 sessions in eight
  hours, of which none or one was running: 430 stop calls and 21.5 to 22
  seconds per sweep, which is the cap of 20 per second plus about half a
  second of listing; the service did not push back. On a busy Runtime that
  is the cost of each of the three sweeps. The cap is for one sweep. Up to
  five sweeps run side by side, so the stops in one cell account can add up
  to 100 per second when five sweeps of its Runtimes run at once; that rate
  was not measured.
- **A contain repeated too soon.** A contain of an agent that is already
  contained does its work again (stops sessions, schedules sweeps) only
  when the sweeps of the last one are over: no sooner than 15 minutes after
  the last contain that scheduled sweeps, and not while one of those sweeps
  has yet to leave its event (a sweep that has left none 30 minutes after
  its contain is given up). Until then the contain reads the policy, and if
  the portal's statement is there it answers `unchanged` at once with
  `retry_after_seconds`: no session is listed or stopped and nothing is
  scheduled. The history gets one result for it, once for each person who
  asks again in that time, with no session counts, which is how the rule
  tells it from a contain that did its work. Each contain that does its work holds
  a slot of the containment function for up to about 20 seconds and puts up
  to three sweeps on the queue, so repeating one without a pause took the
  function and the sweeper from every other tenant. What the request left
  undone, its sweeps do. That holds only while the sweeps work: when the
  newest sweep of the containment failed, and it is a sweep of the last
  contain that did its work or newer than it, the pause is 60 seconds from
  that contain and no sweep that is still due holds a repeat back
  (`newest_sweep_failed`). In a cell that has not deployed the sweep role
  every sweep fails, and containing again is the only way to stop what a
  contain left running. A contain that scheduled no sweep (no queue, or the
  queue could not be reached) is never too soon to repeat: containing again
  is then the only way to go on. The figures are in
  `portal_api/containment_timing.py`, the rule in `repeat_too_soon` in
  `portal_api/sweeps.py` (pure). A wait of two minutes or more is said in
  whole minutes, with a half minute rounded up (`delay_words`: 150 seconds
  is "about 3 minutes"), which is how the page rounds the same figure.
- **Whether containing again is worth it.** The containment view says it,
  for every role, in three fields that are always present:
  `repeat_reason` (one of seven words, or null), `repeat_detail` (the
  sentence for it) and `repeat_after_seconds` (the wait the containment
  function would answer with, from the same rule at the time of the read).
  They come from one pure function, `repeat_signal` in
  `portal_api/sweeps.py`, on the events the view already reads: no new AWS
  call and no new permission. It covers what a page cannot work out for
  itself: a role that is not sent the events, a sweep that failed or never
  reported after the agent was quiet, and a contain whose sweeps could not
  be scheduled. For the last, the result event of a contain that did its
  work records `sweeps_wanted`, how many sweeps it meant to schedule (0
  without a queue), and the contain's answer carries the same. The evidence
  document carries `repeat_reason` and `repeat_detail`, not the seconds.
  The words and the rule are in CONTAINMENT_CONTRACT.md, "Is containing
  again worth it?".
- **Who.** `portal_api/actions/containment_rules.py` (pure): contain needs
  `security`, `platform` or `sre`; release needs `security` or `platform` and a
  different person from the one who contained it; the caller must hold the
  agent's tenant.
- **A tenant that changed.** A release also needs the Runtime's tenant to be
  the one it was contained under, which its contain event records
  (`CON-06-N`). In a shared account the tenant comes from a tag, and whoever
  can set that tag could otherwise move a contained Runtime into their own
  tenant and release it there. A Runtime whose tenant changed, or was not
  known when it was contained, is released by `platform` only. The tag
  itself is protected outside the portal: in a shared account, deny
  `TagResource` and `UntagResource` on the `tenant-id` key to everyone but
  the cell's pipeline.
- **A write that may have been applied.** If writing the statement fails
  with a refusal (a 4xx that is not throttling), nothing was changed. If it
  fails with a server error, with throttling after the SDK's retries, or
  with no answer at all, the service may have applied it. The result is
  then recorded with `status_after` `unknown`, which names the caller as the
  holder: if the statement is in place, they are not the one to remove it.
- **Which tenant.** `tenant_for` in `portal_api/authorities.py` (the read
  scope uses the same rule to decide who reads the agent): the tenant is decided by
  where the Runtime runs (the cells configured for its account and Region),
  never by a registration, approved or not. One tenant there: that tenant,
  and nothing is read. Several (a shared account): the value of the Runtime's
  own `tenant-id` tag when it names one of them, read with the cell's
  containment role after the caller's role has passed. Under this blueprint
  only the cell's pipeline changes a Runtime, so the tag is the cell's word,
  not a registration's. No tag, a tag for a tenant the account does not host,
  or a tag that cannot be read: the tenant cannot be determined and only
  `platform` may act. A registration that names another tenant's Runtime
  therefore gives nobody authority over it.
- **A tag in more than one spelling.** A Runtime whose tags hold the
  `tenant-id` key in more than one spelling, compared without regard to
  case (`tenant-id` beside `Tenant-Id`), names no tenant, whatever the
  values are (`tenant_tag` in `portal_api/authorities.py`; "Read scope"
  says why). Its tenant cannot be determined, so only `platform` contains
  and releases it, as for a Runtime with no tag, and the refusal says the
  cause before the rule: "the Runtime's tags hold the tenant-id key in
  more than one spelling, so they name no tenant; an agent whose tenant
  cannot be determined can be acted on only by the platform role
  (CON-05-N)". The same sentence is in the function's log with the request
  id. A Runtime that was contained under a tenant and gets a second
  spelling afterwards is released by `platform` only, until the other
  spelling is removed. In an account of one tenant the tags are not read,
  and nothing changes.
- **The guard of that tag is reported, and decides nothing.** For an agent
  in an account several tenants share, the containment view says so
  (`shared_account`) and says whether the tenant-tag guard was found on the
  account (`tenant_tag_guard`: `verified`, `not_found` or `unknown`). The
  read API works it out from AWS Organizations
  ([Accounts that several tenants share](#accounts-that-several-tenants-share)).
  The containment function does not read it: who may contain and who may
  release are decided as above, whatever it says.
- **Where.** Everything in the cell is done by assuming the cell's
  `containmentRoleArn` with the cell's `externalId`. A cell without one
  cannot be contained (409).
- **Resolving the agent.** A registered agent's Runtime ARN is read from its
  registry record, never taken from the request. An agent with no
  registration is addressed by its Runtime id.
- **One ARN per Runtime.** The service answers for more than one spelling of
  a Runtime's ARN: another partition string reads the same resource policy
  (measured live). The history is keyed by the ARN and the two-person rule
  reads the history, so a second spelling would be a second, empty history,
  under which the person who contained a Runtime could release it. The
  portal therefore never uses an ARN as a caller, a registration or a queue
  message wrote it. It builds the ARN itself (`portal_api/arns.py`, pure):
  the partition from the cell's role ARN, the Region and the account from
  the cell, and the Runtime id as given, which the service treats as case
  sensitive. Every call in the cell and the key of the history use that ARN.
  A `runtime_arn` in a request must be equal to it, character for character,
  or the request is refused with 422 before anything is read; a registration
  that spells it another way is not acted on (409); a sweep message that
  does is not run. The read API reads a policy and a history only under that
  ARN too. Every pattern that validates an ARN, an account id, a record id
  or a request id uses ASCII classes with `re.ASCII` and is applied with
  `fullmatch`: `\d` also matches digits of other scripts, and `$` also
  matches before a final line feed.
- **Audit.** Same table and discipline as registrations, under
  `pk = CONTAINMENT#<Runtime ARN>`: the history belongs to the Runtime the
  request resolved to, not to the id the caller used, so the two-person rule
  holds whichever id a request uses. An intent event is written before
  anything is changed and a result event says what was and was not done. A
  repeated contain is recorded as `unchanged` and does not replace the
  holder; a contain that failed after the statement may have been written
  still names a holder.
- **Two ranges, and every event written once.** The events of a Runtime's
  history lie in two ranges of its partition.
  `sk = EVENT#<UTC timestamp>#<event id>` holds the events that can change
  who holds the containment: the intent and the result of a contain that
  writes the statement, of a release that removes it, and of the first
  contain that finds the statement in place with nobody on record as holding
  it. `sk = OTHER#<UTC timestamp>#<event id>` holds every other event that
  the containment function writes, and the sweeps written before the
  sweeper had a partition of its own: a
  refusal, a contain of a Runtime that is already contained and
  held, a contain that was answered at once, a release of a Runtime that is
  not contained, and an attempt that could not read the Runtime's policy
  (one `failed` result with no intent: nothing was about to change). An
  event is written into one range and never into both, so the two cannot
  disagree. To know which, the containment function reads the Runtime's
  policy before it writes the intent. Reading changes nothing, and that read
  is the one the action then works with. A release finds who contained the
  Runtime in the first range alone (`read_holder`), so that read does not
  grow with the sweeps and the repeated contains of a long incident. Before,
  every event was in the one range, and a contain repeated every sixteen
  minutes (an intent, a result and two or three sweeps each time) put the
  contain that holds the Runtime out of a release's reach after five and a
  half days. A history written before there were two ranges holds
  everything in the first; nothing is moved, and it is read the same way.
- **Which sweep events are read from where.** The sweeper writes its events
  under `SWEEP#<Runtime ARN>`. Sweep events from before it had that
  partition lie in the Runtime's own, where the containment function's role
  can still write. So the sweeper reads none from there (nothing written
  there can keep a scheduled sweep from running), and a view and the check
  before a contain read one only when it is dated before the oldest sweep
  event the same read took from the sweeper's partition (`_history` in
  `portal_api/aws/audit.py`). An item in the sweeper's partition that is
  not a complete event is skipped and counted in the log
  (`_sweep_event`), so one malformed item breaks no view, no check and no
  sweep. What the rule costs and leaves open is in
  `CONTAINMENT_CONTRACT.md` ("Sweep events from before the sweeper's own
  partition").
- **Who writes into a Runtime's history.** Only a caller who has a part in
  the Runtime: the role for the action and the Runtime's tenant, for a
  Runtime of a cell that has a containment role. So the history holds every
  contain and release that was allowed, every failure, and the two-person
  refusal (`CON-03-N`), which is written once for each person, rule and
  containment and logged after that. A mark in the Runtime's partition
  (`ONCE#<hash>`, written with the condition that it does not exist) makes
  that "once" hold without a read, however long the containment lasts.
  Every other refusal goes to the function's log
  with the `request_id` the answer carries, and nothing is read of the
  history for it: a refusal for the role, for the tenant (`CON-04-N`,
  `CON-05-N`), and for a cell that did not enable containment. A history is
  append-only and is never shortened. If those refusals were written, a
  responder of one tenant could fill the history of another tenant's
  Runtime, or a history under an ARN of their own choosing, one event per
  request.
- **How far a read of the history goes.** A contain looks at the newest 200
  events of each range, one request each, to see whether it was contained a
  moment ago and whether somebody holds it. It does its work whatever those
  reads say, and when they fail, so an emergency action does not depend on
  the history's length. A release reads the first range back from its newest
  event to the one that settles who holds the containment (`read_holder` in
  `portal_api/aws/audit.py`), and at most 2000 events. What can still pile
  up there without settling anything is a request that was about to change
  the policy and failed at that write: an intent and a result each, and no
  caller brings one about at will. If nothing settles it within 2000, the
  release is refused with 409 and the Runtime stays contained: an unknown
  holder must not read as no holder. The view and the evidence document read
  both ranges, the second back to the event that began the containment and
  at most 2000 events, and show the newest 200 events of the two together,
  with `events_truncated` when there are older ones.
- **Who reads the incident record.** `GET /agents/{id}/containment` returns
  who contained the agent, why, and the events only to a role that can
  contain or release. Other roles get the state.
- **Not atomic.** The policy is read, changed and written without a lock.
  Another tool changing the same policy at the same moment could be overwritten.

## CloudWatch Omni hand-off

Nothing from Omni is embedded. Where a cell configures `omniDomainUrl`, the
agents of that cell, its row in `/fleet/health` and `/fleet/summary` carry
`omni_url` so the front end can link out.

`GET /omni/observed-services?cell=<tenant>/<agent>&hours=24` lists the agents
the Omni Context Graph observes in telemetry in the portal's own account.
A caller who reads by tenant is answered for the cells of the tenants held
(`cell=` of another tenant is `404` "Cell not found") and is shown the nodes
the [read scope](#read-scope) gives: the agents the caller reads, and a
Runtime that only telemetry shows when its place hosts one tenant, which the
caller holds.

- **Agents only.** The Context Graph holds every service and resource of an
  account (functions, compute, networks). The request filters on the category
  `GEN_AI_AGENT`, and anything else is dropped.
- **Matched against the inventory.** Each row carries the Runtime ARN (the
  node's resource id cut at the endpoint part), `registered`, `detected`,
  `matched_agent_id` and `inventory_state`. An agent that nobody registered and
  no source detected has `inventory_state: "observed_only"`: it is visible in
  telemetry only.
- **Where it was observed.** An Omni domain sees the Region it lives in, which
  can differ from the cells' Region. The response lists the domains it read
  (`domains`: account alias, Region, URL), and each row carries `omni_region`
  and `account_alias`.
- **Times.** A node known from configuration only reports the epoch as its
  observation time; that is returned as null.
- **Access.** The graph is read with the function's own role in the cell's
  `omniRegion`. A same-account call needs only `cloudwatch:GetContextGraph`;
  no Omni access grant is involved. Cells in other accounts are skipped with a
  warning. Without `cell`, every cell in the portal's own account is covered.

## Lifecycle after approval

What happens to a registration once it is approved: it can be retired, its
periodic review can be attested, and everything the portal knows about its
agent can be downloaded as one document. Specified for the front end in
[ACTIONS_CONTRACT.md](ACTIONS_CONTRACT.md).

- **Rules.** `portal_api/actions/lifecycle_rules.py` and
  `portal_api/reviews.py` are pure functions with no AWS call. Every refusal
  carries a rule identifier (`RET-01-N` to `RET-04-N`, `REV-01-N` to
  `REV-06-N`) and is answered with the status the rule names. It is written
  to the audit trail when the caller has a part in the record, like every
  other refusal (see "Registration and approval").
- **Retire.** `POST /registrations/{record_id}/retire` on the approver
  function sets the record's status to `DEPRECATED` with
  `UpdateRegistryRecordStatus` and waits until the record has settled. It
  needs the approver authority and the record's tenant, and has no two-person
  rule. It is allowed from every settled status; a record that is still being
  created or updated after the wait is refused (`RET-04-N`). Retiring a
  retired record answers `unchanged` and calls nothing. The registry never
  leaves `DEPRECATED`, so
  the functions refuse to approve, reject, update or submit a retired record
  themselves (`RET-03-N`, 409) instead of passing on a service error. A
  retired record can still be deleted.
- **What retire does not do.** It removes nothing that is deployed. A Runtime
  stays until its pipeline removes it, and until then the agent carries the
  risk reason `REGISTRATION_DEPRECATED`.
- **Review attestation.** `POST /registrations/{record_id}/review` on the
  approver function records that an approver reviewed an `APPROVED`
  registration and by when it must be reviewed again (after today in UTC, at
  most 366 days ahead). It never touches the record, because any update of a
  record returns it to `DRAFT`. It writes the usual `intent` and `result`
  events to the record's own partition. The `result` event is the
  attestation on record: it names the attestation's time (`attested_at`)
  and the next review date, and the history of a record's attestations is
  read from those events. Between the two events the function writes the
  attestation where the inventory reads it: `pk = REVIEWS`,
  `sk = RECORD#<record id>`, with the record id, who reviewed, when, the next
  review date and the reason.
- **One item for a record where the inventory reads.** The `REVIEWS`
  partition holds one item for a record, its latest attestation, whatever
  number of times the record was attested. The write carries the condition
  `attribute_not_exists(#at) OR #at < :at`: no attestation is stored for the
  record yet, or the stored one was attested earlier (`at` is a reserved
  word of DynamoDB, hence `#at`). It is the only item of the table that a
  later write may replace; every event, mark and claim is written with
  `attribute_not_exists(pk)` and stays as it is. The two times compared are
  the function's own clock, never a value of the request. When the condition
  refuses the write, a later attestation is already stored (two were made at
  nearly the same moment and reached the table in the other order), or this
  very write was sent twice. Either way the stored one is the latest, the
  attestation is in the record's history all the same, and the action goes
  on. So the partition grows with the number of records and not with the
  number of approvals and reviews: a record that is updated, submitted and
  approved again and again, which added one item each time before, now has
  one.
- **Who attests, and how often.** A review is a second pair of eyes, so the
  record's submitter cannot attest it (`REV-05-N`), as the submitter cannot
  approve it. A record the portal knows no submitter of (published by a
  pipeline) can be attested by any approver of its tenant. And a record's
  review is attested once in 24 hours (`REV-06-N`, 409): each attestation
  adds two events to the record's own history, which the decisions about
  the record read back to its latest submit. An approval records an
  attestation of its own kind and is not counted by this rule: it follows a
  new submit, where that read ends. A record whose review is attested every
  single day reaches the bound of that read (2,000 events) after about two
  years and nine months without a new submit; a review then answers 409 and
  says so, until the record is updated and submitted again.
  Both rules are read from the record's own history, back to its latest
  submit and 24 hours, and each refusal is written once for each person
  while the record stays as it is, and logged after that.
- **An approval counts as a review.** When an approval completes, the
  approver function also writes an attestation of kind `approval` for the
  record, with the approver as the reviewer: its result event names it, and
  it takes the place of the record's item in `REVIEWS`. Its date is the approved
  document's `reviewBy`, or a year from the approval (the approval date plus
  366 days) when the document names a later date or none. So every
  registration approved through the portal is due at some point: before, one
  that named no date never was. The write follows the
  registry's answer, which cannot be taken back, so if it fails the approval
  stands, the result event says that the review date was not recorded, and
  the response has `audit_complete: false`.
- **The effective review date.** One rule: the latest attestation wins, of
  either kind. After an approval the date is the document's own, or a year
  from the approval when the document names none; a later review moves it; a
  later re-approval moves it again, to the new document's date or to a year
  from that approval. A
  registration with no attestation (one approved outside the portal) shows
  the `reviewBy` of its document. `review_by` on an agent,
  `flags.review_overdue` and the `REVIEW_OVERDUE` rule use that date, and the
  agent carries `last_reviewed_at` and `last_reviewed_by`. An attestation for
  a record that no longer exists is ignored. A retired registration is never
  overdue: it can no longer be attested, so the flag would ask for something
  nobody can do.
- **How the read API reads attestations.** With two queries of the `REVIEWS`
  partition per inventory load, whatever the number of agents. The first
  returns the latest attestation of every record (`sk` begins with
  `RECORD#`), so its size follows the number of records. The second returns
  what a table holds from before there was one item for a record
  (`sk = EVENT#<UTC timestamp>#<record id>`, one item for each attestation,
  newest first); nothing writes those any more, and they are read so that
  such a table keeps its review dates. The latest attestation of a record
  wins, whichever of the two reads returned it. Each read is bounded to 20
  pages of 1 MB. If one stops there, `/fleet/summary` says in `warnings`:
  "Not every review attestation was read. For an agent whose latest
  attestation was left out, the review date shown is an earlier one or the
  registration's own." If the partition cannot be read, each agent keeps its
  registration's own date and `/fleet/summary` says so in `warnings` and
  `review_attestations`; the inventory never fails for it.
  `GET /registrations/{record_id}` takes the last review from the record's own
  events, so it shows an attestation as soon as it is made: the latest by
  the time it was attested, which is the one `REVIEWS` holds.

### Evidence document

`GET /agents/{id}/evidence` returns one JSON document about one agent as a
download (`agent-evidence-<agent name>-<UTC date>.json`, `Cache-Control:
no-store`). Any mapped role may read it. Its sections:

| Section | Holds | From |
| --- | --- | --- |
| `generated_at`, `generated_by`, `portal_environment` | When, the caller's label, role and read scope (`generated_by.read_scope`), `PORTAL_ENV` | The request |
| `agent` | Id, name, tenant, environment, account alias or masked account, Region, Runtime ARN, inventory state, detection sources, reader status, inbound authorizer | The inventory |
| `registration` | Record id and name, status, version, the governance document exactly as stored, and its SHA-256 (the value the audit events carry). Null for an agent with no registration | The inventory |
| `decisions` | The registration's audit events, oldest first | The audit table, read for the document |
| `reviews` | The effective review date with its source, and the attestations of both kinds, oldest first | The inventory for the date. For the list: the registration's own events, where each review and approval names its attestation, and the latest attestation the inventory holds, each once |
| `containment` | The current state, who holds it, the background sweeps (scheduled, done, and since when no session the portal can find is running), the containment events, oldest first, and how long a contain and a release take to apply everywhere. For an agent in an account several tenants share: that it is (`shared_account`), and whether the tenant-tag guard was found there (`tenant_tag_guard`) | The Runtime's resource policy through the cell reader, the audit table, and `portal_api/containment_timing.py`. The guard: AWS Organizations, with the read function's own role |
| `risk` | Level, reasons, flags and `assessed_at` | The inventory |
| `policy` | Per linked Tool Gateway: id, name, policy mode, number of policies, and SHA-256 hashes of the Cedar statements as deployed | The gateway's policy engine through the cell reader |
| `release` | The latest execution of the cell's Workload pipeline: id, status, evaluation gate result, times. Null when the cell names no pipeline | CodePipeline |
| `posture` | The state and the counts of each of the five security sources, what the reader's own calls say of the Runtime (what it is deployed from, its network mode, whether a statement of its resource policy allows every principal and, beside it, who authorizes a caller, which decides what that means; how many other Runtimes share its role), the risk reasons that rest on these reads (`reasons`), and the findings for a caller whose role is shown them | The posture snapshot of the inventory, and AWS Config's rule results for the Runtime, through the cell reader |
| `data_access` | What the registration declares about data, what the role the Runtime runs as can reach (how many stores of each kind for everyone, the stores for a caller whose role is shown them), the findings, what an empty list of them means (`comparison`), the limits, and when the role was read (`assessed_at`, which can be up to 900 seconds before the document was made) | The role's identity policies, and the tags and settings of what they name, through the cell reader |
| `limitations` | What could not be read and why | Collected while the document is made |

- **Never fails on a missing part.** Every section is always present. A part
  that cannot be read is left empty or null and named in `limitations`.
- **One moment, and no contradiction.** The agent, registration, reviews and
  risk sections come from one inventory, which describes the moment
  `risk.assessed_at` (to the microsecond, taken before anything is read for
  it, with the registry read afresh). The events are read when the document
  is made. If one of them is newer than that moment (a decision taken a
  moment ago, while the inventory in the cache is from before it), the
  inventory is loaded again once, past the cache, and the document is built
  from that: it never lists an approval and still calls the registration
  pending. The fresh inventory then serves the next requests from the cache.
  Only an event that can change what those sections show counts: the result
  of a decision that was carried out (`allowed` or `unchanged`). A refusal, a
  failure, an intent and a background sweep change nothing there, so they
  cause no load and no note. And because the load reads every cell, it
  happens for a document at most once in 15 seconds per execution
  environment, a limit the document shares with the page of one agent
  (`GET /agents/{agent_id}`, see "How fresh a read is"). When it is not done
  for that reason, or fails, the sections
  stay as they were and `limitations` says that the action is listed but not
  yet reflected.
- **The incident record follows the caller's role.** Every mapped role may
  download the document, but who contained the agent, why, and the
  containment events are included only for a role that can contain or release
  (`security`, `platform`, `sre`), the same rule as the containment view. For
  anyone else the section keeps the state, when it began and the delays, and
  `limitations` says that the incident record is limited to those roles. The
  events are read under the Runtime's key, like the view.
- **Containment is not instant.** The state is what the Runtime's resource
  policy says, and the service applies a change to it host by host. The
  section states both measured delays (`enforcement_delay_seconds` for a
  contain, `release_delay_seconds` for a release) and says them in a sentence,
  so a reader can set them against the times of the containment events.
- **Hashes, not policy text.** `cedar_sha256` is the SHA-256 of a gateway's
  policy statements as stored, in ascending policy id order, each followed
  by a newline, and every policy has its own hash and its `effect` (`allow`,
  `deny`, or `unknown` when no statement was read or the text is not permit
  and forbid statements). A statement is hashed in whichever form the
  policy's definition holds it (`cedar` or `policy`); a definition that
  holds none counts as an empty statement. The text is not included.
- **A gateway of another tenant.** For a caller who reads by tenant, a linked
  Tool Gateway of a tenant the caller does not hold contributes its name and
  policy mode, with `policy_count` null and no hashes, and `limitations`
  carries the reference sentence ([Read scope](#read-scope)).
- **Posture and data access are as the caller is shown them.** The two
  sections hold what `/agents/{id}/posture` and `/agents/{id}/data-access`
  answer for the caller's role, and `details_shown` in each says which
  that is ([Security posture, data access and shared accounts](#security-posture-data-access-and-shared-accounts)).
  The states, the counts, the risk reasons, the data-access findings and
  the limits are there for every caller; the findings of the security
  services and the names of the stores only for the roles that are shown
  them. Of a finding the document holds its id, type, title, severity and
  status as the service wrote them, never its body. The role the Runtime
  runs as and its container image are in neither section, whoever asks:
  they are on the agent's posture view. The data-access findings are worked
  out for the document and are not part of the risk section.
- **A posture or a data-access section that holds nothing says why**, in
  its own `detail` and in `limitations`: "The security posture of this
  agent was not read: <reason>", "What this agent's role can reach was not
  read: <reason>", and for one source that could not be read "Security
  posture: <service> says nothing about this agent (<error code>)."
- **What it never holds.** No value of a Runtime environment variable (only
  facts derived from the names, such as the inbound authorizer), no external
  id, no token, no role ARN, no address of a container image, and no account
  id outside an ARN.
- **Pure assembly.** `portal_api/evidence.py` builds the document from an
  inventory entry and the events fetched for it, with no AWS call and no
  clock, so it is tested without AWS.

## Registration and approval

The two action functions and their endpoints are specified in
[ACTIONS_CONTRACT.md](ACTIONS_CONTRACT.md). In short:

- **Who decides.** `portal_api/registration_core.py` is a rule-for-rule port
  of the TypeScript authorization core in
  `packages/agent-registry/src/agent-registration-api.ts`. Both run the shared
  vectors in `packages/agent-registry/vectors/registration-decisions.json`.
  `portal_api/actions/authority.py` only translates the portal's facts into
  the core's terms: `platform` is registrar and approver for every tenant,
  `developer` is registrar for its own tenants, `approver` and `security` are
  approvers for their tenants.
- **Record shape.** The same document, record name and calls as
  `pipelines/publish_agent_record.py`. `schemas/agent-governance-1.0.json` is a
  copy of the canonical schema in `packages/agent-registry/schemas`.
- **A reference is spelled as its cell spells it.** A Runtime, Tool Gateway
  or policy engine ARN that points into the account and Region of a
  configured cell must begin with that cell's partition
  (`misspelled_reference` in `portal_api/actions/reference_rules.py`; 422 on
  create and update). The service answers for other partition strings, and
  the portal acts on a Runtime only under the ARN it builds from the cell,
  so a registration spelled another way would look registered and could not
  be contained by its id. A reference into an account and Region with no
  cell is not checked.
- **Audit trail.** Every decision about a record is appended to the Amazon
  DynamoDB table in `PORTAL_AUDIT_TABLE` (`pk = RECORD#<record_id>`,
  `sk = EVENT#<UTC timestamp>#<uuid>`). For an allowed action an `intent` event
  is written first; if that write fails the action is not performed. A
  `result` event follows the registry call. Events are written with
  `attribute_not_exists(pk)` and never updated or deleted. The `result` event
  of an approval also stores the approved document (attribute `document`), so
  a later change can be shown against it.
- **Who writes into a record's history.** Only a caller who has a part in
  the record: the authority the action needs, and the record's tenant
  (`has_part` in `portal_api/actions/authority.py`). `ActionEngine.deny` is
  the one place a refusal is written, and it checks that itself, whatever the
  flow that called it. Every other refusal goes to the function's log with a
  `request_id`, which the 403 also carries:
  - a caller without the needed authority, refused before the record is read;
  - a caller who holds the authority but not the record's tenant
    (`cross-tenant ... is denied`, `RET-02-N`, `REV-02-N`). This one is
    answered 404 "Registration not found", the answer of an id that does
    not exist, with no `request_id` (`ActionEngine.hidden`): the read API
    hides such a record the same way, so neither says which record ids
    exist in another tenant. The log line is as before, and says that the
    answer was 404;
  - a create refused for authority, for the tenant or by `REG-13-N`, before
    any record exists.
- **What is filed under a record's name.** A create is decided before the
  record has an id, so its events are filed under the record's name and
  merged into the record's history and its evidence document. Two tenants
  can arrive at one name (`agent-<tenantId>-<agentId>-<environment>`, with
  hyphens allowed in both ids), so an event under the name is merged only
  when it carries a tenant the record's own events carry
  (`_record_events` in `portal_api/service.py`).

  A refusal of a caller who does have a part is written once for each
  person, rule and state of the record (its status and the document it
  holds), and so is the `unchanged` answer of a retirement that is asked for
  again. Repeated, it is answered as before and logged. A person with a part
  in a record could otherwise lengthen its history with every request, and
  approve, reject and review, which read it back to the record's last
  submit, would fail closed: two thousand refused approvals take little more
  than a minute. "Once" is one conditional write and no read (`mark_once` in
  `portal_api/actions/audit_writer.py`): an item with the sort key
  `ONCE#<hash>` in the record's partition, written before the event with the
  condition that it does not exist. So it holds however fast a request is
  repeated, and the registrar function, whose role may only write, can do it.
  The state is read from the registry, never from the request, so a new
  proposal in every request is not a new state.

  A history is keyed by a record the function has read, never by an id or a
  name a caller sent, and it is never shortened. Otherwise any signed-in user
  could fill the history of another tenant's record, or of a name that does
  not exist.
- **How far a read of a history goes.** No read follows a history to its
  end without a bound (`portal_api/aws/audit.py`). The approver function
  reads a record's history back from its newest event to its latest submit,
  and at most 2000 events; if the submit is not among them the decision is
  refused with 409, because an unknown submitter must not read as none. The
  history endpoint and the evidence document show the newest 200 events and
  say when there are older ones (`events_truncated`, `decisions_truncated`).
  The registration detail reads the newest 2000 and, for who created the
  record, its oldest five.
- **References.** `portal_api/actions/reference_rules.py` (pure): a
  registration's Runtime, Tool Gateway and policy engine must run in a cell
  of the registration's own tenant, or in an account and Region where the
  portal has no cell (`REG-13-N`). The registrar function checks it on create
  and update and the approver function again on approve, from `PORTAL_CELLS`
  alone: no call is made and no permission is needed. Without it a registrar
  of one tenant could register another tenant's Runtime, and the inventory
  would show that Runtime under the wrong tenant, owner and risk class. In an
  account and Region that several tenants share, the place does not say
  whose a Runtime is, so a reference there also needs the caller to hold
  every tenant hosted there: the registrar on create and update, the
  approver on approve. The `platform` role holds every tenant.
- **A registration's own review date.** `review_by` may be at most 366 days
  ahead when a registration is created or updated (422). An approval records
  the document's date, or the approval date plus 366 days if the document
  names a later one (a record written before this rule, or by other means).
  So no date gets further than a year ahead by any way in
  (`portal_api/reviews.py`): a registration approved with a date in the far
  future would otherwise never be due.
- **Separation of duties.** The submitter of a record is the actor of its
  latest allowed `submit` event, read from the audit table with a strongly
  consistent query. The submitter cannot approve or reject the record.
- **A status change that meets a conflict.** Approve, reject and retire each
  end in one `UpdateRegistryRecordStatus`. The registry can answer it with
  `ConflictException` although the record's status allows the change: the
  change met other work on the record. Measured once, on 2026-12-05: an
  approval sent within a second of the record's submission was answered so,
  with a message that asks to try again, while the record read
  `PENDING_APPROVAL`, and the same steps on another record were taken eight
  minutes later. It was the one conflict among 259 status changes that the
  record's status allowed; a change the status does not allow was answered
  `ValidationException` each time. The SDK does not send such a change
  again, because its model of the service does not mark the error as one to
  repeat. So the approver function does (`set_status` in
  `portal_api/actions/approver.py`): at most three attempts, the second
  after 0.4 seconds and the third after 1.0 second more, and only while the
  record is still what the decision was taken on, which is the status and
  the document the decision found (`as_decided` in
  `portal_api/actions/engine.py`). The record is read for that twice before
  each further attempt: right after the conflict, and once more after the
  pause, just before the change is sent. The second read is the one that
  counts when the other work was another person's. The registry takes
  `APPROVED` on a rejected record and `REJECTED` on an approved one, so a
  change sent after a pause that nobody looked into could undo what another
  approver decided meanwhile; and an update followed by a submit returns a
  record to `PENDING_APPROVAL` with a document the approver did not read,
  which is why the status alone is not compared. A record that has changed,
  a record that cannot be read again and a third conflict leave the conflict
  as the answer, 409 and a `failed` result event, as before. The rule goes
  by the error code and by the record, never by the message. Every repeated
  attempt is one warning in the function's log, with the record's id and
  the number of the attempt, and so is a change that is not sent again
  because the record has changed or cannot be read; none of them holds
  anything of the record. Not measured: the further attempts have not run
  against the registry, because a conflict cannot be brought about at will.
- **Fail closed.** A function whose `PORTAL_ACTION_ROLE` does not match its
  handler answers 404 for everything. Each function answers 404 for the other
  functions' routes. The sweeper, which serves no route, raises before it
  reads a message when its `PORTAL_ACTION_ROLE` is not `sweeper`.

## Identity

The API runs behind an Amazon API Gateway HTTP API. Its Lambda authorizer,
the portal's authorizer function, checks the origin secret, the token and
the caller key before a function is invoked (see "The gateway authorizer"),
and every function verifies the token again: its signature, issuer,
audience and expiry. There is no JWT authorizer, so no issuer or audience
setting of the gateway to look for: both are the functions'
(`PORTAL_JWT_ISSUER`, `PORTAL_JWT_AUDIENCE`). `PORTAL_IDENTITY_PROVIDER`
selects how the claims are read:

- `cognito`: subject `sub`, groups from the union of `cognito:groups` and
  `custom:groups` (the claim a SAML workforce identity provider's groups are
  mapped to), without the user pool's own group for an identity provider
  (below). The API receives the Cognito ID token.
- `entra`: subject `oid`, app roles from `roles`, groups from `groups`.

`PORTAL_GROUP_ROLE_MAP` maps a group or app role name to one of `platform`,
`security`, `sre`, `approver`, `finops`, `developer`, `readonly`. The highest
mapped role wins. No identity is `401`; no mapped group is `403`.

**The user pool's own group is not a group of the person.** Amazon Cognito
makes a group for each identity provider of a user pool, names it
`<user pool id>_<provider name>` and puts every profile it creates for a
person of that provider into it (Developer Guide, "Adding groups to a user
pool"). On a sign-in through AWS IAM Identity Center (2026-11-30) the
`cognito:groups` claim of every federated person held exactly that one name,
for example `eu-west-1_EXAMPLE_workforce`, and the person's own groups were
in `custom:groups`. Membership of it says how a person signed in, and nobody
chose it. So a name in `cognito:groups` that begins with the token's own
user pool id and an underscore (`user_pool_groups` in
`portal_api/identity/provider.py`):

- is not in `groups` of `/users/me`, and
- is matched against neither `PORTAL_GROUP_ROLE_MAP` nor
  `PORTAL_GROUP_TENANT_MAP`: as a key of either map it gives nothing to
  anybody. Before, such a key gave its role and its tenants to every
  federated person at once, also to one whose directory groups map to
  nothing, and a role that reads the fleet with it.

The user pool's id is the last segment of the token's issuer, which the
function has verified against `PORTAL_JWT_ISSUER`. The rule holds for
whoever carries such a name: an administrator can add any profile to that
group, and gains nothing for it by doing so. A user pool group that an
administrator named `<user pool id>_...` by hand is left out with it, so do
not name one that way. A group of the directory that happens to carry such a
name arrives in `custom:groups` and is a group of the person like any other.
To give every federated person a role, map a group of the directory that
holds them all.

**How `custom:groups` is read.** Exactly as Amazon Cognito writes a mapped
SAML attribute, and in no other form (`parse_saml_groups` in
`portal_api/identity/provider.py`). The Amazon Cognito Developer Guide
("Mapping IdP attributes to profiles and tokens", "Things to know about
mappings") says that when the identity provider's attribute holds several
values, Cognito flattens them into one comma-delimited string in square
brackets and URL form-encodes each value that contains a character other than
a letter, a digit, `.`, `-`, `*` or `_`. Two groups named `Platform Admins`
and `Dev Team` therefore arrive as `[Platform+Admins, Dev+Team]`.

| `custom:groups` | Groups |
| --- | --- |
| `[Platform+Admins, Dev+Team]` | `Platform Admins`, `Dev Team` |
| `[a1b2c3, d4e5f6]` | `a1b2c3`, `d4e5f6` |
| `[Research%2C+EU]` | `Research, EU` (one group: a comma inside a name is encoded) |
| `[Dev Admins]` | `Dev Admins` (one group: a space never separates) |
| `Platform Admins` | `Platform Admins` (a single value is taken as it is, neither split nor decoded) |
| `devs,sec` | `devs,sec` (one group: only a bracketed value is a list) |

- A bracketed value is split on commas only, and each part is form-decoded.
  It is never read as a JSON array and never split on spaces. Those are forms
  of `cognito:groups`, and applied here a word of one group's name could
  stand for another group: `[Dev Admins]` with `Admins` mapped to `platform`
  must not give the `platform` role.
- The identity provider must send several groups as several values of the
  attribute. One value that holds a comma-separated list is one group name
  and maps to nothing.
- A group name must match its key in `PORTAL_GROUP_ROLE_MAP` and
  `PORTAL_GROUP_TENANT_MAP` exactly, spaces and capitals included.
- The form of one value and of two was recorded from a sign-in through AWS
  IAM Identity Center on 2026-11-30: one group is stored bare, with no
  brackets, and two as `[<id>, <id>]`, in square brackets with a comma and
  one space between them. IAM Identity Center sends the ids of the
  directory's groups there, not their names, so with it both maps are keyed
  by group id. The decoding of a name that holds a space or punctuation is
  still taken from the documentation: an id holds only hexadecimal digits
  and hyphens, so that sign-in did not exercise it. Record it from a sign-in
  before relying on such names. A single value that itself begins with `[`
  and ends with `]` cannot be told from a list.
- A mapped value longer than 2,048 characters, the most a custom attribute
  holds, is not cut: Amazon Cognito refuses the sign-in, so the API never
  sees part of a list and never answers such a user at all. In the stored
  form each group id of 36 characters takes 38, so 53 groups are 2,014
  characters and a 54th makes the value 2,052: 53 fit. Have the SAML
  application send only the groups the portal maps (a filter, or an
  attribute of its own). A user who cannot sign in for this reason sees
  Cognito's error on the sign-in page, not a message from the portal.

### The tenant map

`PORTAL_GROUP_TENANT_MAP` is parsed by one function for the read API and
the action functions (`_parse_tenant_map` in `portal_api/config.py`), on
every cold start. A map that breaks a rule is a configuration error: every
request is answered 500 "Portal configuration error: ..." until it is
corrected. The stack applies the same rules at synthesis
(`assertPortalTenantMap`), so such a map does not deploy.

1. The value is a JSON object.
2. Every key is a non-empty string (a group or app role name, compared
   exactly, spaces and capitals included). A key need not be in
   `PORTAL_GROUP_ROLE_MAP`, except for rule 4.
3. Every value is a JSON list. It may be empty.
4. An entry `"*"` (every tenant) is accepted only when the key is in
   `PORTAL_GROUP_ROLE_MAP` with the role `platform` or `readonly`
   (`ALL_TENANTS_ROLES`). For `platform` it says what the role holds anyway.
   For `readonly` it gives a fleet read and no authority.
5. Every other entry is a string that matches
   `[a-z0-9][a-z0-9-]{0,62}` in full, ASCII only: 1 to 63 characters,
   lowercase letters, digits and hyphens, starting with a letter or a digit.
   A trailing line feed, a capital, an underscore or a non-string is refused.
6. An entry listed twice counts once. The order is kept.

The messages are "PORTAL_GROUP_TENANT_MAP must be a JSON object", "... maps
a group to something that is not a list", "... allows '*' only for a group
mapped to platform or readonly" and "... holds a malformed tenant id". The
read API accepts the variable unset or empty (a role that reads by tenant
then reads nothing); the action functions require it.

**No function takes the caller from the invocation event.** The read API
verifies the caller's bearer token itself, and so do the three action
functions, with the same code (`portal_api/identity/verify.py`, and
`principal_from_request` in `portal_api/identity/deps.py`). They build the
caller from the token alone. To decide who the caller is, or anything else,
they do not read what API Gateway puts into the event after the gateway
authorizer accepted the request, and they do not read the `X-Portal-Caller`
header. So an event made up by someone who can invoke a function directly
carries no weight: without a token the issuer signed, the answer is `401`.
On the read API that decides what a role is shown: who contained an agent,
why, and the events of the incident are returned only to a responder role,
and a role named in an event would otherwise be believed. One field of that
part of the event is read, by one function, and nothing is decided on it:
the profile read takes the caller key the authorizer made and hands it back
to the caller ([The caller key](#the-caller-key)). For each request the
functions check:

1. **The token:** `Authorization: Bearer <token>`.
2. **Algorithm:** `RS256` only. `none` and the HMAC algorithms are refused
   before any key is looked up.
3. **Key and signature:** the token's key id names a key of the issuer's
   published key set, and the signature verifies against it.
4. **Issuer:** `iss` equals `PORTAL_JWT_ISSUER` exactly.
5. **Audience:** one of `PORTAL_JWT_AUDIENCE`, in `aud` for an ID token and
   for Entra, in `client_id` for a Cognito access token.
6. **Kind of token (Cognito):** `token_use` equals `PORTAL_JWT_TOKEN_USE`
   (`id` by default, which is what the portal sends).
7. **Time:** `exp` in the future, `iat` and `nbf` not in the future, with 60
   seconds of leeway. `exp`, `iat`, `iss` and the subject claim must be there.
8. **A person's token (Entra):** an app-only token is refused. The portal's
   rules are about people, and an application can get a token for the
   portal's audience with its own credentials; with an app role mapped to a
   portal role it would otherwise pass as a person. It is recognised by
   `idtyp` being `app`, or by being an access token (it carries `azp`,
   `azpacr`, `appid`, `appidacr` or `scp`) with no scope in `scp`. An ID
   token carries none of those claims and is accepted.

A token that fails any check is answered with `401` and the usual body; the
reason goes to the function's log, never to the caller, and the token is
never logged. The library is PyJWT with `cryptography`, both pinned in
`requirements.txt`.

**The issuer's keys** are read over HTTPS from
`<issuer>/.well-known/jwks.json` for Cognito, and from `PORTAL_JWKS_URL` for
Entra, so no discovery call is made. That is the functions' only request
outside AWS APIs; it needs outbound HTTPS and no IAM permission, and a
redirect is not followed. The keys are kept in the execution environment for
12 hours. A key id that is not among them triggers one refresh, and there is
at most one refresh every 5 minutes, so a token with an invented key id cannot
make a function fetch on every request. A refresh that fails keeps the keys
already there, but not for ever: keys fetched more than 48 hours ago are not
used, so a key the issuer withdrew is not trusted for as long as the issuer
cannot be reached. If no key can be had at all, or only keys that old, the
answer is `503` and nothing is done.

**The address of the keys is not free to choose.** Whoever signs with a key
published at that address is believed, so a wrong host there would make its
owner a signer of portal tokens. The address follows from the issuer:

- Cognito: always `<issuer>/.well-known/jwks.json`. `PORTAL_JWKS_URL` is not
  used, and setting it to any other address is a configuration error.
- Entra: the issuer must be `https://login.microsoftonline.com/<tenant id>/v2.0`
  or `https://sts.windows.net/<tenant id>/`, and `PORTAL_JWKS_URL` must be
  `https://login.microsoftonline.com/<that tenant id>/discovery/v2.0/keys`.
  The hosts it may name are in one constant, `ENTRA_KEY_HOSTS` in
  `portal_api/config.py`; a national cloud is added there.

### The gateway authorizer

An HTTP API has no firewall and no resource policy of its own. The portal's
API sits behind the portal's CloudFront distribution and its AWS WAF web
ACL, and the one hook that runs before a route is a Lambda authorizer. The
gateway authorizer (`authorizer_handler.handler`,
`portal_api/identity/gateway_authorizer.py`) is that hook. It loads no web
framework. For each request it answers up to three questions, in this
order:

1. **Did the request come through the distribution?** The distribution adds
   the origin secret in the `x-origin-verify` header. The value must equal
   one of the generations listed in `PORTAL_ORIGIN_SECRET_ARNS`: the one
   the distribution sends, the one before it and the two after it, so a
   rotation is one deployment and needs no ordering. Compared in constant
   time. A value shorter than 32 characters is never accepted, whatever a
   secret holds: for API Gateway an empty header is a present one.
2. **Is the token good?** The checks listed above, with the same code.
3. **Is `X-Portal-Caller` the caller key of the token's subject?** The
   header must be, byte for byte as it was received, the
   [caller key](#the-caller-key) of `sub` (Cognito) or `oid` (Entra) of the
   token on the same request, under one of the generations the function
   holds. Nothing is trimmed and no case is folded: a key with a space, a
   no-break space or a line break around it, in another case or in another
   alphabet is not the key. Compared in constant time, against the key
   under every generation held.

Which of them a request is asked follows from its route key, which API
Gateway states, and from nothing a client sends: not the path, and not a
header. API Gateway has three authorizers, all of them this function:

| Authorizer (API Gateway) | Routes | Identity sources (the cache key) | What is checked | Context of an accepted request |
| --- | --- | --- | --- | --- |
| `PortalOrigin` | `GET /api/v1/health` | `x-origin-verify` | The origin secret | `subject` (`"-"`: no person) |
| `PortalSession` | `GET /api/v1/users/me` only | `x-origin-verify`, `Authorization` | The origin secret and the token. No caller header is required or read | `subject`, `callerKey` |
| `PortalCaller` | every other route | `x-origin-verify`, `Authorization`, `x-portal-caller` | The origin secret, the token, and the caller key | `subject` |

The function knows the first two by their route keys,
`PORTAL_HEALTH_ROUTE_KEY` (`GET /api/v1/health`) and
`PORTAL_SESSION_ROUTE_KEY` (`GET /api/v1/users/me`), each compared exactly.
Any other route key, and a request that states none, is asked all three
questions. So `GET /api/v1/users/me/`, a `HEAD` of the same path and a
request that only says it is the profile read are asked for a caller key.

| Request | The authorizer returns | The caller gets | Function behind it invoked | Route budget used |
| --- | --- | --- | --- | --- |
| An identity source of the route's authorizer is missing: `x-origin-verify` on any route; `Authorization` on every route but health; `X-Portal-Caller` on every route but health and the profile read | not invoked | `401` from API Gateway | no | no |
| Origin header is not an accepted generation (an empty one included) | `{"isAuthorized": false}` | `403` | no | no |
| Accepted origin, token missing, malformed, expired, or of another issuer, audience or kind, or its subject is not text that names a person | `{"errorMessage": "Unauthorized"}` | `401` | no | no |
| Accepted origin, good token, and `X-Portal-Caller` is not the caller key of the token's subject under a generation the function holds: another person's key, a key made with a generation that is no longer listed, the subject itself, the key with anything added, removed or changed | `{"isAuthorized": false}` | `403` | no | no |
| All three good | `{"isAuthorized": true, "context": {"subject": "<subject>"}}` | the route's answer | yes | yes |
| Profile read, accepted origin and good token, whatever a caller header holds | `{"isAuthorized": true, "context": {"subject": "<subject>", "callerKey": "<the caller key>"}}` | the profile, with `caller_key` | yes | yes |
| Health route, accepted origin | `{"isAuthorized": true, "context": {"subject": "-"}}` | `200` | yes | yes |

The gateway's own bodies are `{"message":"Unauthorized"}` and
`{"message":"Forbidden"}`, with no `WWW-Authenticate` header. They carry no
`detail`.

**Why a caller key.** The firewall limits requests per person, and it runs
before any portal code, so it can only count on something the client
sends, which it cannot check. This function can: a value that is not the
caller key of the subject of the token on the same request is refused here,
before a budget is used. What the key is, who is given it and what stays
open is under [The caller key](#the-caller-key). It is a counting key and
never an identity. No function decides anything on it, and the functions
do not read `subject` from the event either.

**What the authorizer does not decide.** Roles, tenants, and what a caller
may see or change. A person with a valid token and no portal role passes the
authorizer and is answered `403` by the function, on the profile read as on
any other route, and so is handed no caller key.

**The gateway keeps every answer, a failure included.** API Gateway caches
an authorizer's answer under the values of its identity sources for the
authorizer's result TTL. Measured on a throwaway stack: an allow, a `403`
and a `401` are each served from the cache, and so is the `500` of an
authorizer that raised, for the whole TTL. An answer given because AWS
Secrets Manager or the issuer's key set could not be reached would
therefore stay on that caller after the dependency is back. So the
authorizer never refuses and never fails a request it can still decide:

- **Read at the start.** The secret values and the issuer's keys are read
  when the execution environment starts, before the first caller. A start
  that cannot read them does not fail; the first request that needs them
  tries again at once, the keys as well as the secrets: an attempt that
  was made for nobody does not count towards the limit on how often the
  keys are fetched, and from that first request on the limit applies as
  ever (at most one fetch every 5 seconds while no key is held).
- **Kept once read.** A generation of the secret never changes its value (a
  rotation adds a generation and starts new execution environments), so
  each is read once and kept for the life of the environment. The keys are
  kept as described above: a refresh that fails keeps the keys already
  there, for up to 48 hours.
- **Refused only when certain.** An origin header is refused when every
  listed generation is read, or known not to exist, and none equals it.
  While a generation is unread (no connection, a throttle, a permission
  that has not spread yet), a header that equals a read generation is
  accepted without another read. A header that equals none makes one more
  read attempt, at most one every 2 seconds per execution environment, so a
  flood of wrong headers is not a flood of reads. A caller key is refused
  by the same rule: when it has not the form of a key, which is certain
  without a read, or when every listed generation is read, or known not to
  exist, and it is the subject's key under none of them. A request makes
  one such attempt at most, also when both its origin header and its caller
  key ask for one.
- **A generation that does not exist** (Secrets Manager answers that there
  is no such secret, or the secret holds no usable value) counts as read
  and matching nothing. It is logged at error level and asked for again
  once a minute.
- **The one case left.** If a generation that could be the one presented,
  or the one a caller key was made with, is still unread after that
  attempt, or no key of the issuer is held at all, the function raises and
  the caller gets `500`. That answer is cached like any other, for at most
  the result TTL, for that caller's own header values only. It can occur
  only in an execution environment that has never managed to read what it
  needs.

A token whose key id is not among the keys held triggers one refresh of the
key set. If that refresh fails, the token is answered `401`, as the
functions answer it. The web client reacts to a `401` by fetching a new
token, which is a new cache entry.

**Settings the infrastructure gives the authorizer.** They are part of this
contract, because the behaviour above depends on them:

| Setting | Value | Why |
| --- | --- | --- |
| Type | Lambda `REQUEST` authorizer, payload format 2.0, simple responses | The answers above are simple responses |
| Identity sources, data routes (`PortalCaller`) | `$request.header.x-origin-verify`, `$request.header.Authorization`, `$request.header.x-portal-caller` | A request without one of them is answered `401` by the gateway and costs no invocation. The three together are the cache key, so an answer is never shared between two tokens or two caller headers |
| Identity sources, profile read (`PortalSession`) | `$request.header.x-origin-verify`, `$request.header.Authorization`, on an authorizer of its own that serves `GET /api/v1/users/me` and no other route | API Gateway shares a cached answer between all routes that use one authorizer. An allow for the profile read, which needs no caller key, must never be the cached answer for a data route. The caller header is no part of this cache key: the route is served whatever that header holds, and the cached context, with its `callerKey`, is replayed only for the same token |
| Identity sources, health route (`PortalOrigin`) | `$request.header.x-origin-verify`, on an authorizer of its own that no other route uses | An allow for the health route, which needs no token, must never be the cached answer for any other route |
| Environment | `PORTAL_ORIGIN_SECRET_ARNS` in the stack's order (the generation after the one the distribution sends, the one after that, the one the distribution sends, the one before); `PORTAL_HEALTH_ROUTE_KEY` and `PORTAL_SESSION_ROUTE_KEY` equal to the route keys of those two routes | The function tells the three kinds of route apart by these two keys, and makes a caller key with the first listed generation it has read |
| Result TTL | 60 seconds, for all three | See below |
| Function timeout | 8 seconds | The longest request is one more pass over the secrets (about 3.5 seconds at worst) and one fetch of the key set (3 seconds). API Gateway waits 10 seconds for an authorizer |
| Memory, runtime | 512 MB, Python 3.13 on arm64 | As measured in the throwaway stack |

**Why 60 seconds.** The TTL is how long any answer stays, so it is also how
long a wrong one stays: the `500` of the one case left, or a `500` because
the function was throttled or timed out. With 300 seconds a single failed
read at a cold start would lock a signed-in person out for five minutes;
with 60 it is one minute. What a longer TTL saves is small: with 60 seconds
a person who is using the portal causes at most one authorizer invocation a
minute per token on the data routes and one on the profile read, and going
to 300 saves four of each in five minutes.
What no caching would cost is large: every request would invoke the
authorizer, its concurrency would bound all traffic, and a flood that
repeats one header set would invoke it each time instead of once a minute.
A cached allow can outlive the token's expiry, a retired generation of
the secret, or a caller key whose generation left the list, by at most the
TTL. None of them weakens anything: the function behind verifies the token
again on every request, the origin secret is not an authentication factor,
and the caller key is a counting key. A cached refusal stays as long: a
caller key that was refused is refused for the same token and key until
the TTL has passed, which is why a client that reads its key again repeats
the request only with another key.

**What it logs.** One line per decision that reaches it (a cached answer
does not): the decision, the route key, the gateway's request id, and for a
verified token its subject. It never logs the origin header, a secret
value, a token, or a caller key: neither the value a client sent in
`X-Portal-Caller` nor the key it made for a person. A line about a
generation of the origin secret that it could not use (the secret is not
there, could not be read, or holds no usable value) names the generation by
its place in `PORTAL_ORIGIN_SECRET_ARNS` and by what the stack puts in that
place, for example "in place 3 of 4 of PORTAL_ORIGIN_SECRET_ARNS (in the
stack's order: the generation the distribution sends)". It holds neither
the secret's ARN nor its name: the ARN is the entry at that place of the
function's configuration.

**What this does not cover.**

- **Invoking a function directly.** A principal of the Platform account who
  holds `lambda:InvokeFunction` on one of the functions can call it without
  API Gateway. It then needs a token the issuer signed for a person with a
  portal role, like any caller, and gets what that person gets and no more.
  What it goes around is what the gateway adds: its throttling, and the
  gateway authorizer's checks of the origin and of the caller key. On the
  profile read it also writes the authorizer context, and is then told the
  `caller_key` it wrote: nothing trusts that value. Treat that permission
  on the portal's functions as a protected authority of the Platform
  account.
- **The sweeper** has no caller and no token: its input is a queue message,
  which is not signed. Only the containment function's role can put a
  message on its queue (the sweeper's own role cannot), but whoever holds
  `lambda:InvokeFunction` on the
  sweeper can hand it one directly. That can start a sweep that a contain on
  record scheduled, when that sweep is due and has not run: the sweep the
  queue would have started. Nothing more: no sweep under a request id of the
  sender's own, none twice, none early, none of a Runtime the portal's
  statement does not contain at that moment, and no event for a message
  that is not valid. The sweeper finds the cell and its role in its own
  configuration, reads the Runtime's history and then its policy.
- **Revocation.** A token is accepted until it expires, by the gateway
  authorizer and by the functions alike.

**Who a person is, and what a record shows beside it.** The subject is the
identity: the token's `sub` for Cognito and `oid` for Entra. Every rule that
compares people compares subjects (the two-person rule, separation of duties
on approve and on review), and every record stores the subject
(`actor_subject`, `contained_by`, `reviewed_by`). Nothing is decided on
anything else.

Beside the subject a record carries a label, for a person to read
(`Principal.label` in `portal_api/identity/provider.py`). It is the actor's
label on an audit event, the reviewer's on an attestation and the author's on
an evidence document:

- Cognito, a local user: the `email` when `email_verified` is true; otherwise
  the subject.
- Cognito, a federated user (the token has an `identities` claim): the
  `email`, which the identity provider set; otherwise the subject.
- Entra: `preferred_username`, as the directory holds it; else `upn`; else
  the subject.

The label is a reading aid, not an identity. It can change for the same
person: a local Cognito user can replace their email and verify the new one,
and a directory can rename a user (for an Entra guest it is the guest's own
address). Two events of one person can therefore carry different labels;
their subject is the same. The `name` claim changes more freely still and is
never used for a record. `GET /users/me` returns it in `name`, for showing
callers their own name.

### The caller key

The firewall in front of the API limits requests per person. It runs before
any portal code, so it counts on something the client sends, and it cannot
check that value. A count on the `Authorization` header would be one count
per token, and a signed-in user can mint tokens at will. A count on the
person's subject id would be one count per person, but the portal shows
subject ids to signed-in people: anyone who knew a person's subject could
send requests that name that person and keep them at the limit, for
example a responder who needs to contain an agent. So `X-Portal-Caller`
carries a value that only the person is ever given and that nobody else
can work out: a keyed hash of the subject.

**The value.**

```
derive(secret_g)   = HMAC-SHA256(key = secret_g bytes (UTF-8), msg = "agent-factory-portal/caller-key/v1")
caller_key(g, sub) = base64url without padding of HMAC-SHA256(key = derive(secret_g), msg = sub as UTF-8)
```

- `secret_g` is the value of one generation of the origin secret, the
  secret the distribution sends as `x-origin-verify`. No new secret and no
  new permission: only the gateway authorizer reads it, as before.
- `sub` is the subject the portal uses for the configured provider (`sub`
  for Cognito, `oid` for Entra), exactly as the token carries it. No case
  is folded and no Unicode form is normalised. A subject that cannot be
  written as UTF-8 names nobody: the token is answered `401`.
- The result is 43 characters of `A-Z`, `a-z`, `0-9`, `-` and `_`. It does
  not contain the subject, and it is the same for every token of the
  person.

The rules are in `portal_api/identity/caller_key.py`, which needs nothing
but the standard library. `tests/test_gateway_authorizer.py` holds them to
values that another program computed.

**Made with the first generation of the list, accepted for any that is held.**
The stack keeps four generations of the origin secret and hands them over
in `PORTAL_ORIGIN_SECRET_ARNS` in this order: the generation after the one
the distribution sends, the one after that, the one the distribution sends,
the one before (three at the first generation, which has none before it).
The list is not by age. A key is made with the first generation of that
list that the function has read. A key made with any generation the
function holds is accepted. What follows from that:

- A person has one key for each generation that is held. No other value
  is accepted for them.
- A key is made with the generation after the one the distribution sends,
  which no distribution sends yet. A person is handed a new key after each
  rotation, and a key stays accepted through the two rotations that follow,
  until the third rotation after it was handed out, when its generation
  leaves the list.
- A person who kept the keys of earlier rotations therefore holds up to
  four accepted keys, one for each generation held, and the firewall
  counts each of them apart. The limit per source address and the route
  budgets still apply.
- While a rotation is being deployed, execution environments of the old
  and of the new configuration can both answer. The generation a new one
  makes keys with was the second of the old list, so an old one holds it:
  a key handed out during a rotation is accepted by old and new
  environments alike, and so is a key from before it. That needs a
  rotation to raise the generation by exactly one, and a stack that kept
  three generations to have taken the fourth in a deployment of its own
  before it rotates. Otherwise an old environment, which has read
  everything it lists, refuses the new key: `403`, kept by the gateway
  like any answer, until the old environments are gone.
- When the first generation of the list is not read (the read failed when
  the execution environment started), one more attempt is made to read it
  before a key is made with the next listed one that is read. Such
  attempts are limited like the others: at most one every two seconds,
  and a generation that does not exist is asked for again once a minute.
  A key made with the second of the list is accepted by every environment
  of the same configuration, and refused by one of the configuration
  before a rotation, which does not hold that generation. With neither of
  the first two read, a key is made with the generation the distribution
  sends.
- Whoever can read a generation of the secret can work out, under that
  generation, the key of any subject they know. Nobody else can. The
  generation the distribution sends can also be read from the
  distribution's configuration. A key is handed out with the generation
  after it, which is only in its secret; one rotation later the
  distribution sends that generation, so a key from before a rotation that
  a person still uses can then be worked out from that configuration
  (IAM_ACTIONS.md, section 11).

**While a generation is unread** the rules for the origin header apply,
and there is no failure they do not have. A key that is the person's
under a generation that is read is accepted without another read. A value
that has not the form of a key is refused at once. A value of that form
that matches no read generation makes one more read attempt, and when a
generation is then still unread the function raises (`500`) and does not
refuse, because another execution environment may have made the key with
that generation. A key is handed out with the first listed generation
that is read. With none read, the origin header cannot be matched either,
so no request gets as far as a key.

**How a person gets it.** `GET /users/me` answers
`caller_key: string | null`. The read function takes the value from the
authorizer context of the request,
`requestContext.authorizer.lambda.callerKey` in the Lambda event (payload
format 2.0), and puts it into the answer when it has the form of a key.
This is not an authorization decision: `principal_from_request` still
verifies the token itself and ignores the authorizer context, the subject
in it included. It is the one field of that context that any function
reads (`issued_caller_key` in `portal_api/routes/users.py`; a test pins
that function statement for statement and refuses such a read anywhere
else). `caller_key` is `null` when there is no such context: a local run,
a deployment without the authorizer, a direct invocation. A direct
invocation that forges the context only changes what the invoker is told;
nothing trusts it. The profile is answered with `Cache-Control: no-store`.

**What a client does.** It reads `GET /users/me` first, with no caller
header. It keeps `caller_key` in memory and sends it as `X-Portal-Caller`,
exactly as received, on every other request. With `null` it sends no such
header. After a `403` whose body is the gateway's
`{"message":"Forbidden"}` it reads `/users/me` again and, when that answer
holds another key, repeats the request once with it: a rotation can retire
a key while a page is open.

**What stays open.**

- The firewall cannot check the key. A request that carries a person's key
  counts against that person, whoever sends it. What protects a person is
  that nobody else is given their key.
- `GET /users/me` carries no caller header, so the firewall does not count
  it per person. It is limited per source address, and by a route budget
  of its own.
- A person who is signed in and in no persona group is handed no key. The
  authorizer makes one for any good token, and the function answers `403`
  before it would hand it out. Through the distribution such a person is
  then answered `401` by the gateway on every other route, where a caller
  header is missing, and `403` by the function on the profile read.
- What is left of the window of a rotation, described above: a rotation
  that raises the generation by more than one, a stack that takes the
  fourth generation and rotates in one deployment, and a first generation
  of the list that an execution environment could not read.
- A key made while neither of the first two generations of the list was
  read is made with the generation the distribution sends, which whoever
  reads the distribution's configuration can work out.

## Configuration

| Variable | Required | Meaning |
| --- | --- | --- |
| `PORTAL_ENV` | yes | `nonprod` or `prod` |
| `PORTAL_REGISTRY_ID` | yes | Id of the platform Agent Registry (tool records; also agent records unless the next variable is set) |
| `PORTAL_DISCOVERY_REGISTRY_ID` | no | Id of the organization-scoped discovery registry (AWS Agent Registry auto-detection), in the same Region. Adds `organization_registry` as a detection source |
| `PORTAL_OWNER_GROUPS` | no | The owner roster: a JSON list of the owner groups that exist. An agent whose `owner_group` is not in it is flagged `ownerless` (reason `OWNER_GROUP_NOT_IN_ROSTER`). Unset means the roster is unknown and that rule never applies |
| `PORTAL_INACTIVE_DAYS` | no | Days without an invocation after which an agent is flagged `inactive`. Default `30`, 1 to 365 |
| `PORTAL_AGENT_REGISTRY_ID` | no | Id of a separate registry, in the same Region, that holds the agent governance records. Use it when the platform registry auto-approves, so that agent records wait for a person |
| `PORTAL_REGISTRY_REGION` | yes | Region of the registry. Also used for the other platform-account reads (pipelines, guardrails) |
| `PORTAL_CELLS` | yes | JSON list of `{ tenantId, agentId, applicationId?, environment, accountId, region, readerRoleArn, externalId?, alarmNamePrefix?, pipelineName?, accountAlias?, containmentRoleArn?, sweepRoleArn?, containmentSpans?, omniDomainUrl?, omniRegion?, posture?, dataAccess? }`. `sweepRoleArn` is the role the sweeper assumes in the cell: it needs `containmentRoleArn`, must be in the cell account and in the partition of `readerRoleArn`, and must not be the containment role. `containmentSpans` (true or false, default false) lets containment also search the cell's spans for sessions; it needs a containment role and widens what that role and the sweep role can read (see "Containment"). `posture` and `dataAccess` (true or false, default false; any other value is a configuration error) say that the cell's reader role was granted the posture reads and the data-access reads. Without them the read function asks the cell for neither ([Security posture, data access and shared accounts](#security-posture-data-access-and-shared-accounts)). Only the read function uses them. Two more optional fields are about billed cost ([Billed cost](#billed-cost)): `cost` (true or false) says that the cell's account has a cost reader role, and the read function assumes nothing with it; `costRoleArn` is that role, which only the cost collector is told and assumes. It must be in the cell account and in the partition of `readerRoleArn`, and must not be another role of the cell. `proposalChecks` (true or false, default false) says that the cell's account lets the two proposal functions use its reader role to check a proposed change; only those two functions act on it ([Change proposals](#change-proposals)) |
| `PORTAL_IDENTITY_PROVIDER` | yes | `cognito` or `entra` |
| `PORTAL_GROUP_ROLE_MAP` | yes | JSON object, group or app role name to portal role |
| `PORTAL_JWT_ISSUER`, `PORTAL_JWT_AUDIENCE` | yes | The token issuer and the accepted audiences, as for the action functions below: the read API verifies the caller's token itself |
| `PORTAL_JWT_TOKEN_USE` | no | Cognito only: `id` (default) or `access`, as below |
| `PORTAL_JWKS_URL` | for Entra | The key set of the issuer's own tenant, as below. Not used for Cognito |
| `PORTAL_GUARDRAIL_TAG_KEY`, `PORTAL_GUARDRAIL_TAG_VALUE` | no | Tag that marks a guardrail as part of the blueprint. Both empty (the default): every guardrail in the account and Region is listed and tags are not read. Set both or neither |
| `PORTAL_MODEL_ALLOWLIST` | yes | JSON list of model ids, or of `{ modelId, provider?, regions?, status? }` |
| `PORTAL_ALLOWED_ORIGINS` | no | JSON list of origins for CORS. Default: none. `*` is rejected |
| `PORTAL_CACHE_TTL_SECONDS` | no | In-process cache lifetime for list reads. Default `30`, `0` disables |
| `PORTAL_REGISTRY_CACHE_TABLE` | no | Private DynamoDB table in the Lambda Region for versioned Registry descriptors. The Portal stack configures its refresh function and grants the reader `BatchGetItem`. |
| `PORTAL_REGISTRY_GET_INTERVAL_MS` | no | Minimum milliseconds between `GetRegistryRecord` attempts in one read Lambda environment, including SDK retries. Integer 0 to 1000, default `0` (no added delay). |
| `PORTAL_LOG_LEVEL` | no | Default `INFO`. It sets the level of the portal's own log lines, in every function. The loggers of the AWS SDK are never set below `INFO`, whatever it says: at `DEBUG` the SDK writes whole requests and responses, among them the temporary credentials of an assumed role, the origin secret and the token of a pipeline approval (`portal_api/logging_setup.py`) |
| `PORTAL_AUDIT_TABLE` | for history | Audit table name. Without it `/registrations/{record_id}/history` answers 500, `/registrations/{record_id}` omits the people fields, review attestations are not read (every review date is the registration's own), and the evidence document has no events |
| `PORTAL_GROUP_TENANT_MAP` | while reads are scoped | JSON object, group or app role name to a list of tenant ids. It says what a `developer`, `approver` or `readonly` caller reads ([Read scope](#read-scope)), and lets `/users/me` report `registration_tenants`. `"*"` is allowed for a group mapped to `platform` or to `readonly`. Without it, those roles read nothing unless `PORTAL_READ_SCOPE` is `fleet`. The exact rules, which synthesis applies too, are under [The tenant map](#the-tenant-map) |
| `PORTAL_READ_SCOPE` | no | `tenant` (the default, also when unset): reads are scoped by the caller's tenants. `fleet`: every mapped role reads the fleet. Any other value is a configuration error |
| `PORTAL_DATA_CLASSIFICATION_TAG` | no | The key of the tag that carries a data store's classification, read for `/agents/{id}/data-access`. Default `data-classification`, also when the value is empty. One to 128 characters of letters, digits, spaces and `_ . : / = + @ -`, beginning with a letter or a digit, and not beginning with `aws:` in any case; anything else is a configuration error |
| `PORTAL_COST_TABLE` | no | The name of the table the cost collector stores its snapshot in. Set: `/cost/summary` and `/cost/agents/{id}` serve billed cost from it. Unset: both answer that billed cost is not switched on (`disabled`). The read function never writes that table |
| `PORTAL_RELEASE_APPROVAL` | no | `true`: release approval is switched on, so `/agents/{id}/evals/runs` reads the state of the pipeline of the agent's cell and says whether its production approval waits, and `/users/me` reports `can_approve_release`. The read role then needs `codepipeline:GetPipelineState` and `codepipeline:GetPipeline` on the pipelines the cells name. While an approval waits the read also reads the declaration of the pipeline, for whether it takes its production approval only with a release receipt, and lists the action executions of that execution, with `codepipeline:ListActionExecutions`, which the role holds on those pipelines already. Unset, empty or `false`: nothing of a pipeline's state is read, and the answer says `not_active`. Any other value is a configuration error ([Release approval](#release-approval)) |
| `PORTAL_CHANGE_PROPOSALS` | no | `true`: change proposals are switched on, so `/proposals`, `/proposals/{proposal_id}` and `/proposals/{proposal_id}/descriptor` read the proposals from the audit table, and `/users/me` reports `can_propose` and `can_decide_proposals`. It needs `PORTAL_AUDIT_TABLE`. Unset, empty or `false`: nothing of a proposal is read, and the three reads answer 404 with a sentence that says so. Any other value is a configuration error ([Change proposals](#change-proposals)) |
| `PORTAL_DEV_AUTH` | no | Local development only, see below |

The action functions read a smaller set, all required unless noted:

| Variable | Meaning |
| --- | --- |
| `PORTAL_ACTION_ROLE` | `registrar`, `approver`, `containment`, `release-approver`, `proposer` or `change-approver`; must match the handler |
| `PORTAL_CELLS` | The cells, as above. The containment function acts in them (`containmentRoleArn` and `externalId` on those that opt in). The registrar and approver functions only read which tenant runs where, for the rule about a registration's references; they assume no role. The release approver reads which pipeline a cell names (`pipelineName`) and the tenant of every cell that names it; it assumes no role either. The proposer and the change approver read which Workstreams there are (the tenant and the agent id of the cells) and, of a cell that says `proposalChecks`, assume the reader role (`readerRoleArn`, `externalId`) to check a proposed change; of any other cell they assume nothing |
| `PORTAL_SWEEP_QUEUE_URL` | Containment function only, optional: the URL of the sweep queue. Unset or empty: no background sweeps, and a contain is exactly what it is without them. A value that is not an Amazon SQS queue URL does not stop the function, unlike every other malformed setting: contain and release still work, the `background` step of each contain is `failed` and names the setting, the result is partial, and the function logs it at error level |
| `PORTAL_ENV`, `PORTAL_REGISTRY_ID`, `PORTAL_REGISTRY_REGION` | As above, except that `PORTAL_REGISTRY_ID` here is the registry that holds the agent records (the agent registry when there are two). For the proposer and the change approver it is the Platform Registry, which holds the tool records. The audit table is read in the registry's Region |
| `PORTAL_IDENTITY_PROVIDER`, `PORTAL_GROUP_ROLE_MAP` | As above |
| `PORTAL_JWT_ISSUER` | The token issuer, exactly as it stands in the token's `iss`. For Cognito, `https://cognito-idp.<region>.amazonaws.com/<user pool id>`. For Entra, `https://login.microsoftonline.com/<tenant id>/v2.0` or `https://sts.windows.net/<tenant id>/` |
| `PORTAL_JWT_AUDIENCE` | JSON list of the accepted app client ids or audiences. The gateway authorizer is given the same values |
| `PORTAL_JWT_TOKEN_USE` | Optional, Cognito only: `id` (default) or `access` |
| `PORTAL_JWKS_URL` | Entra only, and required there: the key set of the issuer's own tenant, `https://login.microsoftonline.com/<tenant id>/discovery/v2.0/keys`. Any other address is a configuration error. Not used for Cognito, where the address is always derived from the issuer; setting it to anything else is a configuration error too |
| `PORTAL_GROUP_TENANT_MAP` | JSON object, group or app role name to a list of tenant ids. `"*"` is allowed only for a group mapped to `platform` or to `readonly`. For `readonly` it gives a fleet read in the read API and no authority here: the functions drop it when they work out the tenants a caller holds |
| `PORTAL_AUDIT_TABLE` | Audit table name |
| `PORTAL_ALLOWED_ORIGINS`, `PORTAL_LOG_LEVEL` | Optional, as above |

The gateway authorizer reads these:

| Variable | Required | Meaning |
| --- | --- | --- |
| `PORTAL_ORIGIN_SECRET_ARNS` | yes | JSON list of one to four different AWS Secrets Manager secret ARNs, all of one Region: every generation of the origin secret that is accepted, in the stack's order: the generation after the one the distribution sends, the one after that, the one the distribution sends, the one before. Each secret holds the value as its plain secret string, 32 to 512 printable characters without spaces. Any of them is accepted as the origin header, whatever its place in the list. The order decides one thing: a [caller key](#the-caller-key) is made with the first listed generation that the function has read. The list is kept as given and never sorted |
| `PORTAL_IDENTITY_PROVIDER` | yes | `cognito` or `entra`, as above. It selects the subject claim (`sub` or `oid`) |
| `PORTAL_JWT_ISSUER`, `PORTAL_JWT_AUDIENCE` | yes | As for the functions behind it, with the same values |
| `PORTAL_JWT_TOKEN_USE`, `PORTAL_JWKS_URL` | as above | As for the functions behind it |
| `PORTAL_HEALTH_ROUTE_KEY` | no | The route key that needs the origin secret and no token. Default `GET /api/v1/health` |
| `PORTAL_SESSION_ROUTE_KEY` | no | The route key of the profile read: it needs the origin secret and the token and no caller key, and its answer carries the caller key made for the token's subject. Default `GET /api/v1/users/me`. A `GET` or `HEAD` route key that differs from `PORTAL_HEALTH_ROUTE_KEY`; anything else is a configuration error. The stack always sets it |
| `PORTAL_LOG_LEVEL` | no | As above |

It reads no registry, no cells and no group map. A missing or malformed
value does not stop the execution environment from starting; it is logged
there, and every request then fails with a message that names the variable
(the caller gets `500`). The header identity of local development does not
exist for it.

The sweeper reads six, all required except the last: `PORTAL_ACTION_ROLE`
(`sweeper`), `PORTAL_ENV`, `PORTAL_REGISTRY_REGION` (the Region of the audit
table), `PORTAL_CELLS` (the same value as the containment function's),
`PORTAL_AUDIT_TABLE` and `PORTAL_LOG_LEVEL`. It serves no caller, so it has
no identity settings and reads no registry. Of a cell it uses `sweepRoleArn`
and `externalId`, and never `containmentRoleArn` except to know that the
cell opted in. A cell that opted in and names no `sweepRoleArn` is not a
configuration error: a sweep there is recorded as `failed` with that reason.

The cost collector reads these, and no identity settings: it serves no
caller. It reads no registry.

| Variable | Required | Meaning |
| --- | --- | --- |
| `PORTAL_ACTION_ROLE` | yes | `cost-collector`; any other value is a configuration error |
| `PORTAL_ENV` | yes | `nonprod` or `prod` |
| `PORTAL_REGISTRY_REGION` | yes | The portal's own Region: where the snapshot table is, and where the roles are assumed from |
| `PORTAL_COST_TABLE` | yes | The snapshot table |
| `PORTAL_CELLS` | yes | The cells of the accounts that have a cost reader, as above, each with `costRoleArn`. A cell without one is in no account the collector reads. The cells of one account must name one cost reader role and one external id; two are a configuration error. Of a cell it uses the account, the role, `externalId`, `accountAlias`, and the tenant and environment that name the cell's budget |
| `PORTAL_COST_REFRESH_HOURS` | no | The interval the function is run at, in hours: a whole number from 1 to 168, default `12`. The function cannot see its schedule, so it is told. It stores the value with each run, and the read API calls a snapshot stale when it is older than twice that |
| `PORTAL_BILLING_READER_ROLE_ARN`, `PORTAL_BILLING_READER_EXTERNAL_ID` | no | The billing tag reader of the payer account, and the external id it asks for. Set both or neither. Without them the status of a tag is known only from the cost that came back |
| `PORTAL_LOG_LEVEL` | no | As above |

If a required value is missing or malformed, every data endpoint answers `500`
with a reason that names the variable, and the reason is logged. There is no
fallback to sample data. The sweeper raises instead, so its message goes back
to the queue and ends in the dead-letter queue. The cost collector raises too,
before it asks anything: the invocation fails, and its error alarm reports it.

The token variables are required for the read API and for the six action
functions, so the code that reads them and the variables must be deployed
together: a function without `PORTAL_JWT_ISSUER` answers `500` on every data
endpoint with "PORTAL_JWT_ISSUER is not set: the portal's functions verify
the caller's token themselves and need the token issuer", and never falls
back to the claims in the event. The liveness probe (`/health`) reads no
configuration and still answers. The sweeper does not read them.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
export PORTAL_DEV_AUTH=1   # plus the variables above
.venv/bin/uvicorn handler:app --port 8000
curl -H 'x-portal-dev-user: dev@example.com' -H 'x-portal-dev-groups: my-group' \
  http://localhost:8000/api/v1/users/me
```

`PORTAL_DEV_AUTH=1` lets a request name its user and groups in headers. The
role is still resolved through `PORTAL_GROUP_ROLE_MAP`. It is ignored whenever
`AWS_LAMBDA_FUNCTION_NAME` is set, so it cannot be enabled inside AWS Lambda.
With it on, and none of the token variables set, the read API and an action
function run locally need no issuer.
Local runs use your own AWS credentials for the platform account and still
assume each cell's reader role.
The gateway authorizer is not part of a local run: it is not a route, and
the functions do not ask for `X-Portal-Caller` or the origin header.
`caller_key` on `/users/me` is then `null`, so a client sends no caller
header. With `PORTAL_ALLOWED_ORIGINS` set, a browser on another origin may
send `X-Portal-Caller` (it is among the allowed request headers).

## Build

```bash
./build.sh
```

Produces `dist/` for arm64, Python 3.13 Lambda functions, with `handler.py`,
`registrar_handler.py`, `approver_handler.py`, `containment_handler.py`,
`sweep_handler.py`, `authorizer_handler.py`, `cost_handler.py`,
`release_approver_handler.py`, `proposer_handler.py` and
`change_approver_handler.py` at its root. Zip the contents of `dist/`. boto3 and botocore are bundled
at pinned versions on purpose: the Agent Registry control-plane client is newer
than the SDK included in the Lambda runtime.

The build also puts one golden-path catalog in the package, as
`dist/catalog/golden-paths.json`, which the read API serves at
`/catalog/golden-paths`. By default it is the blueprint's own
`blueprints/golden-paths.json`. To ship another file of the same shape:

```bash
GOLDEN_PATHS_FILE=/path/to/golden-paths.json ./build.sh
```

A relative `GOLDEN_PATHS_FILE` is relative to the directory the build was
started in. The build stops, and leaves the last `dist/` as it was, when the
file is not there. It checks the file with the API's own reader and stops,
removing `dist/`, when the file breaks the contract: a package with such a
catalog would answer `500` on `/catalog/golden-paths` in every deployment.
When the interpreter that runs the build cannot load the reader, the build
says that the catalog was not checked and goes on. The schemas are in
`dist/schemas/`.

The build puts the statements of the tenant-tag guard in the package too,
as `dist/guard/tenant-tag-guard.json`: what the read API looks for when it
reports whether an account that several tenants share is guarded. The API
keeps no copy of them. The file is the one the infrastructure package
writes from the TypeScript that renders the policy:
`packages/organizations/src/scps/scp-14-tenant-tag-guard.statements.json`
when the blueprint has it, else
`tests/conformance/fixtures/tenant-tag-guard.json`. To ship another file of
the same form:

```bash
GUARD_STATEMENTS_FILE=/path/to/statements.json ./build.sh
```

The same rules as for the catalog: a relative path is relative to where the
build was started, the build stops when the file is not there, and it
checks the file with the API's own reader (`portal_api/tenant_guard.py`)
and stops, removing `dist/`, when the reader does not wholly understand
it. A package without the file reports every shared account as `unknown`.
After a change of the policy, build and deploy the API again: until then
the portal looks for the statements of its own build.

Function settings used by the infrastructure: Python 3.13 on arm64, timeout 29 seconds, memory 1024 MB. The source stays compatible with Python 3.12.

The gateway authorizer differs: timeout 8 seconds, memory 512 MB, and the
authorizer settings listed under [The gateway authorizer](#the-gateway-authorizer).

The cost collector differs: timeout 120 seconds, memory 512 MB, one run at
a time (reserved concurrency 1), invoked by a schedule every
`PORTAL_COST_REFRESH_HOURS` hours, and never tried again after a failure:
a retry would send AWS Cost Explorer the same billed requests, and the next
scheduled run is the retry. It keeps the last 45 seconds of its time for
the accounts it is reading, the tag status and its writes. Its role needs
`sts:AssumeRole` on the cost reader roles and the billing tag reader, and
`dynamodb:PutItem` on the snapshot table under the leading key `COST#*`.
The read function's role needs `dynamodb:Query` on that table under the
same key, and nothing else for billed cost ([IAM_ACTIONS.md](IAM_ACTIONS.md),
sections 1b and 12 to 14).

The release approver differs in two ways: at most two requests run side by
side (reserved concurrency 2), and each of its two routes has a request
budget of its own at the API (25 requests per second, burst 50). Its role
needs `codepipeline:GetPipelineState`, `codepipeline:GetPipeline` and
`codepipeline:ListActionExecutions` on the pipelines the cells name, `codepipeline:PutApprovalResult` on the two
production approval actions of each (`<pipeline>/Prod/ProdGatewayApproval`
and `<pipeline>/Prod/ProdApproval`), and of the audit table
`dynamodb:PutItem` under the leading key `RELEASE#*` and `dynamodb:Query`
under `PROPOSALS#*` ([IAM_ACTIONS.md](IAM_ACTIONS.md), section 15).

The sweeper differs: timeout 900 seconds, invoked by the sweep queue one
message at a time (batch size 1), with up to five sweeps running side by
side. The queue's visibility timeout must be at
least the function's timeout, and a message that fails twice goes to a
dead-letter queue. A sweep keeps the last 30 seconds of its time to write its
audit event. A message whose sweep was claimed and never left its event (the
run was cut short) fails each time it is delivered, so it ends in the
dead-letter queue as well. The construct also keeps a message for four
hours, lets only the containment function's role send a message, lets only
the sweeper's role receive, delete or change the visibility of one, lets
nobody purge, and raises two alarms: one for
a message in the dead-letter queue, one when the oldest message has waited
for more than an hour. The sweeper reads the audit table as well as writing
to it, so its role needs `dynamodb:Query` under the leading keys
`CONTAINMENT#*` and `SWEEP#*`, and `dynamodb:PutItem` under `SWEEP#*` only.
The containment function's role needs `dynamodb:Query` under both as well
(a contain reads the sweeps recorded so far) and `dynamodb:PutItem` under
`CONTAINMENT#*` only. Contain and release each have a
request budget of their own at the API (100 requests per second, burst 200).
A request is counted before the function decides who may act, so the budget
is set far above what responders need.

## Test

```bash
.venv/bin/python -m pytest
.venv/bin/ruff check .
```

Tests use botocore `Stubber` and hand-written fakes. They never call AWS.

`tests/test_gateway_authorizer.py` holds the gateway authorizer: the caller
key against values that another program computed, which questions each of
the three kinds of route is asked, each refusal with a request that is
accepted beside it (a key with anything around it, a key of another
person, of an older generation that is still held and of one that is not),
what happens while a secret or the key set cannot be read, what is logged,
and the settings. `tests/test_api.py` holds the profile read's side: the
key from the event's authorizer context, `null` without one, and a forged
context that changes nothing but what the invoker is told.

The read scope has two files of its own. `tests/test_read_scope.py` holds
the pure rules, the cache and the guard on the service's public methods.
`tests/test_read_scope_routes.py` holds the properties that run over every
GET route (coverage, non-interference, canary words, by-id answers) on the
three-tenant fleet of `tests/read_scope_world.py`. `make_service` in
`tests/conftest.py` binds a service to the fleet scope for tests that call
it directly; a test that goes through a route gets the caller's own scope.

`tests/test_golden_paths.py` holds the golden-path catalog: the support
rules, the manifest's contract (every document is judged by the reader and
by its JSON Schema, which must agree except for what a schema cannot
state), where the file is looked for, the route, the support class on every
agent, the export, and `build.sh` run in a temporary copy of the package.
`tests/test_my_agents.py` holds `/me/agents`: who an agent is matched to,
every pipeline state, and the bounds. `tests/test_onboarding_schema.py`
holds the onboarding descriptor schema against the contracts beside it. The
suite never reads the blueprint's own `blueprints/golden-paths.json` for
what it asserts: every test gets the catalog of
`tests/fixtures/golden-paths.json`, which has the same shape. One test reads
the blueprint's file, when it is there, to check that the API serves it.

`tests/test_tool_access.py` holds the effective access per tool: the
grammar, each row of the decision table beside its twin, and the answer
through the application, also for a gateway the caller does not hold.
`tests/fixtures/agentcore-permit-vectors.json` holds statements exactly as
the blueprint's compiler emits them, each with the permits it was compiled
from; `parse_permit` must read every one of them, and nothing of a list of
statements that differ from them in one respect. The file is written by
`tests/fixtures/agentcore-permit-vectors.mjs`, which runs the compiler
itself. Where Node.js 22.6 or later is installed a test runs it again and
fails when the compiler emits anything else; everywhere, a test fails when
one of the compiler's template lines changes. `tests/test_promotion.py`
holds the pre-promotion check: which series are counted, every verdict
beside its twin, that a count which was not read is never taken for zero,
and the requests as the pinned SDK accepts them.

Four files hold the security posture, the data access and the shared
accounts. `tests/test_posture.py`: each source read by a fake that
filters, sorts and pages as the service does, every state beside its twin,
how a finding is tied to an agent, the bounds, and every request checked
against the pinned SDK's own model. `tests/test_data_reach.py`: how a
statement is read, every finding beside its twin, the limits, and the
reads of the stores. `tests/test_tenant_guard.py`: where the guard's
statements come from (the blueprint's file, and no copy in the API), what
the portal needs of that file whatever statements it holds, each way a
policy can differ, an account of another partition, the management
account, the walk up an organization and every way it can fail, and what
the build does with the file. Its rules are tested against a guard of the
test file's own, so a change of the policy changes no test. A second
guard of the file's own has the forms the guard took when its statements
were measured (a policy variable on the resource's own tag in a condition
value, a list of patterns, resources that name only what exists): each is
found only as it is written. Three properties run over both and over the
blueprint's file: the same content written another way is the guard,
every change of one thing a statement says makes it another statement
(each value, key, operator, resource, action and the effect, with the
statement named in the answer), and the guard is verified on the account,
on its unit and on the root and is not found with one statement fewer,
whichever it is. The tests that read the blueprint's file are the ones to
run again after that file changes: those marked `needs_the_blueprint`,
and the cases named "the blueprint's guard". `tests/test_tenant_tag_spellings.py`
holds the rule that a Runtime or Tool Gateway whose tags hold the
`tenant-id` key in more than one spelling names no tenant, in every place
that takes a tenant from tags (containment, the read scope, the cell and
the links, the posture bound, the Tool Gateways of a Workstream, billed
cost), with the shapes that were measured and each beside its twin: the
key alone, and another spelling alone. One of its tests reads the source
and fails when a module takes a tenant from tags by the key itself.
`tests/test_posture_api.py`: the four routes on the three-tenant fleet:
who is sent what, an agent about which nothing can be read, a cell that
granted nothing and is asked nothing, what a source that fails does to the
inventory (nothing), how long each read is kept, the evidence sections,
the settings, and what the reader's own calls say of a Runtime. The
properties of every route (nothing of another tenant, a hidden agent
answers as one that does not exist) run over these routes in
`tests/test_read_scope_routes.py`, on a fleet whose accounts hold findings
about each tenant's agents and about nobody's.

`tests/test_wire_fixtures.py` holds `tests/fixtures/wire/*.json` equal to
what these routes answer: the posture and the data access of one agent for
a role that is shown detail and for one that is not, an agent with no
registration, an agent nothing could be read for, the posture sources of
the fleet for a fleet reader and for a caller of one tenant, and the
shared accounts. They are the application's own answers, with the times
replaced, on a fleet made to show every form a field takes. The front end
takes its fixtures from them, so a word the API sends is in a file and a
word it never sends is in none. After a deliberate change of an answer,
write them again with `PORTAL_WRITE_WIRE_FIXTURES=1` and review the
difference.

Billed cost has three files, and three helpers beside them.
`tests/test_cost_collector.py`: what a run asks (every request checked
against the pinned SDK's model), the two months and the daily series as
they are stored, pages and the limit on them, every outcome of an account
beside the case that is served, the tag status with and without the payer
account, the budgets, what is written under which key and with which
condition, the configuration, the function's entry point, and the snapshot
read back strictly. `tests/test_cost_view.py`: every state of the two
answers reached by a fixture, whose a row of cost is, the allocation, the
budgets, and the sentences. `tests/test_cost_routes.py`: who is answered,
what a caller of one tenant is sent, that what another tenant bills in a
shared account changes nothing of it, every state through the application,
that a flood of requests sends AWS Cost Explorer nothing, and the leading
key of the read. `tests/cost_fakes.py` holds the stand-ins for AWS Cost
Explorer, AWS Budgets and the roles; `tests/cost_scene.py` two accounts
with billed cost for the collector; `tests/cost_world.py` billed cost for
the three-tenant fleet, collected by the real collector, so the properties
of every route run over real figures. `tests/test_cost_wire.py` holds
`tests/fixtures/wire-cost/*.json` equal to what the two routes answer, for
the front end to take its fixtures from; write them again with
`PORTAL_WRITE_WIRE_FIXTURES=1` after a deliberate change, and then run the
front end's `scripts/sync-wire-fixtures.mjs`, which copies them.

What a run asks depends on the day it runs, so no expectation of these
tests is tied to the day the suite is run. The scene of the collector is
dated 30 November 2026. The fleet dates its collection once for a run of
the suite, and every expectation over it is taken from that date. The
tests of the function's entry point set the function's clock
(`portal_api.cost.collector._now`), and the answer files pin both the
collection and the moment they are asked for.

Release approval has four files, and one helper. `tests/test_release_rules.py`:
the five rules and their order, each refusal beside the case that is
allowed, what a pipeline's declaration says (the managed canary, a
declaration without it, one that cannot be read, an action of that name
in another stage, the variable on another action), what a
pipeline's state says (an approval that waits, one in another stage, one
with no token, two at once; a pause at each of the five other manual
approvals of the blueprint's pipeline, with and without a production
approval that waits, and two pauses at once), the refusal that names a
pause, the newest run of the evaluation gate, whose a
pipeline is, the summary, the hash of the evidence, the request body, the
proposals a release reads and how far back, and that the names agree with
the infrastructure package. `tests/test_release.py`: the function through
its handler, with every refusal and the request that is taken beside it,
what is written to the history and what is only logged, an answer the
pipeline did not take or may not have taken, the leading keys of its role,
that the token of an approval is in no answer, log line or audit event, a
decision while the pipeline is paused at a step the portal does not decide,
an approval of a pipeline that takes it only with a release receipt (refused
with nothing sent to the pipeline, for every person who may decide, beside
the rejection that is taken; a declaration that does not tell; one that
is not of the version of the pipeline's state; one that could not be
read), and that no other function serves its routes. `tests/test_release_read.py`:
every state of the read, a pause at each of those five steps as every reader
of the agent is shown it, a pipeline that takes its approval only with a
release receipt (and that its declaration is read only while an approval
waits), the evidence and its hash, what each caller may do, the
read together with the function over one pipeline service, and the
properties of the read scope on every route with release approval switched
on. `tests/release_fakes.py` holds the stand-in for AWS CodePipeline: it
answers the five operations as the API reference documents them, and plays
the part of the role's policy for the answer to an approval. Where the
service was measured to do otherwise it follows the measurement: an approval
that waits holds no time in the state of the pipeline. It also builds the
blueprint's Workload pipelines as `pipelines/workload-pipeline-stack.ts`
orders their stages: without a Tool Gateway, with one, and that of a
generated agent, action for action, with its five manual approvals beside
the production approval. `tests/test_live_findings.py` holds that order
against the pipeline's source.
`tests/test_release_wire.py` holds `tests/fixtures/wire-release/*.json` equal
to what the read and the function answer, in every state and for every
refusal, for the front end to take its fixtures from; write them again with
`PORTAL_WRITE_WIRE_FIXTURES=1` after a deliberate change.

Change proposals have six files, and two helpers.
`tests/test_proposal_rules.py`: the eight rules, each refusal beside the
case that is allowed, a proposal's id, the request bodies, what a proposal
is for every combination of its four items, the change descriptor, that
its sentences about the pipeline are what the blueprint's sources do
today, that it fits the link the front end offers, the configuration,
that the names agree with the infrastructure package, and that
`PROPOSALS_CONTRACT.md` says what the code does. `tests/test_proposals.py`:
the two functions through their handlers, with every refusal and the
request that is taken beside it, what is written to the history and what
is only logged, the leading keys of each role and that neither can write
what the other records, that no other function serves their routes, and
that the proposer of an approved proposal is refused the approval of the
release while another person is not. `tests/test_proposal_settling.py`: a
withdrawal and a decision that arrive together, in every order, two
decisions at once, a write the SDK sent twice, and an outcome that is not
known. `tests/test_proposal_checks.py`: which gateways are a Workstream's,
a cell that does not let the functions in, reads that fail, the approved
tools, and the promotion check. `tests/test_proposals_read.py`: the two
reads and the download in every status, the read scope, what a deployment
without proposals answers, and how many requests each read makes.
`tests/test_proposals_wire.py` holds
`tests/fixtures/wire-proposals/*.json` equal to what the reads and the two
functions answer, for the front end to take its fixtures from; write them
again with `PORTAL_WRITE_WIRE_FIXTURES=1` after a deliberate change.
`tests/proposal_world.py` seeds proposals through the real flows, and
`tests/proposal_functions.py` runs both functions over one table.

`tests/test_review_wave3.py` and `tests/test_review_wave3_sweeps.py` hold
one regression test, with its twin, for each finding of the third review
that this package fixes: the record name shared by two tenants, the read
scope of a caller in several groups, a gateway link by id alone, a detected
Runtime in an account with no cell, an agent withheld for an unread account,
an action on a record of another tenant, a contain repeated after a failed
sweep, a malformed item in the sweeper's partition, and sweep events in the
containment partition. `tests/test_identity.py` holds the cases for
`custom:groups`.

`tests/test_live_findings.py` holds one regression test, with its twin, for
each thing the live runs of 2026-11-30 found in this package, on the shapes
that were measured and not on the ones a stand-in had assumed: the user
pool's own group for an identity provider, which is not a group of the
person; since when a production approval waits, which the state of a
pipeline does not hold; and what an execution deployed before its approval.
`tests/release_fakes.py` answers as the pipeline service was measured to: an
approval that waits holds no time in the state.

`tests/test_status_conflict.py` holds the status change that the registry
answered with a conflict in the live run of 2026-12-05, for approve, reject
and retire: taken at the second and at the third attempt, with one decision
in the record's history; three conflicts, which are the answer as before,
and no fourth attempt; a record that another person decided or updated by
the time of the conflict, or during a pause, in which the stand-in would
take the change as the registry does; a record that holds another document
in the same status; a record that cannot be read again; and every other
error, which is sent once. The order of the calls and the pauses is compared
whole. `tests/fakes.py` answers each call of the registry from a script for
that.

## Licence

MIT-0, except `portal_api/models/wire.py`, which is derived from an
Apache-2.0 project and carries its own header.
