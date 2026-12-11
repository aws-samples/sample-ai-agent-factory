# Agent Factory Portal, closing the open items: live evidence

Recorded from 2026-11-29 to 2026-12-05. Region `eu-west-1` (edge stage in
`us-east-1`). One organization management account, one Platform account that
also hosts a cell, and one Workstream cell account in another organization.
The environment is named `nonprod`. Account ids, the external id, resource ids
and addresses are kept outside source control.

This record answers the items that
`agent-factory-portal-inventory-and-containment.md` left open, in its
paragraph "Left open, and stated in the documentation" and in its list "What
this record does not cover". It is also the record of the validation of the
build this branch publishes: the build of commit `b54004e`, which this record
names by its commit, as it names every build but the one of the final gate.

That validation has three parts, on three builds.
The final gate ran on the build of commit `dc8da49`, which this record calls
the final build. It is the build of the final gate, and it is no longer the
latest one. The build of commit `a946825` adds three things to the final
build: the corrected statements of the tenant-tag guard, the rule of the
portal API that a Runtime or Tool Gateway whose tags hold the tenant key in
more than one spelling names no tenant, and the reworded note of the fleet
page on shared accounts. It was deployed over the final build, and the
regression was repeated on it: see "The regression on the build of commit
`a946825`". It was the build this branch published from 2026-12-01 to
2026-12-05, and the one attachment of the tenant-tag guard was made with it
deployed.
The build of commit `b54004e` adds to it what the branch gained in those
days: the removal of twelve results of a code analysis, the report of a pause
at a step the portal does not decide, the refusal of an approval that a
pipeline takes only with a release receipt, the fixes of a review of release
approval, and further attempts of a status change that the registry answers
with a conflict. It was deployed on 2026-12-05 and the gate was run on it:
see "The gate on the build of commit `b54004e`".

Every run below was made on the build of one commit of this repository, and
every result names that commit. A result is never carried from one build to
another without saying so. A run of an earlier build that was not repeated on
the build of `b54004e` stands for that build only as far as the code that run
exercises is the same in both. "What changed between `dc8da49` and `a946825`"
and "What changed between `a946825` and `b54004e`" say what is not. Two runs
are of no build:
the third and the fourth measurement of the tenant-tag guard were made of
statements from a file. No commit holds the statements of the third. The
repository holds those of the fourth since, and its section says how the
repository is held to that file.

| Run | Commit of the build | When (UTC) | What it was |
| --- | --- | --- | --- |
| Step 1 | `2dff939` (the commits `3bad9a5` to `2dff939`) | Deployed 2026-11-29 01:05 | Reads scoped by tenant; a role of its own for the background sweeper, with a partition of the audit trail of its own; the signal on the containment view that says whether containing again is worth it; the profile gate and the API's sentence on a failed download; the user pool attribute that holds a federated user's groups |
| Step 2 | `4b082b8` (the commits `78a6a14` to `4b082b8`) | Deployed 2026-11-30 01:05, from a clean checkout | The API behind the web distribution, with the gateway authorizer, the origin secret and the caller key; the web ACL's request limits for the API; security posture and data access; effective access per tool and the pre-promotion check; the golden-path catalog, "my agents" and the onboarding intake; the report on accounts that several tenants share |
| Four runs on the build of step 2 | `4b082b8` | 2026-11-30, 01:27 to 04:44 | Workforce sign-in over SAML, first run; the dead-letter path of the sweep queue and both alarms; a Runtime with 2,200 live sessions; a rotation of the origin secret under a probe |
| Step 3, before its review | `b4ae4c5` | 2026-11-30, 07:50 to 08:25 | Billed cost, release approval and change proposals: the first deployment and the first live run, on the build before its review |
| The final gate | `dc8da49` | 2026-11-30, 12:32 to 13:45 | The final build: step 3 after its review and after the fixes of what the live runs had found. Every module of steps 1 to 3 again, and workforce sign-in over SAML again, on a second environment |
| The tenant-tag guard, four measurements | The statements of `4b082b8`, then those of `dc8da49`, then ten statements from a file, then those ten with one action more, which the repository holds since | 2026-11-30, 01:40 to 02:56, 13:36 to 14:31, 17:05 to 18:33 and 21:59 to 23:25 | The statements of the guard as the identity policy of probe roles in the account that two tenants share. No service control policy was created in any of the four: the guard was attached in the run after them, the last row of this table |
| The regression | `a946825` (the commits `1a1e803` to `a946825`) | Deployed 2026-12-01 01:29 | The build of `a946825`: the final build with the statements of the guard as the fourth measurement left them, the rule of the portal API for a tenant tag in more than one spelling, and the reworded note of the fleet page. The live modules and the browser flows of the final gate again, and then the check of the alarm wiring |
| The tenant-tag guard, attached | `a946825`: its ten statements as the policy, and its build as the portal | 2026-12-01, attached from 03:35:48 to 04:12:54 | The guard as a service control policy on the shared account, once, for 37 minutes 6 seconds: the matrix inside the policy, the CloudFormation path, and the portal's report with the guard attached and after the detachment |
| The gate of 2026-12-05, on the first build of that day | `061831e` (the commits `62b3fe2` to `061831e`) | The stack updated 2026-12-05, 01:40 to 01:41; the gate from 01:42 to 02:31 | The build of `a946825` with what the branch gained since: the removal of twelve results of a code analysis, the report of a pause at a step the portal does not decide, the refusal of an approval that a pipeline takes only with a release receipt, and the fixes of a review of release approval. The live modules and the browser flows of the final gate again, with release approval twice, on a fixture pipeline that pauses before its stage `Prod`. One approval of a registry record met a conflict, and three checks failed on it |
| The gate of 2026-12-05 | `b54004e` (the commit after `061831e`) | The stack updated 2026-12-05, 03:21 to 03:22; the gate from 03:24 to 04:27, and two browser flows again from 14:35 to 14:45 | The build of `061831e` with further attempts of a status change that the registry answers with a conflict. The steps of the gate on `061831e` again, and the check of the alarm wiring last. Two browser flows that had gone wrong on a loaded host passed when they were run again |

Workforce sign-in over SAML was then validated on 2026-11-30, 01:27 to 02:32
UTC, on a second environment that was created from nothing with the build of
step 2 and removed afterwards. It was validated again on 2026-11-30, 12:38 to
13:33 UTC, on a second environment that was created from nothing with the
final build and removed afterwards. On the builds of `a946825`, `061831e` and
`b54004e` it was not repeated.

Several items are still not validated. They are listed under "Not validated
yet", and nothing in that list may be read as proven.

## Method

- **Deployment.** Every stack was created or updated through a CloudFormation
  role that holds only the rendered execution documents (`portal-cell` in the
  cell account; `portal` and, from step 2, `portal-extension` in the Platform
  account; `portal-billing` in the management account), with the exception of
  what is no stage of the portal. That is the alarm topic, which is the
  repository's example template and was deployed by an administrator of the
  Platform account; the fixture pipeline of the release check, which a local
  helper made; the temporary Registry of each second environment, which the
  rehearsal made with operator credentials; and the validation Runtimes, which
  `scripts/agent_factory_portal_validation_runtime.py` creates and removes.
  Step 2, step 3 and the final build were each built and deployed from a clean
  checkout of their commit. The builds of `a946825`, `061831e` and `b54004e`
  were each deployed from a clean checkout of their commit, through the scoped
  role of the Platform account.
- **Builds.** The two application bundles of a run were built from one
  checkout. A result of one build is repeated on a later build before it is
  said of that build. Where a run was made on one build only, this record
  names the build and says what did not change in the code that run exercises,
  and what did.
- **Sign-in.** Real in every check. In the steps, in the final gate, in the
  regression and in the gate of 2026-12-05: an Amazon Cognito user pool with
  local users and TOTP, as users of the run. In the two SAML runs: people of
  the IAM Identity Center directory, created for the run.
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
- **Browser.** A real browser against the deployed site, signed in as users of
  the run, which the run removed afterwards. Reads of the containment state
  were delayed, aborted or answered with the earlier state inside the browser;
  nothing on the deployment was changed for that.
- **Workforce sign-in.** AWS IAM Identity Center of the organization, with its
  own directory as the identity source. A customer managed SAML 2.0
  application was configured for the second environment's ACS URL and
  audience, with the attribute mappings Subject, email and groups
  (`${user:groups}`), and six test users in groups named for the run were
  assigned to it. The application's configuration and the users' passwords
  have no public API and were set in the console. Everything was removed
  afterwards, in both runs.
- **Security services.** For the posture check, the owner of the cell account
  enabled the services on 2026-11-29: Amazon GuardDuty with AI Protection, AWS
  Security Hub CSPM with the AI Security Best Practices standard, Amazon
  Inspector (ECR scanning), an IAM Access Analyzer external-access analyzer,
  and AWS Config recording AgentCore Runtimes. The portal enabled nothing.
- **Cost allocation tags.** For the cost check, the owner activated the five
  cost allocation tags in the payer account on 2026-11-29. The portal
  activates no tag.
- **The release check.** Against a fixture pipeline of the Platform account:
  an Amazon S3 source and one manual approval in a stage named `Prod`, and
  nothing else. It releases nothing when it is approved. No Workload pipeline
  of the blueprint was touched.
- **The release check of 2026-12-05.** Against the same fixture, which the
  local helper had given a second manual approval: `GatewayPermissionReady`
  in a stage named `Roles`, between the source and `Prod`. It stands for a
  step the portal does not decide, and an execution of the fixture waits
  there first. For the second release run on each build of that day the
  helper also put a marker behind the approval of `Prod`, and took it out
  again after the run: an action named `CanaryDeploy` that is handed the id of
  the execution in the environment variable `CANARY_PIPELINE_EXECUTION_ID`,
  which is how the portal tells a pipeline that takes its production approval
  only with a release receipt. The action names a build project that does not
  exist. The fixture still deploys nothing and holds no canary.
- **The tenant map of the final gate.** The validation deployment's tenant map
  gives the approvers group one tenant only, so that the answers to a decider
  of another tenant are exercised.
- **The tenant-tag guard.** Its statements were put on probe roles as an
  identity policy, in the account that two tenants share: the nine of
  `4b082b8`, the nine of `dc8da49`, ten that no commit holds, and then the ten
  the repository holds since. Those roles sent the requests to a validation
  Runtime, to probe Runtimes, Gateways, Runtime endpoints and harnesses and to
  probe roles. Operator credentials made and removed the probes. In those four
  measurements no service control policy was created. The portal was only
  read in the first two and was not called in the third and in the fourth.
- **The tenant-tag guard, attached.** One CloudFormation stack in the
  management account held one service control policy with the ten statements
  of the repository, and attached it to the shared account alone. The stack
  was a template of the run, not the blueprint's `management` stage. The
  portal of the build of `a946825` was read, and its shared accounts module
  was run with each state of the guard as its expectation.

## What was deployed

