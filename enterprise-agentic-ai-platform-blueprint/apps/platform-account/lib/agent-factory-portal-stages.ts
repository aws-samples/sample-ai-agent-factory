/**
 * Stage routing for the Agent Factory Portal. Kept out of
 * `bin/agentic-ai-platform.ts` so the entry point only names the stages.
 *
 *   agent-factory-portal-edge          us-east-1 web ACL (Platform account)
 *   agent-factory-portal               sign-in, API and hosting (Platform account),
 *                                      with two opt-ins of the governed actions:
 *                                      release approval
 *                                      (agenticai/portalReleaseApproval) and
 *                                      change proposals
 *                                      (agenticai/portalChangeProposals)
 *   agent-factory-portal-fleet-reader  read-only role (each Workstream cell account),
 *                                      with the cell's two opt-in sets of reads
 *                                      (agenticai/portalPostureReads,
 *                                      agenticai/portalDataAccessReads) and its
 *                                      opt-in trust of the portal's two proposal
 *                                      functions (agenticai/portalProposalChecks)
 *   agent-factory-portal-cost-reader   billing read role for the portal's
 *                                      scheduled cost collector (each account
 *                                      that grants it; opt-in)
 *   agent-factory-portal-billing-reader  role that reads which cost allocation
 *                                      tags are active (management account;
 *                                      optional)
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import * as fs from "fs";
import * as path from "path";
import { App, Tags } from "aws-cdk-lib";

import {
  PORTAL_API_GUARD_STATEMENTS_FILE,
  PORTAL_COST_COLLECTOR_FILE,
  PORTAL_COST_REFRESH_HOURS_MAX,
  PORTAL_CHANGE_APPROVER_FILE,
  PORTAL_COST_REFRESH_HOURS_MIN,
  PORTAL_PROPOSER_FILE,
  PORTAL_RELEASE_APPROVER_FILE,
  PORTAL_ROLES,
  PortalBillingReader,
  PortalCell,
  PortalEntraIdentityProps,
  PortalEnvironment,
  PortalOnboardingRepository,
  PortalReadScope,
  PortalRole,
  assertPortalDataClassificationTag,
  isPortalEnvironment,
  isPortalReadScope,
  portalBillingReaderStackName,
  portalCostReaderStackName,
  portalEdgeStackName,
  portalFleetReaderStackName,
  portalSharedAccounts,
  portalStackName,
  resolvePortalOnboardingRepository,
} from "@agenticai/agent-factory-portal";
import {
  AgentFactoryPortalAgentRegistryStack,
  AgentFactoryPortalDiscoveryRegistryStack,
  AgentFactoryPortalEdgeStack,
  AgentFactoryPortalStack,
} from "./agent-factory-portal-stack";
import {
  AgentFactoryPortalBillingReaderStack,
  AgentFactoryPortalContainmentStack,
  AgentFactoryPortalCostReaderStack,
  AgentFactoryPortalExternalReaderStack,
  AgentFactoryPortalFleetReaderStack,
} from "../../workload-account/lib/agent-factory-portal-fleet-reader-stack";

export const AGENT_FACTORY_PORTAL_STAGES = [
  "agent-factory-portal-agent-registry",
  "agent-factory-portal-discovery-registry",
  "agent-factory-portal-edge",
  "agent-factory-portal",
  "agent-factory-portal-fleet-reader",
  "agent-factory-portal-containment",
  "agent-factory-portal-external-reader",
  "agent-factory-portal-cost-reader",
  "agent-factory-portal-billing-reader",
] as const;

const BLUEPRINT_ROOT = path.resolve(__dirname, "..", "..", "..");

function context(app: App, key: string): unknown {
  return app.node.tryGetContext(key);
}

function requireAccount(app: App, key: string, stage: string): string {
  const value = context(app, key);
  if (typeof value !== "string" || !/^\d{12}$/.test(value)) {
    throw new Error(`${stage} stage requires context '${key}' (12 digits).`);
  }
  return value;
}

function requireEnvironment(app: App, stage: string): PortalEnvironment {
  const value = context(app, "agenticai/portalEnvironment");
  if (!isPortalEnvironment(value)) {
    throw new Error(`${stage} stage requires context 'agenticai/portalEnvironment' (nonprod or prod).`);
  }
  return value;
}

function jsonContext<T>(app: App, key: string): T | undefined {
  const raw = context(app, key);
  if (raw === undefined) return undefined;
  if (typeof raw !== "string") return raw as T;
  try {
    return JSON.parse(raw) as T;
  } catch {
    throw new Error(`Context ${key} must be valid JSON.`);
  }
}

function listContext(app: App, key: string): string[] {
  const raw = context(app, key);
  if (raw === undefined) return [];
  if (Array.isArray(raw)) return raw.map(String);
  const text = String(raw).trim();
  if (text.startsWith("[")) return (JSON.parse(text) as unknown[]).map(String);
  return text.split(",").map((v) => v.trim()).filter(Boolean);
}

function keyArnContext(app: App, key: string, region: string): string | undefined {
  const value = context(app, key);
  if (value === undefined) return undefined;
  // A key id is a UUID, or `mrk-` and 32 hexadecimal characters for a multi-Region key.
  const keyId = "(?:mrk-[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})";
  if (typeof value !== "string" || !new RegExp(`^arn:aws[\\w-]*:kms:${region}:\\d{12}:key/${keyId}$`).test(value)) {
    throw new Error(`Context ${key} must be a KMS key ARN in ${region}.`);
  }
  return value;
}

function topicArnContext(app: App, key: string, region: string): string | undefined {
  const value = context(app, key);
  if (value === undefined) return undefined;
  if (typeof value !== "string" || !new RegExp(`^arn:aws[\\w-]*:sns:${region}:\\d{12}:[\\w-]{1,256}$`).test(value)) {
    throw new Error(`Context ${key} must be an Amazon SNS topic ARN in ${region}.`);
  }
  return value;
}

function governedActionsContext(app: App): Record<string, never> | undefined {
  const enabled = context(app, "agenticai/portalGovernedActions");
  return enabled === true || enabled === "true" ? {} : undefined;
}

/**
 * The tenant map, read whether or not governed actions are on: it decides what
 * a product team reads as well as what it may act on. Undefined when the
 * context value is absent, which the stack refuses while reads are scoped.
 * Only the shape is checked here. The stack, which knows each group's role,
 * applies the rules of the portal's functions (`assertPortalTenantMap`): what
 * a tenant id looks like, and which groups may hold `*`.
 */
