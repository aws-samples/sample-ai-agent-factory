# Agent Factory Portal: web front end

The Agent Factory Portal is the product surface of the Enterprise Agentic AI Platform Blueprint.
This directory holds its web front end: a single-page application built with React, Vite and
Tailwind CSS.

**Read-only by default.** It covers the developer experience (the agents matched to the
caller, the golden-path catalog and an onboarding intake that is built in the browser), the
assurance and operations plane, and the governance catalog. No screen offers an action that
changes an agent, a tool gateway, a policy or a Workstream cell: those change through code,
descriptors and pipelines.

**Governed actions** are optional and off unless `features.governedActions` is `true` in
`/config.json`. There are two groups, and two more that each have a switch of their own
(`features.releaseApproval`, `features.changeProposals`; see "Release approval and change
proposals" below):

- **Registration, approval and what follows.** A registration records an agent's governance
  document and the decision on it. Once it is approved, an approver can confirm its periodic
  review (with the date of the next one) and can retire it. Retiring is permanent. None of
  this deploys or removes anything: a retired agent's runtime stays until its pipeline removes
  it, and the page says so.
- **Containment** denies invocation of an agent and stops its running sessions, and releases it
  again. It deletes nothing, and the person who contained an agent cannot release it. Sessions
  that are left are stopped by background sweeps, and the page says how many have run and
  since when no session is running. Who contained an agent and why is shown to the security,
  platform and SRE roles only. When the API gives a reason to think that sessions are left
  (`repeat_reason`), every role reads its sentence and a caller who may contain is offered
  "Stop remaining sessions", disabled for as long as the API says a contain would do nothing
  more; the page keeps no clock rule of its own for this. Against an older API that sends no
  such reason (a rollback of the API alone) the button is still offered when the contain that
  holds left sessions and no sweep has found the agent quiet. After an action the state card
  shows what the action verified until a read made after it agrees, reading again quietly
  after 2, 4, 8 and 16 seconds. A contain of an agent that was already contained does not
  make the caller its holder on that card, so Release stays available to a different person.

Every write goes through one of four modules: `src/actions/registrationsClient.ts` (to
`/registrations` only), `src/actions/containmentClient.ts` (to an agent's `/containment`
only), `src/actions/releaseClient.ts` (approve or reject, to a cell's `/release` only) and
`src/actions/proposalsClient.ts` (to `/proposals` only). A test (`src/hygiene.test.ts`) fails
the build if a write is added anywhere else, or if anything outside `src/actions/` imports
that folder other than through the dynamic imports in `App.tsx`, on the agent page and on the
Release evidence view, each of which is rendered only when the flag is on.

## Screens

| Plane | Screen | Route |
|-------|--------|-------|
| Developer experience | My agents: the agents the caller's groups own or tenants hold, each with the latest run of its Workload pipeline | `/my-agents` |
| | Golden paths: the published agent templates with their versions, support status, end of support and adoption | `/golden-paths` |
| | Onboard an agent: an intake that produces a descriptor file, the scaffolding command and pull request text, in the browser only | `/onboarding` |
| Assurance and operations | Fleet (home): inventory and risk counts, what needs attention, cell health, which security services could be read in each account, the accounts several tenants share, the agents telemetry observes | `/` |
| | Agents: one inventory with state, risk, flags, filters, a "My tenants" switch and export; detail (Overview, Tool subscriptions with the effective access per tool, Deployment, Traces, Cost with what was billed above what was used, Release evidence, Security posture, Data access, and Containment with the feature flag), with "Download evidence" for an auditor | `/agents`, `/agents/:id` |
| | Tool gateways: list (with account, tools, policy mode and whether a reader read it) and detail (Overview, Tools, Policies with the promotion check while the engine only logs, Connected agents) | `/tool-gateways`, `/tool-gateways/:id` |
| | Access graph | `/access-graph` |
| | Observability | `/observability` |
| | Cost: what AWS billed the accounts that granted a cost reader, by agent, tenant, application and cost centre, with the tag status, the budgets and the tags on the Runtimes (listed in the menu with `features.cost`, for the finops and platform roles) | `/cost` |
| | Release evidence: the evaluation runs and the gate result of an agent's builds; with release approval, the production approval that waits, its evidence and the decision | `/release-evidence`, `/release-evidence/:agentId` |
| Platform control | Governance catalog: Agents, Tools, Guardrail profiles, Models | `/catalog/:section` |
| | Registrations: list, register, record page with history, review and retirement (feature flag) | `/registrations`, `/registrations/new`, `/registrations/:id`, `/registrations/:id/edit` |
| | Approvals queue (feature flag, approver authority) | `/approvals` |
| | Proposals: list, propose a change, proposal page with the decision, the change descriptor and the history (feature flag and `features.changeProposals`) | `/proposals`, `/proposals/new`, `/proposals/:id` |
| Resources | Documentation | `/docs` |

`/auth/callback` is the sign-in redirect target.

Fleet reads the summary, agents, cell health, posture sources and the initial 24 hours of
telemetry through `GET /fleet/dashboard`. These sections share one inventory read for the
signed-in caller. Shared accounts load independently. Retrying a failed section uses a
fresh dashboard response. Simultaneous retries share that request. Changing the telemetry
window reads only the selected hours. When an older API
does not serve the dashboard route, the page uses the existing routes for each section.

## Developer experience

Three screens, offered to every role with the feature flag on or off. They read; none of
them writes anywhere.

- **Golden paths** (`GET /catalog/golden-paths`) lists the agent templates the platform
  publishes: each version with its status (supported, deprecated, unsupported), its end of
  support or the words "No end of support published", and the number of agents that declare
  it. A version the catalog announces for a later day reads "Not yet released": the API
  gives it the status `not_released`, and against an API that does not, its release date
  decides. Such a version is never marked "Latest", the intake does not let it be chosen and
  neither form offers it first. Two adoption figures state their denominators in words (of
  all agents, and of the agents that declare a golden path), and a null figure is never drawn
  as 0%. Agents whose registration declares a version that is not yet released are counted
  in a row of their own, "Not yet released", and are in neither figure; the first figure
  says so when there are some. Everything is counted from what registrations declare and is
  not verified against the deployed image; the page says so under the figures. An agent's
  page and the My agents table show the support class of its declared version ("Not yet
  released" included), and the agents list adds a chip only for a deprecated or unsupported
  one.
- **My agents** (`GET /me/agents`) lists the agents matched to the caller by owner group or
  by tenant, with the latest execution of each one's Workload pipeline, or the reason there
  is none: no cell configured, no pipeline configured, no executions yet, or not readable
  with the error code. The page names what the caller was matched by, also when nothing
  matched, and says that the list is a filter and not an access rule.
- **Onboard an agent** is a form whose result is built in the browser by
  `src/onboarding/intake.ts`. It makes one read (the golden-path catalog) and no other
  request. It produces:
  - a descriptor (`agenticai.agent-onboarding/1.0`, the schema is
    `../api/schemas/agent-onboarding-1.0.json`) to download, with its path in the repository;
  - `agenticai init <tenantId> <agentId> --workstream <workstreamId> --kind <kind>`, and the
    two arguments (`--golden-path-name`, `--golden-path-version`) the Workload pipeline passes
    to `pipelines/publish_agent_record.py`;
  - markdown for a pull request, listing the request and the steps that follow;
  - only when `/config.json` names an `onboardingRepository`: a link to the repository host's
    own new-file page with the path and the descriptor filled in, opened in a new tab. The
    person commits to a branch and opens the pull request there, signed in as themselves.
    **The portal holds no repository credential and calls no repository.** A link longer than
    6,000 characters is not offered and the page says to download instead. The pre-filled
    address is a convenience that depends on the host; the download is the contract.
  - with governed actions on: "Start the registration", which opens the registration form
    with the same answers. The registration is still saved, submitted and approved there.

  The identifiers follow the patterns of `agenticai init`, a version whose support has ended
  or that is not released yet cannot be chosen, and the page says above the form and with
  the result that nothing is created in any account.
- The registration form offers the golden path and its version as selects fed by the same
  catalog, with "Other (not in the catalog)" keeping free text, so a record that names
  something else stays editable.

Against an API that does not serve one of these reads (it answers 404) nothing breaks: the
Golden paths and My agents pages say that they are not available here, and the intake and
the registration form take the golden path as free text.

## Policy views

Both read what a cell's reader role already reads. Neither changes a policy or a mode.

- **Effective access per tool**, on an agent's Tool subscriptions tab
  (`GET /agents/{id}/tool-access`): for each linked tool gateway and each of its tools, what
  the gateway's policy engine decides for this agent today, and, while the engine only logs,
  what it would decide if it enforced. It is one layer and not a full IAM evaluation: the
  section always lists what was not evaluated (the role's identity policy, the gateway's
  resource policy, service control policies, each tool alias's resource policy, the policy
  inside a tool's own function). A verdict that could not be worked out reads "Not known",
  never "Denied" and never "None" (`src/components/governance/toolAccessView.ts`).
- **Promotion check**, on a tool gateway's Policies tab, only while its policy engine logs
  without enforcing (`GET /mcp-servers/{id}/promotion-check?days=`): the engine's decision
  counts for a window of 1, 7 or 14 days, per tool, with the tools that saw no decision. Each
  tool's row shows its allow decisions, its deny decisions and the requests that were denied
  because no policy applies, so the tool that enforcing would block by default can be found.
  The counts come from the engine's CloudWatch metrics and name no caller, so no result is worded
  as safe: a window without denials covers only the calls that were made, and a window with
  denials needs a person to decide (`src/components/governance/promotionView.ts`). A policy
  whose own mode is log-only is marked "Logs only" in the policy list.
- **The effect of a policy** is shown in three words: "Permit", "Forbid" and "Effect not
  known". A policy whose effect the API does not state, or whose source it did not send, is
  never shown as a permit (`src/components/governance/cedarPosture.ts`).

Against an API that does not serve them (it answers 404 for the route), the section and
the card are simply absent. A 404 that names the agent or the gateway is shown as a failure,
with the API's sentence and Retry.

Where the deployment takes change proposals, the Policies tab and the Tool subscriptions tab
also carry a link to the form that proposes a change, for a caller who may propose that kind.
The tabs themselves still change nothing and call nothing new.

## Release approval and change proposals

Two governed decisions, each off unless its own switch is `true` together with
`features.governedActions`. Neither deploys anything from the portal, and both follow one
rule: **two people**.

**Release approval** (`features.releaseApproval`). A Workload pipeline stops before
production at a manual approval. The Release evidence of an agent (its tab on the agent page
and the Release evidence page) then shows, above the evaluation runs:

- **What waits**: the approval action and stage, the pipeline, the execution and since when.
  Where the API does not say since when (`waiting_since` is `null`, absent, or no time) the
  panel says "When it began to wait is not known." in that place, and the API's own note
  under the panel says why.
  When nothing waits the panel says so; when the pipeline's state could not be read, or an
  approval is in progress that the pipeline gives no token for, it says that, with the API's
  sentence. It never reads one of these as "nothing waits".
- **A pause at a step the portal does not decide.** A pipeline can stop at a manual approval
  that is not its production approval: a hand-off before a stage, or the review of a change
  set. When the API says so (`release_approval.state: "paused_elsewhere"`), the panel reads
  "The pipeline is paused at a step the portal does not decide", lists each step by its
  action and stage as the pipeline names them, with the execution and, where the API says a
  time, since when, and says that the step is answered in the pipeline, in AWS CodePipeline,
  and not in the portal. It draws no button and builds no request: nothing about such a
  step is ever sent to the API. The names come from the API's answer, and the front end
  holds no list of them. Not validated live: the note is tested on the answers the API's
  own suite produces from a stand-in of the pipeline service. The API has since given that
  answer for a deployed fixture pipeline that was paused at such a step
  (`../api/RELEASE_CONTRACT.md`, at its end). The panel has not been looked at in a browser
  while a pipeline was paused.
- **The evidence beside the decision**: the revision the execution releases, the evaluation
  gate of that execution, the agent's registration, risk level and containment, and the
  changes approved for its Workstream in the last 30 days, with what the evidence does not
  hold. Every person who reads the agent is shown the same evidence and the same evidence
  reference. A fact that is not known says so, a list that could not be read is never shown
  as empty, and a field the page has no wording for is shown under its own name.
- **The decision**: Approve and Reject with a reason of 10 to 500 characters, offered where
  the API says the decision is open to the caller (`release_approval.can_approve`,
  `can_reject`). Where only Reject is open, Approve is drawn disabled with the API's own
  reason beside it. That is how the two-person rule reaches a person before a click: whoever
  proposed a change that was approved for the Workstream in the last 30 days cannot approve
  its release, and can still reject it. A pipeline without an evaluation gate needs a
  statement that the evidence was reviewed, which the page asks for before it sends an
  approval.
- **A pipeline that takes its approval only with a release receipt.** With the managed
  runtime canary, the canary of a Workload pipeline takes the production approval only
  from the approver the pipeline names, with the release receipt as the approval's
  summary, so an approval given through the portal would fail the execution. The API
  tells such a pipeline by its declaration and refuses the approval for everybody
  (`approve_refusal` ends in `REL-05-N`). The panel then draws Approve disabled and reads
  "Approving is not open through the portal:" with the API's sentence, where it would
  otherwise read "Approving is not open to you:". Reject stays where the API offers it,
  and the panel says beside it that a rejection of such a pipeline is final for the
  execution: exactly one answer to the approval is taken, so a release starts again as a
  new execution. The panel sends nobody to AWS CodePipeline to approve such a pipeline:
  only that approver can. The same is drawn when the API does not know whether the
  pipeline is of that kind. Not validated live: tested on the answers the API's own suite
  produces from a stand-in of the pipeline service. The API has since given that refusal
  for a deployed fixture pipeline that declares the mark and runs no canary
  (`../api/RELEASE_CONTRACT.md`, at its end). The panel has not been looked at in a browser
  with such a pipeline, and nothing has run against a pipeline with a real canary.
- **What was entered belongs to the approval it was entered for.** The statement that the
  evidence was reviewed counts only for the execution and the evidence it was ticked for,
  and the reason only for its execution. When the evidence, read again, shows another
  execution or other evidence, the box is empty and the statement has to be given for what
  is shown now. Evidence that comes back unchanged keeps both.
- **What is said before a decision**: approving lets the execution go on with what follows
  the approval in the production stage, and the pipeline deploys, not the portal; rejecting
  fails the execution at the approval, nothing that follows the approval in the production
  stage then runs, and what the pipeline deployed before the approval stays as it is; an
  approval nobody answers fails in the same way when the pipeline's time limit runs out
  (seven days unless the pipeline sets another); and the pipeline's own record names the
  portal's function role with a summary of the portal's reference, the role and the reason,
  while the person is in the portal's audit trail under the same reference. The page never
  says that a rejection leaves production untouched: the Workload pipeline of a Workstream
  with a Tool Gateway deploys the Workstream's production roles in a stage before the
  approval. What this execution deployed before the approval is said where the API says it
  (`pending_approval.deployed_before`), in the API's words; where the API cannot tell, or
  does not send the field, the page says nothing of it.
- **The decisions taken before** through the portal, refusals included. "Pipeline told" is
  said only of an answer the pipeline took; an answer the pipeline service refused reads
  "The pipeline refused this answer, and the approval was left waiting". An approval that
  was answered in the AWS CodePipeline console is not among them, and the panel says so.

A decision is addressed to the cell of the approval (`pending_approval.cell`), not to the
agent's id in the inventory. A 409 reads "The release changed since this page read it". A
403 is headed "You do not hold the authority for this action" only where the API's rule is
about who asks (the role, the proposer of an approved change); a gate that did not succeed,
and a pipeline that takes its approval only with a release receipt, read "The API refused
this request". After a refusal that can mean that what waits is no
longer what was shown (409, 502, and a 403 or 404 of the API) the evidence is read again at
once, the refusal stays on screen, and no decision can be sent while it is read. After a
decision the evidence is read again and what the decision did stays on screen, also when
that read fails: a decision the pipeline took is not left looking as if it had failed. A
second decision on the approval that was answered is held back while a read still lists it
as waiting, for two minutes at most, and is offered again when the same execution waits
anew. The wording is in
`src/actions/releaseView.ts`; a test (`src/api/decisionContract.test.ts`) holds the fields,
the state words, the reason length, the roles and the rules that are about authority equal
to the API's source.

**Change proposals** (`features.changeProposals`). A person proposes a change of a
Workstream's policy mode (between logging and enforcing) or of its tool subscriptions; a
second person approves or rejects it; the proposer may withdraw it while it waits.

- **Descriptor only.** The portal holds no repository credential, opens no pull request and
  never calls a repository. An approved proposal yields a change descriptor, a JSON file.
  The proposal's page offers it as a download and, when `/config.json` names an
  `onboardingRepository`, a link that opens the repository's own new-file page with the path
  and the descriptor filled in, under the person's own identity.
- **A descriptor takes effect only when it is merged and the pipeline has run.** Every page
  of the feature says so, and where today's pipeline takes the value from: the Workload
  pipeline takes the policy mode and the subscribed tools from the context values it was
  deployed with (`agenticai/gatewayPolicyEngineMode`, `agenticai/gaRegistryExpectedToolIds`),
  not from a file in the repository, so the person who operates the pipeline applies a merged
  descriptor there. A test holds that sentence to `pipelines/workload-pipeline-stack.ts`.
- **Where a proposal starts**: "Propose a change" on the Proposals page, "Propose a change
  of the policy mode" on a tool gateway's Policies tab, "Request a change of tool
  subscriptions" on an agent's Tool subscriptions tab. The two tabs only draw a link.
- **The form** lists the Workstreams of the tenants the caller acts for
  (`registration_tenants`), which can be fewer than the cells the caller is shown: the
  security role reads the fleet and acts for the tenants its groups are mapped to, and the
  API answers a proposal for any other tenant as for a Workstream that does not exist. For
  a change of mode it lists the tool gateways of the Workstream with their mode: the ones
  whose own tags name it (`tenant_id` and `agent_id`), which are the ones the API checks
  the proposal against. A promotion to enforcing is proposed beside the promotion check of
  each of those gateways that only logs, with a checkbox that acknowledges calls that would
  have been denied; the API runs the check itself when the proposal is made and again when
  it is decided. The acknowledgement is let go when another Workstream is chosen. Tools to
  add are the approved tools of the catalog; tools to remove are the catalog tools a
  gateway of the Workstream serves now.
- **Who is offered what** follows the profile (`can_propose`, `can_decide_proposals`,
  narrowed by `portal_role` to the kinds the role may propose or decide, and by
  `registration_tenants` to the tenants the caller acts for). The two links that lead to
  the form are drawn only on a gateway or an agent of such a tenant. The proposer is never
  offered a decision on their own proposal. Every reader of a proposal that waits is told
  who decides it: a second person, of which roles, who holds the tenant of the Workstream.
- **A refusal is worded as what it is.** A 404 of a proposal that is being made reads "This
  Workstream was not found, or you do not act for its tenant". A 403 is headed "You do not
  hold the authority for this action" only where the API's rule is about who asks; a tool,
  a promotion check and the number of proposals that wait read "The API refused this
  request", with the API's sentence, and a refusal for want of the acknowledgement names
  the checkbox.
- **What an action did stays on screen** when the proposal cannot be read again afterwards:
  the outcome or the refusal, and after an approval the descriptor, above the failure of
  the read.
- **The proposal's page** shows the promotion check as it stood when the proposal was made
  and, once approved, as it stood at the approval, each with the Tool Gateway every verdict
  is about, and for a withdrawn proposal when and why it was taken back.
- **The list** asks the API for the status that is chosen, and says so when the API left
  proposals out of an answer (`X-Portal-List-Truncated`): a list that was cut is never
  drawn as the whole. Under every list the page says which proposals of a Workstream it
  holds (the newest 100, and every older one that still waits), so the list does not read
  as the whole history.

The API's contract for proposals is `../api/PROPOSALS_CONTRACT.md`; what the front end
reads and sends is in `API_CONTRACT.md`. Tests hold the shapes to the API's models
(`src/api/decisionContract.test.ts`) and run the page's rules on the answers the API's own
suite records (`src/actions/proposalsWire.test.ts`). Against an API that does not serve
proposals, or in a deployment that does not take them, the Proposals page says that change
proposals are not available here.

## Security posture, data access and shared accounts

Four reads, offered to every role with the feature flag on or off. None of them changes
anything, and none of their screens holds a control other than Retry and a copy button.

- **Security posture**, a tab of every agent (`GET /agents/{id}/posture`): what the security
  services of the agent's account hold about that agent. One card per service (Amazon
  GuardDuty, AWS Security Hub CSPM, Amazon Inspector, IAM Access Analyzer, AWS Config) with
  its state: enabled, not enabled, not granted by the cell, not readable or not applicable.
  The state of a service is kept apart from what it found. A service that is off, not
  granted or not readable shows no count, is never worded as "no findings", and raises no
  risk reason; its card says who decides (the owner of the account, or of the cell) and
  offers nothing to press, because the portal enables no service. Above the cards the tab
  shows what is known of the Runtime: the role it runs as, what it is deployed from, its
  network mode, who authorizes its callers, and whether its resource policy allows every
  principal. That statement is read together with the authorizer (`inbound_authorizer`): it
  is marked only on a Runtime whose callers AWS IAM authorizes, which is the one case in
  which the API raises a risk reason for it. On a Runtime whose callers present a token the
  service requires such a statement and checks the token first, and the tab says so instead
  of raising an alarm; with an authorizer that was not read it says that it is not known.
  The findings themselves, the role and the image are shown only when the API says the
  caller's role is sent them (`details_shown`); the tab says once who is. What AWS Config
  holds is worded as rule results, because the result of a compliant rule is listed too. A
  finding's id is shown as it is (only the account id of an ARN is masked), and so are the
  tag and the digest of the container image. Two numbers are counted by the API among what
  the caller is shown, and are worded that way for a caller who reads by tenant: the other
  Runtimes on the same role, and the account's other GuardDuty findings. The wording is in
  `src/components/governance/agent-tabs/postureView.ts`; the names and the states of the
  services, which the fleet page shares, are in `postureSources.ts` beside it.
- On the agent's **Overview**, a risk reason that comes from these reads links to the tab,
  and one line under the reasons names the services the risk level could not draw on
  (`Agent.posture_sources`), so that a level is not read as covering what was never read.
- **Data access**, the next tab (`GET /agents/{id}/data-access`): what the registration
  declares about data (classification, Memory) beside what the identity policies of the
  role the Runtime runs as allow it to reach (stores by kind, Memory settings, the guardrail
  and whether it holds a sensitive-information policy), with the differences as findings.
  What is observed is an upper bound read from Allow statements, so the tab lists what was
  not evaluated on every answer, with or without findings. Whether a sensitive-information
  policy is enough is never judged, and the findings are not part of the risk level. What an
  empty list of findings reads follows the API's own word for the comparison (`comparison`):
  "No difference was found" only when the comparison is complete; "no finding was raised
  from what was read" when something was not read or not compared; "nothing was compared"
  for an agent with no registration and when nothing could be read. The tab also says that
  what is read of the role is kept for up to 15 minutes, beside the time it was read at, so
  a finding is not expected to go the moment its cause is removed. The names of the role and
  the stores follow `details_shown` too, and the tab says once who is shown them: the
  security, platform and SRE roles for every agent, and an approver only where the
  approver's groups hold every tenant of the agent. Being shown an agent (through another
  group that reads the fleet) is not enough for that, so a name that was not sent reads "Not
  shown to you", not "to your role". The two lists of roles behind that sentence are held
  equal to the API's own by a test. The wording is in
  `src/components/governance/agent-tabs/dataAccessView.ts`.
- **Posture sources**, a section of the fleet page (`GET /fleet/posture`): for each account
  the portal reads, the state of the five services, GuardDuty AI Protection, and the
  account's GuardDuty findings split into those that name the role of an agent the caller
  is shown and those that name no agent's role, which are counted against no agent. Under a
  service that is off or could not be read the card shows the API's reason, an error code
  labelled as one. Whether the reads were asked for is worded as what the portal's
  configuration says, not as what the cell did: when they were asked for and none could be
  made, the card says that this is how a cell answers whose reader was not deployed with
  the grant.
- **Shared accounts**, the next section (`GET /fleet/shared-accounts`): each account several
  tenants share, its tenants, and whether the tenant-tag guard was found on it: verified
  (with the policy and where it is attached), not found (with the API's reason, what the
  state means, and that the guard is an opt-in) or not checked (with the reason). "Not
  found" covers an account that no service control policy binds, such as the management
  account of an organization, so its wording does not say that nothing is attached. Nor does
  it tell the reader to attach the guard: it says that the organization's administrators
  attach it from the blueprint's management stage, and names the section of the operator
  guide that says when and how ("Accounts shared by several tenants" in
  `docs/AGENT_FACTORY_PORTAL.md`). The page advises nothing that the guide does not. In
  such an account the `tenant-id` tag on a Runtime decides the tenant, so the Containment
  tab of an agent there carries one line that says so, with the state of the guard. The
  state is reported only and changes nothing about who may act. Only the word `verified` is
  ever shown as verified (`src/components/sharedAccountsView.ts`).
- **A Runtime or Tool Gateway whose tags name no tenant.** The API takes a tenant from the
  key `tenant-id` in that spelling alone, and from tags that hold the key in more than one
  spelling it takes none. An agent with no registration whose Runtime carries such tags,
  and such a gateway, are sent with no tenant and shown as "None", as one with no tag is.
  A registered agent keeps the tenant its registration names. The API says why in two
  sentences, and the front end shows both as sent, with no wording of its own: the refusal
  of a contain or a release on the Containment tab, and the reason on the Cost tab of an
  agent whose billed cost is not shown. The API sends no reason on the agent or on the
  gateway, so the Overview of neither page says why the tenant is "None".

Against an API that does not serve one of these reads (it answers 404) the two tabs say
that the view is not available here, the two fleet sections are absent, and the Overview and
the Containment tab say nothing of them. For the two tabs, and for the effective access of
the Tool subscriptions tab, only a 404 for the route itself counts as that: a 404 in which
the API names the agent ("Agent not found", when the inventory changed after the page was
loaded) is a failure and is shown with the API's sentence. Any other failure is shown as a
failure with Retry; a failed read of the shared accounts says that the state of the guard is
not known. Account ids are masked everywhere, including one inside a bucket's name or a
registry address.

A link on the Overview that leads to the Security posture tab is removed from the page
together with the Overview. The selected tab then takes the keyboard focus, so that it is
not dropped to the top of the page (`movesFocusToSelectedTab` in
`src/components/governance/agentDetailTabs.ts`).

The API keeps its own answers for these four reads as files
(`../api/tests/fixtures/wire/*.json`). `src/api/wireFixtures.ts` is a copy of them in which
each answer carries the type the front end reads it as, written by
`node scripts/sync-wire-fixtures.mjs`. The view tests run on that copy, and
`src/api/wireFixtures.test.ts` fails when the copy and the API's files differ, or when a
field the API sends is missing from the types or from `API_CONTRACT.md`. After the API
changed an answer: run the script, then the type check and the tests.

## Billed cost

Two reads, both `GET`, both answered by the API from a snapshot that its scheduled collector
stores. No request of the front end can cause a call to AWS Cost Explorer or AWS Budgets,
which bill by the request, so both screens may be opened and reloaded freely.

- **The Cost page** (`GET /cost/summary`, route `/cost`) is the cost of the fleet, for a
  caller the API shows it to: one of whose groups gives the finops or the platform role. The
  menu lists the page when `/config.json` says `features.cost: true` and the profile says
  `can_read_fleet_cost` (`src/components/cost/costAccess.ts`). Any other caller who opens
  the address reads the API's own refusal, and where the cost of one agent is. The page
  shows when the figures were collected and how far they can lag; four figures (month to
  date, allocated to an agent, unallocated, coverage); the cost allocation tags with their
  status and what to do about one that is not active; the accounts with the state of each;
  the cost by agent, tenant, application and cost centre; the budgets of the cells; and how
  many Runtimes carry each tag.
- **The "Billed cost" card** (`GET /cost/agents/{id}`) stands at the top of an agent's Cost
  tab, labelled "Billed (AWS Cost Explorer)", above the usage that was there before, which is
  labelled "Usage (telemetry)". It is shown to every role that is shown the agent. Only the
  state `ok` shows amounts: the month to date and the previous month, with the daily amounts
  behind a disclosure.

Every state that has no figure says so in words (`src/components/cost/costView.ts`, tested
state by state):

| What the API says | What the page says |
|---|---|
| `disabled` | cost is not collected in this deployment, and how it is switched on |
| `never_collected` | the collector has not completed a run yet |
| `snapshot_unreadable` | what the collector stored could not be read, with the error code |
| `stale` | the figures, under a warning that they can be out of date |
| an account that is not `ok` | the account's state in words with the API's reason, and no amount |
| a tag that is `inactive`, `not_seen` or `unknown` | "Not available" where a figure by that tag would be, with the reason |
| a budget that is not `ok` | why it was not read, and no amount |
| an agent state other than `ok` | the state as a heading with the API's sentence, and no amount |

- A figure that is not known is never drawn as zero: `null` reads "Not available". Zero is
  an amount that was read and is drawn as `$0.00`.
- A state word this build does not know reads "Not known", never "ok".
- Where the API sends a sentence (`detail`, `what_to_do`, `note`, `lag_note`, `basis`,
  `warnings`) the page shows that sentence; its own stand in only where none is sent.
- No account id is shown in full: the API masks it, and the page draws it as the rest of
  the portal does. The value of a tag (an agent, a tenant, an application, a cost centre)
  is drawn as it was sent: a cost centre code of twelve digits is a label, not an account
  id, and two such values that end alike must not read as one.
- The budget on an agent's card is the cell's, and is worded so.
- The figure of an agent is the cost that carries the two tags of its Runtime (`agent-id`
  and `tenant-id`) in the Runtime's account. What the agent uses in another account, such as
  an inference profile in the Platform account, is not in it. The API's `basis` sentence says
  so on the card, and the Documentation page says it too.

Against an API that does not serve these reads (it answers 404 for the route) the Cost page
says that the overview is not available here, and the Cost tab has no "Billed cost" card and
reads as before. A 404 that names the agent is a failure, shown with the API's sentence and
Retry.

Three things hold the front end to what the API sends, whenever the API is in the tree
beside it:

- `src/api/costContract.test.ts` compares the fields of the two answers in
  `src/api/client.ts` and in `API_CONTRACT.md` with the API's own models, and the state words
  this build has wording for with the API's lists. A field or a state the API adds fails
  there by name.
- `src/api/costWireFixtures.ts` is a copy of the API's own answers for the two reads
  (`../api/tests/fixtures/wire-cost/*.json`, in the states a screen has to draw), each typed
  as the front end reads it, so the compiler refuses a field the type does not declare. It
  is written by `node scripts/sync-wire-fixtures.mjs`, the script that writes
  `src/api/wireFixtures.ts`; a file the API adds for a further state is taken in without a
  change to the script.
- `src/components/cost/costWire.test.ts` runs the views on those answers, and fails when the
  copy and the API's files differ. After the API changed an answer: run the script, then the
  type check and the tests.

## What a caller is shown

The API may narrow every read to the tenants the caller's groups hold. The front end narrows
nothing for that itself and only says what the API tells it (`read_scope` on `/users/me` and
on the aggregate documents, `X-Portal-Read-Scope` on the two downloads):

- A caller whose reads are scoped sees one notice above every page that names the tenants,
  or says that no tenant is assigned to their groups. The fleet page heads its totals "Your
  tenants", the lists and their empty states say "your tenants", and a scoped export says
  what it holds. The "My tenants" switch is not offered, because the list is already narrowed.
- A caller who reads the fleet sees no notice and the wording the portal always had.
- A Tool Gateway of another tenant that one of the caller's agents subscribes to is shown as
  a reference: its policy mode and the subscribed tools, with a note, and no Policies or
  Connected agents tab. Nothing is asked of the API about its policies or callers.
- An agent, Tool Gateway or registration outside the caller's tenants answers 404 and shows
  the same "not found" state as an id that does not exist.
- Against an API that sends no `read_scope` nothing of the above appears.

The rules are in `src/components/shared/readScope.ts` and
`src/components/governance/gatewayView.ts`; the wire shapes are in `API_CONTRACT.md`.

## Runtime configuration

Nothing is configured at build time. The deployed site serves `/config.json`, written by
infrastructure next to the bundle, and the application loads it before it renders:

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
  "entra": { "tenantId": "<tenantId>", "clientId": "<spaClientId>", "apiScope": "api://<apiAppId>/access_as_user" },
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

- `apiBaseUrl`: the same-origin path `/api/v1` (what the portal stack writes), or an `https`
  URL for an API on another origin. See "Reaching the API" below.
- `authProvider`: `cognito` or `entra`. Only the matching block is required.
- `federatedSignIn`: optional, at the top of the file. The boolean `true`, which the portal
  stack writes when sign-in is Amazon Cognito with the SAML option on
  (`agenticai/portalSamlMetadataUrl`) and leaves out otherwise, says that people sign in at
  their organization's own identity source. The sign-in button then reads "Sign in with
  your organization's account" and names no user pool. It is read only beside
  `authProvider: "cognito"`, it words the button and changes nothing else, and anything
  else, a missing key included, leaves the button worded for the provider by name.
- `environment`: `nonprod` or `prod`; shown in the sidebar.
- `features.governedActions`: `true` enables the registration and approval screens, the review
  and retirement of a registration (also from the agent page), and the Containment tab.
  Anything else leaves them off, and then their code is never downloaded and only `GET`
  requests are made.
- `features.releaseApproval` and `features.changeProposals`: optional. The boolean `true`,
  which the portal stack writes with `agenticai/portalReleaseApproval` and
  `agenticai/portalChangeProposals`, switches on the release decision on the Release evidence
  view, and the Proposals page with the links that lead to it. Each counts only together
  with `features.governedActions`; anything else, a missing key included, leaves it off.
- `features.cost`: optional. The boolean `true`, which the portal stack writes when the
  deployment collects billed cost, lists the Cost page in the menu for a caller who is shown
  the cost of the fleet. Anything else, a missing key included, leaves it out. It switches
  nothing else: what there is to show is always the API's answer.
- `onboardingRepository`: optional. The repository that receives onboarding descriptors;
  leave the block out when there is none. `webUrl` is the `https` address of the repository
  page (an owner and a repository, nothing after them, written out plainly: a `?` or `#` at
  the end, an encoded character or a backslash is refused), `branch` defaults to `main`, and
  `pathTemplate` defaults to `onboarding/{tenantId}/{agentId}.json` and must contain
  `{agentId}`. The values only build a link that a person opens; the portal holds no
  credential for the repository.
- A missing file, invalid JSON, or a value that is empty or still a `<placeholder>` shows a
  configuration error page that names each problem. The application never starts half
  configured. The one exception is `onboardingRepository`: a block that is present and wrong
  only loses the link, and the onboarding page says why.

If `/config.json` is absent, the application falls back to `/config.local.json`, which is meant
for local development. Both files and the example are removed from `dist/` at build time, so a
build never ships a local configuration.

## Reaching the API

The portal serves its API on the site's own origin: the distribution that serves the bundle
forwards `/api/*` to the API, and `apiBaseUrl` is `/api/v1`. The firewall in front of the site
is then in front of every API request too.

- **Caller header.** Each request to a same-origin API carries `X-Portal-Caller` next to the
  bearer token, except the profile read. Its value is the caller key: a value the API hands
  to the signed-in person with their profile (`caller_key` of `GET /users/me`). The firewall
  limits requests per person by this header. Only the API's gateway can make a person's key,
  so nobody else can use up that person's allowance, and the gateway refuses a request whose
  header is not the key of the verified token's subject. The header does not carry the
  token's subject, and the front end reads no token.
  - The key is kept in memory by the API client and nowhere else: not in session or local
    storage, and not in the profile the pages read. A reload reads it again
    (`src/api/callerKey.ts`, `src/api/client.ts`; the header's name is in
    `src/auth/callerSubject.ts`).
  - The profile read carries no caller header, so it works before a key is known, after a
    key has been retired, and while the firewall is limiting the person's other requests.
  - When the gateway refuses a key (403 `{"message":"Forbidden"}`), for example after its
    secret was rotated while the page was open, the front end reads the profile again once
    and repeats the request once with the new key. If that is refused too, or the key did
    not change, the sentence in the table below is shown.
  - An API that hands out no key (`caller_key` absent or `null`: an older API, or one reached
    without its gateway) is sent no caller header and works as before.
- **An API on another origin still works.** A deployment made before the API moved behind the
  distribution has an absolute `apiBaseUrl`. The header is not sent there, because that API
  does not use it and its CORS configuration does not allow it. Nothing else differs.
- **Refusals that are not the API's.** The API's own errors carry a sentence in `detail`, which
  is shown as it is. The layers in front of it answer without one, so the front end says what
  happened (`src/api/gatewayErrors.ts`):

  | Answer | Shown |
  |---|---|
  | 401, any body | a fresh token and one retry, then one reload, then "Your session could not be verified. ..." (see "Sign-in"); never a second reload |
  | 403 `{"message":"Forbidden"}` from the API's gateway | one read of the profile for a new caller key and one repeat, then: "The portal's gateway refused the request before it reached the API. Reload the page and try again. If it is refused again, ask an administrator to check the portal deployment." |
  | 403 with a page instead of JSON, from the firewall | "The request was blocked by the portal's firewall." |
  | 429 with a `detail`, from the firewall's rate limit | that sentence ("Too many requests. Wait a minute and try again.") |
  | 429 without one, from the gateway's request budget | "Too many requests. Wait a moment and try again." |

  A 403 or 429 is not retried, except the gateway's 403 as described above, and except that
  the profile read at start repeats a 429 twice as described under "Sign-in". A request that
  gets no answer at all reads "The portal API could not be reached.".

### What the host must allow

With a same-origin API the browser needs no CORS configuration and sends no preflight. The
Content Security Policy needs these `connect-src` entries:

| Destination | Why | `connect-src` |
|---|---|---|
| The site itself | `/config.json` and every request under `/api/v1` | `'self'` |
| Amazon Cognito: the user pool's issuer endpoint and the hosted UI domain | the discovery document and the token endpoint, called from the browser | `https://cognito-idp.<region>.amazonaws.com` and `https://<prefix>.auth.<region>.amazoncognito.com` |
| Microsoft Entra ID | MSAL's metadata and token requests | `https://login.microsoftonline.com` |
| An API on another origin, only for a deployment that still has one | every API request | the API's origin |

Only the block of the configured provider applies. The blueprint's policy is
`connect-src 'self' https:`, which covers all of these; a stricter list is possible from the
table. Sign-in and sign-out are page navigations to the identity provider and are not
governed by `connect-src`.

The path to the API must leave four things alone, because the front end depends on them:

- `/api/*` goes to the API with its path, query string and the `Authorization`,
  `X-Portal-Caller`, `Accept` and `Content-Type` headers. The rule that answers unknown paths
  with `index.html` does not apply to it.
- An error answer keeps its status and body. A page substituted for an API error would be
  shown as a firewall block (403) or as a bare status.
- Nothing under `/api/` is cached, error answers included.
- `Content-Disposition` and `X-Portal-Read-Scope` come back on the two downloads.

## Sign-in

The provider is chosen by `authProvider`, and only that provider's library is downloaded.

- **Amazon Cognito** (`oidc-client-ts`): authorization code flow with PKCE against the hosted UI.
  The ID token is sent to the API as the bearer token, because the API checks the app client
  id as the audience: at its gateway, and again in each of its functions, which verify the
  token themselves. Sign-out goes to
  `<domain>/logout?client_id=…&logout_uri=…`.
- **Microsoft Entra ID** (MSAL): the access token for `entra.apiScope` is sent to the API.

**The sign-in page** carries one button, worded by the configuration and not by the
provider's code (`signInLabel` in `src/auth/providerSelection.ts`): "Sign in with Amazon
Cognito" for a user pool with its own users, "Sign in with Microsoft Entra ID", and "Sign in
with your organization's account" when `/config.json` says `federatedSignIn: true`. With
workforce sign-in over SAML the hosted sign-in passes the person straight on to the
organization's identity source, so the person never sees a page of the user pool, and the
button does not name one. The key words the button and nothing else: the redirect the
button starts is the same with it and without it. Signing out ends the portal's session and
the user pool's; it does not end a session at the organization's identity source.

**The groups in the profile menu are the API's.** The menu lists `groups` of the profile
(`GET /users/me`): the groups the API read for the caller, which the role and the tenants
follow from. No claim of the token is read for them. With workforce sign-in the token's
`cognito:groups` holds the group the user pool keeps for the identity provider, which is no
group of the person; the API leaves it out and lists what the identity provider sent (ids,
with AWS IAM Identity Center). With Microsoft Entra ID the list holds the app roles and the
groups of the token. A profile without groups has no such line, and a long list scrolls
inside the menu so that Sign out stays in reach (`userGroups` in
`src/components/userLabel.ts`, `ProfileMenu` in `src/components/Sidebar.tsx`).

After sign-in the portal reads the caller's profile (`GET /users/me`) and draws nothing until
it has answered, because the role in that answer decides what each page offers, and because
the answer carries the caller key every other request needs. A failed read
is repeated twice without a word (after 1 and 3 seconds, for no response, a 429 or a 5xx).
If it still fails, the page shows one card: "Your profile could not be read", the cause on a
line of its own (the API's sentence, or "The portal API could not be reached." when no answer
came), why nothing else is shown, and Retry and Sign out side by side
(`src/contexts/profileGateView.ts`). No page is shown without a profile, so no page says an
authority is not held when it is only not known.

**A 401 that persists ends on a sentence, not in a loop.** A request that is answered 401 is
sent once more with a renewed token. If that is refused too, the page reloads once, so that
the sign-in provider can start over: a session that has ended then lands on the sign-in
page. If a 401 survives in the page load that the reload started, the page stays and says
"Your session could not be verified. The API did not accept it, and neither renewing the
token nor reloading the page helped. Sign out and sign in again. If that does not help
either, ask an administrator to check the sign-in configuration: the token audience, the
requested scope, and the app client or app registration the API trusts." For the profile
read that is the cause on the profile card, beside Retry and Sign out; for any other request
it is the message of the page's own error card, and Sign out is in the profile menu. The
sentence names no single cause, because the page cannot tell them apart: a token the API
rejects, a deployment that does not pass the request on as the API expects it, or a session
that can no longer be renewed while its token still has up to a minute to live (the provider
still counts that session as signed in, so the reload does not lead to the sign-in page).

- What remembers the reload is a count in session storage, written before it
  (`src/api/authRetry.ts`, `src/api/client.ts`). A page load decides on the count it found at
  its first request, so a request that succeeds beside the refused one changes nothing.
- The count is removed when a sign-in is completed (each provider, after the redirect back
  from the identity provider: `src/auth/cognito/cognitoStartup.ts`,
  `src/auth/entra/entraStartup.ts`) and when a request with a token succeeds on another route
  than the profile read. It is not removed by a page start with a session that was already
  there, nor by a successful profile read: both happen in every page load, also in one where
  every other request is refused.
- With Amazon Cognito the address stays `/auth/callback?code=...` until the profile has been
  read. A page that is loaded again there cannot redeem the code a second time; it uses the
  session the load before left, when that has not expired, and opens the start page.

Register `https://<site>/auth/callback` as the redirect URL and `https://<site>/` as the sign-out
URL. The session is kept in session storage and ends with the tab. No token is written to local
storage.

## Run locally against a back end

Requires Node.js 22 or later.

```bash
npm ci
cp public/config.example.json public/config.local.json   # then fill in the values
npm run dev                                              # http://localhost:5173
```

To reach an API on another port without CORS, keep `"apiBaseUrl": "/api/v1"` and let the
development server forward `/api`:

```bash
AFP_DEV_API_TARGET=http://localhost:8000 npm run dev
```

The development server is then the API's origin as far as the browser can tell. A local back
end hands out no caller key, so no `X-Portal-Caller` is sent; a deployed API reached this way
hands one out, and it is sent.

Alternatively set `apiBaseUrl` to the API's full URL (`http` is accepted for `localhost` only)
and allow the development origin in the API's CORS settings. No caller header is sent to
another origin, so this works only against an API that does not require it: a local back end,
or a deployed API that is still reached directly. A deployed API behind the distribution has no
CORS configuration and requires the header, so a local build can reach it only through the
forwarding above, with `AFP_DEV_API_TARGET` set to the portal's URL. That path has not been
tried against a deployment.

Add `http://localhost:5173/auth/callback` and `http://localhost:5173/` to the identity
provider's redirect and sign-out URLs for local sign-in. `public/config.local.json` and
`public/config.json` are ignored by git.

## Build and check

```bash
npm run typecheck   # tsc -b
npm run lint        # eslint
npm test            # vitest, unit tests in src/**/*.test.ts
npm run build       # typecheck, then vite build into dist/
```

`dist/` is static: upload it to the site bucket and write `/config.json` beside it. The
application calls only the configured API and identity provider; it loads no font, script or
image from a third party.

The host must answer every path that is not a file of the bundle with `index.html`: the
application is one document, and every page is an address in it. That includes an address
whose last segment holds a dot: the id of a proposal is `<tenant>.<agent id>.<serial>`, and
a host that takes every dotted last segment for a file cannot load such a page again, open
it from a link or return to it after a session has ended. The files are `/index.html`,
`/config.json`, `/favicon.svg` and what is under `/assets/`; the blueprint's distribution
tells a file by the extension of its last segment (a dot, then one of the extensions the
bundle holds).

The application does its part from its side, so that its own links do not depend on how a
host tells a file. Every page address with an id is written by one module
(`src/components/shared/pagePaths.ts`): the id is encoded as one segment, and where it
holds a dot the address ends in a slash after it. The page of a proposal is
`/proposals/<tenant>.<agent id>.<serial>/`, whose last segment is empty, and the same page
opens from the address without the slash wherever the host serves the application for it.
A dot cannot be encoded away instead: a browser built on Chromium decodes `%2E` in a path
to a dot before it sends the request. A test lists every route that takes an id and holds
each address against the routes the application declares and against three ways a host
tells a file (`src/components/shared/pagePaths.test.ts`). One of the three is the
distribution's own: the module holds its rule for the name of a file (the line
`const FILE_NAME`), and the blueprint's conformance suite reads that line and holds it
equal to the rule of the distribution, so the line keeps its form.

The first download holds what every visit needs. The agent page, the access graph, the
observability screen, the Cost page, the onboarding intake, the Documentation page, the
governed actions (the release approval panel and the Proposals pages among them) and the
sign-in provider's library are fetched when they are first opened (`lazy` in `src/App.tsx`,
on the agent page and on the Release evidence view). `npm run build` prints an advisory when the entry chunk passes
500 kB.