| Run | Stage or step | Account | How | Result |
| --- | --- | --- | --- | --- |
| Step 1, `2dff939` | `agent-factory-portal-containment` | Cell | Redeployed first, through the scoped cell role, with its execution document unchanged | Complete. The new role for the sweeper in the cell trusts only the sweeper's role of the Platform account (exact ARN, external id) |
| Step 1, `2dff939` | `agent-factory-portal` | Platform | Updated through the scoped role, with its execution document unchanged | Complete. The update ran in the designed order: sweeper role created, queue policy updated, sweeper function updated, containment policy updated. Afterwards the sweeper's event source mapping was `Enabled` (`USER_INITIATED`), the user pool had gained the custom attribute in place, and the app client id had not changed |
| Step 2, `4b082b8` | `agent-factory-portal-edge` | Platform, `us-east-1` | Updated in place | Complete. Only the web ACL's rules and logging changed. The allow list did not |
| Step 2, `4b082b8` | Second execution document, `portal-extension` | Platform | Created and attached to the scoped execution role | Done |
| Step 2, `4b082b8` | `agent-factory-portal` | Platform | Updated through that role | `UPDATE_COMPLETE` on the first attempt: the authorizer function, three generations of the origin secret at generation 1 (1, 2 and 3), the `/api/*` behaviour on the distribution, and a same-origin `config.json`. The sweeper's event source mapping stayed `Enabled`. The app client id did not change (local sign-in) |
| Step 2, `4b082b8` | `agent-factory-portal`, a second environment | Platform | Created from nothing through the same scoped role, with the same build | `CREATE_COMPLETE` on the first attempt |
| SAML, first run, `4b082b8` | The second environment | Platform | Deployed again with the SAML metadata URL and with the role map and the tenant map keyed by group id | `UPDATE_COMPLETE`. The app client was replaced (a new client id). The user pool was kept |
| SAML, first run, `4b082b8` | The second environment | Platform | Torn down after the run | Its stack, user pool, distribution and temporary Registry are gone. IAM Identity Center is back to what it held before: no test user, group or application is left |
| Rotation, `4b082b8` | `agent-factory-portal` | Platform | Deployed through the scoped role with `agenticai/portalOriginSecretGeneration=2` | `UPDATE_COMPLETE` in under three minutes. Afterwards the secrets of generations 1 to 4 exist and the stack's output says generation 2 |
| Operations, `4b082b8` | The alarm topic of the repository's example, with its validation inbox queue | Platform | Deployed by an administrator of the Platform account; the portal stage was given its ARN | Done |
| Scale, `4b082b8` | A validation Runtime of its own, tagged for containment tests | Cell | `scripts/agent_factory_portal_validation_runtime.py up --suffix scale` | Created, and removed after the run |
| Step 3, `b4ae4c5` | `agent-factory-portal-cost-reader` | Cell | Created through the scoped cell role, after its execution document was rendered again | `CREATE_COMPLETE` |
| Step 3, `b4ae4c5` | `agent-factory-portal-fleet-reader` | Cell | Updated with the proposal checks grant beside the two grants it had, execution document unchanged | `UPDATE_COMPLETE` |
| Step 3, `b4ae4c5` | `agent-factory-portal-billing-reader` | Management | A CloudFormation execution role was made for it with the rendered `portal-billing` document, and the stage was created through that role | `CREATE_COMPLETE` |
| Step 3, `b4ae4c5` | A fixture pipeline for the release check | Platform | Made by a local helper | Made. Its first execution failed in the Source action, because the pipeline's role had been made seconds earlier; a second execution succeeded |
| Step 3, `b4ae4c5` | `agent-factory-portal`, with billed cost, release approval and change proposals switched on | Platform | Updated through the scoped role, with the `portal-extension` document rendered again | `UPDATE_COMPLETE` on the first attempt. The schedule rule was created under its `events:PutTargets` condition |
| The final gate, `dc8da49` | `agent-factory-portal`, with the three opt-ins on | Platform | Both bundles built from a clean checkout of `dc8da49`; the stage updated through the scoped role | The update to the final build completed on the first attempt (`UPDATE_COMPLETE`) |
| SAML, second run, `dc8da49` | `agent-factory-portal`, a second environment | Platform | Created through the scoped role from the final build | The second environment was created from nothing with the final build on the first attempt, in 4 min 37 s |
| SAML, second run, `dc8da49` | The second environment | Platform | Deployed again with the SAML metadata URL and both maps keyed by group id, then torn down | `UPDATE_COMPLETE`; the app client was replaced and the user pool was kept. After the teardown the stack, the user pool, the distribution and the temporary Registry are gone, the residue check says "none", and IAM Identity Center is back to what it held |
| The regression, `a946825` | `agent-factory-portal` | Platform | Deployed from a clean checkout of `a946825`, through the scoped role, over the final build | The update to the build of `a946825` completed (`UPDATE_COMPLETE`), on 2026-12-01 at 01:31 UTC |
| The gate of 2026-12-05, `061831e` | `agent-factory-portal`, with the three opt-ins on | Platform | Both bundles built from a clean checkout of `061831e`; the stage updated through the scoped role, over the build of `a946825`, with both execution documents as they were | The update to the build of `061831e` completed (`UPDATE_COMPLETE`), on 2026-12-05 at 01:41 UTC, 59 seconds after it began. It changed the ten functions, the published web bundle, and the policies of the read role and of the release approver's role, which each gained one read of the pipelines the cells name |
| The gate of 2026-12-05, `b54004e` | `agent-factory-portal`, with the three opt-ins on | Platform | Both bundles built from a clean checkout of `b54004e`; the stage updated through the scoped role, over the build of `061831e` | The update to the build of `b54004e` completed (`UPDATE_COMPLETE`), on 2026-12-05 at 03:22 UTC, 40 seconds after it began. It changed the ten functions and nothing else |

The cost reader stage, the billing tag reader stage and the fleet reader with
the proposal checks grant were created with the build of `b4ae4c5` and stayed
in place for the final gate. The sources of those three stages, of the role
names and of the execution document renderer are the same in `b4ae4c5` and in
`dc8da49`: `git diff --stat b4ae4c5 dc8da49` on
`packages/agent-factory-portal/src/portal-cost-reader-role-construct.ts`,
`portal-billing-tag-reader-role-construct.ts`,
`portal-fleet-reader-role-construct.ts`, `naming.ts`,
`apps/workload-account/lib/agent-factory-portal-fleet-reader-stack.ts` and
`pipelines/bootstrap/render-cfn-execution-policy.py` lists nothing. The same
command from `dc8da49` to `a946825` lists nothing either. From `a946825` to
`b54004e` it lists the renderer alone, in which two identifiers have other
names. The four execution documents of the portal, rendered by the renderer
of each of the two commits with the same arguments, are byte for byte the
same. On 2026-12-05 the stage `agent-factory-portal` alone was updated.

After the update of step 2: the site answers 200; `GET /api/v1/health` through
the distribution answers 200; `GET /api/v1/users/me` and `/api/v1/agents`
without a token answer 401 `{"message":"Unauthorized"}`; the API's own
endpoint answers 401 without the origin header and 403 with a wrong one.

After the update to the final build: the site answers 200; the address of a
proposal's page, whose last part holds dots, answers 200 with the web
application; a script file that does not exist answers 403; the liveness route
through the distribution answers 200; the sweeper's event source mapping is
`Enabled`.

After the update to the build of `b54004e`: the template of the deployed stack
is the one synthesized from the clean checkout; the site answers 200; the
liveness route answers 200.

## Checks

| Module | Step 1, `2dff939` | Step 2, `4b082b8` | The final gate, `dc8da49` |
| --- | --- | --- | --- |
| `tests/integration/test_agent_factory_portal.py` | 14 | Run again | Run again |
| `tests/integration/test_agent_factory_portal_actions.py` | 6 | Run again | Run again |
| `tests/integration/test_agent_factory_portal_inventory.py` | 10 | Run again | Run again |
| `tests/integration/test_agent_factory_portal_read_scope.py` | 28, one of them an opt-in check that was skipped | Run again | Run again |
| `tests/integration/test_agent_factory_portal_lifecycle.py` | 9 | Run again | Run again |
| `tests/integration/test_agent_factory_portal_containment.py` | 22 passed, 1 opt-in check skipped | Run again | Run again |
| The six modules above together | 90 checks. First run: 2 failed and 2 opt-in checks were skipped (see "Test defects, and results that are not explained") | 88 passed, 2 opt-in checks skipped, through the distribution and with the caller key | On the final build the six modules passed 88 checks again, and the same 2 opt-in checks were skipped |
| `tests/integration/test_agent_factory_portal_edge.py` | | 10 of 10 passed | 9 passed, 1 failed. The failure is a defect of the check (see "Test defects, and results that are not explained") |
| `tests/integration/test_agent_factory_portal_posture.py` | | 6 of 6 passed | 6 passed |
| `tests/integration/test_agent_factory_portal_data_access.py` | | 5 of 5 passed | 4 passed, 1 skipped |
| `tests/integration/test_agent_factory_portal_policy_access.py` | | 4 passed, 1 skipped | 4 passed, 1 skipped |
| `tests/integration/test_agent_factory_portal_shared_accounts.py` | | 4 of 4 passed | 4 passed |
| `tests/integration/test_agent_factory_portal_developer.py` | | 4 passed, 1 skipped, after one constant of the test was corrected | 4 passed, 1 skipped |
| The five feature modules above together | | 23 passed, 2 skipped | The five feature modules passed 22 checks on the final build, and 3 were skipped |
| `tests/integration/test_agent_factory_portal_operations.py` | | 4 of 4 passed, in 1 h 59 min | The alarm wiring check alone: 2 passed |
| `tests/integration/test_agent_factory_portal_scale.py` | | The contain of 2,200 sessions ran to its end; the module's last check failed, which is a defect of the check | |
| `tests/integration/test_agent_factory_portal_cost.py` | | | The cost module passed 8 of 8 on the final build |
| `tests/integration/test_agent_factory_portal_release.py` | | | The release approval module passed 11 of 11 on the final build, with none skipped |
| `tests/integration/test_agent_factory_portal_proposals.py` | | | The change proposals module passed 8 checks on the final build, and 1 was skipped |

An empty cell says that the module did not exist yet, or was no part of that
run. The cost, release approval and change proposals modules also ran on the
build of `b4ae4c5`, before its review: see "The first run of the three
opt-ins". The six modules, the edge module, the five feature modules, the
cost, release approval and change proposals modules and the alarm wiring check
of the operations module ran again on the build of `a946825`, after the final
gate: their counts are under "The regression on the build of commit
`a946825`". The shared accounts module then ran twice more on that build, with
the tenant-tag guard attached and after its detachment: see "The tenant-tag
guard, attached as a service control policy". On 2026-12-05 all of them but
the alarm wiring check ran once more on the build of `061831e`, and all of
them on the build of `b54004e`: their counts are under "The gate on the build
of commit `b54004e`".

On the second environment:

| Module | Mode | First run, `4b082b8` | Second run, `dc8da49` |
| --- | --- | --- | --- |
| `tests/integration/test_agent_factory_portal_actions.py` and `..._lifecycle.py` | Local sign-in, against the fresh environment, through its distribution | 15 passed | 15 passed |
| `tests/integration/test_agent_factory_portal_federated.py` | Local sign-in | 3 passed, 7 skipped (the SAML checks) | 3 passed, 7 skipped (the SAML checks) |
| `tests/integration/test_agent_factory_portal_federated.py` | SAML, as committed | 6 passed, 1 failed, 3 skipped. The failure is an assertion of the test (see "Test defects, and results that are not explained") | The committed federated module passed 7 checks in SAML mode on the final build, and 3 were skipped |
| `tests/integration/test_agent_factory_portal_federated.py` | SAML, a further run | With that assertion corrected in a copy: 6 passed, 4 skipped | With one more person, in a group that maps to no role: 6 passed, 4 skipped |

