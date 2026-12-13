# Agent Factory Portal

The Agent Factory Portal is the product surface of the Agent Factory: the place where the personas of the operating model (README section 1.3) see and use the platform's capabilities. It is opt-in. Nothing else in the blueprint depends on it, and a deployment without it behaves exactly as before.

The portal is read-only by default: the agent inventory, assurance and operations views, and the governance catalog. The developer views are read-only too: golden paths, my agents and the onboarding intake. Opt-ins add to that: governed registration and approval of agent records; incident containment for the cells that grant it; cell by cell, reads of the account's security services and of what an agent's role can reach; billed cost from a snapshot that a schedule takes; the answer to the production approval of a cell's Workload pipeline; and change proposals that end in a change descriptor. Each is off unless a deployment asks for it. "Roadmap" lists what is built and what is left out, with the reason. "Support envelope" says what was proven on a live deployment, on which build, and what was not.

The portal is the system of record and decision for agents: which agents exist, who owns them, what they may reach, what was approved and by whom. Amazon CloudWatch Omni is the place for their telemetry: traces, sessions, topology, investigation and evaluations. The portal links to Omni rather than repeating it (see "Hand-off to Amazon CloudWatch Omni").

The portal does not change a Workstream cell. The one exception is incident containment, which a cell grants explicitly. Every other change to a cell is a pull request that the cell's own pipeline deploys. The portal holds no repository credential and opens no pull request: where a change starts in the portal, the result is a descriptor, and optionally a pre-filled link that a person opens under their own identity. With release approval switched on, an authorized person can also answer the production approval of a cell's Workload pipeline in the portal. The pipeline deploys; the portal hands over the decision and records who took it.

## Why it exists

The blueprint treats the Agent Factory as a product with four planes. Three of them were reachable only through code, descriptors and AWS consoles:

| Plane | Before | With the portal |
| --- | --- | --- |
| Developer experience | Templates, CLI and repository workflows | Golden-path catalog with versions, support status and adoption; an onboarding intake that produces the descriptor and the pull request text; "my agents" with the latest run of each cell's Workload pipeline |
| Platform control | Registry records and pipeline context | Governance catalog: agents, tools, Guardrail profiles, models; change proposals for a policy engine's mode and for a Workstream's tool subscriptions, decided by a second person and handed over as a change descriptor |
| Workstream execution | Team-owned cells | Unchanged. The portal has no surface here. |
| Assurance and operations | CloudWatch, CodePipeline and Registry consoles per account | One inventory of every agent in the organization with its state, owner and risk level; fleet health, access graph, effective policy, effective access per tool, a check before a policy engine is switched from logging to enforcing, security posture, data access, release evidence with the pipeline's production approval answered beside it, traces, billed cost by allocation tag; incident containment |

## Operating-model rules it keeps

The portal is built to the rules the blueprint publishes, and the conformance suites pin each one: `tests/conformance/phase-27-agent-factory-portal.test.ts`, `phase-28-portal-governed-actions.test.ts`, `phase-29-portal-containment-and-inventory.test.ts`, `phase-30-portal-tenant-tag-guard.test.ts`, `phase-31-portal-reader-grants.test.ts`, `phase-32-portal-developer-experience.test.ts`, `phase-33-portal-cost.test.ts`, `phase-34-portal-governed-decisions.test.ts` and, for the tenant-tag guard, `scp-bypass-regression.test.ts`.

| Rule | How the portal keeps it |
| --- | --- |
| Capabilities are consumed through code, descriptors and pipelines, not administrator sessions | The portal shows state and evidence. It is not an administration console. Where a change starts in the portal, as in the onboarding intake and in a change proposal, the result is a descriptor for a pull request and not a change. |
| Workstream mutation is pipeline only | The portal creates no resource in a Workstream account and holds no mutating permission there. It holds no repository credential and opens no pull request. With release approval it answers the production approval of a cell's Workload pipeline, which runs in the Platform account: the pipeline deploys, and an approval lets a release that the pipeline already built go on. |
| Central visibility must not become central write access | The API role and the cell fleet reader role hold read actions only. Synthesis fails if a non-read action is added to the reader. The cost reader and the billing tag reader are read-only roles of their own, with closed lists of actions. The one exception is incident containment, which a cell grants explicitly by deploying a role of its own (see "Incident containment"). Reading wide gives no authority: by default a product team reads its own tenants, and every action stays bound to the tenants a caller's groups hold. |
| Tool Gateways use `AWS_IAM` in the default profile | The portal does not change any Gateway or Runtime authorizer. |
| Every denial has a positive twin | The role boundaries are asserted both ways in the conformance suite and exercised live before a release. |

## Architecture

```
 Management account (once per organization, optional)
   trusted access and a delegated administrator for AWS Agent Registry auto-detection
   management stage: AgenticAI-SCP-14-TenantTagGuard on the accounts several tenants share   (opt-in; validated attached once)
   agent-factory-portal-billing-reader                                              (optional, with billed cost)
     role AgenticAI-PortalBillingTagReader-<env>: lists cost allocation tags and their status, no amount
        trusts only AgenticAI-AgentFactoryPortalCost-<env> of the Platform account, with an external id

 Platform account
   agent-factory-portal-edge (us-east-1)   CloudFront-scope web ACL: allow list, API request limits per
                                           person and per source address; logged with credentials
                                           protected, no request sampling
   agent-factory-portal-agent-registry     agent records, decided by a person      (opt-in)
   agent-factory-portal-discovery-registry organization-wide auto-detection         (opt-in)
   agent-factory-portal (platform Region)
     Amazon CloudFront + private Amazon S3     static web application, config.json
     Amazon CloudFront, /api/*                 the portal API, a second origin of the same distribution
     AWS Secrets Manager                       origin secret, four generations (three after a first deployment)
     Amazon Cognito user pool  or  Microsoft Entra ID   sign-in
     Amazon API Gateway HTTP API               reached through the distribution
     AWS Lambda (authorizer)                   asked before every route: origin secret, token, caller key
     AWS Lambda (read-only API), role AgenticAI-PortalApi-<env>
        reads   AWS Agent Registry records (agents, tools, detections), Guardrail profiles,
                Workload pipeline executions (release evidence, my agents),
                the CloudWatch Omni Context Graph of its own account,
                service control policies of the accounts several tenants share (only with such an account),
                the cost snapshot (with billed cost),
                the Registry descriptors the refresh function stored (with the Registry cache),
                the state of the pipelines the cells name (with release approval)
        assumes AgenticAI-PortalFleetReader-<env> in each cell
     AWS Lambda (registrar), (approver)        governed registration and approval  (opt-in)
     AWS Lambda (containment), role AgenticAI-PortalContainment-<env>               (opt-in)
        assumes AgenticAI-PortalContainmentTarget-<env> in the cells that granted it
     AWS Lambda (sweeper), role AgenticAI-PortalContainment-Sweeper-<env>           (with containment)
        assumes AgenticAI-PortalContainmentTarget-Sweep-<env> in those cells
     Amazon SQS sweep queue and dead-letter queue, two Amazon CloudWatch alarms      (with containment)
     AWS Lambda (release approver), role AgenticAI-PortalReleaseApprover-<env>      (opt-in)
        answers the production approval of the pipelines the cells name, and no other approval
     AWS Lambda (proposer), role AgenticAI-PortalProposer-<env>                     (opt-in)
     AWS Lambda (change approver), role AgenticAI-PortalChangeApprover-<env>        (with the proposer)
        each assumes AgenticAI-PortalFleetReader-<env> in the cells that let it, to check a proposal
     AWS Lambda (cost collector), role AgenticAI-AgentFactoryPortalCost-<env>       (opt-in)
        run by a schedule, reached by no route; assumes AgenticAI-PortalCostReader-<env>
        in the accounts that granted it, and the billing tag reader of the management account
     Amazon EventBridge rule (the schedule), Amazon DynamoDB (the cost snapshot), one alarm   (with billed cost)
     AWS Lambda (Registry cache refresh)       on by default in production, opt-in elsewhere
        run by a schedule every 15 minutes, reached by no route; reads the configured registries
        and keeps descriptor fields for up to 24 hours
     Amazon EventBridge rule, Amazon DynamoDB (the descriptors), two alarms         (with the Registry cache)
     Amazon DynamoDB                           append-only audit trail

 Workstream cell account (one per cell)
   agent-factory-portal-fleet-reader
     role AgenticAI-PortalFleetReader-<env>, read-only:
        AgentCore Runtime, Gateway, targets, Policy Engine and policies, resource policy, tags
        CloudWatch alarms, metric names and metric data
        Logs Insights over the spans log group
        the account's security services                                             (opt-in grant)
        identity policies of Runtime roles, settings and tags of the stores they name   (opt-in grant)
     trusts only AgenticAI-PortalApi-<env> of the Platform account, with an external id
        (and the portal's proposer and change approver roles, only with agenticai/portalProposalChecks=true)
   agent-factory-portal-cost-reader                                                 (opt-in)
     role AgenticAI-PortalCostReader-<env>: cost and usage of the account from AWS Cost Explorer,
        and the budgets named agenticai-*
        trusts only AgenticAI-AgentFactoryPortalCost-<env> of the Platform account, with an external id
   agent-factory-portal-containment                                                 (opt-in)
     role AgenticAI-PortalContainmentTarget-<env>: Runtime resource policy, session stop
        trusts only AgenticAI-PortalContainment-<env> of the Platform account, with an external id
     role AgenticAI-PortalContainmentTarget-Sweep-<env>: reads the policy, stops sessions, writes no policy
        trusts only AgenticAI-PortalContainment-Sweeper-<env> of the Platform account, with an external id
   agent-factory-portal-external-reader                                             (opt-in)
     role AgenticAI-ExternalInventoryReader-<env>: read-only inventory for an external tool
```

The web application loads `config.json` at start, so one build serves every environment. The read API has `GET` routes only. Each opt-in adds its own function, its own role and its own routes, so that a decision can never be taken with the read role. The API bundle holds ten entry points, and every function that is deployed has a role of its own: the read API and the gateway authorizer always; the registrar and the approver with governed actions; the containment function and the sweeper with containment; the release approver with release approval; the proposer and the change approver with change proposals; the cost collector with billed cost. The authorizer, the sweeper and the cost collector serve no route.

### Request path

Every client calls the API at `<portal URL>/api/v1` (the `PortalApiBaseUrl` output). The API is a second origin of the web distribution, so the allow list and the web ACL stand in front of every API request, and the browser reaches the API on the portal's own origin. The API has no CORS configuration.

A request passes four places, in this order:

1. **The web ACL** (edge stage, us-east-1). Sources outside the allow list are blocked. API requests are then limited twice, per signed-in person and per source address, and answered 429 above a limit. The AWS managed rule groups follow. A request body over 8 KB is blocked, except on API paths (`/api/`), where a registration may be larger.
2. **The distribution.** The `/api/*` behaviour caches nothing, forwards every viewer header except `Host`, refuses a request in clear text instead of redirecting it, and adds the origin secret in the header `x-origin-verify`. A header of that name sent by a viewer is replaced.
3. **Amazon API Gateway and the portal's authorizer function.** Before the gateway counts a request against a route budget or invokes a function, it asks the authorizer function. That function checks that the request came through the distribution (the origin secret), that the token is good, and that `X-Portal-Caller` is the caller key of the token's subject. A request that fails one of these reaches no function and uses no route budget.
4. **The function behind the route.** It verifies the token again itself and takes the caller's role from nothing else, so an event handed to a function directly carries no weight.

The gateway has three authorizers, all served by the one authorizer function. Which one a request meets follows from its route, and from nothing the client sends:

| Authorizer | Routes | What is checked |
| --- | --- | --- |
| `PortalOrigin` | `GET /api/v1/health` | The origin secret |
| `PortalSession` | `GET /api/v1/users/me`, the profile read, and no other route | The origin secret and the token. No caller key: this is the route that hands it out |
| `PortalCaller` | Every other route, reads and writes | The origin secret, the token and the caller key |

What a refused request is answered:

| Request | Answer | From |
| --- | --- | --- |
| A header the route's authorizer needs is missing: the origin header on any route, the token on every route but health, the caller key on every route but health and the profile read | 401 `{"message":"Unauthorized"}` | The gateway, which does not ask the authorizer |
| The origin header is not an accepted generation of the origin secret | 403 `{"message":"Forbidden"}` | The authorizer |
| The token is malformed, expired, or of another issuer or audience | 401 | The authorizer |
| The caller key is not the key of the token's subject: another person's key, a guessed one, the subject itself, the key with anything added, removed or changed | 403 | The authorizer |
| A signed-in person in no persona group | 403 on the profile read, 401 on every other route | The read function, then the gateway: such a person is handed no caller key |

What a person reads in the web application when a layer in front of the API answers. The API's own errors carry a sentence of their own, which the page shows as it is.

| Answer | The page says |
| --- | --- |
| 403 from the gateway | After one new read of the profile and one repeat of the request: "The portal's gateway refused the request before it reached the API. Reload the page and try again. If it is refused again, ask an administrator to check the portal deployment." |
| 403 from the web ACL, which is a page and not JSON | "The request was blocked by the portal's firewall." |
| 429 from the web ACL | "Too many requests. Wait a minute and try again." |
| 429 from a route budget of the gateway | "Too many requests. Wait a moment and try again." |
| 401 | After a renewed token, one repeat and one reload: "Your session could not be verified." and what to do (see "Sign-in options") |
| No answer at all | "The portal API could not be reached." |

API Gateway keeps an authorizer's answer for 60 seconds under the header values it was given for, a refusal and a failure included. A refusal that was right when it was given can therefore stay for up to a minute after its cause is gone. The web ACL's limits count over 60 seconds too, so "wait a minute" holds for both. A kept answer never lets an expired token through, because the functions verify the token on every request. The settings and the reasons for them are in `apps/agent-factory-portal/api/README.md` ("The gateway authorizer").

**The origin secret.** A value in AWS Secrets Manager that Amazon CloudFront adds to every request it sends to the API. It tells the API that a request came through the distribution, and so past the allow list and the web ACL. The API's own endpoint (the `PortalApiOriginUrl` output) stays reachable from the internet and answers nobody who does not carry the secret: 401 without the header, 403 with a wrong one. The secret is not an authentication factor. Whoever reads it is in the position of a caller of the API's own endpoint and still needs a valid token.

The stack keeps the secret as numbered generations. While CloudFront sends generation N, the stack holds N-1 (when there is one), N, N+1 and N+2: four generations, three after a first deployment. The authorizer accepts all of them. Raising N by one in a deployment is the rotation (see "Rotating the origin secret"). The stack lets two roles read the secrets: the authorizer function's, and the one that deploys the stack. The generation CloudFront sends can also be read from the distribution's configuration.

**The caller key.** The web ACL limits API requests per person. It runs before any portal code, so it can only count on something the client sends, and it cannot check that value. The value is the caller key: 43 characters, a keyed hash of the person's subject id under one generation of the origin secret. It does not contain the subject, and a subject id does not lead to it without the secret.

- A person is handed their key in the answer of the profile read (`GET /api/v1/users/me`), which no cache may keep, and by nothing else. The web application reads the profile first, keeps the key in memory only, and sends it as `X-Portal-Caller` on every other request. It reads no token and sends the subject in no header.
- The authorizer refuses a request whose header is not, byte for byte, the key of the token's subject. It makes keys with the generation after the one CloudFront sends, which is in its secret only, and accepts a key made with any generation it holds.
- A key changes only with a rotation. It stays accepted through the two rotations after it was handed out. After the third the gateway refuses it, and the web application reads the profile again once and repeats the request once with the new key. The page does not have to be loaded again.
- The key is a counting key and never an identity. No function decides anything on it.

**Request limits.**

| Limit | Default | Where it is set | Answer above it |
| --- | --- | --- | --- |
| API requests of one signed-in person (one caller key) | 300 in 60 seconds | Web ACL rule `ApiRateLimitPerCaller`; `agenticai/portalApiCallerRateLimit` | 429 with `{"detail":"Too many requests. Wait a minute and try again."}` and `retry-after: 60` |
| API requests of one source address | 900 in 60 seconds | Web ACL rule `ApiRateLimitPerSource`; `agenticai/portalApiSourceRateLimit` | The same 429 |
| Requests for the web application of one source address | 1,000 in 5 minutes | Web ACL rule `RateLimitPerSource` | 403 |
| The read routes together | 25 a second, burst 50 | Route budget of the HTTP API | 429 from the gateway |
| The profile read | 30 a second, burst 60 | A route budget of its own | 429 from the gateway |
| Contain, and release | 100 a second, burst 200, each | Route budgets of their own | 429 from the gateway |
| Approve a production release, and reject it (with release approval) | 25 a second, burst 50, each | Route budgets of their own | 429 from the gateway |
| Propose a change, withdraw it, approve it, and reject it (with change proposals) | 25 a second, burst 50, each | Route budgets of their own | 429 from the gateway |
| Health | 5 a second, burst 10 | A route budget of its own | 429 from the gateway |

The two cost reads are read routes and share the read budget. The decision routes of release approval and of change proposals have budgets of the size the reads share, and not smaller: a route's budget is one bucket for every caller and a request is counted before the function decides who may act, so a smaller budget could be used up by one signed-in person of any role. What a flood can ask of such a function is held by its two execution environments.

The per-person rule comes before the per-address rule. The requests of a person over the limit stop there and no longer count against the address, so the other people behind that address keep being served. Synthesis refuses a caller limit above the source limit, a limit under 10, and a source limit that would let one address use the whole shared read budget or the whole budget of the profile read.

Measured on the deployed validation portal. Each line names the commit whose build it was measured on, and the figures are in `docs/evidence/agent-factory-portal-open-items.md`:

- One person who sent 10 reads a second was first limited by the web ACL after 43.5 seconds on `dc8da49`, and after 46.4 seconds on `4b082b8`. A second person reading once a second beside them was served 120 of 120 in both runs.
- One person who sent 50 reads a second was first limited by the web ACL after 18.2 seconds (`4b082b8`; this measurement was not repeated on `dc8da49`). Until then the shared read budget answered 429 to that person and to others: a second person, sending from another source address, lost 11 of 90 reads, all of them in those first seconds.
- The same flood on the contain route cost the second person nothing: 90 of 90 requests were answered (`4b082b8`).
- Requests under a caller key that nobody was handed were served to nobody and counted against nobody. On `dc8da49`, 393 of 400 were refused at the gateway and 7 were answered 429 by the web ACL, and a reader beside them was served 75 of 75. On `4b082b8` all 400 were refused at the gateway.
- 600 requests in six seconds at the API's own endpoint, each with another origin header, were served to nobody, while 21 of 21 requests through the distribution were served. On `4b082b8` the gateway refused all 600 with 403. On `dc8da49` it refused 459 with 403 and answered 141 with 503: see "Limits of the request path".

**What the web ACL keeps of a request.** It stores no bearer token, cookie, origin secret or caller key. It samples no request, so the sampled requests view of the AWS WAF console is empty for this web ACL; use the web ACL log. In the log, and in anything else that collects the web ACL's data such as Amazon Security Lake, the values of `authorization`, `cookie` and `x-origin-verify` are replaced with a fixed word, and the caller key with a one-way hash, so the log still tells one person's requests from another's. The API's access log names the subject of the token and never the caller key.

What the request path leaves open is listed under "Known limits".

## Personas and roles

Sign-in groups map to portal roles. The role decides what a person may see and, with the opt-ins, which decisions they may take.

| Portal role | Persona | Amazon Cognito group | Reads |
| --- | --- | --- | --- |
| `platform` | Platform engineering | `platform-engineering` | The fleet |
| `security` | Security and risk | `security-and-risk` | The fleet |
| `sre` | Platform SRE | `platform-sre` | The fleet |
| `finops` | FinOps | `finops` | The fleet |
| `approver` | Human approvers | `human-approvers` | The tenants of the caller's groups |
| `developer` | Product and domain teams | `product-teams` | The tenants of the caller's groups |
| `readonly` | Read-only access | `portal-readonly` | The tenants of the caller's groups; the fleet for a group mapped to `"*"` |

A signed-in user who belongs to no mapped group is refused.

### What each role reads

Central visibility is for the central personas. By default (`agenticai/portalReadScope=tenant`) the four central roles read the fleet, and every other role reads the tenants its groups hold in `agenticai/portalGroupTenantMap`. Reading wide gives no authority: every action stays bound to the role and to the tenants the caller's groups hold.

- **The tenant map decides.** `agenticai/portalGroupTenantMap` maps a group to the tenant ids its members read and may act for, with or without governed actions. While reads are scoped by tenant, synthesis stops without it. A group with a scoped role that the map does not name reads nothing, and its members are told that no tenant is assigned to their groups.
- **A read-only group can read the fleet.** Map it to `"*"`: that is how an auditors' group reads everything and can do nothing. `"*"` is accepted only for a group whose role is `platform` or `readonly`.
- **A caller in several groups** reads the widest scope any of them gives. The role, and with it the authority, is still the single highest one.
- **Whose an item is.** An agent belongs to the tenant of the place its Runtime runs in: the tenant of the cells configured for that account and Region, and in an account several tenants share, the tenant its `tenant-id` tag names. Its registration counts too: an agent whose registration claims another tenant than the place it runs in is read only by someone who holds both. A Tool Gateway belongs to its place in the same way. A registration belongs to the tenant it names.
- **What belongs to no tenant.** A Runtime detected in an account with no cell is read by the fleet-reading roles only, also after a team registers it. The team still reads its registration.
- **What a scoped caller is shown of the rest.** Nothing: no count of what is hidden and no directory of other tenants' agents. An agent, Tool Gateway or registration of another tenant answers 404 on every route, exactly as an id that does not exist, and a registrar or approver who acts on a record of a tenant they do not hold is answered the same way. The one thing shown across tenants is a reference: a Tool Gateway of another tenant that one of the caller's agents subscribes to is listed with its policy mode and the subscribed tools, and without its targets, policies and callers.
- **How an answer says it is scoped.** The web application shows one notice above every page that names the tenants read, heads the fleet totals "Your tenants", does not offer the "My tenants" switch, and names a scoped export `agents-scoped-<date>`. The API states the scope in `read_scope` on the profile and on the aggregate documents, and in the header `X-Portal-Read-Scope` on every answer to a mapped caller.
- **The opt-out.** `agenticai/portalReadScope=fleet` makes every mapped role read the fleet. It suits an organization with one tenant, or one that wants an open inventory. It changes no authority.

The rules are in `apps/agent-factory-portal/api/README.md` ("Read scope"); the code is `portal_api/read_scope.py`.

### What each role may decide

With governed actions on, roles also carry authorities, for the tenants the tenant map gives their groups:

| Portal role | Registrar (create, change, submit, delete) | Approver (approve, reject, retire, attest a review) | Tenants |
| --- | --- | --- | --- |
| `platform` | yes | yes | every tenant |
| `developer` | yes | no | tenants of the user's groups |
| `approver`, `security` | no | yes | tenants of the user's groups |
| `sre` | no | no | tenants of the user's groups, used for containment only |
| `finops`, `readonly` | no | no | none |

With containment enabled for a cell:

| Portal role | Contain | Release | Condition |
| --- | --- | --- | --- |
| `security`, `platform` | yes | yes | Holds the agent's tenant (`platform` holds every tenant). The person who contained an agent cannot release it, whatever their role. |
| `sre` | yes | no | Holds the agent's tenant |
| others | no | no | |

The tenant that decides is the tenant of the place the Runtime runs in (the cells configured for its account and Region), not the tenant a registration claims.

With release approval switched on:

| Portal role | Approve a production release | Reject it | Condition |
| --- | --- | --- | --- |
| `approver`, `security`, `platform` | yes | yes | Holds the tenant of every cell that names the pipeline (`platform` holds every tenant). Whoever proposed a change that was approved for the Workstream in the last 30 days cannot approve its release, whatever their role, and can still reject it |
| others | no | no | |

With change proposals switched on:

| Change | Propose it, and withdraw one's own proposal | Approve or reject it | Condition |
| --- | --- | --- | --- |
| The policy mode of a Workstream's Tool Gateways | `security`, `platform` | `security`, `platform` | Holds the tenant of the Workstream (`platform` holds every tenant). The person who made a proposal cannot decide it, whatever their role |
| The tools a Workstream subscribes to | `developer`, `platform` | `approver`, `security`, `platform` | The same |

The tenant of a pipeline and of a Workstream is the one the cell configuration gives it, never one a registration claims. A member of a `security` group reads the fleet and acts only for the tenants the tenant map gives that group, so such a person is offered a decision or a proposal for those tenants and no other.

### Who is shown which detail

Some of what the portal reads names people or resources, and is sent only to the roles that need it. Every other mapped role that reads the agent is sent the rest.

| Detail | Sent to | Every other role that reads the agent is sent |
| --- | --- | --- |
| Who contained an agent, why, and the history of attempts | `security`, `platform`, `sre` | Whether the agent is contained, since when, and whether containing again is worth it |
| The findings of the security services, the role a Runtime runs as and its container image | `security`, `platform`, `sre` | The state of each service and its counts |
| The names of the role and of the data stores it can reach | `security`, `platform`, `sre` for every agent; `approver` for the agents of the tenants the approver's groups hold | What is declared, the findings, and how many stores of each kind the role can reach |
| The billed cost of the fleet, which is the cost of whole accounts | A person one of whose groups gives the `finops` or the `platform` role. It is decided on every group and not on the single highest role | The billed cost of each agent they read, on the agent's page |

## Sign-in options

**Amazon Cognito (default).** The stack creates a user pool with no self sign-up, required TOTP MFA and the authorization code flow with PKCE. A signed-in local user can change nothing on their own profile that the portal reads: the app client may write one attribute, `locale`.

**Workforce sign-in over SAML (an option of the Amazon Cognito mode).** Users sign in through AWS IAM Identity Center and the user pool holds no passwords of its own.

1. Deploy the portal stage once without the option and read two outputs: `PortalSamlAcsUrl` and `PortalSamlAudience`. They exist in both modes, so the SAML application can be created before the option is turned on.
2. In the IAM Identity Center console, add a customer managed SAML 2.0 application with those two values ("Application ACS URL" and "Application SAML audience"). Its configuration and its attribute mappings are console steps: they have no public API. The console creates the application as soon as its wizard is opened ("Add application", "I have an application I want to set up", "SAML 2.0", "Next"). A wizard that is left at that point leaves an incomplete application behind, which the list shows with "Show incomplete configurations": complete it or remove it. Under "Edit attribute mappings" set `Subject` to `${user:subject}` (format persistent), `email` to `${user:email}` and `groups` to `${user:groups}`. Assign the groups whose members use the portal, and copy the application's SAML metadata URL ("IAM Identity Center SAML metadata file").
3. Deploy the portal stage again with that URL as `agenticai/portalSamlMetadataUrl` (https), and with `agenticai/portalGroupRoleMap` and `agenticai/portalGroupTenantMap` keyed by group id. A group's id is its `GroupId` in the identity store: `aws identitystore list-groups --identity-store-id <IDENTITY_STORE_ID>`. `agenticai/portalSamlGroupsAttribute` names the SAML attribute that carries the groups (default `groups`). Keep the metadata URL outside source control: its last segment holds the id of the management account, in base64.

**Key both maps by group id, not by group name.** IAM Identity Center sends the ids of a person's groups in `${user:groups}`, not their names. A role map keyed by names gives nobody a role, and every person is then answered 403. Synthesis says so in a note whenever the option is on.

What to know. Each point was seen live unless it says otherwise, in two runs on a second environment: on the build of commit `4b082b8`, and again on the build of commit `dc8da49`, on which the final gate ran. Where the two builds differ, the point says what `dc8da49` does. The runs were not repeated on the builds of commits `a946825` and `b54004e`, the second of which is the build this guide describes: between `dc8da49` and `b54004e` nothing changed in the user pool and its app clients, in the token verification or in the sign-in of the web application.

- **The groups attribute.** The user pool holds a custom attribute, `groups`, in both modes, so turning the option on or off never changes the pool's schema. A federated user's groups are stored there and reach the token as `custom:groups`: the bare id for a person in one group, and `[<id>, <id>]` for a person in two. The API reads that claim only from the token of a federated user, so a value on a local user's profile gives no role.
- **Nobody writes their own groups.** A federated person's tokens cannot write the attribute, and neither can a local user's.
- **Turning the option on replaces the app client.** Local sign-in and workforce sign-in use two different app clients, never both in one deployment. The switch creates the one and deletes the other in the same deployment: the client id changes (`PortalUserPoolClientId`), the web application's `config.json` and the token audience follow, and everyone signs in again. The user pool is not replaced. A token a local user held before the switch is worth nothing afterwards: its client no longer exists. Turning the option off again was not run. It is the same replacement in the other direction, because the two modes are two client resources. A deployment that stays in one mode keeps its client.
- **Who cannot sign in.** A person who is not assigned to the application, and a person who is in no group at all, are refused by IAM Identity Center itself ("No access", and "Bad input"). A person whose groups map to no role signs in and is refused by the portal: the profile read answers 403.
- **A change of groups reaches the portal at the person's next sign-in.** A session that is open keeps its role until its tokens can no longer be renewed, which is up to 8 hours with the stack's settings. Removing a person from a group in IAM Identity Center does not take the role away before that. To take a role away sooner, remove the person from the group and delete the person's profile in the user pool, as the live runs did after each check. A token that was already issued is still accepted until it expires, up to an hour. That a session ends at the moment its profile is deleted was not measured, and whether a global sign-out of the user is enough was not tested. A profile that is made again at the person's next sign-in has a subject of its own, like the profile of a renamed user.
- **Sign out ends the portal's session, not the one at IAM Identity Center.** The next sign-in in the same browser needs no credential while that session lasts.
- **The user pool knows a federated person by the IAM Identity Center user name.** The portal's records and its two-person rule go by the subject of that profile, so treat a renamed user as a new person.
- **Amazon Cognito adds a group of its own.** It puts every federated user into a group named after the user pool and the provider, and the ID token carries it. The API does not count it as a group of the person: the profile read lists only the groups the identity provider sent (seen live for a person in two groups: exactly the two ids). A key of that name in the role map or in the tenant map gives nobody a role or a tenant. That last sentence rests on the code and its unit tests: no deployment with such a key was run. Do not map that name, and do not name a user pool group of your own `<user pool id>_...`: the API leaves every user pool group whose name begins that way out of a person's groups.
- **What the web application shows with the option on.** The sign-in page reads "Sign in with your organization's account" and names no user pool, and the button leads straight to IAM Identity Center. The stack writes `"federatedSignIn": true` into `config.json` when, and only when, the option is on. The profile menu lists the person's groups as the API read them: the ids IAM Identity Center sent, not their names.
- **Remove local users once the option is on.** The sign-in then leads to IAM Identity Center only, and a local user left in the pool gets no token.
- **The 2,048 character limit** (from the service documentation, not run). Amazon Cognito stores all the groups the application sends for a user in that one attribute, which holds at most 2,048 characters, brackets and commas included. It does not cut a longer list: it refuses the sign-in. In the stored form each group id of 36 characters takes 38, so 53 groups are 2,014 characters and fit, and a 54th makes the value 2,052. Synthesis repeats the limit as a note whenever the option is on.
- **Group values other than ids** (unit tests only). A provider that sends names must send several groups as several values of the attribute: a single value that holds a comma-separated list is read as one group name. A name must equal its key in both maps exactly.

Both runs were made on a second environment that was created from nothing with the build under test and removed afterwards. What they did not cover is under "Support envelope".

**Microsoft Entra ID.** Set `agenticai/portalIdentityProvider=entra` and supply `agenticai/portalEntra` (`tenantId`, `spaClientId`, `apiAudience`, `apiScope`) plus `agenticai/portalGroupRoleMap`, which maps Entra app roles or group object ids to portal roles. No user pool is created; the authorizer function and every API function validate tokens against the tenant issuer. The profile menu then lists the app roles and the groups the API read from the token. By a decision of the blueprint's owner, this option is covered by unit and conformance tests and is not validated live.

**What a person sees when sign-in does not work.** After sign-in the web application reads the caller's profile and draws nothing until it has answered, because the role in that answer decides what each page offers. A failed read is repeated twice. If it still fails, the page shows one card with the cause, why nothing else is shown, and Retry and Sign out. If the API refuses a session, the web application renews the token and repeats the request once, and then reloads the page once. If the session is refused again after that reload, the page does not reload a second time: it says "Your session could not be verified", advises to sign out and sign in again, and names what an administrator checks, which is the token audience, the requested scope, and the app client or app registration the API trusts. A first deployment whose audience or app client does not match what the API trusts ends on that sentence.