A tab that was opened before the site was updated asks for page files that are gone, because
the site is published without the files of the bundle before it. One boundary around the
pages (`src/components/shared/PageBoundary.tsx`, inside the profile gate in `src/App.tsx`)
catches that, and any fault while a page is drawn: the page area says "This page could not
be loaded" and offers "Reload the portal", while the menu, the profile and the notice of
what the caller is shown stay. The failure belongs to the address it happened at (the path
and the query string), so opening another page, or the browser's Back button, lets go of it
without a reload. Without the boundary the same failure removed the whole portal from the
screen.

## Inventory, risk and hand-off to CloudWatch Omni

- The agents list is one inventory: registered agents and runtimes that were only detected
  ("Registered", "Not registered", "Registered, not running"). State, risk level and flags are
  always written in words; colour only supports them. On the fleet page every agent is counted
  once as approved, awaiting approval or not registered.
- The owner group is an agent's accountable owner; the sponsor (the accountable person) is
  optional. An agent in an account where the portal has no reader role is still listed, marked
  "No reader role in this account", and each panel that needs the role says so instead of
  asking the API. A fact that a reader could not read is shown as unknown, never as clear. An
  empty answer that comes with a note from the API is shown with that note, not as "nothing
  recorded".
- A tool gateway that only the organization registry detected is listed the same way: with its
  account, Region, authorizer and protocol, marked "No reader role in this account" (or
  "Reader role unreachable", "Not listed by the reader"). Its tools, tenant, policy engine and
  policies read "Not readable", never "none" or "0", and those panels do not ask the API. On
  the fleet page such gateways are counted as "whose policy cannot be read", and in the access
  graph they stand alone, because who can call them is not known.
