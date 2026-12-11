/**
 * Agent Factory Portal — the product surface of the Agent Factory for the
 * developer experience, platform control, and assurance and operations planes
 * (README sections 1, 2.2, 7, 9 and 13.4). Opt-in: nothing else in the
 * blueprint depends on it.
 *
 * Two stacks, deployed in this order:
 *
 *   1. `agent-factory-portal-edge` stage -> AgentFactoryPortalEdgeStack in
 *      us-east-1 (CloudFront-scope web ACLs exist only there). Its
 *      `PortalWebAclArn` output is passed to the next stage as
 *      `agenticai/portalWebAclArn`.
 *   2. `agent-factory-portal` stage -> AgentFactoryPortalStack in the Platform
 *      account and Region: sign-in, the read-only API, and static hosting.
 *      The API is a second origin of the distribution (`/api/*`), so the edge
 *      web ACL stands in front of it; its own endpoint refuses a request that
 *      does not carry the origin secret CloudFront adds.
 *
 * Operating-model rules this stack keeps:
 *   - "Central visibility must not become central write access": the API role
 *     holds read actions only and reads each Workstream cell through that
 *     cell's `AgenticAI-PortalFleetReader-<env>` role.
 *   - "Pipeline-only Workstream mutation": the stack creates no resource in a
 *     Workstream account and grants no mutation there.
 *
 * Billed cost is a further opt-in (`agenticai/portalCost=true`): a scheduled
 * collector with a role of its own reads AWS Cost Explorer and AWS Budgets
 * through the cost reader role of each account that deployed one, and the
 * read API serves the snapshot it stores. No request to the portal reaches
 * AWS Cost Explorer. Without the opt-in the stack has none of it.
 *
 * Release approval is a further opt-in of the governed actions
 * (`agenticai/portalReleaseApproval=true`): a function with a role of its own
 * hands a person's decision to the production approval of the Workload
 * pipelines the cells name. The role can answer those approvals and no
 * other, and cannot start, stop or change a pipeline. The pipeline stays the
 * only thing that changes a cell: an approval lets a release the pipeline
 * already built go on, and nothing else.
 *
 * Change proposals are another (`agenticai/portalChangeProposals=true`): one
 * function records a proposed change to a policy engine's mode or to a
 * Workstream's tool subscriptions, a second records a second person's
 * decision, and an approval yields a change descriptor. The portal holds no
 * repository credential: a descriptor takes effect only when a person has
 * merged it and the Workstream's pipeline has run. Today that pipeline takes
 * both values from CDK context pinned into its Synth step when the pipeline
 * stack is deployed (`agenticai/gatewayPolicyEngineMode`,
 * `agenticai/gaRegistryExpectedToolIds`), so a merged descriptor changes a
 * cell only once an operator has deployed the pipeline with the new values.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { CfnOutput, Stack, type StackProps } from "aws-cdk-lib";
import { Key } from "aws-cdk-lib/aws-kms";
import { StringParameter } from "aws-cdk-lib/aws-ssm";
import { Construct } from "constructs";

import {
  PortalActions,
  PortalAgentRegistry,
  PortalApi,
  PortalAuditTrail,
  PortalBillingReader,
  PortalDiscoveryRegistry,
  PortalCell,
  PortalCognitoIdentity,
  PortalCost,
  PortalEdgeWebAcl,
  PortalEntraIdentityProps,
  PortalEnvironment,
  PortalIdentityProvider,
  PortalOnboardingRepository,
  PortalOriginSecrets,
  PortalRegistryCache,
  PortalReadScope,
  PortalRole,
  PortalWebHosting,
  PORTAL_API_BASE_PATH,
  registrySsmParameter,
  resolvePortalEntraIdentity,
  resolvePortalOnboardingRepository,
} from "@agenticai/agent-factory-portal";

export interface AgentFactoryPortalEdgeStackProps extends StackProps {
  readonly environment: PortalEnvironment;
  readonly allowedIpv4Cidrs: readonly string[];
  readonly allowedIpv6Cidrs?: readonly string[];
  /** Operator-provisioned key ARN (us-east-1) for the web ACL log group. */
  readonly logsKeyArn?: string;
  /** API requests per 60 seconds from one signed-in person before the web ACL answers 429. */
  readonly apiCallerRateLimit?: number;
  /** API requests per 60 seconds from one source address before the web ACL answers 429. */
  readonly apiSourceRateLimit?: number;
}