function tenantMapContext(app: App): Record<string, string[]> | undefined {
  const map = jsonContext<Record<string, unknown>>(app, "agenticai/portalGroupTenantMap");
  if (map === undefined) return undefined;
  if (map === null || typeof map !== "object" || Array.isArray(map)) {
    throw new Error("Context agenticai/portalGroupTenantMap must be a JSON object of group to tenant ids.");
  }
  const groupTenantMap: Record<string, string[]> = {};
  for (const [group, tenants] of Object.entries(map)) {
    if (!Array.isArray(tenants) || tenants.some((t) => typeof t !== "string" || t.length === 0)) {
      throw new Error(
        `Context agenticai/portalGroupTenantMap: '${group}' must map to a list of tenant ids.`,
      );
    }
    groupTenantMap[group] = tenants as string[];
  }
  return groupTenantMap;
}

function readScopeContext(app: App): PortalReadScope {
  const value = context(app, "agenticai/portalReadScope") ?? "tenant";
  if (!isPortalReadScope(value)) {
    throw new Error("Context agenticai/portalReadScope must be 'tenant' or 'fleet'.");
  }
  return value;
}

function registryContext(
  app: App,
  region: string,
  idKey = "agenticai/portalRegistryId",
  arnKey = "agenticai/portalRegistryArn",
): { id: string; arn: string } | undefined {
  const id = context(app, idKey);
  const arn = context(app, arnKey);
  if (id === undefined && arn === undefined) return undefined;
  if (typeof id !== "string" || !/^[A-Za-z0-9]{16}$/.test(id)) {
    throw new Error(`Context ${idKey} must be a 16-character Registry id.`);
  }
  const expected = new RegExp(`^arn:aws[\\w-]*:agent-registry:${region}:\\d{12}:registry/${id}$`);
  if (typeof arn !== "string" || !expected.test(arn)) {
    throw new Error(
      `Context ${arnKey} must be the ARN of the Registry named by ${idKey}, in the portal Region.`,
    );
  }
  return { id, arn };
}

function optionalList(app: App, key: string): string[] | undefined {
  return context(app, key) === undefined ? undefined : listContext(app, key);
}

function positiveInteger(app: App, key: string): number | undefined {
  const raw = context(app, key);
  if (raw === undefined) return undefined;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < 1 || value > 3650) {
    throw new Error(`Context ${key} must be a whole number of days between 1 and 3650.`);
  }
  return value;
}

function registryGetInterval(app: App): number | undefined {
  const raw = context(app, "agenticai/portalRegistryGetIntervalMs");
  if (raw === undefined) return undefined;
  const value = typeof raw === "number" ? raw : typeof raw === "string" && /^\d+$/.test(raw) ? Number(raw) : NaN;
  return value; // The read API construct validates the range for both stage and direct callers.
}

/** A request limit of the edge web ACL: a whole number. The construct checks the range and the two against each other. */
function rateLimitContext(app: App, key: string): number | undefined {
  const raw = context(app, key);
  if (raw === undefined) return undefined;
  const value = typeof raw === "number" ? raw : /^\d{1,9}$/.test(String(raw)) ? Number(raw) : NaN;
  if (!Number.isInteger(value)) {
    throw new Error(`Context ${key} must be a whole number of requests per 60 seconds.`);
  }
  return value;
}