The two opt-in checks that were skipped in every run of the six modules are
the read-scope module's check of the opt-out (it runs only against a portal
deployed with `agenticai/portalReadScope=fleet`) and the containment module's
check for an account shared by several tenants (it needs cells of several
tenants in the validation Runtime's account, as in the previous record). The
check skipped in the policy access module compares a validation Tool Gateway
with expected decisions, and none was set up. The check skipped in the
developer module compares an agent's latest pipeline execution with AWS
CodePipeline, and no agent was named for it. The check skipped in the data
access module on the final build is the one for an approver: with the tenant
map of the final gate no approver holds the agent's tenant.

## The final gate on commit `dc8da49`

2026-11-30, 12:32 to 13:45 UTC. This section is the final gate. Every figure
in it is of the final build, the build of `dc8da49`. The build that is
published is a later one. The two sections after this one hold what was run
again on the builds that followed: the regression on the build of `a946825`,
and the gate on the build of `b54004e`.

### The request path and the flood, on the final build

The edge module ran with its flood checks. Nine of its ten checks passed:

- The profile read asks for a token alone and hands the person a caller key.
- Every other route asks for the person's own key.
- A person in no persona group is handed no key and reaches no function but
  the profile read.
- The API's own endpoint answers nobody who does not come through the
  distribution.
- An answer given to one person is never served to another.
- A body over 8 KB reaches the API on an API path and on no other, and a
  registration whose body is over 8 KB is accepted.
- One person sent 10 reads a second for 120 seconds. On the final build the
  web ACL's first 429 came after 43.5 seconds. Of the flooder's requests 435
  were served and 765 answered 429. The second person beside the flood was
  served 120 of 120 on the final build. The flooder was served again 39.4
  seconds after stopping.
- Of 400 requests with a caller key nobody was handed, 393 were refused 403 at
  the gateway and 7 were answered 429 by the web ACL. The reader beside them
  was served 75 of 75.

The tenth check sent 600 requests in six seconds to the API's own endpoint,
each with another origin header. Of them 459 were refused 403 and 141 were
answered 503 by the gateway, and none was served. Meanwhile 21 of 21 requests
through the distribution were served. The check failed because it asserted
that every one of the 600 is answered 403. That is a defect of the check: see
"Test defects, and results that are not explained", which also holds the cause
of the 503 answers as it was read from the function's metrics.

### Billed cost

One run of the cost collector, started by the module with the Platform
credentials as the schedule starts it, and then the reads. The cost reader is
deployed in the cell account. The Platform account has none, and the billing
tag reader is deployed in the management account.

| Positive | Negative twin |
| --- | --- |
| The totals of the cell account equal what AWS Cost Explorer answers when it is asked directly, for the month to date and for the previous month | An account without a cost reader shows no figure: the Platform account is named as having no cost reader |
| The five tags are reported active from the payer account's reader, since 2026-11-29 | No cost carries a tag value yet, so nothing is allocated: the whole cost of the account reads as unallocated, and the portal says so |
| The fleet's cost is shown to the finops and the platform role | The fleet's cost is refused to every other role |
| An agent's cost is read by those who read the agent, and says what its figures mean | A person who does not read the agent is answered as for an agent that does not exist |
| One run of the collector stores the snapshot the overview shows | Reading cost collects nothing: the snapshot is the same after the reads |
| A figure that is known says what it rests on | A figure that is not known is said to be not known and is never a zero. The budget of the cell is reported as not found, with no figure |

### Release approval

Against the fixture pipeline. The tenant map of the final gate gives the
approvers group one tenant only, so the run holds a person who may decide
elsewhere and does not hold the pipeline's tenant.

| Positive | Negative twin |
| --- | --- |
| The approval that waits is shown with its evidence and with the time it began to wait. The time is read from the action execution, and it is the action execution the pipeline's state names | The approval is shown without its token. No answer of the portal, of 128 that were looked at, and no log line held an approval token |
| Each person is told what they may do about the approval, and it is what their profile says | A person who may not decide a release is refused, and the approval still waits |
| A person whose role may decide and who holds the pipeline's tenant decides | A person of another tenant who may decide elsewhere is answered as if there were no such agent |
| An approval is for the execution that was reviewed, and in a pipeline without an evaluation gate it is taken with the statement that the evidence was reviewed | An approval for another execution than the one that waits is refused, and so is one without that statement |
| A second person approves the release | The proposer of an approved change cannot approve the release |
| An approver approved, and the pipeline's approval action showed the portal's summary within a second, under the release approver's role | A decision that was taken cannot be taken again |
| An approval lets the execution go on | A rejection fails the execution, and is on record like an approval |
| The release approver's role may answer this approval and read the pipeline's state, as IAM evaluates the deployed role | It may answer no approval of another name or of another pipeline, and cannot start, stop, retry, change or delete a pipeline |

The fixture deploys nothing, and the portal says so: the check that shows the
waiting approval also holds that the list of what the execution deployed
before its approval is empty.

### Change proposals

For a tool subscription: the addition of one approved tool to a Workstream.

| Positive | Negative twin |
| --- | --- |
| A second person approves the proposal | The proposer cannot decide their own proposal, however often it is tried |
| The descriptor every reader is given is the proposal that was approved. The file every reader downloads is byte for byte the same, 2,509 bytes | The download is refused to a person who does not read the tenant, as for a proposal that does not exist |
| The proposal read by its id holds its descriptor and its checks | A row of the list holds no descriptor and no check |
| A person who holds the tenant reads and settles a proposal | A decider of another tenant is answered 404 on read and on decide |
| An approval settles a proposal, with its descriptor | A rejection settles a proposal and yields no descriptor. A proposal that was approved is neither decided nor withdrawn again |
| Its proposer withdraws a proposal | Nobody else can withdraw it |
| Each proposal function may write its own part of the history, as IAM evaluates the deployed roles | Neither may write the other's part, a release decision, or change or delete an entry |

No proposal of the run was left waiting.

The skipped check is the one for who may propose. It ran to its last line and
stopped there: the tenant map of the final gate holds no person whose role may
propose and who lacks the Workstream's tenant, so the answer to a proposer of
another tenant is not shown.

### The earlier checks, on the final build

- The six regression modules, through the distribution and with the caller
  key: the read-only portal, governed registration and approval, the
  inventory, reads scoped by tenant, life after approval and containment. 88
  passed, and the two opt-in checks were skipped.
- The five feature modules: security posture, data access, effective access
  per tool and the pre-promotion check, the developer views, and shared
  accounts. 22 passed, 3 skipped. The shared account was reported with the
  guard not found, with none of the nine statements of that build attached.
- The alarm wiring. Set to ALARM by hand on the final build, each alarm
  executed its action on the topic. The notification was in the inbox queue
  within a second, and each alarm returned to OK by itself.

### Browser, on the final build

| Flow | Result |
| --- | --- |
| The lifecycle flow | 19 of 19 |
| The containment flow | 25 of 25 |
| The follow-ups of step 1: the scope notice, the profile gate, the download sentences and the state card under perturbed reads | 100 of 100 |
| A look at the earlier screens | 35 of 35, after one stale expectation of the script was corrected (see "Test defects, and results that are not explained") |
| A look at the screens of step 2 | 24 of 24 |
| A look at the cost, release approval and proposals screens | 15 of 15 |

### The second environment, on the final build

The second SAML run is also the create, test and delete rehearsal of the final
build. The environment was created from nothing through the scoped role on the
first attempt, the two governed-action modules passed 15 of 15 against it, and
it was torn down with nothing left. The sign-in results are under "Workforce
sign-in over SAML".

## The regression on the build of commit `a946825`

2026-12-01. The build of `a946825` was deployed over the final build, from a
clean checkout of `a946825` and through the scoped role: the update of the
stack began at 01:30 UTC and completed at 01:31 UTC (`UPDATE_COMPLETE`). The
live modules and the browser flows of the final gate were then run again on
it, and at 03:00 UTC the check of the alarm wiring. This section is the
validation of the build of `a946825` as far as it was run on that build. The
final gate above is the rest of it, as far as the code is the same in both
builds. The build of `a946825` was the one this branch published until
2026-12-05.

### What changed between `dc8da49` and `a946825`

From the blueprint's root, `git diff --stat dc8da49 a946825` lists these
sources, and no other file that is part of a bundle or of a stack:

- In `packages/organizations/src`: the module that renders the tenant-tag
  guard and its statements file, with one export added to each of the two
  index files and the note that synthesis prints for whoever attaches the
  guard. The guard went from the nine statements of the final build to the ten
  of the fourth measurement.
- In the portal API, the modules that take a tenant from the tags of a Runtime
  or of a Tool Gateway: `authorities.py`, `read_scope.py`, `service.py`,
  `cost/view.py`, the mappers `agents.py`, `graph.py` and `mcp.py`, and under
  `actions/` the files `containment.py`, `containment_flow.py`,
  `containment_rules.py` and `proposal_checks.py`. Each now asks one function
  for the tenant. For tags that hold the key once, spelled `tenant-id`, that
  function gives the value of the tag, which is what was read before. For tags
  that hold the key in more than one spelling it gives no tenant.
- In the portal API, the reader of the guard, `tenant_guard.py`, which
  compares the attached policies with the statements file of its build. It now
  takes an action name in any case only where the name is written in ASCII,
  and reads no text that holds a name twice in one object. The statements file
  that `build.sh` puts into the bundle is the one of ten statements.
- In the web application: `sharedAccountsView.ts`, the card of the fleet page
  on shared accounts. Its note for an account whose guard was not found was
  reworded, and tells nobody to attach the guard.

The unit tests beside those files changed with them. So did the contract files
beside the API and beside the web application, which are part of no bundle.
The same command lists nothing under `packages/agent-factory-portal`,
`apps/platform-account`, `apps/workload-account` and `pipelines/bootstrap`: no
stack, no role and no execution document changed.

After `a946825`, commit `62b3fe2` changed documents, comments and the texts of
tests, and no line of code. Under the paths of the portal's sources it changed
six documents beside the API and beside the web application, and the header
comment of the module that renders the tenant-tag guard. The API bundle and
the web bundle were built from a clean checkout of that commit and are byte
for byte the ones built from `a946825`, which were the ones deployed until
2026-12-05.

### The live modules, on the build of `a946825`

| Modules | The final gate, `dc8da49` | The regression, `a946825` |
| --- | --- | --- |
| The edge module, with its flood checks | 9 passed, 1 failed on a defect of the check | On the build of `a946825` the edge module passed 10 of 10 |
| The five feature modules: security posture, data access, effective access per tool with the pre-promotion check, the developer views, and shared accounts | 22 passed, 3 skipped | The five feature modules passed 22 checks on the build of `a946825`, and 3 were skipped |
| The cost module, with one run of the collector and the comparison | 8 of 8 | The cost module passed 8 of 8 on the build of `a946825` |
| The release approval module | 11 of 11 | The release approval module passed 11 of 11 on the build of `a946825` |
| The change proposals module | 8 passed, 1 skipped | The change proposals module passed 8 checks on the build of `a946825`, and 1 was skipped |
| The six regression modules: the read-only portal, governed registration and approval, the inventory, reads scoped by tenant, life after approval and containment | 88 passed, 2 opt-in checks skipped | On the build of `a946825` the six modules passed 88 checks, and 2 were skipped |

The tenth check of the edge module is the one that failed on the final build
on a defect of the check. It was corrected after the final gate: it accepts a
503 of the gateway for the requests of the burst and records the count. This
record holds the counts of the regression and no figure of its flood: the
figures under "The request path and the flood, on the final build" are of the
final build alone.

### Browser, on the build of `a946825`

In a browser on the build of `a946825`, the six flows of the final gate passed
again, each with the count it had on the final build.

| Flow | The regression, `a946825` |
| --- | --- |
| The lifecycle flow | 19 of 19 |
| The containment flow | 25 of 25 |
| The follow-ups of step 1 | 100 of 100 |
| The look at the earlier screens | 35 of 35 |
| The look at the screens of step 2 | 24 of 24 |
| The look at the cost, release approval and proposals screens | 15 of 15 |

### The alarm wiring, on the build of `a946825`

2026-12-01, 03:00 UTC, after the regression. The alarm wiring check of the
operations module, alone: 2 passed. Set to ALARM by hand on the build of
`a946825`, each alarm executed its action on the topic. The notification was in
the inbox queue within a second, and each alarm returned to OK by itself.

### What the regression did not repeat, and how far those runs stand

Not repeated on the build of `a946825`:

- Workforce sign-in over SAML, and with it the second environment that is
  created from nothing, tested and deleted. The final gate holds both, on the
  final build.
- The four runs of the build of `4b082b8`: the dead-letter path with the
  backlog alarm, the Runtime with 2,200 live sessions, the rotation of the
  origin secret, and the flood at 50 requests a second.

Each of those runs stands for the build of `a946825` only as far as the code
it exercises is the same in `dc8da49` and in `a946825`. `git diff --stat
dc8da49 a946825` lists nothing for the sweeper, the sweep rules, the sweep
queue code,
the entry points of the functions, the cell roles, the gateway authorizer
module, the token verification, the user pool with its app clients, the
alarms, the origin secret construct, the edge web ACL construct, and the
sign-in of the web application. The sign-in over SAML, the dead-letter path,
the sweeps over 2,200 sessions, the rotation and the limits of the web ACL
rest on that code.

Those runs also went through code that the command does list, of two kinds.

- The read path of the API. The reads of those runs, and the two
  governed-action modules of the second environment, were answered by the API
  as it was. Since then the modules of the API that take a tenant from the
  tags of a Runtime or of a Tool Gateway have changed. The API as it is in the
  build of `a946825` answered the regression: the six modules, which hold the
  two governed-action modules, the edge module and the five feature modules,
  above.
- The containment flow and its rules. The dead-letter run, the backlog run and
  the run with 2,200 sessions each went through that flow when they contained
  a Runtime, as the flow was in `4b082b8`, which is as it is in `dc8da49`.
  Since then it changed in two places: where it takes the tenant of a Runtime
  from its tags, which it does only in an account that several tenants share,
  and in the sentence of the refusal for a Runtime whose tenant cannot be
  determined. The flow as it is in the build of `a946825` ran in the
  containment module of the six and in the containment flow of the browser,
  above.

A contain with thousands of sessions, and a contain whose sweep fails, were
not repeated on the build of `a946825`.

## The gate on the build of commit `b54004e`

2026-12-05. Two builds were deployed that day, one after the other, each from
a clean checkout of its commit and through the scoped role: the build of
commit `061831e`, which holds what the branch had gained since `a946825`, and
then the build of commit `b54004e`, which is one commit later. The gate was
run on each: the live modules and the browser flows of the final gate, with
release approval twice against a fixture pipeline that pauses before its
stage `Prod`, and the check of the alarm wiring. The gate on `061831e` met a
conflict that the registry answered to a status change, and three checks
failed on it. Commit `b54004e` is the answer to that conflict, and the gate
was run again on its build. This section is the validation of the build of
`b54004e` as far as it was run on that build. The sections above are the rest
of it, as far as the code is the same.

### What changed between `a946825` and `b54004e`

From the blueprint's root, `git diff --stat a946825 b54004e` on
`apps/agent-factory-portal`, `packages/agent-factory-portal`,
`packages/organizations/src`, `apps/platform-account`,
`apps/workload-account` and `pipelines/bootstrap` lists 81 files. It lists
these sources, and no other file that is part of a bundle or of a stack:

- In the portal API, release approval: `release.py`, `service.py`,
  `aws/pipeline_state.py`, `actions/release_flow.py`, the mapper and the model
  of release approval, and a comment in `models/wire.py`. The read reports a
  pause at a manual approval that the portal does not decide, as the state
  `paused_elsewhere`. While a production approval waits it also reads the
  declaration of the pipeline, and neither the read nor the function offers
  or takes an approval where the pipeline takes it only with a release
  receipt (REL-05).
- In the portal API, the status changes of a registry record:
  `actions/approver.py`, `approver_flow.py`, `engine.py` and
  `lifecycle_flow.py`. An approval, a rejection or a retirement that the
  registry answers with a conflict is sent again, twice at most, and only
  while the record is as the decision found it.
- In the portal API, what a code analysis had reported:
  `identity/gateway_authorizer.py` and `registrations.py`. The log lines of
  the gateway authorizer about a generation of the origin secret that cannot
  be used name the generation by its place in the function's list, and no
  longer by the last part of its ARN, and two of the module's constants have
  other names. A record version is read without a regular expression, and a
  value of more than 255 characters is no version.
- In the web application: the release approval panel and its view
  (`ReleaseApprovalPanel.tsx`, `releaseView.ts`), the types of the API client
  (`api/client.ts`), two paragraphs of the page's own documentation
  (`decisionDocs.ts`), and comments in `releaseClient.ts`, `decisionRules.ts`
  and `evaluationsLogic.ts`. The panel shows a pause, and the sentence of
  REL-05 in place of the approval. The lock file takes another version of one
  development dependency, which is in no bundle.
- In `packages/agent-factory-portal/src`: `portal-api-construct.ts` and
  `portal-actions-construct.ts`, by which the read role and the release
  approver's role each hold one more read of the pipelines the cells name,
  `codepipeline:GetPipeline`, and only with release approval switched on; and
  `portal-web-construct.ts`, which reads the onboarding configuration of a
  deployment without regular expressions.
- In `packages/organizations/src`: the header comment of the module that
  renders the tenant-tag guard. Its statements file is not listed.
- In `pipelines/bootstrap`: two identifiers of the renderer of the execution
  documents. The documents it renders are the same.
- In `apps/platform-account` and `apps/workload-account`: three stacks of a
  Workstream, from the security remediation that was merged into the branch,
  and one statement of `identity-provider-framework.ts`. None of them is a
  stage of the portal: the command lists nothing for
  `agent-factory-portal-stack.ts`, `agent-factory-portal-stages.ts` and
  `agent-factory-portal-fleet-reader-stack.ts`.

The unit tests beside those files changed with them, and their fixtures. So
did the READMEs, the contract files and the list of IAM actions beside the API
and beside the web application, and the API's development requirements. None
of those is part of a bundle or of a stack.

The bundles follow the sources. The API bundle of each of the two builds
holds 2,945 files, and four of them differ between the two: the four modules
of the status change. The web bundle of `b54004e` is byte for byte the one of
`061831e`, 26 files.

### The two updates of 2026-12-05

Both builds were made from a clean checkout of their commit, with both
bundles of a build from the one checkout, and the stage
`agent-factory-portal` was updated through the scoped role. Until then the
stack held the build of `a946825`: its events hold no update between the one
of 2026-12-01 and the first of 2026-12-05.

| Build | The update of the stack (UTC) | What it changed, by the stack's events |
| --- | --- | --- |
| `061831e` | Began at 01:40:20 and completed at 01:41:19 (`UPDATE_COMPLETE`) | The ten functions, the published web bundle, and two policies: the one of the read role and the one of the release approver's role. In the template synthesized from that checkout each of the two holds `codepipeline:GetPipeline` |
| `b54004e` | Began at 03:21:23 and completed at 03:22:03 (`UPDATE_COMPLETE`) | The ten functions and nothing else |

Between the templates synthesized from the two checkouts none of the 141
resources was added or removed, and ten differ, each a function and each in
its code asset alone. The 20 outputs, the 3 parameters and the rule are the
same, and the origin secret stays at generation 2. After the update to the
build of `b54004e` the template of the deployed stack was the synthesized
one, and the site and the liveness route answered 200. Each gate began after
its update had completed.

### The live modules, on the builds of `061831e` and `b54004e`

| Step of the gate | The regression, `a946825` | The gate on `061831e`, 01:42 to 02:31 UTC | The gate on `b54004e`, 03:24 to 04:27 UTC |
| --- | --- | --- | --- |
| The edge module, with its flood checks | 10 of 10 | 10 passed | On the build of `b54004e` the edge module passed 10 of 10 |
| The five feature modules: security posture, data access, effective access per tool with the pre-promotion check, the developer views, and shared accounts | 22 passed, 3 skipped | 22 passed, 3 skipped | The five feature modules passed 22 checks on the build of `b54004e`, and 3 were skipped |
| The cost module, with one run of the collector and the comparison | 8 of 8 | 8 passed | The cost module passed 8 of 8 on the build of `b54004e` |
| The release approval module, on the fixture with a pause before `Prod` | 11 of 11, on the fixture as it was then, with no pause | 12 passed, 1 skipped | With the pause the release approval module passed 12 checks on the build of `b54004e`, and 1 was skipped |
| The release approval module again, with the receipt marker on the fixture | | 10 passed, 3 skipped | With the receipt marker the release approval module passed 10 checks on the build of `b54004e`, and 3 were skipped |
| The change proposals module | 8 passed, 1 skipped | 8 passed, 1 skipped | The change proposals module passed 8 checks on the build of `b54004e`, and 1 was skipped |
| The six regression modules: the read-only portal, governed registration and approval, the inventory, reads scoped by tenant, life after approval and containment | 88 passed, 2 opt-in checks skipped | 85 passed, 3 failed, 2 opt-in checks skipped | On the build of `b54004e` the six modules passed 88 checks, and 2 were skipped |

The checks that were skipped are the same on both builds. In the five feature
modules: the data access module's check for an approver, because the
approvers group of the tenant map does not hold the agent's tenant; the
developer module's comparison of an agent's latest pipeline execution, for
which no agent was named; and the policy access module's comparison with a
validation Tool Gateway, of which none was set up. In the change proposals
module: the answer to a proposer of another tenant, because every person of
the run whose role may propose holds the Workstream's tenant. In the six
modules: the two opt-in checks that were skipped in every run before, the
read-scope opt-out and the containment check for an account that several
tenants share. The skipped checks of the release approval module are in the
next section, and the three checks that failed on `061831e` are under "The
conflict that the gate on `061831e` met, and the further attempts".

The flood of the edge module is one person's 10 reads a second for 120
seconds. On the build of `061831e` the web ACL's first 429 came after 42.1
seconds, 421 of the flooder's requests were served and 779 answered 429, the
second person beside the flood was served 120 of 120, and the flooder was
served again 44.5 seconds after stopping. On the build of `b54004e` the first
429 came after 44.5 seconds, 445 were served and 755 answered 429, the second
person was served 120 of 120, and the flooder was served again 49.6 seconds
after stopping. Of 400 requests with a caller key nobody was handed, 384 were
refused 403 at the gateway and 16 were answered 429 by the web ACL on
`061831e`, and all 400 were refused 403 at the gateway on `b54004e`. The
reader beside them was served 75 of 75 on both builds. Of the 600 requests of
the burst at the API's own endpoint each was refused 403 on both builds, and
21 of 21 requests through the distribution were served meanwhile.

On both builds the shared accounts module ran with no guard attached, and the
portal reported the shared account with the guard not found: none of the ten
statements was found, and no service control policy was read for the account.

### Release approval: a pause before `Prod`, and the receipt marker

Against the fixture pipeline as "Method" describes it for this day. Both runs
were made on each of the two builds, and what follows was the same on both
unless a build is named.

The first run, with the pause and without the marker. The run started an
execution, which stopped at `GatewayPermissionReady` in the stage `Roles`.

| Positive | Negative twin |
| --- | --- |
| The pause is reported with its stage and its action, as the state of the pipeline names them, and with the sentence that the step is answered in the pipeline and that no production approval waits | Nothing is offered for the step, and no time is given for it: the state of the pipeline holds none |
| Each person who reads the agent is told the pause: the three who may decide a release, the developer and the read-only person | The approver of another tenant, who does not read the agent, is told nothing of it |
| After the step was answered in the pipeline, with the operator's credentials, the portal showed the production approval of that execution as waiting | While the pipeline was paused, an approval and a rejection were each refused with `REL-02-N` and the sentence that names the pause, and both refusals are on record |
| The release approver's role may answer the production approval and read the pipeline's state and its declaration, as IAM evaluates the deployed role | It may not answer the step before `Prod` |

The checks of the earlier runs followed, on that execution and, for the
rejection, on a second one: the approval shown with its evidence, what each
person may do, the refusals, the proposer of an approved change, the approval
by a second person, a decision that cannot be taken twice, and the rejection.
With the pause the module passed 12 checks, and 1 was skipped: the check of
the receipt, which runs only with the marker. The pipeline's approval action
showed the portal's summary within 0.2 seconds of the approval, on both
builds. No answer of the portal, of 154 that were looked at, and no log line
of the read function or of the release approval function held an approval
token.

The second run, with the marker `CanaryDeploy` behind the approval of `Prod`.

| Positive | Negative twin |
| --- | --- |
| The approval that waits is shown as before, and each of the three people who may decide is told that a rejection is open to them | None of them is offered the approval, and the developer and the read-only person are offered nothing |
| A rejection is taken, and is on record | An approval is refused to each of the three, 403 with the sentence of `REL-05-N`, and is on record as refused. The approval still waits afterwards, with the run it had |
| The actions that ran in the execution are the source, the step before `Prod` and the approval | The marker action did not run, before the rejection or after it |

With the receipt marker the module passed 10 checks, and 3 were skipped: the
two that need an approval to be taken, which a run with the marker leaves
out, and the one on a decision that was taken once, for which no approval had
been decided. The marker was taken out of the fixture after the run, on both
builds.

What these runs reach: a fixture, one pause at one step, and a marker action.
The fixture deploys nothing and holds no canary, and its marker names a build
project that does not exist. So the runs show what the portal reads and
answers for a pipeline that pauses and for one that declares the mark. They
show no Workload pipeline of the blueprint, none of its five steps that the
portal does not decide, and no canary: that a real canary refuses an approval
given through the portal rests on the blueprint's source.

### The conflict that the gate on `061831e` met, and the further attempts

In the six modules on the build of `061831e`, the lifecycle module registered
a record, submitted it and sent its approval, all within a second. The portal
answered the registration at 01:59:44.402 UTC and the submission at
01:59:44.624, and it answered the approval 409 at 01:59:45.112. The registry
had answered the status change to APPROVED with `ConflictException` and a
message that asks to try again, as the account's trail holds that call. The
check that needs the record approved failed, the review that an approver
attests inside the date window, and so did the two that use the record after
it: the retirement and the evidence document. The same steps on another record
were taken eight minutes later. In the account's trail, from 2026-11-27 until
it was read at 02:16 UTC on 2026-12-05, before the gate on `b54004e`, it was
the one conflict among 259 status changes that the status of the record
allowed. A change that the status does not allow was answered
`ValidationException` each time.

The build of `061831e`, like every build before it, answered such a conflict
409 and left the approver to decide a second time. From commit `b54004e` on
the function sends the change again: three attempts at most, the second 0.4
seconds after the conflict and the third 1.0 second after that, and only
while two reads of the record, one right after the conflict and one after the
pause, show it as the decision found it, with the same status and the same
document. A record that has changed, a record that cannot be read and a third
conflict leave the conflict as the answer.

On the build of `b54004e` the six modules passed, the three checks among
them. The further attempts have not run against the registry. A search of the
approver function's log for the time of that gate found 55 invocations and no
line of a conflict: no status change of the gate met one, and a conflict
cannot be brought about at will. The attempts rest on the API's tests, which
answer each call from a script in place of the registry.

### Browser, on the builds of `061831e` and `b54004e`

| Flow | The gate on `061831e` | The gate on `b54004e` |
| --- | --- | --- |
| The lifecycle flow | 19 of 19 | 19 of 19 |
| The containment flow | 25 of 25 | 25 of 25, in the second run of the flow |
| The follow-ups of step 1 | 100 of 100 | 100 of 100, in the second run of the flow |
| The look at the earlier screens | 35 of 35 | 35 of 35 |
| The look at the screens of step 2 | 24 of 24 | 24 of 24 |
| The look at the cost, release approval and proposals screens | 15 of 15 | 15 of 15 |

In a browser on the build of `b54004e`, each of the six flows of the final
gate passed with the count it had on the final build. Four of them did so in
the gate, from 03:58 to 04:16 UTC. The containment flow and the follow-ups of
step 1 went wrong in the gate, on a host that was overloaded while they ran,
and passed when they were run again that day on the same build and with the
same scripts, from 14:35 to 14:45 UTC: see "Test defects, and results that
are not explained", item 11.

### The alarm wiring, on the build of `b54004e`

On the build of `061831e` the check was not run: it stood in the gate right
after the six modules, the sweeps of their contains were still waiting, and
the module starts only on an empty sweep queue. On the build of `b54004e` it
ran last. After the browser flows the gate waited until the sweep queue and
its dead-letter queue were both empty, which they were at 04:18 UTC, and then
ran the alarm wiring check of the operations module alone, from 04:18 to
04:27 UTC: 2 passed. Set to ALARM by hand on the build of `b54004e`, each
alarm executed its action on the topic. The notification was in the inbox
queue within a second, and each alarm returned to OK by itself. The module's
two other checks, the dead-letter path and the backlog by a real breach, were
no part of that run.

### What the gate of 2026-12-05 did not repeat, and how far those runs stand

Not repeated on the build of `061831e` or on the build of `b54004e`:

- The tenant-tag guard attached as a service control policy. It was attached
  once, on 2026-12-01, with the build of `a946825` as the portal, and by the
  owner's rule for these accounts it was not attached again. The four
  measurements of its statements as an identity policy were not repeated
  either.
- Workforce sign-in over SAML, and with it the second environment that is
  created from nothing, tested and deleted. The final gate holds both, on the
  final build.
- The four runs of the build of `4b082b8`: the dead-letter path with the
  backlog alarm by a real breach, the Runtime with 2,200 live sessions, the
  rotation of the origin secret, and the flood at 50 requests a second.

Each of those runs stands for the build of `b54004e` only as far as what it
exercises is the same there. Two things say how far that is.

- The stack. By its events the two updates of 2026-12-05 changed 13 of its
  141 resources: the ten functions, the two policies named above and the
  published web bundle. The alarms, the queues, the user pool with its app
  client, the secrets of the origin, the distribution, and the routes of the
  API with its authorizers are as the update of 2026-12-01 left them.
- The code of the functions and of the web application. `git diff --stat
  a946825 b54004e` lists nothing for the sweeper, the sweep rules, the sweep
  queue code, the containment flow and its rules, the entry points of the
  functions, the token verification, the sign-in of the web application, the
  reader of the tenant-tag guard and the guard's statements file. It lists
  the gateway authorizer module, which every request passes: what changed
  there is what the log lines named above call a generation, and the names
  of two constants. The module as it is in `b54004e` answered the gate: the
  edge module with its flood, above.

What those runs went through that did change:

- The read path of the API, and the two governed-action modules of the second
  environment. They were answered by the API as it was. The API as it is in
  `b54004e` answered the gate: the six modules, which hold the two
  governed-action modules, the edge module and the five feature modules.
- The creation of a stack from nothing. The second environment was created
  with the constructs as they were in `dc8da49`. Since then the read role and
  the release approver's role hold one more read, and the web construct reads
  the onboarding configuration in another way.
- The portal's report on the tenant-tag guard. The statements are the ten
  that were attached, and the reader of the guard is the one that followed
  the attachment and the detachment. The shared accounts module of the gate
  ran with no guard attached.

A contain with thousands of sessions, a contain whose sweep fails, a rotation
of the origin secret, a flood at 50 requests a second, a stack created from
nothing, workforce sign-in over SAML and an attached guard were not repeated
on the build of `b54004e`.

## Runs on the build of commit `4b082b8`

Four runs were made on the build of step 2 and stand for the final build
without a second run: the dead-letter path with the backlog alarm, the Runtime
with 2,200 live sessions, the rotation of the origin secret, and the flood at
50 requests a second.

Why they stand. Between the two commits the sweeper, the sweep rules, the
containment flow and rules, the sweep queue code, the cell roles, the gateway
authorizer module, the token verification, the origin secret construct and the
edge web ACL construct did not change. `git diff --stat 4b082b8 dc8da49` on
those files lists none of them; it lists the two entry-point files of the
sweeper and of the authorizer, which changed only in how they set the log
level. The alarm wiring was run again on the final build as a check.

These four were not repeated on the final build. They were not repeated on
the build of `a946825` either, on which the alarm wiring was run once more as
a check. Between `dc8da49` and `a946825` the same command lists the
containment flow and its rules, and none of the others: "What the regression
did not repeat, and how far those runs stand" says what changed in them, and
how far the four runs stand for the build of `a946825`. They were not
repeated on the builds of `061831e` and `b54004e` either, on the second of
which the alarm wiring was run again. Between `a946825` and `b54004e` the
same command lists the gateway authorizer module, and none of the others:
"What the gate of 2026-12-05 did not repeat, and how far those runs stand"
says what changed in it.

### The dead-letter path and both alarms

2026-11-30, 01:52 to 03:51 UTC, on the build of `4b082b8`. The operations
module passed 4 of 4 in 1 h 59 min. The alarm topic is the repository's
example template.

- Wiring. Each alarm, set to ALARM by hand, executed its action on the topic,
  and the notification was in the inbox queue within a second. Each returned
  to OK by itself, the dead-letter alarm after about 20 s and the backlog
  alarm after about 81 s, and the return sent nothing.
- The dead-letter path, provoked without touching the queue's policy. After a
  real contain of the validation Runtime, the claim item of sweep 2 was
  written with administrator credentials, so that the sweeper's two deliveries
  failed. The message was set aside to the dead-letter queue 1,970 s after the
  contain. The dead-letter alarm went to ALARM, and its notification arrived
  2,091 s after the contain. The message was then removed and the Runtime
  released.
- The backlog alarm, by a real breach. The sweeper's event source mapping was
  switched off for about 70 minutes while the sweeps of a real contain waited.
  The age of the oldest message first reached the threshold of 3,600 s, with
  3,631 s reported. The backlog alarm went to ALARM, and its notification
  arrived 3,922 s after the contain. The mapping was switched on again, the
  waiting sweeps ran, and both alarms were OK at the end. The mapping's state
  was `Enabled`.

### A Runtime with 2,200 live sessions

2026-11-30, 03:44 to 04:16 UTC, on the build of `4b082b8`, in the Workstream
cell account. A Runtime with 2,200 live sessions was contained through the
portal. The account's quota is 2,500 active sessions and 25 new sessions a
second.

- The load. 2,200 sessions were created in 155.9 s, which is 14.1 a second.
  None failed and none was throttled.
- The contain request took 17.3 s. The deny statement was written and
  verified. Session discovery found 1,000 sessions, which is the request's
  limit, and said so. The request stopped 528 sessions and did not attempt 472
  before its time limit. It answered as partial, with three sweeps scheduled:
  at once, after about 2 minutes and after about 15 minutes.
- Sweep 1 ran for 112.2 s and used 128 MB of memory. Sweep 1 found 2,201
  sessions, stopped 1,673 and found that 528 had already ended. None failed,
  and the sweep's entry reads "No session was left running".
- Sweeps 2 and 3 ran for 111.6 s and 112.1 s. Sweeps 2 and 3 found 2,201
  sessions and none running.
- The containment view showed three of three sweeps done, quiet since the end
  of sweep 2, and no repeat offered.
- The rate. One sweep went through 2,201 sessions in about 112 s, which is
  about 51 ms a session, the same for a live session and for one that had
  ended.
- The Runtime's own usage figure from the service (`MemoryUsed-GBHours`,
  one-minute sums) rose from 0.027 before the load to about 55 while the
  sessions were live. It fell to 41 in the minute of the contain, to 17 in the
  next and to 0.055 in the third. The sessions' memory was given back within
  about two and a half minutes of the contain, by the request and the first
  sweep.