export class AgentFactoryPortalEdgeStack extends Stack {
  constructor(scope: Construct, id: string, props: AgentFactoryPortalEdgeStackProps) {
    const {
      environment,
      allowedIpv4Cidrs,
      allowedIpv6Cidrs,
      logsKeyArn,
      apiCallerRateLimit,
      apiSourceRateLimit,
      ...stackProps
    } = props;
    super(scope, id, stackProps);
    if (this.region !== "us-east-1") {
      throw new Error("AgentFactoryPortalEdgeStack must be deployed to us-east-1.");
    }
    const acl = new PortalEdgeWebAcl(this, "Edge", {
      environment,
      allowedIpv4Cidrs,
      allowedIpv6Cidrs,
      apiCallerRateLimit,
      apiSourceRateLimit,
      logsKey: logsKeyArn ? Key.fromKeyArn(this, "LogsKey", logsKeyArn) : undefined,
    });
    new CfnOutput(this, "PortalWebAclArn", {
      value: acl.webAcl.attrArn,
      description: "Pass to the agent-factory-portal stage as agenticai/portalWebAclArn.",
    });
  }
}

export interface AgentFactoryPortalStackProps extends StackProps {
  readonly environment: PortalEnvironment;
  readonly identityProvider: PortalIdentityProvider;
  /** Required when identityProvider is `entra`. */
  readonly entra?: PortalEntraIdentityProps;
  /** Optional workforce SAML metadata URL when identityProvider is `cognito`. */
  readonly samlMetadataUrl?: string;
  /** SAML attribute that carries a person's groups (default `groups`). AWS IAM Identity Center sends group ids in it. */
  readonly samlGroupsAttribute?: string;
  /**
   * Further groups of the identity provider mapped to portal roles. A group
   * is named here by the value the provider puts into the token: the name of
   * a user pool group, the id of a group with AWS IAM Identity Center over
   * SAML (it sends ids, not names), an app role or a group object id with
   * Microsoft Entra ID.
   */
  readonly extraGroupRoleMap?: Readonly<Record<string, PortalRole>>;
  readonly webAclArn: string;
  readonly cells: readonly PortalCell[];
  /** Built API bundle directory (`apps/agent-factory-portal/api/dist`). */
  readonly apiCodePath: string;
  /** Built web application directory (`apps/agent-factory-portal/web/dist`). */
  readonly webDistPath: string;
  readonly modelAllowlist?: readonly {
    readonly modelId: string;
    readonly provider: string;
    readonly regions: readonly string[];
    readonly status: string;
  }[];
  readonly guardrailTag?: { readonly key: string; readonly value: string };
  readonly retainData?: boolean;
  /** Operator-provisioned key ARN for the portal's log groups. */
  readonly logsKeyArn?: string;
  /**
   * Operator-provisioned Amazon SNS topic for the portal's operational alarm
   * (a background containment sweep that could not be processed). The stack
   * creates no topic and no subscription.
   */
  readonly alarmTopicArn?: string;
  /**
   * Governed registration and approval (opt-in). Off by default: the portal
   * is then read-only and has no write route, role or table.
   */
  readonly governedActions?: {
    /**
     * Group to the tenant ids its members may register for, with a group
     * named as in `groupTenantMap` of the stack.
     * Kept for callers that pass the map here; `groupTenantMap` of the stack
     * is the same map and is the place to pass it without governed actions.
     */
    readonly groupTenantMap?: Readonly<Record<string, readonly string[]>>;
  };
  /**
   * Group to tenant ids. It decides what a product team reads (see
   * `readScope`) and, with governed actions, which tenants a person may act
   * for. Required while `readScope` is `tenant`. A group is named by the
   * value the identity provider puts into the token, as in the role map: a
   * group id with AWS IAM Identity Center over SAML, not a group name.
   */
  readonly groupTenantMap?: Readonly<Record<string, readonly string[]>>;
  /**
   * What a signed-in person reads. `tenant` (the default): the central
   * personas read the fleet and every other role reads only the tenants its
   * groups hold in the tenant map. `fleet`: every mapped role reads the whole
   * fleet. Synthesis fails when this is `tenant` and no tenant map is given,
   * so a deployment is never silently wide or silently empty.
   */
  readonly readScope?: PortalReadScope;
  /**
   * Registry that holds agent governance records, deployed by operators with
   * the `agent-factory-portal-agent-registry` stage (manual approval).
   * Required with governed actions: on the Platform Registry a submitted
   * record is approved automatically and would never reach an approver.
   */
  readonly agentRegistry?: { readonly id: string; readonly arn: string };
  /** Organization-scoped discovery Registry (agent-factory-portal-discovery-registry stage). */
  readonly discoveryRegistry?: { readonly id: string; readonly arn: string };
  /** Owner groups that exist in the identity source; others are flagged ownerless. */
  readonly ownerGroups?: readonly string[];
  /** Days without an invocation after which an agent is flagged inactive. */
  readonly inactiveDays?: number;
  /** Optional spacing of GetRegistryRecord attempts in each read API execution environment. */
  readonly registryGetIntervalMs?: number;
  /** Share versioned Registry descriptors across readers. Enabled by default in production. */
  readonly registryCache?: boolean;
  /**
   * Registry the portal reads and, with governed actions, writes agent
   * records to. Defaults to the Platform Registry of the environment
   * (`/agenticai/registry/v1/<env>/{id,arn}`).
   */
  readonly registry?: { readonly id: string; readonly arn: string };
  /**
   * Generation of the origin secret CloudFront sends to the API. Required:
   * it says what is deployed, and nothing here can know that, so there is no
   * default. Pass 1 for a first deployment. For a deployed portal pass the
   * value of the `PortalOriginSecretGeneration` output to keep the secret,
   * or that value plus one to rotate it; never a lower one.
   */
  readonly originSecretGeneration: number;
  /**
   * Key of the tag that carries the classification of a data store (a
   * bucket, a knowledge base, a Memory), which the data-access view compares
   * with what a registration declares. Defaults to `data-classification` in
   * the read function. It matters only for a cell with `dataAccess`.
   */
  readonly dataClassificationTag?: string;
  /**
   * The repository that receives onboarding descriptors. With it the
   * onboarding page also offers a link to the repository host's new-file
   * page with the descriptor filled in, which a person opens under their own
   * identity. The portal holds no credential for the repository and never
   * calls it. Without it the page offers the descriptor as a download only.
   */
  readonly onboardingRepository?: PortalOnboardingRepository;
  /**
   * Billed cost (opt-in). Off by default: the stack then has no collector, no
   * schedule, no snapshot table and no cost statement, and the portal says
   * that cost is not switched on. With it, a scheduled collector reads the
   * cost of each account whose cells say `cost`, and nothing a request does
   * can reach AWS Cost Explorer.
   */
  readonly cost?: {
    /** Hours between two collections, 6 to 24. Defaults to 12. */
    readonly refreshHours?: number;
    /**
     * The role of the `agent-factory-portal-billing-reader` stage in the
     * management (payer) account, which reads which cost allocation tags are
     * active. Without it the portal says the status is unknown.
     */
    readonly billingReader?: PortalBillingReader;
  };
  /**
   * Release approval (opt-in). Off by default: no role of the stack can then
   * answer a pipeline's approval. With it, a function with a role of its own
   * hands a person's decision to the production approval of the Workload
   * pipelines the cells name (`pipelineName`), and to no other approval.
   * Needs governed actions (the decision is recorded in the same audit trail)
   * and at least one cell with a pipeline.
   */
  readonly releaseApproval?: boolean;
  /**
   * Change proposals (opt-in). Off by default. With it, one function records
   * a person's proposal to change the mode of a Tool Gateway's policy engine
   * or a Workstream's tool subscriptions, and a second function records a
   * second person's decision on it. An approval yields a change descriptor
   * and nothing else: the portal holds no repository credential and changes
   * nothing in a cell, a Registry or a pipeline. Needs governed actions.
   */
  readonly changeProposals?: boolean;
}

