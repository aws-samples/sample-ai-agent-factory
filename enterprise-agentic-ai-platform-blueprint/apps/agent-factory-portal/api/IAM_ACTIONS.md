# IAM actions used by the Agent Factory Portal API

This file lists every IAM action the code calls, per role, and nothing else.
`tests/test_readonly.py` fails if a role's code calls an operation that is not
in its table, or if a table lists an action that role's code does not call.

There are ten Lambda functions, each with a role of its own. Each cell
account has a reader role and, where the cell opts in, a containment role and
a sweep role. An account that grants the cost reads has a cost reader role,
and the payer account can have a billing tag reader:

| Function | Handler | Role | Can change |
| --- | --- | --- | --- |
| Read API | `handler.handler` | read role | Nothing |
| Registrar | `registrar_handler.handler` | registrar role | Registry records (create, update, submit, delete); appends audit events |
| Approver | `approver_handler.handler` | approver role | A registry record's status (approve, reject, retire); appends audit events, and keeps the latest review attestation of a record |
| Containment | `containment_handler.handler` | containment function role, and each opted-in cell's containment role | One deny statement in a Runtime's resource policy; stops Runtime sessions; appends audit events; sends sweep messages |
| Sweeper | `sweep_handler.handler` | sweeper function role, and each opted-in cell's sweep role | Stops the sessions of a Runtime that is contained; appends its own audit events, in a partition of its own. It serves no route and cannot write a resource policy |
| Gateway authorizer | `authorizer_handler.handler` | gateway authorizer role (section 11) | Nothing. It reads the generations of the origin secret, makes the caller keys from them and answers Amazon API Gateway; it serves no route and assumes no role |
| Cost collector | `cost_handler.handler` | cost collector role (section 12), the cost reader role of each account that deployed one (section 13), and the billing tag reader of the payer account when one is configured (section 14) | The cost snapshot table: it replaces the item of each account and the item of the run. It reads billing data and changes none of it. Its schedule invokes it; it serves no route |
| Release approver | `release_approver_handler.handler` | release approver role (section 15) | The answer to the production approval of a Workload pipeline the cells name (`Approved` or `Rejected`, with a summary); appends audit events, in a partition of its own. It cannot start, stop, retry or change a pipeline, and can answer no other approval. Only where release approval is switched on |
| Proposer | `proposer_handler.handler` | proposer role (section 16), and the reader role of each cell that lets it in (section 2c) | Nothing that is deployed. It records a proposed change for a Workstream and its withdrawal: items and audit events in a partition of its own. It cannot record a decision on a proposal. Only where change proposals are switched on |
| Change approver | `change_approver_handler.handler` | change approver role (section 17), and the reader role of each cell that lets it in (section 2c) | Nothing that is deployed. It records a second person's approval or rejection of a proposal, and the change descriptor of an approval: items and audit events in a partition of its own. It cannot record a proposal, holds no credential of any repository and opens no pull request. Only where change proposals are switched on |

The read API has no code path that creates, updates, deletes, tags or invokes
anything, and it does not import the action code at all. It does not import
the cost collector's code either, and holds no AWS Cost Explorer or AWS
Budgets action: it serves billed cost from the snapshot the collector stored
(section 1b), so no request to the portal causes a billed request.

**Roles and role session names in a cell.** Each function assumes a role of
its own in a cell, under a session name of its own. Both are in every
CloudTrail event of the cell account that the function causes: the role, and
the session name as the last part of the caller's ARN.

| Function | Role it assumes in a cell | Role session name |
| --- | --- | --- |
| Read API | the cell's reader role (`readerRoleArn`) | `portal-reader` |
| Containment | the cell's containment role (`containmentRoleArn`) | `portal-containment` |
| Sweeper | the cell's sweep role (`sweepRoleArn`, section 7), with a session policy as a second layer | `portal-sweeper` |
| Cost collector | the cost reader role of the cell's account (`costRoleArn`, section 13) | `portal-cost` |
| Proposer and change approver | the cell's reader role (`readerRoleArn`), and only in a cell whose account lets them (`proposalChecks`, section 2c). They have no role of their own in a cell | `portal-proposals` |

The cell's sweep role holds no `PutResourcePolicy` and no
`DeleteResourcePolicy`, and the sweeper function's role may not assume the
cell's containment role. So a policy write on a Runtime by the sweeper cannot
occur, whatever its code does. An alarm in the cell on any
`PutResourcePolicy` or `DeleteResourcePolicy` on a Runtime whose role is not
the cell's containment role is therefore exact.

Placeholders: `PLATFORM` is the platform account id, `CELL` is a cell account
id, `REGION` is the Region of the resource, `AUDIT_TABLE` is the table named in
`PORTAL_AUDIT_TABLE`, `COST_TABLE` is the table named in `PORTAL_COST_TABLE`,
`PAYER` is the management (payer) account id.

## 1. Read role (platform account)

Region for every platform-account call is `PORTAL_REGISTRY_REGION`.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `sts:AssumeRole` | The `readerRoleArn` of each entry in `PORTAL_CELLS` (exact role ARNs, no wildcard) | Every endpoint that reads a cell: `/agents*`, `/mcp-servers*`, `/governance-graph`, `/principals/{id}`, `/observability/metrics`, `/fleet/health`, `/catalog/golden-paths`, `/me/agents` |
| `agent-registry:ListRegistryRecords` | `arn:aws:agent-registry:REGION:PLATFORM:registry/<PORTAL_REGISTRY_ID>` and, when set, the registries named in `PORTAL_AGENT_REGISTRY_ID` and `PORTAL_DISCOVERY_REGISTRY_ID` | `/agents*`, `/mcp-servers*`, `/governance-graph`, `/principals/{id}`, `/observability/metrics`, `/catalog/tools`, `/catalog/golden-paths`, `/me/agents`, `/registrations`, `/registrations/{record_id}` |
| `agent-registry:GetRegistryRecord` | `arn:aws:agent-registry:REGION:PLATFORM:registry/<PORTAL_REGISTRY_ID>/record/*` and, when set, the records of the registries named in `PORTAL_AGENT_REGISTRY_ID` and `PORTAL_DISCOVERY_REGISTRY_ID` | Same as `ListRegistryRecords` (the list operation does not return descriptors) |
| `dynamodb:BatchGetItem` | The single table in `PORTAL_REGISTRY_CACHE_TABLE` | Reads descriptors matching current Registry revisions when the shared cache is enabled. |
| `codepipeline:ListPipelineExecutions` | `arn:aws:codepipeline:REGION:PLATFORM:<pipelineName>` for each `pipelineName` in `PORTAL_CELLS` | `/agents/{id}/evals/runs`, `/me/agents` |
| `codepipeline:ListActionExecutions` | Same pipeline ARNs | `/agents/{id}/evals/runs`, `/me/agents` (EvaluationGate action result) |
| `dynamodb:Query` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE` | `/registrations/{record_id}`, `/registrations/{record_id}/history`, `/agents/{id}/containment`, `/agents/{id}/evidence`; also every endpoint that returns agents (`/agents*`, `/agents/export`, `/fleet/summary`, `/governance-graph`, `/catalog/golden-paths`, `/me/agents`): two queries per inventory load read the latest review attestation of every record. With change proposals also `/proposals`, `/proposals/{proposal_id}` and `/proposals/{proposal_id}/descriptor`: the items of a proposal by their keys, the newest proposals of each Workstream the caller reads, and the events of one proposal. Without `PORTAL_CHANGE_PROPOSALS` none of these is asked |
| `cloudwatch:GetContextGraph` | `*`; can be limited to the Omni Region (the cells' `omniRegion`) with an `aws:RequestedRegion` condition | `/omni/observed-services` |
| `bedrock:ListGuardrails` | `*` (list operation) | `/guardrails`, `/guardrails/{id}` |
| `bedrock:ListTagsForResource` | `arn:aws:bedrock:REGION:PLATFORM:guardrail/*` | `/guardrails`, `/guardrails/{id}`. Called only when `PORTAL_GUARDRAIL_TAG_KEY` is set (tag filter); not needed when it is empty |
| `bedrock:GetGuardrail` | `arn:aws:bedrock:REGION:PLATFORM:guardrail/*` | `/guardrails/{id}` |

With `PORTAL_AGENT_REGISTRY_ID` set, the read role needs the two registry
read actions on both registries: tool records (`/catalog/tools`, the tool join
on gateways) are read from `PORTAL_REGISTRY_ID`, and agent governance records
(`/agents*`, `/registrations*`, the governance graph and everything derived
from them) from `PORTAL_AGENT_REGISTRY_ID`. Without it, one registry holds both.

With `PORTAL_DISCOVERY_REGISTRY_ID` set, the read role needs the same two
actions on that registry too. It is read for `/agents*`, `/mcp-servers*`,
`/governance-graph`, `/fleet/summary` and the export: its records name the
Runtimes and Gateways the organization-scoped auto-detection found.
`GetRegistryRecord` is called there only for a detected Runtime that no cell
reader also saw.

`cloudwatch:GetContextGraph` is the CloudWatch Omni Context Graph read (the
SDK client `cloudwatchomni` signs requests with the service name
`cloudwatch`). The action name was verified live with a session policy that
held only this action: the call succeeds, and it is denied without the action
or when the policy pins the action to another Region. A SigV4 call from a
principal of the same account needs no Omni access grant. The call is made
only for cells in the portal's own account, in the cell's `omniRegion`, and
asks for agent nodes only.

The function also needs its own log delivery permissions (the AWS managed
basic execution policy or an equivalent scoped to its log group). That is
infrastructure, not something the code calls.

`/catalog/golden-paths` and `/me/agents` need no action of their own. The
golden-path catalog is a file in the package, and no AWS call reads it. Both
endpoints read the inventory, so they need what `/agents` needs here and in
each cell (section 2). `/me/agents` also reads the Workload pipelines of the
listed agents' cells with the two CodePipeline actions above, which
`/agents/{id}/evals/runs` already uses, on the same pipeline ARNs: the
pipelines named by `pipelineName` in `PORTAL_CELLS`, and no other. A
pipeline the role may not read does not fail the list; its row carries the
error code.

Endpoints that call no AWS API: `/health`, `/users/me`, `/observability/settings`, `/catalog/models`.

## 1a. Organizations reads of the read role (only with an account several tenants share)

Three AWS Organizations reads, made with the read function's own role, and
only when `PORTAL_CELLS` names more than one tenant for one account and
Region. They say whether the tenant-tag guard (a service control policy of
the management stage) is attached to that account
(`portal_api/tenant_guard.py`, `portal_api/aws/organizations.py`). The answer
is reported and changes no authority.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `organizations:ListParents` | The shared accounts by id (`arn:aws:organizations::*:account/o-*/<account id>`) and organizational units (`arn:aws:organizations::*:ou/o-*/ou-*`). The management account id and the organization id in these ARNs are not known to the portal's stack | `/fleet/shared-accounts`, and `/agents/{id}/containment` and `/agents/{id}/evidence` for an agent in a shared account: the account's parents, up to the root |
| `organizations:ListPoliciesForTarget` | The shared accounts by id, organizational units and roots (`arn:aws:organizations::*:root/o-*/r-*`) | Same: the service control policies attached to the account and to each parent. The list holds only what is attached directly, which is why each parent is asked |
| `organizations:DescribePolicy` | Service control policies of the organization (`arn:aws:organizations::*:policy/o-*/service_control_policy/p-*`) | Same: the content of each of those policies |

- AWS Organizations serves these three reads to the management account of
  the organization and to a member account that is a delegated administrator
  for an AWS service, and to no other account whatever the role holds
  (documented for each operation). A portal whose account is neither reports
  every shared account as `unknown`, with that reason. Measured on a
  deployed portal (2026-12-01, the build of commit `a946825`) whose account
  is a delegated administrator for an AWS service and not the management
  account: all three reads worked under the read function's role.
- An AWS managed policy (`FullAWSAccess`) has no organization in its ARN and
  is not covered by the pattern above. The reader skips every policy the
  list marks as AWS managed, so it never asks for one.
- **The management account needs no further read.** A service control
  policy has no effect on the users and roles of the organization's
  management account, so the guard attached there guards nothing and the
  account is reported as `not_found`. Which account is the management
  account is taken from the ARN of each policy in the answer of
  `ListPoliciesForTarget`
  (`arn:aws:organizations::<management account>:policy/o-.../service_control_policy/p-...`).
  `organizations:DescribeOrganization` would say the same and is not
  called, so the role does not hold it.
- **What is looked for is not in this document.** The statements of the
  guard are a file the infrastructure package writes, which `build.sh`
  puts in the package (API README, "Accounts that several tenants share").
  The three reads are the same whatever statements it holds. Should the
  guard ever include a policy of another type (a resource control policy),
  the `Filter` of `ListPoliciesForTarget` and the policy type in the
  resource of `DescribePolicy` would both have to name it: the reader asks
  for service control policies only, and refuses a statements file that
  holds anything else.
- The client is made for the Region the organization's one endpoint is
  signed for (`us-east-1` in the `aws` partition).
- The reads are kept in the process for 15 minutes for each account, and an
  answer that the policies could not be read for one minute. At most seven
  levels are walked: the account, five levels of organizational units, the
  root.
- No other role of the portal holds an Organizations action, and without a
  shared account the read role holds none.

## 1b. Cost snapshot read of the read role (only with the cost feature)

One read, made with the read function's own role, and only when
`PORTAL_COST_TABLE` is set. It is all the read API does for billed cost
(`portal_api/aws/cost_store.py`): it reads what the cost collector stored.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `dynamodb:Query` | `arn:aws:dynamodb:REGION:PLATFORM:table/COST_TABLE`, with the condition `ForAllValues:StringLike` on `dynamodb:LeadingKeys` of `COST#*` | `/cost/summary`, `/cost/agents/{id}`: one request for the item of the last run, and one for the item of each account that run names and of each account whose cells say `cost`. What was read is kept in the process for `PORTAL_CACHE_TTL_SECONDS` |

