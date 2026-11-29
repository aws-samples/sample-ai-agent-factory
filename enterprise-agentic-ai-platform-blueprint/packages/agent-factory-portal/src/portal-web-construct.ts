/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Duration, RemovalPolicy, Stack } from "aws-cdk-lib";
import {
  AllowedMethods,
  CachePolicy,
  Distribution,
  ErrorResponse,
  Function as CloudFrontFunction,
  FunctionCode,
  FunctionEventType,
  FunctionRuntime,
  HeadersFrameOption,
  HeadersReferrerPolicy,
  HttpVersion,
  OriginProtocolPolicy,
  OriginRequestPolicy,
  OriginSslPolicy,
  PriceClass,
  ResponseHeadersPolicy,
  ViewerProtocolPolicy,
} from "aws-cdk-lib/aws-cloudfront";
import { HttpOrigin, S3BucketOrigin } from "aws-cdk-lib/aws-cloudfront-origins";
import {
  BlockPublicAccess,
  Bucket,
  BucketEncryption,
  ObjectOwnership,
} from "aws-cdk-lib/aws-s3";
import { LogGroup, RetentionDays } from "aws-cdk-lib/aws-logs";
import { BucketDeployment, ISource, Source } from "aws-cdk-lib/aws-s3-deployment";
import { ISecret } from "aws-cdk-lib/aws-secretsmanager";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import { PortalEnvironment } from "./naming";
import { PORTAL_ORIGIN_VERIFY_HEADER } from "./portal-origin-secret-construct";

/** The path pattern of the distribution's API behaviour. The edge web ACL matches the same prefix. */
export const PORTAL_API_PATH_PATTERN = "/api/*";

/** The path the web application calls the API on, on its own origin. */
export const PORTAL_API_BASE_PATH = "/api/v1";

/**
 * The status codes CloudFront keeps when an origin answers with them, and
 * lets a distribution set the error caching time for (documented: 404, 414
 * and the 5xx codes always, 400, 403 and 405 when the origin sends a
 * Cache-Control header). Each gets a caching time of zero and nothing else
 * (no page, no other status code), so that an error answered to one person
 * is never kept and served to the next, and a web ACL block stays the 403 it
 * is.
 *
 * Documented as well: with the managed CachingDisabled policy, which the API
 * behaviour uses, CloudFront does not keep an error at all. These entries
 * keep that true whatever cache policy the behaviour is given later. They
 * are settings of the whole distribution, so an error of the web
 * application's bucket (a file that is not there) is no longer kept for
 * CloudFront's default of 10 seconds either.
 */
export const PORTAL_UNCACHED_ERROR_CODES: readonly number[] = [400, 403, 404, 405, 414, 500, 501, 502, 503, 504];

/**
 * The repository that receives onboarding descriptors, as the web application
 * reads it from `config.json` (`onboardingRepository`).
 *
 * The portal holds no credential for it and never calls it. The values only
 * build a link to the repository host's own new-file page, with the
 * descriptor filled in, which a person opens signed in as themselves and
 * turns into a pull request there. Without it the onboarding page offers the
 * descriptor as a download only.
 */
export interface PortalOnboardingRepository {
  /** The one host whose new-file page the web application can address. */
  readonly provider: "github";
  /** The repository's page, `https://<host>/<owner>/<repository>`. */
  readonly webUrl: string;
  /** The branch the new-file page starts from. */
  readonly branch: string;
  /** Path of a descriptor in the repository. `{agentId}` must be in it, `{tenantId}` may be. */
  readonly pathTemplate: string;
}

