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
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { CfnOutput, Stack, type StackProps } from "aws-cdk-lib";
import { Construct } from "constructs";

import {
  PortalContainmentTargetRole,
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
    });
    new CfnOutput(this, "PortalFleetReaderRoleArn", { value: reader.role.roleArn });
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