## Deploy

Build the two application bundles first, from a checkout of the blueprint (see `apps/agent-factory-portal/README.md`):

```bash
(cd apps/agent-factory-portal/api && ./build.sh)
(cd apps/agent-factory-portal/web && npm ci && npm run build)
```

`build.sh` takes two files from the blueprint around it and puts them in the package: the golden-path catalog (`blueprints/golden-paths.json`) and the statements of the tenant-tag guard (`packages/organizations/src/scps/scp-14-tenant-tag-guard.statements.json`). It stops when one is missing or breaks its contract. `GOLDEN_PATHS_FILE=<path>` ships another catalog and `GUARD_STATEMENTS_FILE=<path>` another statements file. The package includes the entry points for every Portal Lambda function. The portal stage asks for the entry point of every opt-in that is switched on, and stops on a package that was built before that function existed. The API functions and the web application must be of one build and go out in one update of the portal stack: the authorizer asks for a caller key that only the read function of the same build hands out.

1. Edge web ACL, in us-east-1, Platform account:

   ```bash
   npx cdk deploy --context stage=agent-factory-portal-edge \
     --context agenticai/portalEnvironment=nonprod \
     --context agenticai/portalAccountId=<PLATFORM_ACCOUNT> \
     --context agenticai/portalAllowedCidrs=<CIDR>[,<CIDR>]
   ```

   The portal is a workforce application, so the stage requires an allow list. Pass `agenticai/portalExposure=public` only when it must be reachable from any address. `agenticai/portalApiCallerRateLimit` and `agenticai/portalApiSourceRateLimit` change the two API request limits (see "Request path").

2. Fleet reader role, once per Workstream cell account, with that account's credentials:

   ```bash
   npx cdk deploy --context stage=agent-factory-portal-fleet-reader \
     --context agenticai/portalEnvironment=nonprod \
     --context agenticai/portalCellAccountId=<CELL_ACCOUNT> \
     --context agenticai/portalAccountId=<PLATFORM_ACCOUNT> \
     --context agenticai/portalExternalId=<EXTERNAL_ID>
   ```

   When the Platform account also hosts Runtimes or Gateways, deploy the reader there too and list the account as a cell. Two optional grants add reads to the same role: see "Security posture reads" and "Data-access reads" below. A third option adds two principals to the role's trust and no read: see "Change proposals (opt-in)".

3. Portal, Platform account and Region:

   ```bash
   npx cdk deploy --context stage=agent-factory-portal \
     --context agenticai/portalEnvironment=nonprod \
     --context agenticai/portalAccountId=<PLATFORM_ACCOUNT> \
     --context agenticai/portalWebAclArn=<PortalWebAclArn output of step 1> \
     --context agenticai/portalOriginSecretGeneration=1 \
     --context 'agenticai/portalGroupTenantMap={"product-teams":["<TENANT>"],"human-approvers":["<TENANT>"],"portal-readonly":["<TENANT>"]}' \
     --context 'agenticai/portalCells=[{"tenantId":"<TENANT>","agentId":"<AGENT>","accountId":"<CELL_ACCOUNT>","region":"<REGION>","externalId":"<EXTERNAL_ID>","pipelineName":"<WORKLOAD_PIPELINE>"}]'
   ```

   - `agenticai/portalOriginSecretGeneration` is required. Pass 1 at the first deployment and the value of the stack's `PortalOriginSecretGeneration` output at every later one. Synthesis stops without it. There is no default, because a later deployment that fell back to 1 would undo every rotation and could leave the API refusing requests.
   - `agenticai/portalGroupTenantMap` is required while reads are scoped by tenant, with or without governed actions. Pass it, or set `agenticai/portalReadScope=fleet`.
   - The stack reserves concurrency for its functions: 70 concurrent executions for the read function and the authorizer, 80 with governed actions, 105 with containment. The three further opt-ins reserve more: 2 with release approval, 4 with change proposals, 1 with billed cost, which is 112 with everything on. AWS Lambda keeps 100 unreserved in an account, so the account's concurrency limit must leave that room, or the update that switches an opt-in on fails.
   - Read the outputs. `PortalUrl` is the portal. `PortalApiBaseUrl` is the API through the distribution: point every client at it. `PortalApiOriginUrl` is the API's own endpoint, which refuses a request without the origin secret.

Keep real account ids, the external ids, the tenant map and the cell list outside source control, as with the rest of the `agenticai/*` context. The same holds for the SAML metadata URL, whose last segment holds the id of the management account in base64.

The order of a deployment with opt-ins, each step under its own heading below:

1. Build both bundles from one checkout.
2. Render the execution documents and attach them, where a stage deploys through a scoped execution role.
3. The edge stage.
4. In each cell account: the fleet reader, with the grants that cell decided on, and the containment stage and the cost reader stage where the cell grants them.
5. Optional, in the management account: the billing tag reader stage.
6. Operators, in the Platform account: the agent Registry stage when governed actions are wanted, and the discovery Registry stage for the organization-wide inventory.
7. The portal stage, with the context of every opt-in that is switched on and the matching flags on the cells.

The cell stages come before the portal stage. A cell whose reader or cost reader is deployed later is not shown wrongly in the meantime: what the role would feed reads as not readable or role missing, never as a wrong value. For the proposal checks the order is a rule: the cell's reader with the grant first, the portal second, and the other way round to take the grant back.

### Deploying through a scoped CloudFormation execution role

Four rendered documents cover the portal's stages. Each is one managed policy on the CloudFormation execution role of the account it is rendered for:

| Document | Account | Stages it covers | What the three opt-ins of this release changed in it |
| --- | --- | --- | --- |
| `portal` | Platform | `agent-factory-portal-edge`, `agent-factory-portal` | Nothing. It is 6,108 of the 6,144 characters a managed policy holds |
| `portal-extension` | Platform, on the same role as `portal` | `agent-factory-portal` | It holds what the portal stack has needed since `portal` was full: the origin secrets, the schedule of the cost collector, and the roles of the release approval function and of the two proposal functions. With the Registry cache, which came after that release, its schedule statement covers the refresh rule as well, and one more statement lets the stack set the time to live of the cache table. Seven statements, 2,460 characters |
| `portal-cell` | Each account that deploys a role for the portal | `agent-factory-portal-fleet-reader`, `agent-factory-portal-containment`, `agent-factory-portal-external-reader`, `agent-factory-portal-cost-reader` | One more role name, `AgenticAI-PortalCostReader-*` |
| `portal-billing` | Management (payer) | `agent-factory-portal-billing-reader` | New. It manages the billing tag reader role and nothing else, so the management account's execution role cannot create a fleet reader, a containment role or a cost reader there |

```bash
python3 pipelines/bootstrap/render-cfn-execution-policy.py portal \
  --account-id <PLATFORM_ACCOUNT> --region <REGION> > portal.json
python3 pipelines/bootstrap/render-cfn-execution-policy.py portal-extension \
  --account-id <PLATFORM_ACCOUNT> --region <REGION> > portal-extension.json
python3 pipelines/bootstrap/render-cfn-execution-policy.py portal-cell \
  --account-id <CELL_ACCOUNT> --region <REGION> > portal-cell.json
python3 pipelines/bootstrap/render-cfn-execution-policy.py portal-billing \
  --account-id <MANAGEMENT_ACCOUNT> --region <REGION> > portal-billing.json
```

Attach `portal` and `portal-extension` to the one execution role of the Platform account. The edge stage deploys under `portal` as well.

**Render and attach again before an opt-in is switched on.** An execution role that still carries a document rendered from an earlier build is refused the new resources. With an earlier `portal-extension`, the portal stage stops at the role of the release approval function or of a proposal function, and with billed cost at the schedule rule. With an earlier `portal-cell`, the cost reader stage stops at its role. `portal` is unchanged, to the byte. The sweeper's role in a cell, the two optional grants on the fleet reader and the proposal checks fall under names `portal-cell` already covered.

Neither Platform document gives the execution role an action on a pipeline, on the data of the audit table or on a Registry. `portal-extension` passes the three new roles to AWS Lambda and to no other service, and lets the schedule rule target the portal's own functions only.

### Governed registration and approval (opt-in)

Registration and approval record decisions about agents. They deploy nothing: deployment still happens only through the Workload pipeline of the owning cell.

Agent records live in their own Registry. The Platform Registry approves automatically, because the Platform pipeline is the authority for tool records; an agent record is decided by a person, so its Registry has no auto-approval rule and a submitted record waits in `PENDING_APPROVAL`. Creating a Registry is a protected authority, so operators deploy it in its own stage and the portal stack only receives its id and ARN (the same custody rule as the Omni hub keys):

```bash
# Operators, once per environment:
npx cdk deploy --context stage=agent-factory-portal-agent-registry \
  --context agenticai/portalEnvironment=nonprod \
  --context agenticai/portalAccountId=<PLATFORM_ACCOUNT>

# Then the portal stage with:
  --context agenticai/portalGovernedActions=true \
  --context agenticai/portalAgentRegistryId=<PortalAgentRegistryId> \
  --context agenticai/portalAgentRegistryArn=<PortalAgentRegistryArn>
```

The tenant map of step 3 also decides which group may register and approve for which tenant.

The Workload pipeline publishes each deployed agent's record to the same Registry with `pipelines/publish_agent_record.py` (the Registry id is under `/agenticai/registry/agents/v1/<env>/id`); a record published that way has no portal submitter, so any approver may decide it.

What the opt-in adds, and what it never does:

| Added | Guarantee |
| --- | --- |
| Registrar function, role `AgenticAI-RegistryRegistrar-<env>` | Creates, changes, submits and deletes agent records in the agent Registry. Cannot decide an approval and cannot touch the Platform Registry. |
| Approver function, role `AgenticAI-RegistryApprover-<env>` | Approves or rejects a submitted record, confirms a periodic review and retires a registration. Cannot create or change one. The person who submitted a record cannot decide it, whatever their role. |
| Audit trail (DynamoDB, point-in-time recovery) | Every decision about a record, allowed or refused, with who and why. The functions can append; none can change or delete an entry. A caller who lacks the authority is refused and leaves nothing in a history. A caller who holds the authority and not the record's tenant is answered as if the record did not exist, and leaves nothing in a history either. Both refusals are in the function's log with a request id. So nobody writes into the history of a record they have no part in, and each function's role can write only its own kind of entry. Every rule identifies a person by the subject id of their token; the label recorded beside it (a verified or directory-set email or user name) is for reading. |
| Rules of the registration core | An approved record cannot have its runtime, gateway, tool subscriptions, risk class or data classification changed; that needs a new registration. Any other change returns the record to draft for a new review. A registration cannot name a Runtime, Gateway or policy engine that runs in a cell of another tenant; where several tenants share an account and Region, only someone who holds all of them can register or approve a resource there, because an ARN does not say whose it is. A review date is at most 366 days ahead. |
| Token verification | The read function and the registrar, approver and containment functions verify the caller's token themselves (signature, issuer, audience, expiry), so an event handed to a function directly carries no weight. |

Where SCP-11 is attached, add the approver role to the protected authority manifest (purpose: registry), or its status decisions are denied by the organization.

### Organization-wide inventory (opt-in)

By default the inventory holds what is registered and what the cell readers see. AWS Agent Registry auto-detection adds every AgentCore Runtime and Gateway of the organization's accounts, with nothing to deploy in those accounts. That is how an agent that nobody registered, in an account the platform does not manage, becomes visible.

1. Management account, once per organization. These are AWS Organizations operations that only the management account can perform:

   ```bash
   aws organizations enable-aws-service-access --service-principal agent-registry.amazonaws.com
   aws iam create-service-linked-role --aws-service-name agent-registry.amazonaws.com
   aws organizations register-delegated-administrator \
     --account-id <PLATFORM_ACCOUNT> --service-principal agent-registry.amazonaws.com
   ```

2. Platform account (the delegated administrator), once per Region:

   ```bash
   npx cdk deploy --context stage=agent-factory-portal-discovery-registry \
     --context agenticai/portalAccountId=<PLATFORM_ACCOUNT>
   ```

3. The portal stage with `agenticai/portalDiscoveryRegistryId` and `agenticai/portalDiscoveryRegistryArn` (outputs of step 2).

What to expect, from the service documentation and from the live run of 2026-11-27 and 2026-11-28 that `docs/evidence/agent-factory-portal-inventory-and-containment.md` records. That run was made on the release before this one.

- An organization can have one organization-scoped Registry per Region, and it detects in its own Region only. Deploy the stage in each Region the organization runs agents in.
- The first discovery of existing resources can take up to 20 minutes. After that the Registry follows creations, changes and deletions.
- Detected records are drafts named `aws-autodetected-<account>-<region>-<resource>`. The portal reads them and never edits, submits or approves them: the decision about an agent is its registration in the agent Registry.
- In that run every Runtime and Gateway of the organization's management account was detected, and none of the Registry's own account. List the Platform account as a cell (step 2 of "Deploy") when it hosts Runtimes or Gateways; the cell reader covers it.
- A Runtime that only this Registry detects, in an account with no cell, belongs to no tenant: the fleet-reading roles read it, and a product team does not (see "What each role reads").
- Removing it needs three steps in order, because detected records cannot be deleted while detection is on: turn auto-detection off on the Registry, delete its records, then delete the stack.

### Incident containment (opt-in, per cell)

Containment is the one write the portal can perform in a Workstream account. A cell grants it by deploying a role of its own; a cell that does not deploy it cannot be contained from the portal.

```bash
# Cell account, with that account's credentials:
npx cdk deploy --context stage=agent-factory-portal-containment \
  --context agenticai/portalEnvironment=nonprod \
  --context agenticai/portalCellAccountId=<CELL_ACCOUNT> \
  --context agenticai/portalAccountId=<PLATFORM_ACCOUNT> \
  --context agenticai/portalExternalId=<EXTERNAL_ID>

# Then the portal stage, with "containment": true on that cell in agenticai/portalCells
# (governed actions must be on: containment uses the same audit trail).
```

The stage deploys two roles in the cell. `AgenticAI-PortalContainmentTarget-<env>` is the grant: it is assumed by the containment function and can write a Runtime's resource policy. `AgenticAI-PortalContainmentTarget-Sweep-<env>` is assumed by the background sweeper and cannot: it reads the policy and stops sessions. Each trusts exactly one role of the Platform account, with the external id. The outputs are `PortalContainmentTargetRoleArn` and `PortalSweepTargetRoleArn`.

Running sessions are found through the names of the Runtime's session log streams. A cell whose agents are instrumented but write no output can add its spans as a second source: deploy the containment stage with `--context agenticai/portalContainmentSpans=true` and set `"containmentSpans": true` on the cell. That grants the cell's two roles a Logs Insights query on the spans log group, and a role that can run a query there can read span content (prompts, tool output), so it is off by default.

See "Incident containment" below for what it does and what it cannot do.

#### Accounts shared by several tenants

The reference model is one cell per account, and there the account itself says whose a Runtime is. When cells of several tenants are configured for one account and Region, the portal cannot tell from an ARN whose a Runtime is, so:

- For containment, the Runtime's own `tenant-id` tag decides, and only when it names one of the tenants configured there. A Runtime with no such tag, or with a tag the portal's role in the cell cannot read, can be contained and released by the `platform` role only.
- A registration that names a Runtime, Gateway or policy engine in that account can be created and approved only by someone who holds every tenant configured there.
- For reading, while reads are scoped by tenant, the `tenant-id` tag of a Runtime and of a Tool Gateway decides which tenant's people read it: an agent with its traces, metrics and incident state, a gateway with its policies. One with no such tag is read only by someone who holds every tenant configured there, and by the fleet-reading roles. The cell's fleet reader reads the tag.

That makes the tag an authority. Whoever can write it decides which tenant reads a Runtime or a Tool Gateway, and which tenant's responders may act: a principal of another tenant that could set the tag could contain a Runtime that is not its own, and only the `platform` role could then release it. So in a shared account the tag has to be tied to the tenant of whoever writes it. The blueprint's way to do that has three parts:

- Tag whoever deploys for one tenant only with that tenant (`tenant-id`): the CloudFormation execution role of that tenant's pipeline, its GatewayAdmin role. A role that deploys for several tenants carries no tenant tag, and the guard then trusts it to name the right tenant.
- Set the tag when the Runtime or Gateway is created.
- The tenant-tag guard. With an organization, the `management` stage attaches it as a service control policy, `AgenticAI-SCP-14-TenantTagGuard`, to exactly the accounts named and never to an organizational unit: `--context 'agenticai/tenantTagGuardAccountIds=["<ACCOUNT>"]'`. Without an organization, the same statements go into the permissions boundary of the account's roles.

**The statements of the guard are the set that was measured, and the guard was validated attached as a service control policy, once.** The statements were measured four times on 2026-11-30, each time as the identity policy of probe roles in a shared account. The first, the second and the fourth measurement each found something the statements had to answer, and they were corrected after each:

- The statements of commit `4b082b8` refused a create that carries the tenant tag to a principal without a tenant tag. Commit `1781bd7` corrected that.
- The statements of commit `dc8da49` let a request that holds the tag in two spellings put another tenant's `tenant-id` on a tenant's own Runtime or Gateway, and on a Gateway it creates. They also refused a principal without a tenant tag the create of a Runtime endpoint that carries the tenant tag. Ten statements corrected both. The third measurement was made of those ten, and every request of it was answered as the statements intend: both defects of the second measurement are closed.
- Those ten statements let a principal of another tenant remove a tenant tag that had just been assigned to a Runtime or Gateway, in the minutes in which authorization does not yet see the new tag. The fourth measurement found that, and the sixth statement was made to name the removal as well.

The statements shown here are the ten with that correction, and the fourth measurement went on to measure them: no such removal passed, in 767 requests, and every request that was sent again was answered as the statements intend. The four measurements are described under "What was measured, and what was not" below.

What the attachment has to show: that AWS Organizations takes this document, which holds a policy variable on a resource tag and `ForAnyValue:StringLike`, as a service control policy; that a refusal then reads as one of a service control policy; how long attaching and detaching take to bind; and that the portal reports the account as verified, and as not found again after a detach. One run showed each of the four, on 2026-12-01, but for one part of the third: how soon a new session is bound after an attachment. The ten statements shown here stood as one service control policy on one shared account in `eu-west-1` for 37 minutes 6 seconds, and were then detached:

- **Inside the policy the statements answered as they had as an identity policy.** The matrix was sent again: 175 steps, of which 93 were refused, 78 allowed and 4 not taken by the service, and none differs from what the statements say. 203 of the 205 cases of the conformance suite's cases file were sent; the other two need a Runtime of another account and Region. Each of the 93 refusals names the service control policy with its ARN, the one by AWS STS included. All 255 other spellings of the key were refused. 767 untag requests by another tenant, after a create or an assignment, were refused, and the tag was never removed. The tenant a resource was just assigned to sent 202 untag requests for its own tag, in two series: 83 were refused while authorization did not yet see the tag, and 119 passed once it did, as the statements say.
- **A deployment passed.** Under an execution role without a tenant tag, the AWS CloudFormation path passed with the `tenant-id` stack tag: a create, an update of a stack tag, an update of a property and a delete. A twin stack whose tag spelled the key `Tenant-Id` was refused, and the refusal named the policy.
- **A session tag from outside is the limit it was.** A caller from an account that the policy does not bind, with a session tag, acted as the tenant the tag names (see "What the guard does not close").
- **The portal followed.** A portal of the build of commit `a946825` reported the account as verified at its read 14 minutes 14 seconds after the attachment, and as not found at its read 30 seconds after the detachment. Its live module for shared accounts passed 4 of 4 with each expectation. The portal keeps the state it read of an account's guard for 15 minutes, so its report can follow an attachment or a detachment by up to that long.
- **How it was attached.** One CloudFormation stack in the management account held one policy with the ten statements, and attached it to that account alone. The stack was the validation's own and not the `management` stage: the stage also sets a description on the policy, which that stack did not, and the portal reported verified without it.

What to know before a guard is attached or detached, each measured in that run:

- **A session that is already in use keeps its earlier answer for 300 seconds.** Amazon Bedrock AgentCore went on answering such a session as before for 300 seconds from the session's first request, after the attachment and after the detachment alike. A new session, and AWS IAM, had the new answer within seconds. So a session that is in use when the guard is attached is not bound for up to five minutes, and one that is in use when it is detached stays bound for up to five minutes. How soon a new session is bound after an attachment is open: none was made in the first 219 seconds.
- **A tag request can be decided on the tags as they were for nearly five minutes, and that is no bound.** The last answer that did not see a new tenant tag came 292.6 seconds after the tag was assigned; in the fourth measurement it was 244.5 seconds. After a change of the tenant tag, leave five minutes and then ask until the answers agree.
- **AWS CloudTrail does not say that the policy refused.** It records a request to Amazon Bedrock AgentCore that the policy refused as `AccessDenied` with no message. A watch for refusals by the guard must not look for the policy's name there.

What that run does not show: any Region other than `eu-west-1`; how soon a new session is bound after an attachment; an attachment that stays, in an account with real tenant deployments; an attachment through the `management` stage itself, which attaches the same ten statements and also sets a description on the policy; and a harness and IAM users beyond the cases that were sent. So attach the guard first to an account where a refused deployment can be afforded, and check there that each role that deploys still creates a Runtime and a Gateway with the tag and, where a stage creates one, a Runtime endpoint. Tenants that must not be able to act as one another are kept apart by accounts of their own, which is the reference model. In an account that tenants share without the guard, whoever may tag a Runtime or a Tool Gateway there decides its tenant.

These are its statements, all ten (3,773 characters as one policy; a service control policy holds 5,120):

```json
[
  {
    "Sid": "TheTenantTagStaysWithItsTenant",
    "Effect": "Deny",
    "Action": ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
    "Resource": ["arn:aws:bedrock-agentcore:*:*:runtime/*", "arn:aws:bedrock-agentcore:*:*:gateway/*"],
    "Condition": {
      "ForAnyValue:StringEquals": { "aws:TagKeys": ["tenant-id"] },
      "Null": { "aws:ResourceTag/tenant-id": "false" },
      "StringNotEquals": {
        "aws:ResourceTag/tenant-id": "${aws:PrincipalTag/tenant-id}",
        "aws:RequestTag/tenant-id": "${aws:ResourceTag/tenant-id}"
      }
    }
  },
  {
    "Sid": "TheTenantTagIsSetToItsOwnTenant",
    "Effect": "Deny",
    "Action": "bedrock-agentcore:TagResource",
    "Resource": ["arn:aws:bedrock-agentcore:*:*:runtime/*", "arn:aws:bedrock-agentcore:*:*:gateway/*"],
    "Condition": {
      "Null": { "aws:PrincipalTag/tenant-id": "false", "aws:RequestTag/tenant-id": "false" },
      "StringNotEquals": { "aws:RequestTag/tenant-id": "${aws:PrincipalTag/tenant-id}" }
    }
  },
  {
    "Sid": "OnlyATenantPrincipalChangesTheTenantTag",
    "Effect": "Deny",
    "Action": ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
    "Resource": ["arn:aws:bedrock-agentcore:*:*:runtime/*", "arn:aws:bedrock-agentcore:*:*:gateway/*"],
    "Condition": {
      "ForAnyValue:StringEquals": { "aws:TagKeys": ["tenant-id"] },
      "Null": { "aws:PrincipalTag/tenant-id": "true", "aws:ResourceTag/tenant-id": "false" },
      "StringNotEquals": { "aws:RequestTag/tenant-id": "${aws:ResourceTag/tenant-id}" }
    }
  },
  {
    "Sid": "TheTenantTagHasOneSpelling",
    "Effect": "Deny",
    "Action": ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
    "Resource": ["arn:aws:bedrock-agentcore:*:*:runtime/*", "arn:aws:bedrock-agentcore:*:*:gateway/*"],
    "Condition": {
      "ForAnyValue:StringEqualsIgnoreCase": { "aws:TagKeys": ["tenant-id"] },
      "ForAllValues:StringNotEquals": { "aws:TagKeys": ["tenant-id"] }
    }
  },
  {
    "Sid": "TheTenantTagIsSetInOneSpellingOnly",
    "Effect": "Deny",
    "Action": [
      "bedrock-agentcore:TagResource",
      "bedrock-agentcore:CreateAgentRuntime",
      "bedrock-agentcore:CreateHarness",
      "bedrock-agentcore:CreateGateway"
    ],
    "Resource": "*",
    "Condition": {
      "ForAnyValue:StringEqualsIgnoreCase": { "aws:TagKeys": ["tenant-id"] },
      "ForAnyValue:StringLike": {
        "aws:TagKeys": ["T?????-??", "tE????-??", "teN???-??", "tenA??-??", "tenaN?-??", "tenanT-??", "tenant-I?", "tenant-iD"]
      }
    }
  },
  {
    "Sid": "NoTenantPrincipalClaimsWhatNamesNoTenant",
    "Effect": "Deny",
    "Action": ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
    "Resource": ["arn:aws:bedrock-agentcore:*:*:runtime/??*", "arn:aws:bedrock-agentcore:*:*:gateway/??*"],
    "Condition": {
      "ForAnyValue:StringEquals": { "aws:TagKeys": ["tenant-id"] },
      "Null": { "aws:PrincipalTag/tenant-id": "false", "aws:ResourceTag/tenant-id": "true" }
    }
  },
  {
    "Sid": "ATenantPrincipalCreatesOnlyForItsOwnTenant",
    "Effect": "Deny",
    "Action": [
      "bedrock-agentcore:CreateAgentRuntime",
      "bedrock-agentcore:CreateHarness",
      "bedrock-agentcore:CreateGateway"
    ],
    "Resource": "*",
    "Condition": {
      "Null": { "aws:PrincipalTag/tenant-id": "false", "aws:RequestTag/tenant-id": "false" },
      "StringNotEquals": { "aws:RequestTag/tenant-id": "${aws:PrincipalTag/tenant-id}" }
    }
  },
  {
    "Sid": "ATenantPrincipalNamesOnlyItsOwnTenant",
    "Effect": "Deny",
    "Action": ["iam:TagRole", "iam:TagUser", "sts:TagSession"],
    "Resource": "*",
    "Condition": {
      "Null": { "aws:PrincipalTag/tenant-id": "false", "aws:RequestTag/tenant-id": "false" },
      "StringNotEquals": { "aws:RequestTag/tenant-id": "${aws:PrincipalTag/tenant-id}" }
    }
  },
  {
    "Sid": "ATenantPrincipalDoesNotRemoveATenant",
    "Effect": "Deny",
    "Action": ["iam:UntagRole", "iam:UntagUser"],
    "Resource": "*",
    "Condition": {
      "ForAnyValue:StringEqualsIgnoreCase": { "aws:TagKeys": ["tenant-id"] },
      "Null": { "aws:PrincipalTag/tenant-id": "false" }
    }
  },
  {
    "Sid": "WhatATenantPrincipalCreatesIsItsTenants",
    "Effect": "Deny",
    "Action": ["iam:CreateRole", "iam:CreateUser"],
    "Resource": "*",
    "Condition": {
      "Null": { "aws:PrincipalTag/tenant-id": "false" },
      "StringNotEquals": { "aws:RequestTag/tenant-id": "${aws:PrincipalTag/tenant-id}" }
    }
  }
]
```

Three things in them need a word:

- The first and the third statement stand on every Runtime and Gateway, and each leaves out a tag request whose `tenant-id` is the one the resource carries: `"aws:RequestTag/tenant-id": "${aws:ResourceTag/tenant-id}"` under `StringNotEquals`. That is the tag request Amazon Bedrock AgentCore makes for the tags of a create, which carries the tag it asks for as the resource's own, and a request that sends again the value a resource already has. An untag request holds no request tag, so removing is still refused.
- The fifth statement refuses a tag that is set under another spelling at all. It lists one pattern for each letter of the key: the key up to that letter, the letter in upper case, `?` for every later letter. Every other spelling of `tenant-id` matches exactly one of them, and `tenant-id` matches none. It stands on every resource, so it also holds a Memory, a harness and the tag requests of a Runtime endpoint's create.
- The sixth statement names the removal beside the tag request: a tenant principal neither sets nor removes the tenant tag of a Runtime or Gateway on which authorization sees none. Where the resource carries no tenant tag there is nothing to remove, so the removal looks like one more request that does nothing. It is named for the minutes after a tenant is assigned: authorization can then still see no tag on the resource, and a removal that no statement named took the new tag away (measured: see "What the guard does not close" below).

What they let each kind of principal do to the `tenant-id` tag of a Runtime or Gateway:

| Request | A principal that carries `tenant-id` | A principal without it that the policy binds |
| --- | --- | --- |
| Create a Runtime, a harness or a Gateway with its own tenant | Allowed | Does not apply |
| Create one with another tenant | Refused | Allowed: it assigns tenants |
| Create one without the tag | Allowed | Allowed |
| Create a Runtime endpoint with the tag | Allowed with its own tenant, on a Runtime that names its tenant or none. Refused otherwise | Allowed with the tenant its Runtime names, and with any tenant on a Runtime that names none. Refused with another tenant than its Runtime names |
| Set its own tenant again on one that names it | Allowed | Does not apply |
| Hand one that names its tenant to another tenant | Refused | Does not apply |
| Change or remove the tag of one that names another tenant | Refused | Refused |
| Send again the value that one of another tenant already has | Refused | Allowed: nothing changes |
| Remove the tag of one that names its own tenant | Allowed | Does not apply |
| Give a tenant to one that names none | Refused, its own tenant included | Allowed: it assigns tenants |
| Remove the tag of one that names none | Refused | Allowed |
| Name the tag under another spelling, such as `Tenant-Id`, alone or beside `tenant-id`, in a tag request on any AgentCore resource or in the create of a Runtime, a harness or a Gateway | Refused | Refused |
| Remove the tag of a Runtime or Gateway under another spelling alone | Refused | Refused |
| Set or remove other tags | Allowed, but for a key that only looks like another spelling: see below | The same |

The table is what the statements answer for the tag as authorization sees it. After a change of the tag that can still be the tag as it was, for some minutes, and "names none" then includes a Runtime or Gateway that was just assigned a tenant: see "What the guard does not close" below.

A principal without the tag is an administrator, or a deployment pipeline that serves several tenants. It is how a tenant is assigned to a Runtime, as it is to a role, so keep such roles out of a tenant's reach. A CloudFormation execution role without a tenant tag that tenants deploy through is such a principal: through it a tenant's stack can create a Runtime for another tenant. Where that must not be possible, give each tenant a deployment role of its own, tagged with its tenant. In the guarded account:

- A role or user that a tenant principal creates must carry that tenant's `tenant-id`. The blueprint's stacks carry it as a stack tag.
- Every role that a stack with the `tenant-id` stack tag creates carries the tag, and is a principal of that tenant for the guard: the roles of a tenant's pipeline, the role of a custom resource, and the portal's own roles when the portal's stack carries the tag. The portal's functions send no request that the guard binds.
- A Runtime or Gateway that names no tenant belongs to no tenant for the portal (see above), and only a principal without a tenant tag can give it a tenant.
- A tenant principal removes no tenant tag where authorization sees none. A script that removes the tag without looking first is refused where there is none. For some minutes after a tenant was assigned to a Runtime or Gateway, its own tenant is refused as well when it sets its own value again or removes the tag.
- A principal without a tenant tag can no longer change or remove a `tenant-id` tag that is there, an administrator included. It can send again the value that is there, which changes nothing.
- The tenant tag is written as `tenant-id` and in no other spelling, by everybody, on every AgentCore resource of the account.
- Do not attach the guard to an account with one tenant: no principal there carries the tag, and nobody could change a tenant tag that is there.

What the guard does not close:

