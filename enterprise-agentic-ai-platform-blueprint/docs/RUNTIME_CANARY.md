# Runtime canary routing

Generated workload promotion can use `agenticai/runtimeCanary`, an exact JSON
object with `aliasArn`, `baselineVersion`, `baselineRuntimeVersion`,
`routingRoleArn`, `sourceRevision`, `sourceVersionId`, `routerStackArn`,
`runtimeStackArn`, `minimumRuntimeExclusive`, `receiptBucketName`,
`receiptKeyPrefix`, `receiptKmsKeyArn` and `approverArn`.
The alias must be in the nonproduction workload account and Region. Both Router
versions must be published versions that pin distinct versions of the same
AgentCore Runtime. The old `candidateVersion` context and CLI argument are
rejected. The actual candidate is resolved from a reviewed immutable publication
receipt for this exact execution, after the Runtime and Router have deployed.
Supply optional `alarmName` to select the exact deployed composite health alarm;
omitting it retains the established online-evaluation alarm name.
Custom canary commands remain an alternative; they cannot be combined with this
managed controller. Missing routing configuration retains the fail-closed gate.

The `runtime-router` stage creates a service-only, IAM-invoked Lambda router with
a named AgentCore endpoint pinned to an exact runtime version. Configure
`routerRuntimeId`, `routerRuntimeVersion`, `routerSourceRevision`, `routerRuntimeContainerDigestUri`,
`routerFunctionName`, `routerRoutingRoleName` and `routerPipelineCanaryRoleArn`.
Also supply `routerHealthAlarmName` beginning with `agenticai-runtime-canary-`.
Bootstrap one router version. For a candidate deployment also supply the prior
`routerBaselineLambdaVersion` and `routerBaselineRuntimeVersion`, and preserve
the baseline's endpoint and published Lambda version. Retain the exact managed
endpoints with `routerRetainedManagedEndpointVersions` and existing invoke grants
with `routerRetainedInvokeRuntimeVersions`, both JSON arrays. For an existing
stack, preserve its whole CloudFormation Alias resource as recorded in its
actual template; its baseline declaration can differ from the live alias after
a previous canary. The publication plan must not modify that Alias resource.
The candidate must target a different published version of that same Runtime.

The native pipeline action names remain EvaluationGate → ProdGatewayApproval →
CanaryDeploy → CanarySoak. After the new Runtime deploys, keep the existing
production approval pending while the standalone Router stack's complete plan
and actual publication are separately reviewed. Use the actual RuntimeVersion
output and native digest; never predict Runtime or Lambda version numbers.
The receipt carries full actual Router/Runtime templates and outputs, separate
Root and peer publication reviews, the whole reviewed live baseline alias, and
separate complete native asset/scan reviews. Its source provenance must join
the actual published ZIP SHA, immutable S3 VersionId, normal assembly and the
current native execution's complete source artifact revision.

The successful ProdGatewayApproval summary must be JSON data with exactly
`{"v":1,"b":"bucket","k":"prefix/execution-id.json","i":"immutable-version","h":"64-hex-body-sha"}`.
It must fit the native 512-character limit. The key is this configuration's
prefix followed by the exact execution ID and `.json`. Upload and approval need
their own explicit authorization. The controller reads only that SSE-KMS object
version, and requires the configured approver ARN and exactly one successful
approval attempt in the complete current execution history. Receipt JSON rejects
duplicate keys. Optional native source revision `created` values are compared
as aware UTC instants; every other source revision field is preserved exactly.
The canonical publication digest uses sorted compact UTF-8 JSON.

The Workload pipeline's artifact bucket keeps object versions, so a receipt
uploaded there under `receiptKeyPrefix` has the immutable VersionId the summary
must name. A bucket without versioning gives every object the id `null`, which
the controller refuses. The pipeline stack lets the canary role read that
bucket under the bucket's own KMS key and grants it no other bucket; a receipt
bucket of your own needs versioning, the configured key and its own read grant
for that role. In the artifact bucket a current object expires after 30 days,
and a version is removed for good 30 days after it stopped being current, as is
a delete marker with no version left behind it. A receipt is read only by the
execution its key names, in CanaryDeploy and CanarySoak, and a pending manual
approval times out after seven days by default, so that period does not cut a
running promotion short. Copy a receipt you must keep as evidence to your own
store before it expires.

