/**
 * SCP-14: tenant-tag guard for accounts that several tenants share. Opt-in.
 *
 * The reference model is one Workstream cell per account, and there the
 * account says whose an AgentCore Runtime or Tool Gateway is. When cells of
 * several tenants share one account, the Agent Factory Portal takes the
 * tenant from the resource's own `tenant-id` tag, so the tag is an authority:
 * whoever can write it decides which tenant reads the resource, and which
 * tenant's responders may contain a Runtime. This SCP ties the tag to the
 * tenant of whoever writes it.
 *
 * Resource tag statements. The first four and the claim statement are on
 * AgentCore Runtimes and Tool Gateways:
 *   - TheTenantTagStaysWithItsTenant: a tag that is there is changed or
 *     removed only by a principal whose own `tenant-id` tag equals it.
 *   - TheTenantTagIsSetToItsOwnTenant: a tenant principal sets the tag only
 *     to its own tenant, in a tag request and in the tags of a create.
 *   - OnlyATenantPrincipalChangesTheTenantTag: a principal without a
 *     `tenant-id` tag does not change or remove a tag that is there.
 *     Neither this statement nor the first is about a tag request that
 *     sends the value the resource carries. Such a request changes nothing,
 *     and it is what the tag request of every create is (see "measured"
 *     below).
 *   - TheTenantTagHasOneSpelling: nobody sets or removes the tag under
 *     another spelling alone, such as `Tenant-Id`.
 *   - TheTenantTagIsSetInOneSpellingOnly: nobody sets the tag under another
 *     spelling at all, alone or beside `tenant-id`. It stands on every
 *     resource: a tag request on any AgentCore resource, and the create of a
 *     Runtime, a harness or a Gateway.
 *   - NoTenantPrincipalClaimsWhatNamesNoTenant: a tenant principal gives no
 *     tenant, its own included, to a Runtime or Gateway that carries none,
 *     and removes no tenant tag from one on which IAM sees none. The second
 *     half is for the minutes in which a tag that was just assigned is not
 *     yet seen (see "the late change" under "measured" below).
 *   - ATenantPrincipalCreatesOnlyForItsOwnTenant: a tenant principal creates
 *     a Runtime, a Gateway or a harness with its own tenant or with no
 *     tenant tag, never with another tenant's. (The tags of a harness become
 *     those of the Runtime it manages.)
 * docs/AGENT_FACTORY_PORTAL.md ("Accounts shared by several tenants") shows
 * every statement of the guard, and a conformance test keeps the guide and
 * this module equal.
 *
 * Principal tag statements, which bind only a principal that carries the tag:
 *   - ATenantPrincipalNamesOnlyItsOwnTenant: it tags a role, a user or a
 *     session only with its own tenant.
 *   - ATenantPrincipalDoesNotRemoveATenant: it removes the tag from no role
 *     or user, in any spelling.
 *   - WhatATenantPrincipalCreatesIsItsTenants: a role or user it creates
 *     carries its own tenant from the start.
 * Without these three a tenant's deployment role that may tag roles could
 * name itself, or a role it creates, as another tenant and then pass the
 * resource tag statements.
 *
 * What each kind of principal can do to the tag of a Runtime or Gateway:
 *   - A tenant principal (it carries `tenant-id`): create one with its own
 *     tenant, or with none; set its own tenant again on one that names it;
 *     remove the tag from one that names it. Nothing else: not another
 *     tenant's value, not on another tenant's resource, and not on a
 *     resource that names no tenant, where it neither sets the tag nor
 *     removes it. A resource that was just assigned a tenant can still name
 *     none for IAM for some minutes, and for that long its own tenant is
 *     refused as well.
 *   - A principal without the tag that the SCP binds (an administrator, a
 *     deployment pipeline that serves several tenants): create one with any
 *     tenant, and give a tenant to one that names none. That is how a tenant
 *     is assigned, as it is for a role. It cannot change or remove a tag
 *     that is there. It may send again the value that is there, which
 *     changes nothing.
 *   - Nobody the SCP binds names the tag under another spelling at all, in a
 *     tag request or in the create of a Runtime, a harness or a Gateway, and
 *     nobody removes it from a Runtime or Gateway under another spelling
 *     alone.
 *   - A principal the SCP does not bind (the management account, a
 *     service-linked role): nothing here applies to it.
 * The conformance suite holds this table request by request
 * (tests/conformance/fixtures/tenant-tag-guard-cases.json).
 *
 * Why spelling matters. IAM reads a condition key such as
 * `aws:RequestTag/tenant-id` or `aws:ResourceTag/tenant-id` in any spelling
 * of the tag key, and compares the tag keys of a request (`aws:TagKeys`)
 * exactly (IAM User Guide, "AWS global condition context keys"). AgentCore
 * keeps a tag in another spelling as a tag of its own: a Runtime that
 * carries `tenant-id` and is sent `Tenant-Id` then carries both (measured
 * 2026-11-30; its developer guide calls tag keys not case sensitive). The
 * tag keys of an IAM role or user are not case sensitive: there the second
 * spelling replaces the first. So:
 *   - a request that names the tag only as `Tenant-Id` is not seen by a
 *     statement that compares the request's keys exactly, and what it
 *     writes stands beside the tenant tag. TheTenantTagHasOneSpelling
 *     refuses every such request on a Runtime or Gateway, whoever sends it:
 *     a tag request, an untag request and the tags of a create;
 *   - a request that names the tag as `tenant-id` and as `Tenant-Id` hands
 *     IAM two values for one condition key. Measured: IAM then reads the
 *     request's tag from the spelling that is not the policy's, and the tag
 *     of a resource that carries both in the same way. A tenant principal
 *     that sent another tenant under `tenant-id` and its own tenant under
 *     `Tenant-Id` therefore passed the value statement and the create
 *     statement, on its own Runtime, on its own Gateway and in the create of
 *     a Gateway, and the resource then carried the other tenant under the
 *     key the portal reads. TheTenantTagIsSetInOneSpellingOnly refuses a tag
 *     request and a create that name the tag under another spelling at all;
 *   - a request that removes `TENANT-ID` from a role removes the role's
 *     tenant tag. The statement about removing reads the request's keys in
 *     any spelling.
 * A Runtime or Gateway that already carries the tag under another spelling
 * when the guard is attached is outside it: remove that tag first.
 *
 * How the fifth statement tells another spelling. IAM has no operator that
 * says "equal in any case and not equal as written" of one value of a key
 * with several values. The statement lists one pattern for each letter of
 * the key: the key up to that letter, the letter in the other case, `?` for
 * every later letter, every other character as it is. Every other spelling
 * of the key matches exactly one of them, the one of its first letter that
 * differs, and the key itself matches none (checked for all 256 spellings
 * of `tenant-id`, and the 255 others were sent). Beside it stands the
 * condition that the request names the tag in some spelling, which keeps
 * the patterns from refusing a request that has nothing to do with the tag.
 * A key without a letter has no other spelling, and for such a key the
 * statement is left out.
 *
 * It is attached to named accounts only, never to an OU. In an account with
 * one tenant no principal carries the tag, and nobody could change a tenant
 * tag that is there. `OrganizationConstruct` attaches it to the account ids
 * the operator names and to nothing else, and it is not part of
 * `buildScpSet`.
 *
 * What the operator must have in place in a guarded account:
 *   - whoever deploys for one tenant only carries that tenant's `tenant-id`
 *     (a CloudFormation execution role of that tenant's pipeline, a
 *     GatewayAdmin role). A role that deploys for several tenants carries no
 *     tenant tag: the guard then trusts it to name the right tenant, so the
 *     pipeline behind it must decide which tenant a stack names;
 *   - each tenant stack carries the `tenant-id` stack tag, as the
 *     blueprint's stacks do, so the roles a tenant principal creates carry
 *     it. Every role such a stack creates is then a principal of that
 *     tenant for this guard;
 *   - the tag is set when the Runtime or Gateway is created. One that names
 *     no tenant can be given one only by a principal without a tenant tag.
 *
 * What is documented, what was measured, and what was not:
 *   - Documented (Service Authorization Reference, read 2026-11-29):
 *     `TagResource` on a Runtime or a Gateway supports `aws:RequestTag`,
 *     `aws:ResourceTag` and `aws:TagKeys`, and `UntagResource` the last two.
 *     `CreateAgentRuntime`, `CreateHarness` and `CreateGateway` support
 *     `aws:RequestTag` and `aws:TagKeys`, and name no resource type.
 *   - Measured four times on 2026-11-30, each time as the identity policy of
 *     probe roles in an account that two tenants share. The first
 *     measurement was of the statements of commit `4b082b8`, the second of
 *     those of `dc8da49`, and the third of ten statements that differ from
 *     the ones this module renders now in one action: the claim statement
 *     named `TagResource` alone. The fourth was of those ten first and then
 *     of the statements this module renders now. A fifth run, on
 *     2026-12-01, had the statements this module renders now attached to
 *     one such account: see "the attachment run" below.
 *   - Measured, a create (a Runtime and a Gateway, in each of the first
 *     three runs): it is authorized against the family taken literally,
 *     `.../runtime/*` or `.../gateway/*`. Not against `*`, and not against
 *     the new resource's own ARN. That holds for the create action and for
 *     the `TagResource` that authorizes its tags, and that tag request
 *     carries the request's tags as the resource's own:
 *     `aws:ResourceTag/tenant-id` holds the value the create asks for. So
 *     for IAM "a tag that is there" is also true of a resource that is only
 *     being created. What the statements made of that, in three forms:
 *       1. At `4b082b8` the first and the third statement named the whole
 *          family and refused the tagged create of every principal without
 *          a tenant tag, a stock CloudFormation execution role included.
 *          That stopped the first run.
 *       2. From `1781bd7` to `dc8da49` they named ids of two characters or
 *          more (`runtime/??*`), which every id is and the family taken
 *          literally is not. The second run found two defects in that form.
 *          A Runtime endpoint that is created on its own with the tag was
 *          refused for a principal without a tenant tag: one of its tag
 *          requests names `runtime/<id>/runtime-endpoint/*`, which
 *          `runtime/??*` covers. And the request with two spellings of
 *          "Why spelling matters" passed.
 *       3. Now they name the whole family again and leave out a tag request
 *          whose `tenant-id` is the one the resource carries:
 *          `StringNotEquals` of `aws:RequestTag/tenant-id` against
 *          `${aws:ResourceTag/tenant-id}`. That is the tag request of every
 *          create, and a request that sends again the value a resource
 *          already has. An untag request has no request tag, so
 *          `StringNotEquals` holds and removing is theirs as before. The
 *          two statements no longer rest on an id having two characters,
 *          nor on a tag request on a resource that exists never being
 *          authorized against the family. The claim statement names
 *          `runtime/??*` as it did: it was measured in that form.
 *   - Measured, the variable (third run, with a tag key of its own before
 *     anything of the guard was on a role): IAM puts the value of the
 *     resource's tag in the place of `${aws:ResourceTag/<key>}` in a
 *     condition value and compares. Under `StringNotEquals` a request that
 *     sends the value the resource carries is let through and one that
 *     sends another is refused; under `StringEquals` it is the other way
 *     round. Where the resource carries no such tag the variable has no
 *     value, and `StringNotEquals` holds. The guard's statements do not
 *     reach that case: both name `Null aws:ResourceTag/tenant-id false`
 *     beside the variable.
 *   - Measured, an endpoint (third run): `CreateAgentRuntimeEndpoint` with
 *     tags is authorized as two tag requests, both with the request's tags
 *     and keys. One is on the Runtime's own ARN: as the resource's tenant
 *     tag it carries the tag the Runtime carries and, where the Runtime
 *     carries none, the tag the request asks for. The other is on the
 *     endpoints of that Runtime taken literally
 *     (`runtime/<id>/runtime-endpoint/*`) and carries the tag the request
 *     asks for as the resource's own. The create is refused when either is,
 *     and the Runtime's own tags are not changed by it. So with the tag an
 *     endpoint is created by a principal without a tenant tag for the
 *     tenant its Runtime names or on a Runtime that names none, and by a
 *     tenant principal for its own tenant on a Runtime that names its
 *     tenant or none. Every other endpoint with the tag is refused.
 *   - Measured, a harness (third run): a refusal of `CreateHarness` names
 *     `harness/*`. After the create is answered the service makes, with the
 *     caller's permissions, a Runtime that carries the tags of the create,
 *     that Runtime's workload identity and by default a Memory. The create
 *     statement and the fifth statement stand on `*` and see the create
 *     action; the Runtime the harness makes is created like any other.
 *   - Measured, a workload identity (third run): a Gateway makes one of its
 *     own name with its caller's permissions after the create is answered.
 *     That request carries no tags, so no statement here has anything to
 *     say to it. A Runtime makes one during its create, and that request
 *     carries the tags of the create.
 *   - Measured (each run): a tag request on a Runtime or Gateway that exists
 *     is authorized against that resource's own ARN, which is the resource
 *     the Service Authorization Reference lists for it. Every refusal of
 *     such a request named it.
 *   - Measured, the stock path (second and third run): under a
 *     CloudFormation execution role without a tenant tag, stacks with the
 *     `tenant-id` stack tag created a Runtime, a Gateway and, in a stack of
 *     its own, a Runtime endpoint, took one more stack tag, took a change
 *     of a property and were deleted. No request of that role was refused.
 *     On a new stack tag the handlers send a tag request with the new key
 *     alone, and on a change of a property no tag request at all.
 *   - How far the third measurement goes: 160 steps, of which 104 are cases
 *     of the cases file as it stood (118 of its 120 cases were sent; the
 *     two on a Runtime in another account and Region cannot be). By the
 *     last answer of each step 80 were refused, 76 allowed and 4 not taken
 *     by the service (a role and a session do not take one tag key in two
 *     spellings). None differs from what the statements say, and every
 *     refusal of an AgentCore or IAM request was an explicit deny in an
 *     identity-based policy.
 *   - Measured, the late change (fourth run). A series is one untag request
 *     by a principal of another tenant every 1.5 seconds for 120 seconds,
 *     counted from the answer to the request that set the tag. Six were
 *     sent, three on a Runtime and three on a Gateway, first with the ten
 *     statements of the third run:
 *       1. Right after a create that carried the tag, IAM saw the tag at
 *          once: 81 of 81 requests were refused, on a Gateway and on a
 *          Runtime.
 *       2. After a principal without a tenant tag had assigned the tenant
 *          to a resource that named none, IAM went on answering some
 *          requests for a resource without the tag, and no statement of the
 *          ten named an untag request by a tenant principal there. Where
 *          one request of the other tenant had gone before the assignment,
 *          the tag was gone 13.5 seconds (Runtime) and 51.0 seconds
 *          (Gateway) after it. Where such requests had been running for a
 *          minute before it, the tag was gone with the first of them, 0.08
 *          seconds after it. The tag store was current each time: the tag
 *          was really removed.
 *     With the claim statement as it is now, the same six series were 486
 *     requests and 486 refusals, and the tag was never removed. Beside each
 *     request the resource's own tenant set its own value again, which is
 *     refused only where IAM sees no tag: that was so at 0, 0, 2, 4, 38 and
 *     31 of the 81 moments of a series. A seventh series ran for 420
 *     seconds: 281 of 281 refused, no tag seen at 56 moments, the last
 *     244.5 seconds after the assignment. What decided was whether the
 *     resource had been asked about shortly before the change. Why, and
 *     how long it can last at most, was not measured.
 *   - Measured, the rest of the fourth run, with the statements as they are
 *     now: 49 steps of the third run's matrix, among them every step that
 *     is an untag request or that the claim statement takes part in (22
 *     refused, 27 allowed, none differs from what the statements say; one
 *     answer changed against the third run, as intended: a tenant principal
 *     that removes the tenant tag of a Runtime that names none is refused);
 *     a tag request with three spellings of the key, and with two neither
 *     of which is `tenant-id` (refused, with one value and with two: which
 *     value IAM reads there is still not known, and the keys alone decide);
 *     and a tenant tag with an empty value, which is there for IAM: a
 *     principal without a tenant tag was refused when it assigned a tenant
 *     over it, and a tenant principal when it removed it. By the statements
 *     neither kind of principal changes or removes such a tag: its repair
 *     is for a principal the policy does not bind.
 *   - Measured, an endpoint that exists (fourth run): for a request on an
 *     endpoint's own ARN, IAM reads the endpoint's own tags as the
 *     resource's, not its Runtime's. Another tenant's tag request and untag
 *     request on an endpoint that names a tenant were refused. An endpoint
 *     without the tenant tag is held like a Runtime that names none: a
 *     tenant principal gives it no tenant and removes none from it,
 *     whatever its Runtime names.
 *   - Measured, a harness's update (fourth run, with the ten statements of
 *     the third): after another tenant had set its own tenant on a harness
 *     that exists, which the guard lets through, `UpdateHarness` by that
 *     tenant and by the harness's own left the tenant tag of the Runtime
 *     the harness manages as it was. Each update, of one environment
 *     variable, sent one `UpdateAgentRuntime` without tags, no tag request
 *     and no create.
 *   - Measured, a policy change (fourth run, identity policies): a session
 *     made four seconds after the statements on a role were changed did not
 *     get twenty answers in a row for the new statements within five
 *     minutes. Sessions made three and a half and six minutes after the
 *     change were answered for the new ones from their first request.
 *   - Documented (same reference): `UpdateHarness` also authorizes
 *     `CreateAgentRuntime`, and `UpdateGateway` `CreateGateway`. Such a check
 *     carries no tag, so the create statement binds only a request that
 *     names the tenant, and a create without the tag is let through.
 *   - Documented (AgentCore developer guide, harness operations): the
 *     Runtime a harness manages gets the tags of `CreateHarness`; tags set
 *     on the harness later stay on the harness.
 *   - Documented (IAM User Guide, "Policy variables with no value"): for a
 *     principal without the tag, `StringNotEquals` against
 *     `${aws:PrincipalTag/tenant-id}` matches, so the first statement
 *     already refuses it on a tag that is there. The third says so with
 *     `Null`. The one variable it holds is the resource's tag, which is
 *     there wherever the statement applies.
 *   - The IAM policy simulator answers how IAM reads each statement for the
 *     requests of `tests/conformance/fixtures/tenant-tag-guard-cases.json`
 *     (`tests/bootstrap`, on request). It does not say what a service puts
 *     into a request, which is what was measured. It does not take a case
 *     that holds a tag key in two spellings, and it answers a create action
 *     on a family taken literally with an implicit deny whatever the policy
 *     says: those actions name no resource type.
 *   - Measured inside an SCP, once, on 2026-12-01 (the attachment run). The
 *     ten statements this module renders stood as one service control
 *     policy on one account that two tenants share, in `eu-west-1`, for 37
 *     minutes 6 seconds, and were then detached. The policy came from a
 *     CloudFormation stack of that run in the management account, which
 *     held one policy with these ten statements. What the run showed:
 *       - AWS Organizations takes this document (a policy variable on a
 *         resource tag and `ForAnyValue:StringLike`) as a service control
 *         policy. Of the 175 steps of the matrix, 93 were refused, 78
 *         allowed and 4 not taken by the service, and none differs from
 *         what the statements say. 203 of the 205 cases of the cases file
 *         were sent; the other two need a Runtime in another account and
 *         Region.
 *       - The refusal comes from the policy: each of the 93 refusals names
 *         the service control policy with its ARN, the one by AWS STS
 *         included.
 *       - All 255 other spellings of the key were refused. 767 untag
 *         requests by another tenant, after a create or an assignment, were
 *         refused, and the tag was never removed.
 *       - The tenant a resource was just assigned to sent 202 untag requests
 *         for its own tag, in two series: 83 were refused while IAM did not
 *         yet see the tag, and 119 passed once it did.
 *       - The stock path: under a CloudFormation execution role without a
 *         tenant tag, a create, an update of a stack tag, an update of a
 *         property and a delete passed. A twin stack whose tag spelled the
 *         key `Tenant-Id` was refused, and the refusal named the policy.
 *       - A caller from an account the policy does not bind, with a session
 *         tag, acted as the tenant the tag names (see "What it does not
 *         close").
 *       - How long attaching and detaching take to bind: a session that was
 *         already in use kept its earlier answer from AgentCore for 300
 *         seconds from its first request, after the attachment and after
 *         the detachment alike. A new session, and IAM, had the new answer
 *         within seconds.
 *       - The late change: a tag request was decided on the earlier tags up
 *         to 292.6 seconds after a change of the tenant tag.
 *       - A tag request on an endpoint that exists is authorized on the
 *         endpoint's own ARN and also on its Runtime's ARN.
 *       - CloudTrail records a request to AgentCore that the policy refused
 *         as `AccessDenied` with no message: the policy's name is not in
 *         such an event.
 *       - The Agent Factory Portal of a build that holds these statements
 *         reported the account as verified at its read 14 minutes 14
 *         seconds after the attachment, and as not found at its read 30
 *         seconds after the detachment.
 *     The policy validator of IAM Access Analyzer has no finding on the
 *     document as a service control policy; that is its grammar, not its
 *     attachment.
 *   - Not measured with the guard attached: how soon a new session is bound
 *     after an attachment (none was made in the first 219 seconds); a
 *     Region other than `eu-west-1`; an attachment that stays, in an account
 *     with real tenant deployments; an attachment by `OrganizationConstruct`
 *     itself, as the `management` stage makes it, which attaches the same
 *     ten statements and also sets a description on the policy; and a
 *     harness and IAM users beyond the cases that were sent.
 *   - Not measured in any run: a tag key other than `tenant-id`, and with it
 *     the patterns for a key that has upper-case letters or none; a Runtime
 *     in another account or Region; a create with no tag at all; how long
 *     at most a change of the tag can go unseen, and what decides it; the
 *     create of an endpoint by another tenant while a tag that was just
 *     assigned to its Runtime is not yet seen; `CreateHarnessEndpoint`, and
 *     an update of a harness that changes something else than an
 *     environment variable; a resource that already carries the tag in two
 *     spellings; the request that sets a tenant tag with an empty value,
 *     sent by a principal the guard binds; CloudFormation under an
 *     execution role that carries a tenant tag, and CloudFormation creating
 *     a role with stack tags under the principal tag statements; an IAM
 *     user as the principal; and federation through an OIDC or SAML
 *     provider.
 *
 * What it does not close:
 *   - The tenant tag of a principal is assigned by the account's principals
 *     that carry none (administrators, bootstrap roles), and such a
 *     principal may also create a Runtime or Gateway for any tenant and give
 *     a tenant to one that names none. A role without the tag that a tenant
 *     can assume, re-trust or pass to a service is outside the guard. That
 *     includes a CloudFormation execution role without a tenant tag that
 *     tenants deploy through: it creates for whatever tenant a stack names,
 *     so only a deployment role of its own, tagged with its tenant, keeps a
 *     tenant from creating for another.
 *   - A session tag wins over a role's tag, and this policy binds only the
 *     account's own principals. A role that a tenant creates or re-trusts
 *     for a principal outside the account (another account, or an OIDC or
 *     SAML provider) can be assumed with `tenant-id` set to another tenant,
 *     and that session passes these statements as that tenant: it can
 *     remove that tenant's tag and create for it. It cannot take a resource
 *     over: a tenant principal gives no tenant to what names none. No
 *     service control policy can refuse the outside caller; a resource
 *     control policy on `sts:TagSession` could, and is not part of this
 *     guard.
 *   - The principal tag statements constrain the value a tenant principal
 *     writes, not which role it writes it to.
 *   - A Runtime or Gateway that already carries the tag in two spellings
 *     with two values when the guard is attached. IAM reads the resource's
 *     tag from the spelling that is not `tenant-id` (measured in the second
 *     run). So the tenant that the other spelling names passes the first
 *     statement there, and a principal without a tenant tag can set
 *     `tenant-id` to the value the other spelling holds, because for IAM
 *     that is the value that is there. Read from the statements, not sent.
 *     No request the guard binds can make that state: it has to be there
 *     before the guard is attached, so remove a second spelling first.
 *   - A key that only looks like another spelling. The fifth statement
 *     refuses a request that names the tag when another of its keys matches
 *     one of the patterns without being the tag: nine characters, the
 *     hyphen in the seventh place, like `tenant-id` up to a letter in the
 *     other case, such as `Target-Id` (`T?????-??`). Measured: beside
 *     `tenant-id` it is refused; the same key in lower case passes, and so
 *     does `Target-Id` without the tag beside it. Whoever needs such a key
 *     on a resource sends it in a request of its own.
 *   - A principal without a tenant tag may send again the value a Runtime
 *     or Gateway already has, alone or among other tags. Nothing changes on
 *     the resource. Right after a tenant removed its tag, such a principal
 *     can therefore put the same value back at once.
 *   - A change of the tag is seen late, and for longer than two minutes.
 *     After a tenant tag is set or removed, the authorization of a tag
 *     request can still answer for the tag as it was. The last such answer
 *     came 119 seconds after a change in the first run and 244.5 seconds
 *     after an assignment in the fourth, and neither is a bound. It
 *     happened where the resource had been asked about shortly before the
 *     change; right after a create that carried the tag it did not. In the
 *     second and the third run the first answer after each wait of 120
 *     seconds showed the new tag. In the attachment run a tag request was
 *     decided on the earlier tags up to 292.6 seconds after a change of the
 *     tag, which is no bound either. What follows from it:
 *       - After a tenant is assigned to a Runtime or Gateway that named
 *         none, a principal of another tenant that sends an untag request
 *         is refused by the first statement where the tag is seen, and by
 *         the claim statement where it is not. That is why the claim
 *         statement names the removal: without it the request met no
 *         statement there, and the tag was gone (see "the late change"
 *         above). A principal without a tenant tag is not bound by the
 *         claim statement: where no tag is seen it can remove one.
 *       - What that costs. A tenant principal no longer removes a tenant
 *         tag where IAM sees none. Where the resource carries none, a
 *         request that did nothing is now refused, and a removal of several
 *         keys of which `tenant-id` is one is refused as a whole (read from
 *         the statements, not sent). While a tag that was just assigned is
 *         not yet seen, the resource's own tenant is refused as well: its
 *         own value sent again was refused at those moments (measured in
 *         the fourth run), and the same statement refuses its removal there
 *         (measured in the attachment run: of 202 untag requests by that
 *         tenant, 83 were refused while no tag was seen, and 119 passed
 *         once it was).
 *       - After a removal the earlier tag can still be seen (first run).
 *         For that long the tenant that removed its tag can put it back,
 *         and a principal without a tenant tag is refused on that resource
 *         when it sets another value than the one that was removed. Read
 *         from the statements, not sent.
 *     No way to take a resource over through it was found: while the
 *     earlier tag is seen, only that tenant writes, and only its own value;
 *     while none is seen, no tenant principal sets or removes the tag.
 *     After a change of the tag, leave five minutes and then ask until the
 *     answers agree.
 *   - A change of the policy is seen late as well (see "a policy change"
 *     and "the attachment run" above). When the guard is attached, detached
 *     or changed, a check that passes for one session does not show that
 *     the policy binds another: in the attachment run a session that was
 *     already in use kept its earlier answer from AgentCore for 300 seconds
 *     from its first request. Check with the sessions that matter, or make
 *     them five minutes later.
 *   - A resource's own tenant can remove the tag from it. It then names no
 *     tenant, and once the change is seen that tenant cannot put the tag
 *     back.
 *   - The statements name `arn:aws:` resources: an organization in another
 *     partition needs them rendered for it.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import {
  SCP_BODY_HARD_LIMIT,
  toScpDefinition,
  type ScpDefinition,
} from "./index";

/** Name of the SCP, as the portal reports it when it finds the guard. */
export const TENANT_TAG_GUARD_POLICY_NAME = "AgenticAI-SCP-14-TenantTagGuard";