- It binds the requests of the account's own principals. A role that a tenant lets a principal outside the account assume (another account, or an OIDC or SAML provider) can be assumed with another tenant's `tenant-id` as a session tag, and that session passes the statements as that tenant: it can remove that tenant's tag from a Runtime, and create for that tenant. It cannot take a Runtime over, because no tenant principal gives a tenant to what names none. No service control policy can refuse the outside caller. Inside the service control policy of the attachment run it was so: a caller from an account that the policy does not bind, with a session tag, acted as the tenant the tag names. Watch for roles of a shared account that trust a principal outside it.
- A Runtime or Gateway that already carries the tag in two spellings (`tenant-id` and `Tenant-Id`) with two values when the guard is attached. No request that the guard binds makes that state, so it has to be there from before. When a resource carries both, IAM reads its tenant from the spelling that is not `tenant-id`. The tenant that the other spelling names then passes the first statement, and a principal without a tenant tag can set `tenant-id` to the value the other spelling holds, because for IAM that is the value that is there. This follows from the statements and from which spelling IAM was measured to read; it was not sent. Remove a second spelling from every Runtime and Gateway of an account before the guard is attached there. The portal takes a Runtime or Gateway whose tags hold the key in more than one spelling for one that names no tenant, whatever the values are. That rule is in the portal API from commit `bee271a`, one commit after the one that first holds the statements shown here. A portal built from commit `dc8da49` reads the key as it is spelled: it gives such a resource to the tenant under `tenant-id`, shows it to that tenant's readers and lets that tenant's responders contain it. The build of commit `a946825` holds the rule. What the portal answers for such a resource rests on unit tests (see "Not validated live").
- A key that only looks like another spelling. The fifth statement refuses a request that names the tenant tag when another of its keys matches one of the patterns without being the tag: a key of nine characters with the hyphen in the seventh place that reads like `tenant-id` up to a letter in upper case, such as `Target-Id`. Measured: `Target-Id` beside `tenant-id` is refused; `target-id` beside it passes, and `Target-Id` without the tenant tag passes. IAM has no operator that says "equal in any case and not equal as written" of one value, so the patterns are the closest form that fits: listing the 255 other spellings would take about 3,300 characters more than the policy has. Whoever needs such a key on a resource sends it in a request of its own.
- A principal without a tenant tag may send again the value a Runtime or Gateway already has, alone or among other tags. Nothing changes on the resource. Right after a tenant removed its tag, such a principal can therefore put the same value back at once, before the removal is seen.
- A change of the tag is seen late, and for longer than two minutes. After a `tenant-id` tag is set or removed, the authorization of a tag request can still answer for the tag as it was. In the fourth measurement the last answer that did not see a tag came 244.5 seconds after the tag had been assigned, and that is no bound: how long it can last at most, and what decides it, was not measured. It happened where the Runtime or Gateway had been asked about shortly before the change. Right after a create that carried the tag, the tag was seen at once. In the attachment run the last answer that did not see a tag came 292.6 seconds after an assignment. What follows from it:
  - After a tenant is assigned to a Runtime or Gateway that named none, a principal of another tenant can send an untag request while the new tag is not yet seen. The ten statements of the third measurement named no such request there, and it removed the tag: 13.5 seconds after the assignment on a Runtime and 51.0 seconds after it on a Gateway where one request of that tenant had gone before the assignment, and with its first request, 0.08 seconds after the assignment, where its requests had been running for a minute before. That is why the sixth statement names the removal. With it, the same six series of 81 requests each were refused, all 486, while authorization did not see the tag at up to 38 of the 81 moments of a series; and so were the 281 requests of a seventh series, which ran for 420 seconds. That tenant could not take the Runtime or Gateway over with either set: its own tag request is refused by the sixth statement while no tag is seen, and by the first once it is.
  - What naming the removal costs. A tenant principal can no longer remove a tenant tag where authorization sees none. Where the resource carries none, a request that did nothing is refused, and a removal of several keys of which `tenant-id` is one is refused as a whole. In the minutes after an assignment in which the tag is not yet seen, the resource's own tenant is refused as well: when it sets its own value again, which was measured at those moments in the fourth measurement, and by the same statement when it removes the tag, which was measured in the attachment run: of 202 untag requests by that tenant in two series, 83 were refused while the tag was not seen, and 119 passed once it was. Once the tag is seen, both pass.
  - A principal without a tenant tag is not bound by the sixth statement. Where no tag is seen it can remove one, as it can assign one.
  - After a removal, the tag as it was can still be seen. For that long the tenant that removed its tag can put it back, and a principal without a tenant tag is refused on that Runtime when it sets another value than the one that was removed.

  No way to take a Runtime over through it was found: while the earlier tag is seen, only that tenant can write, and only its own value; while none is seen, no tenant principal sets or removes the tag. After a change of the tag, do not read an answer as the guard's until the answers have agreed for a while. The measurements waited 120 seconds and then until 20 answers in a row showed the new state, and the second half is what holds: in the second and in the third measurement the first answer after each wait of 120 seconds showed the new tag (nine waits and seven), and in the fourth, after an assignment with requests before it, answers without the tag kept coming for more than four minutes. In the attachment run they kept coming for 292.6 seconds. So leave five minutes after a change of the tag, and then ask until the answers agree.
- A change of the policy is seen late as well. In the fourth measurement the statements on the probe roles were changed once. A session that was made four seconds after the change did not get twenty answers in a row for the new statements within five minutes. Sessions made three and a half and six minutes after the change were answered for the new statements from their first request. That was measured with identity policies. With the guard attached and detached as a service control policy, a session that was already in use kept its earlier answer from Amazon Bedrock AgentCore for 300 seconds from its first request, and a new session, and AWS IAM, had the new answer within seconds. It matters when the guard is attached, detached or changed: a check that passes for one session does not show that the policy binds another. Check with the sessions that matter, or with sessions that are made five minutes after the change.
- A tenant tag with an empty value. For IAM such a tag is there: a principal without a tenant tag was refused when it assigned a tenant over it, and a tenant principal when it removed it. By the statements neither kind of principal can change or remove such a tag, so its repair is for a principal the policy does not bind. No principal that the guard binds was sent to set one. By the statements a principal without a tenant tag can, in a create or on a Runtime or Gateway that names none.
- The tag of a harness that exists, and of a Memory. The guard holds the spelling there and nothing else, so a principal of another tenant can set its own tenant on a harness. The portal reads no tenant from a harness, and the Runtime that the harness manages keeps the tenant it was created with: after another tenant had set its own tenant on a harness, an update of the harness by that tenant and one by the harness's own tenant each left the tenant tag of the harness's Runtime as it was. Each update changed one environment variable.
- A Runtime's own tenant can remove its tag. The Runtime then names no tenant, and once that is seen the tenant cannot put the tag back.
- The room that is left in the policy. It is 3,773 of the 5,120 characters a service control policy holds. The largest statement is 484 characters, so two more statements of that size fit and a third does not. That is the room an organization has for statements of its own in the same policy. Without the three statements about a principal's own tag the policy is 2,951 characters.
- The longest tag key. The `management` stage renders the guard for `tenant-id`, the key the portal reads, and for no other. The module that renders the policy takes another key, and then the patterns of the fifth statement grow with it: one for each letter, each as long as the key. A key of nothing but letters fits up to 27 characters, and the module refuses a longer one. A key without a letter has no other spelling, and the fifth statement is left out for it. Only `tenant-id` was measured.

What was measured, and what was not. The statements were measured four times on 2026-11-30, on live Runtimes, Gateways and roles, from the third time on Runtime endpoints and harnesses as well, and on a Memory in the third, each time as the identity policy of probe roles in a shared account. The first two were to end with an attachment and stopped before it, as their gate required, because of what the measurement had found. The third was made to find a set of statements that answers every request as intended, before the repository held that set. The fourth was made to measure what the third had left open, and found that the set of the third was not final. A fifth run, on 2026-12-01, attached the statements shown here as a service control policy: what it showed stands above, before the statements.

The first measurement was of the statements of commit `4b082b8`: nine statements, of which the first and the third named `runtime/*` and `gateway/*`.

- Amazon Bedrock AgentCore authorizes the create of a Runtime or a Gateway against the family taken literally (`arn:aws:bedrock-agentcore:<REGION>:<ACCOUNT>:runtime/*`, or `gateway/*`), not against every resource and not against the new resource's own ARN. It authorizes the tags of the create as `bedrock-agentcore:TagResource` on the same string, and that request carries the tag the create asks for as the resource's own. On `runtime/*` the first and the third statement therefore refused every tagged create by a principal without a tenant tag. That was the defect of the first measurement. Commit `1781bd7` corrected it by naming only an id of two characters or more in those two statements (`runtime/??*`), which every Runtime and Gateway has and that string does not.
- A tag request on a Runtime or Gateway that exists is authorized against that resource's own ARN.
- Sent, each refusal beside a request that passes: the tag requests of the table on a Runtime and on a Gateway; creates of a Runtime and of a Gateway by a tenant principal (with its own tenant, with another tenant, and a Runtime under another spelling) and by a principal without a tenant tag (with a tenant, and a Gateway without the tag and under another spelling); and the requests of the three statements about a principal's own tag.
- Before that, an earlier form of the first two statements was checked on a live Runtime in a session policy: a principal of another tenant could neither set the tag to its own tenant nor remove it, a principal of the Runtime's tenant could not give the Runtime to another tenant and could set its own tenant again, and other tag keys were not affected.

The second measurement was of the statements of commit `dc8da49`: the same nine, with the first and the third on `runtime/??*` and `gateway/??*`.

- A principal without a tenant tag creates a Runtime and a Gateway for a tenant, which the first measurement had seen refused. A tenant principal creates both for its own tenant and is refused both for another tenant.
- Through AWS CloudFormation, under an execution role without a tenant tag, a stack with the `tenant-id` stack tag created a Runtime and a Gateway. An update that added one more stack tag completed as well: the handlers of the two resources sent a tag request with the new key only, and did not send the tenant tag again.
- The ten requests that only the first or the third statement refuses were refused, each with the resource's own ARN in the answer.
- Of the 91 requests of the run's matrix, 81 of which are cases of the conformance suite's cases file, 90 were answered as expected. The one that was not is the request with two spellings on a Gateway.
- A session that a principal outside the account tags with a tenant passed as that tenant, as "What the guard does not close" says.
- The first defect that stopped the run: a request that holds the tag in two spellings. When a request holds both, IAM read the request's tenant from the spelling that is not `tenant-id`, and the tenant of a resource that carries both in the same way. So a tenant principal that sent its own tenant under `Tenant-Id` and another tenant under `tenant-id` passed every statement: in a tag request on its own Runtime, which then carried the other tenant under `tenant-id`, in a tag request on its own Gateway, and in the create of a Gateway. Another tenant that sent the same two tags was refused.
- The second defect: a Runtime endpoint that is created on its own with the tenant tag was refused to a principal without a tenant tag. One of the tag requests of that create names the endpoints of the Runtime (`runtime/<RUNTIME_ID>/runtime-endpoint/*`), which `runtime/??*` covers. It was a refused deployment and not a breach: the blueprint's `runtime-router` stage (`docs/RUNTIME_CANARY.md`) creates a Runtime endpoint.
- A correction to the first two runs, found in the third. A Gateway makes a workload identity for itself with its creator's permissions after its create is answered, and the probe roles of those runs did not hold that permission. Every Gateway a probe role created directly in them was therefore answered and then failed. What those runs say of a Gateway's create is that the create and the tag request of its tags were let through, which is what the guard decides. The third measurement sent the Gateway requests again, on Gateways that became ready, with the same answers.

The third measurement was of ten statements that differ from the ones shown here in one action: the sixth statement named `bedrock-agentcore:TagResource` alone. It was made from a file, and no commit of the repository holds that set: the statements shown here followed it.

- What IAM does with `${aws:ResourceTag/<key>}` in a condition value was measured first, with a tag key of its own: it puts the value of the resource's tag in its place. A request that sends the value the resource carries is let through under `StringNotEquals` and refused under `StringEquals`, and its twin the other way round. Where the resource carries no such tag, `StringNotEquals` holds.
- The create of a Runtime endpoint with tags is authorized as two tag requests, both with the request's tags. One is on the Runtime's own ARN: as the resource's tenant it carries the tag the Runtime carries and, where the Runtime carries none, the tag the request asks for. The other is on the endpoints of that Runtime taken literally (`runtime/<RUNTIME_ID>/runtime-endpoint/*`) and carries the tag the request asks for as the resource's own. The create is refused when either is. The second measurement had seen one of the two.
- A harness: a refusal of its create names `harness/*`. Once the create is answered, the service creates the harness's Runtime, that Runtime's workload identity and by default a Memory with the caller's permissions, and the Runtime carries the tags of the create.
- The matrix: 160 steps, of which 104 are cases of the conformance suite's cases file as it stood. By the last answer of each step, 80 were refused, 76 allowed and 4 not taken by the service, because a role and a session do not take one tag key in two spellings. None differs from what the statements say. Every refusal of an AgentCore or IAM request was an explicit deny in an identity-based policy, and an AgentCore refusal named the resource it should name; AWS STS refuses a session tag without saying why. In the last two passes of the matrix every Runtime, Gateway and Runtime endpoint that an allowed create made was watched until it was ready, and so were the three harnesses.
- What a deployment depends on passed: a principal without a tenant tag created a Runtime, a Gateway, a Runtime endpoint and a harness for a tenant, and a tenant principal did so for its own tenant.
- Through AWS CloudFormation, under an execution role without a tenant tag that held the ten statements, stacks with the `tenant-id` stack tag created a Runtime, a Gateway and, in a stack of its own, a Runtime endpoint; took one more stack tag; took a change of a property; and were deleted. Every stack operation completed, and no request of that role was refused. On a new stack tag the handlers send a tag request with the new key alone, and on a change of a property no tag request at all.
- Two spellings were refused in every placement that was found: on a Runtime, on a Gateway, and in the create of a Gateway, of a Runtime, of a Runtime endpoint and of a harness; with either tenant under either spelling; sent by the resource's own tenant, by another tenant and by a principal without a tenant tag. Each stands beside the same principal's request in the one spelling, which passed. All 255 other spellings of `tenant-id` were sent, each beside the key itself, and all 255 were refused.
- A principal without a tenant tag and a tag that is there: changing it and removing it were refused; sending the same value again, alone or among other tags, was allowed.
- What the guard does not hold stayed free: another tenant tagged a Memory and a harness in the one spelling, updated the Gateway and the Runtime, and invoked the Runtime.
- A session that a principal outside the account tags with a tenant passed as that tenant again.
- The policy validator of IAM Access Analyzer has no finding on the document as a service control policy. That is the grammar of the document, not its attachment.

The fourth measurement was of those ten statements first, and then of the statements shown here, which are the ones the repository holds now. It was made before the repository held them: the statements shown here were put on the probe roles from a file, and the module, the exported statements file and this guide were then brought to that file byte for byte. The conformance suites hold them there by the SHA-256 of the policy and of the file.

- A series is one untag request by a principal of another tenant every 1.5 seconds for 120 seconds, counted from the answer to the request that set the tag: 81 requests. Six series were sent with the ten statements of the third measurement. Right after a create that carried the tag, on a Gateway and on a Runtime, all 81 were refused: the tag was seen at once. After a principal without a tenant tag had assigned the tenant to a Runtime and to a Gateway that named none, with one request of the other tenant before the assignment, 57 and 28 of the 81 were let through, and the tag was gone 13.5 and 51.0 seconds after the assignment. With the other tenant's request running for 60 seconds before the assignment, all 81 were let through on each, and the tag was gone with the first of them, 0.08 seconds after the assignment. What decided was whether the resource had been asked about shortly before the change. Why was not measured.
- The same six series with the statements shown here: 486 requests, 486 refused, each with an explicit deny that names the resource's own ARN, and the tag was never removed. Beside each request the resource's own tenant set its own value again, which passes only where authorization sees the tag. It did not see the tag at 0, 0, 2, 4, 38 and 31 of the 81 moments of the six series. A seventh series, of 420 seconds after an assignment with requests before it: 281 of 281 refused, no tag seen at 56 moments, the last 244.5 seconds after the assignment.
- The twins of those series passed: the same principal removed another tag key from the same resource, and the tenant the tag names removed the tag once 20 answers in a row had shown it. The same untag request on a Runtime and on a Gateway that names none, before each assignment and right after a create without the tag, passed with the ten statements of the third measurement and is refused by the statements shown here. That is the one answer of the conformance suite's cases file that changed.
- 49 steps of the third measurement's matrix were sent again with the statements shown here, among them every step that is an untag request or that the sixth statement takes part in: 22 refused, 27 allowed, none differs from what the statements say.
- A harness: after another tenant had set its own tenant on a harness that exists, which the guard lets through, an update of the harness by that tenant and one by the harness's own tenant each left the tenant tag of the harness's Runtime as it was. Each update changed one environment variable and sent one `UpdateAgentRuntime` without tags, no tag request and no create. This was measured with the ten statements of the third measurement: the sixth statement, which is all that differs, takes no part in a request on a harness.
- A Runtime endpoint that exists: for a request on its own ARN IAM reads the endpoint's own tags as the resource's, not its Runtime's. Another tenant's tag request and untag request on an endpoint that names a tenant were refused, and the endpoint's own tenant set its own tenant again. An endpoint without the tenant tag is held like a Runtime that names none: the tenant its Runtime names was refused when it gave the endpoint that tenant, and another tenant when it set the tag or removed it. The attachment run added one thing to this: such a tag request is authorized on the endpoint's ARN and also on its Runtime's ARN.
- The tag in three spellings in one request, and in two neither of which is `tenant-id`, was refused, with one value under every spelling and with two. Which value IAM reads there is still not known: the two spelling statements refuse such a request on its keys alone.
- A tenant tag with an empty value is there for IAM: a principal without a tenant tag was refused when it assigned a tenant over it, and a tenant principal when it removed it.
- The statements on the probe roles were changed once during the run. A session made four seconds after the change did not get twenty answers in a row for the new statements within five minutes; sessions made three and a half and six minutes after it were answered for them from their first request. No result of this measurement rests on a session that was not first checked against the statements it was to measure.
- Read back from IAM, the statements on the probe roles were those of the file, in its order, for both sets. The policy validator of IAM Access Analyzer has no finding on the document shown here as a service control policy.
- No request was answered otherwise than the statements say, with either set.

Not measured in any of the four runs:

- What the attachment has to show, which is listed at the beginning of this section.
- A tag key other than `tenant-id`.
- How long at most a change of the tag can go unseen, and what decides it.
- The removal by a Runtime's or Gateway's own tenant at a moment in which its tag is not yet seen (what was sent at those moments is its own value, which was refused; its removal was sent once the tag was seen), a removal of several keys at once where no tenant tag is seen, and a removal by a principal without a tenant tag where none is seen. Each was read from the statements.
- The create of a Runtime endpoint by another tenant while a tag that was just assigned to its Runtime is not yet seen. By the statements it passes where no tag is seen on the Runtime, and changes no tag of the Runtime.
- A resource that already carries the tag in two spellings, and the request that sets a tenant tag with an empty value, sent by a principal the guard binds.
- A Runtime in another account or Region, a create with no tag at all, the create of a harness endpoint, and an update of a harness that changes something else than an environment variable.
- AWS CloudFormation under an execution role that carries a tenant tag, and AWS CloudFormation creating a role with stack tags under the statements about a principal's own tag. The same requests were sent directly by a tenant principal.
- An IAM user as the principal, and a session that an OIDC or SAML provider tags. The session of the measurements was tagged by an IAM user of another account.

The run of 2026-12-01, with the guard attached, measured the first of these. Of the fourth it sent two: the removal by a resource's own tenant at a moment in which its tag is not yet seen (202 requests in two series, of which 83 were refused while authorization did not see the tag and 119 passed once it did), and the removal by a principal without a tenant tag on a Runtime that names none, which passed. What that run leaves open is listed with it, before the statements.

The requests of the conformance suite's case table can also be put to the IAM policy simulator (`tests/bootstrap`, with `AGENTICAI_SIMULATE_IAM=1`). The simulator says how IAM reads a statement, not what a service puts into a request, and not what authorization sees of a tag that was just changed. Asked on 2026-12-01 about the statements shown here, it agreed with 162 of the 170 cases that hold no tag key in more than one spelling, among them the cases that rest on the variable, on the patterns, on the removal that the sixth statement names and on a tag with an empty value. The other eight are a create action on a family taken literally, which the simulator answers with an implicit deny whatever the policy says: the check expects that answer there, and asks about the same create on every resource as well, where all eight were answered as the cases say. A case that holds a tag key in more than one spelling is not taken by the simulator at all: for those 35 requests the live measurement is the only evidence. Before a guard is attached to an account, check there that each role that deploys still creates a Runtime and a Gateway with the tag and, where a stage creates one, a Runtime endpoint.

The portal reports, on the fleet page and on the Containment tab of an agent in such an account, whether the guard was found on a shared account:

| State | Meaning |
| --- | --- |
| Verified | Every statement of the guard was found in a service control policy attached to the account or to one of its parents, in the form that binds the account. The statements may be spread over several policies |
| Not found | The policies were read, and a statement is missing or differs; the portal says which. Also an account that no service control policy binds, which is the management account of an organization, and statements attached in a form that names no resource of the account's partition |
| Not checked | The policies could not be read; the portal says why |

- Verified says that the statements are attached where they bind the account, and no more. It does not say that no tenant can act as another: see "What the guard does not close" above. The portal looks for the statements of its own build. A portal built from commit `dc8da49`, the build on which the final gate ran, looks for the nine statements of that commit: it reports an account that carries the ten statements shown above as not found, and it would report as verified a guard of those nine, which has the two defects that the second measurement found. A portal built from commit `a946825` looks for the ten statements shown above, and reported the account that carried them as verified. Build and deploy the portal API from commit `a946825` or a later one before a guard is attached (see "Upgrading"): it looks for the statements shown above and holds the rule for a tag in two spellings.
- For an account that it reports as not found, the fleet page says what the state means: without the guard, whoever may tag a Runtime or a Tool Gateway in the account decides its tenant. It adds that the guard is an opt-in which the organization's administrators attach from the blueprint's `management` stage, and that this section says when and how. It tells nobody to attach the guard. A portal built from commit `dc8da49` shows another sentence there, which tells the reader to attach the blueprint's tenant-tag guard to the account from the management account of the organization. That sentence was written before the statements were measured: read it with the beginning of this section.
- The portal reads the service control policies of the account and of its parents through AWS Organizations, with the read function's own role. AWS Organizations serves those reads to the management account and to a delegated administrator of an AWS service, and to no other account. A portal whose account is neither reports every shared account as not checked.
- The state is a report. It changes nothing about who may contain, release or read, and no action function reads it. A caller who holds one tenant of a shared account is not told that the account is shared.
- The portal looks for the statements of its own build. `build.sh` packages them, and synthesis of the portal stage stops on a bundle without them when the cells name a shared account. After a change of the guard, build and deploy the portal API again (see "Upgrading").
- The portal adds its own guard on top: if the tenant that decides is not the one an agent was contained under, only the `platform` role can release it. Without the statements the portal cannot tell a tag set by the wrong party from a right one.

Where the `management` stage runs through its scoped execution role, a guard is attached by rendering that role's document with one `--scp-account-id` for each account named in `agenticai/tenantTagGuardAccountIds`, before deploying. `agenticai/tenantTagGuardProtectPrincipalTag=false` leaves out the three statements about a principal's own tenant tag; the portal then reports the guard as not found.

The portal's report was validated live for a shared account without the guard, which it reported as not found, on the builds of commits `4b082b8` and `dc8da49`. On the builds of commits `a946825` and `b54004e` the module that holds that check ran again among the five feature modules, which passed 22 checks with 3 skipped on each. On the build of commit `a946825` the report was also validated with the guard attached: verified at the portal's read 14 minutes 14 seconds after the attachment, not found again at its read 30 seconds after the detachment, and the module passed 4 of 4 with each expectation (the beginning of this section, and "Support envelope"). The guard was not attached again for the build of commit `b54004e`: between the two commits nothing changed in the statements of the guard and in the portal's reader of it.

### Security posture reads (opt-in, per cell)

The portal can show what the security services of a cell's account hold about each agent: Amazon GuardDuty, AWS Security Hub CSPM, Amazon Inspector, IAM Access Analyzer and AWS Config. It reads what is on. It enables no service and archives, suppresses or changes no finding: whether a service is on is a decision for the owner of the account.

```bash
# Cell account, with that account's credentials: the fleet reader stage of step 2, with
  --context agenticai/portalPostureReads=true

# Then the portal stage, with "posture": true on the cells of that account in agenticai/portalCells.
```

The grant is one more managed policy on the reader role (`PostureReadOnly`, twelve read actions), and the stack output `PortalFleetReaderPostureReads` says that it is on. The reader role is shared by the cells of one account and Region, so one of them saying so says it for that account and Region. A grant the portal is not told of is not used. A flag without the grant shows every source as not readable, with the error code. Deploy the cell's reader first and the portal with the flag second; the other order only yields "not readable", never a wrong value.

What the grant exposes. IAM cannot limit any of the five services to what it holds about one resource, so the reader role can read more than the portal asks for. A cell owner decides on the opt-in with this in view:

- Amazon GuardDuty: every finding of the detector in the cell's Region, and those of member accounts when the cell account is a GuardDuty administrator account.
- AWS Security Hub CSPM: every finding the hub holds, of every integrated product; also those of member accounts when the cell account is the administrator account, and of linked Regions in the aggregation Region.
- Amazon Inspector: the coverage and the findings of every resource of the account, and of member accounts when the cell account is the delegated administrator.
- IAM Access Analyzer: the findings of every analyzer of the account in the Region, of every type. An analyzer whose zone of trust is the organization reports on every account of it.
- AWS Config: the rule results of any resource the account records.

The portal asks only for what names a Runtime's role, ARN, id or image in the cell account, and returns of a finding its id, type, title, severity, status and time. The portal API role is the only principal that can assume the reader, unless the cell deployed its reader with `agenticai/portalProposalChecks=true`: the roles of the portal's two proposal functions can then assume it as well and use every read it holds, this grant included. Each of those roles is a protected authority of the Platform account. What the views show is under "Security posture and data access".

### Data-access reads (opt-in, per cell)

The data-access view compares what an agent's registration declares about data with what the role its Runtime runs as is allowed to reach.

```bash
# Cell account: the fleet reader stage of step 2, with
  --context agenticai/portalDataAccessReads=true \
  [--context 'agenticai/portalRuntimeRoleNamePatterns=<pattern>,<pattern>']

# Then the portal stage, with "dataAccess": true on the cells of that account,
# and optionally --context agenticai/portalDataClassificationTag=<tag key>.
```

The grant (`DataAccessReadOnly`, ten read actions, none of them on `*`) lets the reader read the identity policies of roles, the settings and tags of AgentCore Memory resources, the sensitive-information policy of the cell's guardrails, and the tags of the buckets and knowledge bases those policies name. Nothing inside a store is read: no object, document, memory event or secret. The stack output `PortalFleetReaderDataAccessReads` says that the grant is on.

What the grant exposes. IAM has no condition that limits a read to the roles AgentCore may assume, so without a pattern the reader can read the identity policies of every role of the account. `agenticai/portalRuntimeRoleNamePatterns` narrows that to roles whose name matches a pattern, with `*` and `?` as wildcards, for example `agenticai-*-runtime-*`. The reader can also read the settings and tags of every Memory of the account and Region, whichever tenant's. The portal reads only the role a Runtime names, and of the Memory resources only those that role's policies name.

`agenticai/portalDataClassificationTag` names the tag that carries a store's classification (default `data-classification`). Its value is compared, in any case, with the four classifications of the registration schema: `public`, `internal`, `confidential`, `restricted`.

### Billed cost (opt-in)

Billed cost is what AWS bills an account, as AWS Cost Explorer reports it, grouped by the cost allocation tags the blueprint puts on a cell's resources. It is off unless a deployment asks for it.

No request to the portal reaches AWS Cost Explorer. Every request to that API is billed, and each page of an answer counts as a request, so only a schedule causes one. A function of the portal, the cost collector, asks AWS Cost Explorer and AWS Budgets on a schedule and stores a snapshot, and the portal's pages read the snapshot. The read function holds no billing action and loads none of the collector's code.

```bash
# 1. Each account whose cost the portal may show, with that account's credentials
#    and the external id the account's cells carry:
npx cdk deploy --context stage=agent-factory-portal-cost-reader \
  --context agenticai/portalEnvironment=nonprod \
  --context agenticai/portalCellAccountId=<ACCOUNT> \
  --context agenticai/portalAccountId=<PLATFORM_ACCOUNT> \
  --context agenticai/portalExternalId=<EXTERNAL_ID>

# 2. Optional, in the management (payer) account, with an external id of its own:
npx cdk deploy --context stage=agent-factory-portal-billing-reader \
  --context agenticai/portalEnvironment=nonprod \
  --context agenticai/portalBillingAccountId=<MANAGEMENT_ACCOUNT> \
  --context agenticai/portalAccountId=<PLATFORM_ACCOUNT> \
  --context agenticai/portalBillingExternalId=<BILLING_EXTERNAL_ID>

# 3. The portal stage, with "cost": true on a cell of each account of step 1, and:
  --context agenticai/portalCost=true \
  [--context agenticai/portalCostRefreshHours=<6 to 24>] \
  [--context agenticai/portalBillingAccountId=<MANAGEMENT_ACCOUNT> \
   --context agenticai/portalBillingExternalId=<BILLING_EXTERNAL_ID>]
```

Before step 1, render `portal-cell` again for each such account and `portal-extension` again for the Platform account, and render `portal-billing` for the management account before step 2 (see "Deploying through a scoped CloudFormation execution role"). The portal stage refuses a cell that says `cost` while `agenticai/portalCost` is off, the three other cost values without `agenticai/portalCost=true`, and an API package without the collector's entry point.

What each stage deploys:

| Stage | What it deploys | What that can read | Whom it trusts |
| --- | --- | --- | --- |
| `agent-factory-portal-cost-reader` | Role `AgenticAI-PortalCostReader-<env>` (output `PortalCostReaderRoleArn`) | `ce:GetCostAndUsage` and `budgets:ViewBudget` on the budgets of the account named `agenticai-*`. No write: it cannot create or change a budget or a cost allocation tag | Only the collector's role of the Platform account, with the external id of the account's cells |
| `agent-factory-portal-billing-reader` | Role `AgenticAI-PortalBillingTagReader-<env>` (output `PortalBillingTagReaderRoleArn`) | `ce:ListCostAllocationTags`: the keys of the cost allocation tags, with the status of each. No amount, and no write: it cannot activate a tag | Only the collector's role, with an external id of its own |
| `agent-factory-portal`, with `agenticai/portalCost=true` | The collector function with role `AgenticAI-AgentFactoryPortalCost-<env>`, an Amazon EventBridge rule of the same name, the snapshot table, and one alarm | The collector assumes the two readers by exact ARN and writes the snapshot. It holds no billing action of its own and cannot read the snapshot back. The read function reads the snapshot and nothing else of billing | |

What an account grants with the cost reader. IAM cannot hold `ce:GetCostAndUsage` to a tag, a service or a period, so the role can read every cost and usage figure AWS Cost Explorer has for the account. In a management (payer) account that is the cost of every account of the organization. The collector asks for the account's own cost only: every request filters on the linked account. `budgets:ViewBudget` also reads the history of such a budget and its notifications with their subscribers, which can be email addresses. The billing tag reader lists the keys of every cost allocation tag the organization's billing has seen, the keys of other teams included.

**The collector.**

- It runs every 12 hours (`agenticai/portalCostRefreshHours`, 6 to 24), one run at a time. AWS Cost Explorer refreshes its data a few times a day at most, so a shorter interval reads the same figures again.
- To store a first snapshot without waiting for the schedule, invoke the function the output `PortalCostCollectorFunctionName` names: `aws lambda invoke --function-name <PortalCostCollectorFunctionName> --payload '{}' /dev/stdout`. Until a run is stored the portal says that nothing was collected yet.
- **What a run is billed.** A run sends AWS Cost Explorer three requests for each account with a cost reader when every answer fits in one page: cost by agent and by application for the previous month and the month to date, and daily cost by agent for the last 30 days. A reading follows at most 5 pages, and a reading by agent that was cut costs one more request, so a run sends at most 16 for an account. With the billing tag reader it sends one more, to the payer account, for the status of the tags. Each request is sent once, with no retry by the SDK, and the run stores how many it sent. The public price list names 0.01 USD for a request (read on 2026-11-30). At the default interval that is two runs a day.
- **Whoever may invoke the collector starts a billed run.** The function takes nothing from the event that invokes it, so a run by hand is the run the schedule starts, and is billed like it. Treat `lambda:InvokeFunction` on the collector as an authority that spends money.
- For each cell of an account it asks AWS Budgets for one budget by its exact name, `agenticai-<environment>-<tenant id>`: the budget the Workload stack creates when it is given a notification address. The portal creates and changes no budget.
- Every amount is unblended cost in US dollars, without credits, refunds and tax.
- Each account is stored as soon as it was read, so a slow account does not hold back the others. The function has 120 seconds. An account its time runs out on is shown as not reached, and the next run begins with it.
- A run that fails is not tried again at once: a retry would ask the same billed questions again. The next scheduled run is the retry, the alarm reports the failed run to `agenticai/portalAlarmTopicArn` when one is given, and the portal says how old its snapshot is.