/**
 * Why synthesis stops when the origin secret generation is not given. It
 * names the output that holds the deployed value, because that is the value
 * to pass.
 */
export const PORTAL_ORIGIN_SECRET_GENERATION_REQUIRED =
  "agent-factory-portal stage requires context 'agenticai/portalOriginSecretGeneration'. " +
  "For a deployed portal, read the stack's PortalOriginSecretGeneration output and pass that value to keep the origin secret, " +
  "or that value plus one to rotate it. For a first deployment, or a stack that has no such output yet, pass 1. " +
  "There is no default, because a later deployment that fell back to 1 would undo every rotation and could leave the API refusing requests.";

/**
 * The origin secret generation: a whole number, 1 or more, and required.
 *
 * Synthesis cannot see the generation that is deployed, so it cannot fill
 * one in. A default of 1 would be right once, at the first deployment, and
 * wrong for every later deployment of a portal that has been rotated: the
 * stack would go back to generations 1, 2 and 3. From a deployed generation
 * of 4 or more, the authorizer and the header CloudFront sends would then
 * share no generation while the update runs, and API requests would be
 * refused (403, kept for a minute each). From 3, the authorizer that is
 * still at work would refuse the header of generation 1 in the same way
 * until its own update is complete. From 2, nothing would be refused, and
 * the secret the rotation moved away from would be the one CloudFront
 * sends again. So a deployment always says which generation it means.
 *
 * Checked here as well as in the construct, so a value such as `2.0` or
 * `two` is named with the context key it came from.
 */
function originSecretGenerationContext(app: App): number {
  const key = "agenticai/portalOriginSecretGeneration";
  const raw = context(app, key);
  if (raw === undefined) throw new Error(PORTAL_ORIGIN_SECRET_GENERATION_REQUIRED);
  const value = typeof raw === "number" ? raw : /^\d{1,6}$/.test(String(raw)) ? Number(raw) : NaN;
  if (!Number.isInteger(value) || value < 1) {
    throw new Error(`Context ${key} must be a whole number, 1 or more. Raise it by one to rotate the origin secret.`);
  }
  return value;
}

/**
 * A switch of a stage: true or false. Anything else stops synthesis, so a
 * value that only looks like "on" (`yes`, `1`, `TRUE`) is never a silent "off".
 */
function switchContext(app: App, key: string, defaultValue = false): boolean {
  const raw = context(app, key);
  if (raw === undefined) return defaultValue;
  if (raw === false || raw === "false") return false;
  if (raw === true || raw === "true") return true;
  throw new Error(`Context ${key} must be true or false.`);
}

/**
 * The key of the tag that carries a data store's classification, checked with
 * the read function's own rule so that a key it would refuse stops synthesis.
 */
function dataClassificationTagContext(app: App): string | undefined {
  const key = "agenticai/portalDataClassificationTag";
  const raw = context(app, key);
  if (raw === undefined) return undefined;
  try {
    assertPortalDataClassificationTag(raw as string);
  } catch (error) {
    throw new Error(`Context ${key}: ${(error as Error).message}`);
  }
  return raw as string;
}

/**
 * The repository that receives onboarding descriptors, when the deployment
 * names one. Checked here so that the error names the context key.
 */
function onboardingRepositoryContext(app: App): PortalOnboardingRepository | undefined {
  const key = "agenticai/portalOnboardingRepository";
  const raw = jsonContext<unknown>(app, key);
  if (raw === undefined) return undefined;
  try {
    return resolvePortalOnboardingRepository(raw);
  } catch (error) {
    throw new Error(`Context ${key}: ${(error as Error).message}`);
  }
}

/** An external id, as the roles another account deploys for the portal's cost collector accept one. */
const EXTERNAL_ID = /^[\w+=,.@:/-]{16,128}$/;

/**
 * The cost feature of the portal stage, from context. Undefined when it is
 * off, which is the default.
 *
 *   agenticai/portalCost               true or false
 *   agenticai/portalCostRefreshHours   whole hours between two collections,
 *                                      6 to 24 (default 12)
 *   agenticai/portalBillingAccountId   the management (payer) account that
 *                                      deployed the billing reader stage
 *   agenticai/portalBillingExternalId  the external id that stage was
 *                                      deployed with
 *
 * The last three do nothing without the first, so they are refused without
 * it: a value that is given is a value that is used.
 */
