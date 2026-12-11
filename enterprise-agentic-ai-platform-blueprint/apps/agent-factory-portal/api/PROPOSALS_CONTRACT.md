# Agent Factory Portal: change proposals contract

Two things about a Workstream can be proposed in the portal: the mode of the
policy engine of its Tool Gateways (`LOG_ONLY` to `ENFORCE`, or back), and
the tools it subscribes to. One person proposes. A second person approves or
rejects. The person who proposed can take the proposal back while it waits.

**An approval yields a change descriptor and nothing else.** A change
descriptor is a JSON document that says what to change and who agreed, by
role. The portal holds no credential of any repository, opens no pull
request, calls no repository host, and changes nothing that is deployed: no
cell, no Registry, no pipeline. The descriptor is on the proposal from then
on, and the read API serves it as a file
(`GET /proposals/{proposal_id}/descriptor`). The page offers it as a download
and, where the deployment names a repository
(`agenticai/portalOnboardingRepository`), a link that opens the repository
host's own new-file page with the path and the descriptor filled in, under
the person's own identity.

**A descriptor takes effect only when it is merged in the repository and the
Workload pipeline of the Workstream has run with the new value.** Today that
pipeline takes neither value from a file of the repository. It takes both
from CDK context that its stack was deployed with:

| Change | Context key | How the value reaches a run of the pipeline today |
| --- | --- | --- |
| Policy mode | `agenticai/gatewayPolicyEngineMode` | `bin/agentic-ai-platform.ts` reads it (`OFF` when it is not set), and `pipelines/workload-pipeline-stack.ts` writes it into the Synth step as a `--context` argument. One value for both stages |
| Tool subscriptions | `agenticai/gaRegistryExpectedToolIds` | `bin/agentic-ai-platform.ts` reads the JSON list, and `pipelines/workload-pipeline-stack.ts` writes it into the Synth step as a `--context` argument and into the command of `pipelines/resolve_ga_registry_context.py` as `--expected-tool-id` arguments. One list for both stages |

No file of the repository sets either: `cdk.json`, which is under version
control, names neither key, and `cdk.context.json` is not under version
control. So merging a descriptor changes no run of the pipeline by itself.
The person who operates the pipeline deploys the Workload pipeline stack
again with the new value, and the change is in effect when the pipeline has
then run. Every descriptor says so itself (`effect` and
`where_the_pipeline_takes_the_value`), and so do the answer to a proposal
that was recorded and the answer that hands a descriptor out (`note`). A
pipeline that reads the two values from a file of the repository is not
built. `tests/test_proposal_rules.py` holds these sentences to the
blueprint's sources and fails when the pipeline changes.

Change proposals are an opt-in of the deployment
(`agenticai/portalChangeProposals=true`, which needs governed actions).
Without it the two functions and their four routes do not exist, the three
reads answer 404 with `detail` "Change proposals are not switched on in this
deployment.", and `/users/me` offers nothing.

All paths are under `/api/v1`. Requests carry `Authorization: Bearer <token>`
and, through the portal's distribution, `X-Portal-Caller`, as every route but
`GET /health` and `GET /users/me` does (README, "The gateway authorizer" and
"The caller key"). Each function verifies the token itself and takes nothing
from what the authorizer passed on.

## Who may do what

| Action | `policy_mode` | `tool_subscription` | Also required |
| --- | --- | --- | --- |
| propose | `security` or `platform` | `developer` or `platform` | The caller holds the tenant of the Workstream; the rules about what is deployed hold (below) |
| withdraw | the same | the same | The caller made the proposal, and it still waits |
| approve | `security` or `platform` | `approver`, `security` or `platform` | The caller holds the tenant; the caller did not make the proposal; it still waits; the rules about what is deployed hold again |
| reject | the same as approve | the same as approve | The caller holds the tenant; the caller did not make the proposal; it still waits |

The role lists are `PROPOSE_POLICY_MODE_ROLES`,
`PROPOSE_TOOL_SUBSCRIPTION_ROLES`, `DECIDE_POLICY_MODE_ROLES` and
`DECIDE_TOOL_SUBSCRIPTION_ROLES` in `portal_api/authorities.py`.
`/users/me` says what the caller's role may do at all: `can_propose` (the
role may propose a change of some kind) and `can_decide_proposals` (the role
may decide one of some kind). Both are `false` in a deployment that takes no
proposals. Neither says anything about a tenant: that is decided for each
Workstream.

**What a client offers.** What a caller reads is wider than what the caller
acts for: a member of a `security` group reads every Workstream of the
fleet and holds only the tenants the tenant map gives that group. So a
client does not offer a proposal for every Workstream it can list:

- **The tenants.** `registration_tenants` of `/users/me` names the tenants
  the caller acts for: `["*"]` is every tenant (the `platform` role), a
  list is those tenants and no other, and an empty list is none. It is
  `null` only where the read API was given no tenant map: the profile then
  does not say, and the function decides. They are
  the tenants PRO-02 passes, by the same code
  (`tests/test_review_wave5_proposals.py` holds the two equal). A form
  lists a Workstream, and a page draws a link that opens the form for one,
  only when the Workstream's tenant is among them.
- **The Workstream's Tool Gateways.** PRO-04 (a tool to remove), PRO-05 and
  PRO-08 are decided on the gateways of the Workstream, not on those of its
  tenant: the gateways whose `tenant-id` and `agent-id` tags name it. A
  gateway whose tags hold the `tenant-id` key in more than one spelling
  names no tenant, here and in the read API alike. A row
  of `GET /mcp-servers` carries both as `tenant_id` and `agent_id`. A client
  that shows the policy mode, the promotion check or the removable tools
  beside a Workstream filters by both; by the tenant alone it shows the
  check of another Workstream of the tenant. A reference row (a gateway of
  another tenant) carries neither.