- No page shows an account id in full: an account is shown by its alias, or masked to its last
  four digits. Empty values are written in words, not as a dash.
- The filters are kept in the address (`/agents?lifecycle=awaiting`, `?account=`, `?risk=high`,
  `?state=registered_only`), which is how the fleet tiles link to the agents they count.
- Export fetches the file with the bearer token and saves it under the name the server gave.
  "Download evidence" on an agent page does the same for one JSON document about that agent:
  the agent, its registration and decisions, reviews, containment, risk, tool gateway policy
  hashes, the latest release, security posture, data access, and what could not be read. The
  security posture and data access sections hold what the caller is shown, as those two tabs
  do: the findings of the security services and the names of the data stores are in the
  document only if the person who downloads is shown them on the agent's tabs. The role the
  Runtime runs as and its container image are never in it. The note under the button and
  the Documentation page say this from one wording (`src/components/governance/evidenceView.ts`),
  and a test holds its list of sections equal to the API's model of the document. Every role
  that can read the agent can download it, with the feature flag on or off. When either
  download fails, the page shows the API's sentence (for example that the caller could not
  be verified) after its own, as for any other request; an error with no such sentence names
  the status.
- "My tenants" on the agents list keeps the agents of the tenants the signed-in person holds.
  It is shown only to someone who holds some tenants and not all of them, is off by default,
  and is remembered for the browser session.