export const PORTAL_ONBOARDING_BRANCH_DEFAULT = "main";
export const PORTAL_ONBOARDING_PATH_TEMPLATE_DEFAULT = "onboarding/{tenantId}/{agentId}.json";
/** The web application's own rules for the two (`web/src/config/runtimeConfig.ts`); keep them alike. */
export const PORTAL_ONBOARDING_BRANCH_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$/;
export const PORTAL_ONBOARDING_PATH_TEMPLATE_PATTERN = /^[A-Za-z0-9._{}-]+(\/[A-Za-z0-9._{}-]+)*$/;
/** The address of a repository page and nothing more: a host, an owner and a repository. */
const ONBOARDING_WEB_URL = /^https:\/\/[A-Za-z0-9.-]+(:[0-9]{1,5})?\/[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/;
const ONBOARDING_REPOSITORY_KEYS = ["provider", "webUrl", "branch", "pathTemplate"];

/**
 * The onboarding repository of a deployment, checked and with its defaults
 * filled in. Throws, naming every problem, on a block the web application
 * would not use.
 *
 * The web application does not stop for a block it cannot use: it starts
 * without the link and says why on the onboarding page. So a wrong block
 * would deploy cleanly and the link would quietly not be there. Synthesis
 * applies the web application's rules, and is stricter in two places: a key
 * it does not know is refused (a misspelt `branch` would otherwise fall back
 * to the default), and the address holds nothing but the host, the owner and
 * the repository.
 */
export function resolvePortalOnboardingRepository(raw: unknown): PortalOnboardingRepository {
  const fail = (problems: string[]): never => {
    throw new Error(`Portal onboarding repository: ${problems.join(" ")}`);
  };
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    return fail(["it must be an object with provider and webUrl, and optionally branch and pathTemplate."]);
  }
  const block = raw as Record<string, unknown>;
  const problems: string[] = [];
  for (const key of Object.keys(block)) {
    if (!ONBOARDING_REPOSITORY_KEYS.includes(key)) {
      problems.push(`'${key}' is not one of its keys (${ONBOARDING_REPOSITORY_KEYS.join(", ")}).`);
    }
  }
  if (block.provider !== "github") problems.push('provider must be "github".');

  let webUrl = "";
  const address = typeof block.webUrl === "string" ? block.webUrl.trim() : "";
  if (address === "" || address.includes("<") || address.includes(">")) {
    problems.push("webUrl is missing or still a placeholder.");
  } else {
    webUrl = address.replace(/\/+$/, "");
    let url: URL | undefined;
    try {
      url = new URL(webUrl);
    } catch {
      url = undefined;
    }
    if (!url || url.protocol !== "https:" || url.username || url.password || url.search || url.hash) {
      problems.push("webUrl must be an https URL without credentials, query or fragment.");
    } else if (
      url.pathname.split("/").filter(Boolean).length !== 2 ||
      url.pathname.endsWith(".git") ||
      !ONBOARDING_WEB_URL.test(webUrl)
    ) {
      problems.push("webUrl must be the address of the repository page, as https://<host>/<owner>/<repository>.");
    }
  }

  let branch = PORTAL_ONBOARDING_BRANCH_DEFAULT;
  if (block.branch !== undefined && block.branch !== null) {
    const value = typeof block.branch === "string" ? block.branch.trim() : "";
    if (
      PORTAL_ONBOARDING_BRANCH_PATTERN.test(value) &&
      !value.includes("..") &&
      !value.includes("//") &&
      !value.endsWith("/")
    ) {
      branch = value;
    } else {
      problems.push('branch must be a branch name of letters, digits, ".", "_", "-" and "/".');
    }
  }

  let pathTemplate = PORTAL_ONBOARDING_PATH_TEMPLATE_DEFAULT;
  if (block.pathTemplate !== undefined && block.pathTemplate !== null) {
    const value = typeof block.pathTemplate === "string" ? block.pathTemplate.trim() : "";
    const names = [...value.matchAll(/\{([^}]*)\}/g)].map((match) => match[1]);
    const usable =
      PORTAL_ONBOARDING_PATH_TEMPLATE_PATTERN.test(value) &&
      !value.split("/").some((part) => part === "." || part === "..") &&
      !/[{}]/.test(value.replace(/\{[^}]*\}/g, "")) &&
      names.every((name) => name === "tenantId" || name === "agentId") &&
      names.includes("agentId");
    if (usable) {
      pathTemplate = value;
    } else {
      problems.push(
        'pathTemplate must be a relative path that contains {agentId}, and may contain {tenantId}, for example "onboarding/{tenantId}/{agentId}.json".',
      );
    }
  }

  if (problems.length > 0) return fail(problems);
  return { provider: "github", webUrl, branch, pathTemplate };
}