- **A 404 of `POST /proposals` is about the Workstream**, never about a
  proposal: none exists yet. It says "Workstream not found" for a
  Workstream that is not configured and for one of a tenant the caller does
  not act for, alike. A client words it so.

The rules, in `portal_api/proposals.py` (pure):

| Rule | What it asks | Refused with |
| --- | --- | --- |
| PRO-01 | The role may propose, or decide, a change of this kind | 403 (`PRO-01-N`), before anything is looked up where the request alone says it |
| PRO-02 | The caller holds the tenant of the Workstream: the tenant the cells' configuration gives it, never one a registration claims. `platform` holds every tenant | 404, the answer of a Workstream or a proposal that does not exist |
| PRO-03 | Approve and reject: the caller is not the person who made the proposal, by the token's subject. `platform` does not bypass it | 403 (`PRO-03-N`) |
| PRO-04 | Tool subscriptions: every tool to add has an `APPROVED` record of the Platform Registry, and every tool to remove is served by a Tool Gateway of the Workstream now | 403 (`PRO-04-N`), naming the tools |
| PRO-05 | A promotion (`LOG_ONLY` to `ENFORCE`): the promotion check of every Tool Gateway of the Workstream was read. `clean` passes. `would_deny` passes only when the proposer acknowledged the denials (`acknowledge_denies`). `no_traffic` and `not_readable` are refused | 403 (`PRO-05-N`) |
| PRO-06 | Propose: the Workstream has fewer than 10 proposals that wait, and no change of the policy mode among them when this one is such a change | 403 (`PRO-06-N`) |
| PRO-07 | Withdraw: the caller is the person who made the proposal | 403 (`PRO-07-N`) |
| PRO-08 | The policy mode: `from` is the mode the reader reports now for every Tool Gateway of the Workstream, and there is at least one | 409 (`PRO-08-N`) |

- **The order.** Propose: PRO-01, PRO-02, PRO-06, then PRO-04 for tools, or
  PRO-08 and PRO-05 for the policy mode. Approve: PRO-01 for a decision at
  all, PRO-02, PRO-01 for the kind of the proposal, PRO-03, that the
  proposal waits, then PRO-04, or PRO-08 and PRO-05. Reject: the same, and
  it stops after the proposal waits. Withdraw: as reject, with PRO-07 in the
  place of PRO-03. The first that fails decides.
- **Asked twice.** PRO-04, PRO-05 and PRO-08 are asked when a proposal is
  made and again when it is approved, against what is deployed at that
  moment. A rejection and a withdrawal need none of them, so a proposal that
  can no longer be approved can still be rejected or taken back.
- **The acknowledgement is the proposer's.** Only the request that makes a
  proposal can carry `acknowledge_denies`. When the check counts denials at
  the approval and the proposal does not hold the acknowledgement, the
  approval is refused and says to reject the proposal and propose again.
- **An acknowledgement is of denials that were counted.** It is recorded
  only with a check whose verdict is `would_deny`. Sent with a check that
  counted no denial, the request is taken and `acknowledged` is `false`:
  nobody was shown a denial, so nothing was acknowledged, and an approval
  that then finds denials is refused as above. A proposal that was stored
  with a clean check and `acknowledged: true` before this rule is read the
  same way. An acknowledgement that was given on denials still stands when
  the approval counts more of them: the counts of that moment are in
  `decision_check` and in the descriptor.
- **A change of mode that is not a promotion** (`ENFORCE` to `LOG_ONLY`)
  needs no promotion check and holds none.
- **What cannot be proposed.** Attaching a policy engine (`OFF` to
  `LOG_ONLY`) and removing one: they need the role names of each account,
  which stay with the people who operate the pipeline.

## What is checked against what is deployed

Three reads, each made only for a change that needs it
(`portal_api/actions/proposal_checks.py`):

