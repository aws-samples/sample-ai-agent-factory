# Agent Factory Portal

The Agent Factory Portal is the product surface of the Agent Factory: the place where the personas of the operating model (README section 1.3) see and use the platform's capabilities. It is opt-in. Nothing else in the blueprint depends on it, and a deployment without it behaves exactly as before.

The portal is read-only by default: the agent inventory, assurance and operations views, and the governance catalog. The developer views are read-only too: golden paths, my agents and the onboarding intake. Opt-ins add to that: governed registration and approval of agent records, incident containment for the cells that grant it, and, cell by cell, reads of the account's security services and of what an agent's role can reach. "Roadmap" lists what is built, what is in progress and what is left out. "Support envelope" says what was proven on a live deployment and what was not.

The portal is the system of record and decision for agents: which agents exist, who owns them, what they may reach, what was approved and by whom. Amazon CloudWatch Omni is the place for their telemetry: traces, sessions, topology, investigation and evaluations. The portal links to Omni rather than repeating it (see "Hand-off to Amazon CloudWatch Omni").

The portal does not change a Workstream cell. The one exception is incident containment, which a cell grants explicitly. Every other change to a cell is a pull request that the cell's own pipeline deploys. The portal holds no repository credential and opens no pull request: where a change starts in the portal, the result is a descriptor, and optionally a pre-filled link that a person opens under their own identity.

## Why it exists

The blueprint treats the Agent Factory as a product with four planes. Three of them were reachable only through code, descriptors and AWS consoles:

| Plane | Before | With the portal |
| --- | --- | --- |
| Developer experience | Templates, CLI and repository workflows | Golden-path catalog with versions, support status and adoption; an onboarding intake that produces the descriptor and the pull request text; "my agents" with the latest run of each cell's Workload pipeline |
| Platform control | Registry records and pipeline context | Governance catalog: agents, tools, Guardrail profiles, models |
| Workstream execution | Team-owned cells | Unchanged. The portal has no surface here. |
| Assurance and operations | CloudWatch, CodePipeline and Registry consoles per account | One inventory of every agent in the organization with its state, owner and risk level; fleet health, access graph, effective policy, effective access per tool, a check before a policy engine is switched from logging to enforcing, security posture, data access, release evidence, traces; incident containment |

## Operating-model rules it keeps

The portal is built to the rules the blueprint publishes, and the conformance suites pin each one: `tests/conformance/phase-27-agent-factory-portal.test.ts`, `phase-28-portal-governed-actions.test.ts`, `phase-29-portal-containment-and-inventory.test.ts`, `phase-30-portal-tenant-tag-guard.test.ts`, `phase-31-portal-reader-grants.test.ts`, `phase-32-portal-developer-experience.test.ts` and, for the tenant-tag guard, `scp-bypass-regression.test.ts`.

| Rule | How the portal keeps it |
| --- | --- |
| Capabilities are consumed through code, descriptors and pipelines, not administrator sessions | The portal shows state and evidence. It is not an administration console. Where a change starts in the portal, as in the onboarding intake, the result is a descriptor for a pull request and not a change. |
| Workstream mutation is pipeline only | The portal creates no resource in a Workstream account and holds no mutating permission there. It holds no repository credential and opens no pull request. |
| Central visibility must not become central write access | The API role and the cell fleet reader role hold read actions only. Synthesis fails if a non-read action is added to the reader. The one exception is incident containment, which a cell grants explicitly by deploying a role of its own (see "Incident containment"). Reading wide gives no authority: by default a product team reads its own tenants, and every action stays bound to the tenants a caller's groups hold. |
| Tool Gateways use `AWS_IAM` in the default profile | The portal does not change any Gateway or Runtime authorizer. |
| Every denial has a positive twin | The role boundaries are asserted both ways in the conformance suite and exercised live before a release. |

## Architecture

```
 Management account (once per organization, optional)
   trusted access and a delegated administrator for AWS Agent Registry auto-detection
   management stage: AgenticAI-SCP-14-TenantTagGuard on the accounts several tenants share   (opt-in)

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
                service control policies of the accounts several tenants share (only with such an account)
        assumes AgenticAI-PortalFleetReader-<env> in each cell
     AWS Lambda (registrar), (approver)        governed registration and approval  (opt-in)
     AWS Lambda (containment), role AgenticAI-PortalContainment-<env>               (opt-in)
        assumes AgenticAI-PortalContainmentTarget-<env> in the cells that granted it
     AWS Lambda (sweeper), role AgenticAI-PortalContainment-Sweeper-<env>           (with containment)
        assumes AgenticAI-PortalContainmentTarget-Sweep-<env> in those cells
     Amazon SQS sweep queue and dead-letter queue, two Amazon CloudWatch alarms      (with containment)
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
   agent-factory-portal-containment                                                 (opt-in)
     role AgenticAI-PortalContainmentTarget-<env>: Runtime resource policy, session stop
        trusts only AgenticAI-PortalContainment-<env> of the Platform account, with an external id
     role AgenticAI-PortalContainmentTarget-Sweep-<env>: reads the policy, stops sessions, writes no policy
        trusts only AgenticAI-PortalContainment-Sweeper-<env> of the Platform account, with an external id
   agent-factory-portal-external-reader                                             (opt-in)
     role AgenticAI-ExternalInventoryReader-<env>: read-only inventory for an external tool
```

The web application loads `config.json` at start, so one build serves every environment. The read API has `GET` routes only. Each opt-in adds its own function, its own role and its own routes, so that a decision can never be taken with the read role. The API bundle holds six functions, each with a role of its own: the read API, the registrar, the approver, the containment function, the sweeper and the gateway authorizer.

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
| Health | 5 a second, burst 10 | A route budget of its own | 429 from the gateway |

The per-person rule comes before the per-address rule. The requests of a person over the limit stop there and no longer count against the address, so the other people behind that address keep being served. Synthesis refuses a caller limit above the source limit, a limit under 10, and a source limit that would let one address use the whole shared read budget or the whole budget of the profile read.

Measured on the deployed validation portal (the figures are in `docs/evidence/agent-factory-portal-open-items.md`):

- One person who sent 10 reads a second was first limited by the web ACL after 46 seconds. A second person reading once a second beside them was served 120 of 120.
- One person who sent 50 reads a second was first limited by the web ACL after 18 seconds. Until then the shared read budget answered 429 to that person and to others: a second person, sending from another source address, lost 11 of 90 reads, all of them in those first seconds.
- The same flood on the contain route cost the second person nothing: 90 of 90 requests were answered.
- Requests under a caller key that nobody was handed were refused at the gateway and counted against nobody: a reader beside 400 of them was served 75 of 75.
- 600 requests in six seconds at the API's own endpoint were all refused, while 21 of 21 requests through the distribution were served.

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

### Who is shown which detail

Some of what the portal reads names people or resources, and is sent only to the roles that need it. Every other mapped role that reads the agent is sent the rest.

| Detail | Sent to | Every other role that reads the agent is sent |
| --- | --- | --- |
| Who contained an agent, why, and the history of attempts | `security`, `platform`, `sre` | Whether the agent is contained, since when, and whether containing again is worth it |
| The findings of the security services, the role a Runtime runs as and its container image | `security`, `platform`, `sre` | The state of each service and its counts |
| The names of the role and of the data stores it can reach | `security`, `platform`, `sre` for every agent; `approver` for the agents of the tenants the approver's groups hold | What is declared, the findings, and how many stores of each kind the role can reach |

## Sign-in options

**Amazon Cognito (default).** The stack creates a user pool with no self sign-up, required TOTP MFA and the authorization code flow with PKCE. A signed-in local user can change nothing on their own profile that the portal reads: the app client may write one attribute, `locale`.

**Workforce sign-in over SAML (an option of the Amazon Cognito mode).** Users sign in through AWS IAM Identity Center and the user pool holds no passwords of its own.