**Cost allocation tags.** Cost is grouped by `agent-id`, `tenant-id`, `application-id` and `cost-centre`; the status of `environment` is reported as well. AWS Cost Explorer attributes cost by a tag only once the payer account has activated the tag's key as a cost allocation tag. The service documentation gives up to 24 hours for a key to appear for activation and up to 24 hours more for it to become active, and an activation is not retroactive unless a backfill is requested in the payer account. The portal activates no tag. Until a tag is active the portal shows no figure by it, and says so. Only the payer account can say whether a tag is active: without the billing tag reader the status is unknown until tagged cost comes back, and is never shown as inactive.

To switch billed cost off, take `"cost": true` off the cells and `agenticai/portalCost` off the portal stage in one deployment (synthesis refuses a cell that still says `cost` once the feature is off), then delete the reader stacks. The snapshot table goes with the feature in every environment: nothing in it cannot be collected again.

What the views show, and what they say when a figure is not known, is under "Billed cost".

### Release approval (opt-in)

A Workload pipeline stops before production at a manual approval. With release approval switched on, the portal shows that approval on the agent's release evidence, and a person who may decide it approves or rejects it there with a reason. A function with a role of its own, the release approver, hands the pipeline the answer and records the decision. The pipeline deploys. The portal changes nothing in a cell, and an approval lets a release the pipeline already built go on.

```bash
# The portal stage, with governed actions on and "pipelineName" on at least one cell, and:
  --context agenticai/portalReleaseApproval=true
```

Render and attach `portal-extension` again first: it names the function's role. Synthesis stops without governed actions, without a cell that names a pipeline, and on an API package without the function's entry point.

- **The configuration names what is decided, never the caller.** The pipeline is the one the agent's cell names: `pipelineName` in `agenticai/portalCells`. It is a pipeline of the Platform account in the portal's Region, and its name is 1 to 100 letters, digits and `. @ _ -`, with no wildcard: synthesis checks it for every cell, because the name is written into the ARN of a statement.
- **The two approval actions.** The stage is `Prod`, and the action is `ProdGatewayApproval` (a Workstream with a Tool Gateway) or `ProdApproval` (a Workstream without one). Those are the names the blueprint's Workload pipeline gives its production approval, and a pipeline has one of the two. A request names a cell and the execution that was reviewed, and nothing else: no pipeline, no stage, no action.
- **The role.** `AgenticAI-PortalReleaseApprover-<env>` (output `PortalReleaseApproverRoleArn`) can read the state, the action executions and the declaration of the pipelines the cells name, and can answer those two approval actions of each, by exact ARN. It reads the declaration (`codepipeline:GetPipeline`) before an approval, for one thing: whether the pipeline takes its production approval only with a release receipt ("Release approval", below). It takes that answer only from a declaration of the version of the pipeline whose state it read: when the two versions are not the same it takes no approval and writes both numbers to its log. It cannot answer any other manual approval of the same pipeline (`GatewayPermissionReady`, and in the pipeline of a generated agent the hold `AssetsQualifiedBeforeRegistryRoles` and the three reviews of a production change set), the `SecurityReview` of the Platform pipeline, or an approval of a pipeline that no cell names. It cannot start, stop, retry or change a pipeline, holds no Registry action and assumes no role in a cell. Treat it as a protected authority, and list it and its function in the protected authority manifest where one is used.
- **The read function** gains `codepipeline:GetPipelineState` and `codepipeline:GetPipeline` on the same pipelines, and only with the opt-in. Without it the read function reads nothing of a pipeline's state or of its declaration. From the read of the state the release evidence also says when the pipeline is paused at a manual approval the portal does not decide: no action and no resource was added for that. The declaration is read only while a production approval waits, to say beforehand whether an approval can be taken. A declaration also holds the pipeline's service role, where its files lie and every setting of every action: the portal keeps one answer of it, whether the pipeline takes its approval only with a release receipt, and nothing else.
- **A pipeline whose executions run in parallel** gives no token for its approval in its state (AWS CodePipeline API reference). The portal shows such an approval as one that cannot be decided here, and so it does when more than one production approval waits. Decide those in the AWS CodePipeline console. For the same reason the portal sees no pause of such a pipeline at another manual approval.
- **The console still works.** Whoever may answer the approval in the AWS CodePipeline console still can. An answer given there is not in the portal's audit trail. In a pipeline with the managed runtime canary an approval counts only when the approver the pipeline names gives it, with the release receipt as its summary. The portal takes no approval of such a pipeline, and the console is no way around that for anybody else.

To switch it off, take the context value away. The function, its role and its two routes go, the release evidence says that release approval is not active, and the decisions that were recorded stay in the audit trail. `portal-extension` must still be attached when the role is deleted.

The rules, what a person is shown and what the pipeline records are under "Release approval".

### Change proposals (opt-in)

With change proposals switched on, one person proposes a change to what a Workstream's pipeline deploys, and a second person approves or rejects it. Two things can be proposed: the mode of the policy engine of the Workstream's Tool Gateways, and the tools the Workstream subscribes to. An approval yields a change descriptor, a JSON document, and nothing else. The portal holds no repository credential, opens no pull request and changes nothing that is deployed.

```bash
# 1. In each cell account that lets the portal check a proposal against what the cell runs:
#    the fleet reader stage of step 2, with every context value it was deployed with, and
  --context agenticai/portalProposalChecks=true

# 2. Then the portal stage, with governed actions on,
#    "proposalChecks": true on the cells of those accounts, and:
  --context agenticai/portalChangeProposals=true
```

Render and attach `portal-extension` again first: it names the roles of the two functions. Synthesis stops without governed actions, for a cell that says `proposalChecks` while change proposals are off, and on an API package without the two entry points.

- **Two functions, two roles.** The proposer (`AgenticAI-PortalProposer-<env>`, output `PortalProposerRoleArn`) records a proposal and its withdrawal. The change approver (`AgenticAI-PortalChangeApprover-<env>`, output `PortalChangeApproverRoleArn`) records a decision. Each writes a partition of the audit trail that the other cannot write, so the function that records a proposal cannot record its approval. Neither holds a write in a cell, in a Registry or on a pipeline. Treat both as protected authorities, the proposer included: whoever can act as the proposer function can record a proposal in another person's name and then approve it as the second person.
- **The per-cell grant of the proposal checks.** A change of the policy mode, and the removal of a tool, are checked against what the Workstream's cells run: its Tool Gateways, their mode, the tools they serve and, for a promotion to `ENFORCE`, the promotion check. The two functions read that through the cell's fleet reader, and only where the cell's account lets them in. `agenticai/portalProposalChecks=true` on the fleet reader stage adds the proposer's role and the change approver's role to the reader's trust, with the same external id, and adds no read (output `PortalFleetReaderProposalChecks`). `"proposalChecks": true` on the cell tells the portal of it.
- **What the grant exposes.** IAM cannot hold a trusted principal to a part of a role's policies. The two functions can therefore use every read the cell's reader holds, the posture and the data-access grants included where the cell granted them. They are read-only functions of the Platform account.
- **A cell that did not grant it is asked nothing.** A proposal that needs a read there is refused with a sentence that names the switch. A proposal that only adds tools needs the Platform Registry alone, which the functions read with their own roles: a tool can be added only when the Platform Registry holds an `APPROVED` record of it.
- **Repeat the cell's own opt-ins in step 1.** A context value that is left out of a deployment of the fleet reader stage is a grant that is taken away. A reader that was deployed with `agenticai/portalPostureReads=true` or `agenticai/portalDataAccessReads=true` is deployed with them again.
- **The order.** The cell's reader with the grant first, the portal second. The other way round the two functions are handed a reader that refuses them. To take the grant back: the portal first, then the reader.
- **The link to the repository host.** With `agenticai/portalOnboardingRepository` set, the page of an approved proposal also offers a link to the repository host's own new-file page with the path and the descriptor filled in, which a person opens signed in as themselves. Without it the page offers the download only.

To switch it off, take the context value and the cell flags away. The two functions, their roles and their four routes go, the reads answer that change proposals are not switched on, and what was recorded stays in the audit trail.

Who may propose and decide, the rules, the descriptor and where today's pipeline takes the value from are under "Change proposals".

### Onboarding repository link (optional)

The onboarding intake always offers its descriptor as a download. With a repository named, it also offers a link to the repository host's own new-file page, with the path and the descriptor filled in:

```bash
  --context 'agenticai/portalOnboardingRepository={"provider":"github","webUrl":"https://<host>/<owner>/<repository>"}'
```

`provider` is `github`, the one kind of host whose new-file page the web application can address. `branch` (default `main`) and `pathTemplate` (default `onboarding/{tenantId}/{agentId}.json`; it must contain `{agentId}`) are optional. `webUrl` must be exactly `https://<host>/<owner>/<repository>`; synthesis refuses anything else, and so does the web application. The values only build a link that a person opens signed in as themselves. A link longer than 6,000 characters is not offered, and the page then says to download the descriptor. The portal holds no credential for the repository and never calls it.

### Alarm topic (optional)

The portal stack creates up to three Amazon CloudWatch alarms. With containment enabled: one when a background sweep failed twice and was set aside in the dead-letter queue, and one when the oldest waiting sweep has waited for an hour or more. With billed cost: one when a run of the cost collector failed. The stack creates no Amazon SNS topic. An operator provides one and passes its ARN as `agenticai/portalAlarmTopicArn`; without it the alarms exist and record their state, and nobody is told.

`examples/agent-factory-portal-alarm-topic` is one way to provide the topic: a template with a topic that only the portal stack's alarms of the same account may publish to, and optionally a queue that a validation run reads the notifications from. An administrator of the Platform account deploys it, not the portal's scoped execution role. Its README says what it creates, how a customer managed key must be set up for it, and how to remove it. Add your own subscriptions for people.

The two sweep alarms were validated live against a topic deployed from that example: by a sweep that really failed twice and by sweeps that really waited an hour, on the build of commit `4b082b8`, and again by setting each alarm to ALARM by hand on the builds of commits `dc8da49`, `a946825` and `b54004e`. The figures are under "Incident containment". The cost collector's alarm reaching a topic, and a topic encrypted with a customer managed key, are not validated live.

### Hand-off to Amazon CloudWatch Omni (optional)

Add `"omniDomainUrl": "https://<domain id>.cloudwatch-omni.global.app.aws"` and `"omniRegion": "<REGION>"` to a cell in `agenticai/portalCells`, and `"accountAlias": "<name>"` to show a name instead of an account id. The domain URL is the `domainEndpointUrl` of the account's Omni domain (`aws cloudwatchomni get-domain`).

### External inventory reader (optional)

For a governance tool outside AWS that needs to read the agent inventory of an account, deploy a role it can assume instead of creating an access key:

```bash
npx cdk deploy --context stage=agent-factory-portal-external-reader \
  --context agenticai/portalEnvironment=nonprod \
  --context agenticai/portalCellAccountId=<ACCOUNT_TO_READ> \
  --context agenticai/externalReaderTrustedAccountId=<TOOL_ACCOUNT> \
  --context agenticai/externalReaderExternalId=<EXTERNAL_ID> \
  [--context agenticai/externalReaderTrustedPrincipalArn=<ROLE_ARN_IN_TOOL_ACCOUNT>] \
  [--context agenticai/externalReaderSourceCidrs=<CIDR>[,<CIDR>]]
```

The role `AgenticAI-ExternalInventoryReader-<env>` can list Runtimes with their versions and endpoints, list and describe Gateways, read tags and read CloudWatch metrics. It cannot read a Runtime's own configuration (which holds its environment variables), invoke an agent, read a policy, a log or any data, or change anything.

### Rotating the origin secret

Read the stack's `PortalOriginSecretGeneration` output and deploy the portal stage with `agenticai/portalOriginSecretGeneration` exactly one higher. Pass the output's value unchanged at every other deployment.

- The rotation is that one deployment. Whichever of the distribution and the authorizer function CloudFormation updates first, the header on its way is one the authorizer at work accepts: the authorizer before the rotation already accepts the next generation, and the one after it still accepts the previous. The same update creates one generation ahead and deletes the oldest.
- Caller keys are made with the generation after the one CloudFront sends. The authorizer at work when a rotation starts and the one the rotation deploys both hold that generation, so a person who opens the portal during a rotation is served, and a person who has the portal open keeps their key.
- A caller key stays valid through the two rotations after it was handed out. After the third, the web application reads the profile again and continues with the new key.
- Raise the generation by exactly one, never more. A larger step refuses API requests while the update runs, and synthesis cannot see the deployed generation to stop it.

A rotation from generation 1 to generation 2 was run on the deployed validation stack under a probe, on the build of commit `4b082b8`. The update went through the scoped execution role and completed in under three minutes. In 22 minutes of probing, a person who held a caller key from before the rotation was served 1,320 of 1,320 reads, the liveness route answered 1,320 of 1,320, and a second person who read the profile again every 15 seconds was served 88 of 88 profile reads and 88 of 88 reads with the key just handed out. That person's key changed once, 180 seconds into the probe, during the update. Of 1,408 rounds none went unserved. The run was not repeated on the builds of commits `dc8da49`, `a946825` and `b54004e`. The origin secret construct did not change from `4b082b8` to `b54004e`. The authorizer module did not change from `4b082b8` to `a946825`; from there to `b54004e` it changed in what its log lines call a generation of the origin secret that cannot be used, and in the names of two constants.

Not run: a second and a third rotation of the same stack, a step larger than one, and the two cases under "What can still be refused around a rotation". What a rotation leaves open is under "Known limits".

### Upgrading

#### To this release from an earlier portal

This release moves the API behind the distribution, gives the background sweeper a role of its own and scopes reads by tenant. It also brings three opt-ins that stay off until a deployment asks for them: billed cost, release approval and change proposals. The order matters:

1. Decide the read scope and complete the tenant map. After the upgrade a `developer`, `approver` or `readonly` group that `agenticai/portalGroupTenantMap` does not name reads nothing. Pass the map, or set `agenticai/portalReadScope=fleet`. A map that deployed before can now stop synthesis, because synthesis applies the rules the functions always applied when they started: a tenant id is lowercase letters, digits and hyphens, at most 63 characters, and `"*"` is accepted only for a group whose role is `platform` or `readonly`.
2. Build both bundles from one checkout of this release.
3. In every cell account, redeploy `agent-factory-portal-fleet-reader`, and `agent-factory-portal-containment` where it is deployed, each with the context it already uses. The first adds `cloudwatch:ListMetrics`, which the check before a policy engine is switched to enforcing needs. The second adds the sweeper's role in the cell and changes nothing for the running portal. Check it with `aws iam get-role --role-name AgenticAI-PortalContainmentTarget-Sweep-<env>`.
4. Deploy the edge stage. The web ACL is updated in place, and its API rules see no request until the portal stage is deployed. The other way round, API requests would be counted by the rule for the web application (1,000 in five minutes for an address) and the portal would be blocked.
5. Where the portal stage is deployed through a scoped execution role, render `portal-extension` and attach it to that role, beside `portal`.
6. Deploy the portal stage with `agenticai/portalOriginSecretGeneration=1` and the tenant map.
7. Switch on the opt-ins you want, each as its subsection under "Deploy" says: "Billed cost (opt-in)", "Release approval (opt-in)", "Change proposals (opt-in)". The upgrade needs none of them. In the validation the three were switched on together in a later update of the portal stage, on the build of commit `b4ae4c5`, after the cost reader, the billing tag reader and the fleet reader with the proposal checks had been deployed. The build of commit `dc8da49` was then deployed over it with the three still on, the build of commit `a946825` over that one, and on 2026-12-05 the builds of commits `061831e` and `b54004e`, one after the other.

What interrupts:

- The web application is unusable while the portal stack updates. By the order of the update, the API's CORS configuration is removed before the new web bundle and its `config.json` are published, and those are published only after the distribution has finished updating, which takes minutes. Plan a window. People with the portal open must reload it afterwards.
- A client that calls the API's own endpoint with a token stops working when the routes switch: that endpoint now answers 401 without the origin secret. Point every client at `PortalApiBaseUrl`.
- Turning SAML on or off replaces the app client and signs everyone out (see "Sign-in options"). An upgrade that stays in one sign-in mode keeps its app client.

Check afterwards:

- The sweeper's event source mapping is on. In this upgrade the sweeper function moves to its own role, and AWS Lambda switches a mapping off when its poll of the queue is refused; CloudFormation does not switch it back on. The update is ordered so that no step refuses the poller. The mapping was `Enabled` after the validated upgrade (the builds of commits `2dff939` and `4b082b8`) and after the update to the build of commit `dc8da49`. The deployment can still succeed with the mapping off, and then sweeps are scheduled and none runs:

  ```bash
  aws lambda list-event-source-mappings --function-name <sweeper function name> \
    --query 'EventSourceMappings[].[UUID,State,StateTransitionReason]'
  # Expect Enabled and USER_INITIATED. Otherwise:
  aws lambda update-event-source-mapping --uuid <UUID> --enabled
  ```

  The containment live module holds the same check, with five more read-only probes of the deployed roles, the queue policy and the audit partitions (`PORTAL_CONTAINMENT_ROLE_PROBE=1`).
- In the authorizer's log group, an execution environment that starts with no warning line has read every generation of the origin secret and the issuer's signing keys.

A cell that was skipped in step 3 is not broken. Without its containment stage redeployed, it can still be contained and released, and its background sweeps fail on record: each leaves one failed entry in the agent's history that says to redeploy the containment stage in the cell account, and the containment view says that the latest sweep did not complete. Until the cell is redeployed, containing again does its work one minute after the last contain, and is the way to stop sessions there. This case rests on unit tests and was not run live. Without its fleet reader redeployed, the check before a policy engine is switched to enforcing says that the decisions could not be read. Nothing else is affected.

To go back, deploy the portal stage of the earlier release: the origin secrets are deleted, and the JWT authorizer of API Gateway and the API's CORS configuration return. The edge stage and the cell stages can stay as they are. A rollback has not been run live.

#### Every later release

- A portal release can add a read to a cell's roles. Redeploy the `agent-factory-portal-fleet-reader` stage in every cell account when you upgrade the portal stage, and the `agent-factory-portal-containment` stage in every cell that deployed it. Until a cell's reader is current, what the new read feeds is shown as unknown or not readable for that cell, never as a wrong value; until its containment role can read a Runtime's tags, a Runtime in an account shared by several tenants can be contained by the `platform` role only.
- When you redeploy a cell's fleet reader, repeat every opt-in that cell decided on: `agenticai/portalPostureReads`, `agenticai/portalDataAccessReads` with its role-name patterns, `agenticai/portalProposalChecks`. A value that is left out is a grant that is taken away.
- A release can add a statement to an execution document. Render the four documents from the release you deploy and attach those that differ, before the stages (see "Deploying through a scoped CloudFormation execution role").
- Deploy the portal stage with the value of its `PortalOriginSecretGeneration` output, unless the deployment is a rotation.
- After upgrading the portal stage, people with the portal open must reload it. A tab that was open before the upgrade asks for page files the upgrade removed. When such a tab opens a page it had not opened yet, the page area says "This page could not be loaded" and offers "Reload the portal"; the menu stays, and another page opens without a reload.
- A web application of this release against an API of an earlier one says "not available here" on the views that API does not serve, and offers the rest.
- After a change of the tenant-tag guard, build the portal API, deploy the `management` stage and then the portal stage, from one commit. In between, the portal reports a guarded account as not found, because it looks for the statements of its own build.
- The portal's functions assume a cell's roles under the session names `portal-reader`, `portal-containment` and `portal-sweeper`. The cost collector assumes an account's cost reader, and the billing tag reader, under `portal-cost`. The two proposal functions assume a cell's fleet reader under `portal-proposals`. A cell that restricts the session name in a role's trust policy must allow the names of what it granted. The sweeper assumes the cell's sweep role, never its containment role.

### Context reference