/** Why synthesis stops when release approval is asked for without governed actions. */
export const PORTAL_RELEASE_APPROVAL_NEEDS_ACTIONS =
  "release approval (agenticai/portalReleaseApproval=true) needs governed actions (agenticai/portalGovernedActions=true). " +
  "A release decision is recorded in the same audit trail, and who may take it is read from the same tenant map";

/** Why synthesis stops when release approval is asked for and no cell names a pipeline. */
export const PORTAL_RELEASE_APPROVAL_NEEDS_PIPELINE =
  "release approval (agenticai/portalReleaseApproval=true) needs at least one cell with pipelineName in agenticai/portalCells. " +
  "The release approval function answers the production approval of the pipelines the cells name, and of no other";

/** Why synthesis stops when change proposals are asked for without governed actions. */
export const PORTAL_CHANGE_PROPOSALS_NEED_ACTIONS =
  "change proposals (agenticai/portalChangeProposals=true) need governed actions (agenticai/portalGovernedActions=true). " +
  "A proposal and the decision on it are recorded in the same audit trail, and who may take part is read from the same tenant map";

/** Why synthesis stops when a cell says its reader trusts the proposal functions and change proposals are off. */
export const PORTAL_CHANGE_PROPOSALS_REQUIRED =
  "a cell sets proposalChecks, which needs change proposals (agenticai/portalChangeProposals=true). " +
  "Without them no function checks a proposal, and the cell's grant would go unused without a word";