/** The tag that names the tenant, on a Runtime, a Gateway and a principal. */
export const TENANT_TAG_GUARD_DEFAULT_TAG_KEY = "tenant-id";

/**
 * Every AgentCore Runtime and Tool Gateway, in any account and Region the
 * SCP reaches, and the family taken literally (`runtime/*`, `gateway/*`),
 * which is the resource a create and its tags are authorized against. A
 * Runtime's endpoints match the first pattern too, and so does the string
 * `runtime/<id>/runtime-endpoint/*`, which one of the two tag requests of an
 * endpoint's create names; the portal reads no tag of an endpoint. The first
 * four statements use these: they hold the tags of a create as they hold a
 * tag request. The first and the third leave out a tag request whose tenant
 * is the one the resource carries, which is what the tag request of a create
 * is.
 */
export const TENANT_TAG_GUARD_RESOURCES: readonly string[] = [
  "arn:aws:bedrock-agentcore:*:*:runtime/*",
  "arn:aws:bedrock-agentcore:*:*:gateway/*",
];

/**
 * Every Runtime and Gateway that exists: an id of two characters or more,
 * which every id is (a name, a hyphen and ten characters; by the patterns of
 * the API reference the shortest id has twelve). What the patterns leave out
 * is an id of fewer than two characters, and with it the string `runtime/*`
 * or `gateway/*` taken literally. A tag request on that string is not about
 * a resource that exists: it is how AgentCore authorizes the tags of a
 * create, and it carries the tag the create asks for as the resource's own
 * (measured, see the header). The claim statement alone uses these, as it
 * did when it was measured. From commit `1781bd7` to `dc8da49` the first and
 * the third statement used them as well. The patterns also cover a Runtime's
 * endpoints: one that exists without the tenant tag is held like a Runtime
 * that names none (measured: IAM reads the endpoint's own tags there).
 */
