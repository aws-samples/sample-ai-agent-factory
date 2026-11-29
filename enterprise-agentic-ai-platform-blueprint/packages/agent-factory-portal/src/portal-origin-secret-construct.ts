/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { RemovalPolicy } from "aws-cdk-lib";
import { ISecret, Secret } from "aws-cdk-lib/aws-secretsmanager";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import { PortalEnvironment } from "./naming";

/** The header Amazon CloudFront adds to every request it sends to the portal API. */
export const PORTAL_ORIGIN_VERIFY_HEADER = "x-origin-verify";

/** Highest generation accepted, so a mistyped context value cannot leave years of numbers unused. */
export const PORTAL_ORIGIN_SECRET_MAX_GENERATION = 100000;

export interface PortalOriginSecretsProps {
  readonly environment: PortalEnvironment;
  /**
   * The generation CloudFront sends. A whole number, 1 or more, that is only
   * ever raised, and by one at a time: raising it is the rotation.
   */
  readonly generation: number;
}

/** Name of one generation of the origin secret. */
export function portalOriginSecretName(environment: PortalEnvironment, generation: number): string {
  return `agenticai-portal-${environment}/origin-verify/g${generation}`;
}

/**
 * The value that tells the portal API a request came through the portal's
 * CloudFront distribution, kept as generations of AWS Secrets Manager secrets.
 *
 * For generation N the stack holds the secrets of N-1 (when there is one), N
 * and N+1. CloudFront sends N and the API's authorizer accepts all of them.
 * Raising N by one in a deployment is the rotation: whichever of the
 * distribution and the authorizer function CloudFormation updates first, the
 * header on its way is one the authorizer at work accepts, because the old
 * authorizer already accepts N+1 and the new one still accepts N. The same
 * update creates N+2 and deletes N-1.
 *
 * That holds for a step of one. Synthesis cannot see the generation that is
 * deployed, so it cannot refuse a larger step: raised by two or more, the
 * authorizer at work and the header on its way share no generation until the
 * update is complete, and API requests are refused (403) for that time. The
 * stack's `PortalOriginSecretGeneration` output names the deployed value.
 *
 * The value is not an authentication factor. Whoever reads it gets back to the
 * position of a caller of the API's own endpoint before this existed: a valid
 * token is still required, and the route budgets still apply.
 */
export class PortalOriginSecrets extends Construct {
  /** The generation CloudFront sends. */
  readonly current: ISecret;
  /** Every generation the authorizer accepts, oldest first. */
  readonly accepted: readonly ISecret[];
  readonly generation: number;

  constructor(scope: Construct, id: string, props: PortalOriginSecretsProps) {
    super(scope, id);
    const n = props.generation;
    if (!Number.isInteger(n) || n < 1 || n > PORTAL_ORIGIN_SECRET_MAX_GENERATION) {
      throw new Error(
        `Portal origin secret: the generation must be a whole number from 1 to ${PORTAL_ORIGIN_SECRET_MAX_GENERATION}.`,
      );
    }
    this.generation = n;
    const secrets = new Map<number, Secret>();
    for (const generation of [n - 1, n, n + 1].filter((g) => g > 0)) {
      // The construct id carries the generation and nothing else, so a
      // generation keeps its logical id, and with it its value, from one
      // deployment to the next.
      const secret = new Secret(this, `G${generation}`, {
        secretName: portalOriginSecretName(props.environment, generation),
        description: `Agent Factory Portal (${props.environment}): value CloudFront sends to the portal API, generation ${generation}.`,
        generateSecretString: { passwordLength: 64, excludePunctuation: true },
        // Measured: CloudFormation deletes the secret without a recovery
        // window, so the name is free for a redeployment at once.
        removalPolicy: RemovalPolicy.DESTROY,
      });
      NagSuppressions.addResourceSuppressions(
        secret,
        [
          {
            id: "AwsSolutions-SMG4",
            reason:
              "SEC-053: the origin secret is rotated by generation through a deployment (agenticai/portalOriginSecretGeneration). A rotation function would have to hold cloudfront:UpdateDistribution on the portal's distribution.",
          },
          {
            id: "NIST.800.53.R5-SecretsManagerRotationEnabled",
            reason:
              "SEC-053: the origin secret is rotated by generation through a deployment (agenticai/portalOriginSecretGeneration). A rotation function would have to hold cloudfront:UpdateDistribution on the portal's distribution.",
          },
          {
            id: "NIST.800.53.R5-SecretsManagerUsingKMSKey",
            reason:
              "SEC-054: the secret is encrypted with the AWS managed key of AWS Secrets Manager. The portal stack creates no key, and the value is not an authentication factor: a caller who holds it still needs a valid token.",
          },
        ],
        true,
      );
      secrets.set(generation, secret);
    }
    this.current = secrets.get(n)!;
    this.accepted = [...secrets.keys()].sort((a, b) => a - b).map((g) => secrets.get(g)!);
  }
}
