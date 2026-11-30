# Agent Factory Portal, closing the open items: live evidence

Recorded 2026-11-29 and 2026-11-30. Region `eu-west-1` (edge stage in
`us-east-1`). One organization management account, one Platform account that
also hosts a cell, and one Workstream cell account in another organization.
The environment is named `nonprod`. Account ids, the external id, resource ids
and addresses are kept outside source control.

This record answers the items that
`agent-factory-portal-inventory-and-containment.md` left open, in its paragraph
"Left open, and stated in the documentation" and in its list "What this record
does not cover". The work was deployed and checked in two steps:

- **Step 1**, deployed 2026-11-29 01:05 UTC: reads scoped by tenant; a role of
  its own for the background sweeper, with a partition of the audit trail of
  its own; the signal on the containment view that says whether containing
  again is worth it; the profile gate and the API's sentence on a failed
  download; the user pool attribute that holds a federated user's groups.
- **Step 2**, deployed 2026-11-30 01:05 UTC from a clean checkout: the API
  behind the web distribution, with the gateway authorizer, the origin secret
  and the caller key; the web ACL's request limits for the API; security
  posture and data access; effective access per tool and the pre-promotion
  check; the golden-path catalog, "my agents" and the onboarding intake; the
  report on accounts that several tenants share.

Workforce sign-in over SAML was then validated on 2026-11-30, 01:27 to 02:32
UTC, on a second environment that was created from nothing with the build of
step 2 and removed afterwards.

Several items are still not validated. They are listed under "Not validated
yet", and nothing in that list may be read as proven.

## Method

- **Deployment.** Every stack was created or updated through a CloudFormation
  role that holds only the rendered execution documents: `portal-cell` in the
  cell account, `portal` and, from step 2, `portal-extension` in the Platform
  account. Step 2 was built and deployed from a clean checkout of its commit.
- **Sign-in.** Real in every check. In the two steps: an Amazon Cognito user
  pool with local users and TOTP, as users of the run. In the SAML run: people
  of the IAM Identity Center directory, created for the run.
- **Live modules.** `tests/integration/test_agent_factory_portal*.py`, run
  against the deployed portal. From step 2 they call the API through the
  distribution, send the caller key that the profile read hands out, and pace
  themselves below the web ACL's limits. A module that changes something
  writes the change to a state file first.
- **Flood measurement.** A script sent a flood as one signed-in person and,
  beside it, one read a second as a second person. The module's own flood is
  10 requests a second from one address. The measurement at the rates of the
  previous record (50 a second) sent the flood over IPv4 and the second
  person's reads over IPv6, so that the limit per source address could not be
  what limited the second person.
- **Browser.** A real browser against the deployed site, signed in as users
  of the run, which the run removed afterwards. Reads of the containment state
  were delayed, aborted or answered with the earlier state inside the browser;
  nothing on the deployment was changed for that.
- **Workforce sign-in.** AWS IAM Identity Center of the organization, with
  its own directory as the identity source. A customer managed SAML 2.0
  application was configured for the second environment's ACS URL and
  audience, with the attribute mappings Subject, email and groups
  (`${user:groups}`), and six test users in groups named for the run were
  assigned to it. The application's configuration and the users' passwords
  have no public API and were set in the console. Everything was removed
  afterwards.
- **Security services.** For the posture check, the owner of the cell account
  enabled the services on 2026-11-29: Amazon GuardDuty with AI Protection, AWS
  Security Hub CSPM with the AI Security Best Practices standard, Amazon
  Inspector (ECR scanning), an IAM Access Analyzer external-access analyzer,
  and AWS Config recording AgentCore Runtimes. The portal enabled nothing.

## What was deployed