export interface PortalWebApiOrigin {
  /** Host name of the HTTP API's own endpoint (`PortalApi.originDomainName`). */
  readonly apiDomainName: string;
  /** The origin secret generation CloudFront sends (`PortalOriginSecrets.current`). */
  readonly originSecret: ISecret;
}

export interface PortalWebHostingProps {
  readonly environment: PortalEnvironment;
  /** ARN of the CloudFront-scope web ACL (us-east-1) from the edge stage. */
  readonly webAclArn: string;
  /** Retain the content and log buckets on stack deletion. */
  readonly retainBuckets?: boolean;
}

/**
 * Private Amazon S3 origin behind an Amazon CloudFront distribution with
 * origin access control, a strict response-headers policy and the edge web
 * ACL. The distribution is created first so that sign-in and the API can name
 * its origin; the API is attached as a second origin with
 * {@link PortalWebHosting.attachApi}, and content and `config.json` are
 * published afterwards with {@link PortalWebHosting.publish}.
 */
export class PortalWebHosting extends Construct {
  readonly bucket: Bucket;
  readonly logBucket: Bucket;
  readonly distribution: Distribution;
  /** `https://<distribution domain>` */
  readonly origin: string;
  private readonly securityHeaders: ResponseHeadersPolicy;
  private apiAttached = false;