1. Deploy the portal stage once without the option and read two outputs: `PortalSamlAcsUrl` and `PortalSamlAudience`. They exist in both modes, so the SAML application can be created before the option is turned on.
2. In the IAM Identity Center console, add a customer managed SAML 2.0 application with those two values. It cannot be created through the API. In its attribute mappings set `Subject` to `${user:subject}` (format persistent), `email` to `${user:email}` and `groups` to `${user:groups}`. Assign the groups whose members use the portal, and copy the application's SAML metadata URL.
3. Deploy the portal stage again with that URL as `agenticai/portalSamlMetadataUrl` (https), and with `agenticai/portalGroupRoleMap` and `agenticai/portalGroupTenantMap` keyed by group id. `agenticai/portalSamlGroupsAttribute` names the SAML attribute that carries the groups (default `groups`).

**Key both maps by group id, not by group name.** IAM Identity Center sends the ids of a person's groups in `${user:groups}`, not their names. A role map keyed by names gives nobody a role, and every person is then answered 403.

What to know, each point as it was seen in the live run unless it says otherwise:

- **The groups attribute.** The user pool holds a custom attribute, `groups`, in both modes, so turning the option on or off never changes the pool's schema. A federated user's groups are stored there and reach the token as `custom:groups`: the bare id for a person in one group, and `[<id>, <id>]` for a person in two. The API reads that claim only from the token of a federated user, so a value on a local user's profile gives no role.
- **Nobody writes their own groups.** A federated person's tokens cannot write the attribute, and neither can a local user's.
- **Turning the option on or off replaces the app client.** Local sign-in and workforce sign-in use two different app clients, never both in one deployment. Switching creates the one and deletes the other in the same deployment: the client id changes (`PortalUserPoolClientId`), the web application's `config.json` and the token audience follow, and everyone signs in again. The user pool is not replaced. A token a local user held before the switch is worth nothing afterwards: its client no longer exists. A deployment that stays in one mode keeps its client.
- **Who cannot sign in.** A person who is not assigned to the application, and a person who is in no group at all, are refused by IAM Identity Center itself. A person whose groups map to no role signs in and is refused by the portal: the profile read answers 403.
- **A change of groups reaches the portal at the person's next sign-in.** A session that is open keeps its role until its tokens can no longer be renewed, which is up to 8 hours with the stack's settings. Removing a person from a group in IAM Identity Center does not take the role away before that.
- **Sign out ends the portal's session, not the one at IAM Identity Center.** The next sign-in in the same browser needs no credential while that session lasts.
- **The user pool knows a federated person by the IAM Identity Center user name.** The portal's records and its two-person rule go by the subject of that profile, so treat a renamed user as a new person.
- **Amazon Cognito adds a group of its own.** It puts every federated user into a group named after the user pool and the provider, and the API lists that group among the person's groups. Never use its name as a key of the role map or of the tenant map: every federated person would hold that role.
- **Remove local users once the option is on.** The sign-in then leads to IAM Identity Center only, and a local user left in the pool gets no token.
- **The 2,048 character limit** (from the service documentation, not run). Amazon Cognito stores all the groups the application sends for a user in that one attribute, which holds at most 2,048 characters, brackets and commas included. It does not cut a longer list: it refuses the sign-in. With group ids of 36 characters that is about 54 groups. Synthesis repeats this as a note whenever the option is on.
- **Group values other than ids** (unit tests only). A provider that sends names must send several groups as several values of the attribute: a single value that holds a comma-separated list is read as one group name. A name must equal its key in both maps exactly.

The run was made on a second environment, created from nothing with the same build and removed afterwards. What it did not cover is under "Support envelope".

**Microsoft Entra ID.** Set `agenticai/portalIdentityProvider=entra` and supply `agenticai/portalEntra` (`tenantId`, `spaClientId`, `apiAudience`, `apiScope`) plus `agenticai/portalGroupRoleMap`, which maps Entra app roles or group object ids to portal roles. No user pool is created; the authorizer function and every API function validate tokens against the tenant issuer. By a decision of the blueprint's owner, this option is covered by unit and conformance tests and is not validated live.

**What a person sees when sign-in does not work.** After sign-in the web application reads the caller's profile and draws nothing until it has answered, because the role in that answer decides what each page offers. A failed read is repeated twice. If it still fails, the page shows one card with the cause, why nothing else is shown, and Retry and Sign out. If the API refuses a session, the web application renews the token and repeats the request once, and then reloads the page once. If the session is refused again after that reload, the page does not reload a second time: it says "Your session could not be verified", advises to sign out and sign in again, and names what an administrator checks, which is the token audience, the requested scope, and the app client or app registration the API trusts. A first deployment whose audience or app client does not match what the API trusts ends on that sentence.

## Deploy

Build the two application bundles first, from a checkout of the blueprint (see `apps/agent-factory-portal/README.md`):

```bash
(cd apps/agent-factory-portal/api && ./build.sh)
(cd apps/agent-factory-portal/web && npm ci && npm run build)
```

`build.sh` takes two files from the blueprint around it and puts them in the package: the golden-path catalog (`blueprints/golden-paths.json`) and the statements of the tenant-tag guard (`packages/organizations/src/scps/scp-14-tenant-tag-guard.statements.json`). It stops when one is missing or breaks its contract. `GOLDEN_PATHS_FILE=<path>` ships another catalog and `GUARD_STATEMENTS_FILE=<path>` another statements file. The API functions and the web application must be of one build and go out in one update of the portal stack: the authorizer asks for a caller key that only the read function of the same build hands out.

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

   When the Platform account also hosts Runtimes or Gateways, deploy the reader there too and list the account as a cell. Two optional grants add reads to the same role: see "Security posture reads" and "Data-access reads" below.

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
   - The stack reserves concurrency for its functions: 70 concurrent executions for the read function and the authorizer, 80 with governed actions, 105 with containment. AWS Lambda keeps 100 unreserved in an account, so the account's concurrency limit must leave that room.
   - Read the outputs. `PortalUrl` is the portal. `PortalApiBaseUrl` is the API through the distribution: point every client at it. `PortalApiOriginUrl` is the API's own endpoint, which refuses a request without the origin secret.

Keep real account ids, the external id, the tenant map and the cell list outside source control, as with the rest of the `agenticai/*` context.

### Deploying through a scoped CloudFormation execution role

The portal stage needs two rendered documents on its execution role, `portal` and `portal-extension`. The first is within a few characters of the size limit of a managed policy, so what the stack has needed since (creating and reading the origin secrets) is a second managed policy for the same role. Attach both. The edge stage deploys under `portal` as well.

```bash
python3 pipelines/bootstrap/render-cfn-execution-policy.py portal \
  --account-id <PLATFORM_ACCOUNT> --region <REGION> > portal.json
python3 pipelines/bootstrap/render-cfn-execution-policy.py portal-extension \
  --account-id <PLATFORM_ACCOUNT> --region <REGION> > portal-extension.json
```

The cell stages deploy under the `portal-cell` document, which this release does not change: the sweeper's role in a cell and the two optional grants fall under the names it already covers.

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

What to expect, from the service documentation and from the live run recorded in `docs/evidence/`:

- An organization can have one organization-scoped Registry per Region, and it detects in its own Region only. Deploy the stage in each Region the organization runs agents in.
- The first discovery of existing resources can take up to 20 minutes. After that the Registry follows creations, changes and deletions.
- Detected records are drafts named `aws-autodetected-<account>-<region>-<resource>`. The portal reads them and never edits, submits or approves them: the decision about an agent is its registration in the agent Registry.
- In the live run every Runtime and Gateway of the organization's management account was detected, and none of the Registry's own account. List the Platform account as a cell (step 2 of "Deploy") when it hosts Runtimes or Gateways; the cell reader covers it.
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

That makes the tag an authority. Whoever can write it decides which tenant reads a Runtime or a Tool Gateway, and which tenant's responders may act: a principal of another tenant that could set the tag could contain a Runtime that is not its own, and only the `platform` role could then release it. So in a shared account tie the tag to the tenant of whoever writes it:

- Tag whoever deploys for one tenant only with that tenant (`tenant-id`): the CloudFormation execution role of that tenant's pipeline, its GatewayAdmin role. A role that deploys for several tenants carries no tenant tag, and the guard then trusts it to name the right tenant.
- Set the tag when the Runtime or Gateway is created.
- Attach the tenant-tag guard. With an organization, the `management` stage attaches it as a service control policy, `AgenticAI-SCP-14-TenantTagGuard`, to exactly the accounts named and never to an organizational unit: `--context 'agenticai/tenantTagGuardAccountIds=["<ACCOUNT>"]'`. Without an organization, put the same statements in the permissions boundary of the account's roles.

These are its statements, all nine (3,163 characters as one policy; a service control policy holds 5,120):

```json
[
  {
    "Sid": "TheTenantTagStaysWithItsTenant",
    "Effect": "Deny",
    "Action": ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
    "Resource": ["arn:aws:bedrock-agentcore:*:*:runtime/??*", "arn:aws:bedrock-agentcore:*:*:gateway/??*"],
    "Condition": {
      "ForAnyValue:StringEquals": { "aws:TagKeys": ["tenant-id"] },
      "Null": { "aws:ResourceTag/tenant-id": "false" },
      "StringNotEquals": { "aws:ResourceTag/tenant-id": "${aws:PrincipalTag/tenant-id}" }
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
    "Resource": ["arn:aws:bedrock-agentcore:*:*:runtime/??*", "arn:aws:bedrock-agentcore:*:*:gateway/??*"],
    "Condition": {
      "ForAnyValue:StringEquals": { "aws:TagKeys": ["tenant-id"] },
      "Null": { "aws:PrincipalTag/tenant-id": "true", "aws:ResourceTag/tenant-id": "false" }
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
    "Sid": "NoTenantPrincipalClaimsWhatNamesNoTenant",
    "Effect": "Deny",
    "Action": "bedrock-agentcore:TagResource",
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

What they let each kind of principal do to the `tenant-id` tag of a Runtime or Gateway:

| Request | A principal that carries `tenant-id` | A principal without it that the policy binds |
| --- | --- | --- |
| Create a Runtime, a harness or a Gateway with its own tenant | Allowed | Does not apply |
| Create one with another tenant | Refused | Allowed: it assigns tenants |
| Create one without the tag | Allowed | Allowed |
| Set its own tenant again on one that names it | Allowed | Does not apply |
| Hand one that names its tenant to another tenant | Refused | Does not apply |
| Set or remove the tag of one that names another tenant | Refused | Refused |
| Remove the tag of one that names its own tenant | Allowed | Does not apply |
| Give a tenant to one that names none | Refused, its own tenant included | Allowed: it assigns tenants |
| Name the tag only under another spelling, such as `Tenant-Id`, in a tag request or in the create of a Runtime or a Gateway | Refused | Refused |
| Set or remove other tags | Allowed | Allowed |

The table is what the statements answer once a change of the tag has been seen. That takes up to about two minutes: see "What the guard does not close" below.

A principal without the tag is an administrator, or a deployment pipeline that serves several tenants. It is how a tenant is assigned to a Runtime, as it is to a role, so keep such roles out of a tenant's reach. A CloudFormation execution role without a tenant tag that tenants deploy through is such a principal: through it a tenant's stack can create a Runtime for another tenant. Where that must not be possible, give each tenant a deployment role of its own, tagged with its tenant. In the guarded account:

- A role or user that a tenant principal creates must carry that tenant's `tenant-id`. The blueprint's stacks carry it as a stack tag.
- Every role that a stack with the `tenant-id` stack tag creates carries the tag, and is a principal of that tenant for the guard: the roles of a tenant's pipeline, the role of a custom resource, and the portal's own roles when the portal's stack carries the tag. The portal's functions send no request that the guard binds.
- A Runtime or Gateway that names no tenant belongs to no tenant for the portal (see above), and only a principal without a tenant tag can give it a tenant.
- A principal without a tenant tag can no longer change or remove a `tenant-id` tag that is there, an administrator included.
- Do not attach the guard to an account with one tenant: no principal there carries the tag, and nobody could change a tenant tag that is there.

What the guard does not close:

- It binds the requests of the account's own principals. A role that a tenant lets a principal outside the account assume (another account, or an OIDC or SAML provider) can be assumed with another tenant's `tenant-id` as a session tag, and that session passes the statements as that tenant: it can remove that tenant's tag from a Runtime, and create for that tenant. It cannot take a Runtime over, because no tenant principal gives a tenant to what names none. No service control policy can refuse the outside caller. Watch for roles of a shared account that trust a principal outside it.
- A request that holds the tag in two spellings (`tenant-id` and `Tenant-Id`). IAM reads one of the two values and does not say which. Measured on a Runtime that exists, sent by the Runtime's own tenant: with its own tenant in both spellings the request passes, and the Runtime then carries two tags; with another tenant's value under the other spelling it was refused. Not measured: another tenant's value under `tenant-id` beside its own under the other spelling, and any such request in a create.
- A change of the tag is seen late. For up to about two minutes after a `tenant-id` tag is set or removed, the authorization of a tag request can still answer for the tag as it was. In that time a tenant that removed its tag can put it back, and a principal without a tenant tag can be refused on a Runtime whose tag was just removed. No way to take a Runtime over through it was found: while the earlier tag is seen, only that tenant can write, and only its own value. Wait two minutes after a change before you read an answer as the guard's.
- A Runtime's own tenant can remove its tag. The Runtime then names no tenant.

What was measured, and what was not. On 2026-11-30 the statements were measured on a live Runtime, a live Gateway and a role, as the identity policy of probe roles and not inside a service control policy:

- Amazon Bedrock AgentCore authorizes the create of a Runtime or a Gateway against the family taken literally (`arn:aws:bedrock-agentcore:<REGION>:<ACCOUNT>:runtime/*`, or `gateway/*`), not against every resource and not against the new resource's own ARN. It authorizes the tags of the create as `bedrock-agentcore:TagResource` on the same string, and that request carries the tag the create asks for as the resource's own. That is why the first, the third and the fifth statement name `runtime/??*` and `gateway/??*`: an id of two characters or more, which every Runtime and Gateway has and that string does not. On `runtime/*` the first and the third refused every tagged create by a principal without a tenant tag. The second and the fourth statement name `runtime/*`, so they hold the tags of a create as well.
- A tag request on a Runtime or Gateway that exists is authorized against that resource's own ARN.
- Sent, each refusal beside a request that passes: the tag requests of the table on a Runtime and on a Gateway; creates of a Runtime and of a Gateway by a tenant principal (with its own tenant, with another tenant, and a Runtime under another spelling) and by a principal without a tenant tag (with a tenant, and a Gateway without the tag and under another spelling); and the requests of the three statements about a principal's own tag. They were sent while the first and the third statement still named `runtime/*` and `gateway/*`, where the tagged create of a principal without a tenant tag was refused. With the statements as shown here, five creates were sent again: a principal without a tenant tag creates a Runtime and a Gateway for a tenant and is refused a Gateway under another spelling, and a tenant principal creates a Gateway for its own tenant and is refused one for another tenant.
- Before that, an earlier form of the first two statements was checked on a live Runtime in a session policy: a principal of another tenant could neither set the tag to its own tenant nor remove it, a principal of the Runtime's tenant could not give the Runtime to another tenant and could set its own tenant again, and other tag keys were not affected.
- Not measured: the statements inside a service control policy, a harness, a Runtime endpoint that is created on its own with the tag, a create through CloudFormation with stack tags, and two spellings in a create.

The requests of the conformance suite's case table can also be put to the IAM policy simulator (`tests/bootstrap`, with `AGENTICAI_SIMULATE_IAM=1`). The simulator says how IAM reads a statement, not what a service puts into a request. Before you attach the guard to an account, check there that each role that deploys still creates a Runtime and a Gateway with the tag.

The portal reports, on the fleet page and on the Containment tab of an agent in such an account, whether the guard was found on a shared account:

| State | Meaning |
| --- | --- |
| Verified | Every statement of the guard was found in a service control policy attached to the account or to one of its parents, in the form that binds the account. The statements may be spread over several policies |
| Not found | The policies were read, and a statement is missing or differs; the portal says which. Also an account that no service control policy binds, which is the management account of an organization, and statements attached in a form that names no resource of the account's partition |
| Not checked | The policies could not be read; the portal says why |

- Verified says that the statements are attached where they bind the account, and no more. It does not say that no tenant can act as another: see "What the guard does not close" above.
- The portal reads the service control policies of the account and of its parents through AWS Organizations, with the read function's own role. AWS Organizations serves those reads to the management account and to a delegated administrator of an AWS service, and to no other account. A portal whose account is neither reports every shared account as not checked.
- The state is a report. It changes nothing about who may contain, release or read, and no action function reads it. A caller who holds one tenant of a shared account is not told that the account is shared.
- The portal looks for the statements of its own build. `build.sh` packages them, and synthesis of the portal stage stops on a bundle without them when the cells name a shared account. After a change of the guard, build and deploy the portal API again (see "Upgrading").
- The portal adds its own guard on top: if the tenant that decides is not the one an agent was contained under, only the `platform` role can release it. Without the statements the portal cannot tell a tag set by the wrong party from a right one.

To attach the guard through the scoped execution role of the `management` stage, render that role's document with one `--scp-account-id` for each account named in `agenticai/tenantTagGuardAccountIds`, before deploying. `agenticai/tenantTagGuardProtectPrincipalTag=false` leaves out the three statements about a principal's own tenant tag; the portal then reports the guard as not found.

The portal's report was validated live for a shared account without the guard, which it reported as not found. An account with the guard attached, reported as verified, is not validated yet (see "Support envelope").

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

The portal asks only for what names a Runtime's role, ARN, id or image in the cell account, and returns of a finding its id, type, title, severity, status and time. The portal API role is the only principal that can assume the reader, and is a protected authority of the Platform account. What the views show is under "Security posture and data access".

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

### Onboarding repository link (optional)

The onboarding intake always offers its descriptor as a download. With a repository named, it also offers a link to the repository host's own new-file page, with the path and the descriptor filled in:

```bash
  --context 'agenticai/portalOnboardingRepository={"provider":"github","webUrl":"https://<host>/<owner>/<repository>"}'
```

`provider` is `github`, the one kind of host whose new-file page the web application can address. `branch` (default `main`) and `pathTemplate` (default `onboarding/{tenantId}/{agentId}.json`; it must contain `{agentId}`) are optional. `webUrl` must be exactly `https://<host>/<owner>/<repository>`; synthesis refuses anything else, and so does the web application. The values only build a link that a person opens signed in as themselves. A link longer than 6,000 characters is not offered, and the page then says to download the descriptor. The portal holds no credential for the repository and never calls it.

### Alarm topic for the sweep alarms (optional)

With containment enabled, the portal stack creates two Amazon CloudWatch alarms: one when a background sweep failed twice and was set aside in the dead-letter queue, one when the oldest waiting sweep has waited for an hour or more. The stack creates no Amazon SNS topic. An operator provides one and passes its ARN as `agenticai/portalAlarmTopicArn`; without it both alarms exist and record their state, and nobody is told.

`examples/agent-factory-portal-alarm-topic` is one way to provide the topic: a template with a topic that only the portal stack's alarms of the same account may publish to, and optionally a queue that a validation run reads the notifications from. An administrator of the Platform account deploys it, not the portal's scoped execution role. Its README says what it creates, how a customer managed key must be set up for it, and how to remove it. Add your own subscriptions for people. The delivery of both alarms to a topic is not validated live yet (see "Support envelope").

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

A rotation on a deployed stack is not validated live yet (see "Support envelope"). What a rotation leaves open is under "Known limits".

### Upgrading

#### To this release from an earlier portal

This release moves the API behind the distribution, gives the background sweeper a role of its own and scopes reads by tenant. The order matters:

1. Decide the read scope and complete the tenant map. After the upgrade a `developer`, `approver` or `readonly` group that `agenticai/portalGroupTenantMap` does not name reads nothing. Pass the map, or set `agenticai/portalReadScope=fleet`. A map that deployed before can now stop synthesis, because synthesis applies the rules the functions always applied when they started: a tenant id is lowercase letters, digits and hyphens, at most 63 characters, and `"*"` is accepted only for a group whose role is `platform` or `readonly`.
2. Build both bundles from a checkout of this release.
3. In every cell account, redeploy `agent-factory-portal-fleet-reader`, and `agent-factory-portal-containment` where it is deployed, each with the context it already uses. The first adds `cloudwatch:ListMetrics`, which the check before a policy engine is switched to enforcing needs. The second adds the sweeper's role in the cell and changes nothing for the running portal. Check it with `aws iam get-role --role-name AgenticAI-PortalContainmentTarget-Sweep-<env>`.
4. Deploy the edge stage. The web ACL is updated in place, and its API rules see no request until the portal stage is deployed. The other way round, API requests would be counted by the rule for the web application (1,000 in five minutes for an address) and the portal would be blocked.
5. Where the portal stage is deployed through a scoped execution role, render `portal-extension` and attach it to that role, beside `portal`.
6. Deploy the portal stage with `agenticai/portalOriginSecretGeneration=1` and the tenant map.

What interrupts:

- The web application is unusable while the portal stack updates. By the order of the update, the API's CORS configuration is removed before the new web bundle and its `config.json` are published, and those are published only after the distribution has finished updating, which takes minutes. Plan a window. People with the portal open must reload it afterwards.
- A client that calls the API's own endpoint with a token stops working when the routes switch: that endpoint now answers 401 without the origin secret. Point every client at `PortalApiBaseUrl`.
- Turning SAML on or off replaces the app client and signs everyone out (see "Sign-in options"). An upgrade that stays in one sign-in mode keeps its app client.

Check afterwards:

- The sweeper's event source mapping is on. In this upgrade the sweeper function moves to its own role, and AWS Lambda switches a mapping off when its poll of the queue is refused; CloudFormation does not switch it back on. The update is ordered so that no step refuses the poller, and the mapping stayed on in the validated upgrade. The deployment can still succeed with the mapping off, and then sweeps are scheduled and none runs:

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
- Deploy the portal stage with the value of its `PortalOriginSecretGeneration` output, unless the deployment is a rotation.
- After upgrading the portal stage, people with the portal open must reload it. A tab that was open before the upgrade asks for files the upgrade removed, and does not show a page it had not opened until then.
- A web application of this release against an API of an earlier one says "not available here" on the views that API does not serve, and offers the rest.
- After a change of the tenant-tag guard, build the portal API, deploy the `management` stage and then the portal stage, from one commit. In between, the portal reports a guarded account as not found, because it looks for the statements of its own build.
- The portal's functions assume a cell's roles under the session names `portal-reader`, `portal-containment` and `portal-sweeper`. A cell that restricts the session name in a role's trust policy must allow them. The sweeper assumes the cell's sweep role, never its containment role.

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
| `agenticai/portalCells` | portal | Cells the portal reads (JSON array). Per cell: `tenantId`, `agentId`, `accountId`, `region`, `externalId`; optional `applicationId`, `environment`, `pipelineName`, `alarmNamePrefix`, `accountAlias`, `containment`, `containmentSpans`, `omniDomainUrl`, `omniRegion`, `posture`, `dataAccess` (the cell granted that set of reads on its fleet reader; `true` or `false`) |
| `agenticai/portalDataClassificationTag` | portal | Key of the tag that carries a data store's classification (default `data-classification`). It matters only for a cell with `dataAccess` |
| `agenticai/portalOnboardingRepository` | portal | The repository that receives onboarding descriptors (JSON: `provider`, `webUrl`, optional `branch` and `pathTemplate`). Without it the onboarding page offers the descriptor as a download only. The portal holds no credential for it |
| `agenticai/portalModelAllowlist`, `agenticai/portalGuardrailTag` | portal | Catalog inputs |
| `agenticai/portalApiCodePath`, `agenticai/portalWebDistPath` | portal | Override the bundle locations |
| `agenticai/portalLogsKeyArn`, `agenticai/portalEdgeLogsKeyArn` | portal, edge | Operator-provisioned customer managed key for the log groups (optional), single-Region or multi-Region. The stacks never create or tag a key |
| `agenticai/portalAlarmTopicArn` | portal | Operator-provisioned Amazon SNS topic, in the portal's Region, that the two sweep alarms notify (optional). The stack creates no topic; `examples/agent-factory-portal-alarm-topic` is one way to provide it |
| `agenticai/portalGovernedActions` | portal | `true` adds registration and approval (default: off, read-only) |
| `agenticai/portalAgentRegistryId`, `agenticai/portalAgentRegistryArn` | portal | The agent Registry (outputs of the agent-registry stage); required with governed actions |
| `agenticai/portalRegistryId`, `agenticai/portalRegistryArn` | portal | Use a given Platform Registry instead of the environment's default |
| `agenticai/portalRetainData` | portal | Retain the user pool and buckets on deletion (default: prod only) |
| `agenticai/portalDiscoveryRegistryId`, `agenticai/portalDiscoveryRegistryArn` | portal | The organization discovery Registry (outputs of the discovery-registry stage); adds organization-wide detection to the inventory |
| `agenticai/portalOwnerGroups` | portal | The owner groups that exist (comma-separated). A registration whose owner group is not in the list is flagged. Without it, only a missing owner group is flagged |
| `agenticai/portalInactiveDays` | portal | Days without an invocation before an agent is flagged inactive (default 30) |
| `agenticai/portalCellAccountId`, `agenticai/portalExternalId`, `agenticai/portalSpansLogGroupNames` | fleet reader, containment | Cell account, shared external id, span log groups |
| `agenticai/portalPostureReads` | fleet reader | `true` adds the reads of the account's security services to the reader role (default: off). `true` or `false` and nothing else |
| `agenticai/portalDataAccessReads` | fleet reader | `true` adds the reads behind the data-access view to the reader role (default: off) |
| `agenticai/portalRuntimeRoleNamePatterns` | fleet reader | Role-name patterns, with `*` and `?`, that narrow the data-access grant (default: every role of the account). Needs `agenticai/portalDataAccessReads=true` |
| `agenticai/portalContainmentSpans` | containment | `true` also grants the cell's containment roles a query on the spans log group, as a second source of session ids (default: off) |
| `agenticai/externalReaderTrustedAccountId`, `agenticai/externalReaderExternalId`, `agenticai/externalReaderTrustedPrincipalArn`, `agenticai/externalReaderSourceCidrs` | external reader | Who may assume the external inventory reader role, and from where |
| `agenticai/tenantTagGuardAccountIds` | management | JSON array of the 12-digit ids of member accounts that several tenants share. `AgenticAI-SCP-14-TenantTagGuard` is attached to exactly these accounts. Absent or empty: no guard |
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
| Release evidence | Executions of the cell's Workload pipeline, including the evaluation gate result |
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

## Life after approval

An approval is not the end of an agent's governance. Three things follow it, all in the portal, none of which changes a cell.

- **Periodic review.** Every approved registration has a review date: the one it names, at most 366 days ahead, or a year after its approval when it names none. A person with the approver authority for the agent's tenant confirms a review and sets the next date (at most 366 days ahead). The person who submitted the registration cannot confirm its review, and a registration's review can be confirmed once a day. The confirmation is recorded in the audit trail and never touches the record, because a change to a record returns it to draft. An approval counts as a review. An agent whose date has passed is flagged, and the flag raises its risk level.
- **Retirement.** The same authority retires a registration with a reason. It is permanent: the record can no longer be approved, changed or submitted, and bringing the agent back needs a new registration. Retiring deploys and removes nothing. While the agent's Runtime is still detected, the agent is listed as retired and still deployed, at a high risk level, until its pipeline removes it. That is the follow-up the portal keeps visible.
- **Evidence.** Every agent has one evidence document to download: what it is and where it runs, its registration as stored with its hash, every decision about it with who and why, its reviews, its containment history, its risk level with the reasons, the policy mode and policy hashes of its Tool Gateways, its latest release, its security posture (the state and the counts of each security service, and what was read of the Runtime) and its data access (what its registration declares about data beside what the role its Runtime runs as can reach, the differences, and what was not evaluated). It holds no environment value, no secret and no full account id outside an ARN, and it says what it could not read and for which read scope it was made. The findings of the security services and the names of the data stores are in it only for a person who is shown them on the agent's tabs. Of a finding it holds the id, type, title, severity and status, never the body. The role the Runtime runs as and its container image are never in it. A document requested right after a decision is built from a fresh read of the inventory, so its sections do not contradict its own list of decisions. The incident record of a containment is included only for the roles that may read it.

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

- **Enforcement is not instant, and the two directions differ.** The service applies a resource policy change host by host. Measured on a live Runtime under steady calls: after a contain the first refusal came within seconds and an occasional invocation still succeeded for up to 52 seconds, none after that; after a release most calls were still refused in the first minute and some were still refused four minutes later. The portal therefore says "within about 90 seconds" for a contain and "about 5 minutes" for a release. Slow to reopen and fast to close is the safe direction, but plan a release with that delay in mind.
- **Sessions are stopped in two stages.** The action itself stops up to 1000 sessions, most recent first, within the request's time budget, and says so when a limit cut the work. Containment then finishes in the background: a sweep right away when the first one was cut short, a second two minutes later, which catches a session that started on a host that had not yet applied the deny, and a third after fifteen minutes. Each sweep is one entry in the agent's history with what it found and stopped. Every sweep asks the service to stop each session of the last eight hours, ended or not, because no API says which are live; on the validation Runtime that was about 430 calls in 22 seconds.
- **The sweeper has a role of its own.** The sweeps are run by a separate function, the sweeper, fed by a queue. It runs under its own role, `AgenticAI-PortalContainment-Sweeper-<env>`, and in a cell it assumes a role of its own, `AgenticAI-PortalContainmentTarget-Sweep-<env>`. That role can read a Runtime's resource policy, stop a session, and list endpoints and the names of session log streams. It holds no `PutResourcePolicy`, no `DeleteResourcePolicy` and no tag read, so whatever the sweeper's code does, it cannot contain or release a Runtime. The session policy the sweeper adds when it assumes the role is a second layer, not the limit.
- **The sweeper has a partition of the audit trail of its own.** It writes its entries under `SWEEP#<Runtime ARN>` and cannot write where the entries lie that decide who holds a containment, which is `CONTAINMENT#<Runtime ARN>`. The containment function cannot write into the sweeper's partition. From the sweeper's partition only sweep entries are read, so nothing written there changes who holds a containment or holds a contain back. Sweeps recorded before the sweeper had its own partition stay where they are and are still shown in the history; nothing is migrated.
- **The sweep queue.** The queue's policy refuses a send by anyone but the containment function's role, a receive, delete or hide by anyone but the two functions' roles, and a purge by everyone, whatever a principal's own permissions allow. The containment role's own policy holds the send alone, so only the sweeper takes a message off the queue, and the sweeper cannot send. The sweeper still treats every message as untrusted: it takes no role, account or Region from a message and reads the Runtime's policy first. So the most a message can cause is one more sweep of an agent the portal is containing at that moment.
- **Two alarms watch the sweeps.** One when a sweep failed twice and was set aside in the dead-letter queue, one when the oldest waiting sweep has waited for an hour or more. `agenticai/portalAlarmTopicArn` names the topic to notify (see "Alarm topic for the sweep alarms"). A sweep that waits four hours is discarded.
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

Delete the stacks in reverse order: portal, then in each cell the containment, external reader and fleet reader stacks, then edge. The two Registries hold the system of record and are removed last and deliberately, if at all: the agent Registry when its records are no longer needed, and the discovery Registry after turning auto-detection off and deleting its records (see "Organization-wide inventory"). The teardown script refuses both by name. Use `scripts/agent_factory_portal_teardown.py` for the portal stack: its access-log bucket keeps receiving log deliveries for a while after the stack has emptied it, so a plain stack delete can fail on that bucket, and the log groups of the stack's provider functions are not stack resources. The script captures what the stack owns before deleting, retries after emptying exactly those buckets, and removes exactly those log groups. It also finishes a stack left in DELETE_FAILED by an event source mapping that is in fact gone, which happens under an execution role whose `portal` document was rendered before it allowed the read of a deleted mapping.

```bash
python3 scripts/agent_factory_portal_teardown.py --stack-name AgenticAI-AgentFactoryPortal-<env> \
  --expected-account <PLATFORM_ACCOUNT> --region <REGION>            # prints the plan
python3 scripts/agent_factory_portal_teardown.py ... --execute        # after reviewing it
```

`scripts/residue_inventory.py --global` lists what remains, including the distribution, the web ACL and its IP sets, and a secret of the portal that was left behind.

- The origin secrets are stack resources and are deleted with the portal stack. They are not kept for a recovery window, so their names are free for a redeployment.
- An alarm topic deployed from the example is a stack of its own. Deploy the portal stage without `agenticai/portalAlarmTopicArn` first, then delete the topic's stack: a topic deleted while the alarms still name it leaves them without a working action.
- A SAML application that was created for the portal in IAM Identity Center is removed in its console, as it was created there. Its assignments can be removed through the API.
- The tenant-tag guard is detached by deploying the `management` stage without the account in `agenticai/tenantTagGuardAccountIds`. Where that stage runs through the scoped execution role, take the account out of the role's document after the deployment, not before.

Changing the allow list updates the web ACL in place. The edge stack and the portal stack must not be replaced in one step: a web ACL cannot be deleted while a distribution uses it.

## Known limits

Everything this release leaves open, in one place, by area. What has not been proven on a live deployment is listed separately, under "Support envelope".

### Limits of the request path

- **The web ACL needs time to act.** It rechecks rates at intervals, so a flood passes for some seconds before it is blocked. Measured: 18 seconds at 50 requests a second, 46 seconds at 10 a second. Until then the route budgets and the functions' reserved concurrency are the bound, and one signed-in person who floods the read routes can make other people's reads fail: at 50 a second, a second person lost 11 of 90 reads in those seconds. Contain and release have budgets of their own and were not affected.
- **People behind one source address share a limit**, 900 API requests in 60 seconds by default. A flood from that address counts against it until the per-person rule has taken over, so the other people behind it can be limited for about a minute. This case was not measured: the measurement at 50 a second sent the second person's reads from another address. A large office behind one address can also reach the limit with nobody misbehaving; raise `agenticai/portalApiSourceRateLimit` for it, below 1,500.
- **The web ACL cannot check a caller key.** A request that carries a person's key counts against that person, whoever sends it and whether or not it carries a token. What protects a person is that nobody else is given their key. Someone who does come by it can keep that person over the limit for as long as they keep sending and the person's page keeps using that key. A key is renewed only by a rotation of the origin secret.
- **Who can work out a caller key.** Whoever reads the generation of the origin secret a key was made with can work out that key for a subject id they know, and the portal shows subject ids to signed-in people. The stack lets two roles read the secrets. The secrets carry no resource policy, so any other principal of the Platform account whose own policy allows reading them can read them too. The generation CloudFront sends can also be read from the distribution's configuration, which read-only policies grant. Keys are made with the next generation, which is in its secret only. After a rotation that generation is the one CloudFront sends: a key handed out before the rotation and still in use, in a page that was not loaded again, can then be worked out by whoever reads the distribution's configuration.
- **One person can hold up to four accepted keys.** The authorizer accepts a key made with any generation it holds. Someone who kept the keys of the last two rotations has three, and a fourth can be accepted for the minute or so of a rotation. That is up to four times the per-person limit. The limit per source address and the route budgets still apply. This is accepted as bounded.
- **The profile read is not limited per person.** A request for it carries no caller key yet. It is limited per source address and by a route budget of its own. A signed-in person who sends from two or more addresses can delay other people's profile read, which happens when they open the portal. Sessions that are already open keep working.
- **A rotation is a step of exactly one.** A larger step refuses API requests while the update runs, and synthesis cannot see the deployed generation to stop it. A stack that was deployed from an earlier commit of this work, while it kept three generations of the secret, takes the fourth in a deployment of its own, with the generation unchanged, before it rotates. Otherwise a key handed out during that first rotation can be refused for up to a minute.
- **What can still be refused around a rotation.** If the authorizer could not read the generation it makes keys with when it started, it tries once more and otherwise makes the key with the generation after it; while a rotation is under way, an authorizer of the configuration before it refuses such a key. With neither of the two read, the key is made with the generation CloudFront sends. Separately, an authorizer of the earlier configuration that starts while a rotation runs can no longer read the oldest generation, and answers a key made with it (handed out two rotations earlier, in a page never loaded again) with an error for up to a minute. Both follow from the template and the code and were not measured.
- **The gateway keeps a wrong answer for a minute.** An authorizer that has never managed to read the secret or the issuer's signing keys, that is throttled, or that times out answers with an error, and the gateway keeps that answer for that caller's header values for up to 60 seconds. A refusal is kept as long: a caller key that was refused stays refused for the same token and key until a minute has passed. The authorizer's reserved concurrency (50) is a judgement, not a measurement: what a person without a kept answer gets while a flood of distinct header values holds every execution environment has not been measured.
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
- **Workforce sign-in over SAML was validated with AWS IAM Identity Center only**, on a second environment. Not run: another SAML provider, containment by federated responders, turning the option off again, a person in more than two groups, and group values with spaces or punctuation, whose decoding rests on unit tests.
- **A federated user whose groups are longer than 2,048 characters cannot sign in.** The list is never cut. This limit is from the service documentation and was not provoked.
- **A role outlives a change of groups.** A change in IAM Identity Center reaches the portal at the person's next sign-in. An open session keeps its role for up to 8 hours, and a token that was already issued is accepted until it expires. Whether signing the user out of the user pool ends a session at once was not tested.
- **Sign out does not end the IAM Identity Center session.**
- **Amazon Cognito's own group of federated users is one of a person's groups for the API.** It gives nothing unless its name is a key of the role map or of the tenant map, and then it gives that role to every federated person. Synthesis does not refuse such a key.
- **Wording of the web application with the SAML option on.** The sign-in button still names Amazon Cognito, although the person signs in at IAM Identity Center, and the profile menu shows Amazon Cognito's own group as the person's groups, not the person's groups.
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
- **Thousands of live sessions are not measured.** The validation Runtime had a few hundred sessions in the eight-hour window. The sweeper's reach, about 17,000 sessions for one sweep at its cap, is calculated. What the view says for a Runtime with more sessions than one sweep reaches has not been observed.
- **What the permission boundary does not close.** IAM cannot restrict the content of a resource policy, so the permission that writes the deny statement could write any statement: whoever controls the containment function controls the invocation policy of every Runtime in the cells that opted in. The sweeper is no longer among them: neither its role nor the role it assumes in a cell can write a policy. Treat the portal's functions, their code and their roles as protected authorities of the Platform account. Alarm in each cell on a `PutResourcePolicy` or `DeleteResourcePolicy` on a Runtime by a role other than `AgenticAI-PortalContainmentTarget-<env>`, and on a `PutResourcePolicy` by that role whose statement is not the portal's. Each function uses its own role session name in a cell's CloudTrail: `portal-reader`, `portal-containment`, `portal-sweeper`.
- **What the sweeper can still falsify.** Whoever controls the sweeper's code can write a false sweep entry, and with it a false quiet time on the view. It can change neither who holds a containment nor a policy.
- **Who can still make a sweep disappear, or start one.** A principal that may change the sweep queue itself (its attributes, its policy, or the queue's existence: an administrator of the Platform account, or the role that deploys the portal) can make waiting sweeps disappear, as it can remove the sweeper; that is why those are protected authorities. A principal of the Platform account that may invoke Lambda functions can start the sweeper directly; it treats that event as it treats a queue message. The queue's own policy does not refuse the containment function's role a receive: that role's own policy does, by holding the send alone. A receive permission added to that role later would not be refused by the queue.
- **Who can lift a containment in the cell.** A principal of a cell account that may write a Runtime's resource policy can remove the portal's statement. The portal then reports the agent as not contained.
- **The audit partitions separate in one direction.** The sweeper cannot write where the holder of a containment is decided. The containment function's role can still write an entry that reads as a sweep into the Runtime's own partition, because IAM can condition a write on the partition and not on what an entry says. That role gains no authority by it: such an entry never changes who holds a containment and never stops a scheduled sweep. For a containment that began before the sweeper's first entry for that Runtime, it can show a false count or a false quiet time on the view.
- **A cell that has not deployed the sweeper's role** can be contained and released, and every background sweep there fails on record (see "Upgrading").
- **Other tenants' sweeps can wait.** A tenant with many contained Runtimes and very many sessions can delay the sweeps of others. The backlog alarm reports it. Without `agenticai/portalAlarmTopicArn` both alarms record their state and nobody is told.
- **The spans option exposes span content.** A role that can run a Logs Insights query on the spans log group can read prompts and tool output, not only session ids.
- **The reasons of the containment view rest on unit tests.** None of the seven states behind them could be staged in the validation accounts: the live checks saw the signal empty after a clean contain, and the page showing a reason that the check put into the answer. The sentence "the result of the contain is not on record" is also shown for a contain that failed after its statement may have been written; the remedy it offers is the right one.
- **Covered by unit tests only:** the rule for a repeated contain after its sweeps have run, the limits on reloads of the inventory, the bound of 2,000 entries on what a release reads, and the 48-hour limit on signing keys.
- **A sweep in flight during the upgrade to this release** can run once more, and leaves one more entry.
- **The scoped execution role** of the portal stage can read every event source mapping of the account and Region and tag any of them. The read cannot be scoped: for a mapping that no longer exists AWS Lambda authorizes it against every resource, and without it the deletion of the stack fails.

### Limits of the tenant-tag guard and of shared accounts

"Accounts shared by several tenants" under "Deploy" has the statements of the guard and, under "What the guard does not close", the full wording. In short:

- **A session tagged from outside the account passes as the tenant it names.** No service control policy can refuse it. Such a session can remove that tenant's tag from a Runtime and create for that tenant; it cannot take a Runtime over. A resource control policy on session tagging could close it and is not part of the guard.
- **A principal without a tenant tag is trusted.** A CloudFormation execution role without a tenant tag that several tenants deploy through creates for whatever tenant a stack names. Only a deployment role of its own, tagged with its tenant, keeps a tenant from creating for another.
- **A principal without a tenant tag cannot change or remove a tag that is there**, an administrator included, and is also refused when it sends again the value a resource already has. Whether CloudFormation sends unchanged tags again on an update was not measured.
- **Two spellings in one request** are held only in part. Measured on a Runtime that exists: its own tenant's request passes with its own tenant in both spellings, and was refused with another tenant's value under the other spelling. The reverse, and any such request in a create, were not measured. A create of a Runtime or a Gateway that names the tag only under another spelling is refused, whoever sends it.
- **A resource's own tenant can remove its tag.** The resource then names no tenant, and that tenant cannot put the tag back.
- **The statements about a principal's own tag constrain the value, not the target.** A tenant principal that may tag another tenant's role can give that role its own tenant.
- **A role that a tenant principal creates must carry that tenant's tag.** A stack that creates a role without it, for example through a custom resource, fails in a guarded account. `agenticai/tenantTagGuardProtectPrincipalTag=false` leaves those statements out, and the portal then reports the guard as not found.
- **The guard holds the tag of a Runtime and of a Tool Gateway.** It does not hold the tag of a Memory, a knowledge base, a bucket or a policy engine. The portal decides nothing from those today.
- **The statements name resources of the `aws` partition.** An organization in another partition needs them rendered for it; attached as rendered there, they are reported as not found.
- **Not measured inside a service control policy.** The statements were measured as the identity policy of probe roles. Amazon Bedrock AgentCore authorizes a create and its tags against the family taken literally (`runtime/*`, `gateway/*`), which is why three of the statements name `runtime/??*` and `gateway/??*`. Before the guard is attached to an account, check there that each role that deploys still creates a Runtime and a Gateway with the tag.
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

### Limits of the web application

- **A tab that was open before an upgrade** asks for files the upgrade removed. It does not show a page it had not opened until then; reload the tab.
- **A refused session on one route.** When the API refuses a session on a route other than the profile read, the sentence is on each affected card of the page and Sign out is in the profile menu. A deployment in that state is a faulty one. The page that showed the sentence does not reload again for a later refusal; the next page load starts over.
- **A stuck caller key costs profile reads.** If the gateway refuses the key it has just handed out, every refused request causes one read of the profile. The per-address limit counts them.
- **After a repeated contain that was answered at once**, the line about the background sweeps disappears from the card when the read after it fails, until a read succeeds.
- **Account ids are masked by a rule on twelve digits.** Identifiers and image addresses are shown through rules of their own; a twelve-digit run inside an identifier that is quoted in a sentence can still be masked.
- **Against an API of an earlier release**, which sends no signal on the containment view, the page offers "Stop remaining sessions" only for a containment that the API marks as partial and not quiet, and otherwise says that it cannot tell.
- **Smaller wording gaps.** A card that shows a failure's cause alone can end without a full stop. A non-empty list of data-access findings does not say beside it that the comparison was partial; the list of what was left out is on the page below. The three reasons the guard can be "not found" for are worded with one sentence. After the sign-in redirect is loaded a second time, the portal opens at its start page and not at the page that was asked for. Within the hold after an action, the state card cannot tell a late read of the earlier state from a reversal by another person; it labels the state as the one the action verified.

### Limits of deployment and operation

- **The upgrade to this release interrupts the web application** while the portal stack updates. How long was not recorded.
- **The account needs room for reserved concurrency:** 70 concurrent executions read-only, 80 with governed actions, 105 with containment, beside the 100 that AWS Lambda keeps unreserved.
- **The upgrade adds a custom attribute to an existing user pool**, in place. Amazon Cognito does not remove a custom attribute, so a rollback leaves it there, unused.
- **The portal API and the tenant-tag guard are of one commit.** A portal of an earlier build reports an account that carries a newer guard as not found, and the reverse.
- **The `portal` execution document is nearly full** (6,108 of the 6,144 characters a managed policy holds). What the portal stage needs beyond it goes into `portal-extension`. That document holds no permission to update a secret in place: a release that changed the description of a kept secret would need the action added, and its update would fail without it. This was not tried.

## Support envelope

The portal follows the blueprint's rule: the support claim stops at the tested boundary. The validated Region and identity options are recorded in README section 15 once the live evidence for a release exists; a different Region or identity source is a new validation target. What was run, with its figures, is recorded in `docs/evidence/`:

| Record | What it holds |
| --- | --- |
| `agent-factory-portal-read-only-milestone.md` | The read-only portal, and governed registration and approval |
| `agent-factory-portal-inventory-and-containment.md` | Organization-wide inventory, incident containment with background sweeps, the hand-off to Amazon CloudWatch Omni, the external inventory reader, life after approval, and the items that record left open |
| `agent-factory-portal-open-items.md` | Those open items: what was closed, with the figures, and what is still not validated |

### Validated live

On a deployment in one Region, deployed through the scoped CloudFormation execution roles, with Amazon Cognito sign-in for local users with TOTP and, on a second environment, workforce sign-in over SAML:

- The upgrade of a deployed portal to this release, through the scoped execution roles, in two steps: first the cell's containment stage and then the portal stage, for the sweeper's own role and the scoped reads; later the edge stage, the second execution document and then the portal stage, for the API behind the distribution. A second environment was created from nothing with the same build, switched to workforce sign-in, and removed again.
- The request path: the API's own endpoint refuses every request without the origin secret; the profile read hands out the caller key; every other route refuses a missing, foreign, guessed or altered key at the gateway; a person in no persona group reaches no function but the profile read; the body rule; the web ACL's limits under a flood, with the figures under "Request path".
- Tenant-scoped reads, with the header, the 404 for another tenant's items, references, the scoped export and the notice.
- The sweeper under its own role, with its event source mapping on after the upgrade, and the containment view's signal.
- The state card under delayed, failed and stale reads, the profile gate, and the API's sentence on a failed download, in a browser.
- Security posture in a cell account where the five services are on, with the "not granted" twin; data access; the report on shared accounts for an account without the guard; the answer for effective access per tool, for every agent of the fleet (one layer, the five others named, nothing guessed); the golden-path catalog and "my agents".
- The earlier checks of the read-only portal, governed actions, inventory, lifecycle and containment, again, through the distribution and with the caller key.
- Workforce sign-in over SAML through AWS IAM Identity Center: roles and tenants follow the group ids; nobody can write their own groups; the switch replaces the app client and leaves the user pool; a local user's earlier tokens are worth nothing after the switch; the web application signs a federated person in. "Sign-in options" has what was seen.

### Not validated live

Do not rely on these beyond their unit and conformance tests:

- A sweep that fails twice (the dead-letter queue and its alarm), the alarm on waiting sweeps, and the delivery of both to a topic.
- A Runtime with thousands of live sessions.
- The tenant-tag guard attached to a shared account as a service control policy, and the portal reporting that account as verified.
- Microsoft Entra ID sign-in. It stays on unit and conformance tests, by a decision of the blueprint's owner.
- With workforce sign-in over SAML: containment by federated responders, turning the option off again, a person in more than two groups, the 2,048 character limit, group values with spaces or punctuation, and any SAML provider other than AWS IAM Identity Center.
- A rotation of the origin secret on a deployed stack.
- A portal of this release against a cell that has not redeployed its containment stage: the failed sweeps with the redeploy hint.
- The read-scope opt-out (`agenticai/portalReadScope=fleet`).
- The verdicts of effective access per tool against a Tool Gateway whose policies are known in advance: the check that compares the two was skipped, because no such gateway was set up.
- The pre-promotion check on an engine that only logs: no Tool Gateway of the validation environment has one, so every check answered that it does not apply.
- Amazon Inspector's read of a container image (the validation Runtime is deployed from code), and a GuardDuty finding that names a Runtime's role (none existed, and one cannot be provoked on demand).
- Golden-path adoption for agents that declare a golden path, and the latest pipeline execution in "my agents": no agent of the validation environment declares a golden path, and none of the agents listed has a cell with a pipeline configured.
- The upgrade's interruption as a measured time, a rollback, a deployment from a pipeline, and a production deployment.
- Cost, release approval and proposals, which are in progress (see "Roadmap").

### What became of the items earlier releases left open

The record `agent-factory-portal-open-items.md` goes through them one by one. In short:

| Item | State | See |
| --- | --- | --- |
| The API endpoint was reachable from the internet, and one signed-in person could degrade the read routes and, above about a hundred requests a second, contain and release | Closed. The API is behind the distribution and its web ACL, with a limit per person and per source address. What remains is the time the web ACL needs to act | The record, "The request path" and "Flooding"; "Limits of the request path" |
| The sweeper ran under the containment function's role | Closed. It has a role of its own, and a partition of the audit trail of its own | The record, "The sweeper's own role and the containment view" |
| Reads were not scoped by tenant | Closed. Reads are scoped by tenant by default | The record, "Reads scoped by tenant" |
| The containment view did not say whether containing again is worth it; the state card could lag its action; a failed download showed a status only; a failed profile read left a session without roles | Closed | The record, "The sweeper's own role and the containment view" and "Browser" |
| In a shared account the tenant tag is an authority that the account must guard | Built: an opt-in service control policy, and its state reported by the portal. Not validated live with the guard attached | "Accounts shared by several tenants"; "Not validated live" |
| Findings of the account's security services were not built | Closed | The record, "Security posture, data access, policy views, developer views, shared accounts" |
| Workforce sign-in over SAML was not validated | Closed for AWS IAM Identity Center. The option was corrected first (the user pool attribute, a workforce app client), and then validated on a second environment | The record, "Workforce sign-in over SAML"; "Limits of sign-in" |
| Microsoft Entra ID sign-in was not validated | Open by decision: unit and conformance tests only | "Limits of sign-in" |
| The dead-letter path and both alarms, a Runtime with thousands of live sessions, and a production deployment were not validated | Still not validated | "Not validated live" |
| The permission that writes the deny statement cannot be limited to that statement; the queue and the sweeper's invocation are protected authorities; the two-person rule depends on the identity provider; a resource policy has no conditional write; other tenants' sweeps can wait; the scoped execution role reads every event source mapping | Still open, each for the reason given there | "Limits of incident containment" |
| Organization-wide telemetry through the Omni hub | Still open. Not started | "Roadmap" |
| Cost by allocation tag | In progress | "Roadmap" |

### Running the live checks

The live modules are `tests/integration/test_agent_factory_portal*.py`; each is opt-in and says in its header which variables it needs. They call the API through the distribution (`PortalApiBaseUrl`), send the caller key the profile read hands out, and pace themselves below the web ACL's limits. The modules that change something for a while (an alarm's state, the sweeper's event source mapping, a containment) write each change to a state file before they make it. A run that was killed is put back with `python3 tests/integration/portal_live_recover.py <state file> --execute`; without `--execute` the command lists what is pending and how to do each by hand, and a module refuses to start while such a file is left. The recovery command has run against stand-ins only. It lifts a containment with the cell's credentials, so the portal's history still says "contained" until the next contain, and it does not remove a draft registration that a killed run of the edge module left. The six earlier modules keep their own cleanup, which is tried once. `scripts/agent_factory_portal_validation_runtime.py` creates and removes a validation Runtime for the containment, operations and scale modules; it is a dry run unless `--execute` is given.

## Roadmap

| Milestone | Built | In progress | Left out, and why |
| --- | --- | --- | --- |
| Hardening | The API behind the web distribution's web ACL, with a request limit per person and per source address; a role of its own for the sweeper; reads scoped to the tenants a team holds; the tenant-tag guard as an opt-in service control policy, with its state reported (not yet validated live with the guard attached) | | A record in the cell of every change the portal made there: not started. A deployment without a public API endpoint, and an automatic rotation of the origin secret: left out of this design. A resource control policy against session tags from outside a shared account: it needs the policy type enabled on the organization and a decision on how tenants are assigned to people |
| Policy and access | Effective access per tool for each agent; the check before a policy engine is switched from logging to enforcing | Release approval with the evidence beside it; proposals for a policy mode change and for tool subscriptions, as change descriptors | A pull request opened by the portal: by a decision of the blueprint's owner, the portal holds no repository credential. Reading a cell's engine mode and subscribed tools from a file under source control, so that a pull request alone can change them: it changes the Workload pipeline, and that could not be validated without changing pipelines the validation environment shares. Today both are context values of the cell's pipeline. Editing policy text in the portal: the blueprint derives policy text from tool records and subscriptions |
| Security posture | Findings of the account's threat detection and posture services as inputs to the risk level; data access, declared against observed | | Enabling or configuring a security service: an organization and landing-zone change. Reading an aggregated or delegated administrator view; posture history; any action on a finding |
| Developer experience | Golden-path catalog with versions and support windows, onboarding intake that produces the descriptor and the pull request text, "my agents" with pipeline status | | Repository creation from a golden path, pull request and check status, and verifying the declared golden path against the repository or the image: all need a source repository connection, which the portal does not hold |
| FinOps and product metrics | | Cost by allocation tag, budgets, tag coverage | The other platform product metrics of README section 7 |
| Lifecycle | | | Owner reassignment as a governed action; reminders before a review date: not started |
| Organization telemetry | | | A reader role in the Omni hub account, so the observed-only check covers the whole organization: not started |
| Representative fleet and delegated access | | | A fleet of representative cells for canarying platform changes, and an optional implementation profile for per-user tool authorization: not started |

A milestone is part of the tested envelope only once it is validated live. What is in progress is not described in this guide until it is built and validated.

## Provenance

The web application is derived from the Agentic Governance Platform (Apache-2.0) and is maintained independently here. See `apps/agent-factory-portal/NOTICE` and `apps/agent-factory-portal/THIRD_PARTY.md`.