| Step | Stage or step | Account | How | Result |
| --- | --- | --- | --- | --- |
| 1 | `agent-factory-portal-containment` | Cell | Redeployed first, through the scoped cell role, with its execution document unchanged | Complete. The new role for the sweeper in the cell trusts only the sweeper's role of the Platform account (exact ARN, external id) |
| 1 | `agent-factory-portal` | Platform | Updated through the scoped role, with its execution document unchanged | Complete. The update ran in the designed order: sweeper role created, queue policy updated, sweeper function updated, containment policy updated. Afterwards the sweeper's event source mapping was `Enabled` (`USER_INITIATED`), the user pool had gained the custom attribute in place, and the app client id had not changed |
| 2 | `agent-factory-portal-edge` | Platform, `us-east-1` | Updated in place | Complete. Only the web ACL's rules and logging changed. The allow list did not |
| 2 | Second execution document, `portal-extension` | Platform | Created and attached to the scoped execution role | Done |
| 2 | `agent-factory-portal` | Platform | Updated through that role | `UPDATE_COMPLETE` on the first attempt: the authorizer function, three generations of the origin secret at generation 1 (1, 2 and 3), the `/api/*` behaviour on the distribution, and a same-origin `config.json`. The sweeper's event source mapping stayed `Enabled`. The app client id did not change (local sign-in) |
| 2 | `agent-factory-portal`, a second environment | Platform | Created from nothing through the same scoped role, with the same build | `CREATE_COMPLETE` on the first attempt |
| SAML | The second environment | Platform | Deployed again with the SAML metadata URL and with the role map and the tenant map keyed by group id | `UPDATE_COMPLETE`. The app client was replaced (a new client id). The user pool was not |
| SAML | The second environment | Platform | Torn down after the run | Its stack, user pool, distribution and temporary Registry are gone. IAM Identity Center is back to what it held before: no test user, group or application is left |

After the update of step 2: the site answers 200; `GET /api/v1/health` through
the distribution answers 200; `GET /api/v1/users/me` and `/api/v1/agents`
without a token answer 401 `{"message":"Unauthorized"}`; the API's own endpoint
answers 401 without the origin header and 403 with a wrong one.

## Checks

| Module | Step 1 | Step 2 |
| --- | --- | --- |
| `tests/integration/test_agent_factory_portal.py` | 14 | Run again |
| `tests/integration/test_agent_factory_portal_actions.py` | 6 | Run again |
| `tests/integration/test_agent_factory_portal_inventory.py` | 10 | Run again |
| `tests/integration/test_agent_factory_portal_read_scope.py` | 28, one of them an opt-in check that was skipped | Run again |
| `tests/integration/test_agent_factory_portal_lifecycle.py` | 9 | Run again |
| `tests/integration/test_agent_factory_portal_containment.py` | 22 passed, 1 opt-in check skipped | Run again |
| The six modules above together | 90 checks. First run: 2 failed and 2 opt-in checks were skipped (see "Test defects, and one result that is not explained") | 88 passed, 2 opt-in checks skipped, through the distribution and with the caller key |
| `tests/integration/test_agent_factory_portal_edge.py` | | 10 of 10 passed |
| `tests/integration/test_agent_factory_portal_posture.py` | | 6 of 6 passed |
| `tests/integration/test_agent_factory_portal_data_access.py` | | 5 of 5 passed |
| `tests/integration/test_agent_factory_portal_policy_access.py` | | 4 passed, 1 skipped |
| `tests/integration/test_agent_factory_portal_shared_accounts.py` | | 4 of 4 passed |
| `tests/integration/test_agent_factory_portal_developer.py` | | 4 passed, 1 skipped, after one constant of the test was corrected |

On the second environment:

| Module | Mode | Result |
| --- | --- | --- |
| `tests/integration/test_agent_factory_portal_actions.py` and `..._lifecycle.py` | Local sign-in, against the fresh environment, through its distribution | 15 passed |
| `tests/integration/test_agent_factory_portal_federated.py` | Local sign-in | 3 passed, 7 skipped (the SAML checks) |
| `tests/integration/test_agent_factory_portal_federated.py` | SAML, as committed | 6 passed, 1 failed, 3 skipped. The failure is an assertion of the test (see "Test defects, and one result that is not explained") |
| `tests/integration/test_agent_factory_portal_federated.py` | SAML, with that assertion corrected | 6 passed, 4 skipped |

