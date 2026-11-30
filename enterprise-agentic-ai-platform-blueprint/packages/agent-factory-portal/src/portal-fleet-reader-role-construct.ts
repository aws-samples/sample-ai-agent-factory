/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Aws, Stack } from "aws-cdk-lib";
import {
  AccountPrincipal,
  Effect,
  ManagedPolicy,
  PolicyStatement,
  Role,
} from "aws-cdk-lib/aws-iam";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import {
  PortalEnvironment,
  portalApiRoleArn,
  portalChangeApproverRoleName,
  portalFleetReaderRoleName,
  portalProposerRoleName,
} from "./naming";

/**
 * Read-only actions the portal may use inside a Workstream cell account.
 *
 * "Central visibility must not become central write access": every entry is a
 * Get, List, Describe or StartQuery operation, and matches
 * apps/agent-factory-portal/api/IAM_ACTIONS.md exactly. The
 * conformance suite asserts the rendered policy holds nothing else.
 */
export const PORTAL_FLEET_READER_AGENTCORE_ACTIONS: readonly string[] = [
  "bedrock-agentcore:ListAgentRuntimes",
  "bedrock-agentcore:GetAgentRuntime",
  "bedrock-agentcore:ListAgentRuntimeVersions",
  "bedrock-agentcore:ListGateways",
  "bedrock-agentcore:GetGateway",
  "bedrock-agentcore:ListGatewayTargets",
  "bedrock-agentcore:GetGatewayTarget",
  "bedrock-agentcore:ListTagsForResource",
  "bedrock-agentcore:ListPolicies",
  "bedrock-agentcore:GetPolicy",
  // Whether a Runtime is contained (the deny statement is in its policy).
  "bedrock-agentcore:GetResourcePolicy",
];

/** CloudWatch reads. Alarm reads take alarm ARNs; metric names and metric data have no resource type. */
export const PORTAL_FLEET_READER_ALARM_ACTIONS: readonly string[] = [
  "cloudwatch:DescribeAlarms",
  "cloudwatch:DescribeAlarmHistory",
];
export const PORTAL_FLEET_READER_CLOUDWATCH_ACTIONS: readonly string[] = [
  "cloudwatch:GetMetricData",
  // The pre-promotion check: which decision metrics the policy engine of a
  // Tool Gateway has published, and for which tools. It returns metric names
  // and dimension values, and no data point. A reader deployed before the
  // check existed lacks it, and the check then says "not readable".
  "cloudwatch:ListMetrics",
];

/** Logs Insights over the spans log group. */
export const PORTAL_FLEET_READER_LOGS_QUERY_ACTIONS: readonly string[] = [
  "logs:StartQuery",
];

/** Query-result reads, which IAM authorizes against `*` only. */
export const PORTAL_FLEET_READER_LOGS_RESULT_ACTIONS: readonly string[] = [
  "logs:GetQueryResults",
];

