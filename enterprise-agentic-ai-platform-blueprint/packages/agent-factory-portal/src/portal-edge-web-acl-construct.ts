/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Aws, RemovalPolicy, Stack } from "aws-cdk-lib";
import { Effect, PolicyStatement, ServicePrincipal } from "aws-cdk-lib/aws-iam";
import { IKey } from "aws-cdk-lib/aws-kms";
import { LogGroup, RetentionDays } from "aws-cdk-lib/aws-logs";
import { CfnIPSet, CfnLoggingConfiguration, CfnWebACL } from "aws-cdk-lib/aws-wafv2";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import { PortalEnvironment } from "./naming";
import { PORTAL_CALLER_HEADER, PORTAL_DEFAULT_ROUTE_THROTTLE } from "./portal-api-construct";
import { PORTAL_ORIGIN_VERIFY_HEADER } from "./portal-origin-secret-construct";

/**
 * Prefix of an API path, matched literally (case-sensitive, no text
 * transformation) against the path as the client sent it.
 *
 * The distribution's `/api/*` behaviour is not matched the same way:
 * documented, CloudFront first normalizes the path (it removes dot segments
 * and repeated slashes) and then sends the path as it was sent to the origin.
 * So a path written in a roundabout way can reach the API origin without
 * starting with this prefix. Two things keep that from being a way around
 * the limits: the two per-address rules divide every request between them
 * by this one test, so each request is counted by exactly one of them, and
 * the per-person rule does not look at the path at all.
 */
export const PORTAL_API_PATH_PREFIX = "/api/";

/** API requests per window from one signed-in person before the web ACL answers 429. */
export const PORTAL_API_CALLER_RATE_LIMIT = 300;
/** API requests per window from one source address before the web ACL answers 429. */
export const PORTAL_API_SOURCE_RATE_LIMIT = 900;
/** The window the two API limits count over, in seconds. */
export const PORTAL_API_RATE_WINDOW_SECONDS = 60;
/** The smallest limit a rate-based rule accepts. */
export const PORTAL_API_RATE_LIMIT_MINIMUM = 10;

/** Key and text of the answer to a caller over an API limit. The web application shows `detail`. */
export const PORTAL_RATE_LIMITED_BODY_KEY = "rate-limited";
export const PORTAL_RATE_LIMITED_BODY = '{"detail":"Too many requests. Wait a minute and try again."}';

/**
 * Checks the two API limits. Refuses a limit that is not a whole number of at
 * least 10, a caller limit above the source limit (the caller rule would then
 * never be the one that acts), and a source limit that lets one address use
 * the whole shared read budget of the API.
 */
export function assertPortalApiRateLimits(callerLimit: number, sourceLimit: number): void {
  for (const [name, value] of [
    ["caller", callerLimit],
    ["source", sourceLimit],
  ] as const) {
    if (!Number.isInteger(value) || value < PORTAL_API_RATE_LIMIT_MINIMUM) {
      throw new Error(
        `Portal web ACL: the API ${name} rate limit must be a whole number of ${PORTAL_API_RATE_LIMIT_MINIMUM} or more (requests per ${PORTAL_API_RATE_WINDOW_SECONDS} seconds).`,
      );
    }
  }
  if (callerLimit > sourceLimit) {
    throw new Error(
      `Portal web ACL: the API caller rate limit (${callerLimit}) must not be above the API source rate limit (${sourceLimit}).`,
    );
  }
  const readBudget = PORTAL_DEFAULT_ROUTE_THROTTLE.rateLimit * PORTAL_API_RATE_WINDOW_SECONDS;
  if (sourceLimit >= readBudget) {
    throw new Error(
      `Portal web ACL: the API source rate limit (${sourceLimit} per ${PORTAL_API_RATE_WINDOW_SECONDS} seconds) must stay below the API's shared read budget ` +
        `(${PORTAL_DEFAULT_ROUTE_THROTTLE.rateLimit} per second, ${readBudget} per ${PORTAL_API_RATE_WINDOW_SECONDS} seconds), or one address could use all of it.`,
    );
  }
}