The two opt-in checks that were skipped in both steps are the read-scope
module's check of the opt-out (it runs only against a portal deployed with
`agenticai/portalReadScope=fleet`) and the containment module's check for an
account shared by several tenants (it needs cells of several tenants in the
validation Runtime's account, as in the previous record). The check skipped in
the policy access module compares a validation Tool Gateway with expected
decisions, and none was set up. The check skipped in the developer module
compares an agent's latest pipeline execution with AWS CodePipeline, and no
agent was named for it.

### The request path (step 2)

| Positive | Negative twin |
| --- | --- |
| The profile read, with a token and no caller key, hands the person a key of 43 characters, with `Cache-Control: no-store`. A renewed token is handed the same key | Every other route without a key: 401, at the gateway |
| A read with the person's own key is served | With another person's key, a key nobody was handed, the token's subject, the own key in another case, the own key cut short, the own key with one character more, and an empty key: 403 each, at the gateway |
| A person in a persona group is handed a key and served | A signed-in person in no persona group is handed no key and reaches no function but the profile read |
| Requests through the distribution are served | The API's own endpoint answers nobody: nine variants (the health route, the profile and a read; with and without a token and the key; with no origin header, a wrong one, an empty one, and the caller key in its place) were all answered 401 or 403 at the gateway |
| A body over 8 KB reaches the API on an API path. A registration of 10,733 bytes was created (201) and removed again | The same body on a path of the web application, and on an API path written in a roundabout way, is blocked at the edge (403) |
| Other spellings of the profile path are the profile: a doubled slash, an encoded letter, a query string | A trailing slash, capitals and a path parameter are refused at the gateway (401), and a path that climbs to another route at the edge (403). None reached another read without the key |
| An answer given to one person is never served to another: in 15 rounds of two people asking the same addresses in turn, no answer of the API came from the distribution's cache | |

### Flooding (step 2)

The module's flood, 10 reads a second for 120 seconds by one person, with a
second person reading once a second beside it:

- The web ACL's first 429 came after 46.4 seconds. Of the flooder's 1,200
  requests 464 were served and 736 answered 429.
- The second person was served 120 of 120.
- The flooder was served again 49.6 seconds after stopping.
- 400 requests with a caller key nobody was handed: 400 refused 403 at the
  gateway. The reader beside them was served 75 of 75.
- 600 requests in six seconds at the API's own endpoint: 600 refused.
  Meanwhile 21 of 21 requests through the distribution were served.

The measurement at the rates of the previous record:

| | Reads, 50 a second for 90 s | Contain route, 50 a second for 90 s | One guessed key, 400 in a minute | A new guessed key for each request, 50 a second for 30 s |
| --- | --- | --- | --- | --- |
| Requests sent | 4,500 | 4,500 | 400 | 1,500 |
| Answered by the API | 575 served | 949 (422: the body held no reason) | none | none |
| Refused 403 at the gateway | | | 398 | 1,500 |
| Answered 429 by the web ACL | 3,588 | 3,551 | 2 | none |
| Answered 429 by the gateway's route budget | 337, before the web ACL began | none | none | none |
| The web ACL's first 429 | second 18.2 | second 19.0 | second 59.7 | |
| The second person, during the flood | 79 of 90. The 11 refused were the shared read budget, in the first seconds | 90 of 90 | 60 of 60 | 30 of 30 |
| The second person, before and after | 30 of 30, 60 of 60 | | | |
| The flooder served again | 69.2 s after the flood | | | |

Before this change, as the previous record states: one signed-in person who
sent tens of requests a second degraded everybody's reads for as long as they
sent, and above about 100 a second the contain and release routes.

What the figures do not show: a second person behind the same source address
as a flood of 50 a second. The measurement kept the two on different addresses
on purpose.

### Reads scoped by tenant (step 1, and again in step 2)

| Positive | Negative twin |
| --- | --- |
| The profile says what each person reads: a developer and a read-only user their tenants, security and platform the fleet | Without a token: 401. The read-only user holds no authority |
| Every answer to a mapped caller says how it was scoped: in a header on JSON routes, on a 404, on a route's own 403 and on both downloads, and in the aggregate documents and the evidence document | The header is absent on a 401 and on the health route |
| The agents a scoped person lists are a part of the fleet's, and differ between the two scoped people. In the browser run the developer listed 3 of the fleet's 12 agents | An agent of another tenant is not found on the agent route and on the eight routes under it (404, with the body of an id that does not exist), and is read by its own tenant's reader and by security |
| A Tool Gateway of another tenant that an agent of the caller links to is a reference: its policy mode and the subscribed tools | A Tool Gateway of another tenant with no such link is not found on its four routes (404), and is read by security |
| The fleet summary of each of four people adds up to what the same person lists; fleet health lists the cells of the tenants held; the access graph and the Omni read name nothing outside the person's inventory | A principal that only another tenant's agents name is not found |
| The CSV and JSON exports hold exactly what the person lists, and a scoped export is named `agents-scoped-<date>` | |
| A registration, its detail and its history are read by its tenant | The other tenant gets 404 with the body of an id that does not exist |

### The sweeper's own role and the containment view (step 1, and again in step 2)

The containment module ran against a validation Runtime tagged for the
purpose, as in the previous record. Its 22 checks include:

- The background sweeps of a contain are entries in the sweeper's own
  partition of the audit trail, the second sweep is the entry the view
  returns, that partition holds nothing but sweeps, and no sweep of the contain
  lies in the Runtime's own partition.
- The containment view carries the three fields of the signal for every role:
  empty before a contain; after a contain no reason and a wait of at most 15
  minutes, for a responder and for a reader without authority; empty again
  after the release. A contain's answer says how many sweeps it meant to
  schedule, and the stored entry says the same. The evidence document read
  while the agent is contained carries the reason fields.
- Six read-only probes of what is deployed: the sweeper runs under a role of
  its own; that role cannot assume the cell's containment role, and the
  containment role cannot assume the cell's sweep role; each of the cell's two
  roles trusts one principal and the external id, and the sweep role holds no
  policy write and no tag read; the sweep queue's policy admits one sender,
  admits no receiver but the two functions' roles, and refuses a purge; the
  sweeper's event source mapping is `Enabled`; each role writes only its own
  partition of the audit table.

The probes read policies and ask the IAM policy simulator. They show what the
deployed policies say. A call that the service refuses under the deployed
roles was not made.

### Security posture, data access, policy views, developer views, shared accounts (step 2)

| Positive | Negative twin |
| --- | --- |
| An agent of the cell that granted the posture reads is told what each service holds. For the agent the module looked at: Amazon GuardDuty enabled with AI Protection and no finding on its role; AWS Security Hub CSPM enabled, one failing control of high severity on the Runtime, which is its risk reason; AWS Config enabled, one rule evaluated the Runtime and found it noncompliant; IAM Access Analyzer enabled, no external access; Amazon Inspector not applicable, because the Runtime is deployed from code | An agent of the Platform account's cell, which did not grant the reads, is asked nothing: every service reads "not granted" and no reason is raised from them |
| The security role is sent the findings | A developer and a read-only user are sent the states and counts and no finding |
| The fleet's posture sources say of each account what an agent's view says | An agent in an account with no reader answers with the reason, not with an error |
| The role of an agent in the granting cell was read: one policy, one bucket (the code artifact), a guardrail with a sensitive-information policy, no finding, and a comparison marked as partial with what was not evaluated listed. Four reads in a row carried one time of assessment | An agent of the cell that did not grant the read says so and holds nothing observed |
| An approver is sent the names of the role and the stores, as the security role is | A developer and a read-only user are not |
| Effective access per tool answers for all 13 agents of the fleet: one layer, the same five layers named as not evaluated, and a role that is not known is never taken for the one a permit names | An agent of a tenant the caller does not hold answers as an id that does not exist |
| The pre-promotion check answers for every Tool Gateway | All 15 answered "not applicable": no engine of this environment is in `LOG_ONLY`, and nothing was read for them |
| The golden-path catalog lists the blueprint's five golden paths, each with version 1.0.0 supported | |
| Adoption is counted over the agents each person reads (13 for security, 3 for the developer, 2 for the read-only user) and adds up | All of them declare no golden path, so no other class was counted |
| "My agents" is a filter over what the caller reads: 3 of 13 for security, 3 for the developer, 2 for the read-only user | It lists nothing for the platform user, whose group holds no tenant by name and owns no agent. No listed agent has a pipeline to read: the rows say "no cell" or "no pipeline configured" |
| A fleet reader is told of the account that two tenants share, and that the tenant-tag guard was not found on it: none of the nine statements is attached | A developer and a read-only user, who read at most one of its tenants, are told of no shared account. An agent's containment view says of its account what the list says |

### Workforce sign-in over SAML

On the second environment, through AWS IAM Identity Center.

| Positive | Negative twin |
| --- | --- |
| Roles follow the groups: a person in a group mapped to the security role got `security`, one in a group mapped to the developer role got `developer`, each with the tenant of the tenant map | A person in a group that maps to no role signs in and is answered 403 by the profile read. A person in no group at all is refused by IAM Identity Center itself, and so is a person who is not assigned to the application ("No access") |
| The groups arrive as the API reads them. IAM Identity Center sends group ids, not names, in `${user:groups}`. Amazon Cognito stored the bare id for a person in one group, with no brackets, and `[<id>, <id>]` for a person in two | |
| A federated person is signed in and holds tokens | No access token of a federated user can write `custom:groups`: three kinds of access token were tried, each was refused, and the attribute was unchanged |
| The switch to SAML replaced the app client and left the user pool | A local user's tokens from before the switch are worth nothing: the write of the attribute and the refresh with the old client id are refused, because that client no longer exists, and the old refresh token is refused on the new client |
| In local mode, before the switch, a local user signs in | That user cannot write `custom:groups` |
| Signing in through the portal's own web application, in a browser, works | |

Also seen in this run:

- A change of groups in IAM Identity Center reaches the portal only at the
  person's next sign-in. An open session keeps its role until its tokens can no
  longer be renewed, up to 8 hours with the stack's settings.
- Signing out of the portal leaves the IAM Identity Center session alive.
- The user pool profile of a federated person is keyed by the IAM Identity
  Center user name.
- Amazon Cognito puts every federated user into a group of its own, named after
  the user pool and the provider. The API lists it among the person's groups.

Not run in SAML mode: containment by federated responders. The cell holds the
containment stage of the first environment only.

### Browser

| Flow | Result |
| --- | --- |
| Step 1: the follow-ups, as a `security`, a `developer` and a `platform` user | 100 of 100. The developer's notice names the tenants read, the fleet page heads its totals "Your tenants", no "My tenants" switch is offered, and the address of another tenant's agent shows the not-found state and says nothing of hidden items. Three failed profile reads show the gate, with Retry and Sign out and nothing of the portal behind it; one failed read shows no gate; a user in no group gets the gate with the API's sentence. A failed evidence download and a failed export show the API's sentence, and the files that are saved carry the fleet's or the scoped name. Four contain and release cycles (untouched, first read delayed, first reads aborted, first read stale): the card reads "Contained" or "Not contained" as soon as the action answers, says that this is as the action verified while the read is perturbed, and settles within 35 seconds; the statement was read from the cell at each step. The only writes issued were one contain and one release per cycle |
| Step 2: a look at the new screens at 1440 px | 24 of 24. The fleet page's sections "Posture sources" and "Shared accounts"; an agent's Security posture, Data access and Tool subscriptions tabs; golden paths, with five listed; a Tool Gateway's page; my agents; onboarding. No page error, no console error, no horizontal overflow, and no full account id on any page |

## Test defects, and one result that is not explained

1. **A test that expected the old answer.** In the first run of step 1 a
   lifecycle check expected 403 where the API now answers 404: an approver who
   acts on a record of a tenant they do not hold is answered as for an id that
   does not exist. That is the design. The test was updated, and passes in the
   run of step 2.
2. **A list in a test that was one word short.** In the first run of step 2
   the developer module failed one of four checks: the support class
   `not_released` was missing from the test's list of classes. The API was
   right. With the constant corrected the module passed.
3. **A count in a test.** The federated module, as committed, failed one check
   in SAML mode: it expected exactly two groups for a person in two groups.
   Amazon Cognito also puts every federated user into its own group, so the API
   lists three. With the assertion corrected in a copy, the module passed (6
   passed, 4 skipped). The corrected assertion was not yet in the repository
   when this record was written.
4. **Not explained.** In the first run of step 1 one containment check, the
   one that plants a statement with the portal's identifier that denies
   nothing, saw 3 of 12 invocations still refused. It did not reproduce when
   the module was run again (22 passed). It is consistent with a release from
   earlier in the same run that was still spreading, host by host. That is not
   proven.

## Found by the SAML run

Recorded as defects to be fixed. None was fixed in code when this record was
written:

- The operator guide told operators to map group names. It now says group ids,
  with the steps.
- A comment in the identity construct says that the SAML attribute carries
  group names.
- The API passes Amazon Cognito's own group of federated users through as one
  of the person's groups. That is harmless unless its name is a key of the role
  map or of the tenant map.
- The web application shows only that group as the person's groups, and words
  the sign-in button for Amazon Cognito although the person signs in at IAM
  Identity Center.
- The assertion of the federated module named above.

## The open items of the previous record, one by one

| Item | State now | Rests on |
| --- | --- | --- |
| The sweeper runs under the same role as the containment function | Closed. The sweeper has a role of its own, the role it assumes in a cell holds no policy write, and it writes its own partition of the audit trail | Step 1: deployment, containment module |
| The permission that writes the deny statement cannot be limited to that statement | Open. IAM cannot restrict the content of a resource policy | Guide, "Known limits" |
| A principal that may change the sweep queue itself, or invoke the sweeper, is a protected authority of the Platform account | Open, by design | Guide, "Known limits" |
| The API endpoint is reachable from the internet, and one signed-in user can degrade the read routes and, above about a hundred requests a second, the emergency routes | Closed, with a remainder. The API's own endpoint refuses every request without the origin secret, and a flood is limited per person and per source address. The remainder is the time the web ACL needs to act: 18 to 46 seconds in these runs, during which the route budgets are the bound | Step 2: request path, flooding |
| A tenant with many contained Runtimes and very many sessions can delay other tenants' sweeps, which the backlog alarm reports | Open. The alarm's delivery is not validated yet | |
| In a shared account the tenant tag is an authority that the account must guard | Built, and not validated live. The guard is an opt-in service control policy of nine statements, checked request by request in the IAM policy simulator, and the portal reports its state. Live so far: the report for an account without the guard | Step 2: shared accounts module |
| Reads are not scoped by tenant | Closed. Reads are scoped by tenant by default | Step 1: read-scope module, browser |
| The two-person rule is as strong as the identity provider's guarantee of one subject per person | Open | |
| The scoped execution role can read every event source mapping of the account and Region and tag any of them | Open, unchanged | |
| A production deployment of these stages | Not validated | |
| Organization-wide telemetry | Open. Not started | |
| The Entra ID and SAML sign-in options | Microsoft Entra ID stays on unit and conformance tests, by a decision of the blueprint's owner. SAML: closed for AWS IAM Identity Center. The option was corrected first (a user pool attribute for the groups, added to the deployed user pool in place, and a workforce app client), and sign-in was then validated on a second environment | Step 1: deployment. "Workforce sign-in over SAML" |
| Two tools changing the same Runtime resource policy at the same moment | Open. The service offers no conditional write | |
| A Runtime with thousands of live sessions | Not validated. A live module and a helper script exist; the run has not started | |
| The path of a sweep that fails twice, the alarm on waiting sweeps, and delivery to a topic | Not validated. A live module and an example topic exist; the run had not finished when this record was written | |
| The session policy on the sweeper's role assumption: unit tests only | Superseded. The limit is the sweeper's role, and the session policy is a second layer | Step 1 |
| The rule for a repeated contain after its sweeps have run, the limits on reloads of the inventory, the bound of 2,000 entries on what a release reads, the 48-hour limit on signing keys: unit tests only | Unchanged | |
| The state card lagged a successful contain in one browser run | Closed. The card follows the result the action verified | Step 1: browser, 100 of 100 |
| Cost by allocation tag and findings of the account's security services: not built | Findings of the security services: built and validated. Cost: in progress, not validated | Step 2: posture module |

Three smaller follow-ups of that release were closed with step 1 and are in
the browser run above: the signal on the containment view, the API's sentence
on a failed download, and a failed profile read that used to leave a session
without roles.

## Not validated yet

- The dead-letter path of the sweep queue, and both alarms notifying a topic.
  The run had not finished when this record was written.
- A Runtime with thousands of live sessions. Not started.
- The tenant-tag guard attached to a shared account as a service control
  policy, and the portal reporting that account as verified. In progress.
- Microsoft Entra ID sign-in: unit and conformance tests only, by a decision
  of the blueprint's owner.
- A rotation of the origin secret (generation 1 to 2) on a deployed stack.
- Cost, release approval and proposals. They were being implemented.
- A production deployment, a deployment from a pipeline, and a rollback.

Not run in these two steps either, and so not proven:

- The read-scope opt-out, `agenticai/portalReadScope=fleet`.
- A portal of this release against a cell that has not redeployed its
  containment stage, which is the case in which every background sweep fails
  with the hint to redeploy.
- A refusal by the service under the deployed sweeper and containment roles.
  The probes read the policies and the simulator.
- The pre-promotion check on an engine that only logs, and the verdicts of
  effective access per tool against a Tool Gateway whose policies are known in
  advance.
- Amazon Inspector's read of a container image, and a GuardDuty finding that
  names a Runtime's role.
- Golden-path adoption for agents that declare a golden path, and the latest
  pipeline execution in "my agents".
- A second person behind the same source address as a flood above the limit
  per address.
- How long the web application is unusable during the upgrade.
- With workforce sign-in over SAML: containment by federated responders,
  turning the option off again, a person in more than two groups, the limit of
  2,048 characters on a person's groups, group values with spaces or
  punctuation, and any SAML provider other than AWS IAM Identity Center.

## Residue

- The registration that the edge module created was removed by the run. The
  browser runs removed their users.
- The second environment was torn down after the SAML run: its stack, user
  pool, distribution and temporary Registry are gone, and IAM Identity Center
  holds no test user, group or application of the run.
- The first environment stays deployed for the runs that are still pending, so
  this record makes no statement about what is left in it.