/**
 * Security posture (opt-in per cell): the reads of the security services the
 * cell account already has, by statement. The portal reads what is on. It
 * enables no service and archives, suppresses or changes no finding.
 *
 * The resource of each statement follows the Service Authorization Reference
 * (read on 2026-11-29): an action for which it lists a resource type names
 * that type in the cell's account and Region, and an action for which it
 * lists none takes `*`, held to the cell's Region by `aws:RequestedRegion`.
 * One action is the exception, and is explained below. IAM cannot hold any
 * of the five services to what it holds about one resource, so each entry
 * also says what the role can read beyond what the portal asks for: it is
 * what a cell owner grants with the opt-in.
 *
 *   PortalReadGuardDutyDetector  `detector` is required for GetDetector.
 *   PortalReadGuardDuty          no resource type for these four. IAM cannot
 *                                narrow them, so the role can read every
 *                                GuardDuty finding of the account (and of its
 *                                member accounts when the cell account is a
 *                                GuardDuty administrator). The portal asks
 *                                for the findings whose identity is the role
 *                                of a Runtime, and for the attack sequences of
 *                                the account, which name their identities
 *                                inside the finding and so can only be listed
 *                                by their type: one more list request, and no
 *                                action of its own. It names the cell account
 *                                in each request and keeps a finding only when
 *                                it is that account's.
 *   PortalReadSecurityHub        `hub`. The same action also authorizes the
 *                                newer GetFindingsV2 operation, on `hubv2`,
 *                                which is not granted. On the hub the role
 *                                can read every finding it holds, of every
 *                                integrated product (and of member accounts
 *                                when the cell account is the administrator,
 *                                and of linked Regions in the aggregation
 *                                Region). The portal asks for the findings
 *                                whose resource is a Runtime's ARN.
 *   PortalReadInspector          no resource type. The role can read every
 *                                Amazon Inspector finding of the account (and
 *                                of its member accounts when the cell account
 *                                is the delegated administrator). The portal
 *                                asks only for a Runtime's image, and names
 *                                the cell account in both requests, because
 *                                the statement cannot.
 *   PortalReadAccessAnalyzers    no resource type.
 *   PortalReadAccessAnalyzer     `Analyzer` is required. The action is
 *                                `ListFindings`: it is the IAM action of the
 *                                ListFindingsV2 operation the portal calls,
 *                                and IAM has no action named ListFindingsV2.
 *                                The role can read the findings of every
 *                                analyzer of the account in the Region, of
 *                                every type; an analyzer whose zone of trust
 *                                is the organization reports on every account
 *                                of it. The portal asks an external access
 *                                analyzer for its findings on IAM roles.
 *   PortalReadConfig             no resource type for the rule results: the
 *                                role can read the results of any resource
 *                                the account records, and the portal asks for
 *                                those of a Runtime. For
 *                                the recorder's status the reference names
 *                                `ConfigurationRecorder`, and the statement
 *                                still takes `*` in the Region: the portal
 *                                asks without naming a recorder, and what AWS
 *                                Config authorizes that request against in an
 *                                account that has no recorder is not
 *                                documented. That is the very state the
 *                                portal must report as "not enabled", so the
 *                                read must not be refused there. A pattern
 *                                for the recorders of this account and Region
 *                                would reach the same recorders as `*` held
 *                                to the Region does.
 */
export const PORTAL_FLEET_READER_POSTURE_GRANTS: Readonly<Record<string, readonly string[]>> = {
  PortalReadGuardDutyDetector: ["guardduty:GetDetector"],
  PortalReadGuardDuty: [
    "guardduty:ListDetectors",
    "guardduty:ListFindings",
    "guardduty:GetFindings",
    "guardduty:GetFindingsStatistics",
  ],
  PortalReadSecurityHub: ["securityhub:GetFindings"],
  PortalReadInspector: ["inspector2:ListCoverage", "inspector2:ListFindings"],
  PortalReadAccessAnalyzers: ["access-analyzer:ListAnalyzers"],
  PortalReadAccessAnalyzer: ["access-analyzer:ListFindings"],
  PortalReadConfig: ["config:DescribeConfigurationRecorderStatus", "config:GetComplianceDetailsByResource"],
};

/** Every action of the posture grant: twelve reads of five services. */
export const PORTAL_FLEET_READER_POSTURE_ACTIONS: readonly string[] = Object.values(
  PORTAL_FLEET_READER_POSTURE_GRANTS,
).flat();

/**
 * Data access (opt-in per cell): what the data-access view of an agent
 * reads, by statement. The identity policies of the role a Runtime runs as,
 * and the settings and tags of the stores those policies name. Nothing
 * inside a store is read: no object, document, memory event or secret.
 *
 * Every action here has a resource type (Service Authorization Reference,
 * read on 2026-11-29), so no statement takes `*`:
 *
 *   PortalReadRuntimeRolePolicies  `role`. IAM has no condition that limits a
 *                                  read to roles AgentCore may assume, so by
 *                                  default the role can read the policies of
 *                                  every role of the account. The portal
 *                                  reads only the role a Runtime names. A
 *                                  cell with a naming convention narrows the
 *                                  statement (`runtimeRoleNamePatterns`).
 *   PortalReadManagedPolicies      `policy`: the account's own and the AWS
 *                                  managed policies, which a role can attach.
 *   PortalReadMemory               `memory`: the settings and the tags of
 *                                  every Memory of the account and Region,
 *                                  whichever tenant's it is. IAM has no
 *                                  condition that holds the read to the
 *                                  Memory a Runtime's role is granted, so the
 *                                  portal decides which it reads: those the
 *                                  policies of that role name, by ARN or by a
 *                                  pattern that covers the one a registration
 *                                  names.
 *   PortalReadCellGuardrails       `guardrail`. No tag of a guardrail is read.
 *   PortalReadStoreTags            `bucket`, held to buckets the cell account
 *                                  owns by `s3:ResourceAccount`.
 *   PortalReadKnowledgeBaseTags    `knowledge-base`. The action authorizes the
 *                                  ListTagsForResource operation of five SDK
 *                                  clients. A knowledge base's tags are served
 *                                  by the one of Agents for Amazon Bedrock
 *                                  (`bedrock-agent`), which the portal calls;
 *                                  the operation of the control plane
 *                                  (`bedrock`) does not take a knowledge
 *                                  base's ARN, so a read through it would hold
 *                                  this action and still read nothing. The
 *                                  conformance suite pins the client.
 *
 * In an account that several tenants share the reader is one role for all of
 * them: neither grant can be held to one tenant's findings or stores. What a
 * tenant's reader is shown of them is decided in the read API.
 */