export interface PortalEdgeWebAclProps {
  readonly environment: PortalEnvironment;
  /**
   * IPv4 CIDR ranges allowed to reach the portal. When set, every other source
   * is blocked. When empty the portal is reachable from any address and relies
   * on sign-in, the managed rule groups and the rate limit.
   */
  readonly allowedIpv4Cidrs: readonly string[];
  /** IPv6 CIDR ranges allowed to reach the portal. */
  readonly allowedIpv6Cidrs?: readonly string[];
  /** Requests for the web application (every path outside `/api/`) per five minutes from one address before it is blocked. */
  readonly rateLimit?: number;
  /** API requests per 60 seconds from one signed-in person (the `x-portal-caller` header). Default 300. */
  readonly apiCallerRateLimit?: number;
  /** API requests per 60 seconds from one source address. Default 900. */
  readonly apiSourceRateLimit?: number;
  /** Operator-provisioned key (us-east-1) for the web ACL log group. */
  readonly logsKey?: IKey;
}

const CIDR_V4 = /^(\d{1,3}\.){3}\d{1,3}\/(\d|[12]\d|3[0-2])$/;
const CIDR_V6 = /^[0-9a-fA-F:]+\/(\d|[1-9]\d|1[01]\d|12[0-8])$/;

/**
 * Web ACL for the portal's Amazon CloudFront distribution. CloudFront-scope
 * web ACLs exist only in us-east-1, so this construct lives in its own stack.
 *
 * The distribution serves the web application and, under `/api/`, the portal
 * API, so the allow list and the managed rule groups cover both. API requests
 * are limited twice: per signed-in person and per source address.
 *
 * The person is the value of the `x-portal-caller` header. AWS WAF evaluates
 * a request before any CloudFront function, so no edge code can derive a key
 * for it, and a key on the Authorization header would be one count per token,
 * which a signed-in person can mint at will. The caller header is stable per
 * person, and a request is served only when it carries the right one: the
 * API's authorizer refuses a request whose header is not the token's subject
 * before a route budget is touched. A request without the header is left out
 * of the per-person rule, is counted by the per-address rule, and is
 * answered 401 at the API.
 *
 * The per-person rule comes before the per-address rule. A rule counts the
 * requests it evaluates, and a blocked request is evaluated by no later
 * rule. In this order the requests of a person over the limit stop at the
 * per-person rule and no longer count against the address, so the other
 * people behind that address keep being served. The other way round, one
 * person's flood would use up the address's limit for everyone behind it.
 *
 * What the limits do not do:
 *   - AWS WAF rechecks rates at intervals, so a flood passes for some
 *     seconds before it is blocked. For that time the API's route budgets
 *     and the functions' reserved concurrency are the bound.
 *   - The web ACL cannot check the caller header; only the API can. A
 *     request that names another person counts against that person, whether
 *     or not it carries a token. Someone who can reach the distribution and
 *     knows a person's subject id can therefore keep that person over the
 *     limit for as long as they keep sending. The allow list stands before
 *     this rule, and the web ACL log names the address.
 */
export class PortalEdgeWebAcl extends Construct {
  readonly webAcl: CfnWebACL;