/** Why synthesis stops when a cell names a cost reader and the portal's cost feature is off. */
export const PORTAL_COST_REQUIRED =
  "a cell sets cost, which needs the cost feature (agenticai/portalCost=true). " +
  "Without it nothing collects cost, and the cell's cost reader would go unused without a word";

/** Why synthesis stops when reads are scoped by tenant and nothing says which group holds which tenant. */
export const PORTAL_TENANT_MAP_REQUIRED =
  "agenticai/portalGroupTenantMap is required while reads are scoped by tenant; pass it, or set agenticai/portalReadScope=fleet";

/**
 * The key of the runtime `config.json` that says people sign in through the
 * organization's identity source: the boolean `true`, written only when
 * sign-in is Amazon Cognito with the SAML option on. The user pool's hosted
 * sign-in then goes straight to that source, so the web application must not
 * name the user pool to the person. Absent in every other case: a user pool
 * with local users, and Microsoft Entra ID sign-in, which `authProvider`
 * already says.
 */
export const PORTAL_FEDERATED_SIGN_IN_KEY = "federatedSignIn";

/** The marker for "every tenant" in the tenant map, and the roles whose group may hold it. */
export const PORTAL_ALL_TENANTS = "*";
export const PORTAL_ALL_TENANTS_ROLES: readonly PortalRole[] = ["platform", "readonly"];
/** A tenant id, as the portal's functions accept one. */
export const PORTAL_TENANT_ID_PATTERN = /^[a-z0-9][a-z0-9-]{0,62}$/;

/**
 * Refuses, at synthesis, a tenant map the portal's functions would refuse when
 * they start. They parse it on every cold start and answer every request with
 * a configuration error when it is malformed, so a map that only fails there
 * deploys cleanly and leaves a portal nobody can use. The rules are those of
 * `_parse_tenant_map` in the API's `portal_api/config.py`; keep the two alike.
 *
 * - A group is a non-empty key and maps to a list. The key is the value the
 *   identity provider sends for the group: its name, or its id where the
 *   provider sends ids, as AWS IAM Identity Center does.
 * - A tenant id is lowercase letters, digits and hyphens, starts with a letter
 *   or digit, and is at most 63 characters long.
 * - `*` (every tenant) is accepted only for a group whose role is `platform`
 *   or `readonly`. A group the role map does not hold has no role.
 */
export function assertPortalTenantMap(
  tenantMap: Readonly<Record<string, readonly string[]>>,
  groupRoleMap: Readonly<Record<string, PortalRole>>,
): void {
  const name = "agenticai/portalGroupTenantMap";
  for (const [group, tenants] of Object.entries(tenantMap)) {
    if (group.length === 0 || !Array.isArray(tenants)) {
      throw new Error(
        `${name}: '${group}' must be a group that maps to a list of tenant ids. ` +
          "Name the group by the value the identity provider sends for it: its name, or its id where the provider sends ids, as AWS IAM Identity Center does.",
      );
    }
    for (const tenant of tenants as readonly unknown[]) {
      if (tenant === PORTAL_ALL_TENANTS) {
        // Own property only: a group named like a member of every object has no role.
        const role = Object.prototype.hasOwnProperty.call(groupRoleMap, group) ? groupRoleMap[group] : undefined;
        if (role === undefined || !PORTAL_ALL_TENANTS_ROLES.includes(role)) {
          throw new Error(
            `${name}: '${group}' maps to '*', which is accepted only for a group whose role is ` +
              `${PORTAL_ALL_TENANTS_ROLES.join(" or ")} ('${group}' is ${role ?? "not in the role map"}). List the group's tenant ids.`,
          );
        }
      } else if (typeof tenant !== "string" || !PORTAL_TENANT_ID_PATTERN.test(tenant)) {
        throw new Error(
          `${name}: '${group}' holds '${String(tenant)}', which is not a tenant id ` +
            "(lowercase letters, digits and hyphens, starting with a letter or digit, at most 63 characters).",
        );
      }
    }
  }
}