function costContext(app: App): { refreshHours?: number; billingReader?: PortalBillingReader } | undefined {
  const hoursKey = "agenticai/portalCostRefreshHours";
  const accountKey = "agenticai/portalBillingAccountId";
  const externalIdKey = "agenticai/portalBillingExternalId";
  const hours = context(app, hoursKey);
  const account = context(app, accountKey);
  const externalId = context(app, externalIdKey);
  if (!switchContext(app, "agenticai/portalCost")) {
    for (const [key, value] of [
      [hoursKey, hours],
      [accountKey, account],
      [externalIdKey, externalId],
    ] as const) {
      if (value !== undefined) {
        throw new Error(`Context '${key}' belongs to the cost feature and needs 'agenticai/portalCost=true'.`);
      }
    }
    return undefined;
  }
  let refreshHours: number | undefined;
  if (hours !== undefined) {
    // A number (from cdk.json) or its digits as text (from the command line), and nothing else:
    // a list or a boolean is not turned into text and read as a number.
    refreshHours =
      typeof hours === "number" ? hours : typeof hours === "string" && /^\d{1,2}$/.test(hours) ? Number(hours) : NaN;
    if (
      !Number.isInteger(refreshHours) ||
      refreshHours < PORTAL_COST_REFRESH_HOURS_MIN ||
      refreshHours > PORTAL_COST_REFRESH_HOURS_MAX
    ) {
      throw new Error(
        `Context ${hoursKey} must be a whole number of hours from ${PORTAL_COST_REFRESH_HOURS_MIN} to ${PORTAL_COST_REFRESH_HOURS_MAX}.`,
      );
    }
  }
  let billingReader: PortalBillingReader | undefined;
  if (account !== undefined || externalId !== undefined) {
    // The two name one role: the account it is in and the external id it asks for.
    if (typeof account !== "string" || !/^\d{12}$/.test(account)) {
      throw new Error(
        `Context ${accountKey} must be the 12-digit id of the management account that deployed the agent-factory-portal-billing-reader stage; it is given together with ${externalIdKey}.`,
      );
    }
    if (typeof externalId !== "string" || !EXTERNAL_ID.test(externalId)) {
      throw new Error(
        `Context ${externalIdKey} must be the external id the agent-factory-portal-billing-reader stage was deployed with (16 to 128 characters); it is given together with ${accountKey}.`,
      );
    }
    billingReader = { accountId: account, externalId };
  }
  return { refreshHours, billingReader };
}

function portalTags(environment: PortalEnvironment): Record<string, string> {
  return {
    "application-id": "agent-factory-portal",
    "agent-id": "shared",
    "tenant-id": "shared",
    "cost-centre": "platform",
    environment,
  };
}

function applyTags(scope: AgentFactoryPortalStack | AgentFactoryPortalEdgeStack | AgentFactoryPortalFleetReaderStack, environment: PortalEnvironment): void {
  for (const [key, value] of Object.entries(portalTags(environment))) {
    Tags.of(scope).add(key, value);
  }
}

function roleMapContext(app: App, key: string): Record<string, PortalRole> | undefined {
  const map = jsonContext<Record<string, string>>(app, key);
  if (map === undefined) return undefined;
  for (const [group, role] of Object.entries(map)) {
    if (!(PORTAL_ROLES as readonly string[]).includes(role)) {
      throw new Error(
        `Context ${key}: '${group}' maps to '${role}', which is not a portal role (${PORTAL_ROLES.join(", ")}).`,
      );
    }
  }
  return map as Record<string, PortalRole>;
}

function cellsContext(app: App, environment: PortalEnvironment): PortalCell[] {
  const cells = jsonContext<Record<string, unknown>[]>(app, "agenticai/portalCells") ?? [];
  if (!Array.isArray(cells)) {
    throw new Error("Context agenticai/portalCells must be a JSON array.");
  }
  return cells.map((cell, index) => {
    const text = (field: string, required: boolean): string | undefined => {
      const value = cell[field];
      if (value === undefined || value === null || value === "") {
        if (required) throw new Error(`agenticai/portalCells[${index}].${field} is required.`);
        return undefined;
      }
      return String(value);
    };
    const cellEnvironment = text("environment", false) ?? environment;
    if (!isPortalEnvironment(cellEnvironment)) {
      throw new Error(`agenticai/portalCells[${index}].environment must be nonprod or prod.`);
    }
    const flag = (value: unknown): boolean => value === true || value === "true";
    if (flag(cell.containmentSpans) && !flag(cell.containment)) {
      throw new Error(`agenticai/portalCells[${index}].containmentSpans needs containment: true.`);
    }
    // What a cell granted on its fleet reader (the two sets of reads, and its trust of the two
    // proposal functions), and whether its account deployed a cost reader.
    // True or false and nothing else: the portal would show "not granted" for a value that only
    // looks like true, and nobody would see why.
    const grant = (field: "posture" | "dataAccess" | "cost" | "proposalChecks"): boolean => {
      const value = cell[field];
      if (value === undefined || value === null || value === false || value === "false") return false;
      if (value === true || value === "true") return true;
      throw new Error(`agenticai/portalCells[${index}].${field} must be true or false.`);
    };
    return {
      tenantId: text("tenantId", true)!,
      agentId: text("agentId", true)!,
      applicationId: text("applicationId", false),
      environment: cellEnvironment,
      accountId: text("accountId", true)!,
      region: text("region", true)!,
      externalId: text("externalId", true)!,
      alarmNamePrefix: text("alarmNamePrefix", false),
      pipelineName: text("pipelineName", false),
      accountAlias: text("accountAlias", false),
      containment: flag(cell.containment),
      containmentSpans: flag(cell.containmentSpans),
      omniDomainUrl: httpsUrl(text("omniDomainUrl", false), `agenticai/portalCells[${index}].omniDomainUrl`),
      omniRegion: text("omniRegion", false),
      posture: grant("posture"),
      dataAccess: grant("dataAccess"),
      cost: grant("cost"),
      proposalChecks: grant("proposalChecks"),
    };
  });
}

