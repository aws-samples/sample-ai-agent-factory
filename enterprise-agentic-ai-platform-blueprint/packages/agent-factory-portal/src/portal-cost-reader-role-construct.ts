/*
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { Aws, Stack } from "aws-cdk-lib";
import { AccountPrincipal, Effect, ManagedPolicy, PolicyStatement, Role } from "aws-cdk-lib/aws-iam";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import { PortalEnvironment, portalCostCollectorRoleArn, portalCostReaderRoleName } from "./naming";

/**
 * Everything the portal's cost collector may do in a cell account, by
 * statement: two billing reads, and nothing else. No forecast, no tag values
 * (`ce:GetTags`), no resource-level cost, no cost and usage report, no
 * pricing, and no write of any kind: the role cannot create or change a
 * budget, a cost category or a cost allocation tag.
 *
 * The resource of each statement follows the Service Authorization Reference
 * (read on 2026-11-30), and each entry also says what the role can read
 * beyond what the collector asks for: it is what a cell owner grants by
 * deploying the role.
 *
 *   PortalReadCostAndUsage  `ce:GetCostAndUsage` on `*`. The reference lists
 *                           one resource type for the action, `billingview`,
 *                           and does not require it. It does not say which
 *                           resource a request that names no billing view is
 *                           authorized against, and the collector names none,
 *                           so the statement takes `*`: a statement on the
 *                           account's primary billing view could refuse the
 *                           very request the collector makes. IAM cannot
 *                           hold the read to a tag, a service or a period,
 *                           so the role can read every cost and usage
 *                           figure AWS Cost Explorer has for the account, by
 *                           any dimension and for as long as Cost Explorer
 *                           keeps it. In a management (payer) account that
 *                           is the cost of every account of the
 *                           organization, and with `*` it is also any
 *                           billing view that was shared with the account.
 *                           The collector asks for unblended cost grouped by
 *                           the four allocation tags of the blueprint, for
 *                           the previous and the current month and the last
 *                           30 days.
 *   PortalReadBudgets       `budgets:ViewBudget` on the budgets of this
 *                           account whose name starts with `agenticai-`, the
 *                           name the blueprint gives a tenant's budget
 *                           (`agenticai-<environment>-<tenant>`). `budget`
 *                           is a required resource type of the action. The
 *                           action authorizes six operations, not one: the
 *                           role can also read the history of such a
 *                           budget, and its notifications with their
 *                           subscribers, which can be email addresses. What
 *                           the two operations that take no budget (the
 *                           list of budgets, the notifications of the
 *                           account) answer under a statement scoped by
 *                           name is not documented. The collector asks for
 *                           one budget by its exact name.
 *
 * A request to the AWS Cost Explorer API is billed, and each page of an
 * answer counts as a request (documented). The role is assumed on a schedule
 * only, so what its requests cost is fixed by the schedule and not by how
 * often the portal is used.
 */
export const PORTAL_COST_READER_GRANTS: Readonly<Record<string, readonly string[]>> = {
  PortalReadCostAndUsage: ["ce:GetCostAndUsage"],
  PortalReadBudgets: ["budgets:ViewBudget"],
};

/**
 * The cost reader's actions, as a closed list. The statements are built from
 * {@link PORTAL_COST_READER_GRANTS}; an action there that is not here stops
 * every synthesis, and so does an action here that no statement grants. A
 * third read is therefore written in two places, on purpose.
 */
export const PORTAL_COST_READER_ACTIONS: readonly string[] = ["ce:GetCostAndUsage", "budgets:ViewBudget"];

/** The budgets the cost reader may read, as the end of a budget ARN. */
export const PORTAL_COST_READER_BUDGET_NAME_PATTERN = "agenticai-*";

/** Refuses an action that is not one of the cost reader's two billing reads. */
export function assertPortalCostReaderAction(action: string): void {
  if (!PORTAL_COST_READER_ACTIONS.includes(action)) {
    throw new Error(
      `Portal cost reader: '${action}' is not one of the billing reads of the role (${PORTAL_COST_READER_ACTIONS.join(", ")}).`,
    );
  }
}

/**
 * Checks a role's statement table against its closed list, in both
 * directions. Shared by the cost reader and the billing tag reader.
 */