export class AgentFactoryPortalStack extends Stack {
  readonly portalUrl: string;
  /** The runtime `config.json` published with the web application. */
  readonly webConfig: Record<string, unknown>;

  constructor(scope: Construct, id: string, props: AgentFactoryPortalStackProps) {
    const {
      environment,
      identityProvider,
      entra,
      samlMetadataUrl,
      samlGroupsAttribute,
      extraGroupRoleMap,
      webAclArn,
      cells,
      apiCodePath,
      webDistPath,
      modelAllowlist,
      guardrailTag,
      retainData,
      logsKeyArn,
      alarmTopicArn,
      governedActions,
      groupTenantMap,
      readScope = "tenant",
      registry,
      agentRegistry,
      discoveryRegistry,
      ownerGroups,
      inactiveDays,
      registryGetIntervalMs,
      registryCache = environment === "prod",
      originSecretGeneration,
      dataClassificationTag,
      onboardingRepository,
      cost,
      releaseApproval = false,
      changeProposals = false,
      ...stackProps
    } = props;
    super(scope, id, stackProps);

    const web = new PortalWebHosting(this, "Web", {
      environment,
      webAclArn,
      retainBuckets: retainData,
    });
    this.portalUrl = web.origin;

    let jwtIssuer: string;
    let jwtAudience: readonly string[];
    let jwksUrl: string | undefined;
    let groupRoleMap: Record<string, PortalRole>;
    let webAuthConfig: Record<string, unknown>;
    if (identityProvider === "cognito") {
      const identity = new PortalCognitoIdentity(this, "Identity", {
        environment,
        portalOrigins: [web.origin],
        samlMetadataUrl,
        samlGroupsAttribute,
        retainUserPool: retainData,
      });
      jwtIssuer = identity.issuer;
      jwtAudience = [identity.client.userPoolClientId];
      groupRoleMap = { ...identity.groupRoleMap, ...(extraGroupRoleMap ?? {}) };
      webAuthConfig = {
        authProvider: "cognito",
        cognito: {
          authority: identity.issuer,
          clientId: identity.client.userPoolClientId,
          domain: identity.hostedUiBaseUrl,
          scopes: ["openid", "email", "profile"],
        },
        // Written only when people sign in through the workforce identity source: an absent key
        // is how the web application knows that the user pool signs people in itself.
        ...(identity.federated ? { [PORTAL_FEDERATED_SIGN_IN_KEY]: true } : {}),
      };
      new CfnOutput(this, "PortalUserPoolId", { value: identity.userPool.userPoolId });
      new CfnOutput(this, "PortalUserPoolClientId", { value: identity.client.userPoolClientId });
      // What a workforce SAML application is created with. They exist before the SAML option is
      // turned on: deploy once without it, create the application, then pass its metadata URL.
      new CfnOutput(this, "PortalSamlAcsUrl", {
        value: identity.samlAcsUrl,
        description: "Assertion consumer service (ACS) URL for the workforce SAML application.",
      });
      new CfnOutput(this, "PortalSamlAudience", {
        value: identity.samlAudience,
        description: "SAML audience (service provider entity id) for the workforce SAML application.",
      });
    } else {
      if (!entra) {
        throw new Error("AgentFactoryPortalStack: identityProvider 'entra' requires the entra settings.");
      }
      const resolved = resolvePortalEntraIdentity(entra);
      jwtIssuer = resolved.issuer;
      jwtAudience = resolved.audience;
      jwksUrl = resolved.jwksUrl;
      groupRoleMap = { ...entra.groupRoleMap, ...(extraGroupRoleMap ?? {}) };
      webAuthConfig = {
        authProvider: "entra",
        entra: {
          tenantId: entra.tenantId,
          clientId: entra.spaClientId,
          apiScope: entra.apiScope,
        },
      };
    }

    const registryId =
      registry?.id ??
      StringParameter.valueForStringParameter(this, registrySsmParameter(environment, "id"));
    const registryArn =
      registry?.arn ??
      StringParameter.valueForStringParameter(this, registrySsmParameter(environment, "arn"));
    if (governedActions && !agentRegistry) {
      throw new Error(
        "AgentFactoryPortalStack: governed actions need the agent Registry (deploy the agent-factory-portal-agent-registry stage and pass its id and ARN). " +
          "The Platform Registry approves automatically, so a submitted record would never reach an approver.",
      );
    }
    if (!governedActions && cells.some((cell) => cell.containment)) {
      throw new Error(
        "AgentFactoryPortalStack: a cell enables containment, which needs governed actions (agenticai/portalGovernedActions=true). " +
          "Containment decisions are recorded in the same audit trail, and the two-person rule is read from it.",
      );
    }
    if (!cost && cells.some((cell) => cell.cost)) {
      throw new Error(`AgentFactoryPortalStack: ${PORTAL_COST_REQUIRED}.`);
    }
    if (releaseApproval && !governedActions) {
      throw new Error(`AgentFactoryPortalStack: ${PORTAL_RELEASE_APPROVAL_NEEDS_ACTIONS}.`);
    }
    if (releaseApproval && !cells.some((cell) => cell.pipelineName)) {
      throw new Error(`AgentFactoryPortalStack: ${PORTAL_RELEASE_APPROVAL_NEEDS_PIPELINE}.`);
    }
    if (changeProposals && !governedActions) {
      throw new Error(`AgentFactoryPortalStack: ${PORTAL_CHANGE_PROPOSALS_NEED_ACTIONS}.`);
    }
    if (!changeProposals && cells.some((cell) => cell.proposalChecks)) {
      throw new Error(`AgentFactoryPortalStack: ${PORTAL_CHANGE_PROPOSALS_REQUIRED}.`);
    }
    if (groupTenantMap !== undefined && governedActions?.groupTenantMap !== undefined) {
      throw new Error(
        "AgentFactoryPortalStack: the tenant map was passed twice (groupTenantMap and governedActions.groupTenantMap). Pass it once.",
      );
    }
    const tenantMap = groupTenantMap ?? governedActions?.groupTenantMap;
    if (readScope === "tenant" && tenantMap === undefined) {
      throw new Error(PORTAL_TENANT_MAP_REQUIRED);
    }
    // Checked whatever the scope: the functions parse the map whenever they are given one.
    if (tenantMap !== undefined) assertPortalTenantMap(tenantMap, groupRoleMap);
    const logsKey = logsKeyArn ? Key.fromKeyArn(this, "LogsKey", logsKeyArn) : undefined;
    const audit = governedActions
      ? new PortalAuditTrail(this, "Audit", { environment, retain: retainData })
      : undefined;

    const originSecrets = new PortalOriginSecrets(this, "OriginSecrets", {
      environment,
      generation: originSecretGeneration,
    });

    // Billed cost: the scheduled collector and its snapshot table. Built before the API, which
    // is handed the table to read. The collector has no route, so it takes no authorizer.
    const billedCost = cost
      ? new PortalCost(this, "Cost", {
          environment,
          codePath: apiCodePath,
          cells,
          refreshHours: cost.refreshHours,
          billingReader: cost.billingReader,
          logsKey,
          alarmTopicArn,
        })
      : undefined;

    const descriptorCache = registryCache
      ? new PortalRegistryCache(this, "RegistryCache", {
          environment,
          codePath: apiCodePath,
          registryId,
          registryArn,
          agentRegistry,
          discoveryRegistry,
          logsKey,
          alarmTopicArn,
        })
      : undefined;
    const api = new PortalApi(this, "Api", {
      environment,
      codePath: apiCodePath,
      identityProvider,
      jwtIssuer,
      jwtAudience,
      jwksUrl,
      groupRoleMap,
      registryId,
      registryArn,
      cells,
      allowedOrigins: [web.origin],
      modelAllowlist,
      guardrailTag,
      logsKey,
      auditTable: audit?.table,
      groupTenantMap: tenantMap,
      readScope,
      agentRegistry,
      discoveryRegistry,
      ownerGroups,
      inactiveDays,
      registryGetIntervalMs,
      registryCacheTable: descriptorCache?.table,
      originSecrets: originSecrets.accepted,
      dataClassificationTag,
      costTable: billedCost?.table,
      releaseApproval,
      changeProposals,
    });
    // The API is reached through the distribution only: the edge web ACL
    // stands in front of it, and the web application calls it on its own origin.
    web.attachApi({ apiDomainName: api.originDomainName, originSecret: originSecrets.current });

    if (billedCost) {
      new CfnOutput(this, "PortalCostCollectorRoleArn", {
        value: billedCost.collectorRole.roleArn,
        description: "The only principal the cost reader role of an account, and the billing tag reader, trust.",
      });
      new CfnOutput(this, "PortalCostCollectorFunctionName", {
        value: billedCost.collector.functionName,
        description:
          "The scheduled cost collector. Invoke it once after a first deployment to store a snapshot without waiting for the schedule; every run is billed by AWS Cost Explorer per request.",
      });
      new CfnOutput(this, "PortalCostTableName", {
        value: billedCost.table.tableName,
        description: "The cost snapshot the read API serves: one item per account and one for the last run.",
      });
    }

    if (governedActions && audit) {
      const actions = new PortalActions(this, "Actions", {
        environment,
        codePath: apiCodePath,
        httpApi: api.httpApi,
        authorizer: api.authorizer,
        registryId: agentRegistry!.id,
        registryArn: agentRegistry!.arn,
        auditTable: audit.table,
        identityProvider,
        jwtIssuer,
        jwtAudience,
        jwksUrl,
        groupRoleMap,
        groupTenantMap: tenantMap ?? {},
        allowedOrigins: [web.origin],
        logsKey,
        cells,
        alarmTopicArn,
        releaseApproval,
        // The tool records a proposed subscription is checked against are in the Platform
        // Registry, not in the agent Registry the registration functions write to.
        changeProposals: changeProposals ? { toolRegistry: { id: registryId, arn: registryArn } } : undefined,
      });
      if (actions.releaseApproverRole) {
        new CfnOutput(this, "PortalReleaseApproverRoleArn", {
          value: actions.releaseApproverRole.roleArn,
          description:
            "The only role of the portal that can answer a pipeline's production approval. Treat it as a protected authority: " +
            "where the protected authority manifest is used, list this role and its function there, and let nobody else pass, assume or change it.",
        });
      }
      if (actions.proposerRole && actions.changeApproverRole) {
        new CfnOutput(this, "PortalProposerRoleArn", {
          value: actions.proposerRole.roleArn,
          description:
            "Records a proposed change and who proposed it. Treat it as a protected authority: where the protected authority manifest is used, list this role and its function there, " +
            "because whoever can act as it can record a proposal in another person's name and then approve it as the second person. " +
            "One of the two principals a cell's fleet reader also trusts when the cell deploys it with agenticai/portalProposalChecks=true; " +
            'set "proposalChecks": true on such a cell in agenticai/portalCells.',
        });
        new CfnOutput(this, "PortalChangeApproverRoleArn", {
          value: actions.changeApproverRole.roleArn,
          description:
            "Records the decision on a proposed change. The other principal a cell's fleet reader also trusts with agenticai/portalProposalChecks=true. " +
            "Treat it as a protected authority: where the protected authority manifest is used, list this role and its function there.",
        });
      }
      if (actions.containmentRole) {
        new CfnOutput(this, "PortalContainmentRoleArn", {
          value: actions.containmentRole.roleArn,
          description: "The only principal each cell's containment target role trusts.",
        });
      }
      if (actions.sweeperRole) {
        new CfnOutput(this, "PortalSweeperRoleArn", {
          value: actions.sweeperRole.roleArn,
          description: "The only principal each cell's sweep target role trusts. It cannot change a Runtime resource policy.",
        });
      }
      new CfnOutput(this, "PortalRegistrarRoleArn", { value: actions.registrarRole.roleArn });
      new CfnOutput(this, "PortalApproverRoleArn", {
        value: actions.approverRole.roleArn,
        description:
          "Add to the protected authority manifest (purpose: registry) where SCP-11 is attached, or approvals are denied.",
      });
    }

    this.webConfig = {
      // Same origin as the web application: the distribution forwards /api/* to the API.
      apiBaseUrl: PORTAL_API_BASE_PATH,
      environment,
      // `cost` is written only when the cost feature is on: an absent key is how the web
      // application knows there is no cost page to show. The same for release approval and for
      // change proposals: an absent key is how it knows that no route takes such a decision.
      features: {
        readOnly: !governedActions,
        governedActions: !!governedActions,
        ...(billedCost ? { cost: true } : {}),
        ...(releaseApproval ? { releaseApproval: true } : {}),
        ...(changeProposals ? { changeProposals: true } : {}),
      },
      ...webAuthConfig,
      // Only with a repository: an absent block is how the web application knows there is none.
      // Checked here for every caller, with the web application's own rules.
      ...(onboardingRepository !== undefined
        ? { onboardingRepository: resolvePortalOnboardingRepository(onboardingRepository) }
        : {}),
    };
    web.publish(webDistPath, this.webConfig);

    new CfnOutput(this, "PortalUrl", {
      value: web.origin,
      description: "Agent Factory Portal URL.",
    });
    new CfnOutput(this, "PortalApiBaseUrl", {
      value: `${web.origin}${PORTAL_API_BASE_PATH}`,
      description: "Base URL of the portal API, through the distribution. Every client calls this one.",
    });
    new CfnOutput(this, "PortalApiOriginUrl", {
      value: api.originBaseUrl,
      description:
        "The API's own endpoint. It is an origin of the distribution and answers 401 or 403 to a request without the origin secret; used by tests that prove that.",
    });
    new CfnOutput(this, "PortalOriginSecretGeneration", {
      value: String(originSecrets.generation),
      description:
        "Generation of the origin secret in use. Pass it as agenticai/portalOriginSecretGeneration at every later deployment of this stage; exactly one higher rotates the secret.",
    });
    new CfnOutput(this, "PortalApiRoleArn", {
      value: api.role.roleArn,
      // The sentence stays true where a cell says its reader also trusts the two proposal
      // functions. Without such a cell it is the sentence it always was.
      description: cells.some((cell) => cell.proposalChecks)
        ? "The principal each cell's fleet reader role trusts. A cell deployed with agenticai/portalProposalChecks=true also trusts the two proposal roles (PortalProposerRoleArn, PortalChangeApproverRoleArn)."
        : "The only principal each cell's fleet reader role trusts.",
    });
    new CfnOutput(this, "PortalDistributionId", { value: web.distribution.distributionId });
  }
}