  constructor(scope: Construct, id: string, props: PortalWebHostingProps) {
    super(scope, id);
    if (!/^arn:aws[\w-]*:wafv2:us-east-1:\d{12}:global\/webacl\/.+/.test(props.webAclArn)) {
      throw new Error(
        "Portal web hosting: webAclArn must be a CloudFront-scope (us-east-1, global) web ACL ARN.",
      );
    }
    const retain = props.retainBuckets ?? props.environment === "prod";
    const removalPolicy = retain ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY;

    this.logBucket = new Bucket(this, "AccessLogs", {
      encryption: BucketEncryption.S3_MANAGED,
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      versioned: true,
      // CloudFront standard logging delivers through the bucket ACL.
      objectOwnership: ObjectOwnership.BUCKET_OWNER_PREFERRED,
      lifecycleRules: [{ expiration: Duration.days(365) }],
      removalPolicy,
      autoDeleteObjects: !retain,
    });
    this.bucket = new Bucket(this, "Content", {
      encryption: BucketEncryption.S3_MANAGED,
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      versioned: true,
      serverAccessLogsBucket: this.logBucket,
      serverAccessLogsPrefix: "s3/",
      removalPolicy,
      autoDeleteObjects: !retain,
    });

    const headers = new ResponseHeadersPolicy(this, "SecurityHeaders", {
      comment: `Agent Factory Portal (${props.environment}) security headers`,
      securityHeadersBehavior: {
        strictTransportSecurity: {
          accessControlMaxAge: Duration.days(365),
          includeSubdomains: true,
          override: true,
        },
        contentTypeOptions: { override: true },
        frameOptions: { frameOption: HeadersFrameOption.DENY, override: true },
        referrerPolicy: {
          referrerPolicy: HeadersReferrerPolicy.STRICT_ORIGIN_WHEN_CROSS_ORIGIN,
          override: true,
        },
        contentSecurityPolicy: {
          // connect-src is https: because the identity provider is another
          // origin whose host name is a deployment value.
          contentSecurityPolicy:
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self' https:; frame-ancestors 'none'; base-uri 'self'; form-action 'self' https:; object-src 'none'",
          override: true,
        },
      },
    });

    this.securityHeaders = headers;

    // Client-side routes (paths with no file extension) resolve to the
    // application shell. This is done at the viewer request, not with custom
    // error responses: an error response would also replace a web ACL block
    // (403) with the shell.
    const spaRewrite = new CloudFrontFunction(this, "SpaRewrite", {
      comment: `Agent Factory Portal ${props.environment}: route extension-less paths to the application shell`,
      runtime: FunctionRuntime.JS_2_0,
      code: FunctionCode.fromInline(
        [
          "function handler(event) {",
          "  var request = event.request;",
          "  var last = request.uri.substring(request.uri.lastIndexOf('/') + 1);",
          "  if (last.indexOf('.') === -1) { request.uri = '/index.html'; }",
          "  return request;",
          "}",
        ].join("\n"),
      ),
    });

    const errorResponses: ErrorResponse[] = PORTAL_UNCACHED_ERROR_CODES.map((httpStatus) => ({
      httpStatus,
      ttl: Duration.seconds(0),
    }));
    this.distribution = new Distribution(this, "Distribution", {
      errorResponses,
      comment: `Agent Factory Portal (${props.environment})`,
      defaultRootObject: "index.html",
      httpVersion: HttpVersion.HTTP2_AND_3,
      priceClass: PriceClass.PRICE_CLASS_100,
      webAclId: props.webAclArn,
      enableLogging: true,
      logBucket: this.logBucket,
      logFilePrefix: "cloudfront/",
      defaultBehavior: {
        origin: S3BucketOrigin.withOriginAccessControl(this.bucket),
        viewerProtocolPolicy: ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        allowedMethods: AllowedMethods.ALLOW_GET_HEAD,
        cachePolicy: CachePolicy.CACHING_OPTIMIZED,
        responseHeadersPolicy: headers,
        compress: true,
        functionAssociations: [
          { function: spaRewrite, eventType: FunctionEventType.VIEWER_REQUEST },
        ],
      },
    });
    this.origin = `https://${this.distribution.distributionDomainName}`;

    NagSuppressions.addResourceSuppressions(
      this.logBucket,
      [
        {
          id: "AwsSolutions-S1",
          reason: "SEC-041: this is the access-log destination bucket; logging it to itself would recurse.",
        },
        {
          id: "NIST.800.53.R5-S3BucketLoggingEnabled",
          reason: "SEC-041: this is the access-log destination bucket; logging it to itself would recurse.",
        },
        {
          id: "NIST.800.53.R5-S3DefaultEncryptionKMS",
          reason:
            "SEC-003: Amazon CloudFront standard logging and Amazon S3 server access logging deliver only to buckets encrypted with Amazon S3 managed keys.",
        },
        { id: "NIST.800.53.R5-S3BucketReplicationEnabled", reason: "SEC-002: CRR deferred to v2." },
      ],
      true,
    );
    NagSuppressions.addResourceSuppressions(
      this.bucket,
      [
        {
          id: "NIST.800.53.R5-S3DefaultEncryptionKMS",
          reason:
            "SEC-047: the bucket holds only the public static web bundle and a non-secret config.json, both reproducible from source; Amazon S3 managed encryption is sufficient.",
        },
        {
          id: "NIST.800.53.R5-S3BucketReplicationEnabled",
          reason: "SEC-002: content is reproducible from source by redeploying; CRR deferred to v2.",
        },
      ],
      true,
    );
    NagSuppressions.addResourceSuppressions(
      this.distribution,
      [
        {
          id: "AwsSolutions-CFR1",
          reason:
            "SEC-042: the portal is a workforce application reached from the organization's own networks; source restriction is enforced by the edge web ACL allow list, not by country.",
        },
        {
          id: "AwsSolutions-CFR4",
          reason:
            "SEC-043: the distribution uses the default CloudFront certificate, for which CloudFront fixes the viewer security policy; a deployment that adds its own domain and certificate sets a TLS 1.2 (2021) minimum there.",
        },
      ],
      true,
    );
  }