- The read role holds no AWS Cost Explorer action and no AWS Budgets action,
  with or without the feature, and assumes no role for cost. Every request
  to the AWS Cost Explorer API is billed (AWS Cost Explorer pricing), and a
  signed-in person can send the portal as many requests as the edge lets
  through, so the request path is given no way to cause one.
- It cannot write the snapshot table: nothing a request does changes what
  the collector stored.
- Each request is for one item by its whole key (`pk`, and `sk` `LATEST`). No
  partition of that table holds more than one item, and nothing follows one.
- A read that fails, or an item that is not of the stored form, is a state
  of the answer (`snapshot_unreadable`, or the account's state), never an
  error answer, and is not kept.

## 1c. Release approval read of the read role (only with release approval)

Three reads of AWS CodePipeline, made with the read function's own role, and
only when `PORTAL_RELEASE_APPROVAL` is `true`
(`portal_api/aws/pipeline_state.py`). They say whether the production
approval of an agent's Workload pipeline waits, for which execution and
since when, what the evaluation gate of that execution ended with, and
which deployment actions of the execution succeeded before the approval.
When none waits, the first of them also says at which other manual
approval the pipeline is paused: no action and no resource was added for
that. While one waits, the third says whether the pipeline takes that
approval only with a release receipt. The answer then offers no approval
(REL-05).

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `codepipeline:GetPipelineState` | `arn:aws:codepipeline:REGION:PLATFORM:<pipelineName>` for each `pipelineName` in `PORTAL_CELLS` | `/agents/{id}/evals/runs`: the state of the stages of the pipeline the agent's cell names. One request, kept in the process for `PORTAL_CACHE_TTL_SECONDS`. It is made again, once, when a release decision is on record that is newer than what was kept |
| `codepipeline:ListActionExecutions` | Same pipeline ARNs. The read role holds this action already (section 1), with release approval and without, so nothing is added for it | `/agents/{id}/evals/runs`, only while an approval waits: the action executions of the execution that waits, asked for by execution (`filter.pipelineExecutionId`), at most 1000 of them. One list for a pipeline, kept like the state. From it: when the approval began to wait (`startTime` of the approval's own action execution; the state of a pipeline holds no time for an approval that still waits), the runs of the `EvaluationGate` action in a pipeline that has one, and the deployment actions that succeeded before the approval (the category and the provider of an action's type, the account of its role, and for an AWS CloudFormation action its mode and its stack's name). Before, the list was asked for only in a pipeline that has an `EvaluationGate` action |
| `codepipeline:GetPipeline` | Same pipeline ARNs. New with the rule REL-05: the read role did not hold it before | `/agents/{id}/evals/runs`, only while a production approval waits: the declaration of the pipeline. One request, kept like the state. One fact is taken from it: whether the stage `Prod` has an action named `CanaryDeploy` whose `EnvironmentVariables` name `CANARY_PIPELINE_EXECUTION_ID`. That is the managed runtime canary of a Workload pipeline, which takes the production approval only from the approver the pipeline names, with the release receipt as its summary. For such a pipeline, and for one whose declaration does not tell or could not be read, the answer offers no approval (`can_approve: false`, with the sentence of REL-05 in `approve_refusal`) and still offers the rejection |

- Without the variable none of the three requests is made, the read role
  needs neither `GetPipelineState` nor `GetPipeline`, and the answer says so
  (`release_approval.state: "not_active"`).
- AWS CodePipeline authorizes `ListActionExecutions` against the pipeline
  (Service Authorization Reference: resource type `pipeline`, no condition
  key but `aws:ResourceTag`). So the statement that holds it for the release
  evidence covers this read, on exactly the pipelines the cells name. A read
  role that was narrowed and no longer holds it loses nothing but the facts:
  the approval is still shown, `waiting_since` and `deployed_before` are
  `null`, `warnings` gives the error code, and the answer is not kept.
- The answer of `ListActionExecutions` holds no token of an approval. Of the
  settings of an action it holds, the read keeps the mode and the stack name
  of an AWS CloudFormation action and nothing else.
- The answer of `GetPipelineState` holds the token of an approval that waits.
  The read function drops it where it reads the answer
  (`pipeline_state.read`): it keeps nothing that holds a token and sends it
  to nobody, which `tests/test_readonly.py` and `tests/test_release_read.py`
  hold. The token is not a credential on its own: AWS CodePipeline asks for
  it together with `codepipeline:PutApprovalResult` on the approval action.
- The same answer holds a token for every other manual approval that waits
  in the pipeline. The read says where the pipeline is paused
  (`release_approval.state: "paused_elsewhere"`) from the stage and the
  action of such a step. That the step's latest run holds a token tells the
  read that it is an approval that waits. The token's value is not taken
  from the answer, so it is in nothing the read keeps, logs or sends.
- AWS CodePipeline authorizes `GetPipeline` against the pipeline as well
  (Service Authorization Reference, read 2026-12-04: resource type
  `pipeline`, access level Read, no condition key but `aws:ResourceTag`). So
  it is held on exactly the pipelines the cells name, in the statement that
  holds `GetPipelineState`, and only with the opt-in.
- The declaration holds more than the read takes from it: the role each
  action runs with, the artifact bucket and its key, and the settings of
  every action, among them the environment variables of the build actions
  in plain text. The read takes the one fact above
  (`release.declares_receipt`). It keeps nothing else of the answer, logs
  none of it and sends none of it. A pipeline whose build actions carry a
  secret in a plain-text environment variable shows it to every principal
  that may read the declaration, and with this action the read role is one
  of them.
- A read role that does not hold `GetPipeline` (a stack that was deployed
  before this read existed, or a role that was narrowed) loses the approval
  through the portal and nothing else: the approval is still shown with its
  evidence, `can_approve` is `false` with the sentence that says it is not
  known whether the pipeline asks for a receipt, `warnings` says that the
  declaration could not be read and gives the error code, the answer is
  not kept, and the rejection is still offered.
- The read role holds no `codepipeline:PutApprovalResult`, with release
  approval or without. The one function that answers an approval has a role
  of its own (section 15).
- The same request reads two partitions of the audit table with the
  `dynamodb:Query` of section 1: the release decisions of the agent's
  Workstream (`RELEASE#<tenant>/<agent id>`, its newest 50 events) and the
  approvals of the proposals of each Workstream the pipeline releases
  (`PROPOSALS#<tenant>/<agent id>`, back 30 days).
- A state that cannot be read is a state of the answer (`not_readable`, with
  the error code), never an error answer, and is not kept.

## 2. Cell reader role (each cell account)

Trust: the portal Lambda role only, with an external id condition when the
cell sets `externalId`. Session duration used by the code is 900 seconds.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `bedrock-agentcore:ListAgentRuntimes` | `*` (list operation) | `/agents*`, `/governance-graph`, `/principals/{id}`, `/observability/metrics`, `/mcp-servers/{id}/grants` |
| `bedrock-agentcore:GetAgentRuntime` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | Same as `ListAgentRuntimes` (creation time, the configured Tool Gateway URL, and the IAM role the Runtime runs as, which `/agents/{id}/tool-access` matches against the roles a gateway's policies name). Without it that endpoint cannot match a permit to the agent and says so |
| `bedrock-agentcore:GetResourcePolicy` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | Same as `ListAgentRuntimes` (whether the Runtime's resource policy holds the containment statement). Optional: without it `contained` reads as unknown |
| `bedrock-agentcore:ListAgentRuntimeVersions` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | `/agents/{id}/deployments` |
| `bedrock-agentcore:ListGateways` | `*` (list operation) | `/mcp-servers*`, `/agents*`, `/governance-graph`, `/principals/{id}`, `/observability/metrics` |
| `bedrock-agentcore:GetGateway` | `arn:aws:bedrock-agentcore:REGION:CELL:gateway/*` | Same as `ListGateways` (URL, authorizer type, policy engine configuration) |
| `bedrock-agentcore:ListGatewayTargets` | `arn:aws:bedrock-agentcore:REGION:CELL:gateway/*` | Same as `ListGateways` (tools) |
| `bedrock-agentcore:GetGatewayTarget` | `arn:aws:bedrock-agentcore:REGION:CELL:gateway/*` | Same as `ListGateways` (tool schemas) |
| `bedrock-agentcore:ListTagsForResource` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` and `arn:aws:bedrock-agentcore:REGION:CELL:gateway/*` | Same as `ListAgentRuntimes` and `ListGateways` (tenant, agent and environment tags). Optional: without it, tags read as empty. In an account several tenants share, the `tenant-id` tag also decides who reads a Runtime or a Tool Gateway while reads are scoped by tenant: without this action every one of them there is read only by a caller who holds every tenant of the account, and by the fleet readers |
| `bedrock-agentcore:ListPolicies` | `arn:aws:bedrock-agentcore:REGION:CELL:policy-engine/*` | `/mcp-servers/{id}/policies`, `/agents/{id}/tool-access`, `/agents/{id}/evidence` |
| `bedrock-agentcore:GetPolicy` | `arn:aws:bedrock-agentcore:REGION:CELL:policy-engine/*/policy/*` | Same as `ListPolicies` (only for a policy whose list entry holds no statement, neither under `cedar` nor under `policy`) |
| `cloudwatch:DescribeAlarms` | `arn:aws:cloudwatch:REGION:CELL:alarm:*` | `/fleet/health`; also every endpoint that returns agents with their risk (`/agents*`, `/agents/export`, `/fleet/summary`, `/governance-graph`), because the cell's health state is a risk fact |
| `cloudwatch:DescribeAlarmHistory` | `arn:aws:cloudwatch:REGION:CELL:alarm:<alarm name prefix>*` | Same as `DescribeAlarms` (only for alarms whose state changed in the last 24 hours) |
| `cloudwatch:GetMetricData` | `*` (no resource-level permissions) | `/agents/{id}/metrics`, `/observability/metrics`, `/mcp-servers/{id}/promotion-check` (the decision counts of the window); also every endpoint that returns agents (the `inactive` flag: one request per cell account covers all of its Runtimes) |
| `cloudwatch:ListMetrics` | `*` (no resource-level permissions) | `/mcp-servers/{id}/promotion-check`: which decision metrics the gateway's policy engine has published, and for which tools. Called only for a gateway whose policy engine is in `LOG_ONLY`. Without it the check answers `not_readable` and nothing else is affected |
| `logs:StartQuery` | `arn:aws:logs:REGION:CELL:log-group:aws/spans:*` | `/agents/{id}/traces`, `/agents/{id}/metrics`, `/observability/metrics` |
| `logs:GetQueryResults` | `*` (no resource-level permissions) | `/agents/{id}/traces`, `/agents/{id}/metrics`, `/observability/metrics` |

Notes for the policy author:

- `logs:StartQuery` starts a read-only CloudWatch Logs Insights query. It is
  the only action here whose name does not begin with List, Get or Describe.
- The alarm name prefix of a cell is `alarmNamePrefix` when set, otherwise
  `agenticai-<environment>-<tenantId>-<agentId>`.
- `cloudwatch:DescribeAlarms` is called with `AlarmNamePrefix`. Whether it can
  be narrowed below all alarms in the account and Region for a prefix call was
  not verified, so the table gives the account-wide alarm ARN.
- The IAM service prefix `agent-registry` is taken from the SDK signing name
  and the registry ARN format. Confirm it against the Service Authorization
  Reference when writing the policy.
- If the `aws/spans` log group is encrypted with a customer managed AWS KMS
  key, the reader role also needs decrypt permission on that key. The code does not
  call AWS KMS itself.
- `cloudwatch:ListMetrics` and `cloudwatch:GetMetricData` take `*` as their
  resource: the Amazon CloudWatch permissions reference gives no resource
  type for either. Both can be held to the cell's Region with an
  `aws:RequestedRegion` condition, as the reader stack does for
  `GetMetricData`. `ListMetrics` is the one action the promotion check adds:
  a reader role that was deployed before the check existed lacks it, and
  the check then answers `not_readable` with the error code until the cell
  redeploys its reader. The call names the namespace
  `AWS/Bedrock-AgentCore`, one of four metric names (`AllowDecisions`,
  `DenyDecisions`, `NoDeterminingPolicies`, `MismatchErrors`) and the
  dimension `PolicyEngine` with the id of the gateway's engine. It returns
  the names and dimension values of that engine's metrics, and no data
  point.
- `/agents/{id}/tool-access` needs no action of its own. It works from what
  `/agents*` and `/mcp-servers/{id}/policies` read: the gateway's targets
  and policy mode, the policies of its engine, and `roleArn` in the answer
  of `GetAgentRuntime`.
- The risk reason `RESOURCE_POLICY_PUBLIC` needs no action of its own
  either. It is worked out from the resource policy that
  `GetResourcePolicy` already reads for `contained`, in the same request,
  in every cell, and from the inbound authorizer in the answer of
  `GetAgentRuntime`. What a Runtime is deployed from, its network mode and
  its role come from `GetAgentRuntime` too. The other eight posture reasons
  need section 2a.

## 2a. Posture reads of the cell reader role (only in a cell that grants them)

A cell opts in on its fleet-reader stage, which attaches one more managed
policy to the reader role above, and says so in its entry of `PORTAL_CELLS`
(`"posture": true`). Without the entry the read function asks the cell for
none of this. With the entry and without the policy, each source answers
`not_readable` with the error code, and nothing else is affected. Every
action is a read: the portal enables no service and changes no finding.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `guardduty:ListDetectors` | `*` (no resource type); the cell's Region with `aws:RequestedRegion` | Every endpoint that returns agents with their risk, `/agents/{id}/posture`, `/fleet/posture`: whether the account has a detector |
| `guardduty:GetDetector` | `arn:aws:guardduty:REGION:CELL:detector/*` | Same: whether the detector is enabled, and whether its feature `AI_PROTECTION` is |
| `guardduty:ListFindings` | `*` (no resource type); the cell's Region with `aws:RequestedRegion` | Same: the ids of the unarchived findings of the last 30 days that can name a Runtime's role, most severe first. One request for the attack sequences, by their five finding types, then one for each 50 role names, for the findings whose identity is an assumed role with that name, each read to 200 ids. Where more match a list of role names than that, the roles that hold no more than 20 of what was listed are each listed once more on their own, so that the findings of one role never leave another's unread |
| `guardduty:GetFindings` | `*` (no resource type); the cell's Region with `aws:RequestedRegion` | Same: those findings, 50 to a request, each once. At most 20 are kept for one role, its most severe. An attack sequence is kept when an identity inside it is a Runtime's role |
| `guardduty:GetFindingsStatistics` | `*` (no resource type); the cell's Region with `aws:RequestedRegion` | Same: how many unarchived findings the account holds in the same window, whoever they name. Without it that one count is not known and the source stays readable |
| `securityhub:GetFindings` | `arn:aws:securityhub:REGION:CELL:hub/default` | Same: the active findings whose resource is a Runtime's ARN, 20 ARNs to a request and five pages of each. Where that is cut, each of those Runtimes is asked for on its own. With no Runtime, one request for one finding, which says whether the service is on |
| `inspector2:ListCoverage` | `*` (no resource type); the cell's Region with `aws:RequestedRegion` | Same, for a Runtime that is deployed from a container image in the cell's own registry: whether Amazon Inspector scans that image. One request for each distinct image, at most 20 images for the Runtimes of one tenant. The request names the cell account (`accountId`) |
| `inspector2:ListFindings` | `*` (no resource type); the cell's Region with `aws:RequestedRegion` | Same: the active critical and high findings of that image, at most 100, and one more request when there are more. The request names the cell account (`awsAccountId`) |
| `access-analyzer:ListAnalyzers` | `*` (no resource type); the cell's Region with `aws:RequestedRegion` | Same: whether an external access analyzer of the account or of the organization is active in this account and Region |
| `access-analyzer:ListFindings` | `arn:aws:access-analyzer:REGION:CELL:analyzer/*` | Same: that analyzer's active findings on IAM roles, at most ten pages of 100. Where the account holds more, the roles of the Runtimes are asked for by their ARNs, 20 to a request (the filter key `resource`). The code calls `ListFindingsV2`, which this action authorizes |
| `config:DescribeConfigurationRecorderStatus` | `*`; the cell's Region with `aws:RequestedRegion`. See the note on the recorder below | Same: whether AWS Config is recording |
| `config:GetComplianceDetailsByResource` | `*` (no resource type); the cell's Region with `aws:RequestedRegion` | `/agents/{id}/posture` and `/agents/{id}/evidence` only, and only where AWS Config is recording: the results of its rules for that one Runtime |

Notes for the policy author:

- **`ListFindingsV2` has no IAM action of its own.** The IAM Access Analyzer
  API reference says that `ListFindings` and `ListFindingsV2` both use
  `access-analyzer:ListFindings`. A policy that names
  `access-analyzer:ListFindingsV2` grants nothing.
- **What the grant exposes.** IAM cannot limit any of the five services to
  what they hold about one resource, so with this policy the reader role
  can read more than the code asks for. A cell owner decides on the opt-in
  with this in view:
  - **Amazon GuardDuty**: every finding of the detector in the cell's
    Region. Where the cell account is a GuardDuty administrator account,
    also the findings of its member accounts.
  - **AWS Security Hub CSPM**: `securityhub:GetFindings` on `hub/default`
    reads every finding the hub holds, of every integrated product, not
    only of Security Hub's own controls. Where the cell account is the
    administrator account, also the findings of its member accounts, and
    in the aggregation Region those of the linked Regions.
  - **Amazon Inspector**: the coverage and the findings of every resource
    of the account. Where the cell account is the delegated administrator,
    also those of its member accounts.
  - **IAM Access Analyzer**: `access-analyzer:ListFindings` on `analyzer/*`
    reads the findings of every analyzer of the account in the Region, of
    every type. An analyzer whose zone of trust is the organization, which
    only the management account or a delegated administrator can hold,
    reports on resources of every account of the organization.
  - **AWS Config**: `config:GetComplianceDetailsByResource` reads the rule
    results of any resource the account records, of any type.

  The code asks only for what names a Runtime's role, ARN, id or image, in
  the cell account, and returns of a finding its id, type, title, severity,
  status and time. The read function's role is the one that may assume the
  reader, unless the cell deployed its reader with
  `agenticai/portalProposalChecks=true`: the roles of the two proposal
  functions may then assume it as well (section 2c), and can use every read
  it holds, these two grants included. Each of those roles is a protected
  authority of the Platform account. Neither
  grant holds an action that reads the content of a data store, changes a
  finding or enables a service.
- **One Region.** Every statement is held to the cell's Region. GuardDuty
  is a Regional service: a finding about a Runtime's role whose credentials
  were used in another Region is in that Region's detector, which this
  grant does not reach and the portal does not read. Reading other Regions
  would widen the grant, and is not done.
- **The attack sequences need no action of their own.** They are listed
  with `guardduty:ListFindings` by their finding type and fetched with
  `guardduty:GetFindings`, as every other finding is: one more list request
  for an account and Region.
- **`GetFindingsStatistics` is called with `groupBy`.** The request
  parameter `findingStatisticTypes` is documented as deprecated.
- **One snapshot for an account and Region**, kept in the process for 300
  seconds: about nine requests for an account whose Runtimes are deployed
  from code, with every service on. It is read when the inventory is loaded,
  beside the Runtimes, and is not read again when a decision in the portal
  makes a request load the inventory afresh.
- **Where an action can be narrowed, and where it cannot.** The resources in
  the table follow the Service Authorization Reference (read on 2026-11-29).
  It names a resource type for three of the twelve actions:
  `guardduty:GetDetector` (`detector`, required), `securityhub:GetFindings`
  (`hub`) and `access-analyzer:ListFindings` (`Analyzer`, required). For the
  four other GuardDuty actions, the two Amazon Inspector actions,
  `access-analyzer:ListAnalyzers` and
  `config:GetComplianceDetailsByResource` it names none, so they take `*`
  and are held to the cell's Region. A statement that gives one of them a
  detector's ARN grants nothing. That the deployed role's calls are
  accepted with these resources is proven by the first call under it.
- **The recorder.** For `config:DescribeConfigurationRecorderStatus` the
  reference names the resource type `ConfigurationRecorder`. The portal asks
  without naming a recorder, and what AWS Config authorizes that request
  against in an account that has no recorder is not documented. That is the
  state the portal reports as "not enabled", so the read must not be
  refused there: the action takes `*` in the cell's Region, which reaches
  the same recorders as a pattern for the recorders of that account and
  Region would.
- `securityhub:GetFindings` is also the action of the newer `GetFindingsV2`
  operation, on the resource type `hubv2`. The portal does not call it and
  the statement names `hub/default` only.
- If Security Hub aggregates findings across Regions, a request in the
  aggregation Region also returns the matching findings of the linked
  Regions. The filter names each Runtime by its ARN, so nothing of another
  Runtime is returned.

## 2b. Data-access reads of the cell reader role (only in a cell that grants them)

A second opt-in of the same kind (`"dataAccess": true` in the cell's entry
of `PORTAL_CELLS`, one more managed policy on the reader role). The reads
are made when `/agents/{id}/data-access` or the evidence document is asked
for, for the one role the agent's Runtime names, and are kept in the process
for 900 seconds for each role. Nothing inside a store is read: no object, no
document, no memory event and no secret.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `iam:ListRolePolicies` | `arn:aws:iam::CELL:role/*`, or the roles a naming convention for Runtime roles covers | `/agents/{id}/data-access`, `/agents/{id}/evidence`: the names of the inline policies of the role the Runtime runs as |
| `iam:GetRolePolicy` | Same roles | Same: each of those documents |
| `iam:ListAttachedRolePolicies` | Same roles | Same: the managed policies attached to that role |
| `iam:GetPolicy` | `arn:aws:iam::CELL:policy/*` and `arn:aws:iam::aws:policy/*` | Same: the default version of each attached policy |
| `iam:GetPolicyVersion` | Same policies | Same: that version's document. At most 20 documents are read for a role |
| `bedrock-agentcore:GetMemory` | `arn:aws:bedrock-agentcore:REGION:CELL:memory/*` | Same: the settings of each AgentCore Memory the role's policies grant: whether it is encrypted with a customer managed key, its event expiry and the number of its strategies. At most 10. A Memory that the policies name by its family (`memory/<name>-*`), or reach with every Memory, is read when it is the one the registration names. A Memory that a registration names and the role is not granted is never asked for: the statement cannot hold the reader to one tenant's Memory resources, so the code does |
| `bedrock-agentcore:ListTagsForResource` | `arn:aws:bedrock-agentcore:REGION:CELL:memory/*` | Same: the classification tag of each of those Memory resources |
| `bedrock:GetGuardrail` | `arn:aws:bedrock:REGION:CELL:guardrail/*` | Same: the sensitive-information policy of each guardrail that a `bedrock:ApplyGuardrail` statement names by ARN (which types of personal data, and how many patterns). At most 5 |
| `bedrock:ListTagsForResource` | `arn:aws:bedrock:REGION:CELL:knowledge-base/*` | Same: the classification tag of each knowledge base the role's policies name. At most 25. Read through the Agents for Amazon Bedrock API (SDK client `bedrock-agent`), which this action authorizes |
| `s3:GetBucketTagging` | `arn:aws:s3:::*`, with `s3:ResourceAccount` equal to the cell account | Same: the classification tag of each bucket the role's policies name. At most 25. The request names the cell account as the expected bucket owner, so a bucket of another account is refused |

Notes for the policy author:

- **What the grant exposes.** IAM has no condition that limits a read to the
  roles that Amazon Bedrock AgentCore may assume. With `role/*` the reader
  can read the policies of every role of the cell account. The code reads
  only the role a Runtime names. A cell whose Runtime roles follow a naming
  convention can narrow the first three actions to it. The other reads
  reach the settings and tags of every Memory, guardrail, knowledge base
  and bucket of the cell account, and never what a store holds.
- **A knowledge base's tags are held by the Agents for Amazon Bedrock API.**
  Amazon Bedrock has two sets of tagging operations, and a resource is
  served by the one of the API that made it. The code calls
  `ListTagsForResource` of the SDK client `bedrock-agent` with
  `resourceArn`. The operation of the same name of the control plane
  (client `bedrock`, `resourceARN`) does not serve a knowledge base. The
  Service Authorization Reference lists one IAM action for both,
  `bedrock:ListTagsForResource`, with `knowledge-base` among its resource
  types, so the statement is the same. The reference also lists
  `bedrock:CallWithBearerToken` beside it: that is the permission to call
  with an Amazon Bedrock API key, which the reader, signing with its
  role's credentials, does not use and does not hold.
- **A Memory that is encrypted with a customer managed key** can refuse a
  reader that may not use the key. The read is then made once more with
  `view=without_decryption`. If that is refused too, the Memory reads as
  "its encryption was not read", and no finding is raised from it. Whether
  the reader needs `kms:Decrypt` for the first form was not measured.
- **The guardrail that is read is the working draft.** A statement names a
  guardrail by its ARN, which carries no version.
- A store in another account or Region than the Runtime is listed and not
  read. The answer says so.
- The classification tag is `PORTAL_DATA_CLASSIFICATION_TAG`
  (`data-classification` unless set).

## 2c. Proposal checks with the cell reader role (only in a cell that lets the two proposal functions in)

The two proposal functions (sections 16 and 17) check a proposed change
against what a Workstream runs. For that they assume the reader role of the
Workstream's cells, the role of section 2, and call a part of what it
holds. They are given no role of their own in a cell, and no action is
added to the reader role: the cell adds two principals to its trust.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `bedrock-agentcore:ListGateways` | `*` (list operation) | A change of the policy mode, and a change of tool subscriptions that removes a tool: the Tool Gateways in the account and Region of each cell of the Workstream |
| `bedrock-agentcore:GetGateway` | `arn:aws:bedrock-agentcore:REGION:CELL:gateway/*` | The same: each gateway's policy engine configuration, which holds its mode |
| `bedrock-agentcore:ListGatewayTargets` | `arn:aws:bedrock-agentcore:REGION:CELL:gateway/*` | The same: the targets of each gateway |
| `bedrock-agentcore:GetGatewayTarget` | `arn:aws:bedrock-agentcore:REGION:CELL:gateway/*` | The same: the tools each target serves |
| `bedrock-agentcore:ListTagsForResource` | `arn:aws:bedrock-agentcore:REGION:CELL:gateway/*` | The same: the `tenant-id` and `agent-id` tags, which say which gateways are the Workstream's. Not optional here: a gateway whose tags cannot be read stops the check |
| `cloudwatch:ListMetrics` | `*` (no resource-level permissions) | A promotion to `ENFORCE`: which decision metrics each gateway's policy engine has published (the promotion check, as in section 2) |
| `cloudwatch:GetMetricData` | `*` (no resource-level permissions) | The same: the decision counts of the window |

- **The opt-in is the cell's.** The cell's account deploys its fleet reader
  with `agenticai/portalProposalChecks=true`, which adds the proposer role
  and the change approver role to the reader's trust, with the same external
  id. The portal is then told so for the cells of that account
  (`proposalChecks` in `PORTAL_CELLS`), and only then is either function's
  role given `sts:AssumeRole` on that reader.
- **A cell that did not opt in is asked nothing.** The functions read
  `proposalChecks` before any request. A proposal that needs one of these
  reads in such a cell is refused with that reason (409), and no call is
  made, so nothing is refused in an account that granted nothing.
- **The reads are strict.** A gateway, a target or a gateway's tags that
  cannot be read stop the check (502): a gateway that was silently left out
  would read as one that is not there
  (`agentcore.list_gateways(..., strict=True)`).
- A proposal that only adds tools needs none of these: it is checked against
  the Platform Registry alone, with the function's own role.
- The session name of these reads is `portal-proposals`, so the cell's
  CloudTrail tells them from the read API's (`portal-reader`).

## 3. Registrar role (platform account)

Function `registrar_handler.handler`, `PORTAL_ACTION_ROLE=registrar`. Its `PORTAL_REGISTRY_ID` is the
registry that holds the agent records (the agent registry when there are two).

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `agent-registry:ListRegistryRecords` | `arn:aws:agent-registry:REGION:PLATFORM:registry/<PORTAL_REGISTRY_ID>` | `POST /registrations` (the registry does not enforce unique record names, so the function looks for an existing record of the same name) |
| `agent-registry:GetRegistryRecord` | `arn:aws:agent-registry:REGION:PLATFORM:registry/<PORTAL_REGISTRY_ID>/record/*` | Every registrar route (current record, and waiting for CREATING or UPDATING to settle) |
| `agent-registry:CreateRegistryRecord` | The registry ARN | `POST /registrations` |
| `agent-registry:UpdateRegistryRecord` | The registry's record ARNs | `PUT /registrations/{record_id}` |
| `agent-registry:SubmitRegistryRecordForApproval` | The registry's record ARNs | `POST /registrations/{record_id}/submit` |
| `agent-registry:DeleteRegistryRecord` | The registry's record ARNs | `DELETE /registrations/{record_id}` |
| `dynamodb:PutItem` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE` | Every registrar route (audit events) |

The registrar code does not call `Query` on the audit table. Granting it is
harmless but not needed.

## 4. Approver role (platform account)

Function `approver_handler.handler`, `PORTAL_ACTION_ROLE=approver`. Its `PORTAL_REGISTRY_ID` is the
registry that holds the agent records.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `agent-registry:GetRegistryRecord` | The registry's record ARNs | `POST /registrations/{record_id}/approve`, `POST /registrations/{record_id}/reject`, `POST /registrations/{record_id}/retire`, `POST /registrations/{record_id}/review` |
| `agent-registry:UpdateRegistryRecordStatus` | The registry's record ARNs | Approve, reject and retire. Review does not call it: it changes no record |
| `dynamodb:Query` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE` | Approve, reject and review (who submitted the record, and for a review when it was last attested; strongly consistent read). Retire does not query |
| `dynamodb:PutItem` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE` | All four routes (audit events). A review and every approval also write the record's latest attestation: the one item `REVIEWS` / `RECORD#<record id>` |

Neither action role has `dynamodb:UpdateItem` or `dynamodb:DeleteItem`, and the
code writes every event, mark and claim with the condition
`attribute_not_exists(pk)`, so an audit event can be added but never changed
or removed through the API. One item is not an event and is the only one a
later `PutItem` may replace: the latest review attestation of a record
(`pk = REVIEWS`, `sk = RECORD#<record id>`), which the approver function
writes with the condition `attribute_not_exists(#at) OR #at < :at`, so that
only an attestation that was attested later takes its place. The attestation
itself stays in the record's history, as the result event that names it. IAM
cannot tell the two conditions apart: `dynamodb:PutItem` allows both, and
which one a write carries is the code's (`portal_api/actions/audit_writer.py`,
the only module that writes to the table). The approver role
cannot create, update or delete a record; the registrar role cannot set a
record's status.

## 5. Containment function role (platform account)

Function `containment_handler.handler`, `PORTAL_ACTION_ROLE=containment`.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `sts:AssumeRole` | The `containmentRoleArn` of each cell that opts in (exact role ARNs) | Both containment routes. Everything in the cell is done with that role |
| `agent-registry:GetRegistryRecord` | The records of the registry that holds the agent records (this function's `PORTAL_REGISTRY_ID`) | Both routes, for a registered agent: its Runtime ARN is read from its record, never taken from the request. The record plays no part in deciding the tenant |
| `dynamodb:Query` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE` | Both routes (who contained the agent, for the two-person rule; strongly consistent read) |
| `dynamodb:PutItem` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE` | Both routes (audit events, and the mark that records a refused release once) |
| `sqs:SendMessage` | The ARN of the sweep queue (the queue named in `PORTAL_SWEEP_QUEUE_URL`) | Contain, when a sweep queue is configured: the messages for the background sweeps. Not needed when the variable is unset |

This role can read a record of that one registry and nothing more of it: it
cannot list records, cannot change any record's content or status, cannot
assume a cell's reader role or sweep role, and has no `bedrock-agentcore`
permission of its own. On the sweep queue it sends and does nothing else: it
cannot receive, delete or purge a message. Of the audit table it writes
under `CONTAINMENT#*` and reads `CONTAINMENT#*` and `SWEEP#*` (the sweeps a
history is merged from); it cannot write under `SWEEP#*`.

## 6. Cell containment role (each cell that opts in)

Trust: the containment function's role only, with the cell's external id.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `bedrock-agentcore:GetResourcePolicy` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | Contain and release (read before the change, and again to verify) |
| `bedrock-agentcore:PutResourcePolicy` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | Contain (add the deny statement); release when other statements remain |
| `bedrock-agentcore:DeleteResourcePolicy` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | Release, only when the containment statement was the policy's only statement |
| `bedrock-agentcore:StopRuntimeSession` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | Contain (stop the Runtime's recent sessions) |
| `bedrock-agentcore:ListAgentRuntimeEndpoints` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | Contain (the Runtime's endpoint names, to find its session log groups). Without it only the DEFAULT endpoint is checked |
| `bedrock-agentcore:ListTagsForResource` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | Contain and release, only in an account and Region that host cells of more than one tenant: the Runtime's own `tenant-id` tag says which tenant it belongs to. Not called where there is one tenant. Without it the tenant of a Runtime in a shared account cannot be determined, and only the `platform` role can act |
| `logs:DescribeLogStreams` | `arn:aws:logs:REGION:CELL:log-group:/aws/bedrock-agentcore/runtimes/*` | Contain (find the Runtime's recent session ids in the names of its session log streams) |
| `logs:StartQuery` (only with the spans option) | `arn:aws:logs:REGION:CELL:log-group:aws/spans:*` | Contain, when the cell sets `containmentSpans` (find session ids in the Runtime's spans) |
| `logs:GetQueryResults` (only with the spans option) | `*` (no resource-level permissions) | Same query |

`bedrock-agentcore:ListSessions` is not used and should not be granted for
this purpose: it lists the sessions of a Memory resource
(`/memories/{memoryId}/actor/{actorId}/sessions`), not of a Runtime. No API
lists a Runtime's sessions, so the session ids come from the names of its
session log streams, `runtime-logs-<session id>` in
`/aws/bedrock-agentcore/runtimes/<runtime id>-<endpoint>` (an agent that
writes output has them). If they cannot be read, containment still works
(invocation is denied) and the response says that running sessions could not
be listed.

By default the role reads stream names only. It has no permission to read a
log event (`logs:GetLogEvents`, `logs:FilterLogEvents`) and none to run a
query, and the code calls neither. It cannot invoke the Runtime or read its
configuration. It can read a Runtime's tags, and reads one of them: the
`tenant-id` tag, which the cell's pipeline sets.

**The spans option widens the role.** A cell that sets `containmentSpans`
also grants `logs:StartQuery` on its spans log group. IAM cannot restrict
which query is run, so with that option the role can read span content
(which can include prompts and tool output), not only session ids. Leave it
off unless a cell runs instrumented agents that write no output.

**What `PutResourcePolicy` means.** IAM cannot restrict the content of the
policy that is written. The code writes one deny statement and keeps every
other statement, but the permission itself would let whoever controls the
containment function write any resource policy on a Runtime of an opted-in
cell, including one that grants invocation to another account. The controls
are: the role is assumable only by the containment function's role with the
cell's external id; that function's code and role are protected authorities
of the Platform account; and every change is a CloudTrail management event
in the cell account, which the cell can alarm on (any `PutResourcePolicy` by
this role whose statement Sid is not `AgenticAIPortalContainment`).

## 7. Sweeper function (platform account) and the cell sweep role

Function `sweep_handler.handler`, `PORTAL_ACTION_ROLE=sweeper`. It is invoked
by the sweep queue through an event source mapping and serves no route. The
mapping must hand it one message at a time (batch size 1): the function runs
an invocation that holds exactly one record and nothing of any other.

It runs under a role of its own, which is not the containment function's,
and in a cell it assumes a role of its own, which is not the cell's
containment role. The sweeper parses input that anyone who can reach the
queue or the function chose, so these two roles hold only what a sweep does.
The roles are the limit, not the sweeper's code.

### The sweeper function role (platform account)

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `sts:AssumeRole` | The `sweepRoleArn` of each cell that opts in to containment (exact role ARNs). No `containmentRoleArn` | Every sweep. Everything in the cell is done with that role |
| `dynamodb:Query` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE`, leading keys `CONTAINMENT#*` and `SWEEP#*` | The Runtime's containment history back to the contain a message names, the sweeps recorded since, and a look at a claim that was refused (strongly consistent reads) |
| `dynamodb:PutItem` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE`, leading key `SWEEP#*` only | The claim of a sweep, then its one audit event |
| `sqs:ReceiveMessage` | The ARN of the sweep queue | The Lambda service reads the queue with the function's role, not the code |
| `sqs:DeleteMessage` | The ARN of the sweep queue | Same: a message that was handled is deleted |
| `sqs:GetQueueAttributes` | The ARN of the sweep queue | Same: the event source mapping |

It holds no `sqs:SendMessage`, so it cannot schedule a sweep; no
`agent-registry` action, so it reads no record; and no `dynamodb:PutItem`
under `CONTAINMENT#*`, so it cannot write into the partition that says who
holds a containment (see "The audit table, by partition key").

### The cell sweep role (each cell that opts in to containment)

Trust: the sweeper function's role only, with the cell's external id. The
cell's containment stage deploys it beside the containment role (section 6),
whose trust is unchanged: the containment function's role only.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `bedrock-agentcore:GetResourcePolicy` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | Every sweep: only a Runtime that the portal's statement contains at that moment is swept, and the policy is read again every half minute while sessions are stopped |
| `bedrock-agentcore:StopRuntimeSession` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | Stop each session |
| `bedrock-agentcore:ListAgentRuntimeEndpoints` | `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` | The Runtime's endpoint names, to find its session log groups |
| `logs:DescribeLogStreams` | `arn:aws:logs:REGION:CELL:log-group:/aws/bedrock-agentcore/runtimes/*` | The names of the Runtime's session log streams |
| `logs:StartQuery` (only with the spans option) | `arn:aws:logs:REGION:CELL:log-group:aws/spans:*` | Session ids in the Runtime's spans, when the cell sets `containmentSpans` |
| `logs:GetQueryResults` (only with the spans option) | `*` (no resource-level permissions) | Same query |

It holds no `bedrock-agentcore:PutResourcePolicy`, no
`bedrock-agentcore:DeleteResourcePolicy` and no
`bedrock-agentcore:ListTagsForResource`. The list is `SWEEP_ACTIONS` and
`SWEEP_SPANS_ACTIONS` in `portal_api/actions/sweeper.py`.

**The sweeper cannot write or delete a resource policy, whatever its code
does.** Its own role may assume a cell's sweep role and no other role, and
that role has no statement that writes or deletes a resource policy. The
code agrees (it calls none of `PutResourcePolicy`, `DeleteResourcePolicy` or
`GetRegistryRecord`; `tests/test_readonly.py` checks that), but the limit no
longer rests on the code.

**The session policy is a second layer.** The sweeper still assumes the role
with a session policy (`session_policy` in `portal_api/actions/sweeper.py`),
and a session can do only what both the role and that policy allow:

| The session policy allows | In which cells |
| --- | --- |
| `bedrock-agentcore:GetResourcePolicy`, `bedrock-agentcore:StopRuntimeSession`, `bedrock-agentcore:ListAgentRuntimeEndpoints`, `logs:DescribeLogStreams` | every cell |
| `logs:StartQuery`, `logs:GetQueryResults` | a cell with the spans option |

That is the list the role itself allows, so the document takes nothing away
from a role that is as it should be. It holds a sweep role that was given
more by mistake to a sweep's actions. Its `Resource` is `*` because the
role's own policy already names the resources.

**A cell that has not deployed the sweep role yet.** A cell that deployed
containment before the sweeper had a role of its own has no sweep role until
its containment stage is deployed again. The sweeper never uses the cell's
containment role instead (its own role may not assume it). Until then,
contain and release work in that cell as before, and each background sweep
stops nothing and leaves one event with outcome `failed` and the reason
"Background sweep N stopped nothing: the cell has not deployed the sweep
role; redeploy the agent-factory-portal-containment stage in the cell account
(AssumeRole answered AccessDenied)." The containment view then says that a
sweep failed and that containing again is the remedy
(`CONTAINMENT_CONTRACT.md`). Deploy the cells first, then the portal.

Of the audit table the sweeper uses three things: the Runtime's containment
history read back to the contain a message names (`dynamodb:Query` on
`CONTAINMENT#<Runtime ARN>` and on `SWEEP#<Runtime ARN>`), the claim of the
sweep, and the sweep's one event (both `dynamodb:PutItem` under
`SWEEP#<Runtime ARN>`, with the condition that the item does not exist).

A queue encrypted with the key that Amazon SQS manages needs nothing more. A
queue encrypted with a customer managed AWS KMS key needs, on that key,
`kms:GenerateDataKey` and `kms:Decrypt` for the containment function's role
(to send) and `kms:Decrypt` for the sweeper function's role (to receive).

The message is input, not authority. It names a Runtime; the sweeper finds
the cell, the role and the external id in its own configuration, accepts the
Runtime's ARN only as the portal builds it for that cell, and stops sessions
only when the Runtime's policy holds the portal's statement at that moment.
Nor does the message prove that a contain sent it. The sweeper reads the
Runtime's history and runs a sweep only when a contain with the message's
request id is on record and scheduled sweeps, when the sweep is due and has
not left its event, and when no later containment has taken that contain's
place; it claims the sweep with a conditional write before it does anything
in the cell. Whoever can invoke the sweeper can therefore cause at most a
sweep that a contain scheduled, at the time it is due, and its one event: no
other sweep number is admitted than those the contain's result lists. A
message that is not valid, or whose sweep is not run, leaves nothing in the
table.

**Who can invoke the sweeper, and who can take a sweep away.** The queue
invokes it, and so can any principal of the Platform account that holds
`lambda:InvokeFunction` on it: nothing in the function restricts its
callers, which is why it trusts nothing in the event. A principal with
other rights on the queue could do the opposite and remove sweeps that are
waiting, by purging the queue or by receiving and deleting messages. A
message that waits longer than the queue keeps it is dropped without
reaching the dead-letter queue.

**As the construct deploys it.** The queue carries a resource policy of
three Deny statements. `OnlyTheContainmentFunctionSends` denies
`sqs:SendMessage` to every principal whose `aws:PrincipalArn` is not the
containment function's role. `OnlyTheSweeperTakesMessages` denies
`sqs:ReceiveMessage`, `sqs:DeleteMessage` and `sqs:ChangeMessageVisibility`
to every principal whose `aws:PrincipalArn` is neither the sweeper
function's role (the role the Lambda service reads the queue with) nor the
containment function's role. The containment function's role is left out of
that statement so that an upgrade has no moment in which the role that still
reads the queue is denied; the statement gives it nothing, because a Deny
that leaves a role out allows nothing, and that role's own policy allows
`sqs:SendMessage` and no other queue action. `NobodyPurges` denies
`sqs:PurgeQueue` to every principal, the two functions included. So an
administrator of the Platform account can neither put a message on the
queue nor take one off it, the containment function cannot take away a sweep
it scheduled (through its own role's policy, not through the queue's), and
the sweeper cannot schedule one. The statements cover the
queue's messages, not the queue itself: a principal that may change the
queue's attributes or delete the queue can still make scheduled sweeps
disappear. Two alarms notice sweeps that are not being run:
one on the dead-letter queue, one on the age of the oldest message (one
hour). That is a second layer, not a replacement: the sweeper validates
every message as described above, whoever sent it.

### The audit table, by partition key

Each function reads and writes only its own part of the audit table. The
keys below are exact; a policy that narrows the table actions with a
`dynamodb:LeadingKeys` condition can use the patterns in the last column,
and the construct does so for the action roles and the sweeper. IAM looks at
the partition key and not at the sort key. That is why the sweeper has a
partition of its own: within one partition IAM could not keep it from
writing an item in the range that says who holds a containment.

The sort key of an event begins with `EVENT#`. In a Runtime's partition
(`CONTAINMENT#<Runtime ARN>`) there is a second range, `OTHER#`, for the
events that cannot change who holds a containment (a sweep, a refusal, a
contain of a Runtime that is already contained and held, a release of one
that is not contained, an attempt that could not read the policy); an event
is written into one of the two and never into both, and a release reads the
first alone.

The sweeper writes into a partition of its own, `SWEEP#<Runtime ARN>`: the
one event of each sweep, with a sort key that begins with `OTHER#`, and its
claim. A view, the check before a contain and the sweeper read the sweeps
from there and merge them into the Runtime's history by time. They take
sweep events from that partition and nothing else: an item there that says
`contain` or `release` is not read as one. The read that settles who holds a
containment, which the release rule uses, reads `CONTAINMENT#<Runtime ARN>`
/ `EVENT#` and never looks at `SWEEP#`. So the sweeper cannot write a
contain or a release that the release rule honours. It can still write a
false sweep event, which is its own kind: a false quiet time, never a
changed holder. An item it writes there that is not a complete event (a
missing field, a sweep number that is no number) is skipped and counted in
the log, and breaks no read.

Sweep events written before the sweeper had a partition of its own lie in
the Runtime's partition; they stay there, and nothing is migrated. IAM
cannot keep the containment function's role from writing one more there:
it may write under `CONTAINMENT#*`, and a condition can look at the
partition key and at attribute names, not at the value that makes an item a
sweep event. So the readers decide which of them count
(`CONTAINMENT_CONTRACT.md`, "Sweep events from before the sweeper's own
partition"):

- the sweeper reads none of them, so nothing that role writes can keep a
  scheduled sweep from running;
- a view and the check before a contain read one only when it is dated
  before the oldest sweep event that the same read took from
  `SWEEP#<Runtime ARN>`.

What is left: the containment function's role can still write a sweep event
that a view shows, dated before the sweeper's first event for that Runtime
(any time at all for a Runtime the sweeper has not written for yet). That
is a false sweep count or quiet time on a view, never a changed holder and
never a sweep that does not run. The role gains nothing by it: it already
writes the events that name the holder, and the Runtime's policy.

Four kinds of item are not events, and no read of a history returns them:

- The latest review attestation of a record: `RECORD#<record id>` in the
  partition `REVIEWS`. One item for a record, and the only item of the table
  that a later write may replace (by an attestation that was attested
  later). A table that holds attestations from before that has them under
  `EVENT#<UTC timestamp>#<record id>` in the same partition; nothing writes
  those any more and the read API still reads them.
- The sweeper's claim of a sweep: `SWEEP#<request id>#<sweep number>`, in the
  sweeper's partition for the Runtime (`SWEEP#<Runtime ARN>`). A claim
  written before that change lies in the Runtime's own partition and is not
  looked for any more, so a sweep that was running at the moment of the
  upgrade can run once more; its stops are idempotent.
- The mark that a refusal, or an answer that nothing was changed, is on
  record for one person and one state of a record: `ONCE#<hash>`, in the
  record's own partition (or, for a refused create, in the partition of the
  record's name). The registrar and the approver function write it with
  `PutItem` and the usual condition, before the event; neither reads it.
  The containment function writes the same kind of mark in the Runtime's
  own partition, for a refused release: once for each person, rule and
  containment.
- The four items a change proposal is made of, each written once under a
  sort key of its own prefix and the proposal's serial: `MADE#<serial>` (the
  proposal as it was made) and `WITHDRAWN#<serial>` (the claim of its
  withdrawal) in `PROPOSAL-REQUESTS#<tenant>/<agent id>`, which only the
  proposer function writes; `VERDICT#<serial>` (the claim of a decision,
  with the change descriptor of an approval) and `STANDS#<serial>` (the
  confirmation that the decision stands) in `PROPOSALS#<tenant>/<agent id>`,
  which only the change approver function writes. What a proposal is at any
  moment is read from these four by their keys
  ([PROPOSALS_CONTRACT.md](PROPOSALS_CONTRACT.md), "How a proposal is
  settled"). The two functions also write the mark `ONCE#<hash>` there, for
  a refusal of a person who has a part.

| Function (role) | Writes (`PutItem`) | Reads (`Query`) | Leading keys |
| --- | --- | --- | --- |
| Read API (read role) | nothing | `RECORD#<record id>`, `RECORD#NAME#<record name>`, `CONTAINMENT#<Runtime ARN>`, `SWEEP#<Runtime ARN>`, `REVIEWS`; with release approval also `RELEASE#<tenant>/<agent id>` and `PROPOSALS#<tenant>/<agent id>`; with change proposals also `PROPOSAL-REQUESTS#<tenant>/<agent id>` and `PROPOSALS#<tenant>/<agent id>` | `RECORD#*`, `CONTAINMENT#*`, `SWEEP#*`, `REVIEWS`; with release approval also `RELEASE#*`, `PROPOSALS#*`; with change proposals also `PROPOSAL-REQUESTS#*`, `PROPOSALS#*` |
| Registrar (registrar role) | `RECORD#<record id>`, `RECORD#NAME#<record name>` | nothing | `RECORD#*` |
| Approver (approver role) | `RECORD#<record id>`, `REVIEWS` | `RECORD#<record id>` | `RECORD#*`, `REVIEWS` |
| Containment (containment function role) | `CONTAINMENT#<Runtime ARN>`: events in either range, and marks | `CONTAINMENT#<Runtime ARN>`, `SWEEP#<Runtime ARN>` | write `CONTAINMENT#*`; read `CONTAINMENT#*`, `SWEEP#*` |
| Sweeper (sweeper function role) | `SWEEP#<Runtime ARN>`: one claim and one event for each sweep | `CONTAINMENT#<Runtime ARN>`, `SWEEP#<Runtime ARN>` | write `SWEEP#*`; read `CONTAINMENT#*`, `SWEEP#*` |
| Release approver (release approver role) | `RELEASE#<tenant>/<agent id>`: events and marks | `PROPOSALS#<tenant>/<agent id>` | write `RELEASE#*`; read `PROPOSALS#*` |
| Proposer (proposer role) | `PROPOSAL-REQUESTS#<tenant>/<agent id>`: a proposal, the claim of its withdrawal, their events, and marks | `PROPOSAL-REQUESTS#<tenant>/<agent id>`, `PROPOSALS#<tenant>/<agent id>` | write `PROPOSAL-REQUESTS#*`; read `PROPOSAL-REQUESTS#*`, `PROPOSALS#*` |
| Change approver (change approver role) | `PROPOSALS#<tenant>/<agent id>`: the claim of a decision, its confirmation, their events, and marks | `PROPOSAL-REQUESTS#<tenant>/<agent id>`, `PROPOSALS#<tenant>/<agent id>` | write `PROPOSALS#*`; read `PROPOSAL-REQUESTS#*`, `PROPOSALS#*` |

- The registrar writes under `RECORD#NAME#<record name>` what is decided
  before a record has an id: the intent of a create, and the refusal of a
  create whose name is taken. `RECORD#*` covers both forms.
- The approver reads a record's own history to find its submitter (approve,
  reject and review) and its latest review (review). It never reads `REVIEWS`.
- The registrar role does not need `REVIEWS`. Without the condition it could
  write an attestation there, which only the approver may.
- The Runtime ARN in a key is always the one the function built from the
  cell's configuration (`portal_api/arns.py`), never one a caller wrote.
- The tenant and the agent id in a `RELEASE#` or `PROPOSALS#` key are those
  of a configured cell (`PORTAL_CELLS`), never a registration's and never as
  a caller spelled them. The release approver cannot write a proposal, a
  registration's history or a containment: a release decision it records can
  therefore not be taken for one of those, and none of those functions can
  write a release decision.
- What a person proposed and what a second person decided are two
  partitions, because IAM can tell partitions apart and not the items of
  one. The proposer function cannot write an approval, and the change
  approver function cannot write a proposal: an approved proposal with its
  descriptor needs both functions. The release approver reads the
  decisions (`PROPOSALS#*`) and can write neither.
- In both partitions of a Workstream's proposals the events of what was
  done lie under `EVENT#` and the refusals under `OTHER#`. The read the
  release approver makes of the decisions is of `EVENT#` alone, so it does
  not grow with refusals.
- No function reads a partition to its end: every read is bounded
  (`portal_api/aws/audit.py`).

## 8. Retire, review and the evidence document: no new action

Retiring a registration, attesting its review and the evidence document need
no IAM action beyond the tables above, and no new role. Which role runs which
call:

| Call | Role | Action it uses (already listed) |
| --- | --- | --- |
| Retire: read the record, set its status to `DEPRECATED`, read it back | approver role | agent-registry GetRegistryRecord and UpdateRegistryRecordStatus |
| Retire and review: write the intent and result events | approver role | dynamodb PutItem |
| Review, and every approval: write the record's latest attestation (partition key `REVIEWS`, one item for a record) | approver role | dynamodb PutItem |
| Review: read the record to see that it is approved | approver role | agent-registry GetRegistryRecord |
| Refuse a change to a retired record (update, submit) | registrar role | agent-registry GetRegistryRecord, dynamodb PutItem |
| Read the latest attestation of every record for the inventory (partition key `REVIEWS`, two queries) | read role | dynamodb Query |
| Evidence: the registration's events and the containment events | read role | dynamodb Query |
| Evidence: the Runtime's containment state | cell reader role | bedrock-agentcore GetResourcePolicy |
| Evidence: the policies of the agent's Tool Gateways (hashed, never returned) | cell reader role | bedrock-agentcore ListPolicies and GetPolicy |
| Evidence: the latest pipeline execution | read role | codepipeline ListPipelineExecutions and ListActionExecutions |

A review never calls `UpdateRegistryRecord` or `UpdateRegistryRecordStatus`,
and the approver role still cannot create, update or delete a record.

One thing to check in the table policy: the attestations live under the
partition key `REVIEWS` of the audit table. A policy that grants the actions
on the table ARN, as the tables above describe, covers it. A policy that
narrows them with a `dynamodb:LeadingKeys` condition must allow `REVIEWS` for
the read role's query and the approver role's write.

## 9. Token verification and the reference rule: no action

- **Token verification.** The read API and the registrar, approver and
  containment functions
  verify the caller's bearer token themselves. That needs no IAM action. It
  needs outbound HTTPS from the function to the token issuer's key set, read
  once per execution environment and then cached (README, "Identity"). Keys
  fetched more than 48 hours ago are not used, so a function that cannot
  reach the issuer for that long answers 503 until it can. The read function
  needs that way out as well now, and the token variables
  (`PORTAL_JWT_ISSUER`, `PORTAL_JWT_AUDIENCE`, and `PORTAL_JWKS_URL` for
  Entra): without them it answers 500 on every data endpoint.
- **The reference rule (`REG-13-N`).** The registrar and approver functions
  read `PORTAL_CELLS` to know which tenant runs where. They make no call for
  it and assume no role in a cell.
- **The tenant in a shared account.** The one new action of this set is
  `bedrock-agentcore:ListTagsForResource` on the cell's containment role
  (section 6).

- **The read scope.** Scoping reads by tenant adds no AWS operation, no role
  and no resource. It narrows, in the read function, what was already read:
  the inventory is still loaded for the fleet with the read role and the cell
  reader roles, and the Runtime and Tool Gateway tags it decides by are
  already read by the cell reader (`bedrock-agentcore:ListTagsForResource`,
  section 2). The read function gains one environment variable
  (`PORTAL_READ_SCOPE`) and is given `PORTAL_GROUP_TENANT_MAP` whether or not
  the action functions are deployed. For a Tool Gateway shown as a reference
  the cell reader's `ListPolicies` and `GetPolicy` are not called. The one
  thing that changes in effect is in section 2: in an account several
  tenants share, the cell reader's `ListTagsForResource` now also decides
  who reads.
- **A tag in more than one spelling.** A Runtime or Tool Gateway whose tags
  hold the `tenant-id` key in more than one spelling names no tenant
  (README, "Read scope"). That adds no AWS operation, no role and no
  resource either: the rule is applied to the tags that
  `bedrock-agentcore:ListTagsForResource` already returns to the cell
  reader (sections 2 and 2c) and to the cell's containment role
  (section 6).

## 10. Notes on the action set

**Tag reads in the cell reader role:** `bedrock-agentcore:ListTagsForResource`
on `arn:aws:bedrock-agentcore:REGION:CELL:runtime/*` and
`arn:aws:bedrock-agentcore:REGION:CELL:gateway/*`. A cell that grants the
data-access reads adds `arn:aws:bedrock-agentcore:REGION:CELL:memory/*`
(section 2b).

The code tolerates its absence (the call fails, a warning is logged, tags read
as empty), but then nothing can be matched to a cell by its tenant, agent and
environment tags. The effect: discovered agents and gateways have no tenant or
environment of their own, a discovered runtime gets no release evidence and no
tag-derived gateway link. Registered agents are unaffected, because their
identity comes from the registry record.

Actions considered for these roles that this code does not call (not needed
for milestone 1):

- Portal role: agent-registry GetRegistry; codepipeline GetPipelineExecution.
  `GetPipelineState` and `GetPipeline` are called only with release approval
  (section 1c).
- Cell reader role: bedrock-agentcore ListAgentRuntimeEndpoints,
  GetPolicyEngine, ListPolicyEngines, ListMemories; logs StopQuery and
  DescribeLogGroups. `GetMemory` is called only in a cell that grants the
  data-access reads (section 2b).

Evidence for the action names:

- The operations called are the SDK operations `ListPolicies` and `GetPolicy`
  on the `bedrock-agentcore-control` client (botocore 1.43.127). The SDK also
  has separate `ListPolicySummaries` and `GetPolicySummary` operations; this
  code does not call them. Both `ListPolicies` and `GetPolicy` were called
  successfully against a live policy engine with an administrator profile,
  which confirms the operations and their response shape but not the IAM
  action names. The names above assume the usual one-to-one mapping from API
  operation to IAM action.
- The registry client's SDK signing name is `agent-registry` and registry ARNs
  are `arn:aws:agent-registry:...`, which is why the prefix is written as
  `agent-registry`. The same caveat applies: it was exercised only with an
  administrator profile.
- The policy engine the code reads is the one named in the gateway's
  `policyEngineConfiguration.arn` from `GetGateway`, so neither
  `ListPolicyEngines` nor `GetPolicyEngine` is needed.
- The platform account's own runtimes and gateways are read only through a
  reader role, when the platform account is listed in `PORTAL_CELLS`. The
  portal role makes no `bedrock-agentcore` call.

## 11. Gateway authorizer role (platform account)

The gateway authorizer (`authorizer_handler.handler`,
`portal_api/identity/gateway_authorizer.py`) is invoked by Amazon API Gateway
before a route's budget is counted and before a function runs. Its role
holds one action besides writing its own log:

| Action | Resource | Used for |
| --- | --- | --- |
| `secretsmanager:GetSecretValue` | The exact ARNs listed in `PORTAL_ORIGIN_SECRET_ARNS` and no other (`arn:aws:secretsmanager:REGION:PLATFORM:secret:agenticai-portal-ENV/origin-verify/g<generation>-<suffix>`), one per accepted generation | Reading each accepted generation of the origin secret, once per execution environment. The function compares the origin header with them, and makes the caller keys from them |

What it does not hold, on purpose:

- No `secretsmanager:BatchGetSecretValue`, `ListSecrets` or
  `DescribeSecret`: the function is told the ARNs and reads each one. A
  batch read would need a permission that cannot be limited to these
  secrets.
- No `kms:Decrypt` statement when the secrets use the AWS managed key
  `aws/secretsmanager`, which lets the account's principals decrypt through
  Secrets Manager. With a customer managed key the role needs `kms:Decrypt`
  on that key, with the condition `kms:ViaService` set to
  `secretsmanager.REGION.amazonaws.com`.
- No `sts:AssumeRole`, no registry, audit table, queue or cell action. The
  function decides nothing about roles and reads no portal data.
- Verifying the token needs no IAM action, as for the other functions
  (section 9). It needs outbound HTTPS to the issuer's key set.

**The caller key needs nothing more.** The value a client sends in
`X-Portal-Caller` is a keyed hash of the token's subject under a key
derived from one generation of the origin secret (README, "The caller
key"). No new secret and no new permission: the function reads the same
secrets with the same action, derives the key in memory, and never writes
it anywhere. The read function, which hands a person their key in the
answer of `GET /users/me`, takes it from the event Amazon API Gateway
gives it and holds no action for it.

Who can read the secret can go around the distribution's firewall and is
then where every caller was before it: still in need of a valid token, and
still held to the route budgets. Who can read a generation can also work
out, under that generation, the caller key of any person whose subject id
they know, and send requests that the firewall counts against that
person. Caller keys are made with the first listed generation, which the
stack keeps one ahead of the one the distribution sends: the generation in
the distribution's configuration is not the one a key is handed out with
at that time. After the next rotation it is the one the keys from before
that rotation were made with, so such a key, while a person still uses it,
can be worked out from the distribution's configuration. Treat
`secretsmanager:GetSecretValue` on these secrets, and
`cloudfront:GetDistributionConfig` on the portal's distribution (the value
is an origin custom header there), as protected authorities of the
Platform account.

API Gateway invokes the function through a resource-based permission on the
function (`lambda:InvokeFunction` for `apigateway.amazonaws.com`, limited to
this API's authorizers). That is a statement on the function, not an action
of this role.

## 12. Cost collector role (platform account)

The cost collector (`cost_handler.handler`, `portal_api/cost/collector.py`)
is invoked by its schedule and by nothing a caller of the portal sends. It
is the only function of the portal that asks AWS Cost Explorer and AWS
Budgets anything, and it does so with roles it assumes, never with its own.
Its own role holds two actions besides writing its own log:

| Action | Resource | Used for |
| --- | --- | --- |
| `sts:AssumeRole` | The `costRoleArn` of each account in the collector's `PORTAL_CELLS` (exact role ARNs, no wildcard), and the role named in `PORTAL_BILLING_READER_ROLE_ARN` when it is set | Each run: one role for each account that deployed a cost reader, and the billing tag reader of the payer account. Session name `portal-cost` |
| `dynamodb:PutItem` | `arn:aws:dynamodb:REGION:PLATFORM:table/COST_TABLE`, with the condition `ForAllValues:StringLike` on `dynamodb:LeadingKeys` of `COST#*` | Storing the snapshot: one item for each account (`COST#ACCOUNT#<account id>`) and one for the run (`COST#RUN`), each under the sort key `LATEST` |

What it does not hold, on purpose:

- No `ce:` and no `budgets:` action of its own: in the Platform account it
  can read no cost. What it reads in an account is what that account's cost
  reader role allows.
- No `dynamodb:Query`, `GetItem`, `UpdateItem` or `DeleteItem`: it never
  reads the table back, never changes a part of an item and never deletes
  one. Each write carries the condition
  `attribute_not_exists(#at) OR #at < :at`, so an item is replaced only by
  one that describes a later moment.
- No action on the audit table, the registries, a queue or a secret, and no
  AgentCore action. It may not assume a cell's reader role, containment role
  or sweep role, and no other function of the portal may assume a cost
  reader or the billing tag reader.

**What a run costs.** Each request to the AWS Cost Explorer API is billed,
and each page of an answer counts as a request (AWS Cost Explorer pricing
and FAQ). One run sends three requests for each account with a cost reader
when every answer fits in one page, and one more to the payer account when a
billing tag reader is configured. A reading follows at most five pages; an
account whose first reading was cut at five pages takes one request more,
for its total. So one run sends at most 16 requests for an account, and the
run stores how many it sent (`requests`). Each is sent once: the clients
that use a cost reader role or the billing tag reader are made without the
SDK's retries, so no request is sent a second time after a timeout, a
server error or a throttle, and the bound and the count are of what was
sent. The next scheduled run is the retry. The function takes nothing from
the event that invokes it: whoever may invoke it starts exactly the run the
schedule starts, billed like any other. Treat `lambda:InvokeFunction` on
the collector as an authority that spends money.

## 13. Cost reader role (each account that grants it)

Trust: the cost collector's role only, with an external id condition. The
collector presents the external id of the account's cells. A role of its
own, and not the cell reader role: billing data is of another sensitivity
than what the reader reads, and an account grants it by deploying this role.

| Action | Resource it can be narrowed to | Used for |
| --- | --- | --- |
| `ce:GetCostAndUsage` | `*`. The Service Authorization Reference lists one resource type for the action, a billing view, and does not require it; the collector names no billing view. Whether a statement on the account's primary billing view alone authorizes such a request is not documented and was not measured | Three readings for each run, each of at most five pages: the previous and the current month grouped by the tags `agent-id` and `tenant-id`, the same months grouped by `application-id` and `cost-centre`, and the last 30 days grouped by `agent-id` and `tenant-id`. One more request, without groups, only when the first reading was cut |
| `budgets:ViewBudget` | `arn:aws:budgets::CELL:budget/agenticai-*` | `DescribeBudget`, for the budget of each cell of the account, by its exact name `agenticai-<environment>-<tenant id>` |

- Every cost request asks for `UnblendedCost`, leaves out the record types
  `Credit`, `Refund` and `Tax`, and filters on the linked account being the
  account itself. In a member account the last changes nothing. In the
  management account of an organization the same request without it returns
  the cost of every account (API reference), so a cost reader deployed there
  is still read for that account alone. IAM cannot hold the role to that:
  the role itself can read every cost figure of whatever the account can
  see.
- The collector never asks for the list of budgets (`DescribeBudgets`), for
  tag values (`ce:GetTags`), for a forecast, or for resource-level cost, and
  the role holds no action for them.
- The role cannot read whether a tag is an active cost allocation tag: a
  member account is refused that list (measured), which is why section 14
  exists.
- The client is made for the Region the partition's one endpoint is signed
  for (`us-east-1` in the `aws` partition), for both services.
- What is not documented, to be measured before relying on it: that
  `DescribeBudget` is authorized against the ARN of the named budget when
  the statement is scoped by name; which resource a `GetCostAndUsage`
  request that names no billing view is authorized against; what
  `GetCostAndUsage` answers in an account for which AWS Cost Explorer was
  never enabled (the portal reports any `AccessDeniedException` as
  `cost_explorer_denied` and names the three causes it cannot tell apart).

## 14. Billing tag reader role (payer account, optional)

Trust: the cost collector's role only, with an external id of its own
(`PORTAL_BILLING_READER_EXTERNAL_ID`). It exists because only the payer
account can say which cost allocation tags are active.

| Action | Resource it can be narrowed to | Used for |
| --- | --- | --- |
| `ce:ListCostAllocationTags` | `*` (the action has no resource type) | One request for each run, for the five tag keys of the blueprint (`agent-id`, `tenant-id`, `application-id`, `cost-centre`, `environment`) of the type `UserDefined`: whether each is `Active` or `Inactive`, and when that last changed |

- The answer holds tag keys, their status and two dates, and no amount. The
  role cannot activate or deactivate a tag
  (`ce:UpdateCostAllocationTagsStatus`), start a backfill, or read cost.
- Without this role, or when its read fails, the portal knows a tag to be
  active only when a value of it came back with some cost, and says
  `unknown` otherwise: from a member account an inactive tag and an active
  tag with no tagged cost look alike (measured). It never says `inactive`
  on its own.
- Whether a `ListCostAllocationTags` request is billed like the cost
  requests is not documented; the run counts it among its requests.

## 15. Release approver role (platform account)

Function `release_approver_handler.handler`,
`PORTAL_ACTION_ROLE=release-approver`. It exists only where release approval
is switched on. It answers the production approval of a Workload pipeline
with a person's decision, and records the decision
([RELEASE_CONTRACT.md](RELEASE_CONTRACT.md)).

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `codepipeline:GetPipelineState` | `arn:aws:codepipeline:REGION:PLATFORM:<pipelineName>` for each `pipelineName` in `PORTAL_CELLS` | Both routes: which production approval waits, for which execution, and the token the answer needs. When none waits: the stage and the action of every other manual approval the pipeline is paused at, for the sentence of the refusal |
| `codepipeline:ListActionExecutions` | Same pipeline ARNs | `POST /agents/{agent_id}/release/approve`, in a pipeline that has an `EvaluationGate` action: the runs of that action in the execution that waits (REL-04). A rejection does not call it |
| `codepipeline:GetPipeline` | Same pipeline ARNs | `POST /agents/{agent_id}/release/approve`, once a production approval waits for the execution that was reviewed: the declaration of the pipeline, for the one fact REL-05 rests on (section 1c). An approval of a pipeline that takes its production approval only with a release receipt is refused before anything is sent to the pipeline (403), and so is one whose declaration does not tell, or is not of the version of the pipeline whose state the function read (409). When the declaration could not be read, nothing is decided (502). A rejection does not call it |
| `codepipeline:PutApprovalResult` | `arn:aws:codepipeline:REGION:PLATFORM:<pipelineName>/Prod/ProdGatewayApproval` and `arn:aws:codepipeline:REGION:PLATFORM:<pipelineName>/Prod/ProdApproval` for each of those pipelines: exact action ARNs, no wildcard | Both routes: the answer to the approval, `Approved` or `Rejected` with a summary. Sent once: the SDK does not send it a second time |
| `dynamodb:Query` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE`, with the leading key `PROPOSALS#*` | Approve: the approvals of the proposals of each Workstream the pipeline releases, back 30 days (REL-03; strongly consistent read). A rejection does not query |
| `dynamodb:PutItem` | The same table, with the leading key `RELEASE#*` | Both routes: the intent and the result of a decision, the refusal of a person who may decide, and the mark that records such a refusal once |

- AWS CodePipeline authorizes `PutApprovalResult` against the approval
  action, `<pipeline>/<stage>/<action>`, and the three reads against the
  pipeline (Service Authorization Reference for AWS CodePipeline: resource
  types `action` and `pipeline`). So the role can be held to the production
  approval of the pipelines the cells name: it cannot answer
  `GatewayPermissionReady` of the same pipeline, the hold of the stage
  `Assets` or a review of a production change set in the pipeline of a
  generated agent, the `SecurityReview` of the
  Platform pipeline, or any approval of a pipeline no cell names. The code
  names the stage and the action the same way (`portal_api/release.py`,
  `APPROVAL_STAGE` and `APPROVAL_ACTIONS`): it takes them from the state of
  the pipeline, among those two names, and never from the request.
- Of the declaration the function takes that one fact and the number of
  the declaration's version, which it compares with the version the state
  of the pipeline names. When the two are not the same it writes both
  numbers to its log. Of the rest it keeps nothing, logs nothing and sends
  nothing: what section 1c says of the read role's use of `GetPipeline`
  holds here too.
  A role that does not hold the action takes no approval (the answer is
  502 and says that the declaration could not be read) and still takes a
  rejection.
- The role cannot start, stop, retry, roll back or change a pipeline, and
  cannot switch a stage transition. It reads no registry, assumes no role in
  a cell, and holds no `bedrock-agentcore` permission.
- Of the audit table it writes under `RELEASE#*` and nowhere else, with the
  condition every event carries (`attribute_not_exists(pk)`), and it reads
  `PROPOSALS#*` and nothing else. It does not read its own partition: every
  entry it writes is a conditional put, the mark that records a refusal
  once included, and the read API is what shows a Workstream's release
  decisions. It has no `dynamodb:UpdateItem` and no `dynamodb:DeleteItem`.
- The pipeline's own record of an answer, and the CloudTrail event
  `PutApprovalResult`, name this role and not the person. The person is in
  the portal's audit trail. The two are tied by the request id: the summary
  the pipeline is given is `Agent Factory Portal request <request id>; role
  <portal role>; <reason>`.
- Whoever controls this function can answer a production approval of every
  pipeline the cells name. Treat the role as a protected authority, and
  alarm on a `PutApprovalResult` by it that the portal's audit trail has no
  request for.

## 16. Proposer role (platform account)

Function `proposer_handler.handler`, `PORTAL_ACTION_ROLE=proposer`. It exists
only where change proposals are switched on. It records a change that a
person proposes for a Workstream, and its withdrawal by that person
([PROPOSALS_CONTRACT.md](PROPOSALS_CONTRACT.md)). It changes nothing that
is deployed.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `agent-registry:ListRegistryRecords` | `arn:aws:agent-registry:REGION:PLATFORM:registry/<Platform Registry id>` | `POST /proposals` for a change of tool subscriptions: the tool records, to tell whether a tool to add has an APPROVED record (PRO-04) and which record a gateway's target stands for |
| `agent-registry:GetRegistryRecord` | `arn:aws:agent-registry:REGION:PLATFORM:registry/<Platform Registry id>/record/*` | The same: each record's document, which names its tool |
| `sts:AssumeRole` | The reader role of each cell account that lets the function in: `arn:aws:iam::CELL:role/<reader role name>` | `POST /proposals` for a change of the policy mode, and for a change of tool subscriptions that removes a tool: the reads of section 2c |
| `dynamodb:Query` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE`, with the leading keys `PROPOSAL-REQUESTS#*` and `PROPOSALS#*` | Both routes: a proposal's items by their keys, the newest proposals of a Workstream (PRO-06), and the last look at a decision's claim after a withdrawal was claimed (strongly consistent reads) |
| `dynamodb:PutItem` | The same table, with the leading key `PROPOSAL-REQUESTS#*` | Both routes: the proposal, the claim of its withdrawal, the intent and the result of each, the refusal of a person who has a part, and the mark that records such a refusal once |

- `PORTAL_REGISTRY_ID` of this function is the Platform Registry, which
  holds the tool records. It holds no action on the agent Registry, and no
  action that creates, changes, submits, approves or deletes a record.
- Of the audit table it writes under `PROPOSAL-REQUESTS#*` and nowhere
  else, each item with the condition that it does not exist
  (`attribute_not_exists(pk)`). It cannot write under `PROPOSALS#*`, where a
  decision on a proposal is recorded and where release approval reads the
  approvals: a proposal cannot be approved by the function that records it.
- It holds no action on a pipeline, a repository or a secret, and no
  `bedrock-agentcore` or `cloudwatch` permission of its own: what it reads
  in a cell it reads with the cell's reader role, where the cell lets it.
- A proposal that only adds tools assumes no role: it is checked against
  the Platform Registry alone.

## 17. Change approver role (platform account)

Function `change_approver_handler.handler`,
`PORTAL_ACTION_ROLE=change-approver`. It exists only where change proposals
are switched on. It records a second person's approval or rejection of a
proposal, and the change descriptor of an approval
([PROPOSALS_CONTRACT.md](PROPOSALS_CONTRACT.md)). It changes nothing that is
deployed, holds no credential of any repository and opens no pull request.

| Action | Resource it can be narrowed to | Needed by |
| --- | --- | --- |
| `agent-registry:ListRegistryRecords` | `arn:aws:agent-registry:REGION:PLATFORM:registry/<Platform Registry id>` | `POST /proposals/{proposal_id}/approve` of a change of tool subscriptions: the tool records, asked again when the proposal is approved (PRO-04). A rejection does not call it |
| `agent-registry:GetRegistryRecord` | `arn:aws:agent-registry:REGION:PLATFORM:registry/<Platform Registry id>/record/*` | The same |
| `sts:AssumeRole` | The reader role of each cell account that lets the function in: `arn:aws:iam::CELL:role/<reader role name>` | Approve, for a change of the policy mode and for a change of tool subscriptions that removes a tool: the reads of section 2c, asked again when the proposal is approved (PRO-04, PRO-05, PRO-08). A rejection assumes no role |
| `dynamodb:Query` | `arn:aws:dynamodb:REGION:PLATFORM:table/AUDIT_TABLE`, with the leading keys `PROPOSAL-REQUESTS#*` and `PROPOSALS#*` | Both routes: the proposal's items by their keys, and the last look at a withdrawal's claim after the decision was claimed (strongly consistent reads) |
| `dynamodb:PutItem` | The same table, with the leading key `PROPOSALS#*` | Both routes: the claim of the decision (with the change descriptor of an approval), the confirmation that it stands, the intent and the result, the refusal of a person who has a part, and the mark that records such a refusal once |

- Of the audit table it writes under `PROPOSALS#*` and nowhere else, each
  item with the condition that it does not exist. It cannot write under
  `PROPOSAL-REQUESTS#*`: it cannot make the proposal it then approves.
- The two roles hold the same reads and differ in the one partition each
  may write. That is what keeps the two-person rule in IAM as well as in
  the functions' rules: with one role for both halves, the rule would hold
  in code alone.
- It holds no `secretsmanager` action, no action on a pipeline and no
  network path to a repository host in its code: an approval yields a JSON
  document, which is stored with the decision and handed back.
- Whoever controls this function can record an approval of any proposal
  that waits. Such an approval changes nothing that is deployed. It yields
  a descriptor, and it counts for the rule of release approval that keeps
  the proposer of an approved change from approving its release (REL-03).

## 17. Registry cache refresh role

The scheduled refresh function reads the configured registries with `agent-registry:ListRegistryRecords` and `agent-registry:GetRegistryRecord`. It holds `dynamodb:BatchGetItem` and `dynamodb:PutItem` on its dedicated cache table, log permissions for its own log group, and X-Ray trace writes. The reader role can only read the cache. The refresh function has no Portal route.