export const TENANT_TAG_GUARD_CLAIMABLE_RESOURCES: readonly string[] = [
  "arn:aws:bedrock-agentcore:*:*:runtime/??*",
  "arn:aws:bedrock-agentcore:*:*:gateway/??*",
];

/**
 * The actions that create a Runtime or a Gateway with tags. A harness is
 * among them because the Runtime it manages gets the tags of the request.
 */
export const TENANT_TAG_GUARD_CREATE_ACTIONS: readonly string[] = [
  "bedrock-agentcore:CreateAgentRuntime",
  "bedrock-agentcore:CreateHarness",
  "bedrock-agentcore:CreateGateway",
];

/**
 * Sids of the seven resource tag statements, in the order they are emitted.
 * For a tag key without a letter the fifth is left out: such a key has no
 * other spelling.
 */
export const TENANT_TAG_GUARD_RESOURCE_SIDS: readonly string[] = [
  "TheTenantTagStaysWithItsTenant",
  "TheTenantTagIsSetToItsOwnTenant",
  "OnlyATenantPrincipalChangesTheTenantTag",
  "TheTenantTagHasOneSpelling",
  "TheTenantTagIsSetInOneSpellingOnly",
  "NoTenantPrincipalClaimsWhatNamesNoTenant",
  "ATenantPrincipalCreatesOnlyForItsOwnTenant",
];

