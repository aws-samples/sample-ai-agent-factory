# Agent Factory Portal: release approval contract

A Workload pipeline stops before production at a manual approval. With
release approval switched on, the portal shows that approval beside the
evidence of the release, and a person who may decide it approves or rejects
it there, with a reason. A function with a role of its own then hands the
pipeline the answer, and the decision is recorded in the audit trail.

Release approval is an opt-in of the deployment
(`agenticai/portalReleaseApproval=true`). Without it the function and its two
routes do not exist, the read API reads nothing of a pipeline's state, and
every answer says so (`release_approval.state: "not_active"`).

The portal does not replace the approval in the AWS CodePipeline console: a
person who may answer it there still can. What is answered there is not in
the portal's audit trail.

All paths are under `/api/v1`. Requests carry `Authorization: Bearer <token>`
and, through the portal's distribution, `X-Portal-Caller`, as every route but
`GET /health` and `GET /users/me` does (README, "The gateway authorizer" and
"The caller key").

## Who may do what

| Decision | Portal role (`portal_role` on `/users/me`) | Also required |
| --- | --- | --- |
| approve | `approver`, `security` or `platform` | The caller holds the tenant of the pipeline; the approval that waits is for the execution the caller reviewed; the caller did not propose a change that was approved for the Workstream in the last 30 days; the evaluation gate of that execution succeeded |
| reject | `approver`, `security` or `platform` | The caller holds the tenant of the pipeline; the approval that waits is for the execution the caller reviewed |

The rules, in the order they are applied. The first that fails decides.

| Rule | What it asks | Refused with |
| --- | --- | --- |
| REL-01 | The role is one of the three, and the caller holds the tenant of every cell that names the pipeline. `platform` holds every tenant | 403 for the role (`REL-01-N`). For the tenant: 404, the answer of a cell that is not configured |
| REL-02 | A production approval of the pipeline waits, the portal can decide it, and it is for the execution the request names (`execution_id`) | 409 (`REL-02-N`) |
| REL-03 | Approve only: the caller is not the proposer of a change proposal of the Workstream that was approved in the last 30 days | 403 (`REL-03-N`) |
| REL-04 | Approve only: the `EvaluationGate` action of that execution succeeded. In a pipeline that has no such action: the request says `evidence_attested: true` | 403 (`REL-04-N`) |

- **Which tenant decides.** The tenant of the cell in the portal's
  configuration, never one a registration claims. Usually a pipeline belongs
  to one Workstream and so to one tenant. When cells of two tenants name the
  same pipeline, a decision needs both tenants.
- **Separation of duties.** Whoever proposed a change does not also approve
  the release that may carry it (`REL-03`). The `platform` role does not
  bypass this. The proposer may still reject, and so may anyone who may
  decide. The rule looks back 30 days and at changes that were proposed
  through the portal: a change made in the repository directly is not known
  to it. The two-person control on the change itself is the repository's
  branch protection, which the portal cannot verify.
- **The evaluation gate.** In the blueprint's Workload pipeline the approval
  comes after the gate, so an approval that waits has a gate that succeeded.
  The rule holds for a pipeline in which that order was changed, and for one
  with no gate at all. An attestation never stands in for a gate that did
  not succeed: it counts only where the pipeline has no `EvaluationGate`
  action. When a stage was retried, the run of the gate that started last in
  the execution is the one that counts.
- **A decision is about what was shown.** The request names the execution
  the person reviewed. When another execution waits by the time the request
  arrives, nothing is decided (409) and the page reads the evidence again.
- **Who writes into a Workstream's release history.** Only a caller who has
  a part in its releases: the role, and the pipeline's tenants. A refusal of
  anyone else is in the function's log with its `request_id`, not in the
  history.
- `GET /users/me` returns `can_approve_release` (a boolean): release approval
  is switched on, and the caller's role is one of the three. It does not
  account for the tenant or for the rules of one release:
  `release_approval.can_approve` and `can_reject` on the release evidence of
  an agent do. The function enforces all of it either way.

## What is decided, and what names it

Nothing of what is decided comes from the request except which cell is meant
and which execution was reviewed.

- **The pipeline** is the one the cell names in the portal's configuration
  (`pipelineName` of `agenticai/portalCells`).
- **The stage and the action** are the ones the Workload pipeline gives its
  production approval: stage `Prod`, action `ProdGatewayApproval` (a
  Workstream with a Tool Gateway) or `ProdApproval` (without one). The
  function takes the one of the two that is in progress from the state of
  the pipeline. Its role can answer those two actions of the pipelines the
  cells name and no other: not `GatewayPermissionReady` of the same
  pipeline, not the `SecurityReview` of the Platform pipeline, and no
  approval of a pipeline no cell names (IAM_ACTIONS.md, section 15).
