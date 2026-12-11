/**
 * Agent Factory Portal fleet reader — the one resource the portal needs in a
 * Workstream cell account: a read-only role that only the portal API role of
 * the Platform account can assume, and only with the cell's external id.
 *
 * Deployed by the `agent-factory-portal-fleet-reader` stage with the cell
 * account's own credentials or deployment role. It reads; it never changes a
 * cell ("central visibility must not become central write access").
 *
 * A cell can add two sets of reads to the same role, each as one more managed
 * policy and each off unless the cell says so:
 *   agenticai/portalPostureReads=true      the security services the account
 *                                          already has (the portal enables none)
 *   agenticai/portalDataAccessReads=true   the identity policies of a Runtime's
 *                                          role, and the settings and tags of
 *                                          the stores they name
 *   agenticai/portalRuntimeRoleNamePatterns  narrows the second to roles whose
 *                                          name matches a pattern
 * The portal uses a grant only when the cell's entry in `agenticai/portalCells`
 * of the portal stage says so (`"posture": true`, `"dataAccess": true`).
 *
 * A cell can also let the portal's two proposal functions assume the role,
 * off unless the cell says so:
 *   agenticai/portalProposalChecks=true    the proposer and the change approver
 *                                          of the portal may assume this role, to
 *                                          check a proposed change against what
 *                                          the cell runs. It adds two principals
 *                                          to the trust and no read
 * The portal hands the two functions this role only when a cell of the account
 * says so in `agenticai/portalCells` (`"proposalChecks": true`).
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { CfnOutput, Stack, type StackProps } from "aws-cdk-lib";
import { Construct } from "constructs";

import {
  PortalBillingTagReaderRole,
  PortalContainmentTargetRole,
  PortalCostReaderRole,
  PortalEnvironment,
  PortalExternalReaderRole,
  PortalFleetReaderRole,
  PortalSweepTargetRole,
} from "@agenticai/agent-factory-portal";

export interface AgentFactoryPortalFleetReaderStackProps extends StackProps {
  readonly environment: PortalEnvironment;
  readonly platformAccountId: string;
  readonly externalId: string;
  readonly spansLogGroupNames?: readonly string[];
  /**
   * Opt-in: also grant the reads of this account's security services
   * (Amazon GuardDuty, AWS Security Hub CSPM, Amazon Inspector, IAM Access
   * Analyzer, AWS Config). The portal reads what is on and enables nothing.
   */
  readonly postureReads?: boolean;
  /**
   * Opt-in: also grant the reads behind the data-access view of an agent
   * (the identity policies of a Runtime's role, and the settings and tags of
   * the stores they name).
   */
  readonly dataAccessReads?: boolean;
  /** Role-name patterns that narrow the data-access grant. Defaults to every role of the account. */
  readonly runtimeRoleNamePatterns?: readonly string[];
  /**
   * Opt-in: also trust the portal's two proposal functions (the proposer and
   * the change approver), so that a proposed change is checked against what
   * this cell runs. Adds two principals to the trust and no read.
   */
  readonly proposalChecks?: boolean;
}

export class AgentFactoryPortalFleetReaderStack extends Stack {
  constructor(
    scope: Construct,
    id: string,
    props: AgentFactoryPortalFleetReaderStackProps,
  ) {
    const {
      environment,
      platformAccountId,
      externalId,
      spansLogGroupNames,
      postureReads,
      dataAccessReads,
      runtimeRoleNamePatterns,
      proposalChecks,
      ...stackProps
    } = props;
    super(scope, id, stackProps);
    const reader = new PortalFleetReaderRole(this, "FleetReader", {
      environment,
      platformAccountId,
      externalId,
      spansLogGroupNames,
      postureReads,
      dataAccessReads,
      runtimeRoleNamePatterns,
      proposalChecks,
    });
    new CfnOutput(this, "PortalFleetReaderRoleArn", { value: reader.role.roleArn });
    if (proposalChecks) {
      new CfnOutput(this, "PortalFleetReaderProposalChecks", {
        value: "granted",
        description:
          'This account lets the portal\'s two proposal functions assume its fleet reader. Set "proposalChecks": true on a cell of this account in agenticai/portalCells of the agent-factory-portal stage, with agenticai/portalChangeProposals=true. A change proposed for a Workstream of this account is then checked against what the account runs; without it the portal asks this account for nothing and refuses such a proposal with the reason.',
      });
    }
    // A grant is used only when the portal is told of it. The outputs exist only with the grant,
    // and say what to set on this cell in the portal stage.
    if (reader.posturePolicy) {
      new CfnOutput(this, "PortalFleetReaderPostureReads", {
        value: "granted",
        description:
          'This account grants the posture reads. Set "posture": true on its cells in agenticai/portalCells of the agent-factory-portal stage.',
      });
    }
    if (reader.dataAccessPolicy) {
      new CfnOutput(this, "PortalFleetReaderDataAccessReads", {
        value: "granted",
        description:
          'This account grants the data-access reads. Set "dataAccess": true on its cells in agenticai/portalCells of the agent-factory-portal stage.',
      });
    }
  }
}

export interface AgentFactoryPortalContainmentStackProps extends StackProps {
  readonly environment: PortalEnvironment;
  readonly platformAccountId: string;
  readonly externalId: string;
  /** Also grant the spans query for session discovery. Off by default: it can read span content. */
  readonly spanSessionDiscovery?: boolean;
  /** Log groups holding the Runtimes' spans, for the spans option. Defaults to `aws/spans`. */
  readonly spansLogGroupNames?: readonly string[];
}