/** Sids of the three principal tag statements, in the order they are emitted. */
export const TENANT_TAG_GUARD_PRINCIPAL_SIDS: readonly string[] = [
  "ATenantPrincipalNamesOnlyItsOwnTenant",
  "ATenantPrincipalDoesNotRemoveATenant",
  "WhatATenantPrincipalCreatesIsItsTenants",
];

/**
 * A tag key this module writes into condition keys and a policy variable:
 * letters, digits and `_ . : -`, starting with a letter or digit, at most 128
 * characters. Narrower than what IAM accepts as a tag key, on purpose. None
 * of these characters is a wildcard of `StringLike`.
 */
const TAG_KEY = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/;

export interface Scp14Options {
  /** The tag that names the tenant. Default `tenant-id`, the key the portal reads. */
  readonly tagKey?: string;
  /**
   * Emit the three principal tag statements. Default true. Without them the
   * guard holds only while no tenant principal can tag or create a role, a
   * user or a session. The portal reports the guard as found only when every
   * statement is attached.
   */
  readonly protectPrincipalTenantTag?: boolean;
}

/** One statement of the guard, as it stands in the SCP body. */
export type TenantTagGuardStatement = Readonly<Record<string, unknown>>;

function resolveTagKey(tagKey: string | undefined): string {
  // Only an absent key means the default; anything else must be a key.
  const key = tagKey === undefined ? TENANT_TAG_GUARD_DEFAULT_TAG_KEY : tagKey;
  if (
    typeof key !== "string" ||
    !TAG_KEY.test(key) ||
    key.toLowerCase().startsWith("aws:")
  ) {
    throw new Error(
      "SCP-14: tagKey must be letters, digits and _ . : - (starting with a letter or digit, at most 128 characters) and must not start with 'aws:'.",
    );
  }
  return key;
}