- **The cell** is named by its agent id in the path and its tenant and
  environment in the body, as `pending_approval.cell` of the release
  evidence gives them. The agent id is the Workstream's agent id from the
  cell's configuration. It is not a registration's record id and not the
  `id` of an agent in `GET /agents`: the function reads no registry and no
  cell account, so the only agent id it can check is the one its own
  configuration holds. A registration plays no part in what is decided.
- **The execution** is checked against the pipeline: the approval that waits
  must be for it.

An approval lets the execution go on with what follows the approval in the
stage `Prod`. In the blueprint's Workload pipeline with an evaluation gate
that is the canary deploy and its soak, and production is deployed only when
the soak passes. A rejection fails the approval action, and the execution
with it.

## What precedes the approval, and what a rejection leaves

A rejection fails the execution at the approval, and nothing that follows
the approval in the stage `Prod` runs. An approval that nobody answers ends
the same way when the pipeline's time limit for it runs out (seven days
unless the pipeline sets another). Neither takes anything back: the pipeline
service undoes nothing that an earlier action of the execution did, and the
blueprint's Workload pipeline configures no rollback of a stage. So what a
rejection leaves in production is whatever the execution deployed there
before the approval, and that differs between the two approval actions.

What the blueprint's Workload pipeline runs before each of them
(`pipelines/workload-pipeline-stack.ts`):

| | `ProdGatewayApproval`: a Workstream with a Tool Gateway | `ProdApproval`: a Workstream without one |
| --- | --- | --- |
| Stages before the stage `Prod` | `Source`, `Build`, `UpdatePipeline`, `Assets`, `RegistryRoles`, `Nonprod` | `Source`, `Build`, `UpdatePipeline`, `Assets`, `Nonprod` |
| Deployed to the production account by a deployment action before the approval | By the stage `RegistryRoles`: the stack `AgenticAI-<tenant>-<agent>-prod-RegistryRoles`. It holds the Workstream's production roles: the service role of the Tool Gateway with the list of tools it may invoke, the Registry validator role, the Gateway administration role and, with the pipeline's Runtime and Memory, the Runtime's execution role. Where an audit sink is configured, also the Workstream's observability stack of the production account. The stage then waits at an approval of its own, `GatewayPermissionReady`, which the portal does not answer | Nothing |
| In the stage `Prod`, before the approval | With the evaluation gate: `EvaluationGate`, and `GoldenDatasetGate` where one is configured. Without it: nothing | `EvaluationGate`, and `GoldenDatasetGate` where one is configured |
| After the approval: what a rejection keeps from running | With the evaluation gate: `CanaryDeploy`, `CanarySoak`, then the deployment of the production stacks. Without it: the deployment of the production stacks | `CanaryDeploy`, `CanarySoak`, then the deployment of the production stacks |

So a rejection of `ProdApproval` leaves production as it was, as far as the
pipeline's deployment actions go. A rejection of `ProdGatewayApproval` does
not: the Workstream's production roles are already as this execution has
them. An execution that takes a tool out of the Workstream's subscriptions,
for example, has by then taken the right to invoke that tool from the
production gateway's role, while the production gateway itself is unchanged
until the stage `Prod` deploys it.

**What the API says of it.** The name of an approval action is not a fact
about a pipeline: a pipeline that was changed, or one that is not the
blueprint's, can carry either name. So the read does not conclude anything
from the name. It reads what the pipeline service recorded of the execution
that waits and says it in `pending_approval.deployed_before`:

- A list of sentences, one for each **deployment action** of the execution
  that **succeeded before the approval began to wait** and ran **in the
  account of the Workstream's production cell**, oldest first. For the
  blueprint's pipeline of a Workstream with a Tool Gateway:
  `"In stage RegistryRoles, the deployment action AgenticAI-ws1-orders-prod-RegistryRoles.Deploy succeeded in the account of the Workstream's production cell: AWS CloudFormation stack AgenticAI-ws1-orders-prod-RegistryRoles."`
  A stage that was retried after production was deployed lists that
  deployment too: it is there already.
- `[]`: no deployment action of the execution succeeded there before the
  approval.
- `null`: it cannot be told (below). A client then claims nothing, and in
  particular not that nothing was deployed.

How each word is meant:

- **A deployment action** is one the pipeline service files under its
  category `Deploy`, whatever its provider. An AWS CloudFormation action
  that only makes a change set (`CHANGE_SET_REPLACE`, the `Prepare` action
  of a stack in a pipeline that CDK Pipelines builds) is left out: it
  deploys nothing until another action executes the change set.
- **Succeeded** is what was read, and it is all a sentence says. A
  deployment that found nothing to change succeeds as well, so a sentence
  says that the deployment ran, not that it changed the stack.