- A retired registration reads "Retired" everywhere. The fleet page counts retired
  registrations in a tile of their own, shown only when there is one. While its runtime is
  still deployed the agent's page says so and what is left to do. Once nothing is deployed the
  API closes its obligations: the agent then has no risk badge and no flag chips, and nothing
  about it is worded as unknown.
- Where the API supplies a CloudWatch Omni URL, the portal links to it in a new tab. Nothing
  from Omni is embedded.

## Accessibility

`axe-core` is a development dependency so the same version can be run against the built site
from a headless browser. Every route was checked with it in a signed-in state, with governed
actions on, at 1280 and 1024 pixels wide, and reported no violation. Things to keep when changing the UI:

- every control has a visible focus ring (`:focus-visible` in `src/index.css`) and a name;
- the first Tab stop is a "Skip to main content" link;
- a link inside a tab of an agent's page that leads to another tab leaves the keyboard focus
  on the selected tab, not at the top of the page;
- the access graph has a Table view with the same relationships and the same detail panel;
- definition lists are `<dl>` with `<div>` groups of one `<dt>` and `<dd>` (use `Field`);
- text on a light background uses `slate-600` or darker.

## API

Every request the front end makes, with its response type, is listed in
[API_CONTRACT.md](API_CONTRACT.md). The typed client is `src/api/client.ts`.