export interface AgentFactoryPortalAgentRegistryStackProps extends StackProps {
  readonly environment: PortalEnvironment;
  readonly retain?: boolean;
}

/**
 * The Registry for agent governance records (manual approval). Deployed by
 * operators, like the Omni hub keys: creating a Registry is a protected
 * authority, so the portal stack only receives this stack's two outputs.
 */
export class AgentFactoryPortalAgentRegistryStack extends Stack {
  constructor(scope: Construct, id: string, props: AgentFactoryPortalAgentRegistryStackProps) {
    const { environment, retain, ...stackProps } = props;
    super(scope, id, stackProps);
    const registry = new PortalAgentRegistry(this, "AgentRegistry", { environment, retain });
    new CfnOutput(this, "PortalAgentRegistryId", {
      value: registry.registryId,
      description: "Pass to the agent-factory-portal stage as agenticai/portalAgentRegistryId.",
    });
    new CfnOutput(this, "PortalAgentRegistryArn", {
      value: registry.registryArn,
      description: "Pass to the agent-factory-portal stage as agenticai/portalAgentRegistryArn.",
    });
  }
}

export interface AgentFactoryPortalDiscoveryRegistryStackProps extends StackProps {
  readonly retain?: boolean;
}

/**
 * Organization-scoped discovery Registry (see PortalDiscoveryRegistry).
 * Deployed by operators into the account registered as delegated
 * administrator for AWS Agent Registry.
 */
export class AgentFactoryPortalDiscoveryRegistryStack extends Stack {
  constructor(scope: Construct, id: string, props: AgentFactoryPortalDiscoveryRegistryStackProps = {}) {
    const { retain, ...stackProps } = props;
    super(scope, id, stackProps);
    const registry = new PortalDiscoveryRegistry(this, "DiscoveryRegistry", { retain });
    new CfnOutput(this, "PortalDiscoveryRegistryId", {
      value: registry.registryId,
      description: "Pass to the agent-factory-portal stage as agenticai/portalDiscoveryRegistryId.",
    });
    new CfnOutput(this, "PortalDiscoveryRegistryArn", {
      value: registry.registryArn,
      description: "Pass to the agent-factory-portal stage as agenticai/portalDiscoveryRegistryArn.",
    });
  }
}
