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
import {
  PORTAL_CALLER_HEADER,
  PORTAL_DEFAULT_ROUTE_THROTTLE,
  PORTAL_PROFILE_ROUTE_THROTTLE,
  PortalRouteThrottle,
} from "./portal-api-construct";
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
 * Request headers whose value the web ACL replaces with a fixed word in
 * everything it stores or hands on: the bearer token, cookies, and the
 * origin header (CloudFront adds that one after the web ACL has seen the
 * request, so a viewer has no reason to send it; if one does, it could be
 * the origin secret).
 */
export const PORTAL_EDGE_SUBSTITUTED_HEADERS: readonly string[] = ["authorization", "cookie", PORTAL_ORIGIN_VERIFY_HEADER];

/**
 * Request headers whose value the web ACL replaces with a one-way hash of
 * it: the caller key. A hash, so that the log still tells one person's
 * requests from another's and says which key a limit acted on, without
 * holding a value that could be sent to count against that person.
 */
export const PORTAL_EDGE_HASHED_HEADERS: readonly string[] = [PORTAL_CALLER_HEADER];

/**
 * The label the AWS managed core rule set puts on a request whose body is
 * over 8 KB (its rule `SizeRestrictions_BODY`), as AWS documents it. A label
 * is matched as it is written, so the capitals matter.
 */
export const PORTAL_OVERSIZE_BODY_LABEL = "awswaf:managed:aws:core-rule-set:SizeRestrictions_Body";

/** The route budgets {@link assertPortalApiRateLimits} holds the source limit against. */
export interface PortalApiRouteBudgets {
  /** The budget the read routes share. */
  readonly read: PortalRouteThrottle;
  /** The budget of the profile route, which the web ACL limits per address only. */
  readonly profile: PortalRouteThrottle;
}

/**
 * Checks the two API limits. Refuses a limit that is not a whole number of at
 * least 10, a caller limit above the source limit (the caller rule would then
 * never be the one that acts), and a source limit that lets one address use
 * the whole shared read budget of the API or the whole budget of the profile
 * route. The profile route is held against the source limit because that is
 * the only limit of the web ACL it is under: a request for it carries no
 * caller key.
 */