  /**
   * Put the portal API behind the distribution as a second origin, under
   * `/api/*`, so the edge web ACL stands in front of every API call and the
   * web application calls the API on its own origin.
   *
   * CloudFront adds the origin secret to every request it sends to the API
   * and replaces a header of that name a viewer sent. The value reaches the
   * distribution as a CloudFormation dynamic reference: it stands neither in
   * the template nor in any function's configuration.
   *
   * Nothing is cached, every viewer header except Host is forwarded (so
   * Authorization and the caller header arrive), and no function runs on the
   * behaviour: the rewrite to the application shell must not touch an API
   * path. CloudFront does not compress an answer it does not cache, so the
   * behaviour's compression setting has no effect while caching is off.
   */
  attachApi(api: PortalWebApiOrigin): void {
    if (this.apiAttached) {
      throw new Error("Portal web hosting: the API is already attached.");
    }
    this.apiAttached = true;
    this.distribution.addBehavior(
      PORTAL_API_PATH_PATTERN,
      new HttpOrigin(api.apiDomainName, {
        protocolPolicy: OriginProtocolPolicy.HTTPS_ONLY,
        originSslProtocols: [OriginSslPolicy.TLS_V1_2],
        // The longest a route may take: the read function stops at 29 seconds.
        readTimeout: Duration.seconds(30),
        customHeaders: { [PORTAL_ORIGIN_VERIFY_HEADER]: api.originSecret.secretValue.unsafeUnwrap() },
      }),
      {
        allowedMethods: AllowedMethods.ALLOW_ALL,
        cachePolicy: CachePolicy.CACHING_DISABLED,
        originRequestPolicy: OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
        // A request in clear text is refused, not redirected: it would
        // already have carried the token.
        viewerProtocolPolicy: ViewerProtocolPolicy.HTTPS_ONLY,
        responseHeadersPolicy: this.securityHeaders,
        compress: true,
      },
    );
  }

  /**
   * Publish the built web application and its runtime `config.json`. The
   * deployment invalidates the distribution so a new build is served at once.
   */
  publish(webDistPath: string, config: Record<string, unknown>): BucketDeployment {
    const sources: ISource[] = [
      Source.asset(webDistPath),
      Source.jsonData("config.json", config),
    ];
    // An explicit log group, so the publisher's logs are removed with the
    // stack instead of being left behind as an auto-created group.
    const publishLogs = new LogGroup(this, "PublishLogs", {
      retention: RetentionDays.THREE_MONTHS,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    NagSuppressions.addResourceSuppressions(
      publishLogs,
      [
        {
          id: "NIST.800.53.R5-CloudWatchLogGroupEncrypted",
          reason:
            "SEC-046: CloudWatch Logs encrypts log data at rest by default; these are deployment logs of a public static bundle.",
        },
        {
          id: "NIST.800.53.R5-CloudWatchLogGroupRetentionPeriod",
          reason: "SEC-046: deployment logs are kept three months.",
        },
      ],
      true,
    );
    const deployment = new BucketDeployment(this, "Publish", {
      logGroup: publishLogs,
      sources,
      destinationBucket: this.bucket,
      distribution: this.distribution,
      distributionPaths: ["/index.html", "/config.json"],
      prune: true,
      memoryLimit: 512,
    });
    const stack = Stack.of(this);
    const reasons = [
      {
        id: "AwsSolutions-IAM4",
        reason:
          "SEC-044: the aws-cdk-lib BucketDeployment provider uses AWSLambdaBasicExecutionRole for its own log writes; the construct does not expose the role.",
      },
      {
        id: "AwsSolutions-IAM5",
        reason:
          "SEC-044: the aws-cdk-lib BucketDeployment provider copies the CDK asset objects into the portal content bucket; its object-level wildcards cover those two buckets and the CloudFront invalidation only.",
      },
      { id: "AwsSolutions-L1", reason: "SEC-044: the BucketDeployment provider runtime is fixed by aws-cdk-lib." },
      {
        id: "NIST.800.53.R5-IAMNoInlinePolicy",
        reason: "SEC-044: the BucketDeployment provider role and its inline policy are generated by aws-cdk-lib.",
      },
      {
        id: "NIST.800.53.R5-LambdaConcurrency",
        reason: "SEC-007: the provider runs once per stack deployment, driven by CloudFormation.",
      },
      {
        id: "NIST.800.53.R5-LambdaDLQ",
        reason: "SEC-008: a failed provider run fails the CloudFormation operation, which is the failure signal.",
      },
      {
        id: "NIST.800.53.R5-LambdaInsideVPC",
        reason: "SEC-009: the provider calls Amazon S3 and Amazon CloudFront endpoints only.",
      },
    ];
    for (const child of stack.node.children) {
      if (child.node.id.startsWith("Custom::CDKBucketDeployment")) {
        NagSuppressions.addResourceSuppressions(child, reasons, true);
      }
    }
    NagSuppressions.addResourceSuppressions(deployment, reasons, true);
    return deployment;
  }
}