function httpsUrl(value: string | undefined, key: string): string | undefined {
  if (value === undefined) return undefined;
  if (!/^https:\/\/[A-Za-z0-9.-]+(\/[^\s]*)?$/.test(value)) {
    throw new Error(`${key} must be an https URL.`);
  }
  return value;
}

/**
 * The directory of a built bundle. The first marker says the bundle is there;
 * each further one is a file this stack names, so a bundle built before that
 * file existed is refused here instead of being deployed.
 */
function builtAsset(app: App, key: string, fallback: string, what: string, markers: readonly string[]): string {
  const configured = context(app, key);
  const directory = path.resolve(
    typeof configured === "string" && configured.length > 0 ? configured : fallback,
  );
  const [first, ...others] = markers;
  if (!fs.existsSync(path.join(directory, first))) {
    throw new Error(
      `agent-factory-portal stage: ${what} not found at ${directory} (expected ${first}). ` +
        `Build it first (see apps/agent-factory-portal/README.md) or pass -c ${key}=<directory>.`,
    );
  }
  for (const marker of others) {
    if (!fs.existsSync(path.join(directory, marker))) {
      throw new Error(
        `agent-factory-portal stage: ${what} at ${directory} has no ${marker}, which this stack deploys. ` +
          `It was built from an older source. Build it again (see apps/agent-factory-portal/README.md).`,
      );
    }
  }
  return directory;
}

/**
 * Create the stack for a portal stage. Returns false when `stage` is not one
 * of {@link AGENT_FACTORY_PORTAL_STAGES}.
 */