export function assertPortalApiRateLimits(
  callerLimit: number,
  sourceLimit: number,
  budgets: PortalApiRouteBudgets = { read: PORTAL_DEFAULT_ROUTE_THROTTLE, profile: PORTAL_PROFILE_ROUTE_THROTTLE },
): void {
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
  for (const [what, throttle] of [
    ["shared read budget", budgets.read],
    ["budget of the profile route", budgets.profile],
  ] as const) {
    const budget = throttle.rateLimit * PORTAL_API_RATE_WINDOW_SECONDS;
    if (sourceLimit >= budget) {
      throw new Error(
        `Portal web ACL: the API source rate limit (${sourceLimit} per ${PORTAL_API_RATE_WINDOW_SECONDS} seconds) must stay below the API's ${what} ` +
          `(${throttle.rateLimit} per second, ${budget} per ${PORTAL_API_RATE_WINDOW_SECONDS} seconds), or one address could use all of it.`,
      );
    }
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
  /** API requests per 60 seconds from one signed-in person (one value of the `x-portal-caller` header, the person's caller key). Default 300. */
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
 * which a signed-in person can mint at will. The header carries the person's
 * caller key: a keyed hash of the token's subject, which the API's
 * authorizer makes from the origin secret. It is stable per person. A
 * person is given their own by the profile route (`GET /api/v1/users/me`)
 * and by nothing else, and it cannot be worked out from a subject id
 * without the origin secret. A request is served only when it carries the
 * right one: the authorizer refuses, before a route budget is touched, a
 * request whose header is not byte for byte the key of the token's subject.
 * A request without the header is left out of the per-person rule and is
 * counted by the per-address rule. The API answers it 401 on every route
 * but the profile route and the liveness route.
 *
 * The per-person rule comes before the per-address rule. A rule counts the
 * requests it evaluates, and a blocked request is evaluated by no later
 * rule. In this order the requests of a person over the limit stop at the
 * per-person rule and no longer count against the address, so the other
 * people behind that address keep being served. The other way round, one
 * person's flood would use up the address's limit for everyone behind it.
 *
 * What the web ACL keeps of a request. Every API request passes it with a
 * bearer token and a caller key, so it stores no header that is a
 * credential or can be used as one:
 *   - It samples no request, for the web ACL or for any rule. Documented: a
 *     sample holds the headers of up to 100 requests that matched a rule
 *     and 100 more that got the default action, from the last three hours;
 *     it is read with a read-only call (`wafv2:GetSampledRequests`); and
 *     the redaction of the log does not apply to it.
 *   - Data protection of the web ACL replaces the values of
 *     `authorization`, `cookie` and `x-origin-verify` with a fixed word and
 *     the value of `x-portal-caller` with a one-way hash. Documented: it
 *     applies to everything the web ACL hands on, which is its log, a
 *     sample (should sampling ever be turned on again) and what Amazon
 *     Security Lake collects, and neither the sampling switch nor the log
 *     redaction reaches the last of these.
 *   - The log configuration redacts the first three headers once more.
 *
 * What the limits do not do:
 *   - AWS WAF rechecks rates at intervals, so a flood passes for some
 *     seconds before it is blocked. For that time the API's route budgets
 *     and the functions' reserved concurrency are the bound.
 *   - The web ACL cannot check the caller key; only the API can. A request
 *     that carries a person's key counts against that person, whoever sent
 *     it and whether or not it carries a token. What keeps one person from
 *     using up another's limit is that a key is its owner's alone: it is
 *     handed to nobody else, a subject id does not lead to it, and this
 *     stack stores it nowhere. Someone who does come by a person's key
 *     (from that person's browser, or by reading the generation of the
 *     origin secret it was made with and working it out; `PortalOriginSecrets`
 *     says who can read one) can keep that person over the limit for as
 *     long as they keep sending and that person's application keeps using
 *     the key.
 *     A key is not renewed on its own: the profile route hands out a new
 *     one only after the origin secret has been rotated.
 *   - One person can hold more than one key the authorizer accepts: it
 *     accepts a key made with any generation of the origin secret it holds,
 *     and it holds four. Someone who kept the keys they were given before
 *     the last two rotations has three, and for the minute or so of a
 *     rotation a fourth can be accepted as well (`PortalOriginSecrets` says
 *     when). So one person has up to four accepted keys, and with them up
 *     to four times the per-person limit. The per-address limit and the
 *     route budgets still apply to all of it. This is accepted as bounded.
 *   - The profile route is outside the per-person rule, because a request
 *     for it carries no caller key yet. It is counted per address and has a
 *     route budget of its own, above what one address may send. A
 *     signed-in person who sends from two or more addresses can therefore
 *     delay other people's profile read, which happens when they open the
 *     portal. Sessions that are already open keep working.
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
    // The visibility settings of the web ACL and of every rule. No request
    // is sampled anywhere: a sample keeps request headers, the bearer token
    // of an API request among them, where a read-only call returns them (see
    // the class comment). The web ACL log keeps every request, with those
    // headers protected, so nothing is lost for an investigation.
    const metric = (name: string) => ({
      cloudWatchMetricsEnabled: true,
      sampledRequestsEnabled: false,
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
    // No path in its scope: the web application sends the caller key to the
    // API only, and a request is counted for the key it carries however its
    // path is written. A request without the header is not counted here
    // (documented for a header key); the profile read is such a request.
    rules.push({
      name: "ApiRateLimitPerCaller",
      priority: priority++,
      action: rateLimited,
      statement: {
        rateBasedStatement: {
          limit: apiCallerRateLimit,
          aggregateKeyType: "CUSTOM_KEYS",
          // The value as it was sent: the authorizer serves a request only
          // when this header is, byte for byte, a caller key of the token's
          // subject. A person has one key per generation of the origin
          // secret the authorizer holds, so one person is one key, and at
          // most four for someone who kept the keys of earlier rotations.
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
            // allows, so the rule only counts: it puts its label on the
            // request and the evaluation goes on. The rule after this
            // group blocks a labelled request that is not for the API.
            ...(group === "AWSManagedRulesCommonRuleSet"
              ? { ruleActionOverrides: [{ name: "SizeRestrictions_BODY", actionToUse: { count: {} } }] }
              : {}),
          },
        },
        visibilityConfig: metric(group.replace("AWSManagedRules", "").toLowerCase()),
      });
      if (group === "AWSManagedRulesCommonRuleSet") {
        // The body limit of the core rule set, put back for everything that
        // is not an API request. Documented: a rule of a managed group that
        // is set to count still labels the request, the label is there for
        // the rules that run after the group, and a rule that matches the
        // label and not the exempt requests is how one rule of a group is
        // lifted for some requests only. So a body over 8 KB is blocked on
        // every path outside `/api/`, as the managed rule would have done,
        // and passes on an API path, where Amazon API Gateway accepts a
        // payload of up to 10 MB and the function validates what it is
        // given. The path is matched as it was sent, like the two
        // per-address rules: a path written in a roundabout way is not
        // exempt.
        rules.push({
          name: "BlockOversizeBodyOutsideApi",
          priority: priority++,
          action: { block: {} },
          statement: {
            andStatement: {
              statements: [
                { labelMatchStatement: { scope: "LABEL", key: PORTAL_OVERSIZE_BODY_LABEL } },
                { notStatement: { statement: apiPath } },
              ],
            },
          },
          visibilityConfig: metric("oversize-body-outside-api"),
        });
      }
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
      // Applies to everything the web ACL stores or hands on (documented:
      // its log, request samples and what Amazon Security Lake collects),
      // and header names are matched whatever their case (documented). The
      // rule match details and the rate-based rule details are protected
      // as well, which is the default and is said here so that it stays:
      // the per-person rule would otherwise write the caller key it acted
      // on into the log. Documented as a protection of stored request data;
      // that the per-person rule still counts on the value as it was sent
      // is to be confirmed on a deployed web ACL.
      dataProtectionConfig: {
        dataProtections: [
          {
            action: "SUBSTITUTION",
            field: { fieldType: "SINGLE_HEADER", fieldKeys: [...PORTAL_EDGE_SUBSTITUTED_HEADERS] },
            excludeRuleMatchDetails: false,
            excludeRateBasedDetails: false,
          },
          {
            action: "HASH",
            field: { fieldType: "SINGLE_HEADER", fieldKeys: [...PORTAL_EDGE_HASHED_HEADERS] },
            excludeRuleMatchDetails: false,
            excludeRateBasedDetails: false,
          },
        ],
      },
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
      // The headers the web ACL's data protection replaces, redacted once
      // more for the log. This setting acts on the log alone (documented:
      // not on a sample, and not on what Amazon Security Lake collects),
      // which is why it is the second line here and not the first. The
      // caller key is not listed: data protection has already put a hash
      // in its place, and the log keeps the hash.
      redactedFields: PORTAL_EDGE_SUBSTITUTED_HEADERS.map((name) => ({ singleHeader: { Name: name } })),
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
