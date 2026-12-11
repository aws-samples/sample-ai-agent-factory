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
 * The generations the stack holds while CloudFront sends generation N, in
 * the order the authorizer function is handed them: N+1, N+2, N and, when
 * there is one, N-1. {@link PortalOriginSecrets} says what each place in
 * that order is for. Refuses a generation that is not a whole number from 1
 * to {@link PORTAL_ORIGIN_SECRET_MAX_GENERATION}.
 */
export function portalOriginSecretGenerations(generation: number): number[] {
  if (!Number.isInteger(generation) || generation < 1 || generation > PORTAL_ORIGIN_SECRET_MAX_GENERATION) {
    throw new Error(
      `Portal origin secret: the generation must be a whole number from 1 to ${PORTAL_ORIGIN_SECRET_MAX_GENERATION}.`,
    );
  }
  return [generation + 1, generation + 2, generation, generation - 1].filter((g) => g > 0);
}

/**
 * The value that tells the portal API a request came through the portal's
 * CloudFront distribution, kept as generations of AWS Secrets Manager secrets.
 *
 * For generation N the stack holds four secrets: N-1 (when there is one), N,
 * N+1 and N+2. CloudFront sends N and the API's authorizer accepts all of
 * them. Raising N by one in a deployment is the rotation: whichever of the
 * distribution and the authorizer function CloudFormation updates first, the
 * header on its way is one the authorizer at work accepts, because the old
 * authorizer already accepts N+1 and the new one still accepts N. The same
 * update creates N+3 and deletes N-1.
 *
 * That holds for a step of one. Synthesis cannot see the generation that is
 * deployed, so it cannot refuse a larger step, and a larger step still
 * breaks. Raised by two, the new authorizer does not hold the generation
 * CloudFront was sending, so a request that still carries it is refused
 * (403), and the caller keys the new authorizer hands out are made with a
 * generation the old one does not hold. Raised by three or more, the
 * authorizer at work and the header on its way share no generation at all
 * until the update is complete. The stack's `PortalOriginSecretGeneration`
 * output names the deployed value.
 *
 * The value is not an authentication factor. Whoever reads it gets back to the
 * position of a caller of the API's own endpoint before this existed: a valid
 * token is still required, and the route budgets still apply.
 *
 * It is also what the authorizer derives each person's caller key from (the
 * value of the `x-portal-caller` header, see `PORTAL_CALLER_HEADER`). The
 * authorizer makes a key with the first generation of {@link accepted} it
 * has read and accepts a key made with any generation it holds, so the order
 * of {@link accepted} decides which generation keys are made with. The order
 * is N+1, N+2, N, N-1, and each place in it is there for a reason.
 *
 * Keys are made with N+1 and not with the generation CloudFront sends.
 * Whoever reads a generation can work out, for any subject id they know, the
 * caller key made with it, and with that key can use up that person's
 * request limit at the edge. Two places hold a generation: its secret, which
 * the authorizer's role and the deploying role read, and, for the generation
 * CloudFront sends, the distribution's configuration, which
 * `cloudfront:GetDistributionConfig` returns and read-only policies grant.
 * N+1 is in its secret only, so a reader of the distribution cannot work out
 * a key that is handed out now. After a rotation the distribution does hold
 * that generation: a key handed out before the rotation and still in use, in
 * a page that was not loaded again, is then one such a reader can work out.
 *
 * Keys are made with a generation the configuration before already held.
 * AWS documents that after a function update the old and the new
 * configuration can both serve requests for a short time (typically under a
 * minute). The generation the new authorizer makes keys with was N+2 before
 * the rotation, and N+2 is created one rotation ahead for exactly that:
 * every execution environment of the old configuration already holds it, so
 * a key handed out during a rotation is accepted by old and new environments
 * alike. The other way round holds too: the new authorizer still holds the
 * generation the old one made keys with, so a key a person already has keeps
 * working.
 *
 * The first of these needs the configuration before to have held N+2. So it
 * does not hold for a step larger than one (see above), and it does not
 * hold for a stack that was deployed while this construct kept three
 * generations (N-1, N, N+1) if the deployment that adds the fourth also
 * raises N. For such a stack, deploy with N unchanged first (that adds one
 * secret and changes none) and rotate in a later deployment.
 *
 * N+2 is second in the order. An authorizer that could not read N+1 (a read
 * that failed is tried again later) then makes keys with N+2, which is still
 * not the generation CloudFront sends. Such a key is accepted wherever N+2
 * is held. The configuration before this one did not hold it, so while the
 * rotation that brought this one is still under way, its execution
 * environments refuse such a key (403).
 *
 * A key is accepted for as long as the authorizer holds the generation it
 * was made with. For a key made with N+1 that is through the two rotations
 * after it was handed out: it is refused (403) after the third rotation. The
 * web application then reads the profile again and is given a new key.
 *
 * One person can therefore hold more than one accepted key, at most four:
 * one for each generation held. Someone who kept the keys they were given
 * before the last two rotations has three (made with N-1, N and N+1). The
 * fourth is a key made with N+2. One exists where an authorizer made a key
 * while it had not read N+1, and during a rotation: the new configuration
 * hands out keys made with a generation the old one also holds, and the old
 * one still accepts its oldest generation, so for the minute or so in which
 * both serve, four keys of one person are accepted. Four keys are four times
 * the per-person request limit of the edge web ACL; the per-address limit
 * and the route budgets apply to all of it. This is accepted as bounded.
 */
export class PortalOriginSecrets extends Construct {
  /** The generation CloudFront sends. */
  readonly current: ISecret;
  /**
   * Every generation the authorizer accepts, in the order of
   * {@link portalOriginSecretGenerations}: N+1, N+2, N and, when there is
   * one, N-1. Not by age. The order is part of the contract with the
   * authorizer function, which is handed the ARNs in this order
   * (`PORTAL_ORIGIN_SECRET_ARNS`) and makes caller keys with the first one
   * it has read.
   */
  readonly accepted: readonly ISecret[];
  readonly generation: number;

  constructor(scope: Construct, id: string, props: PortalOriginSecretsProps) {
    super(scope, id);
    const n = props.generation;
    // Checks the generation, and says in which order the secrets are handed over.
    const order = portalOriginSecretGenerations(n);
    this.generation = n;
    const secrets = new Map<number, Secret>();
    for (const generation of [...order].sort((a, b) => a - b)) {
      // The construct id carries the generation and nothing else, so a
      // generation keeps its logical id, and with it its value, from one
      // deployment to the next. That is also what lets a stack deployed
      // with three generations (N-1, N, N+1) take the fourth without a
      // change to those three. Keep it so: under another id (this one, or
      // the one this construct is given in the stack) CloudFormation would
      // take a secret that is in use for a new resource; a changed name
      // replaces the secret, and a change to how the value is generated
      // gives it a new value (both documented for the resource type).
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
    // In the order of the contract (N+1, N+2, N, N-1), not the order they were made in above.
    this.accepted = order.map((g) => secrets.get(g)!);
  }
}