- **The account** is the account of the role the action ran with, which the
  pipeline service lists with the action. It is held against the accounts of
  the production cells of the agent's own Workstream in the portal's
  configuration (`agenticai/portalCells`, `environment: "prod"`), and
  against no cell of another tenant that names the same pipeline. Where the
  Workstream's nonproduction cell is in the same account, every deployment
  there is listed and the sentence says that the two cells share the
  account. An action that names no role ran with the pipeline's own, in the
  pipeline's own account, which the portal cannot place: it is listed, and
  the sentence says so. A deployment in any other account is not listed.
- At most 20 sentences, then one that says how many more there are. Each is
  plain text of at most 500 characters and holds no account id. They are the
  same for every caller who reads the agent, and are no part of the release
  evidence or of its hash.

`null`, with nothing claimed, when: the action executions of the execution
could not be read, or not to their end (more than 1000); the list does not
hold the approval that waits, so nothing in it can be placed before it; an
action that succeeded before the approval does not say which category it is
of; deployments preceded the approval and no production cell of the
Workstream is configured, so the portal does not know which account is
production; or the account of a deployment's role could not be read.

**What it does not cover.** Only what the pipeline service records as a
deployment action. A build, test, invoke or compute action runs code of the
pipeline's own, and what that code wrote, and where, is not in the service's
record of the action. In the blueprint's Workload pipeline those are the
synth, the pipeline's update of itself, the publishing of the release's
files and images by the stage `Assets` (to the staging bucket and repository
of the accounts the pipeline deploys to, as CDK Pipelines does it), and the
gates. An empty list is therefore a statement about deployment actions, and
a client words it as such.

## What a decision does

One request, in this order:

1. The caller's role. A role that may not decide is refused (403) before
   anything is looked up.
2. The cell, in the function's own configuration, and the tenants of its
   pipeline. A cell that is not configured answers 404, and so does a cell
   whose pipeline belongs to a tenant the caller does not hold, with the same
   body. Nothing was read of the pipeline for either.
3. The state of the pipeline (`GetPipelineState`): which production approval
   waits, for which execution, and the token the pipeline service asks for
   with an answer.
4. `REL-02`. Then, for an approval, the approvals of the Workstream's
   proposals in the last 30 days (`REL-03`) and, in a pipeline that has an
   evaluation gate, the runs of the gate in that execution
   (`ListActionExecutions`, `REL-04`). A rejection reads neither.
5. An `intent` event. If it cannot be written, nothing is sent to the
   pipeline and the answer is 503.
6. The answer to the pipeline (`PutApprovalResult`), with the token of step
   3. It is sent once: the SDK is told not to send it again.
7. A `result` event: `allowed` with what the pipeline was told, or `failed`.

**What the pipeline records.** The approval action then shows the answer,
the function's role as the one who gave it, and the summary it was given:

```
Agent Factory Portal request <request id>; role <portal role>; <the reason, on one line, at most 300 characters>
```

The summary names no person. The person is in the portal's audit trail,
under the same request id, with the full reason and the hash of the evidence
that was shown. The CloudTrail event `PutApprovalResult` names the
function's role too.

**A decision whose outcome is not known.** The answer is sent once. When the
pipeline service does not reply, or replies with a server error, the
function cannot tell whether the answer was taken. It records the result as
`failed` with `status_after: "unknown"`, answers 502, and says so. The
pipeline's own approval then tells: when the answer was taken, the approval
is answered and its summary names the request id of the 502.

**The token.** The token of an approval is in no answer of the portal, in no
log line and in no audit event. The read API drops it where it reads the
state of a pipeline. The function holds it for the one request that decides.
The AWS SDK writes whole requests and responses to the log at `DEBUG`, so
the portal's functions never set the SDK's loggers below `INFO`, whatever
`PORTAL_LOG_LEVEL` says.

## The release history of a Workstream

Release decisions are events of the audit table, in a partition of their
own: `RELEASE#<tenant>/<agent id>`, the tenant and the agent id of the cell
as the configuration has them. The nonproduction and the production cell of
a Workstream share it, as they share the pipeline. Only the release approval
function writes there, and each write is append-only.

| Event | `action` | `phase` | `outcome` | Also set |
| --- | --- | --- | --- | --- |
| A decision is about to be sent | `release_approve` or `release_reject` | `intent` | `allowed` | `reason`: the rules that held, by id. `status_before: "InProgress"`, `evidence_sha256`, `evidence_attested` when it was given |
| The pipeline took it | the same | `result` | `allowed` | `reason`: the person's reason. `status_after`: `Approved` or `Rejected` |
| The pipeline did not take it, or may not have | the same | `result` | `failed` | `reason`: what happened. `status_after`: `InProgress` (the pipeline refused the answer and the approval still waits), `unknown` (not known whether it was taken), or absent (the approval is not there to be answered any more: somebody else answered it, it expired, or the pipeline no longer has the stage or the action) |
| A refusal of a person who may decide (`REL-02`, `REL-03`, `REL-04`) | the same | `result` | `denied` | `reason`: the rule's sentence |

