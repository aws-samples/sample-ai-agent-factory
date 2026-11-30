/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Aws } from "aws-cdk-lib";
import { AccountPrincipal, Effect, ManagedPolicy, PolicyStatement, Role } from "aws-cdk-lib/aws-iam";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import { PortalEnvironment, portalBillingTagReaderRoleName, portalCostCollectorRoleArn } from "./naming";
import { assertPortalBillingGrants } from "./portal-cost-reader-role-construct";

/**
 * The one read of the billing tag reader: the list of cost allocation tags,
 * each with its status (active or inactive), its type and two dates. It
 * returns no amount. The Service Authorization Reference (read on
 * 2026-11-30) lists no resource type for the action, so the statement takes
 * `*`.
 *
 * The list is of every tag key the organization's billing has seen, the keys
 * of other teams included, and IAM cannot hold the read to the four keys the
 * portal asks about. The role cannot activate or deactivate a tag
 * (`ce:UpdateCostAllocationTagsStatus`), start a backfill, or read cost.
 */
export const PORTAL_BILLING_TAG_READER_GRANTS: Readonly<Record<string, readonly string[]>> = {
  PortalReadCostAllocationTags: ["ce:ListCostAllocationTags"],
};

/** The billing tag reader's actions, as a closed list (see `PORTAL_COST_READER_ACTIONS`). */
export const PORTAL_BILLING_TAG_READER_ACTIONS: readonly string[] = ["ce:ListCostAllocationTags"];

/** Refuses an action that is not the billing tag reader's one read. */
export function assertPortalBillingTagReaderAction(action: string): void {
  if (!PORTAL_BILLING_TAG_READER_ACTIONS.includes(action)) {
    throw new Error(
      `Portal billing tag reader: '${action}' is not the read of the role (${PORTAL_BILLING_TAG_READER_ACTIONS.join(", ")}).`,
    );
  }
}

export interface PortalBillingTagReaderRoleProps {
  readonly environment: PortalEnvironment;
  /** Platform account that hosts the portal's cost collector. */
  readonly platformAccountId: string;
  /** Shared secret the cost collector must present when assuming the role. */
  readonly externalId: string;
}

/**
 * Optional, in the management (payer) account: lets the portal say whether a
 * cost allocation tag is active. A member account cannot read that (measured:
 * it is refused the list), and from a member account an inactive tag and an
 * active tag without tagged spend look alike. Without this role the portal
 * says the status is unknown, unless tagged spend proves a tag active.
 *
 * The role trusts exactly one principal, the role of the portal's cost
 * collector function in the Platform account, with an external id of its own.
 */
export class PortalBillingTagReaderRole extends Construct {
  readonly role: Role;
  readonly policy: ManagedPolicy;

  constructor(scope: Construct, id: string, props: PortalBillingTagReaderRoleProps) {
    super(scope, id);
    if (!/^\d{12}$/.test(props.platformAccountId)) {
      throw new Error("Portal billing tag reader: platformAccountId must be 12 digits.");
    }
    if (!/^[\w+=,.@:/-]{16,128}$/.test(props.externalId)) {
      throw new Error("Portal billing tag reader: externalId must be 16 to 128 characters of [A-Za-z0-9_+=,.@:/-].");
    }
    assertPortalBillingGrants(
      "Portal billing tag reader",
      PORTAL_BILLING_TAG_READER_GRANTS,
      PORTAL_BILLING_TAG_READER_ACTIONS,
      assertPortalBillingTagReaderAction,
    );

    const caller = portalCostCollectorRoleArn(Aws.PARTITION, props.platformAccountId, props.environment);
    this.role = new Role(this, "Role", {
      roleName: portalBillingTagReaderRoleName(props.environment),
      description:
        "Agent Factory Portal billing tag reader. Lists cost allocation tags and their status; assumed only by the portal's scheduled cost collector of the Platform account.",
      assumedBy: new AccountPrincipal(props.platformAccountId).withConditions({
        ArnEquals: { "aws:PrincipalArn": caller },
        StringEquals: { "sts:ExternalId": props.externalId },
      }),
    });
    this.policy = new ManagedPolicy(this, "TagStatusReadOnly", {
      description:
        "Agent Factory Portal billing tag reader: the list of cost allocation tags and their status. No amount, no write.",
      roles: [this.role],
      statements: [
        new PolicyStatement({
          sid: "PortalReadCostAllocationTags",
          effect: Effect.ALLOW,
          actions: [...PORTAL_BILLING_TAG_READER_GRANTS.PortalReadCostAllocationTags],
          resources: ["*"],
        }),
      ],
    });
    NagSuppressions.addResourceSuppressions(
      this.policy,
      [
        {
          id: "AwsSolutions-IAM5",
          reason:
            "SEC-059: one read, ce:ListCostAllocationTags, which has no resource type in the Service Authorization Reference. It returns tag keys and their status and no amount. The policy holds no mutating action.",
        },
      ],
      true,
    );
  }
}