/**
 * The `StringLike` patterns that every other spelling of a tag key matches
 * and the key itself does not: for each letter of the key, in order, the key
 * up to that letter, the letter in the other case, then `?` for every later
 * letter and every other character as it is. A spelling that differs from
 * the key matches the pattern of its first letter that differs, and no
 * other. For `tenant-id`: `T?????-??`, `tE????-??` and so on to
 * `tenant-iD`. Empty for a key without a letter, which has one spelling.
 *
 * A pattern also matches a key that is no spelling of the tag: one of the
 * same length that holds the same characters up to a letter in the other
 * case, and afterwards any character where the key holds a letter
 * (`Target-Id` matches `T?????-??`).
 */
export function tenantTagOtherSpellingPatterns(
  tagKey: string = TENANT_TAG_GUARD_DEFAULT_TAG_KEY,
): string[] {
  const key = resolveTagKey(tagKey);
  const isLetter = (character: string): boolean => /^[A-Za-z]$/.test(character);
  const inTheOtherCase = (letter: string): string =>
    letter === letter.toLowerCase() ? letter.toUpperCase() : letter.toLowerCase();
  const characters = [...key];
  return characters.flatMap((character, index) =>
    isLetter(character)
      ? [
          key.slice(0, index) +
            inTheOtherCase(character) +
            characters
              .slice(index + 1)
              .map((later) => (isLetter(later) ? "?" : later))
              .join(""),
        ]
      : [],
  );
}