At that rate the 15 minutes of a sweep reach about 17,000 sessions, which is
derived from the measured rate and was not run.

The module's last check failed, and that is a defect of the check: see "Test
defects, and results that are not explained".

### A rotation of the origin secret under a probe

2026-11-30, 04:21 to 04:44 UTC, on the build of `4b082b8`. The stack held the
layout of four generations at generation 1 from its deployment. It was
deployed through the scoped role with generation 2 while a probe ran for 22
minutes.

- A person who had been handed a caller key before the rotation was served
  1,320 of 1,320 reads with that key, one read a second.
- The liveness route through the distribution, once a second, was served 1,320
  of 1,320.
- A second person read the profile again every 15 seconds and then read with
  the key just handed out: 88 of 88 profile reads and 88 of 88 reads were
  served. The key handed to that person changed once, 180 s into the probe,
  during the update: two distinct keys in all.
- Of 1,408 rounds, none went unserved.

### The flood at 50 requests a second

On the build of `4b082b8`. The figures are in the table under "Flooding".

## The tenant-tag guard, measured before any attachment

Four runs on 2026-11-30 each measured the statements as the identity policy of
probe roles in the account that two tenants share, on a live Runtime, live
Gateways and roles. None of the four attached the guard to an account. The
first two each found a defect and stopped where their gate required. The third
was made to find a set of statements that answers every request as intended.
The fourth was made to measure what the third had left open. It found that the
statements of the third let a principal of another tenant remove a tenant tag
in the minutes after it was assigned, and then measured the set that names
that removal. The statements of the repository are that set: ten statements,
3,773 characters as one policy. A fifth run, on 2026-12-01, attached that set
as a service control policy: see "The tenant-tag guard, attached as a service
control policy".