| Read | For | With |
| --- | --- | --- |
| The tool records of the Platform Registry | A tool to add (its `APPROVED` record), and a tool to remove (which record a gateway's target stands for) | The function's own role |
| The Tool Gateways of the Workstream: their policy mode and the tools they serve | A change of the policy mode, and a tool to remove | The reader role of each cell of the Workstream |
| The promotion check of each of those gateways, by the code that serves `GET /mcp-servers/{id}/promotion-check`, over its default window of 7 days | A promotion | The same reader role |

- **Which gateways are a Workstream's.** Those that run in the account and
  Region of one of the Workstream's cells and whose own `tenant-id` and
  `agent-id` tags name the Workstream, as the blueprint's Workstream gateway
  stack tags them. In an account several tenants share, nothing else says
  whose a gateway is; one whose tags name nobody is not looked at. A gateway
  whose tags hold the `tenant-id` key in more than one spelling, compared
  without regard to case (`tenant-id` beside `Tenant-Id`), names no tenant,
  whatever the values are: it is nobody's, as the read scope and
  containment have it (`tenant_tag` in `portal_api/authorities.py`).
- **A cell is asked only where its account lets the two functions in.** The
  cell's account deploys its fleet reader with
  `agenticai/portalProposalChecks=true`, and the portal is told so
  (`"proposalChecks": true` on a cell of that account in
  `agenticai/portalCells`). For any other cell the functions hold no role
  and ask for nothing: the request is refused with 409 and a sentence that
  names the environment and the switch, and no call is made in that account.
  A proposal that only adds tools needs no cell.
- **Nothing is concluded from a list that may be incomplete.** A gateway, a
  target, a gateway's tags or a tool record that cannot be read stops the
  check with 502, and nothing is recorded. A gateway that was silently left
  out would read as one that is not there.
- A promotion check that cannot be read does not fail the request: it says
  `not_readable` itself, which PRO-05 refuses.

## A proposal

**Its id** is `<tenant>.<agent id>.<serial>`, for example
`ws1.travel-agent.20261130T101500Z-0123456789ab`. The serial is the second
the proposal was made and twelve hexadecimal digits, so ids of one
Workstream sort by that time. The id names the Workstream, so a proposal is
found by its id without a search, and a caller who does not hold that tenant
is answered before anything is read. A client treats it as an opaque string
of at most 320 characters.

**Its status** is `proposed` (it waits for a decision), `approved`,
`rejected` or `withdrawn`. Only `proposed` changes, and only once.

**What it is made of.** Four items of the audit table, each written once
with the condition that it does not exist, in the two partitions of its
Workstream:

| Item (sort key) | Partition | Written by | Holds |
| --- | --- | --- | --- |
| `MADE#<serial>` | `PROPOSAL-REQUESTS#<tenant>/<agent id>` | proposer function | The proposal as it was made: kind, change, reason, who proposed, and for a promotion the check as it stood |
| `WITHDRAWN#<serial>` | the same | proposer function | The claim of a withdrawal |
| `VERDICT#<serial>` | `PROPOSALS#<tenant>/<agent id>` | change approver function | The claim of a decision: approve or reject, who decided, and for an approval the change descriptor and the check as it stood |
| `STANDS#<serial>` | the same | change approver function | The confirmation that the decision stands |

Each function's role can write its own partition and not the other's (IAM
condition `dynamodb:LeadingKeys`), so the function that records a proposal
cannot record its approval, and the function that records an approval cannot
make the proposal it approves. That is why there are two functions with two
roles: a decision on a proposal is nothing but an entry of the audit table,
IAM can hold a write to a partition and to nothing finer, and with one role
for both halves the two-person rule would hold in code alone.

### How a proposal is settled

Two functions settle a proposal, in two partitions, and no write spans both.
Each therefore claims first and looks for the other's claim afterwards, with
a strongly consistent read:

1. The request reads the proposal and applies the rules.
2. It writes its `intent` event.
3. It writes its claim (`VERDICT#` or `WITHDRAWN#`). Of two requests that
   claim the same thing the first gets it. The other is answered 409 and
   records that it failed.
4. It looks for the other function's claim. A decision that finds a
   withdrawal does not stand, and a withdrawal that finds a decision does
   not stand: 409, recorded as failed.
5. A decision that found no withdrawal writes its confirmation (`STANDS#`).
6. It writes its `result` event and answers.

Of a decision and a withdrawal that claim at the same moment at least one
sees the other, so never both stand. What a proposal is follows from its
four items, in this order (`portal_api/proposals.py`, `State.status`):

1. A decision that was confirmed decides: `approved` or `rejected`.
2. Else a claim of a withdrawal says `withdrawn`. That holds as well when a
   decision was claimed beside it and never confirmed: nobody was told that
   it stands.
3. Else a claim of a decision decides, confirmed or not: nothing contests
   it, and what is missing is only its confirmation.
4. Else the proposal waits: `proposed`.

- **Both can be void.** When each sees the other's claim, neither request is
  told that it stands, the proposal reads `withdrawn`, and no descriptor
  exists. The proposer proposes again.
- **For a moment a read can change.** Between a decision's look and its
  confirmation, a withdrawal can be claimed. A read in that moment says
  `withdrawn`, and the next one `approved` or `rejected` once the
  confirmation is written. Nothing else changes a status that is not
  `proposed`. The answer to the person who approved is given after the
  confirmation.
- **A write that was sent twice is the request's own.** The SDK sends a
  write again when its answer was lost. The second try is refused by the
  condition, so the function reads the item and takes it for its own when it
  carries the request's id.
- **An outcome that is not known is said so** (502, below), and the
  proposal's status says what became of it.
- **An approval reads the proposal once more** after its checks, which ask a
  cell and take their time, and before it writes anything.
- PRO-06 counts the proposals that wait among the newest 1,000 of the
  Workstream, when the request reads them: more than a list shows, so that
  proposals which are made and withdrawn again do not push the ones that
  wait out of the count. **A Workstream that holds more than 1,000
  proposals takes no further one** (403, `PRO-06-N`): the count would be of
  a part, and the rule refuses rather than guess. Nothing removes a
  proposal from the audit table, so that is a limit of a Workstream's
  whole life (see "What is not built"). Two proposals that are made at the
  same moment can both pass the rule, so a Workstream can for a time hold
  one more than it says. A decision is never affected.

## The change descriptor

The document of an approval, built by `portal_api/proposals.py::descriptor`,
stored with the decision, handed back by the approval (`descriptor`), shown
on the proposal from then on and served as a file by
`GET /proposals/{proposal_id}/descriptor`. Every reader is sent the same
document with its fields in the same order, so the file is the same for
everyone, whether the API serves it or a page writes it from the proposal.

| Field | Holds |
| --- | --- |
| `schema_version` | `agenticai.portal-change-descriptor/1.0` |
| `proposal_id`, `kind`, `tenant_id`, `agent_id` | The proposal and its Workstream |
| `environments` | The environments of the Workstream's cells, sorted |
| `change` | The change as it was proposed: `{"from", "to"}` or `{"add", "remove"}` |
| `path` | Where the file goes in the repository: `changes/<tenant>/<agent id>/<serial>.json`, a relative path |
| `applies_to` | `context_key` (the key the pipeline takes the value from), `expected_current_value` and `new_value`. For the policy mode these are the two modes. For tool subscriptions they are sentences, because the portal cannot read the list the pipeline stack was deployed with, and `add` and `remove` repeat the tool ids |
| `effect` | What the file is, that it changes nothing by itself, and that it takes effect only when it is merged and the Workload pipeline has run with the new value |
| `where_the_pipeline_takes_the_value` | Three sentences: the context key, the two source files that carry it into the Synth step, and that no file of the repository sets it, so the person who operates the pipeline deploys the Workload pipeline stack again |
| `proposed`, `approved` | Each: `by_role`, `at`, `reason` (the person's own words) and `request_id` (the portal's audit request id) |
| `promotion_check` | A promotion only: `verdict`, `totals`, `window`, `check_sha256` and `acknowledged` of the check that was made when the proposal was approved. No gateway is named |
| `checked` | What the portal checked when it approved, as sentences, and only what the change needed |
| `sha256` | The SHA-256 of the document without this field, as canonical JSON: keys sorted, no white space, ASCII only |

- **It names no person.** Roles and request ids only. Who proposed and who
  approved are in the portal's audit trail under those request ids.
- **The hash** identifies the document:
  `json.dumps(document_without_sha256, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`,
  SHA-256, hexadecimal. It does not depend on the order or the indentation
  of the file. Whoever merges the file compares its hash with the one the
  proposal shows in the portal, and so can tell that it is the document that
  was approved. It is not a signature: a person who changes the file can
  work out a new hash, so the comparison is with the portal and never with
  the file alone.
- **It names no resource of a cell**: no gateway, no account, no ARN.
- **Its length.** The front end puts the whole file into the address of the
  repository host's new-file page and offers that link only for an address
  of at most 6,000 characters. What the portal itself says in a descriptor
  is kept short for that reason. Measured with the repository address
  `https://github.com/example-organization/agent-factory-changes` (61
  characters): a promotion with two reasons of the longest length (500
  characters each) gives an address of 5,623 characters, a change that adds
  five tools with ids of 30 characters and two such reasons 5,639, and a
  promotion with reasons of ordinary length about 4,400. A descriptor has no
  limit of its own: one with many long tool ids, or with long reasons in a
  script that the browser escapes at length, is complete and is too long for
  a link. The page then offers the download and says why.

A descriptor, as the approval hands it out:

```json
{
  "schema_version": "agenticai.portal-change-descriptor/1.0",
  "proposal_id": "ws1.travel-agent.20261130T100004Z-000000000001",
  "kind": "tool_subscription",
  "tenant_id": "ws1",
  "agent_id": "travel-agent",
  "environments": ["nonprod", "prod"],
  "change": { "add": ["tool-ping"], "remove": [] },
  "path": "changes/ws1/travel-agent/20261130T100004Z-000000000001.json",
  "applies_to": {
    "context_key": "agenticai/gaRegistryExpectedToolIds",
    "expected_current_value": "the list the Workload pipeline stack was deployed with, which the portal cannot read",
    "new_value": "that list with the tools to add added and the tools to remove taken out",
    "add": ["tool-ping"],
    "remove": []
  },
  "effect": "This file records a change that one person proposed and a second person approved in the Agent Factory Portal. It changes nothing by itself. It takes effect only when it is merged in the repository and the Workload pipeline of the Workstream has run with the new value.",
  "where_the_pipeline_takes_the_value": [
    "Today the Workload pipeline takes the tools of the Workstream from the CDK context value agenticai/gaRegistryExpectedToolIds that its stack was deployed with: a JSON list of tool ids, and one list for both stages.",
    "bin/agentic-ai-platform.ts reads it, and pipelines/workload-pipeline-stack.ts writes it into the Synth step as a --context argument and into the command of pipelines/resolve_ga_registry_context.py as --expected-tool-id arguments.",
    "No file of the repository sets it, so merging this file changes no run of the pipeline. The person who operates the pipeline deploys the Workload pipeline stack again with the new list, and the subscriptions change when the pipeline has then run."
  ],
  "proposed": { "by_role": "developer", "at": "2026-11-30T10:00:04.000000Z", "reason": "The agents of the team need this change.", "request_id": "00000000-0000-4000-8000-000000000005" },
  "approved": { "by_role": "approver", "at": "2026-11-30T10:00:09.000000Z", "reason": "Reviewed with the owners of the Workstream.", "request_id": "00000000-0000-4000-8000-000000000008" },
  "checked": ["Each tool to add was an APPROVED record of the Platform Registry when the proposal was approved."],
  "sha256": "<64 hexadecimal digits>"
}
```

For the policy mode the three sentences are: "Today the Workload pipeline
takes the policy mode from the CDK context value
agenticai/gatewayPolicyEngineMode that its stack was deployed with: OFF when
it is not set, and one value for both stages.", "bin/agentic-ai-platform.ts
reads it, and pipelines/workload-pipeline-stack.ts writes it into the Synth
step as a --context argument." and "No file of the repository sets it, so
merging this file changes no run of the pipeline. The person who operates
the pipeline deploys the Workload pipeline stack again with the new value,
and the mode changes when the pipeline has then run."

## The history of a Workstream's proposals

Beside the four items of each proposal, the two partitions hold events,
written through `portal_api/actions/audit_writer.put_event`, each
append-only.

| Event | `action` | `phase` | `outcome` | Sort key range | Also set |
| --- | --- | --- | --- | --- | --- |
| An action is about to be recorded | `proposal_create`, `proposal_withdraw`, `proposal_approve` or `proposal_reject` | `intent` | `allowed` | `EVENT#` | `reason`: the rules that held, by id. `status_before`: `proposed`, absent for a proposal that is being made |
| It was recorded | the same | `result` | `allowed` | `EVENT#` | `reason`: the person's reason. `status_after`: `proposed`, `withdrawn`, `approved` or `rejected` |
| It did not stand | the same | `result` | `failed` | `EVENT#` | `reason`: what happened (another decision was first, or the other function's claim was there) |
| A refusal of a person who has a part | the same | `result` | `denied` | `OTHER#` | `reason`: the rule's sentence. `status_before`: what the proposal was |

Every event carries `tenant_id` and `agent_id` (the Workstream's, as the
configuration has them), `proposal_id` once the proposal has one, and who
asked: `actor_subject`, `actor_label`, `actor_role`. An event of a decision
(`proposal_approve`, `proposal_reject`) also carries `proposed_by`, the
subject of the person who made the proposal.

- **Who has a part.** A caller whose role may take the action on a change of
  this kind and who holds the Workstream's tenant. Only such a caller writes
  into a Workstream's history. A refusal for the role or the tenant, and a
  request that failed before anything could be decided, are in the
  function's log only, with a `request_id`: written into a history, they
  would let any signed-in person fill the history of another tenant's
  Workstream, which is never shortened.
- **A refusal is written once** for each person, rule and state: the
  proposal as the request found it, or the UTC day for a proposal that is
  being made. After that it is logged. What makes the "once" hold is a mark
  in the same partition (`ONCE#<hash>`), written before the event with the
  condition that it does not exist.
- **Refusals lie in a range of their own** (`OTHER#`), so the read that
  release approval makes of a Workstream's decisions does not grow with
  them.
- **An intent whose result is missing** means that the function was cut off,
  or that the outcome of a write was not known. The proposal's four items
  say what was recorded.

**What release approval reads** (`REL-03`, RELEASE_CONTRACT.md, "The
proposals a release reads"): the events `proposal_approve` under `EVENT#` in
`PROPOSALS#<tenant>/<agent id>`, each with `proposal_id` and `proposed_by`.
An approval that did not stand has a `failed` result and does not count. An
approval whose outcome is not known has an intent and no result, and counts:
the approval may have been taken.

## Types

```ts
interface ProposalInput {              // POST /proposals
  tenant_id: string;                   // the Workstream: a tenant and an agent id of the cells' configuration
  agent_id: string;                    // not an agent's id in /agents
  kind: 'policy_mode' | 'tool_subscription';
  change:
    | { from: 'LOG_ONLY' | 'ENFORCE'; to: 'LOG_ONLY' | 'ENFORCE' }   // policy_mode: the two differ
    | { add: string[]; remove: string[] };                           // tool_subscription: both lists, one may be empty
  reason: string;                      // 10 to 500 characters, more than blanks; stored trimmed
  acknowledge_denies?: boolean;        // true only with a change from LOG_ONLY to ENFORCE
}

interface ProposalReasonInput {        // withdraw, approve, reject
  reason: string;                      // 10 to 500 characters, more than blanks
}

interface Proposal {                   // GET /proposals/{proposal_id}, and each row of GET /proposals
  proposal_id: string;
  tenant_id: string;
  agent_id: string;
  kind: string;                        // 'policy_mode' | 'tool_subscription'
  change: Record<string, unknown>;     // { from, to } or { add, remove }
  status: string;                      // 'proposed' | 'approved' | 'rejected' | 'withdrawn'
  reason: string;                      // the proposer's
  proposed_by_label: string | null;
  proposed_by_role: string | null;
  proposed_at: string | null;
  proposed_by_me: boolean;             // the caller made it: may withdraw it, may not decide it
  decided_by_label: string | null;     // set once it is approved or rejected
  decided_by_role: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  withdrawn_at: string | null;         // set once it is withdrawn
  withdrawal_reason: string | null;
  check: ProposalCheck | null;         // a promotion: the check when the proposal was made; null in the list
  decision_check: ProposalCheck | null;// an approved promotion: the check when it was approved; null in the list
  descriptor: ChangeDescriptor | null; // an approved proposal: its change descriptor; null in the list
  events: AuditEvent[] | null;         // GET /proposals/{proposal_id} only, newest first; null in the list
  events_truncated: boolean;           // the proposal has older events than the ones listed
}

interface ProposalCheck {             // never 'not_applicable': a Workstream with no gateway in LOG_ONLY is refused by PRO-08
  verdict: string;                     // 'clean' | 'would_deny' | 'no_traffic' | 'not_readable': the one that says least
  totals: { allow: number | null; deny: number | null; no_determining_policy: number | null; mismatch_errors: number | null } | null;
  window: { from: string; to: string; days: number } | null;
  gateways: Array<{ gateway_id: string; gateway_name: string; environment: string | null; verdict: string;
                    totals: Record<string, number | null> | null; check_sha256: string | null; warnings: string[] }>;
  check_sha256: string;                // of this summary without the hash and the acknowledgement
  acknowledged: boolean;               // the proposer acknowledged the denials: true only with 'would_deny'
}

interface ProposalCreated {            // 201
  action: 'proposal_create';
  outcome: 'allowed';
  proposal_id: string;
  status: 'proposed';
  tenant_id: string;
  agent_id: string;
  kind: string;
  note: string;                        // what a proposal is, and where the pipeline takes the value from today
  request_id: string;
  audit_complete: boolean;             // false: recorded, and its result event could not be written
}

interface ProposalDecision {           // 200: withdraw, approve, reject
  action: 'proposal_withdraw' | 'proposal_approve' | 'proposal_reject';
  outcome: 'allowed';
  proposal_id: string;
  status: 'withdrawn' | 'approved' | 'rejected';
  reason: string;                      // the person's reason
  descriptor: ChangeDescriptor | null; // after an approval
  note: string | null;                 // after an approval: what was not changed, and where the pipeline takes the value from today
  request_id: string;
  audit_complete: boolean;
}
```

`ChangeDescriptor` is the document of the section above. A tool id matches
`^[a-z0-9][a-z0-9-]{0,62}$`, and each list holds at most 20, each id once;
the answer holds them sorted. A tool cannot be in both lists, and one list
must name a tool. `tenant_id` and `agent_id` match
`^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$`. A body with any other field is refused.

`note` of a proposal that was recorded reads, for a change of the policy
mode: "The proposal is recorded and waits for the decision of a second
person. Nothing that is deployed was changed, and an approval changes
nothing that is deployed either: it yields a change descriptor, which takes
effect only when it is merged in the repository and the Workload pipeline of
the Workstream has run with the new value. Today that pipeline takes the
value from the CDK context value agenticai/gatewayPolicyEngineMode that its
stack was deployed with, not from a file of the repository."

`note` after an approval reads, for a change of the policy mode: "The
proposal is approved, and nothing that is deployed was changed. The change
descriptor takes effect only when it is merged in the repository and the
Workload pipeline of the Workstream has run with the new value. Today that
pipeline takes the value from the CDK context value
agenticai/gatewayPolicyEngineMode that its stack was deployed with, not from
a file of the repository, so the person who operates the pipeline deploys
the Workload pipeline stack again with the new value. The descriptor says
the same, under where_the_pipeline_takes_the_value."

For a change of tool subscriptions both name
`agenticai/gaRegistryExpectedToolIds` in its place. A rejection and a
withdrawal carry no note: nothing follows from them.

## Read endpoints (read API, any mapped role)

All three follow the read scope (README, "Read scope"): a proposal belongs
to the tenant of its Workstream as the cells' configuration gives it, and is
read by a caller who holds that tenant, or reads the fleet. Only the
partitions of such Workstreams are read, so what a caller is sent does not
depend on what any other tenant proposed. All three read the audit table
when they are asked and keep nothing, so a proposal shows as soon as it is
made and a decision as soon as it is taken.

### `GET /proposals`

Query: `tenant_id`, `agent_id`, `status` (`proposed`, `approved`, `rejected`
or `withdrawn`), all optional. A filter narrows the list and never widens
it. Answer: a bare array of `Proposal`, newest first. A caller who reads no
Workstream is sent an empty array. A Workstream whose proposals cannot be
read fails the whole read (502): a shorter list would read as a Workstream
with no proposals.

- **A row is the proposal without its large parts.** `events`, `check`,
  `decision_check` and `descriptor` are `null` in every row. A list page
  reads none of them, an approved promotion carries about 4 KB of them, and
  with them the list of a caller who reads many Workstreams passed the 6 MB
  an AWS Lambda function may answer. `GET /proposals/{proposal_id}` holds
  all four, and the download the descriptor.
- **Which proposals.** Of each Workstream the newest 100, and every older
  one that still waits for a decision, so a proposal a person has to decide
  does not leave the list because newer ones were made. The older ones are
  looked for among the Workstream's newest 1,000. Any other proposal is
  still read by its id.
- **At most 500 rows in one answer**, over every Workstream the caller
  reads. Beyond that the proposals that wait are kept, and the oldest
  settled ones are left out.
- **A list that left proposals out says so**: the response header
  `X-Portal-List-Truncated: true`. It is set when more than 500 rows were
  found, and when a Workstream holds more than 1,000 proposals (one that
  waits beyond them is not found). It is absent on a list that is whole.
  The filters get a caller under either bound: `status=proposed` lists the
  ones that wait, and `tenant_id` with `agent_id` one Workstream. The
  header is among the ones a script of another origin may read
  (`Access-Control-Expose-Headers`).
- **Its size.** A row holds at most 40 tool ids of 63 characters and two
  reasons of 500 characters, which in UTF-8 can be 4 bytes each: under
  9,000 bytes. 500 such rows are under 5 MB
  (`tests/test_review_wave5_proposals.py`).

### `GET /proposals/{proposal_id}`

Answer: one `Proposal` with `events`, the events that name the proposal,
newest first, at most 200, with `events_truncated` when older ones of it may
have been left out. The status is read from the proposal's four items by
their keys, so it is exact however long the history is.

`404` with `detail` "Proposal not found" for an id that names no proposal,
for a proposal of a Workstream that is not configured, and for one of a
tenant the caller does not read, alike. For the last two nothing is read:
whether such a proposal exists is not looked up. `422` for an id of more
than 320 characters.

### `GET /proposals/{proposal_id}/descriptor`

The change descriptor of an approved proposal, as the file a person adds to
the repository: `200`, `Content-Type: application/json`,
`Content-Disposition: attachment; filename="<serial>.json"` (the last
segment of the descriptor's `path`) and `Cache-Control: no-store`. The body
is the proposal's `descriptor` as indented JSON with a final newline, its
fields in the order the approval handed them out in. It is the text
`JSON.stringify(descriptor, null, 2)` and a newline give for the same
document, so the file is the same whether the API serves it or a page
writes it. Four reads by key; the history is not read.

`404` with `detail` "Proposal not found" exactly as for the read above. For
a proposal the caller reads that is not approved: `404` with `detail` "This
proposal has no change descriptor: only an approved proposal has one."

## Action endpoints

### `POST /proposals` (proposer function)

Body `ProposalInput`. `201` with `ProposalCreated`. Nothing that is deployed
changes: the proposal waits for a second person, and `note` says so.

### `POST /proposals/{proposal_id}/withdraw` (proposer function)

Body `ProposalReasonInput`. `200` with `ProposalDecision`, `status`
`withdrawn`. Only the person who made the proposal, and only while it waits.

### `POST /proposals/{proposal_id}/approve` and `/reject` (change approver function)

Body `ProposalReasonInput`. `200` with `ProposalDecision`. An approval
carries `descriptor` and `note`; a rejection carries neither.

### Status codes of the four routes

| Status | When | Body |
| --- | --- | --- |
| 401 | No valid token | `detail` |
| 403 | The role (`PRO-01-N`); the caller's own proposal (`PRO-03-N`); a tool (`PRO-04-N`); the promotion check (`PRO-05-N`); too many proposals wait, a change of mode already waits, or the Workstream holds more proposals than are counted (`PRO-06-N`); not the proposer (`PRO-07-N`) | `detail`, `action`, `request_id`. An identity that no group maps to a portal role is answered with `detail` alone |
| 404 | `POST /proposals`: a Workstream that is not configured, or of a tenant the caller does not hold ("Workstream not found"). The other three: an id that names no proposal, or a proposal of such a Workstream ("Proposal not found") | `detail` only: the same answer for what does not exist and for what the caller has no part in |
| 409 | The proposal does not wait any more; `from` is not the mode of every gateway, or there is no gateway (`PRO-08-N`); a cell of the Workstream does not let the portal check there; another decision was recorded first; the proposal was withdrawn, or decided, at the same moment | `detail`, `action`, `request_id` |
| 422 | The body is not a proposal, or not a reason | `detail`: a list of items with `loc` and `msg` |
| 502 | A read a rule rests on failed: nothing was recorded. Or the outcome of a write is not known, or a claim was recorded and could not be confirmed: the proposal's status says what became of it | `detail`, `action`, `request_id` |
| 503 | The audit trail could not be read, or the intent could not be written: nothing was recorded | `detail` |

After a `502` that says "It is not known whether ..." or "... was recorded
and could not be confirmed", a client reads the proposal again and shows its
status. It does not repeat the request without reading.

**What a client says above a 403.** Not every 403 is about authority. The
rules that refuse a caller for who the caller is are `PRO-01` (the role),
`PRO-02` (the tenant, answered 404), `PRO-03` (the caller's own proposal)
and `PRO-07` (not the proposer): `AUTHORITY_RULES` in
`portal_api/proposals.py`, one line a client's tests can read. `PRO-04`,
`PRO-05` and `PRO-06` refuse for what the Workstream, the proposal or what
is deployed is at that moment, whoever asks: the caller holds the authority,
and what helps is in the sentence (another tool, the acknowledgement, a
decision on a proposal that waits). The heading over such a refusal must not
say that the caller lacks authority. Every refusal's sentence ends with the
id of its rule in parentheses, for example `(PRO-05-N)`, so a client tells
the two apart by that id. A 403 with no `detail`, or with a `detail` that
carries no rule id, is not a function's: the gateway or the firewall refused
the request. The statuses stay as they are (403 for the rules, 409 for a
state of the proposal): the live checks and the audit trail read them.

## Routing

Each function serves only its own two `POST` routes and answers 404 for
anything else. The read API serves the three `GET` routes and answers 405 for
the four `POST` routes. The registrar, approver, containment and release
approval functions answer 404 for them. A function whose
`PORTAL_ACTION_ROLE` is not `proposer` while it runs the proposer handler,
or not `change-approver` while it runs the change approver handler, answers
404 for everything.

| Function | Handler | `PORTAL_ACTION_ROLE` | Routes |
| --- | --- | --- | --- |
| Proposer | `proposer_handler.handler` | `proposer` | `POST /proposals`, `POST /proposals/{proposal_id}/withdraw` |
| Change approver | `change_approver_handler.handler` | `change-approver` | `POST /proposals/{proposal_id}/approve`, `POST /proposals/{proposal_id}/reject` |

As the blueprint deploys the portal (`agenticai/portalChangeProposals=true`,
which needs governed actions):

- Each function has a role of its own, `AgenticAI-PortalProposer-<environment>`
  and `AgenticAI-PortalChangeApprover-<environment>`. Both read the tool
  records of the Platform Registry and both partitions of a Workstream's
  proposals. The proposer writes under `PROPOSAL-REQUESTS#*` only, the
  change approver under `PROPOSALS#*` only. Neither holds an action on a
  secret, a pipeline, a cell or the agent Registry
  ([IAM_ACTIONS.md](IAM_ACTIONS.md), sections 16 and 17).
- `PORTAL_REGISTRY_ID` of the two functions is the Platform Registry, which
  holds the tool records.
- Each of the four routes has a request budget of its own at the API (25
  requests per second, burst 50, the size of the budget the reads share),
  which no other route can use up, and each function runs at most two
  requests side by side. A request is counted before the function decides
  who may act, and a refusal costs no call to another service until the
  caller is known to hold the role and the tenant.
- The read function is told `PORTAL_CHANGE_PROPOSALS=true`. Without the
  opt-in it reads nothing of a proposal.
- A cell's account lets the two functions check a proposal there with
  `agenticai/portalProposalChecks=true` on its fleet reader stage, and the
  portal is told with `"proposalChecks": true` on a cell of that account
  ([IAM_ACTIONS.md](IAM_ACTIONS.md), section 2c). The reads there run under
  the session name `portal-proposals`.

## Wire fixtures

`tests/fixtures/wire-proposals/*.json` are answers of the application
itself, held equal to what it sends by `tests/test_proposals_wire.py`. A
file whose name begins with `proposals.` or `proposal.` holds the body of a
read that was answered with 200. Every other file holds
`{"status": <HTTP status>, "body": <the body>}`.

| Files | What |
| --- | --- |
| `proposals.list.json`, `proposals.list.none.json` | The list with one proposal of each status, and the list of a caller who reads no Workstream |
| `proposal.waiting.json`, `proposal.waiting.proposer.json`, `proposal.approved.promotion.json`, `proposal.rejected.json`, `proposal.withdrawn.json` | One proposal in each status, the first as a second person and as its proposer reads it |
| `proposal-read.not-found.json`, `proposal-read.not-active.json`, `proposal-read.no-descriptor.json` | The three 404 answers of the reads: a proposal that is not found, a deployment that takes no proposals, and the download for a proposal that is not approved |
| `proposal-created.tools.json`, `proposal-created.promotion.json` | A proposal that was recorded |
| `proposal-decision.approved.json`, `proposal-decision.approved.promotion.json`, `proposal-decision.rejected.json`, `proposal-decision.withdrawn.json` | A decision and a withdrawal that were recorded, the approvals with their descriptor |
| `proposal-refusal.*.json` (17 files) | Every refusal: `role`, `role-of-the-kind`, `workstream-not-found`, `validation`, `tool-not-approved`, `not-the-proposer`, `not-found`, `settled`, `no-traffic`, `would-deny`, `own-proposal`, `mode-already-proposed`, `mode-differs`, `not-granted`, `read-failed`, `too-many`, `trail-not-read` |

The folder is separate from `tests/fixtures/wire`, which a script of the
front end copies by file name.

## What rests on documentation, and what is to be measured

Read in the Amazon DynamoDB Developer Guide and the Service Authorization
Reference (30 November 2026):

- A strongly consistent read returns a result that reflects all writes that
  received a successful response before the read. The last look of the
  settlement rests on it: a claim that was answered before the look is seen
  by it. Strongly consistent reads are not supported on a global secondary
  index, and the reads here are queries of the table itself, never of an
  index.
- A `PutItem` with the condition `attribute_not_exists(pk)` on a table with
  a partition key and a sort key succeeds only when no item with that
  partition key and that sort key exists. "Written once" and "the first gets
  it" rest on it.
- The condition key `dynamodb:LeadingKeys` holds a request to items whose
  partition key matches. The split between the two roles rests on it.
- Each AWS SDK retries a request automatically. So a write whose answer did
  not arrive can be sent a second time, and the second try of a conditional
  write that went through is refused by its own condition. That last step is
  a conclusion and not a quotation: the functions do not rely on it either
  way, they read the item and compare the request id it carries.

Held by the unit tests against fakes that enforce those three (the
condition, the leading keys of each role, and requests that arrive between
the steps of another): the rules with a positive twin each, the settlement
with a withdrawal and a decision at the same moment in every order, two
decisions at the same moment, writes that are sent twice, and outcomes that
are not known.

Measured on a deployed portal (30 November 2026 on the build of commit
`dc8da49`, again on 1 December 2026 on the build of commit `a946825`, and
again on 5 December 2026 on the builds of commits `061831e` and `b54004e`),
through the distribution and with real identities
(`tests/integration/test_agent_factory_portal_proposals.py`), for a change
of tool subscriptions that adds one approved tool to a Workstream:

- The flow: a proposal, the proposer's own approval and rejection refused
  with `PRO-03-N`, a second person's approval with the descriptor and its
  hash, a rejection, a withdrawal, an id that names nothing, and that every
  reader is sent the same descriptor. A decider of another tenant is
  answered 404 on the read and on the decision, and a row of the list holds
  no descriptor and no check.
- The file `GET /proposals/{proposal_id}/descriptor` serves through the
  distribution is the proposal's descriptor, byte for byte the same for
  every reader: the descriptor as indented JSON with a final newline, its
  fields in the order the approval handed them out in. The `sha256` it
  holds is the hash of the document without that field. A person who does
  not read the tenant is answered as for a proposal that was never made.
- The proposer of an approved proposal is refused the approval of the
  release (`REL-03-N`) and another approver is not
  (`tests/integration/test_agent_factory_portal_release.py`).
- As IAM evaluates the roles of the two deployed functions
  (`SimulatePrincipalPolicy`, which evaluates a role's policies and calls
  nothing with the role): each may write (`dynamodb:PutItem`) and read its
  own partition of that Workstream's proposals and read the other's, and
  neither may write the other's. The proposer's own partition is
  `PROPOSAL-REQUESTS#<tenant>/<agent id>`, the change approver's is
  `PROPOSALS#<tenant>/<agent id>`. Neither may write or read that
  Workstream's release decisions (`RELEASE#<tenant>/<agent id>`), or change
  or remove an item of its own partition.

To be measured on a deployed portal:

- That a write under `PROPOSALS#*` sent with the proposer's role, and one
  under `PROPOSAL-REQUESTS#*` sent with the change approver's role, are
  refused by IAM. No such write was sent: IAM was asked to evaluate the two
  roles (above).
- A withdrawal and an approval of the same proposal sent at the same moment,
  many times over: the proposal is never both, and each answer agrees with
  the status that is read afterwards.
- With a cell that granted the proposal checks: a change of the policy mode
  against a fixture gateway (`PRO-08`), the promotion check with no traffic
  and with clean traffic (`PRO-05`), a tool to remove (`PRO-04`), and that
  the cell's CloudTrail shows the session `portal-proposals`. With a cell
  that did not: the 409, and that no request reaches that account.
- How long a proposal that reads a cell takes, against the time limit of the
  function and of the API.
- That the file a page writes from the proposal in a browser is byte for
  byte the file the API serves, and that the hash the proposal's page shows
  is the one the file holds.
- The length of the address the front end builds for a real descriptor and a
  real repository, and that the repository host's new-file page opens with
  the path and the content filled in.

## What is not built

- A pull request, and anything else that needs a repository credential. The
  design's route `POST /proposals/{id}/publish` and the field
  `change_provider` of `/users/me` do not exist: with a descriptor only
  there is nothing to publish and one answer to give.
- The Workload pipeline change that reads the two values from a file of the
  repository. Until it exists a merged descriptor is applied by the person
  who operates the pipeline, as every descriptor says.
- Tracking whether a descriptor was merged or applied. A proposal stays
  `approved`.
- Proposals for `OFF` to `LOG_ONLY` and back, for the principals a policy
  engine permits, and for a tool's own policy in the Platform tool
  catalogue.
- A limit on how many proposals one person makes over time, beyond the ten
  that wait and the request budget of the route.
- A page of older settled proposals in the list: the newest 100 of each
  Workstream are listed, with the older ones that still wait, and an older
  settled one is read by its id.
- A count of the proposals that wait that does not grow with a Workstream's
  history. PRO-06 reads the Workstream's newest 1,000 proposals and refuses
  beyond that, so a Workstream takes 1,000 proposals in its whole life, and
  a person who holds the role and the tenant can use that up by making and
  withdrawing proposals (each on record under that person's name). Nothing
  in the portal lifts the limit afterwards: the audit table is append-only.
  What would: an item that is written once and says up to which serial
  every proposal is settled, so that the count reads from there; or one
  write-once slot for each proposal that may wait. Neither is built.
- Hints on the read about what the caller may do with one proposal beyond
  `proposed_by_me` and the two fields of `/users/me`. The functions decide.