export const PORTAL_FLEET_READER_DATA_ACCESS_GRANTS: Readonly<Record<string, readonly string[]>> = {
  PortalReadRuntimeRolePolicies: ["iam:ListRolePolicies", "iam:GetRolePolicy", "iam:ListAttachedRolePolicies"],
  PortalReadManagedPolicies: ["iam:GetPolicy", "iam:GetPolicyVersion"],
  PortalReadMemory: ["bedrock-agentcore:GetMemory", "bedrock-agentcore:ListTagsForResource"],
  PortalReadCellGuardrails: ["bedrock:GetGuardrail"],
  PortalReadStoreTags: ["s3:GetBucketTagging"],
  PortalReadKnowledgeBaseTags: ["bedrock:ListTagsForResource"],
};

/** Every action of the data-access grant: ten reads of four services. */
export const PORTAL_FLEET_READER_DATA_ACCESS_ACTIONS: readonly string[] = Object.values(
  PORTAL_FLEET_READER_DATA_ACCESS_GRANTS,
).flat();

/** The role-name pattern of the data-access grant when the cell names none: every role of the account. */
export const PORTAL_RUNTIME_ROLE_NAME_PATTERN_DEFAULT = "*";

/**
 * A role-name pattern as it stands after `role/` in an IAM role ARN: the
 * characters of a role name and of a path, and the two IAM wildcards. A
 * pattern does not begin with a slash, and holds no policy variable.
 */
const ROLE_NAME_PATTERN = /^[\w+=,.@*?-][\w+=,.@*?/-]{0,127}$/;

/** Refuses, at synthesis, a role-name pattern that could not be the end of an IAM role ARN. */
export function assertPortalRuntimeRoleNamePattern(pattern: string): void {
  if (typeof pattern !== "string" || !ROLE_NAME_PATTERN.test(pattern) || pattern.includes("//")) {
    throw new Error(
      `Portal fleet reader: '${String(pattern)}' is not a role-name pattern. Use the characters of an IAM role name or path, with * or ? as wildcards, for example 'agenticai-*-runtime-*'.`,
    );
  }
}

const READ_ONLY_OPERATION = /^(Get|List|Describe|StartQuery)/;

export function assertPortalReadOnlyAction(action: string): void {
  const operation = action.slice(action.indexOf(":") + 1);
  if (!READ_ONLY_OPERATION.test(operation)) {
    throw new Error(
      `Portal fleet reader: '${action}' is not a read-only operation.`,
    );
  }
}

export interface PortalFleetReaderRoleProps {
  readonly environment: PortalEnvironment;
  /** Platform account that hosts the portal API. */
  readonly platformAccountId: string;
  /** Shared secret the portal API must present when assuming the role. */
  readonly externalId: string;
  /** Log groups the portal may query for agent spans. Defaults to `aws/spans`. */
  readonly spansLogGroupNames?: readonly string[];
  /**
   * Opt-in, per cell: also let the portal read the security services of this
   * account (see {@link PORTAL_FLEET_READER_POSTURE_GRANTS}). Adds one managed
   * policy, `PostureReadOnly`, to the role. Off by default: the portal then
   * asks this account for none of it and shows "not granted".
   */
  readonly postureReads?: boolean;
  /**
   * Opt-in, per cell: also let the portal read what the data-access view of
   * an agent needs (see {@link PORTAL_FLEET_READER_DATA_ACCESS_GRANTS}). Adds
   * one managed policy, `DataAccessReadOnly`, to the role. Off by default.
   */
  readonly dataAccessReads?: boolean;
  /**
   * Narrows the role-policy reads of the data-access grant to roles whose
   * name (with its path, when it has one) matches one of these patterns, for
   * example `agenticai-*-runtime-*`. Defaults to `*`: every role of the
   * account. Only with `dataAccessReads`.
   */
  readonly runtimeRoleNamePatterns?: readonly string[];
  /**
   * Opt-in, per cell: also trust the two proposal functions of the portal
   * (the proposer and the change approver, by exact role ARN and with the
   * same external id), so that a proposed change is checked against what
   * this cell runs: the tools on its Tool Gateway, the mode of its policy
   * engine and the policy decision metrics. Off by default: the portal API
   * role is then the only principal that can assume the role.
   *
   * It adds principals, and no read. IAM cannot hold a trusted principal to
   * a part of a role's policies, so the two functions can use every read of
   * this role, the posture and data-access reads included where the cell
   * granted them. They are read-only roles of the Platform account, like the
   * portal API role, and they hold no write in this account.
   */
  readonly proposalChecks?: boolean;
}