/**
 * The guard's statements, in order. Also what the portal looks for when it
 * reports whether a shared account is guarded: the conformance suite writes
 * this list to `scp-14-tenant-tag-guard.statements.json` beside this module
 * (and to tests/conformance/fixtures/tenant-tag-guard.json), holds both equal
 * to it, and the portal's build takes the file from there.
 *
 * With the default key these are the ten statements that were measured on
 * 2026-11-30 as the identity policy of probe roles (the second half of the
 * fourth measurement of the header), byte for byte: the unit tests of this
 * package pin the policy's length and its SHA-256, and the phase 30
 * conformance suite the file's. A change of one character makes that
 * measurement not apply.
 */
export function tenantTagGuardStatements(
  opts: Scp14Options = {},
): readonly TenantTagGuardStatement[] {
  const key = resolveTagKey(opts.tagKey);
  if (
    opts.protectPrincipalTenantTag !== undefined &&
    typeof opts.protectPrincipalTenantTag !== "boolean"
  ) {
    throw new Error("SCP-14: protectPrincipalTenantTag must be a boolean.");
  }
  const principalTag = `aws:PrincipalTag/${key}`;
  const requestTag = `aws:RequestTag/${key}`;
  const resourceTag = `aws:ResourceTag/${key}`;
  const ownTenant = `\${${principalTag}}`;
  // The tenant the resource carries, as a policy variable. It stands only in
  // statements that also say the resource carries the tag, so it always has
  // a value where it is read.
  const theTenantThatIsThere = `\${${resourceTag}}`;
  // The request names the tenant tag, whatever else it names.
  const namesTheTag = { "aws:TagKeys": [key] };
  const tagActions = [
    "bedrock-agentcore:TagResource",
    "bedrock-agentcore:UntagResource",
  ];
  const otherSpellings = tenantTagOtherSpellingPatterns(key);

  const statements: TenantTagGuardStatement[] = [
    // Only for a tag that is there. A resource that carries no tag is the
    // business of the claim statement. On the whole family, the string taken
    // literally included, which is what the tag request of a create names;
    // that request carries the tag it asks for as the resource's own
    // (measured, see the header). The second key under StringNotEquals is
    // what keeps this statement from a create: a tag request whose tenant
    // is the one the resource carries is not its business, and neither is a
    // request that sends again the value a resource already has. Without it
    // the statement refused every tagged create whose tenant was not the
    // principal's own, and so every tagged create by a principal without a
    // tenant tag. An untag request has no request tag, so the key holds and
    // removing is refused as before. The value statement holds the value of
    // a create.
    {
      Sid: "TheTenantTagStaysWithItsTenant",
      Effect: "Deny",
      Action: [...tagActions],
      Resource: [...TENANT_TAG_GUARD_RESOURCES],
      Condition: {
        "ForAnyValue:StringEquals": namesTheTag,
        Null: { [resourceTag]: "false" },
        StringNotEquals: {
          [resourceTag]: ownTenant,
          [requestTag]: theTenantThatIsThere,
        },
      },
    },
    // Binds a tenant principal only. A principal without a tenant tag names
    // no tenant of its own to compare with: it is refused on a tag that is
    // there by the statements around this one, and assigns a tenant to what
    // names none. On the whole family, the string taken literally included:
    // this is the statement that holds the value of the tags of a create.
    {
      Sid: "TheTenantTagIsSetToItsOwnTenant",
      Effect: "Deny",
      Action: "bedrock-agentcore:TagResource",
      Resource: [...TENANT_TAG_GUARD_RESOURCES],
      Condition: {
        Null: { [principalTag]: "false", [requestTag]: "false" },
        StringNotEquals: { [requestTag]: ownTenant },
      },
    },
    // A principal without the tag is named with `Null`, so the refusal does
    // not rest on what IAM makes of a principal tag variable that has no
    // value. The one variable here is the resource's tag, and the statement
    // applies only where that tag is there. It leaves out what the first
    // statement leaves out, for the same reason: on the whole family
    // without it, this statement refused the tagged create of every
    // principal without a tenant tag.
    {
      Sid: "OnlyATenantPrincipalChangesTheTenantTag",
      Effect: "Deny",
      Action: [...tagActions],
      Resource: [...TENANT_TAG_GUARD_RESOURCES],
      Condition: {
        "ForAnyValue:StringEquals": namesTheTag,
        Null: { [principalTag]: "true", [resourceTag]: "false" },
        StringNotEquals: { [requestTag]: theTenantThatIsThere },
      },
    },
    // A request that names the tag in some spelling and not in this one. The
    // two conditions are on the same key, so a request that names no tag at
    // all (for which the second alone would hold) is not refused. On the
    // whole family: a create that names the tag only under another spelling
    // is refused through its tag request, whoever sends it. This is the
    // statement that refuses removing under another spelling alone.
    {
      Sid: "TheTenantTagHasOneSpelling",
      Effect: "Deny",
      Action: [...tagActions],
      Resource: [...TENANT_TAG_GUARD_RESOURCES],
      Condition: {
        "ForAnyValue:StringEqualsIgnoreCase": namesTheTag,
        "ForAllValues:StringNotEquals": namesTheTag,
      },
    },
  ];
  if (otherSpellings.length > 0) {
    // A request that sets the tag under another spelling at all, alone or
    // beside the tag as spelled. With both in one request IAM reads the
    // request's tenant from the other spelling (measured), so the value
    // statement and the create statement compared the wrong value and a
    // tenant principal could name another tenant under the key the portal
    // reads. Some key of the request is the tag in any spelling, and some
    // key matches a pattern that only another spelling matches (see
    // tenantTagOtherSpellingPatterns). On every resource: it holds the two
    // tag requests an endpoint's create is authorized as, the create
    // actions themselves, and a Memory or a harness. Removing is not named:
    // the own tenant removes a second spelling together with the tag.
    statements.push({
      Sid: "TheTenantTagIsSetInOneSpellingOnly",
      Effect: "Deny",
      Action: ["bedrock-agentcore:TagResource", ...TENANT_TAG_GUARD_CREATE_ACTIONS],
      Resource: "*",
      Condition: {
        "ForAnyValue:StringEqualsIgnoreCase": namesTheTag,
        "ForAnyValue:StringLike": { "aws:TagKeys": otherSpellings },
      },
    });
  }
  statements.push(
    // A resource that names no tenant is not claimed, and after its tag was
    // removed it is not taken over. Removing is named as well, since the
    // fourth measurement: for some minutes after a tenant was assigned to a
    // resource that named none, IAM can still see no tag on it, and an untag
    // request by a principal of another tenant then met no statement and
    // removed the tag. Where the resource really carries none, this refuses
    // a request that did nothing. On ids of two characters or more, as it
    // was measured: the tag request of a create carries the tag it asks for
    // as the resource's own, so it is never a request on a resource that
    // names none.
    {
      Sid: "NoTenantPrincipalClaimsWhatNamesNoTenant",
      Effect: "Deny",
      Action: [...tagActions],
      Resource: [...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES],
      Condition: {
        "ForAnyValue:StringEquals": namesTheTag,
        Null: { [principalTag]: "false", [resourceTag]: "true" },
      },
    },
    // The create action itself. The statements above this one name tag
    // actions, the fifth excepted, so they see the tag request that comes
    // with a create and not the create. A Runtime's and a Gateway's create
    // were measured to be authorized against the family taken literally, and
    // a harness's against `harness/*`; `*` covers them. A request without
    // the tag is let through: the checks that an update of a harness or a
    // Gateway makes under these action names carry none.
    {
      Sid: "ATenantPrincipalCreatesOnlyForItsOwnTenant",
      Effect: "Deny",
      Action: [...TENANT_TAG_GUARD_CREATE_ACTIONS],
      Resource: "*",
      Condition: {
        Null: { [principalTag]: "false", [requestTag]: "false" },
        StringNotEquals: { [requestTag]: ownTenant },
      },
    },
  );
  if (opts.protectPrincipalTenantTag ?? true) {
    // Each binds only a principal that carries the tag, so the variable
    // always has a value and the account's own administrators stay free to
    // assign tenants.
    statements.push(
      {
        Sid: "ATenantPrincipalNamesOnlyItsOwnTenant",
        Effect: "Deny",
        Action: ["iam:TagRole", "iam:TagUser", "sts:TagSession"],
        Resource: "*",
        Condition: {
          Null: { [principalTag]: "false", [requestTag]: "false" },
          StringNotEquals: { [requestTag]: ownTenant },
        },
      },
      // The tag keys of a role or user are not case sensitive: removing
      // `TENANT-ID` removes the tag, so the request is read in any spelling.
      {
        Sid: "ATenantPrincipalDoesNotRemoveATenant",
        Effect: "Deny",
        Action: ["iam:UntagRole", "iam:UntagUser"],
        Resource: "*",
        Condition: {
          "ForAnyValue:StringEqualsIgnoreCase": namesTheTag,
          Null: { [principalTag]: "false" },
        },
      },
      // A request without the tag also differs from the principal's tenant,
      // so a role or user created without it is refused.
      {
        Sid: "WhatATenantPrincipalCreatesIsItsTenants",
        Effect: "Deny",
        Action: ["iam:CreateRole", "iam:CreateUser"],
        Resource: "*",
        Condition: {
          Null: { [principalTag]: "false" },
          StringNotEquals: { [requestTag]: ownTenant },
        },
      },
    );
  }
  return statements;
}