/**
 * Opt-in, per cell: grants the portal's containment function the authority to
 * block and unblock invocation of this cell's Runtimes and stop their
 * sessions (see PortalContainmentTargetRole). A cell that does not deploy
 * this stack cannot be contained from the portal.
 *
 * It deploys two roles. The containment target is trusted only by the portal's
 * containment function. The sweep target (see PortalSweepTargetRole) is
 * trusted only by the portal's background sweeper and can stop sessions but
 * cannot write or delete a resource policy.
 */
export class AgentFactoryPortalContainmentStack extends Stack {
  constructor(scope: Construct, id: string, props: AgentFactoryPortalContainmentStackProps) {
    const { environment, platformAccountId, externalId, spanSessionDiscovery, spansLogGroupNames, ...stackProps } =
      props;
    super(scope, id, stackProps);
    const target = new PortalContainmentTargetRole(this, "ContainmentTarget", {
      environment,
      platformAccountId,
      externalId,
      spanSessionDiscovery,
      spansLogGroupNames,
    });
    new CfnOutput(this, "PortalContainmentTargetRoleArn", { value: target.role.roleArn });
    // The background sweeper's own role: it stops sessions and cannot change a resource policy.
    // Deployed by the same stage, so a cell grants both with one deployment.
    const sweep = new PortalSweepTargetRole(this, "SweepTarget", {
      environment,
      platformAccountId,
      externalId,
      spanSessionDiscovery,
      spansLogGroupNames,
    });
    new CfnOutput(this, "PortalSweepTargetRoleArn", {
      value: sweep.role.roleArn,
      description: "Assumed only by the portal's sweeper function. Holds no resource policy write.",
    });
  }
}

export interface AgentFactoryPortalExternalReaderStackProps extends StackProps {
  readonly environment: PortalEnvironment;
  readonly trustedAccountId: string;
  readonly trustedPrincipalArn?: string;
  readonly externalId: string;
  readonly sourceIpv4Cidrs?: readonly string[];
}

/**
 * Opt-in, per account: a keyless, read-only inventory role for an external
 * governance tool (see PortalExternalReaderRole).
 */
export class AgentFactoryPortalExternalReaderStack extends Stack {
  constructor(scope: Construct, id: string, props: AgentFactoryPortalExternalReaderStackProps) {
    const { environment, trustedAccountId, trustedPrincipalArn, externalId, sourceIpv4Cidrs, ...stackProps } = props;
    super(scope, id, stackProps);
    const reader = new PortalExternalReaderRole(this, "ExternalReader", {
      environment,
      trustedAccountId,
      trustedPrincipalArn,
      externalId,
      sourceIpv4Cidrs,
    });
    new CfnOutput(this, "ExternalInventoryReaderRoleArn", { value: reader.role.roleArn });
  }
}

export interface AgentFactoryPortalCostReaderStackProps extends StackProps {
  readonly environment: PortalEnvironment;
  readonly platformAccountId: string;
  /** The account's external id, the same one its fleet reader asks for. */
  readonly externalId: string;
}

/**
 * Opt-in, per account: lets the portal's scheduled cost collector read this
 * account's cost from AWS Cost Explorer and the blueprint's budgets (see
 * PortalCostReaderRole). An account that does not deploy this stack is shown
 * in the portal as having no cost reader, and nothing reads its billing data.
 *
 * It deploys one role and one managed policy. The role trusts only the
 * collector's role of the Platform account, which no request to the portal
 * runs. The fleet reader of the account is untouched and still holds no
 * billing action.
 */
export class AgentFactoryPortalCostReaderStack extends Stack {
  constructor(scope: Construct, id: string, props: AgentFactoryPortalCostReaderStackProps) {
    const { environment, platformAccountId, externalId, ...stackProps } = props;
    super(scope, id, stackProps);
    const reader = new PortalCostReaderRole(this, "CostReader", { environment, platformAccountId, externalId });
    new CfnOutput(this, "PortalCostReaderRoleArn", {
      value: reader.role.roleArn,
      description:
        'Assumed only by the portal\'s cost collector. Set "cost": true on a cell of this account in agenticai/portalCells of the agent-factory-portal stage, with agenticai/portalCost=true. The collector presents the external id those cells carry, so deploy this stage with the same one.',
    });
  }
}

export interface AgentFactoryPortalBillingReaderStackProps extends StackProps {
  readonly environment: PortalEnvironment;
  readonly platformAccountId: string;
  /** An external id for this role (`agenticai/portalBillingExternalId`). */
  readonly externalId: string;
}

/**
 * Optional, in the management (payer) account: lets the portal's cost
 * collector read which cost allocation tags are active (see
 * PortalBillingTagReaderRole). One role and one managed policy with one
 * action, which returns tag keys and their status and no amount.
 *
 * The stack class lives beside the cell stacks because it is the same kind of
 * thing: a role another account deploys to grant the portal one read.
 */
export class AgentFactoryPortalBillingReaderStack extends Stack {
  constructor(scope: Construct, id: string, props: AgentFactoryPortalBillingReaderStackProps) {
    const { environment, platformAccountId, externalId, ...stackProps } = props;
    super(scope, id, stackProps);
    const reader = new PortalBillingTagReaderRole(this, "BillingTagReader", { environment, platformAccountId, externalId });
    new CfnOutput(this, "PortalBillingTagReaderRoleArn", {
      value: reader.role.roleArn,
      description:
        "Assumed only by the portal's cost collector. Pass this account and the external id to the agent-factory-portal stage as agenticai/portalBillingAccountId and agenticai/portalBillingExternalId.",
    });
  }
}