The router does not accept runtime targets or credentials from invocation
payloads. Only trusted service invokers should receive `lambda:InvokeFunction`;
the calling application must bind actor/session identity before invoking it.
This stage creates no public URL and is not an end-user authentication layer.
Track retained owned endpoints and versions in the deployment inventory.

The router's health alarm combines actual Lambda invocation failures, incomplete
agent responses, and inference first-token p99 above the existing 1500ms SLO.
It emits numeric CloudWatch metrics without prompts, actor IDs, sessions or
replies. Missing sampled completion or latency data blocks promotion. Keep real
traffic flowing during the soak; do not force alarm states to pass this gate.
These availability and latency checks complement the mandatory offline quality
evaluation; they do not replace correctness, refusal or tool-success scoring.

`runtime_canary.py` first verifies the baseline alias, both immutable Lambda
versions and their actual READY AgentCore endpoints. It applies a real weighted
alias using AWS revision preconditions. During the soak, the alias must remain
unchanged and the exact composite evaluation alarm must stay OK. Missing alarms,
INSUFFICIENT_DATA, ALARM and failures block promotion. A failed soak restores the
baseline only if the alias still matches this rollout; it never overwrites
another deployment. After a healthy soak it promotes the exact candidate
version. Start exports its exact receipt pointer, publication binding, actual
numeric candidate and owned alias revision through native action variables.
Soak uses the numeric candidate only to recognize and recover Start's exact
owned weights. Receipt/approval/S3/Runtime verification runs inside Soak's owned
rollback scope and must resolve that same candidate before promotion. An
ambiguous alias update is never replayed or followed by a blind rollback.
Failure before routing clients exist needs read-only reconciliation.
The default is 5 percent for 30 minutes. Supply `canaryPercent` and
`canarySoakMinutes` only for an explicitly bounded validation environment.

An alias readback alone is not full acceptance: invoke the routed service and
observe both actual runtime versions, prove guardrail/tool/memory behavior, run
the evaluation gate, and exercise an alarm-triggered rollback. Keep the
production manual approval and evaluation gates intact.
# Generated-agent deployments

Registry mode uses the same evaluation → approval → canary start → canary soak
sequence when `agenticai/runtimeCanary` is supplied. All evaluation and routing
steps consume the execution's source artifact, so their checked-in scripts are
available. A routing configuration requires the generated-agent evaluation
gate; a compatibility handshake cannot promote through this path.

`stage=workload-inference` creates a separately named JWT inference Gateway for
generated-agent M2M credentials. Supply `agenticai/envName`, `stackName`, `gatewayName`,
`applicationId`, `tenantId`, `agentId`, `costCentre`, `inferenceModelRateLimits`,
`guardrailIdentifier`, `guardrailVersion`, `guardrailArn`, and explicit
`m2mSecretReaderAccountIds`. It uses the mandatory server-side guardrail and
creates an encrypted M2M secret. Use distinct Gateway and stack names when a
protected IAM inference Gateway already serves existing clients. Any trusted
static system prompt requires a reviewed complete-prompt SHA-256 in
`trustedSystemPromptHashes`; untrusted prompts remain guarded.
The generated-agent service entrypoint requires a nonempty, bounded `prompt`
and an explicit opaque `actorId`. Trusted IAM callers must bind that value to
their authenticated application identity. Missing actors are refused before
token acquisition or Memory access. The router accepts its service envelope's
`actor_id` and forwards the agent's actual `actorId` field.

For a separate Workload deployment namespace, `agenticai/bootstrapQualifier`
selects an existing explicitly prepared CDK bootstrap and is carried into
pipeline synths. It does not rewrite another bootstrap. Deploy its service
roles, asset stores and execution policies independently, and review the
pipeline-account trust before allowing cross-account deployment.