### The first measurement, the statements of `4b082b8`

01:40 to 02:56 UTC. It found a create that the statements refused and must
allow.

- Amazon Bedrock AgentCore authorizes the tags of a create as a tag request on
  the family taken literally (`runtime/*`, `gateway/*`), for a Runtime and for
  a Gateway, and that request carries the tag the create asks for as the
  resource's own.
- With the statements of `4b082b8`, the first and the third statement
  therefore refused a principal without a tenant tag that creates a Runtime or
  a Gateway with a `tenant-id` tag. That is the path of a deployment role that
  serves several tenants.
- With the first and the third statement on a Runtime or Gateway that exists
  only, five creates were sent again. A principal without a tenant tag created
  a Runtime and a Gateway for a tenant and was refused a Gateway under another
  spelling of the tag. A tenant principal created a Gateway for its own tenant
  and was refused one for another tenant.
- After a tenant tag was set or removed, some authorizations still answered
  for the tag as it had been. The last such answer of this run came 119
  seconds after a change. Later runs saw such answers for longer: the fourth
  measurement up to 244.5 seconds after a change, and the attachment run up to
  292.6 seconds.
- The portal was only read. It reported the shared account with the guard not
  found, before and after.
- Every probe was removed afterwards.

The statements were corrected in commit `1781bd7`, and the portal of the final
build looks for the statements as that commit left them.

### The second measurement, the statements of `dc8da49`

13:36 to 14:31 UTC, with the nine statements of the final build. What held,
with the statements as the identity policy of probe roles:

- A principal without a tenant tag created a Runtime and a Gateway for a
  tenant, which the first measurement had seen refused.
- A tenant principal created a Runtime and a Gateway for its own tenant and
  was refused both for another tenant.
- Under an execution role without a tenant tag, a CloudFormation stack with
  the `tenant-id` stack tag created a Runtime and a Gateway
  (`CREATE_COMPLETE`) and took one more stack tag (`UPDATE_COMPLETE`).
- The ten requests that only the first or the third statement refuses were
  refused, each naming the resource's own ARN.
- Of 91 requests of the matrix, 90 were answered as the cases file of the
  conformance suite expects.
- In nine waits of 120 seconds after a change of the tag, no late answer was
  seen.
- A session that is tagged with a tenant from outside the account passed as
  that tenant, which is the limit the operator guide states.
- The portal was only read. It reported the shared account with the guard not
  found, before and after.
- Every probe was removed afterwards.

Two defects stopped the run:

1. **Two spellings in one request.** A tenant principal that sends `tenant-id`
   with another tenant's value together with `Tenant-Id` with its own value
   was allowed. That was measured for a tag request on its own Runtime, which
   then carried the other tenant under `tenant-id`, for a tag request on a
   Gateway, and for the create of a Gateway. IAM reads the request tag and the
   resource tag from the other spelling when both are present. Another tenant
   that sends the same two tags is refused, so it is no way to take over
   another tenant's resource. The portal of the final build reads the key as
   it is spelled, and would attribute the mislabelled resource to the other
   tenant. The portal API from the build of `a946825` on takes a Runtime or
   Tool Gateway whose tags hold the key in more than one spelling for one
   that names no tenant, and that rule rests on unit tests. The create of a
   Runtime with two spellings is refused by the service itself.
2. **A Runtime endpoint created on its own.** A principal without a tenant tag
   that creates a Runtime endpoint with the tenant tag was refused. The tag
   request of that create names the endpoints of the Runtime, which the
   patterns of the first and of the third statement cover. The blueprint's
   runtime router stack creates such an endpoint.

A candidate statement, which refuses a tag request or a create that holds
another spelling of the key, was measured as an identity policy on 13
requests. It is the fifth of the ten statements the repository holds since.

Neither defect is corrected in the final build: the portal of the final gate
looks for the nine statements of `dc8da49`. Both are corrected in the ten
statements the third measurement was made of, and in the statements the
repository holds since, which are the ones the builds from `a946825` on are
made with: their portal looks for those ten. What was sent, and what the
operator has to know, is in the operator guide, "Accounts shared by several
tenants".

One thing of the first two runs was put right by the third. A Gateway makes a
workload identity for itself with its creator's permissions after its create
is answered, and the probe roles of those runs did not hold that permission.
Every Gateway that a probe role created directly in them was therefore
answered and then failed. What the two runs say of a Gateway's create is that
the create and the tag request of its tags were let through, which is what
the guard decides.

### The third measurement, ten statements from a file

17:05 to 18:33 UTC. This run is of no build: it was made of ten statements
from a file. No commit holds them: the fourth measurement found that they were
not final, and the repository went from the nine statements of `dc8da49` to
the set of the fourth. As one policy document the ten statements of this run
are 3,737 characters with the SHA-256
`6955f0728bb7c5cfca52753232e75342c888a8844aebb0f5eca0c408916e9bd9`, and their
file was 6,477 bytes. The conformance suites hold that form to those figures,
as the form the fourth measurement corrected. Against the nine statements of
`dc8da49`:

- The first and the third statement name the whole families again
  (`runtime/*`, `gateway/*`), and each leaves out a tag request whose
  `tenant-id` is the one the resource carries, which it reads as
  `${aws:ResourceTag/tenant-id}`. That is the tag request of every create.
- A fifth statement refuses a tag request on any AgentCore resource, and the
  create of a Runtime, a harness or a Gateway, that names the tag under another
  spelling at all, alone or beside `tenant-id`.
- The other seven statements are as they were.

What the run measured, with the ten statements as the identity policy of
probe roles:

- What IAM does with `${aws:ResourceTag/<key>}` in a condition value, first
  and with a tag key of its own: it puts the value of the resource's tag in
  its place. A request that sends the value the resource carries was let
  through under `StringNotEquals` and refused under `StringEquals`, and its
  twin the other way round.
- The create of a Runtime endpoint with tags is authorized as two tag
  requests: one on the Runtime's own ARN, which carries the Runtime's tenant
  tag as the resource's and, where the Runtime carries none, the tag the
  request asks for; and one on the endpoints of that Runtime taken literally,
  which carries the tag the request asks for as the resource's own.
- A refusal of a harness's create names `harness/*`. The service then creates
  the harness's Runtime with the caller's permissions and the tags of the
  create.
- The matrix: 160 steps, of which 104 are cases of the cases file of the
  conformance suite as it stood. By the last answer of each step 80 were
  refused, 76 allowed, and 4 not taken by the service, because a role and a
  session do not take one tag key in two spellings. None differs from what
  the statements say. Every refusal of an AgentCore or IAM request was an
  explicit deny in an identity-based policy.
- A principal without a tenant tag created a Runtime, a Gateway, a Runtime
  endpoint and a harness for a tenant, and a tenant principal did so for its
  own tenant. Each became ready.
- Under an execution role without a tenant tag that held the ten statements,
  two CloudFormation stacks with the `tenant-id` stack tag created a Runtime,
  a Gateway and a Runtime endpoint, took one more stack tag, took a change of
  a property and were deleted. Every stack operation completed, and no
  request of that role was refused.