export function addAgentFactoryPortalStage(
  app: App,
  stage: string,
  deploymentRegion: string,
): boolean {
  switch (stage) {
    case "agent-factory-portal-agent-registry": {
      const environment = requireEnvironment(app, stage);
      const account = requireAccount(app, "agenticai/portalAccountId", stage);
      const retain = context(app, "agenticai/portalRetainData");
      const stack = new AgentFactoryPortalAgentRegistryStack(
        app,
        `AgenticAI-AgentFactoryPortal-AgentRegistry-${environment}`,
        {
          env: { account, region: deploymentRegion },
          environment,
          retain: retain === undefined ? undefined : retain === true || retain === "true",
          description: `Agent Factory Portal (${environment}) agent governance Registry (manual approval).`,
        },
      );
      for (const [key, value] of Object.entries(portalTags(environment))) Tags.of(stack).add(key, value);
      return true;
    }
    case "agent-factory-portal-discovery-registry": {
      const account = requireAccount(app, "agenticai/portalAccountId", stage);
      const retain = context(app, "agenticai/portalRetainData");
      const stack = new AgentFactoryPortalDiscoveryRegistryStack(
        app,
        "AgenticAI-AgentFactoryPortal-DiscoveryRegistry",
        {
          env: { account, region: deploymentRegion },
          retain: retain === undefined ? undefined : retain === true || retain === "true",
          description: "Agent Factory Portal: organization-scoped discovery Registry.",
        },
      );
      Tags.of(stack).add("application-id", "agent-factory-portal");
      return true;
    }
    case "agent-factory-portal-edge": {
      const environment = requireEnvironment(app, stage);
      const account = requireAccount(app, "agenticai/portalAccountId", stage);
      const v4 = listContext(app, "agenticai/portalAllowedCidrs");
      const v6 = listContext(app, "agenticai/portalAllowedIpv6Cidrs");
      const exposure = context(app, "agenticai/portalExposure") ?? "allow-list";
      if (exposure !== "allow-list" && exposure !== "public") {
        throw new Error("Context agenticai/portalExposure must be 'allow-list' or 'public'.");
      }
      if (exposure === "allow-list" && v4.length + v6.length === 0) {
        throw new Error(
          "agent-factory-portal-edge stage requires 'agenticai/portalAllowedCidrs' (or portalAllowedIpv6Cidrs). " +
            "Set agenticai/portalExposure=public only when the portal must be reachable from any address.",
        );
      }
      const stack = new AgentFactoryPortalEdgeStack(app, portalEdgeStackName(environment), {
        env: { account, region: "us-east-1" },
        environment,
        allowedIpv4Cidrs: exposure === "public" ? [] : v4,
        allowedIpv6Cidrs: exposure === "public" ? [] : v6,
        logsKeyArn: keyArnContext(app, "agenticai/portalEdgeLogsKeyArn", "us-east-1"),
        apiCallerRateLimit: rateLimitContext(app, "agenticai/portalApiCallerRateLimit"),
        apiSourceRateLimit: rateLimitContext(app, "agenticai/portalApiSourceRateLimit"),
        description: `Agent Factory Portal (${environment}) edge web ACL.`,
      });
      applyTags(stack, environment);
      return true;
    }
    case "agent-factory-portal": {
      const environment = requireEnvironment(app, stage);
      const account = requireAccount(app, "agenticai/portalAccountId", stage);
      const webAclArn = context(app, "agenticai/portalWebAclArn");
      if (typeof webAclArn !== "string") {
        throw new Error(
          "agent-factory-portal stage requires context 'agenticai/portalWebAclArn' (output of the agent-factory-portal-edge stage).",
        );
      }
      // Asked for with the other values a deployment must give, before anything is built.
      const originSecretGeneration = originSecretGenerationContext(app);
      const identityProvider = context(app, "agenticai/portalIdentityProvider") ?? "cognito";
      if (identityProvider !== "cognito" && identityProvider !== "entra") {
        throw new Error("Context agenticai/portalIdentityProvider must be 'cognito' or 'entra'.");
      }
      let entra: PortalEntraIdentityProps | undefined;
      if (identityProvider === "entra") {
        const raw = jsonContext<Record<string, string>>(app, "agenticai/portalEntra");
        const groupRoleMap = roleMapContext(app, "agenticai/portalGroupRoleMap");
        if (!raw || !groupRoleMap) {
          throw new Error(
            "identityProvider 'entra' requires context 'agenticai/portalEntra' ({tenantId, spaClientId, apiAudience, apiScope}) and 'agenticai/portalGroupRoleMap'.",
          );
        }
        entra = {
          tenantId: String(raw.tenantId ?? ""),
          spaClientId: String(raw.spaClientId ?? ""),
          apiAudience: String(raw.apiAudience ?? ""),
          apiScope: String(raw.apiScope ?? ""),
          groupRoleMap,
        };
      }
      const samlMetadataUrl = context(app, "agenticai/portalSamlMetadataUrl");
      const samlGroupsAttribute = context(app, "agenticai/portalSamlGroupsAttribute");
      const retain = context(app, "agenticai/portalRetainData");
      const cells = cellsContext(app, environment);
      const cost = costContext(app);
      const registryCache = switchContext(app, "agenticai/portalRegistryCache", environment === "prod");
      // Off unless the deployment says true: the stack then has no role that can answer a
      // pipeline's approval.
      const releaseApproval = switchContext(app, "agenticai/portalReleaseApproval");
      // Off unless the deployment says true: the stack then has no function that records a
      // proposal or a decision on one.
      const changeProposals = switchContext(app, "agenticai/portalChangeProposals");
      const stack = new AgentFactoryPortalStack(app, portalStackName(environment), {
        env: { account, region: deploymentRegion },
        environment,
        identityProvider,
        entra,
        samlMetadataUrl: typeof samlMetadataUrl === "string" ? samlMetadataUrl : undefined,
        samlGroupsAttribute:
          typeof samlGroupsAttribute === "string" ? samlGroupsAttribute : undefined,
        extraGroupRoleMap:
          identityProvider === "cognito"
            ? roleMapContext(app, "agenticai/portalGroupRoleMap")
            : undefined,
        webAclArn,
        cells,
        apiCodePath: builtAsset(
          app,
          "agenticai/portalApiCodePath",
          path.join(BLUEPRINT_ROOT, "apps", "agent-factory-portal", "api", "dist"),
          "the built portal API",
          [
            "handler.py",
            // The authorizer's entry point is asked for by name: every route waits on that
            // function, so a bundle built before it existed would deploy cleanly and leave
            // a portal that answers every request with an error.
            "authorizer_handler.py",
            // The statements of the tenant-tag guard, when the cells name an account that
            // several tenants share. The read function reads them from its own bundle, and a
            // bundle built before they were packaged would deploy cleanly and report every such
            // account as unknown. Not asked for otherwise: nothing reads the file then.
            ...(portalSharedAccounts(cells).length > 0 ? [PORTAL_API_GUARD_STATEMENTS_FILE] : []),
            // The cost collector's entry point, with the cost feature. A bundle built before the
            // collector existed would deploy cleanly and leave a schedule that fails at every run
            // and a cost page that never has a snapshot. Not asked for otherwise.
            ...(cost ? [PORTAL_COST_COLLECTOR_FILE] : []),
            ...(registryCache ? ["registry_cache_handler.py"] : []),
            // The release approval function's entry point, with release approval. A bundle built
            // before it existed would deploy cleanly and leave two routes that answer every
            // decision with an error. Not asked for otherwise.
            ...(releaseApproval ? [PORTAL_RELEASE_APPROVER_FILE] : []),
            // The entry points of the two proposal functions, with change proposals: the same
            // reason, for four routes.
            ...(changeProposals ? [PORTAL_PROPOSER_FILE, PORTAL_CHANGE_APPROVER_FILE] : []),
          ],
        ),
        webDistPath: builtAsset(
          app,
          "agenticai/portalWebDistPath",
          path.join(BLUEPRINT_ROOT, "apps", "agent-factory-portal", "web", "dist"),
          "the built portal web application",
          ["index.html"],
        ),
        modelAllowlist: jsonContext(app, "agenticai/portalModelAllowlist"),
        guardrailTag: jsonContext(app, "agenticai/portalGuardrailTag"),
        retainData: retain === undefined ? undefined : retain === true || retain === "true",
        logsKeyArn: keyArnContext(app, "agenticai/portalLogsKeyArn", deploymentRegion),
        alarmTopicArn: topicArnContext(app, "agenticai/portalAlarmTopicArn", deploymentRegion),
        governedActions: governedActionsContext(app),
        groupTenantMap: tenantMapContext(app),
        readScope: readScopeContext(app),
        registry: registryContext(app, deploymentRegion),
        agentRegistry: registryContext(
          app,
          deploymentRegion,
          "agenticai/portalAgentRegistryId",
          "agenticai/portalAgentRegistryArn",
        ),
        discoveryRegistry: registryContext(
          app,
          deploymentRegion,
          "agenticai/portalDiscoveryRegistryId",
          "agenticai/portalDiscoveryRegistryArn",
        ),
        ownerGroups: optionalList(app, "agenticai/portalOwnerGroups"),
        inactiveDays: positiveInteger(app, "agenticai/portalInactiveDays"),
        registryGetIntervalMs: registryGetInterval(app),
        registryCache,
        originSecretGeneration,
        dataClassificationTag: dataClassificationTagContext(app),
        onboardingRepository: onboardingRepositoryContext(app),
        cost,
        releaseApproval,
        changeProposals,
        description: `Agent Factory Portal (${environment}): sign-in, read-only API and web hosting.`,
      });
      applyTags(stack, environment);
      return true;
    }
    case "agent-factory-portal-fleet-reader": {
      const environment = requireEnvironment(app, stage);
      const cellAccount = requireAccount(app, "agenticai/portalCellAccountId", stage);
      const platformAccount = requireAccount(app, "agenticai/portalAccountId", stage);
      const externalId = context(app, "agenticai/portalExternalId");
      if (typeof externalId !== "string") {
        throw new Error(
          "agent-factory-portal-fleet-reader stage requires context 'agenticai/portalExternalId'.",
        );
      }
      const logGroups = listContext(app, "agenticai/portalSpansLogGroupNames");
      // Two opt-ins of the cell, each a managed policy of its own on the reader role. Off unless
      // the cell says true: the portal then asks this account for neither.
      const postureReads = switchContext(app, "agenticai/portalPostureReads");
      const dataAccessReads = switchContext(app, "agenticai/portalDataAccessReads");
      // A third opt-in of the cell, which adds principals and no read: the portal's two
      // proposal functions may then assume the reader.
      const proposalChecks = switchContext(app, "agenticai/portalProposalChecks");
      const roleNamePatterns = optionalList(app, "agenticai/portalRuntimeRoleNamePatterns");
      if (roleNamePatterns !== undefined && !dataAccessReads) {
        throw new Error(
          "Context 'agenticai/portalRuntimeRoleNamePatterns' narrows the data-access reads and needs 'agenticai/portalDataAccessReads=true'.",
        );
      }
      const stack = new AgentFactoryPortalFleetReaderStack(
        app,
        portalFleetReaderStackName(environment),
        {
          env: { account: cellAccount, region: deploymentRegion },
          environment,
          platformAccountId: platformAccount,
          externalId,
          spansLogGroupNames: logGroups.length > 0 ? logGroups : undefined,
          postureReads,
          dataAccessReads,
          runtimeRoleNamePatterns: roleNamePatterns,
          proposalChecks,
          description: `Agent Factory Portal (${environment}) read-only fleet reader role.`,
        },
      );
      applyTags(stack, environment);
      return true;
    }
    case "agent-factory-portal-containment": {
      const environment = requireEnvironment(app, stage);
      const cellAccount = requireAccount(app, "agenticai/portalCellAccountId", stage);
      const platformAccount = requireAccount(app, "agenticai/portalAccountId", stage);
      const externalId = context(app, "agenticai/portalExternalId");
      if (typeof externalId !== "string") {
        throw new Error("agent-factory-portal-containment stage requires context 'agenticai/portalExternalId'.");
      }
      const containmentLogGroups = listContext(app, "agenticai/portalSpansLogGroupNames");
      const containmentSpans = context(app, "agenticai/portalContainmentSpans");
      if (containmentSpans !== undefined && containmentSpans !== "true" && containmentSpans !== "false") {
        throw new Error("Context 'agenticai/portalContainmentSpans' must be true or false.");
      }
      const stack = new AgentFactoryPortalContainmentStack(
        app,
        `AgenticAI-AgentFactoryPortal-Containment-${environment}`,
        {
          env: { account: cellAccount, region: deploymentRegion },
          environment,
          platformAccountId: platformAccount,
          externalId,
          spanSessionDiscovery: containmentSpans === "true",
          spansLogGroupNames: containmentLogGroups.length > 0 ? containmentLogGroups : undefined,
          description: `Agent Factory Portal (${environment}) containment authority for this cell.`,
        },
      );
      for (const [key, value] of Object.entries(portalTags(environment))) Tags.of(stack).add(key, value);
      return true;
    }
    case "agent-factory-portal-external-reader": {
      const environment = requireEnvironment(app, stage);
      const account = requireAccount(app, "agenticai/portalCellAccountId", stage);
      const trusted = requireAccount(app, "agenticai/externalReaderTrustedAccountId", stage);
      const externalId = context(app, "agenticai/externalReaderExternalId");
      if (typeof externalId !== "string") {
        throw new Error(
          "agent-factory-portal-external-reader stage requires context 'agenticai/externalReaderExternalId'.",
        );
      }
      const principal = context(app, "agenticai/externalReaderTrustedPrincipalArn");
      const stack = new AgentFactoryPortalExternalReaderStack(
        app,
        `AgenticAI-AgentFactoryPortal-ExternalReader-${environment}`,
        {
          env: { account, region: deploymentRegion },
          environment,
          trustedAccountId: trusted,
          trustedPrincipalArn: typeof principal === "string" ? principal : undefined,
          externalId,
          sourceIpv4Cidrs: optionalList(app, "agenticai/externalReaderSourceCidrs"),
          description: `Agent Factory Portal (${environment}) read-only inventory role for an external governance tool.`,
        },
      );
      for (const [key, value] of Object.entries(portalTags(environment))) Tags.of(stack).add(key, value);
      return true;
    }
    case "agent-factory-portal-cost-reader": {
      // An account grants the portal's cost collector its billing reads. The same four values
      // as the fleet reader stage: the account, the Platform account and the cell's external id.
      const environment = requireEnvironment(app, stage);
      const cellAccount = requireAccount(app, "agenticai/portalCellAccountId", stage);
      const platformAccount = requireAccount(app, "agenticai/portalAccountId", stage);
      const externalId = context(app, "agenticai/portalExternalId");
      if (typeof externalId !== "string") {
        throw new Error("agent-factory-portal-cost-reader stage requires context 'agenticai/portalExternalId'.");
      }
      const stack = new AgentFactoryPortalCostReaderStack(app, portalCostReaderStackName(environment), {
        env: { account: cellAccount, region: deploymentRegion },
        environment,
        platformAccountId: platformAccount,
        externalId,
        description: `Agent Factory Portal (${environment}) cost reader role for the portal's scheduled cost collector.`,
      });
      for (const [key, value] of Object.entries(portalTags(environment))) Tags.of(stack).add(key, value);
      return true;
    }
    case "agent-factory-portal-billing-reader": {
      // Optional, in the management (payer) account: which cost allocation tags are active.
      const environment = requireEnvironment(app, stage);
      const billingAccount = requireAccount(app, "agenticai/portalBillingAccountId", stage);
      const platformAccount = requireAccount(app, "agenticai/portalAccountId", stage);
      const externalId = context(app, "agenticai/portalBillingExternalId");
      if (typeof externalId !== "string") {
        throw new Error(
          "agent-factory-portal-billing-reader stage requires context 'agenticai/portalBillingExternalId'.",
        );
      }
      const stack = new AgentFactoryPortalBillingReaderStack(app, portalBillingReaderStackName(environment), {
        env: { account: billingAccount, region: deploymentRegion },
        environment,
        platformAccountId: platformAccount,
        externalId,
        description: `Agent Factory Portal (${environment}) billing tag reader role: which cost allocation tags are active.`,
      });
      for (const [key, value] of Object.entries(portalTags(environment))) Tags.of(stack).add(key, value);
      return true;
    }
    default:
      return false;
  }
}