/**
 * The principals of the Platform account that may assume a cell's fleet
 * reader: the portal API role and, where the cell opted in, the two proposal
 * functions. Exact role ARNs, the portal API role first.
 */
export function portalFleetReaderCallerArns(
  partition: string,
  platformAccountId: string,
  environment: PortalEnvironment,
  proposalChecks: boolean,
): string[] {
  const role = (name: string): string => `arn:${partition}:iam::${platformAccountId}:role/${name}`;
  return [
    portalApiRoleArn(partition, platformAccountId, environment),
    ...(proposalChecks ? [role(portalProposerRoleName(environment)), role(portalChangeApproverRoleName(environment))] : []),
  ];
}

/**
 * The single role the portal API assumes in a Workstream cell account. It can
 * be assumed only by the exact portal API execution role of the Platform
 * account, and only with the external id.
 *
 * A cell can grant two more sets of reads on the same role, each as a managed
 * policy of its own: the security services of the account, and the data
 * access of its agents. Neither adds a role, a principal or a trust.
 *
 * A cell can also let the portal's two proposal functions assume the role
 * (`proposalChecks`). That adds two principals to the trust and no read.
 */
export class PortalFleetReaderRole extends Construct {
  readonly role: Role;
  /** The managed policy of the posture grant, when the cell granted it. */
  readonly posturePolicy?: ManagedPolicy;
  /** The managed policy of the data-access grant, when the cell granted it. */
  readonly dataAccessPolicy?: ManagedPolicy;