export function scp14TenantTagGuard(opts: Scp14Options = {}): ScpDefinition {
  const guard = renderTenantTagGuard(opts);
  // The tag key stands in every condition key and in the variables, and the
  // fifth statement holds one pattern of the key's length for each of its
  // letters, so a long key makes a long policy. With the default key it is
  // 3,773 characters; a key of letters fits up to 27 characters.
  if (guard.bodyJson.length > SCP_BODY_HARD_LIMIT) {
    throw new Error(
      `SCP-14: with this tag key the policy is ${guard.bodyJson.length} characters, and AWS Organizations allows ${SCP_BODY_HARD_LIMIT}. Use a shorter tag key.`,
    );
  }
  return guard;
}

function renderTenantTagGuard(opts: Scp14Options): ScpDefinition {
  return toScpDefinition(
    "scp-14",
    TENANT_TAG_GUARD_POLICY_NAME,
    "In an account several tenants share: the tenant tag of an AgentCore Runtime or Tool Gateway is changed or removed only by a principal of the same tenant, and a tenant principal creates and tags only for its own tenant and cannot name itself, or what it creates, as another tenant. It binds requests of the account's own principals; it cannot refuse a session that was tagged from outside the account (Agent Factory Portal).",
    {
      Version: "2012-10-17",
      // A copy of its own, so that nothing a caller does to one body reaches
      // another statement or the next body.
      Statement: JSON.parse(
        JSON.stringify(tenantTagGuardStatements(opts)),
      ) as Record<string, unknown>[],
    },
  );
}