- Two spellings of the tag were refused in every placement that was found,
  each beside the same principal's request in the one spelling, which passed:
  on a Runtime, on a Gateway, and in the create of a Gateway, of a Runtime, of
  a Runtime endpoint and of a harness. All 255 other spellings of `tenant-id`
  were sent, each beside the key itself, and all 255 were refused.
- A principal without a tenant tag was refused when it changed or removed a
  tag that is there, and was allowed to send the same value again.
- The Gateway requests of the first two runs were sent again on Gateways that
  became ready, with the same answers.
- The IAM policy simulator, asked about the ten statements, agreed with 131
  of the 139 cases that hold no tag key in two spellings. The other eight are
  a create action on a family taken literally, which the simulator answers
  with an implicit deny whatever the policy says. It takes no case that holds
  a tag key in two spellings.
- The policy validator of IAM Access Analyzer has no finding on the document
  as a service control policy.
- The portal was not called.
- Every probe was removed afterwards.

What the corrected statements give up against those of `dc8da49`, as the
operator guide states it: a principal without a tenant tag may send again the
value a Runtime or Gateway already has; a key that only looks like another
spelling of the tag, such as `Target-Id`, is refused beside the tag; two more
statements of the size of the largest fit into the policy, where four did;
and a tag key of letters fits up to 27 characters, where 76 did.

### The fourth measurement, the statements the repository holds now

21:59 to 23:25 UTC. This run is of no build either: it was made of statements
from two files, the ten of the third measurement and then the same ten with
one action more. The repository holds the second set since, to the byte: the
statements as one policy document are 3,773 characters with the SHA-256
`6239521ee93db1abd5433be638885fa2448173186ae45b3c2fadee644641dcb8`, the
statements file is 6,538 bytes, and the conformance suites and the unit tests
of the package pin the policy and the file by length and by SHA-256. Against
the ten statements of the third measurement, the sixth statement names
`bedrock-agentcore:UntagResource` beside `bedrock-agentcore:TagResource`, and
nothing else differs.

The run was made to measure two things the third had left open: an untag
request by a principal of another tenant in the time in which authorization
does not yet see a tenant tag, and an update of a harness on which another
tenant had set its own tenant.

What it measured with the ten statements of the third measurement as the
identity policy of probe roles:

- A series is one untag request by a principal of another tenant every 1.5
  seconds for 120 seconds, counted from the answer to the request that set the
  tag: 81 requests.
- Right after a create that carried the tag, by a principal without a tenant
  tag, all 81 were refused, on a Gateway and on a Runtime. The tag was seen at
  once.
- After a principal without a tenant tag had assigned the tenant to a Runtime
  that named none, with one request of the other tenant just before it, 24
  were refused and 57 let through, and the tag was gone 13.5 seconds after the
  assignment. On a Gateway, 53 were refused and 28 let through, and the tag
  was gone after 51.0 seconds.
- With the other tenant's request running every 1.5 seconds for 60 seconds
  before the assignment, all 81 were let through on the Runtime and on the
  Gateway, and the tag was gone with the first of them, 0.08 seconds after the
  assignment.
- The tag store was current each time. What the request met is that no
  statement of the ten names an untag request by a tenant principal where
  authorization sees no tenant tag on the resource.
- That tenant could not take the resource over: its own tag request was
  refused whether the tag was seen or not.
- After another tenant had set its own tenant on a harness that exists, an
  update of the harness by that tenant and one by the harness's own tenant
  each left the tenant tag of the harness's Runtime as it was. Each update, of
  one environment variable, sent one `UpdateAgentRuntime` without tags, no tag
  request and no create.

What it measured with the statements the repository holds since:

- The same six series: 486 requests, 486 refused, each with an explicit deny
  that names the resource's own ARN. The tag was never removed.
- Beside each request the resource's own tenant set its own value again, which
  passes only where authorization sees the tag. It did not see the tag at 0
  and 0 of the 81 moments after a create, at 2 and 4 after an assignment with
  one request before it, and at 38 and 31 after an assignment with requests
  running before it.
- A seventh series, the fifth once more for 420 seconds: 281 of 281 refused,
  no tag seen at 56 moments, the last 244.5 seconds after the assignment. In
  the first five minutes after the assignment the tag was not seen at 18, 17,
  13, 6 and 2 of 40 moments, and in the sixth and the seventh at none.
- The twins passed: the same principal removed another tag key from the same
  resource, and the tenant the tag names removed the tag once 20 answers in a
  row had shown it. The same untag request on a Runtime and on a Gateway that
  names none, which passed with the ten statements of the third measurement,
  was refused.
- 49 steps of the third measurement's matrix were sent again, among them every
  step that is an untag request or that the sixth statement takes part in: 22
  refused, 27 allowed, none differs from what the statements say. One answer
  differs from the third measurement, as intended: a tenant principal that
  removes the tenant tag of a Runtime that names none is refused.
- A tag request with the key in three spellings, and with two neither of which
  is `tenant-id`, was refused, with one value and with two.
- On a Runtime endpoint that exists, another tenant's tag request and untag
  request were refused. For a request on an endpoint's own ARN IAM reads the
  endpoint's own tags, not its Runtime's: the tenant a Runtime names was
  refused when it gave that tenant to an endpoint of that Runtime that carried
  no tenant tag.
- A tenant tag with an empty value is there for IAM: a principal without a
  tenant tag was refused when it assigned a tenant over it.
- A session that was made four seconds after the statements on the probe roles
  were changed did not get twenty answers in a row for the new statements
  within five minutes. Sessions made three and a half and six minutes after
  the change were answered for them from their first request.
- Read back from IAM before the first request and after the last, the
  statements on the probe roles were those of the file. The policy validator
  of IAM Access Analyzer has no finding on the document as a service control
  policy.
- The IAM policy simulator, asked on 2026-12-01 about the statements the
  repository holds, agreed with 162 of the 170 cases of the cases file that
  hold no tag key in more than one spelling. The other eight are a create
  action on a family taken literally, which it answers with an implicit deny
  whatever the policy says; asked about the same eight creates on every
  resource, it answered each as the cases say.
- No request was answered otherwise than the statements say, with either set.
- The portal was not called.
- Every probe was removed afterwards.

What the statements give up against those of the third measurement, as the
operator guide states it: a tenant principal can no longer remove a tenant tag
where authorization sees none, alone or among other keys; in the minutes after
an assignment in which the tag is not yet seen, that includes the resource's
own tenant; and the policy is 36 characters longer, with room for two more
statements of the size of the largest, as before.

Not proven by any of the four measurements:

- The guard inside a service control policy: whether AWS Organizations takes
  the document, and how long one takes to bind an account.
- The portal reporting an account as verified, and as not found again after a
  detach.
- How long at most a change of the tag can go unseen, and what decides it.
- A tag key other than `tenant-id`, a resource that already carries the tag in
  two spellings, and the request that sets a tenant tag with an empty value.
- The create of a harness endpoint, and an update of a harness that changes
  something else than an environment variable.
- IAM users as principals, and a session that an OIDC or SAML provider tags.

The run of 2026-12-01 put the first two of these to the test, with the guard
attached: the next section holds what it showed, and what it left open.

## The tenant-tag guard, attached as a service control policy

2026-12-01. The guard was attached as a service control policy, once, for 37
minutes 6 seconds: `AttachPolicy` at 03:35:48 UTC, `DetachPolicy` at 04:12:54
UTC. It stood on the shared account only, in `eu-west-1`. One CloudFormation
stack in the management account held one policy with the ten statements of the
repository: the statements of commit `a946825`, 3,773 characters as one
policy.

The run was first held before anything was attached, because a reading of the
shared account showed another party's deployment pipeline executing there. A
second reading corrected that (the pipeline's deployments run in the other two
accounts, its steps in the shared account run under roles that hold no action
the guard binds, its owner had stopped the execution, and a dry run of the ten
statements against 48 hours of AWS CloudTrail found no request of anyone else
that they would refuse), and the run went ahead under two conditions: to
attach only while no pipeline execution and no stack operation is in progress
in the account, and to detach at once if one starts.

Both conditions held. The account was quiet at both readings before the
attachment and at each of 38 readings, one a minute, while the guard was
attached, and no detachment was needed. AWS CloudTrail of the window holds no
refusal of a kind the guard binds from anybody but the run itself.

### Inside the policy

| What was sent | Result |
| --- | --- |
| The matrix: 175 steps | 93 refused, 78 allowed, 4 not taken by the service. None differs from what the ten statements say |
| The cases of the conformance suite's cases file | 203 of the 205 cases were sent inside the policy. The other two need a Runtime of another account and Region |
| The refusals of the matrix | Each of the 93 refusals names the service control policy with its ARN, the one by AWS STS included |
| Every other spelling of the key | All 255 other spellings of `tenant-id` were refused |
| Untag requests by a principal of another tenant, after a create that carried the tag and after an assignment | 767 requests, all refused. The tag was never removed |
| Untag requests by the tenant a resource was just assigned to, on its own tag | 202 requests in two series. 83 were refused while authorization did not yet see the tag, and 119 passed once it did, as the statements say |
| AWS CloudFormation under an execution role without a tenant tag | A create, an update of a stack tag, an update of a property and a delete passed. A twin stack whose tag spelled the key `Tenant-Id` was refused, and the refusal named the policy |
| A caller from an account that the policy does not bind, with a session tag | It acted as the tenant its tag names. That is the limit of a session tag, measured as the operator guide states it |

So in the time after an assignment the resource's own tenant is refused too,
and is not once the tag is seen. No measurement of 2026-11-30 had sent that
removal while the tag was not seen. With it, and with two steps of the matrix,
the four cases of the cases file that those measurements had left unsent,
other than the two that need a Runtime of another account and Region, were
sent inside the policy, and each was answered as the file states it: the
removal by the tenant a Runtime was just assigned to and by the tenant a
Gateway was just assigned to, each while authorization does not yet see the
tag; the removal by a principal without a tenant tag on a Runtime that names
none; and the removal by the tenant of a Runtime endpoint. The cases file
names the attachment run as the step of those four.

### The portal, with the guard attached and after the detachment

The portal was the build of `a946825`, with the ten statements in its bundle.

- The portal reported the shared account as verified at its read 14 minutes 14
  seconds after the attachment.
- It reported the account as not found at its read 30 seconds after the
  detachment.
- The shared accounts live module passed 4 of 4 with each expectation: with
  verified while the guard was attached, and with not found after the
  detachment.
- The Workstream cell account, which is in another organization, is no shared
  account in the portal's list.

### What the run measured on the way

- A session that is already in use keeps its earlier answer from Amazon
  Bedrock AgentCore for 300 seconds from its first request, after the
  attachment and after the detachment alike. A new session, and AWS IAM, had
  the new answer within seconds.
- A tag request was decided on the earlier tags up to 292.6 seconds after a
  change of the tenant tag. The fourth measurement had seen 244.5 seconds. So
  five minutes is the time to leave after a change of the tag.
- AWS CloudTrail records a request to Amazon Bedrock AgentCore that the policy
  refused as `AccessDenied` with no message. A watch for refusals by the guard
  cannot look for the policy's name in such an event.
- A tag request on a Runtime endpoint that exists is authorized on the
  endpoint's ARN and also on its Runtime's ARN.
- The blueprint's `management` stage sets a description on the policy, which
  the stack of this run did not. The portal reported verified without it.

### What the attachment run does not show

Not proven by this run:

- How soon a new session is bound after an attachment. None was made in the
  first 219 seconds.
- Any Region other than `eu-west-1`.
- An attachment that stays, in an account with real tenant deployments. This
  one lasted 37 minutes.
- A harness and IAM users, beyond the cases that were sent.
- An attachment through the blueprint's `management` stage itself. The stage
  attaches the same ten statements and also sets a description on the
  policy. The policy of this run came from a stack of the run.

### After the detachment

No policy of the guard exists in the organization, the shared account carries
`FullAWSAccess` only, and nothing of the run is left in either account. The
tagging API still lists nine entries of deleted harnesses, for which the
service answers not found.

## Steps 1 and 2: positive and negative twins

These sections are of the builds of `2dff939` and `4b082b8`. The modules
behind them ran again on the final build, with the counts under "Checks" and
"The final gate".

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
  returns, that partition holds nothing but sweeps, and no sweep of the
  contain lies in the Runtime's own partition.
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
| A fleet reader is told of the account that two tenants share, and that the tenant-tag guard was not found on it: none of the nine statements of that build is attached | A developer and a read-only user, who read at most one of its tenants, are told of no shared account. An agent's containment view says of its account what the list says |

### Browser (steps 1 and 2)

| Flow | Result |
| --- | --- |
| Step 1: the follow-ups, as a `security`, a `developer` and a `platform` user | 100 of 100. The developer's notice names the tenants read, the fleet page heads its totals "Your tenants", no "My tenants" switch is offered, and the address of another tenant's agent shows the not-found state and says nothing of hidden items. Three failed profile reads show the gate, with Retry and Sign out and nothing of the portal behind it; one failed read shows no gate; a user in no group gets the gate with the API's sentence. A failed evidence download and a failed export show the API's sentence, and the files that are saved carry the fleet's or the scoped name. Four contain and release cycles (untouched, first read delayed, first reads aborted, first read stale): the card reads "Contained" or "Not contained" as soon as the action answers, says that this is as the action verified while the read is perturbed, and settles within 35 seconds; the statement was read from the cell at each step. The only writes issued were one contain and one release per cycle |
| Step 2: a look at the new screens at 1440 px | 24 of 24. The fleet page's sections "Posture sources" and "Shared accounts"; an agent's Security posture, Data access and Tool subscriptions tabs; golden paths, with five listed; a Tool Gateway's page; my agents; onboarding. No page error, no console error, no horizontal overflow, and no full account id on any page |