export function assertPortalBillingGrants(
  who: string,
  grants: Readonly<Record<string, readonly string[]>>,
  closed: readonly string[],
  refuse: (action: string) => void,
): void {
  const granted = Object.values(grants).flat();
  granted.forEach(refuse);
  for (const action of closed) {
    if (!granted.includes(action)) {
      throw new Error(`${who}: '${action}' is listed as an action of the role, and no statement grants it.`);
    }
  }
  if (new Set(granted).size !== granted.length) {
    throw new Error(`${who}: an action is granted by more than one statement.`);
  }
}

export interface PortalCostReaderRoleProps {
  readonly environment: PortalEnvironment;
  /** Platform account that hosts the portal's cost collector. */
  readonly platformAccountId: string;
  /** Shared secret the cost collector must present when assuming the role. */
  readonly externalId: string;
}

/**
 * Billing data is of another sensitivity than what the fleet reader reads, so
 * a cell grants it by deploying a role of its own (the
 * `agent-factory-portal-cost-reader` stage), as it grants containment. The
 * fleet reader, and the portal API role that assumes it, hold no billing
 * action and cannot assume this role.
 *
 * The role trusts exactly one principal: the role of the portal's cost
 * collector function in the Platform account, with the cell's external id.
 * The collector runs on a schedule and is reached by no route, so no request
 * to the portal can make this role read anything.
 */
export class PortalCostReaderRole extends Construct {
  readonly role: Role;
  readonly policy: ManagedPolicy;

  constructor(scope: Construct, id: string, props: PortalCostReaderRoleProps) {
    super(scope, id);
    if (!/^\d{12}$/.test(props.platformAccountId)) {
      throw new Error("Portal cost reader: platformAccountId must be 12 digits.");
    }
    if (!/^[\w+=,.@:/-]{16,128}$/.test(props.externalId)) {
      throw new Error("Portal cost reader: externalId must be 16 to 128 characters of [A-Za-z0-9_+=,.@:/-].");
    }
    assertPortalBillingGrants(
      "Portal cost reader",
      PORTAL_COST_READER_GRANTS,
      PORTAL_COST_READER_ACTIONS,
      assertPortalCostReaderAction,
    );

    const stack = Stack.of(this);
    const caller = portalCostCollectorRoleArn(Aws.PARTITION, props.platformAccountId, props.environment);
    // The account principal plus an exact aws:PrincipalArn condition keeps the
    // trust policy valid whether or not the collector role exists yet, so the
    // cell and the Platform account can be deployed in either order.
    this.role = new Role(this, "Role", {
      roleName: portalCostReaderRoleName(props.environment),
      description:
        "Agent Factory Portal cost reader. Two billing reads; assumed only by the portal's scheduled cost collector of the Platform account.",
      assumedBy: new AccountPrincipal(props.platformAccountId).withConditions({
        ArnEquals: { "aws:PrincipalArn": caller },
        StringEquals: { "sts:ExternalId": props.externalId },
      }),
    });
    this.policy = new ManagedPolicy(this, "CostReadOnly", {
      description:
        "Agent Factory Portal cost reader: cost and usage of this account from AWS Cost Explorer, and the blueprint's budgets. No write.",
      roles: [this.role],
      statements: [
        new PolicyStatement({
          sid: "PortalReadCostAndUsage",
          effect: Effect.ALLOW,
          actions: [...PORTAL_COST_READER_GRANTS.PortalReadCostAndUsage],
          resources: ["*"],
        }),
        new PolicyStatement({
          sid: "PortalReadBudgets",
          effect: Effect.ALLOW,
          actions: [...PORTAL_COST_READER_GRANTS.PortalReadBudgets],
          resources: [
            `arn:${Aws.PARTITION}:budgets::${stack.account}:budget/${PORTAL_COST_READER_BUDGET_NAME_PATTERN}`,
          ],
        }),
      ],
    });
    NagSuppressions.addResourceSuppressions(
      this.policy,
      [
        {
          id: "AwsSolutions-IAM5",
          reason:
            "SEC-058: read-only billing data, granted by the cell on request. ce:GetCostAndUsage is on every resource because the Service Authorization Reference does not require its one resource type (a billing view) and does not say which resource a request that names no billing view is authorized against; the collector names none. IAM cannot hold the read to a tag or a service. Budgets are scoped to this account's budgets named agenticai-*, which the Workload pipelines create after synthesis. The policy holds no mutating action.",
        },
      ],
      true,
    );
  }
}