  constructor(scope: Construct, id: string, props: PortalEdgeWebAclProps) {
    super(scope, id);
    const v4 = [...props.allowedIpv4Cidrs];
    const v6 = [...(props.allowedIpv6Cidrs ?? [])];
    for (const cidr of v4) {
      if (!CIDR_V4.test(cidr)) throw new Error(`Portal web ACL: '${cidr}' is not an IPv4 CIDR.`);
    }
    for (const cidr of v6) {
      if (!CIDR_V6.test(cidr)) throw new Error(`Portal web ACL: '${cidr}' is not an IPv6 CIDR.`);
    }
    const apiCallerRateLimit = props.apiCallerRateLimit ?? PORTAL_API_CALLER_RATE_LIMIT;
    const apiSourceRateLimit = props.apiSourceRateLimit ?? PORTAL_API_SOURCE_RATE_LIMIT;
    assertPortalApiRateLimits(apiCallerRateLimit, apiSourceRateLimit);
    const restricted = v4.length + v6.length > 0;
    const metric = (name: string) => ({
      cloudWatchMetricsEnabled: true,
      sampledRequestsEnabled: true,
      metricName: `agenticai-portal-${props.environment}-${name}`,
    });

    const rules: CfnWebACL.RuleProperty[] = [];
    let priority = 0;
    if (restricted) {
      const statements: CfnWebACL.StatementProperty[] = [];
      if (v4.length > 0) {
        const set = new CfnIPSet(this, "AllowedIpv4", {
          name: `agenticai-portal-${props.environment}-ipv4`,
          scope: "CLOUDFRONT",
          ipAddressVersion: "IPV4",
          addresses: v4,
          description: "Sources allowed to reach the Agent Factory Portal, IPv4",
        });
        statements.push({ ipSetReferenceStatement: { arn: set.attrArn } });
      }
      if (v6.length > 0) {
        const set = new CfnIPSet(this, "AllowedIpv6", {
          name: `agenticai-portal-${props.environment}-ipv6`,
          scope: "CLOUDFRONT",
          ipAddressVersion: "IPV6",
          addresses: v6,
          description: "Sources allowed to reach the Agent Factory Portal, IPv6",
        });
        statements.push({ ipSetReferenceStatement: { arn: set.attrArn } });
      }
      const allowed: CfnWebACL.StatementProperty =
        statements.length === 1 ? statements[0] : { orStatement: { statements } };
      rules.push({
        name: "BlockSourcesOutsideAllowList",
        priority: priority++,
        action: { block: {} },
        statement: { notStatement: { statement: allowed } },
        visibilityConfig: metric("outside-allow-list"),
      });
    }
    const apiPath: CfnWebACL.StatementProperty = {
      byteMatchStatement: {
        fieldToMatch: { uriPath: {} },
        positionalConstraint: "STARTS_WITH",
        searchString: PORTAL_API_PATH_PREFIX,
        textTransformations: [{ priority: 0, type: "NONE" }],
      },
    };
    // 429 with a body the web application shows, instead of the 403 block page.
    const rateLimited: CfnWebACL.RuleActionProperty = {
      block: {
        customResponse: {
          responseCode: 429,
          customResponseBodyKey: PORTAL_RATE_LIMITED_BODY_KEY,
          responseHeaders: [{ name: "retry-after", value: String(PORTAL_API_RATE_WINDOW_SECONDS) }],
        },
      },
    };
    // Per person, before per address (see the class comment for the order).
    // No path in its scope: the web application sends the caller header to
    // the API only, and a request is counted for the person it names however
    // its path is written. A request without the header is not counted here.
    rules.push({
      name: "ApiRateLimitPerCaller",
      priority: priority++,
      action: rateLimited,
      statement: {
        rateBasedStatement: {
          limit: apiCallerRateLimit,
          aggregateKeyType: "CUSTOM_KEYS",
          // The value as it was sent: the authorizer serves a request only
          // when this header is the token's subject, so one person is one key.
          customKeys: [
            { header: { name: PORTAL_CALLER_HEADER, textTransformations: [{ priority: 0, type: "NONE" }] } },
          ],
          evaluationWindowSec: PORTAL_API_RATE_WINDOW_SECONDS,
        },
      },
      visibilityConfig: metric("api-rate-limit-caller"),
    });
    rules.push({
      name: "ApiRateLimitPerSource",
      priority: priority++,
      action: rateLimited,
      statement: {
        rateBasedStatement: {
          limit: apiSourceRateLimit,
          aggregateKeyType: "IP",
          evaluationWindowSec: PORTAL_API_RATE_WINDOW_SECONDS,
          scopeDownStatement: apiPath,
        },
      },
      visibilityConfig: metric("api-rate-limit-source"),
    });
    // The web application: everything that is not an API path. This rule and
    // the one before divide the requests by the same test, so every request
    // that reaches them is counted for its address by exactly one of the two.
    rules.push({
      name: "RateLimitPerSource",
      priority: priority++,
      action: { block: {} },
      statement: {
        rateBasedStatement: {
          limit: props.rateLimit ?? 1000,
          aggregateKeyType: "IP",
          scopeDownStatement: { notStatement: { statement: apiPath } },
        },
      },
      visibilityConfig: metric("rate-limit"),
    });
    for (const group of [
      "AWSManagedRulesAmazonIpReputationList",
      "AWSManagedRulesCommonRuleSet",
      "AWSManagedRulesKnownBadInputsRuleSet",
    ]) {
      rules.push({
        name: group,
        priority: priority++,
        overrideAction: { none: {} },
        statement: {
          managedRuleGroupStatement: {
            vendorName: "AWS",
            name: group,
            // A registration body can be larger than the 8 KB this rule
            // allows. Such a request is counted in the metrics, not blocked.
            // Amazon API Gateway accepts a payload of up to 10 MB and the
            // function validates what it is given.
            ...(group === "AWSManagedRulesCommonRuleSet"
              ? { ruleActionOverrides: [{ name: "SizeRestrictions_BODY", actionToUse: { count: {} } }] }
              : {}),
          },
        },
        visibilityConfig: metric(group.replace("AWSManagedRules", "").toLowerCase()),
      });
    }

    this.webAcl = new CfnWebACL(this, "WebAcl", {
      // Named so that the residue inventory can recognise it.
      name: `agenticai-portal-${props.environment}`,
      scope: "CLOUDFRONT",
      description: `Agent Factory Portal ${props.environment} edge protection`,
      defaultAction: { allow: {} },
      customResponseBodies: {
        [PORTAL_RATE_LIMITED_BODY_KEY]: { contentType: "APPLICATION_JSON", content: PORTAL_RATE_LIMITED_BODY },
      },
      rules,
      visibilityConfig: metric("web-acl"),
    });

    // Web ACL logs. AWS WAF requires the log group name to start with
    // `aws-waf-logs-`.
    const stack = Stack.of(this);
    const logGroup = new LogGroup(this, "Logs", {
      logGroupName: `aws-waf-logs-agenticai-portal-${props.environment}`,
      retention: RetentionDays.ONE_YEAR,
      removalPolicy: RemovalPolicy.DESTROY,
      encryptionKey: props.logsKey,
    });
    logGroup.addToResourcePolicy(
      new PolicyStatement({
        sid: "AllowWafLogDelivery",
        effect: Effect.ALLOW,
        principals: [new ServicePrincipal("delivery.logs.amazonaws.com")],
        actions: ["logs:CreateLogStream", "logs:PutLogEvents"],
        resources: [`${logGroup.logGroupArn}:*`],
        conditions: {
          StringEquals: { "aws:SourceAccount": stack.account },
          ArnLike: { "aws:SourceArn": `arn:${Aws.PARTITION}:logs:${stack.region}:${stack.account}:*` },
        },
      }),
    );
    const logging = new CfnLoggingConfiguration(this, "Logging", {
      resourceArn: this.webAcl.attrArn,
      logDestinationConfigs: [
        `arn:${Aws.PARTITION}:logs:${stack.region}:${stack.account}:log-group:${logGroup.logGroupName}`,
      ],
      redactedFields: [
        { singleHeader: { Name: "authorization" } },
        { singleHeader: { Name: "cookie" } },
        // CloudFront adds this header after the web ACL has seen the request, so a
        // viewer has no reason to send it. If one does, its value is not kept:
        // it could be the origin secret.
        { singleHeader: { Name: PORTAL_ORIGIN_VERIFY_HEADER } },
      ],
    });
    logging.node.addDependency(logGroup);
    if (!props.logsKey) {
      NagSuppressions.addResourceSuppressions(
        logGroup,
        [
          {
            id: "NIST.800.53.R5-CloudWatchLogGroupEncrypted",
            reason:
              "SEC-046: CloudWatch Logs encrypts log data at rest by default. A customer managed key is supplied by operators through agenticai/portalEdgeLogsKeyArn; the edge stack does not create or tag keys.",
          },
        ],
        true,
      );
    }
  }
}