## Workforce sign-in over SAML

On a second environment, through AWS IAM Identity Center. Two runs: the first
on the build of `4b082b8`, the second on the final build. Where a row names no
build, both runs saw it.

| Positive | Negative twin |
| --- | --- |
| Roles follow the groups: a person in a group mapped to the security role got `security`, one in a group mapped to the developer role got `developer`, each with the tenant of the tenant map. On the final build both maps were keyed by group id only, and that was sufficient | A person in a group that maps to no role signs in and is answered 403 by the profile read. A person in no group at all is refused by IAM Identity Center itself, and so is a person who is not assigned to the application ("No access") |
| The groups arrive as the API reads them. IAM Identity Center sends group ids, not names, in `${user:groups}`. Amazon Cognito stored the bare id for a person in one group, with no brackets, and `[<id>, <id>]` for a person in two | |
| On the final build the profile of a person in two groups lists exactly the two group ids | On the final build Amazon Cognito's own group of the provider is in the token and is no group of the person: it is in no profile |
| A federated person is signed in and holds tokens | No access token of a federated user can write `custom:groups`: three kinds of access token were tried, each was refused, and the attribute was unchanged |
| The switch to SAML replaced the app client and left the user pool | A local user's tokens from before the switch are worth nothing: the write of the attribute and the refresh with the old client id are refused, because that client no longer exists, and the old refresh token is refused on the new client. On the final build the kept token was 11 minutes old, so the refusal is no expiry |
| In local mode, before the switch, a local user signs in | That user cannot write `custom:groups` |
| Signing in through the portal's own web application, in a browser, works. On the final build the web application words the sign-in for the organization when the deployment federates, and its profile menu shows the two group ids | On the final build the web application names Amazon Cognito on the sign-in page only before the switch, where the user pool signs people in itself |
| On the final build the address of a page whose last part holds dots answers 200 with the web application, before and after the switch | A file of the bundle that does not exist answers 403 |

Also seen, in both runs:

- A change of groups in IAM Identity Center reaches the portal only at the
  person's next sign-in. An open session keeps its role until its tokens can
  no longer be renewed, up to 8 hours with the stack's settings.
- Signing out of the portal leaves the IAM Identity Center session alive.
- The user pool profile of a federated person is keyed by the IAM Identity
  Center user name.
- Amazon Cognito puts every federated user into a group of its own, named
  after the user pool and the provider, and the token carries it.

On the build of `4b082b8` the API listed that group among the person's groups.
On the final build it does no longer.

On the final build a sign-in that IAM Identity Center refuses ends in about 9
s in the module, with the reason the page gives.

Contain and release by federated responders were not run in either SAML run.
The cell holds the containment stage of the first environment only.

## The first run of the three opt-ins

2026-11-30, 07:50 to 08:25 UTC, on the build of `b4ae4c5`: step 3 before its
review. The build was deployed from a clean checkout, so that defects of the
deployment would reach the same round of fixes as the findings of the review.
These results are of that build. They are not the validation of the build that
is published: every module of this run ran again on the final build, on the
build of `a946825` and on the build of `b54004e`, and the results that count
are under "The final gate", under "The regression on the build of commit
`a946825`" and under "The gate on the build of commit `b54004e`".

- On `b4ae4c5` the collector was run once by an operator: one account, outcome
  ok, tag status ok, four requests to AWS Cost Explorer.
- On `b4ae4c5` the cost module passed 8 of 8 with one collector run and the
  comparison.
- On `b4ae4c5` the release approval module had 9 passed, 1 failed and 1
  skipped. The failed check found a defect of the product: see "What the live
  runs found, and how each was fixed". The skipped check is the refusal of a
  decider of another tenant: every decider of that run held the tenant.
- On `b4ae4c5` the change proposals module had 6 passed and 2 skipped. The
  skipped checks are the two answers to a person of another tenant.

## What the live runs found, and how each was fixed

Defects of the product and of its documents. Each was fixed before the final
gate, and the final gate or the second SAML run shows the fix, unless the row
says otherwise. Three rows are what the second and the fourth measurement of
the tenant-tag guard found, after the final build was made. They are fixed in
the statements the repository holds since, with which the builds from
`a946825` on are made, and not in the final build. Each of those fixes, and
the one of the first measurement, is shown by a measurement of the statements
as an identity policy. The attachment run then sent the matrix inside the
service control policy, and none of its answers differed from the statements.
The last row is what the gate of 2026-12-05 found on the build of `061831e`.
Its fix is in the build of `b54004e`, and the row says why no run shows it.

| Found by | What was found | How it was fixed | Shown live |
| --- | --- | --- | --- |
| SAML, first run, `4b082b8` | The operator guide told operators to key the role map and the tenant map by group names, and gave no steps. IAM Identity Center sends group ids, so following it left everyone with 403 | The guide gives the steps and says that both maps are keyed by group id; synthesis says so in a note whenever the option is on | On the final build the guide's steps were followed as written, with both maps keyed by group id only, and every person got the role and the tenant of their groups |
| SAML, first run, `4b082b8` | A comment in the identity construct said that the SAML attribute carries group names | The comment says what arrives: the values the SAML application sends, which are group ids with IAM Identity Center | By reading |
| SAML, first run, `4b082b8` | The API passed Amazon Cognito's own group of federated users through as one of the person's groups. That was harmless unless its name was a key of the role map or of the tenant map | The API leaves every user pool group whose name begins with the user pool's id and an underscore out of a person's groups | On the final build the profile lists exactly the groups that were sent, and the token still carries the other one |
| SAML, first run, `4b082b8` | The web application showed only that group as the person's groups, and worded the sign-in button for Amazon Cognito although the person signs in at IAM Identity Center | The profile menu lists the groups of the API's profile, and the sign-in page is worded for the organization where the deployment federates | On the final build, in a browser, before and after the switch |
| Step 3, `b4ae4c5` | The time since when a production approval waits was always empty. The state of a pipeline holds no time for an approval that still waits | The portal takes the time from the start of the approval's own action execution, and says in words when it could not be read | On the final build the approval is shown with the time it began to wait, and the time is the one the pipeline service lists |
| The first measurement of the tenant-tag guard, with the statements of `4b082b8` | With the nine statements as they were, a principal without a tenant tag that creates a Runtime or a Tool Gateway with a `tenant-id` tag was refused by the first and the third statement. That is the stock path of a deployment pipeline. The run stopped before any policy was attached, as its gate required | The first and the third statement name only a Runtime or Gateway that exists (commit `1781bd7`). The operator guide, the statements file and the conformance cases follow. Since the correction that followed the second measurement, the two statements name the whole family again and leave out a tag request whose tenant is the one the resource carries | In the second measurement, with the statements of `dc8da49` as the identity policy of probe roles, a principal without a tenant tag created a Runtime and a Gateway for a tenant, directly and through a CloudFormation stack with the `tenant-id` stack tag; and again in the third, with the ten statements |
| The review of step 3, `b4ae4c5` | The address of a proposal's page holds dots, and the distribution answered it as a missing file | The distribution answers every address that is not a file of the published bundle with the web application | On the final build, after the update and in the second SAML run |
| SAML, second run, `dc8da49` | Three sentences of the operator guide still described the build before the fixes: Amazon Cognito's own group among a person's groups, the sign-in button naming Amazon Cognito, and the profile menu showing that group | The three sentences were corrected in the guide after the run | A correction of a document |
| The second measurement of the tenant-tag guard, with the statements of `dc8da49` | A request that holds the tag in two spellings. A tenant principal that sends another tenant under `tenant-id` and its own tenant under `Tenant-Id` was allowed, on its own Runtime, on a Gateway and in the create of a Gateway. The run stopped before any policy was attached, as its gate required | A fifth statement refuses a tag request and a create that name the tag under another spelling at all, alone or beside `tenant-id`. It is in the repository since the correction that followed this measurement, and not in the final build | In the third measurement, with the ten statements as the identity policy of probe roles: two spellings were refused in every placement that was found, each beside the same request in the one spelling, and all 255 other spellings of the key were refused |
| The second measurement of the tenant-tag guard, with the statements of `dc8da49` | A principal without a tenant tag is refused the create of a Runtime endpoint that carries the tenant tag. The blueprint's runtime router stack creates such an endpoint | The first and the third statement name the whole family again and leave out a tag request whose tenant is the one the resource carries, which is what the tag requests of a create are. In the repository since the same correction, and not in the final build | In the third measurement a principal without a tenant tag created a Runtime endpoint with the tenant its Runtime names, directly and through a CloudFormation stack with the `tenant-id` stack tag |
| The fourth measurement of the tenant-tag guard, with the ten statements of the third | After a tenant was assigned to a Runtime or Tool Gateway that named none, a principal of another tenant removed the tenant tag with an untag request, in the time in which authorization did not yet see the new tag: 13.5 and 51.0 seconds after the assignment where one request of that tenant had gone before it, and with its first request where its requests had been running before. No statement named that request where no tag is seen. The resource then named no tenant, and that tenant could do the same after every repair. It could not take the resource over | The sixth statement names the removal beside the tag request: a tenant principal neither sets nor removes the tenant tag where authorization sees none. In the repository since the correction that followed this measurement, and not in the final build | In the same measurement, with the corrected statements as the identity policy of probe roles: the same six series were refused, 486 of 486 requests, and 281 of 281 in a seventh series of 420 seconds, while authorization did not see the tag at up to 38 of the 81 moments of a series |
| The gate of 2026-12-05, `061831e` | The registry answered one approval of a record with a conflict, and with a message that asks to try again, within a second of the record's submission. The portal answered 409 and left the approver to decide a second time, and three checks of the lifecycle module failed on it. It was the one conflict among 259 status changes that the status of the record allowed | A status change that the registry answers with a conflict is sent again by the approver function: three attempts at most, and only while two reads of the record show it as the decision found it (commit `b54004e`) | Not shown live. On the build of `b54004e` the six modules passed and none of their status changes met a conflict, so the further attempts have not run against the registry. They rest on the API's tests, which answer each call from a script in place of the registry |

## Test defects, and results that are not explained

Defects of a check, of a script or of a helper, and what a validation
deployment could not show. None is a defect of the product.

1. **A test that expected the old answer** (step 1). In the first run of step
   1 a lifecycle check expected 403 where the API now answers 404: an approver
   who acts on a record of a tenant they do not hold is answered as for an id
   that does not exist. That is the design. The test was updated, and passes
   from step 2 on.
2. **A list in a test that was one word short** (step 2). In the first run of
   step 2 the developer module failed one of four checks: the support class
   `not_released` was missing from the test's list of classes. The API was
   right. With the constant corrected the module passed.
3. **A count in a test** (SAML, first run). The federated module, as committed
   then, failed one check in SAML mode: it expected exactly two groups for a
   person in two groups, and the API of `4b082b8` listed three. With the
   assertion corrected in a copy, the module passed. On the final build the
   committed module asks for exactly the groups that were sent, and passes.
4. **A check that cannot tell what it asks** (scale, `4b082b8`). The scale
   module's last check invoked 100 of the stopped session ids again after the
   release and expected each to answer from another process. 39 did, and 61
   answered from the process they were made on. On this Runtime that tells
   nothing: the validation agent answered with two boot ids across 2,200
   sessions, so that id does not tell a stopped session from a kept one. The
   module of the final build judges a contain by the Runtime's own usage
   figure from the service instead.
5. **A first execution that ended in its Source action** (step 3, `b4ae4c5`).
   The fixture pipeline's first execution failed with "The provided role does
   not have permissions", because the role had been made seconds earlier. The
   local helper that makes the fixture now waits before it makes the pipeline,
   and starts one more execution when the first ends that way. The helper is
   no part of the repository.
6. **Twins that a deployment could not show** (step 3, `b4ae4c5`). Every
   person of that run who may decide held the tenant, so the answer to a
   decider of another tenant was skipped. For the final gate the tenant map
   gives the approvers group one tenant only, and the release module and the
   proposals module show that answer.
7. **A check that asked for more than the product promises** (the final gate).
   The edge module asserted that every one of 600 requests at the API's own
   endpoint is answered 403. On the final build 141 of them were answered 503
   by the gateway. Read from the function's metrics: the burst found few
   environments of the authorizer function warm; each new environment took
   about 1.1 s to start, with 29 cold starts and 1.37 s at most; the
   function's reserved concurrency of 50 was reached; and AWS Lambda throttled
   141 invocations in that second. On the build of `4b082b8` all 600 were
   refused 403. What the product promises is that nothing of such a burst is
   served and that it uses no budget, and that held. The check now accepts a
   503 of the gateway for the burst's own requests and records the count.
8. **A stale expectation of a browser script** (the final gate). The look at
   the earlier screens expected the "My tenants" switch for a scoped reader,
   which a scoped reader is no longer offered. With the expectation corrected
   the look passed 35 of 35.
9. **Not explained** (step 1). In the first run of step 1 one containment
   check, the one that plants a statement with the portal's identifier that
   denies nothing, saw 3 of 12 invocations still refused. It did not reproduce
   when the module was run again (22 passed). It is consistent with a release
   from earlier in the same run that was still spreading, host by host. That
   is not proven. The same check failed once more on 2026-12-04, from 15:12
   to 15:25 UTC, in a run of the six modules on the build of `a946825` that
   is none of the runs in the table at the top: 1 of 12 invocations was
   still refused, and the other 87 checks passed with the 2 opt-in checks
   skipped. The check passed in both gates of 2026-12-05. That failure is
   not explained either.