## Layout

```
src/
  main.tsx                 loads /config.json, selects the sign-in provider, renders
  config/                  runtime configuration loader and the error page
  auth/                    provider-neutral context, token broker, the wording of the
                           sign-in button (providerSelection.ts), and the caller header's
                           name with the rule for where it may be sent
    cognito/               Amazon Cognito provider (the only importer of oidc-client-ts), and
                           the session a page load starts with (cognitoStartup.ts)
    entra/                 Microsoft Entra ID provider (the only importer of MSAL), and the
                           redirect a page load came back from (entraStartup.ts)
  api/                     typed read-only client, 401 handling (authRetry.ts: one reload,
                           then a sentence), the caller key, wording of refusals in front of
                           the API; wireFixtures.ts and costWireFixtures.ts hold the API's own
                           answers for the posture reads and the billed cost reads, for
                           tests only
  contexts/                the caller's profile, the rule for reading it again, and the
                           wording of the page shown when it cannot be read
  actions/                 governed actions: registration, approval, review, retirement and
                           containment; release approval (releaseClient.ts, releaseView.ts,
                           ReleaseApprovalPanel.tsx) and change proposals (proposalsClient.ts,
                           proposalView.ts, Proposals.tsx, ProposalForm.tsx,
                           ProposalDetail.tsx), each with a switch of its own (loaded only
                           when enabled)
  onboarding/              the onboarding intake: the form, and the pure module that builds
                           the descriptor, the command, the pull request text and the link
  components/              screens, grouped as in the navigation; the two fleet sections
                           (posture sources, shared accounts) with their wording rules
    developer/             Golden paths and My agents, with their wording rules
    cost/                  the Cost page, the "Billed cost" card of an agent, their wording
                           rules (costView.ts) and who the menu offers the page to
    governance/            agents and tool gateways; evidenceView.ts says what the evidence
                           document holds; proposalAccess.ts says who is offered a change
                           proposal, for the menu and the two tabs that link to the form
    governance/agent-tabs/ the tabs of an agent, among them Security posture and Data access
    shared/                pieces every screen uses; sentence.ts closes a cause that is shown
                           beside a sentence of the portal's own; PageBoundary.tsx is the
                           boundary around the pages; pagePaths.ts writes the address of
                           every page that is opened for an id
scripts/
  sync-wire-fixtures.mjs   copies the API's own answers into src/api/wireFixtures.ts and
                           src/api/costWireFixtures.ts
```

## Licence and origin

Parts of this front end are derived from the Agentic Governance Platform (Apache-2.0). Those
files carry `SPDX-License-Identifier: Apache-2.0` and a notice that they were modified; files
written for the portal carry `SPDX-License-Identifier: MIT-0`. See [`../NOTICE`](../NOTICE) and
[`../THIRD_PARTY.md`](../THIRD_PARTY.md).