**`status_after` says what became of the approval, never what the pipeline
was told.** Only a `result` that says `allowed` names an answer the pipeline
took: `Approved` or `Rejected`. On a `failed` result the pipeline took
nothing from the request, as far as is known, so a history that shows what
the pipeline was told shows it for `allowed` results alone:

| `outcome` | `status_after` | What a history row says |
| --- | --- | --- |
| `allowed` | `Approved`, `Rejected` | The pipeline was told this answer |
| `failed` | `InProgress` | The pipeline refused the answer (`reason` holds the error code). It was told nothing, and the approval still waits |
| `failed` | `unknown` | It is not known whether the pipeline took the answer. The pipeline's own approval tells |
| `failed` | absent | Nothing was decided by this request: somebody else answered the approval, it expired, or the pipeline no longer has it |

Every event carries `tenant_id` and `agent_id` (the Workstream's),
`pipeline_name`, `approval_action` (`<stage>/<action>`) and `execution_id`
(the execution whose approval waited, as the pipeline named it; absent when
none waited), and who asked: `actor_subject`, `actor_label`, `actor_role`.

A refusal is written once for each person, rule and execution that waits,
and logged after that. The execution is the one the pipeline names, never
the one the request names: a person cannot add an event with every execution
id they make up. What makes the "once" hold is a mark in the same partition
(`ONCE#<hash>`), written before the event with the condition that it does
not exist. An intent whose result is missing means that the function was cut
off after it told the pipeline, or before: the pipeline's approval tells
which.

In the history: every decision that was sent, every failure of the answer,
and the refusals by `REL-02`, `REL-03` and `REL-04`. In the function's log
only, with a `request_id`: a refusal for the role or the tenant, a cell that
is not configured or names no pipeline, a state or a gate that could not be
read, and a history of proposals that could not be read or does not say who
proposed.

## The proposals a release reads

`REL-03` reads the approvals of change proposals, which the change approver
function records ([PROPOSALS_CONTRACT.md](PROPOSALS_CONTRACT.md)). In a
deployment that takes no proposals the partition is empty and the rule has
nothing to match. What it reads is this, and the function that records the
approvals keeps to it:

- Partition `PROPOSALS#<tenant>/<agent id>`, events under the sort key
  prefix `EVENT#`, written through `portal_api/actions/audit_writer.put_event`.
  The refusals of that function lie under another prefix (`OTHER#`), and
  what a person proposed in another partition (`PROPOSAL-REQUESTS#`), so
  neither makes this read longer.
- The approval of a proposal is an event with `action: "proposal_approve"`.
  Its `intent` and its `result` both carry `proposal_id` and `proposed_by`,
  the subject of the person who made the proposal.
- An approval counts when its `result` says `allowed`, and when its `intent`
  says `allowed` and no `result` of the same `request_id` exists: the
  approval may have been taken, and a gap in the trail must not let the
  proposer approve the release. An approval that did not stand (another
  decision was recorded first, or the proposal was withdrawn at the same
  moment) has a `result` that says `failed`, and does not count.
- The read goes back 30 days and no further, and reads at most 2000 events.
  When it cannot reach that far back, or an approval names no proposer, who
  proposed is not known: no approval of a release is taken (409), and a
  rejection still is.

For a pipeline that cells of several Workstreams name, the proposals of each
of them are read.

## Types

```ts
// GET /agents/{id}/evals/runs gains these five fields. The rest of EvalRuns is as it was.
interface EvalRuns {
  // ...
  pending_approval: PendingApproval | null;   // null unless release_approval.state is "waiting"
  release_evidence: ReleaseEvidence | null;   // null unless release_approval.state is "waiting"
  release_approval: ReleaseApproval;          // always present
  release_decisions: AuditEvent[];            // the newest 50 events of the Workstream's release history, newest first
  release_decisions_truncated: boolean;       // the history holds older events that are not listed
}

interface ReleaseCell {
  tenant_id: string;
  agent_id: string;      // the Workstream's agent id in the cell configuration, not a registration's record id
  environment: "nonprod" | "prod";
}

interface PendingApproval {
  execution_id: string;          // the pipeline execution that waits; a decision names it
  stage: string;                 // "Prod"
  action: string;                // "ProdApproval" | "ProdGatewayApproval"
  waiting_since: string | null;  // when the approval began to wait: the start of its action execution. null: not read, and warnings says why
  pipeline_name: string;
  cell: ReleaseCell;             // what a decision is addressed to
  deployed_before: string[] | null;   // what the execution deployed in production before the approval; [] none; null: cannot be told
}

interface ReleaseApproval {
  state: "not_active" | "no_pipeline" | "not_readable" | "none" | "not_decidable" | "waiting";
  detail: string | null;         // a sentence for every state but "none" and "waiting"
  error_code: string | null;     // with "not_readable": the error code and nothing else
  can_approve: boolean;          // false unless state is "waiting"
  can_reject: boolean;
  approve_refusal: string | null;   // why not, with the rule's id; null when the caller may, and when nothing waits
  reject_refusal: string | null;
  attestation_required: boolean;    // an approval needs evidence_attested: the pipeline has no EvaluationGate action
}

interface ReleaseEvidence {
  agent_id: string;              // the agent the evidence was read for: its id in GET /agents
  agent_name: string;
  cell: ReleaseCell;
  pipeline_name: string;
  execution_id: string;
  stage: string;
  action: string;
  waiting_since: string | null;
  source_revision: string | null;   // null when the execution is not among the newest ten the portal lists
  source_summary: string | null;    // at most 500 characters
  evaluation_gate: {
    in_pipeline: boolean;        // the pipeline has an action named EvaluationGate
    read: boolean;               // false: it has one, and its runs in this execution could not be read
    status: string | null;       // "Succeeded" | "Failed" | "InProgress" | "Abandoned"; null: it did not run in this execution, or was not read
    summary: string | null;      // at most 500 characters
    started_at: string | null;
    finished_at: string | null;
  };
  registration: {
    registered: boolean;
    status: string | null;       // the registry's own status; null without a registration
    lifecycle_state: string;
    review_by: string | null;    // the effective review date
    last_reviewed_at: string | null;
  };
  risk_level: string;
  risk_reasons: string[];        // the codes of the reasons
  contained: boolean | null;     // null: not known
  approved_proposals: { proposal_id: string | null; approved_at: string }[];   // of this Workstream, newest first
  proposals_read: boolean;       // false: they could not be read, and the list is empty for that reason
  proposals_window_days: number; // 30
  not_included: string[];        // what a person may want to look at as well, and where it is
  evidence_sha256: string;       // SHA-256 of this document as canonical JSON, without this field
}

// Body of POST /agents/{agent_id}/release/approve and /reject. No other field is accepted.
interface ReleaseDecisionInput {
  tenant_id: string;             // pending_approval.cell.tenant_id
  environment: "nonprod" | "prod";   // pending_approval.cell.environment
  execution_id: string;          // pending_approval.execution_id: the execution that was reviewed
  reason: string;                // 10 to 500 characters, at least 10 of them not blanks
  evidence_sha256: string;       // release_evidence.evidence_sha256: 64 hexadecimal digits, lower case
  evidence_attested?: boolean;   // the person states that the evidence was reviewed; default false
}

interface ReleaseDecisionResult {
  action: "release_approve" | "release_reject";   // as the audit trail calls it
  decision: "Approved" | "Rejected";              // what the pipeline was told
  outcome: "allowed";
  reason: string;                // the person's reason
  request_id: string;            // ties the answer to its audit events and to the pipeline's summary
  tenant_id: string;
  agent_id: string;              // the Workstream's agent id
  environment: string;
  pipeline_name: string;
  approval_action: string;       // "<stage>/<action>", for example "Prod/ProdApproval"
  execution_id: string;
  decided_at: string | null;     // when the pipeline service took the answer
  summary: string;               // what the pipeline was given
  evidence_sha256: string;
  audit_complete: boolean;       // false: decided, but its result event could not be written
}
```

`AuditEvent` (ACTIONS_CONTRACT.md) gains seven optional fields, null on
every other kind of event: `pipeline_name`, `execution_id`,
`approval_action`, `evidence_sha256`, `evidence_attested` (release
decisions), `proposal_id` and `proposed_by` (the approval of a proposal).
In a release decision `agent_id` is the Workstream's agent id.

## Read endpoint (read API, any mapped role)

### `GET /agents/{id}/evals/runs`

`{id}` is the agent's `id` as returned by `GET /agents`. The answer is the
executions of the pipeline of the agent's cell, as before, and what the
pipeline's production approval is doing. An agent the caller does not read
answers 404, exactly as an id that does not exist, and nothing is read of
its pipeline.

| `release_approval.state` | Meaning | What was read |
| --- | --- | --- |
| `not_active` | Release approval is not switched on in this deployment | Nothing of the pipeline's state |
| `no_pipeline` | The agent belongs to no configured cell, or its cell names no pipeline (`detail` says which) | Nothing |
| `not_readable` | The state of the pipeline could not be read. `error_code` holds the error code | The request failed; it is not kept, and the next request asks again |
| `none` | No production approval waits | The state |
| `not_decidable` | A production approval is in progress and cannot be decided through the portal: the pipeline gives no token for it, or more than one waits. Decide it in the AWS CodePipeline console | The state |
| `waiting` | One waits. `pending_approval` and `release_evidence` describe it | The state, the action executions of that execution, and the two histories below |

- **Since when it waits.** `waiting_since` is the start of the approval's
  own action execution, read from the action executions of the execution
  that waits. The state of a pipeline holds no time for an approval that
  still waits (measured on a deployed pipeline: its latest execution says
  `InProgress` and has no `lastStatusChange`, which comes with the
  decision), so the state is never read for it. When a stage was retried
  and the same execution waits again, the time is that of the approval that
  waits now: it is later than `decided_at` of a decision that answered the
  earlier one, which is how a client tells a new approval of an execution
  from one it has just answered. `release_evidence.waiting_since` holds the
  same value.
- **What it deployed before.** `pending_approval.deployed_before`, from the
  same action executions ("What precedes the approval, and what a rejection
  leaves").
- **The evidence.** It is made of what the portal reads anyway: the
  execution, its revision and its evaluation gate, the agent's registration,
  risk and containment, and the proposals that were approved for the
  Workstream. `not_included` names what it does not hold. Nothing in it
  depends on who asks, so two people who are shown the same evidence are
  shown the same `evidence_sha256`, and anyone can work the hash out again:
  the SHA-256 of the document as JSON with sorted keys, no white space,
  ASCII only, without the field `evidence_sha256`. A decision sends the hash
  back, and the audit trail keeps it. The function stores it as it was sent
  and does not work it out again: it reads the facts of the pipeline itself.
- **What the caller may do.** `can_approve` and `can_reject` are what the
  release approval function would decide for this caller on the facts that
  were read, by the same rules (`portal_api/release.py`), and
  `approve_refusal` and `reject_refusal` give the sentence it would answer
  with. They are an aid for the page. The function reads the pipeline again
  and decides itself. A caller who holds the role and not the pipeline's
  tenant is told `REL-01-N` here, and is answered 404 by the function.
  `can_approve` assumes that the caller attests where `attestation_required`
  is true.
- **The decisions listed.** `release_decisions` holds the newest 50 events
  of the release history of the agent's Workstream, with who asked and why,
  refusals of people who may decide included. Every caller who reads the
  agent is shown them, as every caller who reads a registration is shown its
  history.
- **How fresh it is.** The state of a pipeline is kept in the process for
  `PORTAL_CACHE_TTL_SECONDS` (30 by default), like the executions beside it,
  and with it what the action executions of the execution that waits said:
  one list of them for a pipeline, whoever asks, in that time.
  The release decisions are read when they are asked for. When the newest
  of them is newer than what was kept of the pipeline, the pipeline is read
  again, once: a person who has just decided in the portal is not shown the
  approval as waiting. An approval that was answered in the console shows
  after the cache's lifetime. The approved proposals of a Workstream are
  kept for the same lifetime. So for up to that long after a proposal is
  approved, the evidence can be without it and its proposer can still be
  shown `can_approve: true`. The release approval function reads the
  proposals when it is asked, and refuses that person all the same
  (`REL-03-N`).
- **What a failed read says.** The action executions of the execution that
  waits could not be read: the approval is shown all the same,
  `waiting_since` and `deployed_before` are `null`, and `warnings` says
  "When this approval began to wait, and what the execution deployed before
  it, is not known: the action executions of the execution could not be read
  (`<error code>`)." The same two are `null`, with a sentence that says so,
  when the list was read and does not hold the approval that waits. Neither
  answer is kept: the next request asks again. A gate that could not be read
  (the same read, in a pipeline that has one): the evidence
  says `evaluation_gate.read: false`, `warnings` says why, an approval is
  not offered (`REL-04-N`), a rejection is. Proposals that could not be
  read: `proposals_read: false`, a warning, an approval is not offered
  (`REL-03-N`), a rejection is. Release decisions that could not be read: a
  warning, and an empty list.

## Action endpoints (release approval function)

### `POST /agents/{agent_id}/release/approve` and `POST /agents/{agent_id}/release/reject`

`{agent_id}` is `pending_approval.cell.agent_id`. Body:
`ReleaseDecisionInput`. Returns 200 with `ReleaseDecisionResult`.

| Code | Meaning | `detail` |
| --- | --- | --- |
| 200 | The pipeline took the answer | (a `ReleaseDecisionResult`) |
| 401 | No bearer token, or one the function does not accept. The function verifies the token itself | `"Not authenticated"` |
| 403 | No mapped group; or the role (`REL-01-N`), the proposer rule (`REL-03-N`) or the evaluation gate or the missing attestation (`REL-04-N`) refused it | The rule's sentence, for example `"a release decision requires the approver, security or platform role; principal holds 'developer' (REL-01-N)"` |
| 404 | No cell with this tenant, agent id and environment is configured; or the pipeline belongs to a tenant the caller does not hold. Also any path or method this function does not serve | `"Agent not found"` or `"Not found"`. The first has no `action` and no `request_id` |
| 409 | No production approval waits; another execution waits than the one that was reviewed; the approval cannot be decided through the portal; it was answered or expired between the read and the answer (all `REL-02-N`). Also: the cell names no pipeline; the pipeline no longer has the approval; who proposed the approved changes could not be established | A sentence to show the user |
| 422 | The body or the agent id is invalid | A list of `{ loc, msg, type }` |
| 500 | The function is not configured | `"Portal configuration error: ..."` |
| 502 | The state of the pipeline or the evaluation gate could not be read (nothing was decided); the pipeline service refused the answer (nothing was decided); or it is not known whether the pipeline received the answer | A sentence that says which |
| 503 | The audit trail could not be read or written, or the identity provider's signing keys could not be fetched, so nothing was sent to the pipeline | A sentence to show the user |

Notes for the UI:

- **Send back what was shown.** `tenant_id`, `environment` and the agent id
  of the path from `pending_approval.cell`, `execution_id` from
  `pending_approval`, `evidence_sha256` from `release_evidence`.
- **A 409 with `REL-02-N` means that the release changed.** Read the release
  evidence again and show what waits now.
- **After a 502 that says "It is not known", look before deciding again.**
  Read the release evidence again after the cache's lifetime, or open the
  pipeline. When the approval no longer waits and its summary names the
  request id of the 502, the decision was taken.
- **Ask for the attestation only where it is asked for.** When
  `attestation_required` is true, an approval needs the person to state that
  the evidence was reviewed (`evidence_attested: true`). Elsewhere the field
  changes nothing.
- 403, 409 and 502 answers carry `action` and `request_id`. The 404 of a
  cell carries neither.
- A caller without the role gets 403 whether or not the cell exists.
- After a decision, read `GET /agents/{id}/evals/runs` again: it shows that
  nothing waits and lists the decision.

Rule identifiers in `detail`: `REL-01-N` (the role, or the pipeline's
tenant), `REL-02-N` (nothing waits, another execution waits, the approval
cannot be decided here, or it was answered in the meantime), `REL-03-N` (the
proposer of an approved change; or who proposed could not be established),
`REL-04-N` (the evaluation gate did not succeed, did not run or could not be
read; or the attestation is missing). The reasons of an allowed decision
name the rules that held as `REL-01-P` to `REL-04-P`.

**What a client says above a 403.** Two of the rules refuse a caller for who
the caller is: `REL-01` (the role and the tenant) and `REL-03` (the proposer
of an approved change). They are `AUTHORITY_RULES` in
`portal_api/release.py`, one line a client's tests can read. `REL-04`
refuses for what the pipeline is at that moment, whoever asks: the caller
holds the authority, and the heading over such a refusal must not say
otherwise. Every refusal's sentence ends with the id of its rule in
parentheses, so a client tells the two apart by that id. A 403 with no
`detail`, or with a `detail` that carries no rule id, is not the
function's: the gateway or the firewall refused the request.

## Routing

The release approval function serves only the two `POST` routes above and
answers 404 for anything else. The read API serves the `GET` and answers 405
for the two `POST` routes. The registrar, approver and containment functions
answer 404 for them. A function whose `PORTAL_ACTION_ROLE` is not
`release-approver` while it runs the release handler answers 404 for
everything.

As the blueprint deploys the portal (`agenticai/portalReleaseApproval=true`,
which needs governed actions and at least one cell with `pipelineName`):

- The function has a role of its own, `AgenticAI-PortalReleaseApprover-<environment>`,
  which holds two reads of the pipelines the cells name, the answer to the
  two production approval actions of each, and the audit table under the
  leading keys `RELEASE#*` (write) and `PROPOSALS#*` (read). It holds no
  registry action and assumes no role in a cell.
- Each of the two routes has a request budget of its own at the API (25
  requests per second, burst 50, the size of the budget the reads share),
  which no other route can use up, and the function runs at most two
  requests side by side. A request is counted before the function decides
  who may act, and a refusal costs no call to another service until the
  caller is known to hold the role and the pipeline's tenants.
- The read function is told `PORTAL_RELEASE_APPROVAL=true` and its role
  gains `codepipeline:GetPipelineState` on the pipelines the cells name.
  Without the opt-in neither exists. While an approval waits it also lists
  the action executions of that execution, with
  `codepipeline:ListActionExecutions`, which its role holds on the same
  pipelines for the release evidence, with the opt-in and without
  (IAM_ACTIONS.md, sections 1 and 1c).

## What rests on documentation, and what is to be measured

Read in the AWS CodePipeline API reference and the Service Authorization
Reference (30 November 2026):

- `GetPipelineState` returns, for each stage, the execution it holds
  (`latestExecution.pipelineExecutionId`) and for each action its latest run
  with `actionExecutionId`, `status`, `lastStatusChange`, `summary`,
  `lastUpdatedBy` and, for an approval that waits, `token`. Every member is
  optional in the API reference: which of them an approval that waits
  holds was measured (below).
- `PutApprovalResult` takes the pipeline, the stage, the action, the token
  and a result of `Approved` or `Rejected` with a summary of at most 512
  characters. It refuses a token whose approval was answered or has expired
  with `InvalidApprovalTokenException`, and an approval that was completed
  with `ApprovalAlreadyCompletedException`.
- For a pipeline whose execution mode is `PARALLEL` the token is not in the
  state of the pipeline. The portal reports such an approval as
  `not_decidable`. The blueprint's Workload pipeline does not set that mode.
- `PutApprovalResult` is authorized against the approval action
  (`<pipeline>/<stage>/<action>`); `GetPipelineState` and
  `ListActionExecutions` against the pipeline.
- `ListActionExecutions` takes an execution id as a filter. The order of its
  answer is not documented, so the newest run of the gate is chosen by its
  start time, and a list that was cut at 1000 action executions is treated
  as not read to its end. Each action execution holds `actionExecutionId`,
  `stageName`, `actionName`, `status`, `startTime` ("the start time of the
  action execution") and `input`: the type of the action
  (`actionTypeId.category`, one of Source, Build, Test, Deploy, Invoke,
  Approval and Compute, and `provider`), its settings (`configuration`, and
  `resolvedConfiguration` with the execution's variables put in), and
  `roleArn`, "the ARN of the IAM service role that performs the declared
  action", which "is assumed through the roleArn for the pipeline". The
  member is optional, and the example answer in the AWS CLI guide shows a
  deployment action whose input holds none: the read takes such an action
  as run by the pipeline's own role, in the pipeline's own account.
- A manual approval that is rejected, or that nobody answers within seven
  days, fails like any action that fails, and the execution does not go on
  (AWS CodePipeline User Guide, "Add a manual approval action to a stage").
  Nothing there says that an earlier action is undone.

Measured on a deployed pipeline (30 November 2026), with a pipeline that
holds one manual approval in a stage named `Prod`:

- While the approval waits, its latest run in the state of the pipeline
  says `status: "InProgress"` and holds no `lastStatusChange`. The first
  build of the read took the time from there, and so answered
  `waiting_since: null` for every approval. The time is now the start of
  the approval's action execution.

Measured on a deployed portal, with a fixture pipeline that holds a source
and one manual approval in a stage named `Prod`
(`tests/integration/test_agent_factory_portal_release.py`, 30 November
2026, on the build of commit `dc8da49`; the module passed again, 11 of 11,
on 1 December 2026 on the build of commit `a946825`):

- `waiting_since` of an approval that waits is a time, and the time the
  approval began to wait: the `startTime` of its action execution, as the
  service lists it.
- The state of the pipeline and the list of action executions gave the
  approval's action execution the same `actionExecutionId`: the run the
  time was read from is the one the state names. The read finds the
  approval by that id where the list holds it, and otherwise by being the
  one run of the action that is in progress, so the time does not rest on
  the two being equal.
- The approval that waits is the one shown. An approval through the portal
  ended the action as `Succeeded` and a rejection ended it as `Failed`. The
  execution of the fixture, in which nothing follows the approval, ended
  the same way.
- Afterwards `summary` of the approval action is the summary the portal
  answered with, and `lastUpdatedBy` names the function's role. After the
  approval through the portal, the state of the pipeline showed the action
  as answered, with that summary, within a second of the portal's answer
  (the read that follows a decision relies on it). That time was not taken
  for the rejection.
- `deployed_before` is `[]` for the fixture, which holds no action that
  deploys: the portal says that nothing was deployed before the approval,
  and does not answer `null`.
- As IAM evaluates the function's deployed role (`SimulatePrincipalPolicy`,
  which evaluates the role's policies and calls nothing with the role): it
  may answer the fixture's approval and read the fixture's state. It may
  not answer `RegistryRoles/GatewayPermissionReady` under that pipeline's
  ARN, an approval of another name in the stage `Prod`, or the same
  approval in a pipeline no cell names, and it may not start or stop an
  execution, retry a stage, or change or delete the pipeline.

To be measured on a deployed portal, with a fixture pipeline:

- With a Workload pipeline of a Workstream with a Tool Gateway, and the
  Workstream's production cell configured: that `deployed_before` names the
  `Deploy` action of the production roles stack, which rests on the action
  execution listing `input.actionTypeId`, `input.roleArn` and the stack's
  name in its settings as CDK Pipelines sets them: for a stack of another
  account, the deployment role of that account. Until then the three forms
  of the answer are proven on a stand-in that answers as the API reference
  and the pinned SDK's model describe the list, and of the three only `[]`
  was measured, on the fixture (above).
- Whether the CloudTrail event `PutApprovalResult` carries the summary.
- What `GetPipelineState` returns for an approval of a pipeline in
  `PARALLEL` mode, which decides whether `not_decidable` is ever shown for
  one or the state says `none`.
- That a `PutApprovalResult` on `GatewayPermissionReady` sent with the
  function's role is refused by IAM. The fixture holds no such action and
  no such request was sent: IAM was asked to evaluate the role (above).