10. **A check that stood before its precondition** (the gate on `061831e`).
    The gate ran the alarm wiring check right after the six modules. The
    operations module starts only on an empty sweep queue, and the queue
    still held 7 delayed messages, the sweeps of the contains before it. The
    module stopped in its setup, before any of its four checks and before it
    changed anything. In the gate on `b54004e` the check stands last, behind
    a wait for both queues to be empty.
11. **Two browser flows on an overloaded host** (the gate on `b54004e`). In
    the gate the containment flow ended with 24 of 25. Its check that the
    security person sees the agent as contained, with who contained it and
    why, did not find that three seconds after the contain was answered. The
    screenshot the flow took then shows the card as the page draws it while
    the state is being read again: contained, as the action verified it.
    Every later check of the flow passed, those of the effect among them.
    The follow-ups of step 1 stopped after 7 checks, all of which had
    passed, when a page did not finish loading within 30 seconds. The host
    that ran the browser was overloaded: at 04:19 UTC, ten minutes after the
    second of the two flows had ended, its load averages over 1, 5 and 15
    minutes were 61, 85 and 100, on 11 cores. Run again on the same build
    with the same scripts, from 14:35 to 14:45 UTC and with load averages
    between 3 and 5, the two flows passed 25 of 25 and 100 of 100. The web
    bundle of that build is byte for byte the one of `061831e`, on which
    both flows had passed in the gate. What the API answered the browser in
    the minutes of the first run was not measured: the load of the host is
    what the two runs are consistent with, and it is not proven as the
    cause.

What a signed-in person whose authorizer answer had to be made in the second
of the burst of item 7 would have been answered was not measured.

## The open items of the previous record, one by one

Where a row rests on the final build, the regression ran the modules and the
browser flows behind it again on the build of `a946825`, and the gate of
2026-12-05 ran them once more on the build of `b54004e`. The rows on workforce
sign-in over SAML, on the Runtime with thousands of live sessions, and on the
dead-letter path with the two alarms rest on runs that were not repeated on
either of those builds.

| Item | State now | Rests on |
| --- | --- | --- |
| The sweeper runs under the same role as the containment function | Closed. The sweeper has a role of its own, the role it assumes in a cell holds no policy write, and it writes its own partition of the audit trail | Step 1: deployment, containment module. Again on the final build |
| The permission that writes the deny statement cannot be limited to that statement | Open. IAM cannot restrict the content of a resource policy | Guide, "Known limits" |
| A principal that may change the sweep queue itself, or invoke the sweeper, is a protected authority of the Platform account | Open, by design | Guide, "Known limits" |
| The API endpoint is reachable from the internet, and one signed-in user can degrade the read routes and, above about a hundred requests a second, the emergency routes | Closed, with a remainder. The API's own endpoint refuses every request without the origin secret, and a flood is limited per person and per source address. The remainder is the time the web ACL needs to act: 18 to 46 seconds in these runs, during which the route budgets are the bound | Step 2: request path, flooding. Again on the final build |
| A tenant with many contained Runtimes and very many sessions can delay other tenants' sweeps, which the backlog alarm reports | Open. The backlog alarm and its delivery to a topic are shown live | "The dead-letter path and both alarms" |
| In a shared account the tenant tag is an authority that the account must guard | Closed for one attachment. The guard is an opt-in service control policy, of ten statements since the correction that followed the second measurement, and the portal reports its state. Four measurements of the statements as the identity policy of probe roles came first. The first found the defect that commit `1781bd7` corrects. The second found two more, in the nine statements of the final build. The third was made of ten statements that correct them. The fourth found that those ten let a principal of another tenant remove a tenant tag in the minutes after it was assigned, and then measured the ten the repository holds since, which name that removal: every request of it was answered as intended. Those ten were then attached as a service control policy on 2026-12-01, once, for 37 minutes 6 seconds, to the shared account: inside the policy none of 175 steps differed from the statements, and the portal of the build of `a946825` followed the attachment and the detachment with its report. Open: another Region, and an attachment that stays in an account with real tenant deployments | Step 2 and the final gate: shared accounts module. "The tenant-tag guard, measured before any attachment" and "The tenant-tag guard, attached as a service control policy" |
| Reads are not scoped by tenant | Closed. Reads are scoped by tenant by default | Step 1: read-scope module, browser. Again on the final build |
| The two-person rule is as strong as the identity provider's guarantee of one subject per person | Open | |
| The scoped execution role can read every event source mapping of the account and Region and tag any of them | Open, unchanged | |
| A production deployment of these stages | Open. None is on record | |
| Organization-wide telemetry | Open. No work on it is in this release | |
| The Entra ID and SAML sign-in options | Microsoft Entra ID stays on unit and conformance tests, by a decision of the blueprint's owner. SAML: closed for AWS IAM Identity Center. The option was corrected first (a user pool attribute for the groups, added to the deployed user pool in place, and a workforce app client), and sign-in was then shown on a second environment, on two builds | Step 1: deployment. "Workforce sign-in over SAML" |
| Two tools changing the same Runtime resource policy at the same moment | Open. The service offers no conditional write | |
| A Runtime with thousands of live sessions | Closed for 2,200 live sessions, on the build of `4b082b8` | "A Runtime with 2,200 live sessions" |
| The path of a sweep that fails twice, the alarm on waiting sweeps, and delivery to a topic | Closed, on the build of `4b082b8`. The alarm wiring was run again on the final build, on the build of `a946825` and on the build of `b54004e` | "The dead-letter path and both alarms" |
| The session policy on the sweeper's role assumption: unit tests only | Superseded. The limit is the sweeper's role, and the session policy is a second layer | Step 1 |
| The rule for a repeated contain after its sweeps have run, the limits on reloads of the inventory, the bound of 2,000 entries on what a release reads, the 48-hour limit on signing keys: unit tests only | Unchanged | |
| The state card lagged a successful contain in one browser run | Closed. The card follows the result the action verified | Step 1: browser, 100 of 100. Again on the final build |
| Cost by allocation tag and findings of the account's security services: not built | Findings of the security services: built, and shown live in step 2 and on the final build. Cost: built as an opt-in, and shown live on the final build for an account's totals, the status of the tags and a figure that is not known | Step 2: posture module. The final gate: "Billed cost" |

Three smaller follow-ups of that release were closed with step 1 and are in
the browser runs above: the signal on the containment view, the API's sentence
on a failed download, and a failed profile read that used to leave a session
without roles.

## Not validated yet

- The tenant-tag guard beyond the one attachment that was run: any Region
  other than `eu-west-1`, how soon a new session is bound after an attachment,
  an attachment that stays in an account with real tenant deployments, a
  harness and IAM users beyond the cases that were sent, and an attachment
  through the `management` stage itself. The guard was attached once, to one
  shared account, for 37 minutes 6 seconds.
- Microsoft Entra ID sign-in: unit and conformance tests only, by a decision
  of the blueprint's owner.
- Billed cost with tagged spend: an allocation by tag, and an agent's billed
  figure. The cost allocation tags were activated on 2026-11-29, and no cost
  carried a tag value at the final gate.
- Release approval on a Workload pipeline of the blueprint. The release check
  ran against a fixture pipeline that deploys nothing. On 2026-12-05 the
  fixture also held one step the portal does not decide and, for one run on
  each build of that day, the mark of a pipeline that takes its approval only
  with a release receipt. Not run: any of the manual approvals of a Workload
  pipeline that the portal does not decide, a pipeline with a real canary,
  and an approval given through the portal that a real canary then refuses.
- The further attempts of a status change that the registry answers with a
  conflict. The registry answered one conflict among 259 status changes, and
  one cannot be brought about at will. The attempts rest on the API's tests,
  which answer each call from a script in place of the registry.
- Change proposals for the policy mode with their promotion check, and the
  removal of a tool. The proposals check proposes the addition of a tool.
- A sweep over many thousands of ended sessions in the eight-hour window. The
  reach of one sweep is derived from the measured rate.
- A production deployment, a deployment from a pipeline, and a rollback.

Not run in any of these runs either, and so not proven:

- The read-scope opt-out, `agenticai/portalReadScope=fleet`.
- What the portal answers for a Runtime or Tool Gateway whose tags hold the
  `tenant-id` key in more than one spelling. The rule that such a resource
  names no tenant is in the portal API from the build of `a946825` on, and
  rests on unit tests.
- A portal of this release against a cell that has not redeployed its
  containment stage, which is the case in which every background sweep fails
  with the hint to redeploy.
- A write that the service refuses under the deployed roles of the sweeper,
  the containment function, the release approver and the two proposal
  functions. The probes read the policies and ask IAM to evaluate them.
- The pre-promotion check on an engine that only logs, and the verdicts of
  effective access per tool against a Tool Gateway whose policies are known in
  advance.
- Amazon Inspector's read of a container image, and a GuardDuty finding that
  names a Runtime's role.
- Golden-path adoption for agents that declare a golden path, and the latest
  pipeline execution in "my agents".
- On the final build: that an approver is sent the names of an agent's role
  and data stores. The check was skipped, because no approver of that tenant
  map holds the agent's tenant. Step 2 shows it on the build of `4b082b8`.
- On the builds of `a946825`, `061831e` and `b54004e`: workforce sign-in over
  SAML with its second environment, and the four runs of the build of
  `4b082b8`. The final gate and the runs of `4b082b8` show them on those
  builds. "What the regression did not repeat, and how far those runs stand"
  and "What the gate of 2026-12-05 did not repeat, and how far those runs
  stand" say how far that reaches.
- On the builds of `061831e` and `b54004e`: the tenant-tag guard attached as a
  service control policy. It was attached once, with the build of `a946825`
  as the portal, and by the owner's rule for these accounts not again.
- A second person behind the same source address as a flood above the limit
  per address.
- What a signed-in person is answered in the second in which a burst of new
  header values uses up the authorizer function.
- How long the web application is unusable during the upgrade.
- A second and a third rotation of the origin secret on one stack, and a step
  larger than one.
- With billed cost: a budget that exists, a cost reader in a management
  account, a portal without the billing tag reader, an account that several
  tenants hold, a reading that is cut at its page limit, a run that the
  schedule started, and the collector's alarm reaching a topic.
- With release approval: the approval action `ProdGatewayApproval`, a pipeline
  with an evaluation gate, a list of what was deployed before the approval
  that is not empty, a stage that was retried, a pipeline whose executions run
  in parallel, and an answer that the pipeline service refuses or does not
  reply to. Of the pause and of the rule about a release receipt: two pauses
  at once, a pause while a production approval waits, a declaration of the
  pipeline that cannot be read, and the panel of the web application with a
  pause or with the sentence of that rule. The browser's look at the release
  approval screen ran while nothing waited.
- With change proposals: the read of a cell through its fleet reader by the
  two proposal functions, the answer to a proposer of another tenant, the link
  to the repository host's new-file page, and a merged descriptor applied by a
  pipeline's operator.
- A decision or a proposal made by a click in a browser. The browser runs of
  the final gate, of the regression and of the gate of 2026-12-05 looked at
  the screens.
- With workforce sign-in over SAML: contain and release by federated
  responders, a map key named after Amazon Cognito's own group, turning the
  option off again, a person in more than two groups, the limit of 2,048
  characters on a person's groups, group values with spaces or punctuation,
  and any SAML provider other than AWS IAM Identity Center.

## What is left in the accounts

In general terms. No id of an account or of a resource is recorded here.

- Every live and browser run created its own users, named with a per-run
  marker, and removed exactly those. The registration that the edge module
  creates is removed by the run.
- The second environment of each SAML run was torn down after its run: its
  stack, user pool, distribution and temporary Registry are gone, and IAM
  Identity Center holds no test user, group or application of either run.
- The validation Runtime of the scale run was removed after the run. The
  message of the dead-letter run was removed, the Runtime it had contained was
  released, the sweeper's event source mapping is `Enabled`, and both alarms
  were OK at the end.
- Left in place on purpose, in the Platform account: the first environment, on
  the build of `b54004e` since 2026-12-05, with billed cost, release approval
  and change proposals switched on and the origin secret at generation 2; the
  alarm topic of the example with its inbox queue; and the fixture pipeline of
  the release check, with its stage `Roles` and without the marker.
- Left in place on purpose, in the cell account: the fleet reader with its
  three grants, the containment stage and the cost reader stage. In the
  management account: the billing tag reader stage, and the CloudFormation
  execution role that was made for it.
- Left as their owner set them for this validation: the security services in
  the cell account, and the cost allocation tags in the payer account.
- In the portal's audit trail, which is never shortened: the release decisions
  and the proposals of the runs, each named with its run's marker. None of
  them waits. The proposals that were approved count for 30 days where the
  portal asks who proposed a change of the Workstream; their proposers were
  users of the runs, which no longer exist.
- Nothing of the four measurements of the tenant-tag guard is left. Their
  probe roles, Runtimes, Gateways, Runtime endpoints and harnesses and the
  probe stacks of the second and of the third were removed, and they created
  no service control policy. Nothing of the attachment run is left either, in
  either account: its policy was detached after 37 minutes 6 seconds, no
  policy of the guard exists in the organization, and the shared account
  carries `FullAWSAccess` only. One thing a search by tag still shows: the
  tagging API lists nine entries of deleted harnesses, for which the service
  answers not found, so there is nothing that could be deleted.