| Key | Stage | Meaning |
| --- | --- | --- |
| `agenticai/portalEnvironment` | all | `nonprod` or `prod`; selects the Registry the portal reads |
| `agenticai/portalAccountId` | all | Platform account that hosts the portal |
| `agenticai/portalAllowedCidrs`, `agenticai/portalAllowedIpv6Cidrs` | edge | Sources allowed through the web ACL |
| `agenticai/portalExposure` | edge | `allow-list` (default) or `public` |
| `agenticai/portalApiCallerRateLimit` | edge | API requests in 60 seconds from one signed-in person before the web ACL answers 429 (default 300). A whole number of 10 or more, not above the source limit |
| `agenticai/portalApiSourceRateLimit` | edge | API requests in 60 seconds from one source address before the web ACL answers 429 (default 900). Below 1,500, which is the shared read budget for 60 seconds |
| `agenticai/portalWebAclArn` | portal | Output of the edge stage |
| `agenticai/portalOriginSecretGeneration` | portal | Required. Generation of the origin secret CloudFront sends to the API: 1 at the first deployment, afterwards the value of the `PortalOriginSecretGeneration` output, or that value plus one, never more, to rotate. There is no default |
| `agenticai/portalIdentityProvider` | portal | `cognito` (default) or `entra` |
| `agenticai/portalSamlMetadataUrl`, `agenticai/portalSamlGroupsAttribute` | portal | Workforce sign-in over SAML for the Cognito option: the metadata URL of the SAML application, and the name of the attribute that carries the groups (default `groups`). Turning it on or off replaces the app client |
| `agenticai/portalEntra` | portal | Entra settings (JSON) |
| `agenticai/portalGroupRoleMap` | portal | Group name, group id (workforce sign-in through IAM Identity Center) or app-role name to portal role (JSON) |
| `agenticai/portalGroupTenantMap` | portal | Group name, group id or app-role name, as in the role map, to the tenant ids its members read and may act for (JSON). Required unless `agenticai/portalReadScope=fleet`. A tenant id is lowercase letters, digits and hyphens, at most 63 characters. `"*"` is accepted only for a group whose role is `platform` or `readonly`; synthesis refuses anything else |
| `agenticai/portalReadScope` | portal | `tenant` (default): `platform`, `security`, `sre` and `finops` read the fleet, every other role reads its tenants. `fleet`: every mapped role reads the fleet |
| `agenticai/portalCells` | portal | Cells the portal reads (JSON array). Per cell: `tenantId`, `agentId`, `accountId`, `region`, `externalId`; optional `applicationId`, `environment`, `pipelineName` (the cell's Workload pipeline: 1 to 100 letters, digits and `. @ _ -`), `alarmNamePrefix`, `accountAlias`, `containment`, `containmentSpans`, `omniDomainUrl`, `omniRegion`, `posture`, `dataAccess` (the cell granted that set of reads on its fleet reader), `cost` (the cell's account deployed the cost reader; needs `agenticai/portalCost=true`), `proposalChecks` (the cell's fleet reader trusts the two proposal functions; needs `agenticai/portalChangeProposals=true`). Each of the last four is `true` or `false` and nothing else |
| `agenticai/portalDataClassificationTag` | portal | Key of the tag that carries a data store's classification (default `data-classification`). It matters only for a cell with `dataAccess` |
| `agenticai/portalOnboardingRepository` | portal | The repository that receives onboarding descriptors (JSON: `provider`, `webUrl`, optional `branch` and `pathTemplate`). Without it the onboarding page offers the descriptor as a download only. The portal holds no credential for it |
| `agenticai/portalModelAllowlist`, `agenticai/portalGuardrailTag` | portal | Catalog inputs |
| `agenticai/portalApiCodePath`, `agenticai/portalWebDistPath` | portal | Override the bundle locations |
| `agenticai/portalLogsKeyArn`, `agenticai/portalEdgeLogsKeyArn` | portal, edge | Operator-provisioned customer managed key for the log groups (optional), single-Region or multi-Region. The stacks never create or tag a key |
| `agenticai/portalAlarmTopicArn` | portal | Operator-provisioned Amazon SNS topic, in the portal's Region, that the two sweep alarms and the cost collector's alarm notify (optional). The stack creates no topic; `examples/agent-factory-portal-alarm-topic` is one way to provide it |
| `agenticai/portalGovernedActions` | portal | `true` adds registration and approval (default: off, read-only) |
| `agenticai/portalAgentRegistryId`, `agenticai/portalAgentRegistryArn` | portal | The agent Registry (outputs of the agent-registry stage); required with governed actions |
| `agenticai/portalReleaseApproval` | portal | `true` adds the release approval function, its role and its two routes (default: off). Needs governed actions and at least one cell with `pipelineName`. `true` or `false` and nothing else |
| `agenticai/portalChangeProposals` | portal | `true` adds the two proposal functions, their roles and their four routes (default: off). Needs governed actions. `true` or `false` and nothing else |
| `agenticai/portalCost` | portal | `true` adds billed cost: the scheduled collector, its snapshot table, its alarm and the cost views (default: off). `true` or `false` and nothing else |
| `agenticai/portalCostRefreshHours` | portal | Whole hours between two collections, 6 to 24 (default 12). Only with `agenticai/portalCost=true` |
| `agenticai/portalBillingAccountId`, `agenticai/portalBillingExternalId` | portal, billing reader | The management (payer) account that deploys the billing tag reader, and that role's external id (16 to 128 characters). On the portal stage: both or neither, and only with `agenticai/portalCost=true` |
| `agenticai/portalRegistryId`, `agenticai/portalRegistryArn` | portal | Use a given Platform Registry instead of the environment's default |
| `agenticai/portalRetainData` | portal | Retain the user pool and buckets on deletion (default: prod only) |
| `agenticai/portalDiscoveryRegistryId`, `agenticai/portalDiscoveryRegistryArn` | portal | The organization discovery Registry (outputs of the discovery-registry stage); adds organization-wide detection to the inventory |
| `agenticai/portalOwnerGroups` | portal | The owner groups that exist (comma-separated). A registration whose owner group is not in the list is flagged. Without it, only a missing owner group is flagged |
| `agenticai/portalInactiveDays` | portal | Days without an invocation before an agent is flagged inactive (default 30) |
| `agenticai/portalRegistryGetIntervalMs` | portal | Optional minimum spacing (0 to 1000 ms) between `GetRegistryRecord` attempts, including retries, in each read Lambda environment. The default `0` adds no delay. For a small registry experiencing throttling across concurrent Fleet requests, `667` permits approximately 1.5 attempts/second per environment. Size the interval against the 29-second request timeout and the number of records fetched. |
| `agenticai/portalRegistryCache` | portal | Defaults to `true` in production and `false` in nonproduction. Set `true` in a rehearsal to use the same read path. The stage creates a dedicated DynamoDB table, a scheduled refresh function and alarms for failures and prolonged lack of a complete refresh. Verify that the first refresh completes before opening the Fleet dashboard to users. |
| `agenticai/portalCellAccountId`, `agenticai/portalExternalId` | fleet reader, containment, cost reader | The account the stage deploys in, and the external id its cells carry. The external reader stage takes `agenticai/portalCellAccountId` too |
| `agenticai/portalSpansLogGroupNames` | fleet reader, containment | Span log groups |
| `agenticai/portalPostureReads` | fleet reader | `true` adds the reads of the account's security services to the reader role (default: off). `true` or `false` and nothing else |
| `agenticai/portalDataAccessReads` | fleet reader | `true` adds the reads behind the data-access view to the reader role (default: off) |
| `agenticai/portalRuntimeRoleNamePatterns` | fleet reader | Role-name patterns, with `*` and `?`, that narrow the data-access grant (default: every role of the account). Needs `agenticai/portalDataAccessReads=true` |
| `agenticai/portalProposalChecks` | fleet reader | `true` lets the portal's two proposal functions assume this account's fleet reader, to check a proposed change against what the cell runs. It adds two principals to the trust and no read (default: off). `true` or `false` and nothing else |
| `agenticai/portalContainmentSpans` | containment | `true` also grants the cell's containment roles a query on the spans log group, as a second source of session ids (default: off) |
| `agenticai/externalReaderTrustedAccountId`, `agenticai/externalReaderExternalId`, `agenticai/externalReaderTrustedPrincipalArn`, `agenticai/externalReaderSourceCidrs` | external reader | Who may assume the external inventory reader role, and from where |
| `agenticai/tenantTagGuardAccountIds` | management | JSON array of the 12-digit ids of member accounts that several tenants share. `AgenticAI-SCP-14-TenantTagGuard` is attached to exactly these accounts. Absent or empty: no guard. The guard was validated attached once, to one shared account, from a stack of the validation and not through this key: see "Accounts shared by several tenants" |
| `agenticai/tenantTagGuardProtectPrincipalTag` | management | `true` (default) or `false`. `false` leaves out the three statements about a principal's own tenant tag; the portal then reports the guard as not found |

## What the portal reads

| View | Source |
| --- | --- |
| Agents | Registry records with schema `agenticai.agent-governance/1.0`, merged with the AgentCore Runtimes the cell readers see and, when configured, the Runtimes the organization discovery Registry detected. A Runtime seen by several sources is one agent. See "Inventory and risk level". |
| Tool gateways | AgentCore Gateways of each cell, their targets, and the Registry tool records (`agenticai.tool-governance/1.0`) |
| Effective policy | The Gateway's AgentCore Policy Engine: each policy's statement as deployed, whether it is stored as Cedar or in the service's own policy language, with its effect (permit, forbid, or not known), and the mode (`OFF`, `LOG_ONLY`, `ENFORCE`) |
| Effective access per tool | For each Tool Gateway an agent is linked to: the gateway's tools, policy mode and authorizer, the policies of its policy engine, and the IAM role the agent's Runtime runs as. The policy-engine layer only |
| Pre-promotion check | The policy engine's decision metrics in Amazon CloudWatch (`AllowDecisions`, `DenyDecisions`, `NoDeterminingPolicies`, `MismatchErrors`) for a gateway whose engine is in `LOG_ONLY` |
| Access graph | Owner group to agent, agent to Tool Gateway, with whether a policy engine is attached |
| Release evidence | Executions of the cell's Workload pipeline, including the evaluation gate result. With release approval: the state of that pipeline's stages and the action executions of the execution whose production approval waits, and the release decisions in the audit trail |
| Change proposals | With change proposals: the audit trail, read when it is asked. The two proposal functions also read the tool records of the Platform Registry and, in a cell that lets them, its Tool Gateways and their decision metrics |
| Billed cost | With billed cost: the snapshot that the scheduled cost collector stores. The collector reads unblended cost from AWS Cost Explorer, grouped by the cost allocation tags, and the budgets named `agenticai-*` from AWS Budgets, in each account that deployed a cost reader, and the status of the tags from the payer account where a billing tag reader is deployed. No request to the portal reaches AWS Cost Explorer |
| Traces and metrics | CloudWatch Logs Insights over the cell's spans log group and CloudWatch metrics for the Runtime |
| Fleet health | CloudWatch alarms per cell: critical, needs attention, healthy, or no data |
| Guardrail profiles, models | Amazon Bedrock Guardrails in the Platform account and the configured model allow-list |
| Containment state | The Runtime's resource policy, read through the cell reader, and the audit trail |
| Security posture | In a cell that granted the reads: Amazon GuardDuty, AWS Security Hub CSPM, Amazon Inspector, IAM Access Analyzer and AWS Config of the cell account, and of them only what names a Runtime's role, ARN, id or image. In every cell: whether the Runtime's resource policy allows every principal |
| Data access | In a cell that granted the reads: the identity policies of the role a Runtime runs as, and the settings and tags of the stores they name. Nothing inside a store |
| Shared accounts | The service control policies attached to an account several tenants share and to its parents, through AWS Organizations |
| Golden paths | The catalog file bundled with the API (`blueprints/golden-paths.json`), with a support status worked out per version, and the golden path each registration declares. Declared, not verified against the deployed image |
| My agents | The caller's own agents among those the caller reads, with the newest execution of each cell's Workload pipeline |
| Agents observed in telemetry | The Amazon CloudWatch Omni Context Graph of the portal's own account, agents only |

Every read is made for the caller's read scope (see "What each role reads").

## Inventory and risk level

Every agent is in exactly one inventory state:

| State | Meaning |
| --- | --- |
| Registered and detected | A registration exists and its Runtime is seen by a cell reader or by organization detection |
| Registered only | A registration exists and no source sees a Runtime for it |
| Detected only | A Runtime exists and nobody registered it |

Agents that CloudWatch Omni observes in telemetry and that are in none of these states are listed separately as observed only (see "Hand-off to Amazon CloudWatch Omni").

An agent detected in an account with no cell reader is listed with its account, Region and inbound authorizer. Its health, traces, policy, security posture and containment state are shown as not readable, not as empty.

Each agent carries five flags, each true, false or unknown: unmanaged (no approved registration), ownerless (no owner group, or an owner group that is not in `agenticai/portalOwnerGroups`), review overdue, inactive, contained. The fleet page counts them, including for how many agents a flag is unknown.

The risk level (low, medium, high, critical) is not a score. A fixed table of rules each looks at one fact; a rule that applies contributes one reason with a fixed severity; the level is the highest severity among the reasons; a fact that is not known triggers nothing. Every agent's page lists its reasons, so the level can always be explained. The table, 30 rules, is in `apps/agent-factory-portal/api/README.md` ("Flags and risk") and the function is `portal_api/risk.py`.

Nine of the rules rest on the security posture of the agent: a GuardDuty finding that names the role its Runtime runs as (critical, high or medium, by the most severe finding), an active external-access finding of IAM Access Analyzer on that role, a failing AWS Security Hub CSPM control on the Runtime, a critical or high Amazon Inspector finding on its container image, and a resource policy that allows every principal on a Runtime whose callers AWS IAM authorizes. Eight of them need a cell that granted the posture reads; the last is worked out in every cell from the resource policy the reader already reads. A service that is off, not granted by the cell or not readable triggers nothing and is shown as such, and the agent's page names the services its level could not draw on. A reason clears in the service that owns the finding.

The inventory can be downloaded as CSV or JSON (`GET /api/v1/agents/export`), one row per agent with its state, flags, risk level and reasons, and the golden path it declares with its support class. For a caller whose reads are scoped by tenant the file holds that caller's tenants only and is named `agents-scoped-<date>`.

## Developer experience

Three screens, offered to every mapped role, with governed actions on or off. They read. None of them writes anywhere.

**Golden paths.** The catalog is a file, `blueprints/golden-paths.json`, which the API build puts in its package. A Platform team publishes a version, a support window or a deprecation by editing that file. Version 1.0.0 of each of the blueprint's five golden paths has no end of support published.

- For every version the portal works out a status for the day of the request: supported, deprecated (still supported and marked for replacement), unsupported (the end of support has passed), or not yet released (the catalog announces it for a later day). A version that is not yet released is never the latest one, and the onboarding intake does not let it be chosen.
- Adoption is counted over the agents the caller reads, from the golden path each registration declares: on a supported version, on a deprecated one, on an unsupported one, on one not yet released, on something that is not in the catalog, or declaring nothing. It is what registrations declare. It is not verified against the repository or the deployed image.
- An unsupported version is information. It raises no risk reason and refuses no registration.
- A catalog that is missing or breaks its contract stops the API build. A package without one fails the catalog page only; the inventory still answers.

**My agents.** The agents whose registration names one of the caller's groups as owner group, and the agents of the tenants those groups hold by name, each with the newest execution of its cell's Workload pipeline: its status, start, source revision and the result of the evaluation gate, or the reason there is none (no cell, no pipeline configured, no execution yet, or not readable with the error code). The list holds at most 50 agents. It is a filter over what the caller reads and not an access rule: it never shows an agent the caller does not read. `"*"` in the tenant map names no tenant here, so a `platform` group or an auditors' group is matched by owner group only.

**Onboard an agent.** A form whose result is built in the browser. It makes one read, the golden-path catalog, and no other request, and it creates nothing in any account. It produces:

- a descriptor to download, with its path in the repository. Its schema is `apps/agent-factory-portal/api/schemas/agent-onboarding-1.0.json` (`agenticai.agent-onboarding/1.0`), so an adopter can check a descriptor in a pull request;
- the scaffolding command (`agenticai init`) and the two arguments with which the Workload pipeline publishes the declared golden path;
- the text of a pull request;
- with `agenticai/portalOnboardingRepository` set: a link to the repository host's own new-file page with the path and the descriptor filled in. The person opens it signed in as themselves, commits to a branch and opens the pull request there;
- with governed actions on: "Start the registration", which opens the registration form with the same answers. The registration is still saved, submitted and approved there.

The portal holds no repository credential and calls no repository. That is a decision of the blueprint's owner, and it follows from the operating model: a change that starts in the portal leaves it as a descriptor and a link, and becomes a change through the pull request and the cell's pipeline.

## Policy views

Both views read what a cell's reader role already reads. Neither changes a policy or a mode.

**Effective access per tool** (an agent's Tool subscriptions tab). For each Tool Gateway the agent is linked to, and each tool of it: what the gateway's policy engine decides for a call by this agent, and, while the engine only logs, what it would decide if it enforced.

- It is one layer of what decides a call. The view always lists the five it does not evaluate: the identity policy of the role the Runtime runs as, the resource policy of the gateway, service control policies, the resource policy of each tool's Lambda alias, and the policy inside a tool's own function.
- A verdict is given only when every policy that decides is one of the permits the blueprint compiles. One policy that is anything else (a forbid, another shape or condition, a policy that is not active, a policy not stored as Cedar) makes every tool of that gateway "not known", and the reason names the policy. What could not be worked out reads "Not known", never "Denied".
- The gateway's authorizer decides which permits can apply. A gateway that authorizes with AWS IAM presents a role to its policies; one that authorizes with a token presents a user, and "allowed" there means every authenticated user the permit covers, not this agent in particular.
- With no policy engine, or an engine that only logs, a tool is shown as allowed and not enforced.
- A Tool Gateway of a tenant the caller does not hold is never analysed for that caller.

**Pre-promotion check** (a Tool Gateway's Policies tab, only while its engine is in `LOG_ONLY`). What the engine decided in the last 1 to 14 days, from its decision metrics in Amazon CloudWatch. Each tool's row shows its allow decisions, its deny decisions and the requests denied because no policy applies, so the tool that enforcing would block by default can be found. The tools that saw no decision are listed too.

- The verdict is one of: would deny (a deny decision or a default denial in the window), clean, no traffic, or not readable with the reason.
- The counts name no caller, so no result is worded as safe. A clean window covers only the calls that were made, and a person decides.
- A clean result always carries the note that a tool decided on for the first time in the last 15 minutes may not be in the metrics yet. When Amazon CloudWatch does not return all the data of a decision metric, the check says that it could not be read. It never answers clean from data it did not read.
- It needs `cloudwatch:ListMetrics` in the cell's fleet reader. Until a cell's reader is current, the check says that the decisions could not be read.
- The check promotes nothing. Switching the mode is a change to the cell, through its pipeline.

The policy list shows each policy's statement as stored, in Cedar or in the service's own policy language, with its effect: permit, forbid, or not known. A policy whose effect could not be read is never shown as a permit.

## Security posture and data access

Two tabs of every agent and two sections of the fleet page. None of them changes anything. Both tabs need a cell that granted the reads (see "Security posture reads" and "Data-access reads" under "Deploy").

**Security posture.** What five security services of the cell's account hold about the agent. The state of a service is kept apart from what it found:

| State | Meaning |
| --- | --- |
| Enabled | The service is on and was read |
| Not enabled | The service is off in the account and Region, or does not cover what the agent runs |
| Not granted | The agent's cell has not granted the posture reads, so nothing was asked |
| Not readable | The read failed, or nothing can be tied to this agent. The error code or a sentence says why |
| Not applicable | The service does not apply to this agent: Amazon Inspector, for a Runtime that is deployed from code |

Only an enabled service says anything about an agent. In any other state it shows no count, is never worded as "no findings", and raises no risk reason. A service that is off is not a finding about an agent.

| Service | What is read | Tied to the agent by |
| --- | --- | --- |
| Amazon GuardDuty | The detector of the cell's Region, with whether AI Protection is on; the unarchived findings of the last 30 days, attack sequences included | The role the Runtime runs as |
| AWS Security Hub CSPM | The failing controls whose resource is the Runtime | The Runtime's ARN |
| Amazon Inspector | For a Runtime deployed from a container image in the registry of its own account and Region: whether the image is scanned, and its active critical and high findings | The image |
| IAM Access Analyzer | The active external-access findings on IAM roles, from one analyzer | The ARN of the role the Runtime runs as |
| AWS Config | Whether the recorder is recording, and the results of the rules that evaluated the Runtime, the compliant ones included | The Runtime's id |

- What AWS Config holds is shown as rule results and raises no risk reason.
- The tab names who authorizes a caller of the Runtime. A resource policy statement for every principal is marked, and is a risk reason, only on a Runtime whose callers AWS IAM authorizes. On a Runtime whose callers present a token the service requires that statement and checks the token first, and the tab says so.
- Amazon GuardDuty names an identity, not a Runtime. A finding about a role that several Runtimes share is a finding of each of them, and the tab says how many other Runtimes run as the role.
- What is read about one agent does not depend on what another tenant holds in the same account. GuardDuty findings are read for each role (its 20 most severe), Security Hub CSPM and IAM Access Analyzer findings are asked for by resource when a shared list is cut, and the bound on container images is kept for each tenant. When a service holds more than was read, the tab says that the counts and the list can be incomplete.
- How many findings of an account name no agent's role is shown to a caller who reads the fleet, and not to a caller who reads by tenant.
- A finding clears in the service that owns it, and the portal follows: what it read is kept for five minutes.
- The fleet page says for each account which of the five services could be read. When the reads were asked for and none could be made, it says so and shows the error code of each service: deploy the cell's reader with the grant.

**Data access.** What the agent's registration declares about data (its classification, its Memory) beside what the identity policies of the role its Runtime runs as allow it to reach: the buckets, knowledge bases, AgentCore Memory resources, DynamoDB tables and Secrets Manager secrets they name, the settings of the Memory, and the guardrail with whether it holds a sensitive-information policy.

- What is observed is an upper bound read from Allow statements. The tab lists on every answer what was not evaluated.
- The differences are findings: a reach without bounds, a store classified above what the registration declares, a Memory the registration does not name, sensitive data without a sensitive-information policy, a Memory without a customer managed key, a store with no classification tag, a declared Memory that the role is not granted. They are worked out for the tab and for the evidence document, and are not part of the risk level.
- With no finding, the tab says that no difference was found only when everything was compared. Otherwise it says that no finding was raised from what was read, and lists what was not. For an agent with no registration it says that nothing was compared.
- A registration cannot make the portal read a Memory. The Memory a registration names is read only when the role's own policies grant it.
- What is read of a role is kept for up to 15 minutes, and the tab shows when it was read. A finding does not go the moment its cause is removed.
- Whether a sensitive-information policy is enough for a classification is never judged. The tab says whether there is one.

**Shared accounts.** The fleet page lists each account that several tenants share, with its tenants and the state of the tenant-tag guard. See "Accounts shared by several tenants" under "Deploy".

**Fleet reads and refresh.** The page opens one dashboard request for the agent list, totals, cell health, posture and observed services. Inventory-derived sections share one snapshot. The shared-account check has its own request. A section that cannot read its source displays an error and offers a retry. If a section is too large to send, the Portal explains why and shows the other sections that fit. When the full agent list exceeds this limit, use the directory on Fleet or Agents to search by name or ID and browse 25 agents per page. The Agents directory preserves your filters and **My tenants** selection. Release evidence, MCP connections, the governance graph and observability fetch only the agent fields those views display, in pages of up to 250.

With the Registry cache enabled, the scheduled function reads the configured registries every 15 minutes. It stores descriptor fields in a private DynamoDB table for up to 24 hours. The reader lists current Registry records and uses a cached descriptor only when its version, status and update time still match. Deletions disappear on the next inventory read. Tenant filtering and the user's permissions are evaluated by the reader on each request.

On first deployment, inspect the refresh function’s CloudWatch log for its `checked`, `stored`, `skipped` and `errors` counts. A later run should report previously stored revisions as `current`. Verify the Fleet page with a tenant-scoped reader and a fleet-wide reader. A large cold cache can temporarily make the inventory sections unavailable while the worker fills it. Configure `agenticai/portalAlarmTopicArn` to receive notifications for function errors and for four consecutive 15-minute periods without a completed refresh.

## Billed cost

Two views, in a deployment with `agenticai/portalCost=true`. Both read the snapshot the cost collector stored. Neither causes a request to AWS Cost Explorer, changes a budget or activates a tag.

**The Cost page.** The billed cost of the fleet, for a person one of whose groups gives the `finops` or the `platform` role. Every other caller is refused before anything of the snapshot is read, and the page says that the cost overview is not shown to them. The page says when the figures were collected, how often they are, and how far they can lag. It shows:

- for each account that was read, the month to date and the previous month. They are the cost of the whole account, so an account that also hosts other workloads shows their cost too;
- the cost allocation tags, each with its status, how the status is known (read from the payer account, concluded from tagged cost, or not known) and what to do about a tag that is not active;
- the month's cost by agent, by tenant, by application and by cost centre: what carries a value of the tag, what carries none, and the share that is allocated. Some charges cannot carry a tag, so 100 percent is not the target;
- the budget of each cell, and how many of the Runtimes the portal reads carry each tag. The second is counted from the inventory, not from billing, and needs no cost reader.

**An agent's Cost tab.** The card "Billed cost" stands above the usage the tab shows from telemetry, and is shown to whoever reads the agent. Its figure is the cost in the account of the agent's Runtime that carries the Runtime's own `agent-id` and `tenant-id` tags: the month to date, the previous month and the last 30 days. The tags are those the cell's reader read on the Runtime, never those a registration claims.

- What the agent uses in another account is not in the figure. With centralized governance the Tool Gateway and the inference profile of a cell are in the Platform account, so an agent's model use is billed there. The card says so on every answer.
- When several Runtimes of one account carry the same two tags, each shows the same figure, and the card says how many others share it.
- In an account that holds cells of more than one tenant, in any Region, a person who reads by tenant is shown the cost under a Runtime's tags only when the Runtime's `tenant-id` tag names a tenant of that account that the person holds, or when the person holds every tenant of the account. Otherwise the card says that the agent's billed cost is not shown to them, with no figure: a snapshot is of a whole account, in every Region.

**A figure that is not known is said to be not known. It is never shown as zero.** Zero is an amount that was read. What the views say instead:

| What is the case | What the portal says |
| --- | --- |
| Billed cost is not switched on | That billed cost is not collected in this deployment, and how it is switched on |
| No run has been stored yet | That nothing was collected yet, and which accounts have no cost reader |
| The last run is older than twice the collector's interval | The figures, under a warning that they can be out of date |
| The snapshot could not be read | That, with the error code |
| An account of a configured cell has no cost reader | The account is named as having none, and its agents say so |
| An account's cost reader could not be assumed; AWS Cost Explorer refused the role or has no data yet; another error; the function's time ran out before the account was read; the last run did not read the account | The state of the account with its reason, and no figure. Such an account is in no total, and a warning counts those accounts. Whatever an earlier run stored for an account that the last run did not read is not shown |
| A tag is inactive in the payer account, or the payer account has not seen it | No figure by that tag, with what to do |
| The status of a tag is not known: no billing tag reader, or its read failed, and no tagged cost came back | No figure by that tag. It is never worded as inactive |
| A reading was cut at its page limit | No row of that account is a figure, and an agent of that account says that its account could not be read: a group that was read holds 0 for a month whose group was not. The cost that the groups did not cover is in the account's total and is shown as not read |
| An agent has no Runtime, its Runtime was not read, or its Runtime carries no `agent-id` tag | That, and no figure |
| The tags are active and no cost carries them in the two months | "No billed cost for this agent", in words and not as an amount. Cost that was billed before a tag became active carries no value of it |
| The budget of the blueprint's name does not exist, or could not be read | That, and no figure. A budget that is not monthly is named with a note that says its period, and shows no figure: every figure of these views is of a month |

The amounts are unblended cost in US dollars, without credits, refunds and tax. AWS Cost Explorer's data can be up to 24 hours behind, and the figures of the current month are an estimate. The wording of every state is in `apps/agent-factory-portal/api/README.md` ("Billed cost").

## Life after approval

An approval is not the end of an agent's governance. Three things follow it, all in the portal, none of which changes a cell.

- **Periodic review.** Every approved registration has a review date: the one it names, at most 366 days ahead, or a year after its approval when it names none. A person with the approver authority for the agent's tenant confirms a review and sets the next date (at most 366 days ahead). The person who submitted the registration cannot confirm its review, and a registration's review can be confirmed once a day. The confirmation is recorded in the audit trail and never touches the record, because a change to a record returns it to draft. An approval counts as a review. An agent whose date has passed is flagged, and the flag raises its risk level.
- **Retirement.** The same authority retires a registration with a reason. It is permanent: the record can no longer be approved, changed or submitted, and bringing the agent back needs a new registration. Retiring deploys and removes nothing. While the agent's Runtime is still detected, the agent is listed as retired and still deployed, at a high risk level, until its pipeline removes it. That is the follow-up the portal keeps visible.
- **Evidence.** Every agent has one evidence document to download: what it is and where it runs, its registration as stored with its hash, every decision about it with who and why, its reviews, its containment history, its risk level with the reasons, the policy mode and policy hashes of its Tool Gateways, its latest release, its security posture (the state and the counts of each security service, and what was read of the Runtime) and its data access (what its registration declares about data beside what the role its Runtime runs as can reach, the differences, and what was not evaluated). It holds no environment value, no secret and no full account id outside an ARN, and it says what it could not read and for which read scope it was made. The findings of the security services and the names of the data stores are in it only for a person who is shown them on the agent's tabs. Of a finding it holds the id, type, title, severity and status, never the body. The role the Runtime runs as and its container image are never in it. A document requested right after a decision is built from a fresh read of the inventory, so its sections do not contradict its own list of decisions. The incident record of a containment is included only for the roles that may read it.

## Release approval

In a deployment with `agenticai/portalReleaseApproval=true`, the release evidence of an agent shows the production approval of the cell's Workload pipeline that waits, and a person who may decide it answers it there. The release evidence is the tab on the agent's page and the Release evidence page.

**What every reader of the agent is shown.** The approval that waits: the action and its stage, the pipeline, the execution, and since when it waits. Beside it the evidence of the release: the revision the execution releases, the evaluation gate of that execution, the agent's registration, risk level and containment, and the changes that were approved for its Workstream in the last 30 days, with a list of what the evidence does not hold. The evidence is the same document for everyone who reads the agent, and it carries a SHA-256 of itself, which is recorded with the decision. When nothing waits, the panel says so. When the pipeline is paused at a manual approval that is not its production approval, the panel says at which stage and at which step, and that the step is answered in the pipeline ("A pause at a step the portal does not decide", below). When the state of the pipeline could not be read, or an approval is in progress that cannot be decided here, it says that. It reads none of these as "nothing waits".

**The rules.** The release approver applies them in this order, and the first that fails decides. The page says beforehand what the function would decide for the caller, by the same rules.

| Rule | What it asks |
| --- | --- |
| REL-01 | The caller's role is `approver`, `security` or `platform`, and the caller holds the tenant of every cell that names the pipeline. A pipeline that cells of two tenants name is decided only by someone who holds both |
| REL-02 | A production approval waits, and it is for the execution the caller reviewed. A decision is about what was shown, never about whatever waits when the request arrives |
| REL-05 | To approve: the pipeline does not take its production approval only with a release receipt, and its declaration tells whether it does. The rule has the newest number and the third place: it is about the pipeline and the same for everybody, so a person is told of it before anything about their own part. Everybody who may decide can still reject |
| REL-03 | To approve: the caller did not propose a change that was approved for the Workstream in the last 30 days. The `platform` role does not bypass it. Such a person can still reject |
| REL-04 | To approve: the `EvaluationGate` action of that execution succeeded. In a pipeline that has no such action, an approval needs the person's statement that the evidence was reviewed. The statement never stands in for a gate that did not succeed |

Anyone who passes the first two rules may reject. A caller whose role may not decide is refused before anything is looked up. A caller who does not hold the tenant is answered as for a cell that is not configured (404). Neither leaves anything in the release history: the refusal is in the function's log with its request id. A refusal of someone who has a part in the release is written to the history once for each person, decision, rule and execution. The execution is the one whose production approval waits or, while the pipeline is paused at another manual approval, the one that the first step listed holds. A refusal at such a pause and one while the production approval of the same execution waits are two entries. While nothing waits at all, it is once for the person, the decision and the rule.

**What the pipeline records, and what the portal records.** The answer is sent to the pipeline once, with the summary `Agent Factory Portal request <request id>; role <portal role>; <reason>`. The pipeline's own record of the approval names the release approver's role and that summary. It names no person. The person, the full reason and the hash of the evidence are in the portal's audit trail under the same request id, in the release history of the Workstream. The history says "Pipeline told" only of an answer the pipeline took: an answer the pipeline service refused is shown as refused, with the approval left waiting.

**Since when it waits.** The state of a pipeline holds no time for an approval that still waits. The portal takes the time from the start of the approval's own action execution. Where that could not be read, the panel says "When it began to wait is not known.", a note under the panel says why, and the decision is still offered.

**What "deployed before" says.** A rejection fails the execution at the approval, and nothing that follows the approval in the production stage then runs. An approval that nobody answers within the pipeline's time limit ends the same way (seven days unless the pipeline sets another). Neither takes anything back: what the execution deployed before the approval stays as it is. The two approval actions of the blueprint's Workload pipeline differ in that:

- `ProdApproval`, a Workstream without a Tool Gateway: no deployment action deploys to the production account before the approval.
- `ProdGatewayApproval`, a Workstream with a Tool Gateway: the stage `RegistryRoles` deploys the Workstream's production roles before the approval. An execution that takes a tool out of the Workstream's subscriptions has by then taken the right to invoke that tool from the production gateway's role.

The portal concludes neither from the name of the action. The panel lists what the pipeline service recorded of the execution that waits: one sentence for each deployment action that succeeded before the approval began to wait and ran in the account of the Workstream's production cell. An empty list says that no such deployment action preceded the approval. Where the portal cannot tell, the panel says nothing, and in particular not that nothing was deployed. The page never says that a rejection leaves production untouched. What the list covers, and what it does not, is under "Limits of release approval".

**What the page holds a person to.** Approve and Reject take a reason of 10 to 500 characters. Where only Reject is open, Approve is drawn disabled with the rule's own sentence beside it. The statement that the evidence was reviewed counts for the execution and the evidence it was given for: when the page shows another execution or other evidence, it has to be given again. After a refusal that can mean that the release changed, the page reads the evidence again by itself, and no decision can be sent while it does. After a decision the same approval is not offered again while a read still lists it as waiting, for two minutes at most. An approval of the same execution that waits anew, after a stage was retried, is offered again.

**An outcome that is not known.** When the pipeline service does not reply to the answer, or replies with a server error, the decision is recorded as failed with an outcome that is not known, and the person is told to look at the pipeline: when the answer was taken, the approval is answered there and its summary names the request id. Nothing settles such a decision later.

**The token of an approval** is in no answer of the portal, no log line and no audit entry.

**What the portal does not decide.** Any manual approval of the same pipeline that is not its production approval, and the `SecurityReview` of the Platform pipeline. In the blueprint's Workload pipeline those are `GatewayPermissionReady` in the stage `RegistryRoles` (a Workstream with a Tool Gateway) and, in the pipeline of a generated agent with a Tool Gateway and the pipeline's Runtime and Memory, four more: the hold `AssetsQualifiedBeforeRegistryRoles` at the end of the stage `Assets`, the review `ProdRegistryRolesPlanReview` in `RegistryRoles`, and the reviews `ProdToolGatewayPlanReview` and `ProdRuntimeMemoryPlanReview` in `Prod`, after the production approval and the canary. Each review is of the change set of one production stack before it is executed, and the pipeline names it with that stack in front, for example `AgenticAI-<tenant>-<agent>-prod-ToolGateway.ProdToolGatewayPlanReview`. An approval that was answered in the AWS CodePipeline console is not in the portal's release history, and shows as answered once the read's cache has expired. The portal does not approve a pipeline with the managed runtime canary either: its production approval is shown, a rejection of it is taken, and an approval is not ("A pipeline that takes its approval only with a release receipt", below).

**A pause at a step the portal does not decide.** While no production approval waits and the pipeline is paused at such a step, the release evidence says so to everyone who reads the agent: that the pipeline is paused, at which stage and at which step, and that the step is answered in the pipeline, in AWS CodePipeline, and not in the portal. The panel shows no button for it and no evidence to decide on. A decision that is sent all the same is refused as when nothing waits (REL-02), and the refusal says where the pipeline is paused. A production approval that waits at the same time comes first: it is shown and decided as always, and no pause is listed beside it. The rules and what may be decided are what they were.

The stage and the step are the names the state of the pipeline gives. The portal holds no list of them, so a manual approval that a pipeline gains later is reported in the same way. Of such a step the portal takes only that it waits: the step's approval token is never read out of the state, kept or sent. The portal's roles gained no permission for this, and none of them can answer such a step. A person who does not read the agent learns nothing of the pause. A person whose role may not decide a release, or who does not hold the pipeline's tenant, is refused as before and is not told of it either. On the build of commit `b54004e` this ran against a fixture pipeline that holds one such step: "Support envelope" says what was shown, and "Not validated live" what was not.

**A pipeline that takes its approval only with a release receipt.** With the managed runtime canary (`agenticai/runtimeCanary`, `docs/RUNTIME_CANARY.md`) the action `CanaryDeploy`, which follows the production approval in the stage `Prod`, reads the approval before it starts the canary. It goes on only when the execution holds exactly one attempt of `ProdGatewayApproval`, that attempt succeeded, the IAM user the configuration names gave it, and its summary is the pointer to the release receipt and nothing else. An approval through the portal is given by the release approver's role, with the portal's own summary. The canary step would fail, and because exactly one attempt counts, a retry of the stage could not release that execution either: the release would have to start again. So the portal takes no approval of such a pipeline (REL-05). It takes a rejection, which stops the release and ships nothing.

- **What the portal reads to tell.** The declaration of the pipeline (`GetPipeline`), and one thing in it: whether the stage `Prod` holds an action named `CanaryDeploy` whose environment variables name `CANARY_PIPELINE_EXECUTION_ID`. The blueprint's pipeline source hands the action the id of its execution in that variable, and only with the managed canary. The action itself follows the approval in every Workload pipeline that has an evaluation gate, so its name alone tells nothing. A conformance test fails when the pipeline source stops setting the variable only with the managed canary, or when the canary stops asking for the one attempt, the approver and the receipt. The declaration is read only while a production approval waits, and nothing else of it is kept. The function that decides also reads the number of the declaration's version, to compare it with the version of the state (see "When the portal cannot tell").
- **What a person is shown.** The approval is shown as waiting, with its evidence, as for any pipeline. For everybody who may decide, the proposer of an approved change included, Approve is drawn disabled with the sentence of the rule beside it, and Reject is open. The page does not send anybody to the AWS CodePipeline console to approve: there only the approver the pipeline names can, with the receipt.
- **What a decision is answered.** An approval that is sent all the same is refused, and nothing is sent to the pipeline: the approval still waits. The refusal is in the release history once for each person and execution. A rejection is decided as in every pipeline.
- **A rejection of such a pipeline is final for the execution.** A rejection fails the execution at the approval in every pipeline. Here a retry of the stage cannot lead to a release either: the rejected answer is an attempt, and the canary takes exactly one. A release starts again as a new execution. The page says so beside Reject.
- **When the portal cannot tell.** The declaration could not be read, or the environment variables of that action are there and cannot be read as a list of variables. The portal then says that it is not known, takes no approval and still takes a rejection. The function that decides refuses an approval in the same way when the pipeline was changed between its read of the state and its read of the declaration: the two answers then name different versions of the pipeline. It never reads "not known" as a pipeline that asks for no receipt.

On the build of commit `b54004e` this ran against a fixture pipeline that declares the mark and runs no canary: "Support envelope" says what was shown, and "Not validated live" what was not.

The contract is `apps/agent-factory-portal/api/RELEASE_CONTRACT.md`.

### Rehearse a release and restore on a sandbox Workload pipeline

Use a dedicated Blueprint Workload pipeline with its `Nonprod` and `Prod` deployment stages, Registry roles, canary and any self-mutation confined to rehearsal resources. Confirm the target account, stack names and change sets in the pipeline before starting it. The nonproduction Portal can list pipelines that deploy to production accounts. Configure the rehearsal cell's `pipelineName`, enable `agenticai/portalReleaseApproval`, and use the deployed Portal and its normal approver sign-in. The fixture integration test continues to require a pipeline that deploys nothing.

1. Deploy a known baseline revision through the sandbox pipeline. Keep the execution ID, the immutable source revision and one benign workload read that identifies the running baseline. For a gateway, use an agreed read-only tool or a versioned tool description. For a runtime, have the application return the deployed revision on a normal test invocation.
2. Release a distinct revision that changes the result of this read. When the production gate is waiting, review the execution ID and evidence in **Release evidence**. For a Portal-approvable pipeline, approve through the Portal and retain its request ID. Complete the remaining sandbox change-set reviews as usual. Verify the changed workload result and retain the execution ID and observation.
3. Start a fresh execution from the exact baseline source, review its evidence and approve the restoration through the Portal. Verify that the same workload read again returns the baseline result. Retain this new execution ID, observation and Portal request ID.
4. From the Blueprint directory, check the three executions using credentials with `cloudformation:DescribeStacks`, `codepipeline:GetPipeline`, `codepipeline:GetPipelineExecution` and `codepipeline:ListActionExecutions`. The script requires Python and boto3. Save its JSON with the three workload observations.

```sh
python3 scripts/verify_portal_workload_release.py \
  --region "$AWS_REGION" --portal-stack "$PORTAL_STACK" --pipeline "$REHEARSAL_PIPELINE" \
  --release-execution "$RELEASE_EXECUTION" verify --baseline-execution "$BASELINE_EXECUTION" \
  --restore-execution "$RESTORE_EXECUTION" --rehearsal-account "$REHEARSAL_TARGET_ACCOUNT"
```

The verifier reads the pipeline version and action history for each execution. It checks that each declared deployment prepared and executed a matching CloudFormation change set. This includes the `Nonprod` preview, the `Prod` rollout and any earlier stack deployments such as `RegistryRoles`. It requires the same stage, sandbox account, Region and stack for each deployment across all three runs. Each `Prod` stack must be distinct from the physical stacks deployed in other stages. When the pipeline declares an `EvaluationGate`, the verifier requires one CodeBuild gate with a successful result before approval. Unsupported deployment providers or action modes stop verification. The verifier also checks the authority and request ID of the release and restore decisions, their order, and the restored source revision. The saved workload observations establish whether the running service actually changed and recovered. Build scripts, canary side effects and alarm-triggered rollback require separate evidence. See `docs/RUNTIME_CANARY.md` for the canary rehearsal.

With a managed receipt canary, follow the designated IAM approver and immutable receipt procedure in `docs/RUNTIME_CANARY.md`. The Portal shows the waiting approval with Approve disabled and allows rejection. To inspect a completed rollout on either pipeline type, use `inspect` in place of `verify` and omit its three arguments. Its JSON reports whether the pipeline required a receipt, whether the Portal role issued the decision and whether the canary steps ran.

## Change proposals

In a deployment with `agenticai/portalChangeProposals=true`.

**What can be proposed.** Two things about a Workstream, which is a tenant and an agent id of the cell configuration with every cell that carries them:

- the mode of the policy engine of its Tool Gateways, from `LOG_ONLY` to `ENFORCE` or back;
- the tools it subscribes to: tools to add, and tools to remove.

Attaching a policy engine (`OFF` to `LOG_ONLY`) and removing one cannot be proposed: they need the role names of each account, which stay with the people who operate the pipeline. Policy text cannot be proposed either.

**Who proposes, and who decides.** One person proposes, and can take the proposal back while it waits. A second person approves or rejects it. A change of the policy mode is proposed and decided by the `security` or the `platform` role. A change of tool subscriptions is proposed by the `developer` or the `platform` role and decided by the `approver`, the `security` or the `platform` role. Each needs the tenant of the Workstream. A proposal starts on the Proposals page, on a Tool Gateway's Policies tab or on an agent's Tool subscriptions tab, and the form lists only the Workstreams of the tenants the person acts for.

**The rules.** The first that fails decides.

| Rule | What it asks |
| --- | --- |
| PRO-01 | The role may propose, or decide, a change of this kind |
| PRO-02 | The caller holds the tenant of the Workstream, as the cell configuration gives it. Otherwise the answer is 404, as for a Workstream or a proposal that does not exist |
| PRO-03 | The person who made a proposal does not decide it. The `platform` role does not bypass it |
| PRO-04 | A tool to add is an `APPROVED` record of the Platform Registry. A tool to remove is served by a Tool Gateway of the Workstream now |
| PRO-05 | A promotion to `ENFORCE`: the promotion check of every Tool Gateway of the Workstream was read. A clean check passes. A check that counted decisions that would have been denied passes only with the proposer's acknowledgement. A check that saw no traffic, or that could not be read, never passes |
| PRO-06 | A Workstream holds at most 10 proposals that wait, and one change of the policy mode among them. They are counted over the Workstream's newest 1,000 proposals, and a Workstream that holds more takes no further proposal |
| PRO-07 | Only the person who made a proposal takes it back |
| PRO-08 | A change of mode starts from the mode every Tool Gateway of the Workstream is in now |

PRO-04, PRO-05 and PRO-08 are asked when a proposal is made and again when it is approved, against what is deployed at that moment. A rejection and a withdrawal need none of them, so a proposal that can no longer be approved can still be rejected or taken back. The acknowledgement is the proposer's alone, and it is of denials that were counted: sent with a check that counted none, it is not recorded. When denials first appear at the approval, the approval is refused: reject the proposal and propose the change again.

A Tool Gateway is a Workstream's when it runs in the account and Region of one of the Workstream's cells and its own `tenant-id` and `agent-id` tags name the Workstream. A read that fails decides nothing and records nothing.

**The descriptor.** An approval yields a change descriptor (`agenticai.portal-change-descriptor/1.0`): a JSON document that says what to change, which context value of the Workload pipeline carries it, what the portal checked when it approved, the two people's reasons, and who agreed, by role and by the portal's request ids. It names no person: who proposed and who approved are in the portal's audit trail under those ids. It carries its path in the repository, `changes/<tenant>/<agent id>/<serial>.json`, and a SHA-256 of itself, which whoever merges the file compares with the hash the proposal shows in the portal. The hash is not a signature: the comparison is with the portal, never with the file alone.

The proposal's page offers the descriptor as a download, and the read API serves the same file to every reader of the proposal. With `agenticai/portalOnboardingRepository` set, the page also offers a link to the repository host's new-file page with the path and the descriptor filled in. The person opens it signed in as themselves, commits the file to a branch and opens the pull request there. A descriptor that is too long for such an address is offered as a download only.

**A descriptor changes nothing by itself.** It takes effect only when it is merged in the repository and the Workload pipeline of the Workstream has run with the new value. Today that pipeline takes both values from CDK context that its stack was deployed with, and from no file of the repository:

| Change | Context key | How the value reaches a run of the pipeline today |
| --- | --- | --- |
| Policy mode | `agenticai/gatewayPolicyEngineMode` | `bin/agentic-ai-platform.ts` reads it (`OFF` when it is not set), and `pipelines/workload-pipeline-stack.ts` writes it into the Synth step as a `--context` argument. One value for both stages |
| Tool subscriptions | `agenticai/gaRegistryExpectedToolIds` | `bin/agentic-ai-platform.ts` reads the JSON list, and `pipelines/workload-pipeline-stack.ts` writes it into the Synth step and into the command of `pipelines/resolve_ga_registry_context.py`. One list for both stages |

So merging a descriptor changes no run of the pipeline. The person who operates the pipeline deploys the Workload pipeline stack again with the new value, and the change is in effect when the pipeline has then run. Every descriptor says so itself, and so does every page of the feature. This follows from a decision of the blueprint's owner: the portal holds no repository credential, and the pipeline change that would make a merged descriptor take effect by itself, by reading the two values from a file under source control, is not built. The portal does not track whether a descriptor was merged or applied: a proposal stays approved.

**A proposal is settled once.** The proposer function and the change approver function each write a partition of the audit trail that the other cannot write, so no write spans the two. Each claims first and then looks for the other's claim. A proposal is never both withdrawn and decided. For the moment in which a decision and a withdrawal are recorded side by side, a read can say withdrawn and the next one approved.

**The list.** The Proposals page lists, of each Workstream, its newest 100 proposals and every older one that still waits, 500 rows at most, and says so when the API left proposals out. An older proposal that was decided or withdrawn is opened by its address. The address of a proposal's page ends in a slash, `/proposals/<tenant>.<agent id>.<serial>/`. It can be reloaded, bookmarked and sent to the person who decides.

**What a refusal leaves.** A refusal of a person who has a part in the Workstream's proposals, which is the role for the kind and the tenant, is written to the Workstream's history once for each person, rule and state. Any other refusal is in the function's log with its request id and nowhere else. The page heads a refusal as a matter of authority only where the rule is about the person: the role, the tenant, or the person's own part in what is decided.

**What release approval reads of it.** The proposer of a change that was approved for a Workstream in the last 30 days cannot approve that Workstream's release (REL-03). The rule knows the proposals that were made through the portal, and no change that was made in the repository directly: the two-person control on the change itself is the repository's branch protection.

The contract is `apps/agent-factory-portal/api/PROPOSALS_CONTRACT.md`.

## Incident containment

Containing an agent denies every invocation of its Runtime and stops its running sessions. Releasing it lifts the denial. It is the portal's answer to "contain the principal" in README section 9.3, and the one place where the portal writes into a Workstream account.

What it does, in the agent's cell, with the roles that cell deployed:

1. Adds one statement to the Runtime's resource policy that denies the invoke actions to every principal. Every other statement is kept exactly as it was. The statement is read back before the action is reported as done.
2. Finds the Runtime's sessions and stops them. No API lists a Runtime's sessions, so their ids come from the names of the log streams the service creates per session (any agent that writes output). No log event is read and no query is run. A cell can opt in to its spans as a second source.

Release removes exactly that statement and nothing else. Nothing is deleted from the agent, its configuration or its data, and nothing is redeployed: the Workload pipeline remains the only way to change a cell.

The rules:

- Contain needs the `security`, `platform` or `sre` role; release needs `security` or `platform`. The caller must hold the agent's tenant.
- The tenant is decided by where the Runtime runs, never by what a registration says. One tenant in the Runtime's account and Region: that tenant. An account shared by several: the tenant in the Runtime's `tenant-id` tag, when it is one of them. Otherwise only the `platform` role may act. If the tenant that decides is no longer the one the agent was contained under, only the `platform` role may release it. See "Accounts shared by several tenants" under Deploy.
- The person who contained an agent cannot release it. A second person must. No role bypasses this, and it holds whichever id or spelling of the Runtime's ARN a request uses: the portal builds the ARN itself, and the history belongs to that Runtime.
- A reason is required. Every action and every failure about a Runtime is in its history with who and why, and so is a refusal of someone who holds its tenant, such as the person who contained it asking to release it. A caller without the role or without the tenant is refused and leaves nothing in the history; that refusal is in the function's log with its request id. People of one tenant cannot write into another tenant's history.
- Both actions are safe to repeat. Containing a contained agent changes nothing and does not change who is on record as having contained it. While its background sweeps are still to run, a repeated contain answers at once; after that it stops any session that is still running and schedules the sweeps again. A different person who only stopped the remaining sessions is still offered the release.
- The portal recognises its statement by its content, not by its name. A statement that carries the portal's identifier but does not deny invocation to every principal is reported as not contained, and the next contain replaces it.

How it works, and what to plan for:

- **Enforcement is not instant, and the two directions differ.** The service applies a resource policy change host by host. Measured on a live Runtime under steady calls, on the release before this one (`docs/evidence/agent-factory-portal-inventory-and-containment.md`): after a contain the first refusal came within seconds and an occasional invocation still succeeded for up to 52 seconds, none after that; after a release most calls were still refused in the first minute and some were still refused four minutes later. The portal therefore says "within about 90 seconds" for a contain and "about 5 minutes" for a release. Slow to reopen and fast to close is the safe direction, but plan a release with that delay in mind.
- **Sessions are stopped in two stages.** The action itself stops up to 1000 sessions, most recent first, within the request's time budget, and says so when a limit cut the work. Containment then finishes in the background: a sweep right away when the first one was cut short, a second two minutes later, which catches a session that started on a host that had not yet applied the deny, and a third after fifteen minutes. Each sweep is one entry in the agent's history with what it found and stopped. Every sweep asks the service to stop each session of the last eight hours, ended or not, because no API says which are live; on the validation Runtime of the earlier record that was about 430 calls in 22 seconds. On a Runtime with 2,200 live sessions, on the build of commit `4b082b8`, the contain request found 1,000 sessions, which is its limit, stopped 528 of them within its time, and answered that it had been cut. The first sweep then went through 2,201 sessions in about 112 seconds, stopped the 1,673 that still ran, and left none running. The service's own usage figure for the Runtime (`MemoryUsed-GBHours`, one-minute sums) fell from about 55 while the sessions were live to 0.055 in the third minute, so the sessions' memory was given back within about two and a half minutes of the contain.
- **The sweeper has a role of its own.** The sweeps are run by a separate function, the sweeper, fed by a queue. It runs under its own role, `AgenticAI-PortalContainment-Sweeper-<env>`, and in a cell it assumes a role of its own, `AgenticAI-PortalContainmentTarget-Sweep-<env>`. That role can read a Runtime's resource policy, stop a session, and list endpoints and the names of session log streams. It holds no `PutResourcePolicy`, no `DeleteResourcePolicy` and no tag read, so whatever the sweeper's code does, it cannot contain or release a Runtime. The session policy the sweeper adds when it assumes the role is a second layer, not the limit.
- **The sweeper has a partition of the audit trail of its own.** It writes its entries under `SWEEP#<Runtime ARN>` and cannot write where the entries lie that decide who holds a containment, which is `CONTAINMENT#<Runtime ARN>`. The containment function cannot write into the sweeper's partition. From the sweeper's partition only sweep entries are read, so nothing written there changes who holds a containment or holds a contain back. Sweeps recorded before the sweeper had its own partition stay where they are and are still shown in the history; nothing is migrated.
- **The sweep queue.** The queue's policy refuses a send by anyone but the containment function's role, a receive, delete or hide by anyone but the two functions' roles, and a purge by everyone, whatever a principal's own permissions allow. The containment role's own policy holds the send alone, so only the sweeper takes a message off the queue, and the sweeper cannot send. The sweeper still treats every message as untrusted: it takes no role, account or Region from a message and reads the Runtime's policy first. So the most a message can cause is one more sweep of an agent the portal is containing at that moment.
- **Two alarms watch the sweeps.** One when a sweep failed twice and was set aside in the dead-letter queue, one when the oldest waiting sweep has waited for an hour or more. `agenticai/portalAlarmTopicArn` names the topic to notify (see "Alarm topic"). A sweep that waits four hours is discarded. Both alarms were provoked live on the build of commit `4b082b8`. A sweep whose two deliveries failed was set aside in the dead-letter queue 1,970 seconds after its contain, and the notification arrived 2,091 seconds after the contain. With the sweeper's event source mapping switched off for about 70 minutes, the oldest waiting sweep reached the threshold of 3,600 seconds, and the notification arrived 3,922 seconds after the contain. Both alarms were OK again once the message was removed and the mapping switched back on. Set to ALARM by hand, each alarm notified the topic within a second and returned to OK by itself, and the return sent nothing; that check was repeated on the builds of commits `dc8da49`, `a946825` and `b54004e`.
- **What the containment view says.** Every role that reads the agent is told whether it is contained and since when. The view also carries a signal for whoever may contain: whether containing again is worth it, why, and in how many seconds a contain would do its work again. The page needs no clock of its own: it offers "Stop remaining sessions" on the API's reason and keeps it disabled for as long as the API says. The reasons are fixed sentences that name no person, no cause and no duration: the result of the contain is not on record; no background sweep was scheduled; not every sweep could be scheduled; the latest sweep did not complete; a sweep never reported; the contain left sessions running and no sweep has confirmed since that none is; every sweep has run and none confirmed that no session is still running. After a sweep failed, a contain does its work again one minute after the last one, not fifteen. The view says since when no session has been found running; when a later sweep failed or never reported, that time is when the agent was last known to be quiet.
- **The state card follows the result the action verified.** It reads "Contained" or "Not contained" as soon as the action answers, says that this is as the action verified while the next read of the state is delayed, fails or returns the earlier state, and reads the state again by itself.
- **A decision reads a bounded part of the history.** A release reads only the entries that can change who holds a containment (a contain that wrote the statement, a release that removed it), newest first, and is refused if it does not find the holder among 2,000 of them. Sweeps, a contain asked for again and refusals are written beside those entries and are not read for a decision, so they cannot put the holder out of reach however long an incident lasts. What can still pile up is a contain or release that fails at the write of the policy, two entries each: a cell whose role lost that permission, with something retrying a thousand times. The remedy is then in the cell: remove the portal's statement from the Runtime's resource policy there. An approval reads back to the latest submit in the same way; a refusal of someone with a part in a record is written once for each person, rule and state of the record, so repeating it adds nothing.
- **The permission boundary.** The containment function's role can assume the containment role of the cells that granted it, read one record of the agent Registry, write containment histories in the audit trail and read them together with the sweeps, send to the sweep queue, and write its own log group and traces; nothing else. The sweeper's role can assume the sweep role of those cells, write its own partition of the audit trail and read both, take messages off the sweep queue, and write its own log group and traces; it holds no Registry action and cannot send. In a cell, the containment role can read, put and delete a Runtime's resource policy, stop a session, list endpoints and session log stream names, and read a Runtime's tags. It cannot invoke, update or delete a Runtime, read its configuration, read a log event or run a query (`tests/conformance/phase-29-portal-containment-and-inventory.test.ts`). Contain and release each have a request budget of their own (100 requests per second), so traffic on the portal's other routes cannot throttle them.

What containment does not do and does not close is listed under "Known limits".

## Hand-off to Amazon CloudWatch Omni

The portal does not repeat what Omni does. Where a cell names its Omni domain, the agent, fleet and health pages link to it in a new tab; Omni cannot be embedded in another page.

The portal also asks the Omni Context Graph which agents it observes in telemetry in the portal's own account, and compares them with the inventory. An agent that emits telemetry but is neither registered nor detected is listed as observed only.

- The read needs one IAM action on the portal's role, `cloudwatch:GetContextGraph`, pinned to the Omni Region. No Omni access grant is involved.
- An Omni space can be read only from its own account, so cells in other accounts are linked to but not read. Reading an organization's hub needs a reader role in the hub account (roadmap).
- An Omni domain sees the Region it lives in. When that differs from the cells' Region, the agents it observes there are not the cells' agents.
- What counts as observed in a time window is decided by Omni. The portal shows what the Context Graph returns for the window chosen.

## Removal

Release every contained agent first: deleting the portal does not lift a containment, and after the containment role is gone only the cell account itself can remove the statement (Sid `AgenticAIPortalContainment`) from a Runtime's resource policy.

Delete the stacks in reverse order: portal, then in each cell the containment, external reader, cost reader and fleet reader stacks, then the billing reader stack in the management account, then edge. The teardown script takes each of them by its stack name. The two Registries hold the system of record and are removed last and deliberately, if at all: the agent Registry when its records are no longer needed, and the discovery Registry after turning auto-detection off and deleting its records (see "Organization-wide inventory"). The teardown script refuses both by name. Use `scripts/agent_factory_portal_teardown.py` for the portal stack: its access-log bucket keeps receiving log deliveries for a while after the stack has emptied it, so a plain stack delete can fail on that bucket, and the log groups of the stack's provider functions are not stack resources. The script captures what the stack owns before deleting, retries after emptying exactly those buckets, and removes exactly those log groups. It also finishes a stack left in DELETE_FAILED by an event source mapping that is in fact gone, which happens under an execution role whose `portal` document was rendered before it allowed the read of a deleted mapping.

```bash
python3 scripts/agent_factory_portal_teardown.py --stack-name AgenticAI-AgentFactoryPortal-<env> \
  --expected-account <PLATFORM_ACCOUNT> --region <REGION>            # prints the plan
python3 scripts/agent_factory_portal_teardown.py ... --execute        # after reviewing it
```

`scripts/residue_inventory.py --global` lists what remains, including the distribution, the web ACL and its IP sets, a secret of the portal that was left behind, and the Amazon EventBridge rules of the blueprint, so that a collector's schedule that was left behind shows.

- A production approval that waits in a pipeline is not answered by removing the portal. Answer it in the AWS CodePipeline console.
- The cost snapshot table and the table of the Registry cache are deleted with the portal stack in every environment. The audit trail, which holds the release decisions and the proposals beside the registration and containment histories, is kept on deletion in `prod`, or as `agenticai/portalRetainData` says.
- The origin secrets are stack resources and are deleted with the portal stack. They are not kept for a recovery window, so their names are free for a redeployment.
- An alarm topic deployed from the example is a stack of its own. Deploy the portal stage without `agenticai/portalAlarmTopicArn` first, then delete the topic's stack: a topic deleted while the alarms still name it leaves them without a working action.
- A SAML application that was created for the portal in IAM Identity Center is removed in its console, as it was created there. Its assignments can be removed through the API.
- The tenant-tag guard is detached by deploying the `management` stage without the account in `agenticai/tenantTagGuardAccountIds`. Where that stage runs through the scoped execution role, take the account out of the role's document after the deployment, not before.

Changing the allow list updates the web ACL in place. The edge stack and the portal stack must not be replaced in one step: a web ACL cannot be deleted while a distribution uses it.

## Known limits

Everything this release leaves open, in one place, by area. What has not been proven on a live deployment is listed separately, under "Support envelope".

### Limits of the request path

- **The web ACL takes tens of seconds to begin limiting a flood.** It rechecks rates at intervals. Measured: 43.5 seconds at 10 requests a second on the build of commit `dc8da49` and 46.4 seconds on `4b082b8`; 18.2 seconds at 50 a second on `4b082b8`. Until then the route budgets and the functions' reserved concurrency are the bound, and the read budget is shared: one signed-in person who floods the read routes can make other people's reads fail in that time. At 50 a second the shared read budget refused 11 of a second person's 90 reads, all of them in those first seconds. Contain and release have budgets of their own and were not affected.
- **People behind one source address share a limit**, 900 API requests in 60 seconds by default. A flood from that address counts against it until the per-person rule has taken over, so the other people behind it can be limited for about a minute. This case was not measured: the measurement at 50 a second sent the second person's reads from another address. A large office behind one address can also reach the limit with nobody misbehaving; raise `agenticai/portalApiSourceRateLimit` for it, below 1,500.
- **The web ACL cannot check a caller key.** A request that carries a person's key counts against that person, whoever sends it and whether or not it carries a token. What protects a person is that nobody else is given their key. Someone who does come by it can keep that person over the limit for as long as they keep sending and the person's page keeps using that key. A key is renewed only by a rotation of the origin secret.
- **Who can work out a caller key.** Whoever reads the generation of the origin secret a key was made with can work out that key for a subject id they know, and the portal shows subject ids to signed-in people. The stack lets two roles read the secrets. The secrets carry no resource policy, so any other principal of the Platform account whose own policy allows reading them can read them too. The generation CloudFront sends can also be read from the distribution's configuration, which read-only policies grant. Keys are made with the next generation, which is in its secret only. After a rotation that generation is the one CloudFront sends: a key handed out before the rotation and still in use, in a page that was not loaded again, can then be worked out by whoever reads the distribution's configuration.
- **One person can hold up to four accepted keys.** The authorizer accepts a key made with any generation it holds. Someone who kept the keys of the last two rotations has three, and a fourth can be accepted for the minute or so of a rotation. That is up to four times the per-person limit. The limit per source address and the route budgets still apply. This is accepted as bounded.
- **The profile read is not limited per person.** A request for it carries no caller key yet. It is limited per source address and by a route budget of its own. A signed-in person who sends from two or more addresses can delay other people's profile read, which happens when they open the portal. Sessions that are already open keep working.
- **A rotation is a step of exactly one.** A larger step refuses API requests while the update runs, and synthesis cannot see the deployed generation to stop it. A stack that was deployed from an earlier commit of this work, while it kept three generations of the secret, takes the fourth in a deployment of its own, with the generation unchanged, before it rotates. Otherwise a key handed out during that first rotation can be refused for up to a minute.
- **What can still be refused around a rotation.** If the authorizer could not read the generation it makes keys with when it started, it tries once more and otherwise makes the key with the generation after it; while a rotation is under way, an authorizer of the configuration before it refuses such a key. With neither of the two read, the key is made with the generation CloudFront sends. Separately, an authorizer of the earlier configuration that starts while a rotation runs can no longer read the oldest generation, and answers a key made with it (handed out two rotations earlier, in a page never loaded again) with an error for up to a minute. Both follow from the template and the code and were not measured.
- **The gateway keeps a wrong answer for a minute.** An authorizer that has never managed to read the secret or the issuer's signing keys, that is throttled, or that times out answers with an error, and the gateway keeps that answer for that caller's header values for up to 60 seconds. A refusal is kept as long: a caller key that was refused stays refused for the same token and key until a minute has passed.
- **A burst of new header values can use up the authorizer function for about a second.** A request with a header value the gateway has not seen makes it ask the authorizer function. 600 requests in six seconds at the API's own endpoint, each with another origin header, found few execution environments of that function warm on the build of commit `dc8da49`: 29 new ones started, each taking about 1.1 seconds to start (1.37 at most), the function's reserved concurrency of 50 was reached, and AWS Lambda throttled 141 invocations in that second, which the gateway answered 503. The other 459 were refused 403. None of the 600 was served and none used a route budget, and 21 of 21 requests through the distribution were served meanwhile. On `4b082b8` the same burst was refused 403 all 600 times. What a signed-in person whose authorizer answer had to be made in that second would have been answered was not measured. The reserved concurrency of 50 is a judgement, not a measurement.
- **A token is accepted until it expires**, by the authorizer and by the functions alike: up to an hour after its user is disabled. The access log names the subject.
- **The API's own endpoint stays on the internet.** It refuses every request without the origin secret, and such a refusal uses no route budget. There is no deployment variant without a public endpoint.
- **Invoking a function directly.** A principal of the Platform account that may invoke one of the portal's functions goes around the gateway: its request budgets, and the authorizer's checks of the origin and of the caller key. It still needs a token the issuer signed for a person with a portal role, and gets what that person gets. Treat that permission as a protected authority of the Platform account.
- **The body rule is lifted for every API path**, not only for the routes that can carry a registration.
- **The managed rule groups inspect API requests too.** Only the rule on the size of a body is lifted for API paths. A legitimate request that another managed rule matches is blocked with the web ACL's 403, which the web application words as a block by the portal's firewall.
- **The API access log no longer holds the viewer's address.** It holds the distribution's. The viewer's address is in the web ACL log and in the distribution's own log.
- **A read that gets no answer from the API within 30 seconds** is sent again by the distribution. A write never is.
- **Not built:** an automatic rotation of the origin secret, a resource policy on the secrets, a lower limit for the write routes, blocking faster than the web ACL's own detection, bot control, a tighter Content Security Policy for connections, and the viewer's address in the API access log.
- **Another web ACL of the blueprint still samples requests.** The Tool Gateway fronting in `packages/agentcore-gateway` keeps request sampling on, on a web ACL that also sees bearer tokens. It is not part of the portal and is unchanged by this work.
- **A locally served web build** reaches a deployed API only through the development server's forwarding (`AFP_DEV_API_TARGET=<portal URL>`). That path has not been tried against a deployment.

### Limits of sign-in

- **Microsoft Entra ID is not validated live**, by a decision of the blueprint's owner. It is covered by unit and conformance tests, token verification inside the functions included. Its `groups` claim holds object ids unless the tenant emits names, so the owner-group match of "my agents" works there only when registrations record owner groups the same way.
- **Workforce sign-in over SAML was validated with AWS IAM Identity Center only**, on a second environment, on the builds of commits `4b082b8` and `dc8da49`. Not run: another SAML provider, contain and release by federated responders, turning the option off again, a person in more than two groups, a map key named after Amazon Cognito's own group, and group values with spaces or punctuation, whose decoding rests on unit tests.
- **A federated user whose groups are longer than 2,048 characters cannot sign in.** That is 53 group ids of 36 characters. The list is never cut. This limit is from the service documentation and was not provoked.
- **A group change at the identity provider reaches the portal at the person's next sign-in.** An open session keeps its role for up to 8 hours, and a token that was already issued is accepted until it expires, up to an hour. "Sign-in options" says what an operator does to take a role away sooner, and what of that was not measured.
- **Sign out does not end the IAM Identity Center session**, and the sign-in page does not say so.
- **A user pool group whose name begins with the user pool's id and an underscore is nobody's group.** That is how the API keeps Amazon Cognito's own group of an identity provider out of a person's groups. A user pool group that an administrator named that way by hand is left out as well. A directory group of that name arrives in the SAML attribute and still counts.
- **A federated person is shown group ids, not names**, in the profile menu. IAM Identity Center sends ids, and nothing the web application can read holds their names.
- **Turning SAML on or off signs everyone out.**
- **The two-person rule counts token subjects**, so it is as strong as the identity provider's guarantee of one subject per person. With workforce sign-in the subject belongs to the profile of an IAM Identity Center user name.
- **A session that can no longer be renewed** while its token is still valid ends on the sentence "Your session could not be verified", not on the sign-in page. Sign out leads there.

### Limits of the read scope

- **Scoping is by tenant only.** There is no scoping of fields by role: a `finops` reader reads policy text, traces and whether an agent is contained, for the fleet. There is no directory of other tenants' agents and no count of what a scoped caller is not shown. The governance catalog (tools, models, Guardrail profiles) is the same for everyone.
- **A registration can hide a Runtime from its own tenant.** A record of one tenant that names a Runtime in another tenant's cell makes that agent readable only to someone who holds both tenants. The registrar and the approver refuse such a record; a record written into the Registry by other means has this effect. The fleet-reading roles still read the agent.
- **In a shared account the reader must be able to read tags.** If it cannot, every Runtime and Tool Gateway there reads as untagged for good, and only callers who hold every tenant of the account, and the fleet-reading roles, read them. This is not announced.
- **When the reader of a shared account fails**, an agent registered there is not shown to a caller who holds only the tenant the registration claims, for as long as the cached inventory lasts. That caller is told so, and the registration stays readable.
- **The time to answer can differ** between an item the caller may not read and an id that does not exist. No content is returned either way.
- **A record name is unique across tenants.** Creating a registration under a name that another tenant's record carries is refused with "already exists", which tells the caller that the name is taken.
- **The tenant map is a read authority** as well as an action authority. A wrong entry discloses or hides data. Keep it under the same custody as the rest of the deployment context.
- **Not measured:** the cost of the filter on a large fleet. It runs for each request.

### Limits of incident containment

- **Enforcement is not instant.** A contain is in force within about 90 seconds and a release within about 5 minutes; the measured figures are under "Incident containment".
- **The policy change is not atomic.** The service offers no conditional write for a resource policy. If another tool rewrites the same policy at the same moment, the read-back fails and the action reports that it could not be verified. A write that fails in a way that may still have been applied is recorded as unknown, so that the person who asked is on record and cannot release it alone.
- **It covers the Runtime.** An agent's Gateway, Memory and identities are not touched. Revoking a tool grant or a credential is a pipeline change.
- **Sessions the portal cannot find.** A Runtime that writes no output has no session the portal can find; invocation is still denied, including on a session that is still running, but work already in progress inside such a session is not interrupted. A contain and each sweep look for the sessions of the last eight hours, which is the longest a session lives on a Runtime that runs on microVMs. AWS documents up to 14 days for a Runtime that uses a capacity provider; a session there that is older than eight hours is not found.
- **The reach of one sweep is derived, not run.** One sweep went through 2,201 sessions in about 112 seconds, which is about 51 milliseconds a session, the same for a live session and for one that had ended (the build of commit `4b082b8`). At that rate the 15 minutes a sweep has reach about 17,000 sessions. A Runtime with many thousands of ended sessions in the eight-hour window was not run, and what the view says for a Runtime with more sessions than one sweep reaches has not been observed.
- **How the stop of 2,200 sessions was shown.** By the Runtime's own usage figure from the service, which fell back within about two and a half minutes of the contain, and by the sweeps' own counts. Not by which process a session reached afterwards: the validation agent answered with two boot ids across 2,200 sessions, so that id does not tell a stopped session from a kept one.
- **What the permission boundary does not close.** IAM cannot restrict the content of a resource policy, so the permission that writes the deny statement could write any statement: whoever controls the containment function controls the invocation policy of every Runtime in the cells that opted in. The sweeper is no longer among them: neither its role nor the role it assumes in a cell can write a policy. Treat the portal's functions, their code and their roles as protected authorities of the Platform account. Alarm in each cell on a `PutResourcePolicy` or `DeleteResourcePolicy` on a Runtime by a role other than `AgenticAI-PortalContainmentTarget-<env>`, and on a `PutResourcePolicy` by that role whose statement is not the portal's. Each function uses its own role session name in a cell's CloudTrail: `portal-reader`, `portal-containment`, `portal-sweeper` and, with the further opt-ins, `portal-cost` and `portal-proposals`.
- **What the sweeper can still falsify.** Whoever controls the sweeper's code can write a false sweep entry, and with it a false quiet time on the view. It can change neither who holds a containment nor a policy.
- **Who can still make a sweep disappear, or start one.** A principal that may change the sweep queue itself (its attributes, its policy, or the queue's existence: an administrator of the Platform account, or the role that deploys the portal) can make waiting sweeps disappear, as it can remove the sweeper; that is why those are protected authorities. A principal of the Platform account that may invoke Lambda functions can start the sweeper directly; it treats that event as it treats a queue message. The queue's own policy does not refuse the containment function's role a receive: that role's own policy does, by holding the send alone. A receive permission added to that role later would not be refused by the queue.
- **Who can lift a containment in the cell.** A principal of a cell account that may write a Runtime's resource policy can remove the portal's statement. The portal then reports the agent as not contained.
- **The audit partitions separate in one direction.** The sweeper cannot write where the holder of a containment is decided. The containment function's role can still write an entry that reads as a sweep into the Runtime's own partition, because IAM can condition a write on the partition and not on what an entry says. That role gains no authority by it: such an entry never changes who holds a containment and never stops a scheduled sweep. For a containment that began before the sweeper's first entry for that Runtime, it can show a false count or a false quiet time on the view.
- **A cell that has not deployed the sweeper's role** can be contained and released, and every background sweep there fails on record (see "Upgrading").
- **Other tenants' sweeps can wait.** A tenant with many contained Runtimes and very many sessions can delay the sweeps of others. The backlog alarm reports it once the oldest sweep has waited an hour: in the live run on the build of commit `4b082b8` its notification arrived 3,922 seconds after the contain. Without `agenticai/portalAlarmTopicArn` both alarms record their state and nobody is told.
- **The spans option exposes span content.** A role that can run a Logs Insights query on the spans log group can read prompts and tool output, not only session ids.
- **The reasons of the containment view rest on unit tests.** None of the seven states behind them could be staged in the validation accounts. The live checks saw the signal empty after a clean contain; after a contain that its limits cut, the view of three of three sweeps done with no repeat offered; and the page showing a reason that the check put into the answer. The sentence "the result of the contain is not on record" is also shown for a contain that failed after its statement may have been written; the remedy it offers is the right one.
- **Covered by unit tests only:** the rule for a repeated contain after its sweeps have run, the limits on reloads of the inventory, the bound of 2,000 entries on what a release reads, and the 48-hour limit on signing keys.
- **A sweep in flight during the upgrade to this release** can run once more, and leaves one more entry.
- **The scoped execution role** of the portal stage can read every event source mapping of the account and Region and tag any of them. The read cannot be scoped: for a mapping that no longer exists AWS Lambda authorizes it against every resource, and without it the deletion of the stack fails.

### Limits of the tenant-tag guard and of shared accounts

"Accounts shared by several tenants" under "Deploy" has the statements of the guard and, under "What the guard does not close", the full wording. In short:

- **The guard was attached once, for 37 minutes 6 seconds, to one account.** Its statements were measured four times on 2026-11-30, each time as the identity policy of probe roles. The first, the second and the fourth measurement each found something, and the statements were corrected after each. The fourth went on to measure the set this guide shows, ten statements of 3,773 characters as one policy, and every request of it was answered as the statements intend. On 2026-12-01 that set stood as a service control policy on one shared account in `eu-west-1`: inside the policy none of 175 steps differed from the statements, every refusal named the policy, a deployment through AWS CloudFormation passed, and a portal of the build of commit `a946825` reported the account as verified and, after the detachment, as not found again. Not proven: any other Region; how soon a new session is bound after an attachment; an attachment that stays, in an account with real tenant deployments; an attachment through the `management` stage itself; and a harness and IAM users beyond the cases that were sent. The stack that attached the policy was the validation's own, not the `management` stage, which attaches the same ten statements and also sets a description on the policy. Before a guard is attached to an account, check there that each role that deploys still creates a Runtime and a Gateway with the tag and, where a stage creates one, a Runtime endpoint. Three things are to be known first, and each has its line below: a change of the tag is seen late, a session that is in use follows a change of the policy late, and AWS CloudTrail does not name the policy.
- **The tenant tag has one spelling.** A tag request on any AgentCore resource of a guarded account, and the create of a Runtime, a harness or a Gateway, is refused when it names the tag under another spelling, such as `Tenant-Id`, alone or beside `tenant-id`, whoever sends it. That closes what the second measurement found: a tenant principal that named another tenant under `tenant-id` and its own tenant under another spelling was allowed, and the resource then carried the other tenant under the key the portal reads.
- **A key that only looks like another spelling is refused beside the tenant tag.** A key of nine characters with the hyphen in the seventh place that reads like `tenant-id` up to a letter in upper case, such as `Target-Id`, cannot be set in the same request as `tenant-id`. In lower case it passes, and so does `Target-Id` in a request of its own.
- **A Runtime endpoint with the tenant tag is created for the tenant its Runtime names.** A principal without a tenant tag creates it with the tenant its Runtime names, or with any tenant on a Runtime that names none; a tenant principal creates it with its own tenant, on a Runtime that names its tenant or none. Any other endpoint with the tag is refused. That closes the second thing the second measurement found, which refused the endpoint of the blueprint's `runtime-router` stage to a deployment role without a tenant tag. Measured on the service's own call and through AWS CloudFormation.
- **A session tagged from outside the account passes as the tenant it names.** No service control policy can refuse it. Such a session can remove that tenant's tag from a Runtime and create for that tenant; it cannot take a Runtime over. A resource control policy on session tagging could close it and is not part of the guard.
- **A principal without a tenant tag is trusted.** A shared deployment role without a tenant tag, such as a CloudFormation execution role that several tenants deploy through, creates for whatever tenant a stack names. Only a deployment role of its own, tagged with its tenant, keeps a tenant from creating for another.
- **A change of the tag is seen late, and for longer than two minutes.** After a `tenant-id` tag is set or removed, the authorization of a tag request can still answer for the tag as it was. The last such answer came 292.6 seconds after a tenant had been assigned, with the guard attached; in the fourth measurement it was 244.5 seconds. Neither is a bound. No way to take a Runtime over through it was found. After a change of the tag, leave five minutes and then ask until the answers agree.
- **A tenant principal removes no tenant tag where authorization sees none.** That closes what the fourth measurement found: in the minutes after a tenant was assigned to a Runtime or Gateway that named none, a principal of another tenant removed the new tag with a request that no statement named. With the removal named in the sixth statement, 767 such requests in seven series were refused. What it costs: a removal where there is no tenant tag is refused, alone or among other keys, and for those minutes the resource's own tenant is refused as well when it sets its own value again or removes the tag. A principal without a tenant tag is not bound by that statement.
- **A change of the policy is seen late as well.** With identity policies, a session that was made four seconds after the statements on a role were changed was not answered for the new statements twenty times in a row within five minutes. With the guard attached and detached as a service control policy, a session that was already in use kept its earlier answer from Amazon Bedrock AgentCore for 300 seconds from its first request, while a new session, and AWS IAM, had the new answer within seconds. So a session in use is not bound for up to five minutes after an attachment, and stays bound for up to five minutes after a detachment. When the guard is attached, detached or changed, a check that passes for one session does not show that the policy binds another.
- **AWS CloudTrail does not name the policy.** It records a request to Amazon Bedrock AgentCore that the guard refused as `AccessDenied` with no message. A watch for refusals by the guard must not look for the policy's name.
- **The first and the third statement read the tenant a resource carries through a policy variable.** They stand on every Runtime and Gateway and leave out a tag request whose `tenant-id` is the one the resource carries (`${aws:ResourceTag/tenant-id}`). That is what lets the tags of a create pass, of a Runtime, of a Gateway and of a Runtime endpoint, because the service sends the tag a create asks for as the resource's own. IAM was measured to put the resource's tag in the place of the variable.
- **A principal without a tenant tag cannot change or remove a tag that is there**, an administrator included. It may send again the value a Runtime or Gateway already has, which changes nothing; right after a tenant removed its tag, it can therefore put the same value back at once. AWS CloudFormation does not send an unchanged tenant tag again: when a stack tag was added, the handlers of a Runtime, of a Gateway and of a Runtime endpoint sent a tag request with the new key only, and when a property changed they sent none.
- **A second spelling that a resource already carries is outside the guard.** No request that the guard binds puts a second spelling on a Runtime or Gateway. One that carries both from before the guard can be given the tenant that the other spelling names, by a principal of that tenant and by a principal without a tenant tag: IAM reads the resource's tenant from the spelling that is not `tenant-id`. Remove a second spelling from every Runtime and Gateway of an account before a guard is attached there. The portal takes a Runtime or Gateway whose tags hold the key in more than one spelling for one that names no tenant. That rule is in the builds from commit `a946825` on and rests on unit tests; a portal built from commit `dc8da49` reads the key as it is spelled.
- **A resource's own tenant can remove its tag.** The resource then names no tenant, and that tenant cannot put the tag back.
- **The statements about a principal's own tag constrain the value, not the target.** A tenant principal that may tag another tenant's role can give that role its own tenant.
- **A role that a tenant principal creates must carry that tenant's tag.** A stack that creates a role without it, for example through a custom resource, fails in a guarded account. `agenticai/tenantTagGuardProtectPrincipalTag=false` leaves those statements out, and the portal then reports the guard as not found.
- **The guard holds the tag of a Runtime and of a Tool Gateway.** A Runtime endpoint that exists is held by its own tags, as a Runtime is, and a tag request on it is authorized on its Runtime's ARN as well. Of a Memory and of a harness the guard holds the spelling only: who sets or removes the tag there is not held. A harness on which another tenant set its own tenant kept the tenant of its Runtime through an update of the harness. The guard does not hold the tag of a knowledge base, a bucket or a policy engine. The portal decides nothing from those today.
- **A tenant tag with an empty value is a tag that is there.** Measured: a principal without a tenant tag is refused when it assigns a tenant over it, and a tenant principal when it removes it. Its repair is for a principal the policy does not bind.
- **The statements name resources of the `aws` partition.** An organization in another partition needs them rendered for it; attached as rendered there, they are reported as not found.
- **Not measured:** a tag key other than `tenant-id`; how long at most a change of the tag can go unseen; a resource that already carries the tag in two spellings; the request that sets a tenant tag with an empty value; a Runtime in another account or Region; an IAM user as the principal; a session that an OIDC or SAML provider tags; and AWS CloudFormation under an execution role that carries a tenant tag.
- **The policy has room for two more statements of the size of its largest.** It is 3,773 of the 5,120 characters a service control policy holds, and its largest statement is 484. The `management` stage renders it for `tenant-id` only. Rendered for another tag key by the module, the fifth statement grows with the key, and a key of nothing but letters fits up to 27 characters.
- **The portal's report needs AWS Organizations reads**, which AWS Organizations serves only to the management account and to a delegated administrator. Elsewhere, and for an account of another organization, the state is not checked.
- **The readers of a shared account are one role for all its tenants.** Neither optional grant can be held to one tenant's findings or stores. What a tenant's reader is shown of them is decided in the API. A data store that an agent's role names in its own policy is read and shown whichever tenant's store it is: the store's own tenant tag is not checked.

### Limits of the security posture view

- **One Region's detector.** Amazon GuardDuty is read in the cell's Region. A finding about a Runtime's role whose credentials were used in another Region is in that Region's detector and is not shown. The tab says so.
- **Not listed:** findings of GuardDuty custom detection rules, findings of Security Hub's newer findings API, Amazon Macie, and basic scan results of Amazon ECR. An image in another account or Region is not readable.
- **One bound stays shared between tenants:** the list of GuardDuty attack sequences is one list for the account, because the service cannot be asked for them by role.
- **No rule** for a service that is off, for AWS Config results, for a GuardDuty finding of low severity, or for a public network mode.
- **No time budget on the posture read.** The five services are read side by side inside the inventory load, bounded in requests and not in time beyond the SDK's own limits. A security service that hangs can hold an inventory load past the API's 29 seconds.
- **No aggregated view.** The portal does not read a delegated security administrator account. An agent in an account with no reader has posture "not readable".
- **Current state only.** No history or trend is kept, and the portal takes no action on a finding. A finding that is suppressed or archived in the service that owns it clears the portal's reason, so the risk level is as good as the hygiene of those services.
- **Whether the reads were asked for is what the portal's configuration says**, not what the cell did. A cell whose reader was deployed without the grant answers "not readable" on every service.

### Limits of the data-access view

- **An upper bound, read from Allow statements.** Not evaluated: Deny statements, conditions, permissions boundaries, organization policies, the resource policies of the stores, session policies. A store that grants the role through its own policy is not listed. Data reached by a tool behind the Tool Gateway is reached with the tool's identity and is not listed. A store in another account or Region is listed and not read. Nothing inside a store is ever read.
- **Five kinds of store are recognised:** S3 buckets, knowledge bases, AgentCore Memory resources, DynamoDB tables and Secrets Manager secrets. Data the role reaches in any other kind of store is not listed. A role that can reach every table or every secret is shown as unbounded for that kind, and raises no finding.
- **A Memory named by a pattern is a limit, not a finding.** When a role names Memory resources by a family and the registration declares none, the tab says that nothing was concluded from the pattern, and the comparison reads as partial.
- **The findings are not part of the risk level** and are not columns of the export.
- **Of each guardrail the working draft is read**, which can differ from the version the Runtime applies. A guardrail in another account or Region is not read. A Runtime that uses the platform inference gateway is not attributed a guardrail of its own.
- **The reads are bounded:** 20 policies of a role and, of the stores they name, 25 buckets, 25 knowledge bases, 10 Memory resources and 5 guardrails, in the Runtime's own account and Region. What was not read is said, and nothing is concluded from it.
- **What is read of a role is kept for up to 15 minutes.**
- **An approver's view of the names needs the tenant map.** With `agenticai/portalReadScope=fleet` and no tenant map, an approver is sent no names of data stores, because that rule goes by the tenants the approver's groups hold.

### Limits of the policy views

- **Effective access per tool is one layer.** The role's identity policy, the Gateway's resource policy, service control policies, the resource policy of a tool's Lambda alias and the policy inside a tool's function are not evaluated. A policy that is not one of the permits the blueprint compiles makes the tools of its gateway "not known"; a policy stored in the service's own policy language is shown with its effect and is not analysed. For a gateway that authorizes with a token, access for one end user is not worked out beyond the groups a permit names. A target that does not list its tools gets no verdict.
- **The pre-promotion check reads counts that name no caller.** It covers the requests that were made in the window, and a person decides. It reads no span, so it shows no single decision. A gateway with more than 2,000 decision series of one metric is not read.
- **The decision metrics of an engine that only logs have not been observed.** The read assumes the dimensions known from an enforcing engine. If such an engine publishes its metrics another way, the check says "not readable" and names what it found; it does not answer clean.
- **Evidence documents made before this release** hold other policy hashes for a gateway with a policy stored in the service's own policy language, although no policy changed: the earlier release hashed an empty text for such a policy.

### Limits of the developer views

- **Golden-path adoption counts what registrations declare.** It is not verified against the repository or the deployed image, and an unsupported version neither raises a risk reason nor refuses a registration.
- **"My agents" is a filter over what the caller reads**, not an access rule, and holds at most 50 agents. A pipeline that AWS CodePipeline throttles or refuses is shown as not readable for that request.
- **No repository connection.** The portal opens no pull request, shows no pull request or check status, creates no repository from a golden path, and does not track an intake after its descriptor is downloaded. Nothing consumes the descriptor automatically.
- **The pre-filled link** is offered for one kind of repository host and depends on that host's new-file page. The download is the contract.

### Limits of billed cost

- **Nothing is attributed before the tags were activated.** AWS Cost Explorer attributes cost by a tag only from the tag's activation in the payer account on, unless a backfill is requested there. In the validation accounts the five tags were activated on 2026-11-29. At the final run on 2026-11-30, on the build of commit `dc8da49`, no cost carried a tag value yet: the whole cost of the account read as unallocated, and no agent showed a billed figure.
- **One attempt for each billed request.** The collector sends each request through a cost reader or the billing tag reader once, with no retry by the SDK, so that the bound of 16 requests an account and the stored count stay true. A request that fails is therefore the account's state until the next scheduled run, which is the retry.
- **A reading that was cut at its page limit gives no figure.** A reading follows at most 5 pages. When the reading by agent was cut, no row of that account is a figure, and every agent of that account says that its account could not be read. How many groups one page holds is not documented, so how many agents an account can have before a reading is cut is not known.
- **The figure of an agent is of its two tags, in the account of its Runtime.** What the agent uses in another account is not in it, and several Runtimes with the same two tags in one account show the same figure.
- **An answer can say that an account is shared.** A person who reads by tenant and is told that an agent's billed cost is not shown to them learns from it that the account holds another tenant.
- **The cost reader can read more than the collector asks for.** IAM cannot hold it to a tag, a service or a period, and in a management (payer) account it can read the cost of every account of the organization. The billing tag reader lists every cost allocation tag key of the organization.
- **Whoever may invoke the collector function starts a billed run.** Runs do not overlap, and nothing else limits how often it is run by hand.
- **The alarm reports a failed run, not a stale snapshot.** It returns to OK some minutes after a failure. No alarm says that no run has succeeded for twice the interval: the portal says that its snapshot is stale.
- **The collector's configuration has room for about eleven cells.** It is told about 330 characters for each cell of an account with a cost reader, AWS Lambda holds 4 KB of environment variables for a function, and synthesis does not check the size.
- **Only a monthly budget is shown with figures**, and only the budget of the blueprint's name. The portal lists no other budget of an account.
- **Not built:** a history beyond the previous month, the month to date and the last 30 days; a chart; cost in the agents list, on the fleet page or in "my agents"; an export of the cost tables; forecasts and anomaly detection; a customer managed key for the snapshot table; any change to a budget or to a cost allocation tag.
- **Not established:** whether a request to AWS Cost Explorer that is throttled or fails is billed, whether a request for the status of the tags is billed, which account's bill carries the collector's requests, and what AWS Cost Explorer answers in an account for which it was never enabled. The portal reports any refusal by AWS Cost Explorer as one state and names the three possible causes. An account that is answered for in another currency is shown as an error and is never added to dollars.

### Limits of release approval

- **What "deployed before" covers.** Deployment actions: what the pipeline service files under its category `Deploy`, without an AWS CloudFormation action that only makes a change set. Of those, the ones that succeeded before the approval began to wait and ran in the account of the Workstream's production cell.
- **What "deployed before" does not cover.** A build, test, invoke or compute action runs code of the pipeline's own, and what that code wrote is not in the pipeline service's record. In the blueprint's Workload pipeline those are the synth, the pipeline's update of itself, the gates, and the stage `Assets`, which publishes the release's files and images to the accounts the pipeline deploys to. So an empty list says that no deployment action of the execution succeeded in the production account before the approval, and no more. A sentence says that a deployment succeeded, not that it changed something: a deployment that found nothing to change succeeds as well.
- **It needs the Workstream's production cell in `agenticai/portalCells`.** Which account is production is taken from the cells of the agent's own Workstream. When deployments preceded the approval and no such cell is configured, the portal says nothing. A Workstream whose production and nonproduction cells share one account is told every deployment in that account.
- **A rejection takes nothing back**, and neither does an approval that nobody answers. In a Workstream with a Tool Gateway the production roles are deployed before the approval.
- **An approval answered in the AWS CodePipeline console is not in the portal's history.** The portal takes nothing from who may answer there.
- **The protected authority manifest does not hold an approval to a pipeline's controllers.** For a pipeline, the manifest of `packages/organizations` denies `codepipeline:PutApprovalResult`, and four more actions, on the pipeline's ARN. AWS CodePipeline authorizes those five against a stage or an action of the pipeline, so by the service's authorization reference and by the IAM policy simulator that gate does not bind them. Where a Workload pipeline is enrolled in a manifest, its approvals are therefore not held to its controllers by that document. This was found in this work and not changed: once the gate names the stages and actions, every console approver and the portal's release approver must be a controller of the pipeline, or the organization denies their answer. That needs a decision, and a live proof with an attached policy.
- **No alarm on an answer from outside the portal.** Nothing in the stack reports a `PutApprovalResult` by the release approver's role outside a portal request, or by another principal on the cells' pipelines.
- **A pause at a step the portal does not decide is read from the state of the pipeline alone.** The state does not say of which kind an action is. What tells a manual approval that waits from a build that runs is the approval token the state holds for it: the portal looks only at whether one is there, never at its value. So a pipeline whose executions run in parallel, whose state holds no such token, shows no pause. The time a step began to wait is shown only when the state gives one, which it usually does not, and no other request is made for it. At most 20 steps are listed, with a count of the rest. A step that was answered in the pipeline shows as answered once the read's cache has expired.
- **A pipeline with the managed runtime canary takes no approval through the portal.** With `agenticai/runtimeCanary` the canary step takes the production approval only when the IAM user that configuration names gave it, with the pointer to the release receipt as its summary, and it takes exactly one approval attempt of an execution (`docs/RUNTIME_CANARY.md`). The portal tells such a pipeline from its declaration: the stage `Prod` holds an action named `CanaryDeploy` whose environment variables name `CANARY_PIPELINE_EXECUTION_ID`. It refuses an approval of it (REL-05) and takes a rejection. A rejection is final for that execution, because a retry of the stage would be a second attempt: the release starts again as a new execution. The approval is given in the pipeline, by that user, with the receipt.
- **What the receipt rule does not cover.** The mark is the blueprint's: a pipeline that is not the blueprint's and asks for a receipt in a way of its own is not told, and its approval is offered like any other. The portal does not read who the approver is and does not say it. Where the declaration cannot be read or does not tell, no approval is taken of that pipeline, so a deployment whose roles lack `codepipeline:GetPipeline` takes no approval at all and says why. The declaration is not read for an approval that cannot be decided in the portal, so the sentence of that state names the AWS CodePipeline console and does not say who may approve there. That a real canary refuses an approval given through the portal rests on the blueprint's source as it was read, and was not run.
- **Not decidable in the portal:** the approval of a pipeline whose executions run in parallel, and two production approvals in progress at once.
- **An outcome that is not known is not settled later.** The person looks at the pipeline.
- **The release evidence can lag by the read's cache.** The state of a pipeline and the approved proposals of a Workstream are kept for 30 seconds. A proposal that was approved a moment ago can be missing from the evidence for that time, while the release approver, which reads when it is asked, already refuses its proposer. An answer given in the console shows after that time.
- **The proposer rule knows the proposals that were made through the portal**, for 30 days. It reads at most 2,000 entries: beyond that, or with an approval that names no proposer, no approval is taken and a rejection still is.
- **The history lists the newest 50 release decisions** of the agent's own Workstream, and says when there are more. It does not list those of the other Workstreams of a shared pipeline.
- **Not built:** a list of every approval that waits across the fleet; a notification that one waits; a configurable window for the proposer rule; and, inside the evidence, the differences between the nonproduction and the production gateway and the promotion check. The evidence names both as not included, so that it is the same document for every reader.

### Limits of change proposals

- **A Workstream takes 1,000 proposals in its lifetime.** The rule about proposals that wait counts over the Workstream's newest 1,000 and refuses beyond that, and nothing removes a proposal from the audit trail. So the 1,001st proposal of a Workstream is refused, for good. Ordinary use does not come near it. A person who holds the role and the tenant can use it up by making and withdrawing proposals, each on record under that person's name. Nothing in the portal lifts the limit afterwards.
- **A descriptor is applied by the person who operates the pipeline.** Nothing consumes it automatically, and the portal does not track whether it was merged or applied.
- **What cannot be proposed:** attaching or removing a policy engine, the principals a policy engine permits, a tool's own policy, and policy text.
- **The count of proposals that wait is not exact under simultaneous requests.** Two proposals made at the same moment can both pass, so a Workstream can for a time hold one more than ten. A decision is never affected.
- **Whoever controls a proposal function can record in its name.** The proposer function can record a proposal in another person's name, and the change approver function an approval of any proposal that waits. Neither changes anything that is deployed: an approval yields a descriptor, and counts for the proposer rule of release approval. Both roles are protected authorities.
- **The two functions can use every read of a cell's reader** where the cell let them in, the posture and the data-access grants included.
- **An approval whose outcome is not known counts for release approval.** It leaves an intent without a result, and the proposer rule counts it: the approval may have been taken.
- **The list is not the whole history.** Of each Workstream it holds the newest 100 proposals and every older one that still waits, 500 rows at most. There is no page of older settled proposals: one is opened by its address.
- **A Workstream with a long history costs more reads.** For a Workstream with more than 100 proposals, a new proposal and each read of the list read its newest 1,000.
- **A Workstream that leaves the cell configuration takes its proposals out of reach.** They answer 404 until its cells are configured again. The entries stay in the audit trail.
- **The hash of a descriptor is not a signature.** It is compared with the portal, never with the file alone.
- **A refusal for a state answers 403, like a refusal for the caller.** A tool that is not approved, a promotion check and the number of proposals that wait are refused with 403, as the role and the tenant are, and so is the evaluation gate of release approval. A client tells them apart by the rule's id at the end of the sentence, as the web application does.
- **Not built:** a pull request; the pipeline change that reads the two values from a file under source control; a limit on how many proposals one person makes over time, beyond the ten that wait and the route's budget; alarms and a dead-letter target for the decision functions, which are invoked synchronously.

### Limits of the web application

- **A tab that was open before an upgrade** asks for page files the upgrade removed. A page that tab had not opened yet then shows "This page could not be loaded" with "Reload the portal". The page area says the same when a page fails while it is drawn: it does not tell the two apart, and it does not reload by itself.
- **Every address that is not a file of the published bundle is answered with the web application.** So the address of a page can be reloaded, bookmarked and sent as a link, a proposal's included. A file is known by its extension: a bundle file whose name has none is not served, and synthesis names such files in a note. An address that ends in an extension the bundle does not hold, such as `/.env`, is answered with the application's page and status 200, not with an error.
- **A refused session on one route.** When the API refuses a session on a route other than the profile read, the sentence is on each affected card of the page and Sign out is in the profile menu. A deployment in that state is a faulty one. The page that showed the sentence does not reload again for a later refusal; the next page load starts over.
- **A stuck caller key costs profile reads.** If the gateway refuses the key it has just handed out, every refused request causes one read of the profile. The per-address limit counts them.
- **After a repeated contain that was answered at once**, the line about the background sweeps disappears from the card when the read after it fails, until a read succeeds.
- **Account ids are masked by a rule on twelve digits.** Identifiers and image addresses are shown through rules of their own; a twelve-digit run inside an identifier that is quoted in a sentence can still be masked. The value of a cost allocation tag on the Cost page is not masked: a tenant, an application or a cost centre of twelve digits is shown as the tag holds it.
- **Against an API of an earlier release**, which sends no signal on the containment view, the page offers "Stop remaining sessions" only for a containment that the API marks as partial and not quiet, and otherwise says that it cannot tell.
- **The hold after a release decision is two minutes, by the browser's clock.** It only decides what the page offers. Should a read still list the approval after that time although it was answered, a second answer is refused by the pipeline and the page reads again. How long the pipeline service takes to show an answer was not measured.
- **The proposal form judges by what the profile and the Tool Gateways say.** With a profile that does not name the tenants a person acts for, the form narrows nothing, and the API's 404 is then worded as about the Workstream.
- **The download on a proposal's page is written by the page**, from the proposal it read and in the form the API's download route serves. That the two files are equal byte for byte for every document was not tested.
- **Registrations, lifecycle actions and containment head every 403 as a matter of authority**, also one that the gateway or the web ACL sent without a sentence of the API. Their own rules answer 403 only for who asks.
- **The profile menu is narrow in the collapsed sidebar.** An address breaks at every character there. Open the sidebar to read it.
- **Smaller wording gaps.** A card that shows a failure's cause alone can end without a full stop. A non-empty list of data-access findings does not say beside it that the comparison was partial; the list of what was left out is on the page below. The three reasons the guard can be "not found" for are worded with one sentence. After the sign-in redirect is loaded a second time, the portal opens at its start page and not at the page that was asked for. Within the hold after an action, the state card cannot tell a late read of the earlier state from a reversal by another person; it labels the state as the one the action verified.

### Limits of deployment and operation

- **The upgrade to this release interrupts the web application** while the portal stack updates. How long was not recorded.
- **The account needs room for reserved concurrency:** 70 concurrent executions read-only, 80 with governed actions, 105 with containment, and then 2 more with release approval, 4 with change proposals and 1 with billed cost, which is 112 with everything on, beside the 100 that AWS Lambda keeps unreserved.
- **The upgrade adds a custom attribute to an existing user pool**, in place. Amazon Cognito does not remove a custom attribute, so a rollback leaves it there, unused.
- **The portal API and the tenant-tag guard are of one commit.** A portal of an earlier build reports an account that carries a newer guard as not found, and the reverse.
- **The `portal` execution document is nearly full** (6,108 of the 6,144 characters a managed policy holds). What the portal stage needs beyond it goes into `portal-extension` (2,460 characters). That document holds no permission to update a secret in place: a release that changed the description of a kept secret would need the action added, and its update would fail without it. This was not tried.
- **The read function's role may query the whole audit table.** Its statement holds no condition on the partition, while the role of every action function is held to its own partitions. With release approval and change proposals the read function reads those histories under the same statement.
- **The live checks of what a role may write are IAM's own evaluation.** For the release approver and for the two proposal functions the live modules ask IAM to evaluate the deployed role's policies. A write that the service refuses under such a role was not made: no person holds those roles.

## Support envelope

The portal follows the blueprint's rule: the support claim stops at the tested boundary. The validated Region and identity options are recorded in README section 15 once the live evidence for a release exists; a different Region or identity source is a new validation target. What was run, with its figures, is recorded in `docs/evidence/`:

| Record | What it holds |
| --- | --- |
| `agent-factory-portal-read-only-milestone.md` | The read-only portal, and governed registration and approval |
| `agent-factory-portal-inventory-and-containment.md` | Organization-wide inventory, incident containment with background sweeps, the hand-off to Amazon CloudWatch Omni, the external inventory reader, life after approval, and the items that record left open |
| `agent-factory-portal-open-items.md` | Those open items, the three opt-ins of this release, the final gate, the regression on the build of commit `a946825`, and the gate on the build that is published: every run with its date, its commit and its figures, what the runs found, and what is still not validated |

**Which build was validated.** The build this guide describes is the one made from commit `b54004e` of this repository. Its validation has three parts, on three builds. The final gate ran on the build of commit `dc8da49`: both application bundles were built from a clean checkout of that commit, and the deployed portal was updated to it through the scoped execution role. The build of commit `a946825` adds three things to that build: the statements of the tenant-tag guard as this guide shows them, the rule of the portal API that a Runtime or Tool Gateway whose tags hold the `tenant-id` key in more than one spelling names no tenant, and the reworded note of the fleet page on shared accounts. It was deployed over the build of `dc8da49` on 2026-12-01, from a clean checkout and through the scoped execution role, and the regression was repeated on it. The build of commit `b54004e` adds to it what the branch gained until 2026-12-05: the removal of twelve results of a code analysis, the report of a pause at a step the portal does not decide, the refusal of an approval that a pipeline takes only with a release receipt (REL-05), the fixes of a review of release approval, and further attempts of a status change that the registry answers with a conflict. It was deployed on 2026-12-05, from a clean checkout and through the scoped execution role, and the gate was run on it. Every line below names the commit whose build the run was made on. A run that was not repeated on `b54004e` is named as such, and it stands for `b54004e` only as far as the code it exercises did not change between the two commits: the groups below say what changed and what did not. A deployment made from a later commit is the validated build only as far as the portal's sources are unchanged since: from the blueprint's root, `git diff --stat b54004e HEAD -- apps/agent-factory-portal packages/agent-factory-portal packages/organizations/src apps/platform-account apps/workload-account pipelines/bootstrap` lists what changed. A README, a contract file or the list of IAM actions beside the sources is part of no bundle, so a change of such a file alone leaves the build as it was. The same holds for a change of comments alone. Commit `62b3fe2`, the next after `a946825`, was such a change: under those paths it changed six documents beside the API and the web application and the header comment of the module that renders the tenant-tag guard, and no line of code. The API and web bundles built from a clean checkout of it were byte for byte those of `a946825`.

The validation environment: one Region, three accounts (the organization's management account, a Platform account that also hosts a cell, and one Workstream cell account in another organization), every stage deployed by operators (the two Registry stages with operator credentials, the others through the scoped CloudFormation execution roles), Amazon Cognito sign-in for local users with TOTP and, on a second environment, workforce sign-in over SAML. The security services and the cost allocation tags were enabled in the validation accounts by their owner for this validation: the portal enables neither.

### Validated live

**On the build of commit `b54004e`**, on 2026-12-05: the gate. The build was deployed from a clean checkout, through the scoped execution role, and the live modules, the browser flows and the check of the two sweep alarms of the final gate ran again on it, with release approval in two runs against a fixture pipeline that pauses before its stage `Prod`. The same gate was first run that day on the build of commit `061831e`, which is one commit earlier: there the registry answered one approval of a record with a conflict, three of the earlier checks failed on it, and the check of the two sweep alarms was not run. From commit `b54004e` on such a status change is sent again, within bounds; "Not validated live" says what of that has run. What each check holds is said in the group of the final gate, below; the record of the gate gives its counts, what was skipped and why.

- The request path, with the flood checks: the edge module passed 10 of 10. One person who sent 10 reads a second for 120 seconds was first limited by the web ACL after 44.5 seconds, with 445 requests served and 755 answered 429, and a second person beside them was served 120 of 120. Of 400 requests under a caller key that nobody was handed, each was refused 403 at the gateway. Of 600 requests at the API's own endpoint, each was refused 403, and 21 of 21 requests through the distribution were served meanwhile.
- The earlier checks of the read-only portal, governed registration and approval, the inventory, tenant-scoped reads, lifecycle and containment, through the distribution and with the caller key: 88 passed, 2 skipped. None of their status changes met a conflict.
- Security posture, data access, effective access per tool, the golden-path catalog and "my agents", and the report on a shared account, which carried no guard and was reported as not found: 22 passed, 3 skipped.
- Billed cost, with one run of the collector and the comparison with AWS Cost Explorer: 8 of 8.
- Release approval at a pause, against the fixture pipeline with one more manual approval, in a stage before `Prod`: 12 passed, 1 skipped. An execution stopped at that step. The portal reported the pause with its stage and its action, as the pipeline names them, to every person who reads the agent, and offered nothing for the step. While the pipeline was paused, an approval and a rejection were each refused with the sentence that names the pause, and both refusals are on record. After the step was answered in the pipeline, with operator credentials, the portal showed the production approval of that execution as waiting, and the checks of the final gate followed on it. As IAM evaluates the deployed role, the release approver may answer the production approval and may not answer the step before `Prod`.
- Release approval with the mark of a release receipt, against the same fixture with an action `CanaryDeploy` behind the approval of `Prod`, of a build project that does not exist: 10 passed, 3 skipped. The three people who may decide were told that a rejection is open to them, and none was offered the approval. An approval was refused to each of them, 403 with the sentence of REL-05, and the approval still waited afterwards. A rejection was taken. The marker action did not run, and the marker was taken out of the fixture after the run.
- Change proposals: 8 passed, 1 skipped.
- In a browser, on the deployed site: the lifecycle flow 19 of 19, the containment flow 25 of 25, the state card, the profile gate and the download sentences 100 of 100, and looks at the earlier screens (35 of 35), at the posture, data-access, policy and developer screens (24 of 24) and at the cost, release approval and proposals screens (15 of 15). The containment flow and the flow of 100 checks went wrong in the gate, on a host that was overloaded while they ran, and passed with these counts when they were run again the same day, on the same build and with the same scripts. The look at the release approval screen ran while nothing waited: the panel with a pause, or with the sentence of REL-05, was not seen in a browser.
- Last in the gate, once the sweep queue and its dead-letter queue were empty: both sweep alarms notified the topic when set to ALARM by hand, and returned to OK by themselves.

What the two release runs reach: a fixture, one pause at one step, and a marker action. The fixture deploys nothing and holds no canary. The runs show what the portal reads and answers for a pipeline that pauses and for one that declares the mark. They show no Workload pipeline of the blueprint, none of its manual approvals that the portal does not decide, and no canary.

Between `a946825` and `b54004e` these sources changed, and no other: in the portal API, release approval in its read and in its function, the four modules through which the approver function changes the status of a registry record, the gateway authorizer module in what its log lines call a generation of the origin secret and in the names of two constants, and how the version of a record is read; in the web application, the release approval panel and its view, the types of the API client, two paragraphs of the page's own documentation, comments, and one development dependency in the lock file; in `packages/agent-factory-portal`, one more read of the pipelines the cells name (`codepipeline:GetPipeline`) for the read role and for the release approver's role, and how the web construct reads the onboarding configuration; in `packages/organizations`, the header comment of the module that renders the tenant-tag guard; in `pipelines/bootstrap`, two identifiers of the renderer of the execution documents, which renders the same documents as before; and, under `apps/platform-account` and `apps/workload-account`, three stacks of a Workstream and one statement of the identity provider framework, none of which is a stage of the portal. By the events of the stack, the two updates of 2026-12-05 changed its ten functions, two policies and the published web bundle, and nothing else of it. The record lists the files under "What changed between `a946825` and `b54004e`".

**On the build of commit `a946825`**, on 2026-12-01: the regression, after it the check of the two sweep alarms, and then the tenant-tag guard attached as a service control policy. The build was deployed over the build of `dc8da49` from a clean checkout, through the scoped execution role, and these ran again on it. The gate on `b54004e` repeated the modules, the browser flows and the check of the two sweep alarms of this group. It did not repeat the attachment of the tenant-tag guard: by the rule of the owner of the validation accounts the guard was not attached again. Between `a946825` and `b54004e` nothing changed in the statements of the guard and in the portal's reader of it. What each check holds is said in the next group, which is the final gate; the record of the regression gives its counts.

- The request path, with the flood checks: the edge module passed 10 of 10. Its tenth check is the one that was corrected after the final gate. No figure of the flood on this build is on record: the figures under "Request path" are of `dc8da49` and `4b082b8`.
- The earlier checks of the read-only portal, governed registration and approval, the inventory, tenant-scoped reads, lifecycle and containment, through the distribution and with the caller key: 88 passed, 2 skipped.
- Security posture, data access, effective access per tool, the golden-path catalog and "my agents", and the report on a shared account: 22 passed, 3 skipped.
- Billed cost, with one run of the collector and the comparison with AWS Cost Explorer: 8 of 8.
- Release approval: 11 of 11.
- Change proposals: 8 passed, 1 skipped.
- In a browser, on the deployed site: the lifecycle flow 19 of 19, the containment flow 25 of 25, the state card, the profile gate and the download sentences 100 of 100, and looks at the earlier screens (35 of 35), at the posture, data-access, policy and developer screens (24 of 24) and at the cost, release approval and proposals screens (15 of 15).
- After the regression: both sweep alarms notified the topic when set to ALARM by hand, and returned to OK by themselves.
- The tenant-tag guard, with the ten statements of this commit as a service control policy on one shared account in `eu-west-1`, once, for 37 minutes 6 seconds. Inside the policy: 175 steps of the matrix, none differing from the statements; 203 of the 205 cases of the cases file; each of the 93 refusals naming the policy; all 255 other spellings of the key refused; 767 untag requests by another tenant after a create or an assignment refused; 202 untag requests for its own tag by the tenant a resource was just assigned to, of which 83 were refused while authorization did not yet see the tag and 119 passed once it did; the AWS CloudFormation path under an execution role without a tenant tag; and the limit of a session tag as this guide states it. The portal reported the account as verified at its read 14 minutes 14 seconds after the attachment and as not found at its read 30 seconds after the detachment, and the shared accounts module passed 4 of 4 with each expectation. What that run measured about sessions, tags and AWS CloudTrail, and what it does not show, is under "Accounts shared by several tenants".

Between `dc8da49` and `a946825` these sources changed, and no other: in `packages/organizations`, the module that renders the tenant-tag guard, its statements file, one export added to each of the two index files and the note that synthesis prints about the guard; in the portal API, the modules that take a tenant from the tags of a Runtime or of a Tool Gateway and the reader of the guard, with their contract files; in the web application, the card of the fleet page on shared accounts. The record lists the files under "What changed between `dc8da49` and `a946825`".

**On the build of commit `dc8da49`**, on 2026-11-30: the final gate. The runs on `a946825` and on `b54004e` each repeated the modules, the browser flows and the check of the two sweep alarms of this group. Neither repeated workforce sign-in over SAML with its second environment. No check after the update is on record for `a946825`; after the update to `b54004e` the site and the liveness route were asked, and both answered. Between `dc8da49` and `a946825` nothing changed in the user pool and its app clients, the token verification, the sign-in of the web application and the stacks. Between `a946825` and `b54004e` nothing changed in the first three of those. The portal stage changed in the code of its functions, in the published web bundle and in two policies, which each hold one more read, and a stack created from nothing with that build was not run. The two governed-action modules that ran against the second environment are among the modules that ran again on `a946825` and on `b54004e`, on the first environment.

- The update of the deployed portal to this build, through the scoped execution role, on the first attempt, with billed cost, release approval and change proposals switched on. Afterwards the site answered, a page address whose last part holds dots was answered with the web application, a missing script file was not, and the sweeper's event source mapping was `Enabled`.
- The request path: the profile read hands out the caller key; every other route refuses a missing, foreign, guessed or altered key at the gateway; a person in no persona group reaches no function but the profile read; the API's own endpoint answers nobody who does not come through the distribution; the body rule; the web ACL's limit under a flood, with the figures under "Request path". The edge module passed 9 of its 10 checks. The tenth asked for more than the product promises and was corrected afterwards: see "A burst of new header values" under "Limits of the request path".
- The earlier checks of the read-only portal, governed registration and approval, the inventory, tenant-scoped reads, lifecycle and containment, through the distribution and with the caller key: 88 passed, and 2 opt-in checks were skipped.
- Security posture with the "not granted" twin, data access, effective access per tool, the golden-path catalog and "my agents", and the report on a shared account without the guard: 22 passed, 3 skipped.
- Billed cost, with one run of the collector: an account's month to date and previous month equal what AWS Cost Explorer answers when it is asked directly; the five tags are reported active from the payer account's reader; with the tags active and no cost carrying a tag value yet, the whole cost reads as unallocated; a budget that does not exist is reported as not found; an account without a cost reader is named; the overview is refused to every role but `finops` and `platform`; reading cost collects nothing. 8 of 8.
- Release approval, against a fixture pipeline: the approval that waits is shown with its evidence, with the time it began to wait and without its token; a person of another tenant who may decide elsewhere is answered as if there were no such agent; the proposer of an approved change cannot approve the release; an approver approves, and the pipeline's approval action shows the portal's summary under the release approver's role; a decision cannot be taken twice; a rejection fails the execution; no answer and no log line held an approval token. 11 of 11.
- Change proposals, for the addition of a tool: the proposer cannot decide their own proposal and a second person approves it; the descriptor every reader downloads is byte for byte the same file, and is refused to a person who does not read the tenant; a row of the list holds no descriptor and no check; a decider of another tenant is answered 404 on read and on decide. 8 passed, 1 skipped.
- Both sweep alarms notified the topic when set to ALARM by hand, and returned to OK by themselves.
- In a browser, on the deployed site: the lifecycle flow 19 of 19, the containment flow 25 of 25, the state card, the profile gate and the download sentences 100 of 100, and looks at the earlier screens (35 of 35), at the posture, data-access, policy and developer screens (24 of 24) and at the cost, release approval and proposals screens (15 of 15).
- Workforce sign-in over SAML through AWS IAM Identity Center, on a second environment that was created from nothing with this build and removed afterwards: the guide's steps with both maps keyed by group id give every person the role and the tenant of their groups; the profile lists exactly the groups that were sent; nobody can write their own groups; the switch replaces the app client and leaves the user pool; a local user's earlier tokens are worth nothing after the switch; the web application signs a federated person in, worded for the organization. That run is also the create, test and delete rehearsal of this build: the stack was created on the first attempt, two governed-action modules passed 15 of 15 against it, and the teardown left nothing.

**On the build of commit `4b082b8`, and repeated on none of `dc8da49`, `a946825` and `b54004e`.** Between `4b082b8` and `dc8da49` the sweeper, the sweep rules, the containment flow and its rules, the sweep queue code, the cell roles, the gateway authorizer module, the token verification, the origin secret construct and the edge web ACL construct did not change; the entry points of the sweeper and of the authorizer changed only in how they set the log level. Between `dc8da49` and `a946825` none of those changed but the containment flow and its rules: in where they take the tenant of a Runtime from its tags, which they do only in an account that several tenants share, and in the sentence of one refusal. The reads of these runs were answered by the read function of the API, in which the modules that take a tenant from the tags of a Runtime or of a Tool Gateway changed as well. The flow and the read function ran again on `a946825`, in the regression above. Between `a946825` and `b54004e` none of those changed but the gateway authorizer module: in what its log lines call a generation of the origin secret that cannot be used, and in the names of two constants. The read function changed in release approval. Both ran again on `b54004e`, in the gate above. A contain with thousands of sessions, a contain whose sweep fails, a rotation of the origin secret and a flood at 50 requests a second were not repeated.

- The dead-letter path of the sweep queue and the backlog alarm, each by a real breach, with both alarms notifying a topic. The figures are under "Incident containment".
- A Runtime with 2,200 live sessions, contained through the portal: the request, three sweeps, and the Runtime's usage figure falling back. See "Incident containment" and "Limits of incident containment".
- A rotation of the origin secret from generation 1 to generation 2 under a probe, with no round unserved. See "Rotating the origin secret".
- The flood at 50 requests a second, on the read routes and on the contain route. See "Request path".
- That an approver is sent the names of an agent's role and data stores. On `dc8da49` that check was skipped: no approver of that deployment's tenant map holds the agent's tenant. It was skipped for the same reason on `b54004e`.

**On the builds of commits `2dff939` and `4b082b8`: the upgrade from an earlier portal.** In two steps, through the scoped execution roles: first the cell's containment stage and then the portal stage, for the sweeper's own role and the scoped reads (`2dff939`); later the edge stage, the second execution document and then the portal stage, for the API behind the distribution (`4b082b8`). The checks of those two steps were run again on `dc8da49`, as listed above.

### Not validated live

Do not rely on these beyond their unit and conformance tests:

- The tenant-tag guard beyond the one attachment that was run. It was attached once, for 37 minutes 6 seconds, to one shared account in `eu-west-1`, by a stack of the validation and not through the `management` stage. Not run: any other Region; a new session in the first 219 seconds after an attachment, so how soon one is bound; an attachment that stays, in an account with real tenant deployments; an attachment through the `management` stage itself, which attaches the same ten statements and also sets a description on the policy; and a harness and IAM users beyond the cases that were sent. See "Accounts shared by several tenants".
- What the portal answers for a Runtime or Tool Gateway whose tags hold the `tenant-id` key in more than one spelling: that it names no tenant, that only the `platform` role contains and releases it, and that the refusal of a contain and the cost that is not shown say why. That rule is in the builds from commit `a946825` on, and it rests on unit tests. A portal built from commit `dc8da49` reads the key as it is spelled.
- Microsoft Entra ID sign-in. It stays on unit and conformance tests, by a decision of the blueprint's owner.
- A production deployment, a deployment from a pipeline, a rollback, and the upgrade's interruption as a measured time.
- Billed cost with tagged spend: an allocation by tag and an agent's billed figure. The tags were activated on 2026-11-29, and no cost carried a tag value at the final gate. Also not run: a budget that exists, a cost reader in a management account, a portal without the billing tag reader, an account that several tenants hold, a reading that is cut at its page limit, a run that the schedule started, and the collector's alarm reaching a topic.
- Release approval on a Workload pipeline of the blueprint. The validation used a fixture pipeline, which deploys nothing: it holds a source, one manual approval named `ProdApproval` in its stage `Prod` and, in the gate of 2026-12-05, one more manual approval in a stage before that. Not run: `ProdGatewayApproval`, a pipeline with an evaluation gate, a list of what was deployed before the approval that is not empty, a stage that was retried, a pipeline whose executions run in parallel, and an answer that the pipeline service refuses or does not reply to.
- The report of a pause at a step the portal does not decide, beyond one step of a fixture. On the build of commit `b54004e` the state `paused_elsewhere` of the release evidence and the refusal that says where the pipeline is paused ran against the fixture pipeline, which held one manual approval in a stage before `Prod` ("Validated live"). Not run: any of the manual approvals of a Workload pipeline of the blueprint that the portal does not decide, two pauses at once, and a pause while a production approval waits. The note in the web application, on the tab of the agent's page and on the Release evidence page, was not seen in a browser. Those rest on unit and conformance tests, which give the portal states of a pipeline in the form the AWS CodePipeline API reference describes. The live module of release approval holds the check, the first of its run, which runs only when `PORTAL_RELEASE_HOLD_STAGE` and `PORTAL_RELEASE_HOLD_ACTION` (or `PORTAL_RELEASE_OTHER_APPROVAL`, the same as one value) name a manual approval of the fixture pipeline in a stage before `Prod`.
- The refusal of an approval of a pipeline that takes it only with a release receipt (REL-05), beyond the mark on a fixture. On the build of commit `b54004e` what the portal reads of the declaration, the refusal that leaves the approval waiting, and the rejection that is still taken ran against the fixture pipeline with the marker: an action named `CanaryDeploy` behind its approval, with that environment variable, of a build project that does not exist ("Validated live"). That run shows what the portal does with a pipeline that declares the mark. It ran no canary. Not run: a Workload pipeline with the managed runtime canary, an approval given through the portal that a real canary then refuses, and a declaration that cannot be read or does not tell. The sentence beside Approve in the web application was not seen in a browser. Those rest on unit and conformance tests, which give the portal declarations of a pipeline in the form the AWS CodePipeline API reference describes and read the blueprint's pipeline source. The live module of release approval holds the check, which runs only when `PORTAL_RELEASE_RECEIPT=1` says that the fixture pipeline holds the marker.
- The further attempts of a status change that the registry answers with a conflict. An approval, a rejection and a retirement each end in one status change of a registry record. From commit `b54004e` on, a change that the registry answers with a conflict is sent again by the approver function: three attempts at most, and only while two reads of the record show it as the decision found it. That rests on unit tests, which answer each call from a script in place of the registry. In the gate on the build of commit `b54004e` no status change met a conflict, and one cannot be brought about at will. The conflict itself was met once, on 2026-12-05 on the build of commit `061831e`, which answers it 409 at once: the registry answered one approval so within a second of the record's submission, one conflict among 259 status changes that the status of the record allowed.
- Change proposals for the policy mode, with the promotion check, and the removal of a tool, and with them the read of a cell through its fleet reader by the two proposal functions: the live check proposes the addition of a tool. Also not run: the answer to a proposer of another tenant, the link to the repository host's new-file page, and a merged descriptor applied by a pipeline's operator.
- A decision or a proposal made by a click in a browser. The browser run looked at the screens; the decisions of the live checks were sent to the API.
- With workforce sign-in over SAML: contain and release by federated responders, a map key named after Amazon Cognito's own group, turning the option off again, a person in more than two groups, the 2,048 character limit, group values with spaces or punctuation, and any SAML provider other than AWS IAM Identity Center.
- A sweep that has to go through many thousands of ended sessions in the eight-hour window. The reach of about 17,000 sessions for one sweep is derived from the measured rate.
- A second and a third rotation of the origin secret on one stack, and a step larger than one.
- What a signed-in person is answered in the second in which a burst of new header values uses up the authorizer function.
- A second person behind the same source address as a flood above the limit per address.
- A portal of this release against a cell that has not redeployed its containment stage: the failed sweeps with the redeploy hint.
- The read-scope opt-out (`agenticai/portalReadScope=fleet`).
- The verdicts of effective access per tool against a Tool Gateway whose policies are known in advance: the check that compares the two was skipped, because no such gateway was set up.
- The pre-promotion check on an engine that only logs: no Tool Gateway of the validation environment has one, so every check answered that it does not apply.
- Amazon Inspector's read of a container image (the validation Runtime is deployed from code), and a GuardDuty finding that names a Runtime's role (none existed, and one cannot be provoked on demand).
- Golden-path adoption for agents that declare a golden path, and the latest pipeline execution in "my agents".
- A write that the service refuses under the deployed roles of the sweeper, the containment function, the release approver and the two proposal functions. The live checks read the policies and ask IAM to evaluate them.
- The recovery command of the live checks, which has run against stand-ins only.

### What became of the items earlier releases left open

The record `agent-factory-portal-open-items.md` goes through them one by one. In short, and with one thing to read into every row: where a row names `dc8da49`, the modules and the browser flows behind it ran again on `a946825` and on `b54004e`, but for workforce sign-in over SAML, which was repeated on neither.

| Item | State | See |
| --- | --- | --- |
| The API endpoint was reachable from the internet, and one signed-in person could degrade the read routes and, above about a hundred requests a second, contain and release | Closed, on `4b082b8` and again on `dc8da49`. The API is behind the distribution and its web ACL, with a limit per person and per source address. What remains is the time the web ACL needs to act | The record, "The request path" and "Flooding"; "Limits of the request path" |
| The sweeper ran under the containment function's role | Closed, on `2dff939` and again on `dc8da49`. It has a role of its own, and a partition of the audit trail of its own | The record, "The sweeper's own role and the containment view" |
| Reads were not scoped by tenant | Closed, on `2dff939` and again on `dc8da49`. Reads are scoped by tenant by default | The record, "Reads scoped by tenant" |
| The containment view did not say whether containing again is worth it; the state card could lag its action; a failed download showed a status only; a failed profile read left a session without roles | Closed, and seen again in a browser on `dc8da49` | The record, "The sweeper's own role and the containment view" and "Browser" |
| In a shared account the tenant tag is an authority that the account must guard | Closed for one attachment. The guard is built as an opt-in service control policy whose state the portal reports. Four live measurements of its statements, each as the identity policy of probe roles. The first, the second and the fourth each found something: a tagged create refused to a principal without a tenant tag, corrected in commit `1781bd7`; then, on the statements of `dc8da49`, a request with the tag in two spellings that names another tenant, and a tagged Runtime endpoint refused to a principal without a tenant tag; then, on the ten statements that corrected those, a tenant tag that a principal of another tenant could remove in the minutes after it was assigned. The statements were corrected to the set the fourth measurement went on to measure, in which every request was answered as intended. That set was then attached as a service control policy on 2026-12-01, once, for 37 minutes 6 seconds, to one shared account: none of 175 steps differed inside the policy, and a portal of the build of `a946825` reported the account as verified and, after the detachment, as not found again. Open: any other Region, and an attachment that stays in an account with real tenant deployments | "Accounts shared by several tenants"; "Limits of the tenant-tag guard and of shared accounts"; "Not validated live" |
| Findings of the account's security services were not built | Closed, on `4b082b8` and again on `dc8da49` | The record, "Security posture, data access, policy views, developer views, shared accounts" |
| Cost by allocation tag was not built | Closed for an account's totals, the status of the tags and the states of a figure that is not known, on `dc8da49`. Open for an allocation by tag: no cost carried a tag value yet | The record, "Billed cost"; "Limits of billed cost" |
| Workforce sign-in over SAML was not validated | Closed for AWS IAM Identity Center, on `4b082b8` and again on `dc8da49`. The option was corrected first (the user pool attribute, a workforce app client), and what the first run found was fixed before the second | The record, "Workforce sign-in over SAML"; "Limits of sign-in" |
| Microsoft Entra ID sign-in was not validated | Open by decision: unit and conformance tests only | "Limits of sign-in" |
| The dead-letter path and both alarms were not validated | Closed, on `4b082b8`. The alarm wiring was checked again on `dc8da49`, on `a946825` and on `b54004e` | The record, "The dead-letter path and both alarms" |
| A Runtime with thousands of live sessions was not validated | Closed for 2,200 live sessions, on `4b082b8`. Open for a sweep over many thousands of ended sessions, whose reach is derived | The record, "A Runtime with 2,200 live sessions"; "Limits of incident containment" |
| A rotation of the origin secret was not validated | Closed for one rotation, on `4b082b8` | The record, "A rotation of the origin secret under a probe" |
| Release approval and change proposals were in progress | Closed: built as opt-ins and validated on `dc8da49`, release approval against a fixture pipeline and proposals for the addition of a tool. The report of a pause at a step the portal does not decide and the rule about a release receipt were added to release approval afterwards, and each ran against the fixture on `b54004e` | The record, "Release approval", "Change proposals" and "Release approval: a pause before `Prod`, and the receipt marker"; "Not validated live" |
| A production deployment was not validated | Open. No production deployment, no deployment from a pipeline and no rollback is on record | "Not validated live" |
| The permission that writes the deny statement cannot be limited to that statement; the queue and the sweeper's invocation are protected authorities; the two-person rule depends on the identity provider; a resource policy has no conditional write; other tenants' sweeps can wait; the scoped execution role reads every event source mapping | Open, each for the reason given there | "Limits of incident containment" |
| Organization-wide telemetry through the Omni hub | Open. Not started | "Roadmap" |

### Running the live checks

The live modules are `tests/integration/test_agent_factory_portal*.py`. Each is opt-in by a variable of its own and says in its header which settings it needs, what it changes and what puts it back. They call the API through the distribution (`PortalApiBaseUrl`), send the caller key the profile read hands out, and pace themselves below the web ACL's limits.

| Module | Opt-in | What it checks | Steps that are opt-in on their own |
| --- | --- | --- | --- |
| `test_agent_factory_portal.py`, `..._inventory.py` | `PORTAL_API_BASE_URL`, which every module needs | The read-only portal and the inventory | |
| `..._actions.py`, `..._lifecycle.py` | `PORTAL_ACTIONS=1`, `PORTAL_LIFECYCLE=1` | Governed registration and approval, life after approval | |
| `..._read_scope.py` | `PORTAL_READ_SCOPE_LIVE=1` | Reads scoped by tenant | `PORTAL_READ_SCOPE_EXPECT=fleet`: the opt-out, against a portal deployed with it |
| `..._containment.py` | `PORTAL_CONTAINMENT=1` | Contain, release, the sweeps and the containment view, on a validation Runtime | `PORTAL_CONTAINMENT_ROLE_PROBE=1`: read-only probes of the deployed roles. `PORTAL_CONTAINMENT_SHARED_ACCOUNT=1`: an account several tenants share |
| `..._edge.py` | `PORTAL_EDGE=1` | The caller key, the API's own endpoint, the body rule | `PORTAL_EDGE_FLOOD=1`: the three checks that make the web ACL act |
| `..._posture.py`, `..._data_access.py`, `..._policy_access.py`, `..._developer.py`, `..._shared_accounts.py` | `PORTAL_POSTURE=1`, `PORTAL_DATA_ACCESS=1`, `PORTAL_POLICY_ACCESS=1`, `PORTAL_DEVELOPER=1`, `PORTAL_SHARED_ACCOUNTS=1` | The read-only views of those names | Each takes what the deployment is expected to show from variables of its own |
| `..._cost.py` | `PORTAL_COST=1` | Billed cost, read from the snapshot as it is | `PORTAL_COST_COLLECT=1`: one run of the collector, billed like a scheduled run. `PORTAL_COST_COMPARE=1`: three requests to AWS Cost Explorer that compare an account's totals, billed as well |
| `..._release.py` | `PORTAL_RELEASE=1` | Release approval, against a fixture pipeline only | `PORTAL_RELEASE_EXPECT_OTHER_TENANT_DECIDER=1`: the deployment has a group that may decide and does not hold the pipeline's tenant. `PORTAL_RELEASE_HOLD_STAGE=<stage>` with `PORTAL_RELEASE_HOLD_ACTION=<action>` (or `PORTAL_RELEASE_OTHER_APPROVAL=<stage>/<action>`): the fixture holds one more manual approval, in a stage before `Prod`, and the check of a pause runs on it. `PORTAL_RELEASE_RECEIPT=1`: the fixture holds the receipt marker, and the check of the rule about a release receipt runs; the run then has no production approval taken |
| `..._proposals.py` | `PORTAL_PROPOSALS=1` | Change proposals for the addition of a tool | `PORTAL_PROPOSALS_EXPECT_OTHER_TENANT_DECIDER=1`, `PORTAL_PROPOSALS_EXPECT_OTHER_TENANT_PROPOSER=1`: the deployment has such a person |
| `..._operations.py` | `PORTAL_OPERATIONS=1` | The preconditions of the sweep queue and its alarms, changing nothing | `PORTAL_OPERATIONS_SET_ALARM_STATE=1`: both alarms set by hand. `PORTAL_OPERATIONS_DEAD_LETTER=1`: a sweep that fails twice. `PORTAL_OPERATIONS_BACKLOG=1`: the sweeper's mapping off for about 70 minutes |
| `..._scale.py` | `PORTAL_SCALE=1` | A Runtime with thousands of sessions, read only | `PORTAL_SCALE_CONTAIN=1`: contains that Runtime |
| `..._federated.py` | `PORTAL_FEDERATED=local` or `PORTAL_FEDERATED=saml` | Sign-in in the mode that is deployed | `PORTAL_FEDERATED_CONTAIN=1`: contain and release by federated responders |

- **A step that changes something, or that is billed, runs only when its own variable is set in that run.** Clear such a variable before a run that is meant to read only: one that is left in the shell from an earlier run opts the step in again.
- **The release check never touches a pipeline that releases anything.** It needs a fixture: a pipeline that carries the tag `purpose=portal-release-validation` and holds no action but a source and manual approvals, with a stage `Prod` and an approval `ProdApproval`. Besides those a fixture may hold one action, the receipt marker described below. No action of a fixture is named `EvaluationGate`, the name by which alone the portal finds the run of an evaluation gate, and no stage of it declares conditions or blockers (`beforeEntry`, `onSuccess`, `onFailure`, `blockers`), which can run a rule, a rollback or another attempt of the stage. It refuses any other pipeline. `PORTAL_RELEASE_AGENT_ID` is the id, in `GET /agents`, of an agent of the cell that names the fixture as its pipeline. A Runtime of the same account that is of no cell has another id and is answered as having no pipeline. For the check of a pause at a step the portal does not decide, the fixture holds one more stage between its source and `Prod`, with one manual approval and nothing else, and `PORTAL_RELEASE_HOLD_STAGE` with `PORTAL_RELEASE_HOLD_ACTION` name it (`PORTAL_RELEASE_OTHER_APPROVAL=<stage>/<action>` says the same). That check is the first of the run: it shows the pause on an execution that waits at the step, or on one it starts, before the step is answered. The run then answers that step itself, in the pipeline and with the Platform credentials (`codepipeline:PutApprovalResult` on that step), for every execution whose production approval it needs. It answers nothing in the stage `Prod` that way. Without the variables that check is skipped and says so, and so it is when a production approval already waits as the run begins, because the portal then shows that approval. For the check of the rule about a release receipt, the fixture holds the receipt marker: one action named `CanaryDeploy` in the stage `Prod`, placed after the production approval, an AWS CodeBuild action whose project is `agenticai-portal-release-fixture-absent` and that is handed the environment variable `CANARY_PIPELINE_EXECUTION_ID`. Nothing creates a project of that name, so the action can run no build, and an execution reaches it only after an approval. The module reads the declaration itself: on a fixture that holds the marker it has no production approval taken by any path, not through the portal and not with the Platform credentials, whatever the variables say. The approvals it sends to show that they are refused go without the statement that the evidence was reviewed, and each is sent only after the portal's own answer for the execution that waits has said that the statement is required (`attestation_required`), so that none could be taken even by a portal that had lost the rule. While such a fixture is paused at the step before `Prod`, no production approval waits and the portal's answer does not ask for the statement, so there the run sends the rejection alone. That an approval is refused at a pause is shown on a fixture without the marker. It ends with a rejection through the portal and stops what it started. With `PORTAL_RELEASE_RECEIPT=1` it also holds the portal to the rule: the read says that no approval is taken and that a rejection is, an approval is refused with the approval still waiting under the same action execution, and the rejection is taken. With that variable and without the marker the run stops before it touches anything.
- **The proposals check** needs `PORTAL_PROPOSALS_TENANT` and `PORTAL_PROPOSALS_AGENT_ID`, the Workstream as its cell names it, and an `APPROVED` tool record in the Platform Registry. What it records stays in the Workstream's history, which is never shortened, and none of it is left waiting.
- **The scale check** judges a contain by the Runtime's own usage figure from the service, reads Amazon CloudWatch in the cell account for it, and can wait up to 15 minutes for the figure. When the figure has not arrived by then, the check is skipped and says so: it never passes on what it cannot see.
- **The checks of what a role may write** (the release approver, the two proposal functions, the cell's roles) ask IAM to evaluate the deployed policies. They call nothing with those roles.
- **State files and recovery.** A module that changes something for a while (an alarm's state, the sweeper's event source mapping, a containment, an execution of the fixture pipeline, a proposal) writes each change to a state file before it makes it. A run that was killed is put back with `python3 tests/integration/portal_live_recover.py <state file> --execute`; without `--execute` the command lists what is pending and how to do each by hand, and a module refuses to start while such a file is left. The recovery command has run against stand-ins only. It lifts a containment with the cell's credentials, so the portal's history still says "contained" until the next contain; it does not remove a draft registration that a killed run of the edge module left; and it stops only the executions of the fixture pipeline that the run itself started. The six earlier modules keep their own cleanup, which is tried once.
- `scripts/agent_factory_portal_validation_runtime.py` creates and removes a validation Runtime for the containment, operations and scale modules; it is a dry run unless `--execute` is given. Its boot id is not one for each session on this service, and the script says so.

The validation ran these modules through a wrapper script of its own, which is not part of this repository. It sets the variables above from one command word and clears the opt-in variables of an earlier run first.

## Roadmap

| Milestone | Built | Left out, and why |
| --- | --- | --- |
| Hardening | The API behind the web distribution's web ACL, with a request limit per person and per source address; a role of its own for the sweeper; reads scoped to the tenants a team holds; the tenant-tag guard as an opt-in service control policy, with its state reported (its statements measured as an identity policy, corrected to the measured set, and attached once as a service control policy with the portal reporting the account as verified) | An attachment of the tenant-tag guard that stays, in an account with real tenant deployments, and one in another Region: not run. A record in the cell of every change the portal made there: not started. A deployment without a public API endpoint, and an automatic rotation of the origin secret: left out of this design. A resource control policy against session tags from outside a shared account: it needs the policy type enabled on the organization and a decision on how tenants are assigned to people |
| Policy and access | Effective access per tool for each agent; the check before a policy engine is switched from logging to enforcing; release approval with the evidence beside it (opt-in); change proposals for a policy mode and for tool subscriptions, as change descriptors (opt-in) | A pull request opened by the portal: by a decision of the blueprint's owner, the portal holds no repository credential. The pipeline change that would make a merged descriptor take effect by itself, by reading a cell's engine mode and subscribed tools from a file under source control: not built, by the same decision. Today both are context values of the cell's pipeline, and its operator applies a merged descriptor. The answer to any other manual approval of a Workload pipeline (`GatewayPermissionReady`, the hold at the end of `Assets`, the reviews of a production change set) and to the Platform pipeline's `SecurityReview`: the release approver is held to the production approval. The portal says when a cell's pipeline is paused at one of them, and decides none. Editing policy text in the portal: the blueprint derives policy text from tool records and subscriptions |
| Security posture | Findings of the account's threat detection and posture services as inputs to the risk level; data access, declared against observed | Enabling or configuring a security service: an organization and landing-zone change. Reading an aggregated or delegated administrator view; posture history; any action on a finding |
| Developer experience | Golden-path catalog with versions and support windows, onboarding intake that produces the descriptor and the pull request text, "my agents" with pipeline status | Repository creation from a golden path, pull request and check status, and verifying the declared golden path against the repository or the image: all need a source repository connection, which the portal does not hold |
| FinOps and product metrics | Billed cost by allocation tag from a scheduled snapshot, the budgets of the cells, and the tag coverage of the Runtimes (opt-in) | The other platform product metrics of README section 7. A history of cost, forecasts and anomaly detection: AWS Cost Explorer is the history. Creating or changing a budget, and activating a cost allocation tag: decisions of the account's and of the payer account's owner |
| Lifecycle | | Owner reassignment as a governed action; reminders before a review date: not started |
| Organization telemetry | | A reader role in the Omni hub account, so the observed-only check covers the whole organization: not started |
| Representative fleet and delegated access | | A fleet of representative cells for canarying platform changes, and an optional implementation profile for per-user tool authorization: not started |

Nothing of this release is in progress: what is listed is built, or left out for the reason given. An item in the "Built" column is part of the tested envelope only as far as "Support envelope" says it was validated live, and on which build.

## Provenance

The web application is derived from the Agentic Governance Platform (Apache-2.0) and is maintained independently here. See `apps/agent-factory-portal/NOTICE` and `apps/agent-factory-portal/THIRD_PARTY.md`.