  constructor(scope: Construct, id: string, props: PortalFleetReaderRoleProps) {
    super(scope, id);
    if (!/^\d{12}$/.test(props.platformAccountId)) {
      throw new Error("Portal fleet reader: platformAccountId must be 12 digits.");
    }
    if (!/^[\w+=,.@:/-]{16,128}$/.test(props.externalId)) {
      throw new Error(
        "Portal fleet reader: externalId must be 16 to 128 characters of [A-Za-z0-9_+=,.@:/-].",
      );
    }
    if (props.runtimeRoleNamePatterns !== undefined && !props.dataAccessReads) {
      throw new Error(
        "Portal fleet reader: runtimeRoleNamePatterns narrows the data-access reads and needs dataAccessReads.",
      );
    }
    if (props.runtimeRoleNamePatterns !== undefined && props.runtimeRoleNamePatterns.length === 0) {
      throw new Error(
        "Portal fleet reader: runtimeRoleNamePatterns holds no pattern. Leave it out to read the policies of any role, or name one pattern or more.",
      );
    }
    const roleNamePatterns = [
      ...new Set(props.runtimeRoleNamePatterns ?? [PORTAL_RUNTIME_ROLE_NAME_PATTERN_DEFAULT]),
    ];
    roleNamePatterns.forEach(assertPortalRuntimeRoleNamePattern);
    const all = [
      ...PORTAL_FLEET_READER_AGENTCORE_ACTIONS,
      ...PORTAL_FLEET_READER_ALARM_ACTIONS,
      ...PORTAL_FLEET_READER_CLOUDWATCH_ACTIONS,
      ...PORTAL_FLEET_READER_LOGS_QUERY_ACTIONS,
      ...PORTAL_FLEET_READER_LOGS_RESULT_ACTIONS,
      // Checked whether or not the cell grants them, and read from the two
      // tables the statements are built from: a mutating action in either
      // stops every synthesis, not only an opted-in one.
      ...Object.values(PORTAL_FLEET_READER_POSTURE_GRANTS).flat(),
      ...Object.values(PORTAL_FLEET_READER_DATA_ACCESS_GRANTS).flat(),
    ];
    all.forEach(assertPortalReadOnlyAction);

    const stack = Stack.of(this);
    const callerArns = portalFleetReaderCallerArns(
      Aws.PARTITION,
      props.platformAccountId,
      props.environment,
      props.proposalChecks === true,
    );
    // The account principal plus an exact aws:PrincipalArn condition keeps the
    // trust policy valid whether or not the portal role exists yet, so the
    // cell and the Platform account can be deployed in either order. Without
    // the proposal checks the condition holds the one ARN it always held.
    this.role = new Role(this, "Role", {
      roleName: portalFleetReaderRoleName(props.environment),
      description: props.proposalChecks
        ? "Agent Factory Portal fleet reader. Read-only; assumed only by the portal API role and the two proposal functions of the Platform account."
        : "Agent Factory Portal fleet reader. Read-only; assumed only by the portal API role of the Platform account.",
      assumedBy: new AccountPrincipal(props.platformAccountId).withConditions({
        ArnEquals: { "aws:PrincipalArn": callerArns.length === 1 ? callerArns[0] : callerArns },
        StringEquals: { "sts:ExternalId": props.externalId },
      }),
    });

    const policy = new ManagedPolicy(this, "ReadOnly", {
      description: "Agent Factory Portal fleet reader: read-only AgentCore, CloudWatch and spans access.",
      roles: [this.role],
    });
    const agentcoreArn = (resource: string) =>
      `arn:${Aws.PARTITION}:bedrock-agentcore:${stack.region}:${stack.account}:${resource}`;
    policy.addStatements(
      new PolicyStatement({
        sid: "PortalReadAgentCore",
        effect: Effect.ALLOW,
        actions: [...PORTAL_FLEET_READER_AGENTCORE_ACTIONS],
        resources: [
          agentcoreArn("runtime/*"),
          agentcoreArn("gateway/*"),
          agentcoreArn("policy-engine/*"),
        ],
      }),
    );
    policy.addStatements(
      new PolicyStatement({
        sid: "PortalReadAlarms",
        effect: Effect.ALLOW,
        actions: [...PORTAL_FLEET_READER_ALARM_ACTIONS],
        resources: [`arn:${Aws.PARTITION}:cloudwatch:${stack.region}:${stack.account}:alarm:*`],
      }),
    );
    policy.addStatements(
      new PolicyStatement({
        sid: "PortalReadCloudWatch",
        effect: Effect.ALLOW,
        actions: [...PORTAL_FLEET_READER_CLOUDWATCH_ACTIONS],
        resources: ["*"],
        conditions: { StringEquals: { "aws:RequestedRegion": stack.region } },
      }),
    );
    const logGroups = props.spansLogGroupNames ?? ["aws/spans"];
    policy.addStatements(
      new PolicyStatement({
        sid: "PortalQuerySpans",
        effect: Effect.ALLOW,
        actions: [...PORTAL_FLEET_READER_LOGS_QUERY_ACTIONS],
        resources: logGroups.map(
          (name) =>
            `arn:${Aws.PARTITION}:logs:${stack.region}:${stack.account}:log-group:${name}:*`,
        ),
      }),
    );
    policy.addStatements(
      new PolicyStatement({
        sid: "PortalReadQueryResults",
        effect: Effect.ALLOW,
        actions: [...PORTAL_FLEET_READER_LOGS_RESULT_ACTIONS],
        resources: ["*"],
        conditions: { StringEquals: { "aws:RequestedRegion": stack.region } },
      }),
    );

    NagSuppressions.addResourceSuppressions(
      policy,
      [
        {
          id: "AwsSolutions-IAM5",
          reason:
            "SEC-038: read-only fleet visibility. AgentCore list operations and resources created by Workstream pipelines cannot be enumerated at synthesis, so the statement is scoped to this account and Region by resource type; CloudWatch metric names, metric data and Logs Insights result reads have no resource type in the Service Authorization Reference and are pinned to the Region by aws:RequestedRegion. The policy holds no mutating action.",
        },
      ],
      true,
    );

    /** A resource of this cell's account and Region. */
    const regional = (service: string, resource: string): string =>
      `arn:${Aws.PARTITION}:${service}:${stack.region}:${stack.account}:${resource}`;
    /** An action without a resource type: every resource, in this cell's Region only. */
    const thisRegionOnly = { StringEquals: { "aws:RequestedRegion": stack.region } };
    const statement = (
      grants: Readonly<Record<string, readonly string[]>>,
      sid: string,
      resources: string[],
      conditions?: Record<string, Record<string, string>>,
    ): PolicyStatement =>
      new PolicyStatement({ sid, effect: Effect.ALLOW, actions: [...grants[sid]], resources, conditions });

    if (props.postureReads) {
      const grants = PORTAL_FLEET_READER_POSTURE_GRANTS;
      this.posturePolicy = new ManagedPolicy(this, "PostureReadOnly", {
        description:
          "Agent Factory Portal fleet reader, opt-in: reads of the security services this account already has. It enables no service and changes no finding.",
        roles: [this.role],
        statements: [
          statement(grants, "PortalReadGuardDutyDetector", [regional("guardduty", "detector/*")]),
          statement(grants, "PortalReadGuardDuty", ["*"], thisRegionOnly),
          statement(grants, "PortalReadSecurityHub", [regional("securityhub", "hub/default")]),
          statement(grants, "PortalReadInspector", ["*"], thisRegionOnly),
          statement(grants, "PortalReadAccessAnalyzers", ["*"], thisRegionOnly),
          statement(grants, "PortalReadAccessAnalyzer", [regional("access-analyzer", "analyzer/*")]),
          statement(grants, "PortalReadConfig", ["*"], thisRegionOnly),
        ],
      });
      NagSuppressions.addResourceSuppressions(
        this.posturePolicy,
        [
          {
            id: "AwsSolutions-IAM5",
            reason:
              "SEC-056: read-only security posture, granted by the cell on request. Amazon GuardDuty finding reads, Amazon Inspector reads, the list of IAM Access Analyzer analyzers and AWS Config rule results have no resource type in the Service Authorization Reference and are pinned to the Region by aws:RequestedRegion, and so is the status of the AWS Config recorder, which is asked for without naming a recorder and must be readable in an account that has none; the detector and the analyzer have ids this stack does not know and are scoped to this account and Region by resource type. The policy holds no mutating action.",
          },
        ],
        true,
      );
    }

    if (props.dataAccessReads) {
      const grants = PORTAL_FLEET_READER_DATA_ACCESS_GRANTS;
      const iamArn = (account: string, resource: string): string =>
        `arn:${Aws.PARTITION}:iam::${account}:${resource}`;
      this.dataAccessPolicy = new ManagedPolicy(this, "DataAccessReadOnly", {
        description:
          "Agent Factory Portal fleet reader, opt-in: the identity policies of a Runtime's role, and the settings and tags of the stores they name. Nothing inside a store.",
        roles: [this.role],
        statements: [
          statement(
            grants,
            "PortalReadRuntimeRolePolicies",
            roleNamePatterns.map((pattern) => iamArn(stack.account, `role/${pattern}`)),
          ),
          statement(grants, "PortalReadManagedPolicies", [
            iamArn(stack.account, "policy/*"),
            iamArn("aws", "policy/*"),
          ]),
          statement(grants, "PortalReadMemory", [regional("bedrock-agentcore", "memory/*")]),
          statement(grants, "PortalReadCellGuardrails", [regional("bedrock", "guardrail/*")]),
          statement(grants, "PortalReadStoreTags", [`arn:${Aws.PARTITION}:s3:::*`], {
            StringEquals: { "s3:ResourceAccount": stack.account },
          }),
          statement(grants, "PortalReadKnowledgeBaseTags", [regional("bedrock", "knowledge-base/*")]),
        ],
      });
      NagSuppressions.addResourceSuppressions(
        this.dataAccessPolicy,
        [
          {
            id: "AwsSolutions-IAM5",
            reason:
              "SEC-057: read-only data-access view, granted by the cell on request. The roles of Runtimes, the policies attached to them, and the Memory resources, guardrails, buckets and knowledge bases those policies name are created by Workstream pipelines after synthesis, so each statement is scoped by resource type to this account (and Region, where the ARN has one); bucket tags are held to buckets this account owns by s3:ResourceAccount. IAM has no condition that limits a policy read to the roles of Runtimes: a cell narrows the role statement with agenticai/portalRuntimeRoleNamePatterns. The policy holds no mutating action and reads nothing inside a store.",
          },
        ],
        true,
      );
    }
  }
}
