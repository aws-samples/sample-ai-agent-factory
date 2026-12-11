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

A Workload pipeline can stop at other manual approvals as well: a hand-off
before a stage, or the review of a change set before it is executed. The
portal decides none of them, and none of its roles can answer one. With
release approval switched on it says that the pipeline is paused at such a
step, and at which stage and action, to everyone who reads the agent
("A pause at a step the portal does not decide"). That part is proven on a
stand-in of the pipeline service. On 5 December 2026 it also ran against a
deployed fixture pipeline that holds one such step, and it has run against
no Workload pipeline of the blueprint ("What rests on documentation, and
what is to be measured").

One kind of Workload pipeline takes no approval through the portal: a
pipeline with the managed runtime canary, whose canary takes the production
approval only from the approver the pipeline names, with a release receipt
as the approval's summary. The portal reads in the declaration of the
pipeline whether it is of that kind, refuses an approval of it and takes a
rejection ("A pipeline that takes its approval only with a release
receipt"). That part is proven on a stand-in of the pipeline service as
well. On 5 December 2026 it also ran against the fixture pipeline, with an
action that declares the mark and runs no canary, and it has run against no
pipeline with a canary.

All paths are under `/api/v1`. Requests carry `Authorization: Bearer <token>`
and, through the portal's distribution, `X-Portal-Caller`, as every route but
`GET /health` and `GET /users/me` does (README, "The gateway authorizer" and
"The caller key").

## Who may do what

| Decision | Portal role (`portal_role` on `/users/me`) | Also required |
| --- | --- | --- |
| approve | `approver`, `security` or `platform` | The caller holds the tenant of the pipeline; the approval that waits is for the execution the caller reviewed; the pipeline does not take its production approval only with a release receipt; the caller did not propose a change that was approved for the Workstream in the last 30 days; the evaluation gate of that execution succeeded |
| reject | `approver`, `security` or `platform` | The caller holds the tenant of the pipeline; the approval that waits is for the execution the caller reviewed |

The rules, in the order they are applied. The first that fails decides.

| Rule | What it asks | Refused with |
| --- | --- | --- |
| REL-01 | The role is one of the three, and the caller holds the tenant of every cell that names the pipeline. `platform` holds every tenant | 403 for the role (`REL-01-N`). For the tenant: 404, the answer of a cell that is not configured |
| REL-02 | A production approval of the pipeline waits, the portal can decide it, and it is for the execution the request names (`execution_id`) | 409 (`REL-02-N`) |
| REL-05 | Approve only: the pipeline does not take its production approval only with a release receipt, and its declaration tells. The rule has the newest number and the third place: it is about the pipeline and the same for everybody, so a person is told of it before anything about their own part (`REL-03`) or about the gate (`REL-04`) | 403 where the pipeline is of that kind, 409 where its declaration does not tell (both `REL-05-N`) |
| REL-03 | Approve only: the caller is not the proposer of a change proposal of the Workstream that was approved in the last 30 days | 403 (`REL-03-N`) |
| REL-04 | Approve only: the `EvaluationGate` action of that execution succeeded. In a pipeline that has no such action: the request says `evidence_attested: true` | 403 (`REL-04-N`) |

- **Which tenant decides.** The tenant of the cell in the portal's
  configuration, never one a registration claims. Usually a pipeline belongs
  to one Workstream and so to one tenant. When cells of two tenants name the
  same pipeline, a decision needs both tenants.
- **A pipeline that takes its approval only with a release receipt.** An
  approval of it is refused whoever asks, the `platform` role and the
  proposer of a change included (`REL-05`): an approval given through the
  portal would fail the execution. A rejection is not asked this rule and
  is taken as in every pipeline. What the portal reads to tell, and what
  it answers when it cannot tell, is in the section of that name.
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
- **A pause at another step changes no rule.** While the pipeline is paused
  at a manual approval that is not its production approval, and no
  production approval waits, a decision is refused as it is when nothing
  waits (`REL-02`, 409), and the sentence adds where the pipeline is paused.
  A production approval that waits beside such a pause is decided as always.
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
  pipeline, not the hold and the three reviews of a change set that the
  pipeline of a generated agent adds
  (`AssetsQualifiedBeforeRegistryRoles`, `ProdRegistryRolesPlanReview`,
  `ProdToolGatewayPlanReview`, `ProdRuntimeMemoryPlanReview`), not the
  `SecurityReview` of the Platform pipeline, and no approval of a pipeline
  no cell names (IAM_ACTIONS.md, section 15).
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

In the pipeline of a generated agent the execution then stops again, once
for each production stack, at the review of that stack's change set
(`ProdToolGatewayPlanReview`, `ProdRuntimeMemoryPlanReview`). Those reviews
are answered in the pipeline. An approval through the portal does not answer
them, and the portal says that the pipeline is paused there.

One set-up of that pipeline takes no approval from the portal: the managed
runtime canary, whose canary deploy takes the production approval only from
the approver the pipeline names and only with a release receipt as its
summary. The portal tells such a pipeline by its declaration and refuses an
approval of it (`REL-05`). A rejection through the portal is taken as
elsewhere ("A pipeline that takes its approval only with a release
receipt").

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
| Deployed to the production account by a deployment action before the approval | By the stage `RegistryRoles`: the stack `AgenticAI-<tenant>-<agent>-prod-RegistryRoles`. It holds the Workstream's production roles: the service role of the Tool Gateway with the list of tools it may invoke, the Registry validator role, the Gateway administration role and, with the pipeline's Runtime and Memory, the Runtime's execution role. Where an audit sink is configured, also the Workstream's observability stack of the production account. The stage then waits at an approval of its own, `GatewayPermissionReady`, which the portal does not answer. In the pipeline of a generated agent two more manual approvals stand before that deployment: the stage `Assets` ends with a hold (`AssetsQualifiedBeforeRegistryRoles`), and the change set of the production roles stack is reviewed before it is executed (`ProdRegistryRolesPlanReview`). The portal answers neither | Nothing |
| In the stage `Prod`, before the approval | With the evaluation gate: `EvaluationGate`, and `GoldenDatasetGate` where one is configured. Without it: nothing | `EvaluationGate`, and `GoldenDatasetGate` where one is configured |
| After the approval: what a rejection keeps from running | With the evaluation gate (the pipeline of a generated agent): `CanaryDeploy`, `CanarySoak`, then for each production stack its change set, the review of it at a manual approval (`ProdToolGatewayPlanReview`, `ProdRuntimeMemoryPlanReview`) and its execution. Without it: the deployment of the production stacks | `CanaryDeploy`, `CanarySoak`, then the deployment of the production stacks |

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

## A pause at a step the portal does not decide

A pipeline can hold more manual approvals than its production approval. The
blueprint's Workload pipeline holds these
(`pipelines/workload-pipeline-stack.ts`), named here as the pipeline service
names them:

| Stage | Action | In the pipeline of | What it holds back |
| --- | --- | --- | --- |
| `Assets` | `AssetsQualifiedBeforeRegistryRoles` | A generated agent with a Tool Gateway and the pipeline's Runtime and Memory | The stage `RegistryRoles`, after the release's files and images were published |
| `RegistryRoles` | `AgenticAI-<tenant>-<agent>-prod-RegistryRoles.ProdRegistryRolesPlanReview` | The same | The execution of the change set of the production roles stack |
| `RegistryRoles` | `GatewayPermissionReady` | Every Workstream with a Tool Gateway | What follows the roles, until the Platform pipeline has granted the Workstream's roles their tools |
| `Prod` | `AgenticAI-<tenant>-<agent>-prod-ToolGateway.ProdToolGatewayPlanReview` | A generated agent with a Tool Gateway and the pipeline's Runtime and Memory | The execution of the change set of the production Tool Gateway stack. It follows the production approval and the canary |
| `Prod` | `AgenticAI-<tenant>-<agent>-prod-RuntimeMemory.ProdRuntimeMemoryPlanReview` | The same | The execution of the change set of the production Runtime and Memory stack |

The portal decides none of them. The role of the release approval function
can answer the two production approval actions and no other
(IAM_ACTIONS.md, section 15), and no code of the portal holds a list of
these names. What the portal does is say that the pipeline is paused:

- **What counts as such a pause.** In the state of the pipeline
  (`GetPipelineState`): every action whose latest run is in progress and
  holds the member `token`, except the production approval (stage `Prod`,
  action `ProdGatewayApproval` or `ProdApproval`). The state names no
  category for an action, and the pipeline service gives a token to an open
  approval request and to nothing else, so that member is what tells a
  manual approval that waits from a build that runs. Only whether the member
  is there is looked at. Its value is not taken from the answer: it is not
  kept, compared, logged or sent, and no role of the portal could use it.
  The names are the pipeline's own, so a pipeline that is not the
  blueprint's, or one whose approvals were renamed, is read the same way.
- **What the read says.** `release_approval.state: "paused_elsewhere"`, and
  `paused_at` with one entry for each such action, in the order of the
  pipeline's stages and of the actions within a stage: `stage`, `action`,
  `execution_id` (the execution the stage holds) and `since`. At most 20
  are listed, and `paused_more` counts the rest. `detail` says the same in a
  sentence. Nothing is offered: `can_approve` and `can_reject` are false,
  both refusals are `null`, and `pending_approval` and `release_evidence`
  are `null`.
- **Since when.** `since` is the time the state gives for the action's
  latest run (`lastStatusChange`), and `null` when it gives none. No other
  request is made for it. For the production approval it was measured that
  an approval that still waits holds no such time in the state, and on
  5 December 2026 the same was measured for a step in a stage before
  `Prod`, so a client expects `null` and words the note without a time.
- **The production approval comes first.** When a production approval
  waits, the answer is `waiting` (or `not_decidable`) exactly as it is
  without the pause, and `paused_at` is empty: the page shows what can be
  decided. In the blueprint's pipeline that is the case when one execution
  waits at the production approval while a later one is paused in an
  earlier stage.
- **Who is told.** Everyone who reads the agent, whatever the role: it is a
  fact about the pipeline of the agent's cell, like the executions listed
  beside it. A caller who does not read the agent is answered 404 before
  anything is read of the pipeline, and learns nothing of a pause.
- **A decision while the pipeline is paused.** Refused by `REL-02` with
  409, as when nothing waits. The sentence adds where the pipeline is
  paused and names at most three steps. The refusal of a person who may
  decide is recorded in the release history once for each person, decision
  and execution, where the execution is the one that the first step of
  `paused_at` holds, as the pipeline names it. So a pause of a later
  execution is on record again, and a second step at which the same
  execution stops is not. A refusal at a pause does not stand for one that
  follows while the production approval of the same execution waits: the
  two are on record apart. The event names no execution: `execution_id` is
  that of a production approval that waited, and none did. A step whose
  stage names no execution is on record as when nothing waits ("The release
  history of a Workstream" says all of it). A caller without the role or
  without the pipeline's tenants is refused by `REL-01` before the state of
  the pipeline is read, and is told nothing of the pause.
- **What it does not see.** A pause in a pipeline whose execution mode is
  `PARALLEL`, where the state holds no token: the answer is then `none`. A
  stage whose inbound transition is disabled, a build that runs for a long
  time and an execution that failed are not manual approvals that wait, and
  are not said here. Nor is what became of the step: the portal does not
  say who answered it, or how.
- **How fresh it is.** As the rest of the state: kept for the cache's
  lifetime, so a step that was answered in the pipeline shows as paused for
  up to that long.

## A pipeline that takes its approval only with a release receipt

With the managed runtime canary (`agenticai/runtimeCanary`,
`docs/RUNTIME_CANARY.md` of the blueprint) a Workload pipeline takes its
production approval from one approver alone. The action `CanaryDeploy`,
which follows the approval in the stage `Prod`, reads the approval before it
starts the canary (`pipelines/runtime_canary_publication.py`,
`approved_pointer`). It goes on only when the execution holds exactly one
attempt of the action `ProdGatewayApproval`, that attempt succeeded, the IAM
user the pipeline's configuration names gave it, and its summary is the
pointer to the release receipt and nothing else. In every other case the
action fails, and the execution with it.

An approval through the portal meets none of that: the function answers
with its own role and with the summary of this contract. The canary deploy
would fail, and because exactly one attempt is taken, a retry of the stage
would not release that execution either: the release would have to start
again as a new execution. So the portal takes no approval of such a
pipeline (`REL-05`), and says so on the page before anybody asks.

- **What the portal reads to tell.** The declaration of the pipeline
  (`GetPipeline`), and one thing in it: whether the stage `Prod` holds an
  action named `CanaryDeploy` whose setting `EnvironmentVariables` names
  the variable `CANARY_PIPELINE_EXECUTION_ID`. The blueprint's pipeline
  source (`pipelines/workload-pipeline-stack.ts`) hands the action the id
  of its execution in that variable, and only with the managed canary. The
  action itself follows the approval in every Workload pipeline that has an
  evaluation gate, so its name alone tells nothing. An action of that name
  in another stage does not count, and neither does the variable on another
  action. Of the action only that setting is read
  (`configuration.EnvironmentVariables`), which is where the blueprint's
  pipeline source puts the variable. A pipeline that hands the action the
  variable another way, such as the member `environmentVariables` that an
  action of a pipeline of type V2 can carry, is not told apart from one
  that does not hand it over. The state of the pipeline holds no setting of
  an action, and the action executions of an execution that waits at the
  approval do not list an action that has not started, which is why the
  declaration is read. A conformance test of the blueprint
  (`tests/conformance/phase-34-portal-governed-decisions.test.ts`) fails
  when the pipeline source stops setting the variable only with the managed
  canary, or when the canary stops asking for the one attempt, the approver
  and the receipt.
- **What is kept of the declaration.** That answer and nothing else: the
  pipeline is of that kind, it is not, or it is not known. The function
  takes one more thing from it, the number of the version it is of. It
  compares that number with the version of the state and writes the two to
  its log when they are not the same ("Of which version it is", below). The
  declaration also holds the pipeline's service role, where its files lie
  and every setting of every action. None of that is kept, sent or logged.
  The two roles that read it can read it for the pipelines the cells name
  and for no other (IAM_ACTIONS.md, sections 1c and 15).
- **When it is read.** Only while a production approval waits and can be
  decided. The read API reads it with the action executions of that
  execution and keeps the answer for the cache's lifetime. The function
  reads it itself when it is asked for an approval, after `REL-02` and
  before anything else is looked up. A rejection reads no declaration.
- **Of which version it is.** The state and the declaration are two
  answers of the pipeline service, read one after the other, and a pipeline
  can be changed in between. Each answer names the version of the pipeline
  it is of: `pipelineVersion` in the state, `version` in the declaration
  (a whole number that the service raises with every change of the
  pipeline). The declaration is asked for by the name of the pipeline and
  for no version, so it is the pipeline as it is at that moment. Of the
  two parts of the portal, the function compares: it takes what the
  declaration says only when both answers name the same version, and
  otherwise the declaration does not tell (below). The read API does not
  compare. It keeps the two answers for the cache's lifetime, each from its
  own moment, and what it says is an offer that the function decides.
- **What the read says.** The state stays `waiting`, and `pending_approval`
  and `release_evidence` are what they are for any pipeline: the evidence
  and its hash do not depend on the kind of the pipeline. For a caller who
  may decide, `can_approve` is false and `approve_refusal` is
  `"this pipeline's canary takes a production approval only from the approver the pipeline names, with the release receipt as its summary; an approval given here would fail the execution, so none can be taken; a rejection can (REL-05-N)"`.
  `can_reject` is what it is elsewhere. No field was added: a client tells
  by the id of the rule at the end of the sentence. A caller who may not
  decide is told `REL-01-N`, as for any pipeline, and nothing about the
  kind of the pipeline.
- **What a decision is answered.** An approval: 403 with that sentence. It
  is recorded once in the release history for each person and execution,
  like every refusal of a person who may decide. Nothing is sent to the
  pipeline, and the approval still waits. A rejection is decided as in
  every pipeline.
- **When the portal cannot tell.** Three cases. In each, no approval is
  taken and a rejection is. *The declaration was read and does not tell*:
  it is not a declaration as the service describes one, or the setting
  `EnvironmentVariables` of that action is there and is not a JSON text of
  a list of objects that each have a name. That is never taken for a
  pipeline that asks for no receipt. The read says `can_approve: false` with
  `"whether this pipeline takes its production approval only with a release receipt is not known, so no approval can be taken; a rejection can (REL-05-N)"`,
  and the function answers an approval 409 with the same sentence, on
  record like the refusal above. *The declaration could not be read*, the
  request for it failed: the read says the same sentence and adds to
  `warnings` "Whether this pipeline takes its production approval only with
  a release receipt is not known: the declaration of the pipeline could not
  be read (`<error code>`). No approval is offered while that is so. A
  rejection can be taken." It does not keep that answer, so the next
  request asks again. The function reads for itself: when its own read
  fails it answers an approval 502 with the error code and decides nothing.
  That is in the function's log and not in the history, as it is for a
  state or a gate that could not be read. *The declaration is not of the
  version whose state was read*: the two answers name different versions,
  or one of them names none (a value that is no whole number counts as
  none). The token the function holds is of the version of the state, and
  what a declaration of another version says about the canary is not about
  that approval. The function answers an approval 409 with the sentence of
  the first case, on record in the same way, and writes both versions to
  its log. Nothing was sent to the pipeline, and a second request reads
  both answers again. The read does not show this case: it does not
  compare.
- **A rejection of such a pipeline is final for the execution.** A
  rejection fails the execution at the approval in every pipeline. In
  another pipeline the stage can be retried in the pipeline, and the
  approval then waits again. Here a retry cannot lead to a release: the
  canary takes exactly one attempt of the approval in the execution, and
  the rejected one is an attempt. A release starts again as a new
  execution. The page says so beside the Reject button.
- **Where the approval is given.** In the pipeline, by the approver the
  pipeline names, with the receipt (`docs/RUNTIME_CANARY.md` of the
  blueprint). The portal's page does not send anybody to the AWS
  CodePipeline console to approve such a pipeline: nobody but that
  approver can.
- **What the portal does not tell.** Who the approver is: the portal does
  not read the pipeline's configuration for it. Whether a pipeline that is
  not the blueprint's asks for a receipt in a way of its own: the mark is
  the blueprint's. And in the state `not_decidable` the declaration is not
  read, so the sentence of that state names the AWS CodePipeline console
  and does not say who may approve there. The blueprint's pipeline does not
  reach that state.

## What a decision does

One request, in this order:

1. The caller's role. A role that may not decide is refused (403) before
   anything is looked up.
2. The cell, in the function's own configuration, and the tenants of its
   pipeline. A cell that is not configured answers 404, and so does a cell
   whose pipeline belongs to a tenant the caller does not hold, with the same
   body. Nothing was read of the pipeline for either.
3. The state of the pipeline (`GetPipelineState`): which production approval
   waits, for which execution, the token the pipeline service asks for
   with an answer, and the version of the pipeline that the state is of.
   From the same answer, for the sentence of a refusal: the stage and the
   action of every other manual approval the pipeline is paused at.
4. `REL-02`. Then, for an approval, each only when the rule before it
   held: the declaration of the pipeline (`GetPipeline`, `REL-05`), which
   counts only when it is of the version of step 3, the approvals of the
   Workstream's proposals in the last 30 days (`REL-03`)
   and, in a pipeline that has an evaluation gate, the runs of the gate in
   that execution (`ListActionExecutions`, `REL-04`). A rejection reads
   none of the three.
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
The token of a manual approval the portal does not decide is not taken from
the state at all, by the read or by the function: that the state holds one
tells that the action waits, and nothing more is done with it.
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
| A refusal of a person who may decide (`REL-02` to `REL-05`) | the same | `result` | `denied` | `reason`: the rule's sentence |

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

A refusal is written once for each person, decision, rule and execution,
and logged after that. Which execution that is depends on what the state of
the pipeline says when the request is refused:

| The state of the pipeline | The execution a refusal is on record for |
| --- | --- |
| A production approval waits (whatever the rule that refuses) | The execution whose production approval waits |
| No production approval is in progress, and the pipeline is paused at another manual approval (`paused_elsewhere`) | The execution that the first step of `paused_at` holds, apart from a wait of that execution at its production approval. None when the state names no execution for the stage of that step |
| Nothing waits at all (`none`) | None: once for the person, the decision and the rule |
| A production approval is in progress and cannot be decided here (`not_decidable`), with or without a pause beside it | None, as when nothing waits |

"None" is one and the same key. A person who was refused once while nothing
waited is therefore not on record a second time when nothing waits again, or
when an approval cannot be decided, and is on record again at the pause of
an execution. A pause is on record apart from a wait: a person who was
refused at the pause of an execution is on record again, by the same rule,
while the production approval of that execution waits. The execution is
always the one the pipeline names, never the one the request names: a person
cannot add an event with every execution id they make up. The event carries
`execution_id` only in the first row of the table. What makes the "once"
hold is a mark in the same partition (`ONCE#<hash>`), written before the
event with the condition that it does not exist. An intent whose result is
missing means that the function was cut off after it told the pipeline, or
before: the pipeline's approval tells which.

In the history: every decision that was sent, every failure of the answer,
and the refusals by `REL-02` to `REL-05`. In the function's log only, with
a `request_id`: a refusal for the role or the tenant, a cell that is not
configured or names no pipeline, a state, a declaration or a gate that
could not be read, and a history of proposals that could not be read or
does not say who proposed.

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
  state: "not_active" | "no_pipeline" | "not_readable" | "none" | "not_decidable" | "paused_elsewhere" | "waiting";
  detail: string | null;         // a sentence for every state but "none" and "waiting"
  error_code: string | null;     // with "not_readable": the error code and nothing else
  can_approve: boolean;          // false unless state is "waiting"
  can_reject: boolean;
  approve_refusal: string | null;   // why not, with the rule's id; null when the caller may, and when nothing waits
  reject_refusal: string | null;
  attestation_required: boolean;    // an approval needs evidence_attested: the pipeline has no EvaluationGate action
  paused_at: ReleasePause[];        // with "paused_elsewhere": where the pipeline is paused, in its own order; [] in every other state
  paused_more: number;              // how many more such steps there are than paused_at lists (it lists at most 20)
}

// A manual approval the pipeline is paused at and the portal does not decide. Nothing here can be sent back.
interface ReleasePause {
  stage: string;                 // as the pipeline names it, for example "RegistryRoles"
  action: string;                // as the pipeline names it, for example "GatewayPermissionReady"
  execution_id: string | null;   // the execution the stage holds; null when the state does not name one
  since: string | null;          // lastStatusChange of the action's latest run; null when the state gives none, which is usual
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
| `none` | No production approval waits, and the pipeline is paused at no other manual approval | The state |
| `paused_elsewhere` | No production approval waits, and the pipeline is paused at a manual approval the portal does not decide. `paused_at` says where and `detail` says it in a sentence. Nothing can be decided here: the step is answered in the pipeline | The state, and nothing else of the pipeline on that account |
| `not_decidable` | A production approval is in progress and cannot be decided through the portal: the pipeline gives no token for it, or more than one waits. Decide it in the AWS CodePipeline console | The state |
| `waiting` | One waits. `pending_approval` and `release_evidence` describe it | The state, the declaration of the pipeline, the action executions of that execution, and the two histories below |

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
- **Where the pipeline is paused.** `release_approval.paused_at`, from the
  state alone ("A pause at a step the portal does not decide"). It is the
  same for every caller who reads the agent. A client shows it as a note
  with no way to decide, and does not build a request from it: the names
  are text of the pipeline.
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
  is true. In a pipeline that takes its approval only with a release
  receipt, and in one whose declaration does not tell, `can_approve` is
  false for everybody who may decide (`REL-05-N`) and `can_reject` is not
  changed by it.
- **The decisions listed.** `release_decisions` holds the newest 50 events
  of the release history of the agent's Workstream, with who asked and why,
  refusals of people who may decide included. Every caller who reads the
  agent is shown them, as every caller who reads a registration is shown its
  history.
- **How fresh it is.** The state of a pipeline is kept in the process for
  `PORTAL_CACHE_TTL_SECONDS` (30 by default), like the executions beside it,
  and with it what the declaration of the pipeline and the action
  executions of the execution that waits said: one read of each for a
  pipeline, whoever asks, in that time.
  The release decisions are read when they are asked for. When the newest
  of them is newer than what was kept of the pipeline, the pipeline is read
  again, once: a person who has just decided in the portal is not shown the
  approval as waiting. An approval that was answered in the console shows
  after the cache's lifetime, and so does a pause that was answered in the
  pipeline. The approved proposals of a Workstream are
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
  (`REL-03-N`), a rejection is. A declaration that could not be read: a
  warning, an approval is not offered (`REL-05-N`), a rejection is, and
  the answer is not kept. Release decisions that could not be read: a
  warning, and an empty list.

## Action endpoints (release approval function)

### `POST /agents/{agent_id}/release/approve` and `POST /agents/{agent_id}/release/reject`

`{agent_id}` is `pending_approval.cell.agent_id`. Body:
`ReleaseDecisionInput`. Returns 200 with `ReleaseDecisionResult`.

| Code | Meaning | `detail` |
| --- | --- | --- |
| 200 | The pipeline took the answer | (a `ReleaseDecisionResult`) |
| 401 | No bearer token, or one the function does not accept. The function verifies the token itself | `"Not authenticated"` |
| 403 | No mapped group; or the role (`REL-01-N`), the proposer rule (`REL-03-N`) or the evaluation gate or the missing attestation (`REL-04-N`) refused it; or the approval is of a pipeline that takes its production approval only with a release receipt (`REL-05-N`) | The rule's sentence, for example `"a release decision requires the approver, security or platform role; principal holds 'developer' (REL-01-N)"` |
| 404 | No cell with this tenant, agent id and environment is configured; or the pipeline belongs to a tenant the caller does not hold. Also any path or method this function does not serve | `"Agent not found"` or `"Not found"`. The first has no `action` and no `request_id` |
| 409 | No production approval waits, also while the pipeline is paused at another manual approval, which the sentence then names; another execution waits than the one that was reviewed; the approval cannot be decided through the portal; it was answered or expired between the read and the answer (all `REL-02-N`). Also: the cell names no pipeline; the pipeline no longer has the approval; who proposed the approved changes could not be established; the declaration of the pipeline does not tell whether it takes its production approval only with a release receipt, or is not of the version of the pipeline whose state was read (`REL-05-N`, an approval only) | A sentence to show the user |
| 422 | The body or the agent id is invalid | A list of `{ loc, msg, type }` |
| 500 | The function is not configured | `"Portal configuration error: ..."` |
| 502 | The state of the pipeline, its declaration (for an approval) or the evaluation gate could not be read (nothing was decided); the pipeline service refused the answer (nothing was decided); or it is not known whether the pipeline received the answer | A sentence that says which |
| 503 | The audit trail could not be read or written, or the identity provider's signing keys could not be fetched, so nothing was sent to the pipeline | A sentence to show the user |

Notes for the UI:

- **Send back what was shown.** `tenant_id`, `environment` and the agent id
  of the path from `pending_approval.cell`, `execution_id` from
  `pending_approval`, `evidence_sha256` from `release_evidence`.
- **A 409 with `REL-02-N` means that the release changed.** Read the release
  evidence again and show what waits now, or where the pipeline is paused.
  While it is paused at a step the portal does not decide, the sentence is
  `"no production approval of this agent's pipeline waits for a decision; the pipeline is paused at the manual approval GatewayPermissionReady in stage RegistryRoles, which is answered in the pipeline and not in the portal (REL-02-N)"`.
  The names in it are the pipeline's: read the rule's id at the end of the
  sentence, where every refusal has it.
- **A refusal with `REL-05-N` is about the pipeline, not about the person.**
  Do not head it as a lack of authority, and do not send the person to the
  AWS CodePipeline console to approve there: only the approver the
  pipeline names can. Keep Reject open where `can_reject` is true, and say
  beside it that a rejection of such a pipeline is final for the
  execution.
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
tenant), `REL-02-N` (nothing waits, with or without a pause at another
step; another execution waits; the approval cannot be decided here; or it
was answered in the meantime), `REL-03-N` (the
proposer of an approved change; or who proposed could not be established),
`REL-04-N` (the evaluation gate did not succeed, did not run or could not be
read; or the attestation is missing), `REL-05-N` (the pipeline takes its
production approval only with a release receipt; or its declaration does
not tell). The reasons of an allowed decision name the rules that held as
`REL-01-P` to `REL-05-P`.

**What a client says above a 403.** Two of the rules refuse a caller for who
the caller is: `REL-01` (the role and the tenant) and `REL-03` (the proposer
of an approved change). They are `AUTHORITY_RULES` in
`portal_api/release.py`, one line a client's tests can read. `REL-04` and
`REL-05` refuse for what the pipeline is, or is at that moment, whoever
asks: the caller holds the authority, and the heading over such a refusal
must not say otherwise. Every refusal's sentence ends with the id of its rule in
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
  which holds three reads of the pipelines the cells name (their state,
  their declaration and their action executions), the answer to the two
  production approval actions of each, and the audit table under the
  leading keys `RELEASE#*` (write) and `PROPOSALS#*` (read). It holds no
  registry action and assumes no role in a cell.
- Each of the two routes has a request budget of its own at the API (25
  requests per second, burst 50, the size of the budget the reads share),
  which no other route can use up, and the function runs at most two
  requests side by side. A request is counted before the function decides
  who may act, and a refusal costs no call to another service until the
  caller is known to hold the role and the pipeline's tenants.
- The read function is told `PORTAL_RELEASE_APPROVAL=true` and its role
  gains `codepipeline:GetPipelineState` and `codepipeline:GetPipeline` on
  the pipelines the cells name. Without the opt-in none of the three
  exists. Where the pipeline is paused is read from the state: no
  statement of a role was added or widened for it. Whether the pipeline
  takes its approval only with a release receipt is read from the
  declaration, which is what the second action is for. While an approval
  waits it also lists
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

Read in the model of the AWS CodePipeline API that the pinned AWS SDK
carries (botocore 1.43.127, 4 December 2026), for the pause at another
step:

- The state of a pipeline names no category and no provider for an action.
  An action's state holds `actionName`, `currentRevision`, `latestExecution`,
  `entityUrl` and `revisionUrl`, and its latest execution holds
  `actionExecutionId`, `status`, `summary`, `lastStatusChange`, `token`,
  `lastUpdatedBy`, `externalExecutionId`, `externalExecutionUrl`,
  `percentComplete`, `errorDetails` and `logStreamARN`.
- `token` is "the system-generated token used to identify a unique approval
  request", and "the token for each open approval request can be obtained
  using the GetPipelineState command". That is what the read rests on when
  it takes an action in progress that holds the member for a manual
  approval that waits. `tests/test_release_rules.py` holds the two lists
  above and that sentence against the model, so a change of the SDK's model
  is seen.
- The names of a stage and of an action are made of letters, digits and
  `.`, `@`, `-` and `_`, at most 100 of them. The read keeps those
  characters of a name and no more than 100 of them, and says "not named"
  where nothing is left, so a name is plain text whatever a pipeline
  service answers.

Read in the AWS CodePipeline User Guide and the Service Authorization
Reference, and in the model of the API that the pinned AWS SDK carries
(botocore 1.43.127), on 4 December 2026, for a pipeline that takes its
approval only with a release receipt:

- `GetPipeline` returns the declaration of a pipeline (`pipeline`): its
  `stages`, each with a `name` and its `actions`, and each action with a
  `name`, its type (`actionTypeId`), its `runOrder` and its settings
  (`configuration`, text by text). The model requires the names and the
  two lists. The declaration also holds the pipeline's `roleArn` and its
  artifact store. The action is a read ("Grants permission to retrieve
  information about a pipeline structure") and is authorized against the
  pipeline.
- The setting `EnvironmentVariables` of an AWS CodeBuild action "takes the
  form of a JSON array of environment variable objects", each with a
  `name`, a `value` and optionally a `type` (User Guide, "AWS CodeBuild
  build and test action reference"). A setting of any other form is read
  as not telling. `tests/test_release_rules.py` holds the request, an
  answer of that form and the members above against the model.

Read in the blueprint's own source on 4 December 2026, and held there by a
conformance test
(`tests/conformance/phase-34-portal-governed-decisions.test.ts`):

- `pipelines/workload-pipeline-stack.ts` sets the environment variable
  `CANARY_PIPELINE_EXECUTION_ID` on the step `CanaryDeploy`, and on
  `CanarySoak`, only when the managed runtime canary is configured
  (`runtimeCanary`). That configuration needs the pipeline of a generated
  agent with its evaluation gate, so the approval is `ProdGatewayApproval`,
  and it names the approver as an IAM user of the pipeline's account. The
  step `CanaryDeploy` follows the approval with the canary and without.
- `pipelines/runtime_canary_publication.py` (`approved_pointer`) asks for
  exactly one attempt of `Prod`/`ProdGatewayApproval` in the execution,
  for its status `Succeeded`, for the approver as the one who gave it, and
  for a summary that is the pointer to the receipt and nothing else.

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

Measured on a deployed portal on 5 December 2026, on the builds of commits
`061831e` and `b54004e`, with that fixture and one more manual approval,
`GatewayPermissionReady` in a stage before `Prod`, which stands for a step
the portal does not decide (the same module with
`PORTAL_RELEASE_HOLD_STAGE` and `PORTAL_RELEASE_HOLD_ACTION`; on each build
12 checks passed, and the check of the release receipt was skipped). What
follows was the same on both builds:

- While an execution waited at that step, the latest run of the step in the
  state of the pipeline held `token`, as that of the production approval
  does, and no `lastStatusChange`.
- The read answered `release_approval.state: "paused_elsewhere"` with one
  entry in `paused_at`: the stage, the action and the execution as the state
  of the pipeline names them, and `since: null`. `paused_more` was 0,
  `detail` named the stage and the action, and nothing was offered.
- The three people who may decide a release of that pipeline, the developer
  and the read-only person were each answered the same. A person who does
  not read the agent was answered 404, as for an agent that does not exist.
- An approval and a rejection that a person who may decide sent meanwhile
  were each refused 409 with `REL-02-N` and with the stage and the action
  in the sentence. Each was sent twice and is in the release history once,
  with no execution named. A person whose role may not decide was refused
  403 with `REL-01-N` and was told nothing of the pause. The step waited
  afterwards as before, under the same action execution.
- Once the step was answered in the pipeline, with the operator's
  credentials, the read answered `waiting` for the production approval of
  that execution, and `paused_at` was empty.
- An approval through the portal was then taken, and the state of the
  pipeline showed the action as answered, with the portal's summary, within
  0.2 seconds of the portal's answer. So the declaration of the pipeline
  was read and told that the pipeline asks for no receipt.
- As IAM evaluates the function's deployed role: it may read the
  declaration of the fixture (`codepipeline:GetPipeline`) as well, and it
  may not answer the fixture's step before `Prod`. The rest was as on
  30 November 2026.

Measured on the same day and on the same two builds, with a marker in the
fixture as well: an action named `CanaryDeploy` behind the approval of
`Prod`, with the environment variable `CANARY_PIPELINE_EXECUTION_ID`, of a
build project that does not exist (the same module with
`PORTAL_RELEASE_RECEIPT=1`; on each build 10 checks passed and 3 were
skipped: the two that need an approval to be taken, and the one on a
decision that was taken once). What follows was the same on both builds:

- The read answered `waiting` for the approval, with its evidence, to each
  of the three people who may decide: `can_approve: false`,
  `approve_refusal` the sentence that ends in `REL-05-N`, `can_reject: true`
  and no warning about the declaration. So the read role read the
  declaration (`codepipeline:GetPipeline`).
- An approval that each of the three sent, twice and without
  `evidence_attested`, was refused 403 with that sentence, which is the
  function's answer for a declaration that it read and that tells. Each
  refusal is in the release history once, under the execution that waited.
  Nothing was answered in the pipeline: the approval waited afterwards
  under the same action execution.
- A rejection was taken, and the execution failed at the approval.
- The marker action did not run in that execution, before the rejection or
  after it: the actions that ran were the source, the step before `Prod`
  and the approval.
- At the step before `Prod` the module sent the rejection alone, which was
  refused with `REL-02-N` as above.

The marker was taken out of the fixture after the run, on both builds.

Not validated live, of the pause at a step the portal does not decide
(`release_approval.state: "paused_elsewhere"`, `paused_at`, and the refusal
that names the pause): any of the five manual approvals of the blueprint's
pipeline, a pause while a production approval waits, and two pauses at once.
The part was written on 4 December 2026, and the measurement above reaches
one step of a fixture. Every statement about it in this document is held by
tests on a stand-in that answers as the model above describes the state:
one test for each of the five manual approvals of the blueprint's pipeline,
with and without a production approval that waits, two pauses at once, and
the refusal (`tests/test_release_rules.py`, `tests/test_release.py`,
`tests/test_release_read.py`). The live module holds one check for it, the
first of its run, which runs only when `PORTAL_RELEASE_HOLD_STAGE` and
`PORTAL_RELEASE_HOLD_ACTION` name a second manual approval of the fixture
pipeline, in a stage before `Prod`
(`PORTAL_RELEASE_OTHER_APPROVAL=<stage>/<action>` says the same). It holds
what the portal says to the names the state of the pipeline gives, and
it is skipped when a production approval already waits as the run begins,
because the portal then shows that approval. The module then answers that
step itself, in the pipeline and with the operator's credentials, so that
an execution reaches its production approval.

Not validated live, of the refusal of an approval of a pipeline that takes
it only with a release receipt (`REL-05`): a Workload pipeline with the
managed runtime canary, a declaration that does not tell, one that cannot
be read, and one of another version than the state. The part was written on
4 December 2026, and the measurement above reaches a fixture whose marker
declares the mark and runs no canary. Every statement about it in this
document is held by tests on a stand-in that declares a pipeline as the
model above describes a declaration: the reading of a declaration that
tells, one that does not and one that cannot be read, the rule and its
place among the others, the three answers of the function with nothing
sent to the pipeline, and the read (`tests/test_release_rules.py`,
`tests/test_release.py`, `tests/test_release_read.py`,
`tests/test_release_wire.py`). The live module holds a check for it, which
runs only when `PORTAL_RELEASE_RECEIPT=1` says that the fixture pipeline
holds a marker: an action named `CanaryDeploy` behind its approval, with
that environment variable, of a build project that does not exist. So that
check says what the portal does with a pipeline that declares the mark, and
no more. It does not run a canary, and it does not show that a real canary
refuses an approval given through the portal: that rests on the
blueprint's source, as read above. On a fixture that holds
the marker the module has no production approval taken by any path, with
the variable and without it: the checks that need one are skipped, the
approvals it sends to be refused go without `evidence_attested`, and the
run ends with a rejection through the portal. It sends such an approval
only after the read has answered `attestation_required: true` for the
execution that waits. At a pause the read does not say so, and there the
module sends the rejection alone on such a fixture. A pipeline is no
fixture when one of its actions is named `EvaluationGate`, the name by
which alone the portal finds a gate and its run
(`evaluation_gate.in_pipeline`), or when one of its stages declares
conditions or blockers.

To be measured on a deployed portal, with a fixture pipeline:

- That a manual approval that waits under another name in the stage
  `Prod`, behind the production approval, as the two reviews of a
  production change set are, holds `token` in the state of the pipeline and
  is reported as the step in a stage before `Prod` was (above). The live
  module's check does not reach such a step: that stays to be measured on a
  Workload pipeline.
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
  function's role is refused by IAM. In the runs of 5 December 2026 the
  fixture held an action of that name, in a stage before `Prod`. No such
  request was sent with the function's role: IAM was asked to evaluate the
  role (above).
