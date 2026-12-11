/**
 * Phase 1 conformance — synth-time assertions that OrgStack emits the
 * resources required by spec §2.1.2 (OUs) and §2.2 (SCPs 01-08).
 *
 * These are the first conformance tests in the suite: they pin the OU tree and
 * the SCP set so that a drift in either fails at synth time rather than in a
 * live organization.
 *
 * SCP-14 (the tenant-tag guard for accounts that several tenants share) is
 * opt-in and is attached to named accounts only: absent by default, one
 * policy on exactly the accounts the operator names and on no OU, and what
 * synthesis refuses.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { spawnSync } from 'node:child_process';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';

import { App, Stack } from 'aws-cdk-lib';
import { Annotations, Template, Match } from 'aws-cdk-lib/assertions';

import {
  DEFAULT_ORGANIZATIONAL_UNIT_NAMES,
  OrganizationConstruct,
  TENANT_TAG_GUARD_EFFECT,
  TENANT_TAG_GUARD_POLICY_NAME,
  TENANT_TAG_GUARD_PRINCIPAL_SIDS,
  TENANT_TAG_GUARD_RESOURCE_SIDS,
  scp14TenantTagGuard,
  type OrganizationalUnitKey,
} from '@agenticai/organizations';

import { OrgStack } from '../../apps/management-account/lib/org-stack';
import * as authorityPolicies from '../../packages/organizations/src/protected-authority-policies';
import * as tenantTagGuard from '../../packages/organizations/src/scps/scp-14-tenant-tag-guard';
import { authorityFixture } from '../fixtures/protected-authority';

const ADMIN_ROLE = 'arn:aws:iam::111111111111:role/AgenticAI-GuardrailAdmin';

function synth(opts: { attachToWorkloadsOu?: boolean; vpceIds?: boolean
    gatewayAdminWorkloadAccountIds?: readonly string[];
    withAuthorityManifest?: boolean;
  } = {},
) {
  const app = new App();
  const withVpce = opts.vpceIds ?? true;
  const stack = new OrgStack(app, 'TestOrgStack', {
    env: { account: '222222222222', region: 'us-west-2' },
    platformGuardrailAdminRoleArn: ADMIN_ROLE,
    attachToWorkloadsOu: opts.attachToWorkloadsOu ?? false,
    gatewayAdminWorkloadAccountIds: opts.gatewayAdminWorkloadAccountIds,
    protectedAuthorityManifest:
      (opts.withAuthorityManifest ?? Boolean(opts.gatewayAdminWorkloadAccountIds?.length))
        ? authorityFixture({
            managementAccountId: "222222222222",
            governedAccountIds: opts.gatewayAdminWorkloadAccountIds,
          })
        : undefined,
    approvedAgentCoreVpceIds: withVpce ? ['vpce-0a1b2c3d4e5f60001'] : undefined,
    approvedBedrockVpceIds: withVpce ? ['vpce-0a1b2c3d4e5f60002'] : undefined,
  });
  return Template.fromStack(stack);
}

function ouPolicies(template: Template) {
  return Object.values(template.findResources("AWS::Organizations::Policy"))
    .filter((resource) => (resource.Properties.TargetIds as unknown[]).some(
      (target) => typeof target !== "string" || !/^[0-9]{12}$/.test(target),
    ));
}

describe('Phase 1 — OU hierarchy (spec §2.1.2)', () => {
  it('emits exactly 5 OUs (Security, SharedServices, AgenticAI-Platform, AgenticAI-Workloads, Sandbox)', () => {
    const t = synth();
    t.resourceCountIs('AWS::Organizations::OrganizationalUnit', 5);
  });

  it('emits each OU with its spec-prescribed name', () => {
    const t = synth();
    t.hasResourceProperties('AWS::Organizations::OrganizationalUnit', { Name: 'Security' });
    t.hasResourceProperties('AWS::Organizations::OrganizationalUnit', { Name: 'SharedServices' });
    t.hasResourceProperties('AWS::Organizations::OrganizationalUnit', { Name: 'AgenticAI-Platform' });
    t.hasResourceProperties('AWS::Organizations::OrganizationalUnit', { Name: 'AgenticAI-Workloads' });
    t.hasResourceProperties('AWS::Organizations::OrganizationalUnit', { Name: 'AgenticAI-Sandbox' });
  });
});

describe('Phase 1 — SCPs 01-08 (spec §2.2)', () => {
  it('emits exactly 8 Organizations::Policy resources when the VPC endpoint ids are supplied', () => {
    const t = synth();
    t.resourceCountIs('AWS::Organizations::Policy', 8);
  });

  it('omits the VPC-mode SCP-03/04/07 by default (public-endpoint workloads would be locked out)', () => {
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
    try {
      const t = synth({ vpceIds: false });
      t.resourceCountIs('AWS::Organizations::Policy', 5);
      const names = Object.values(t.findResources('AWS::Organizations::Policy')).map(
        (r: Record<string, unknown>) => (r.Properties as Record<string, unknown>).Name as string,
      );
      expect(names).not.toContain('AgenticAI-SCP-03-EnforceAgentCoreVpce');
      expect(names).not.toContain('AgenticAI-SCP-04-EnforceBedrockVpce');
      expect(names).not.toContain('AgenticAI-SCP-07-DenyPublicAgentCore');
    } finally {
      warn.mockRestore();
    }
  });

  it('each SCP is typed as SERVICE_CONTROL_POLICY', () => {
    const t = synth();
    const policies = t.findResources('AWS::Organizations::Policy');
    for (const logicalId of Object.keys(policies)) {
      expect(policies[logicalId].Properties.Type).toBe('SERVICE_CONTROL_POLICY');
    }
  });

  it('SCPs are named with the AgenticAI- prefix', () => {
    const t = synth();
    const policies = t.findResources('AWS::Organizations::Policy');
    const names = Object.values(policies).map(
      (r: Record<string, unknown>) => (r.Properties as Record<string, unknown>).Name as string,
    );
    for (const n of names) {
      expect(n).toMatch(/^AgenticAI-SCP-0/);
    }
    expect(names.sort()).toEqual([
      'AgenticAI-SCP-01-ModelAllowlist',
      'AgenticAI-SCP-02-EnforceGuardrail',
      'AgenticAI-SCP-03-EnforceAgentCoreVpce',
      'AgenticAI-SCP-04-EnforceBedrockVpce',
      'AgenticAI-SCP-05-DenyGuardrailModification',
      'AgenticAI-SCP-06-RestrictRegions',
      'AgenticAI-SCP-07-DenyPublicAgentCore',
      'AgenticAI-SCP-08-DenyEcrPublic',
    ]);
  });

  it('every SCP body is valid IAM JSON and under the 5000-char soft limit (R-SCP-017)', () => {
    const t = synth();
    const policies = t.findResources('AWS::Organizations::Policy');
    for (const res of Object.values(policies)) {
      const props = res.Properties as Record<string, unknown>;
      const content = props.Content;
      // CfnPolicy.content may be rendered as an object (when we pass an object)
      // or a JSON string (when a token resolves). Either is valid.
      const parsed: { Version: string; Statement: unknown[] } =
        typeof content === 'string' ? JSON.parse(content) : (content as { Version: string; Statement: unknown[] });
      expect(parsed.Version).toBe('2012-10-17');
      expect(Array.isArray(parsed.Statement)).toBe(true);
      const asJson = typeof content === 'string' ? content : JSON.stringify(content);
      expect(asJson.length).toBeLessThan(5000);
    }
  });
});

describe('Phase 1 — Sandbox-first attachment', () => {
  it('attaches to Sandbox OU only when attachToWorkloadsOu is false', () => {
    const t = synth({ attachToWorkloadsOu: false });
    for (const res of ouPolicies(t)) {
      const targets = (res.Properties as Record<string, unknown>).TargetIds as unknown[];
      expect(Array.isArray(targets)).toBe(true);
      expect(targets.length).toBe(1); // Sandbox only
    }
  });

  it('attaches to both Sandbox OU and AgenticAI-Workloads OU when attachToWorkloadsOu is true', () => {
    const t = synth({ attachToWorkloadsOu: true,
      gatewayAdminWorkloadAccountIds: ["333333333333"],
    });
    for (const res of ouPolicies(t)) {
      const targets = (res.Properties as Record<string, unknown>).TargetIds as unknown[];
      expect(Array.isArray(targets)).toBe(true);
      expect(targets.length).toBe(2);
    }
  });

  it("refuses Workloads promotion without Gateway lockdown account IDs", () => {
    expect(() => synth({ attachToWorkloadsOu: true })).toThrow(
      /requires gatewayAdminWorkloadAccountIds/,
    );
  });

  it.each([["*"], ["33333333333"], ["333333333333 "], [333333333333]])(
    "rejects a non-exact Gateway lockdown account list: %j",
    (...ids) => {
      expect(() =>
        synth({ gatewayAdminWorkloadAccountIds: ids as string[] }),
      ).toThrow(/exact 12-digit/);
    },
  );

  it("emits Gateway lockdown with the configured workload accounts and both OU targets", () => {
    const t = synth({
      attachToWorkloadsOu: true,
      gatewayAdminWorkloadAccountIds: ["333333333333"],
    });
    const policy = Object.values(
      t.findResources('AWS::Organizations::Policy', {
        Properties: { Name: "AgenticAI-SCP-09-GatewayMutationLockdown" },
      }),
    )[0];
    expect(policy).toBeDefined();
    expect(policy.Properties.TargetIds).toHaveLength(2);
    const body = JSON.stringify(policy.Properties.Content);
    expect(body).toContain("bedrock-agentcore:UpdateGateway");
    expect(body).toContain(
      "arn:aws:iam::333333333333:role/AgenticAI-D03-nonprod-GatewayAdmin",
    );
    expect(body).not.toContain("arn:aws:iam::*:role/");
    expect(body).not.toContain("AgenticAI-D03-*-GatewayAdmin");
    expect(body).toContain("aws:userid");
  });

  it("refuses Gateway synthesis when its protected authority inventory is absent", () => {
    expect(() => synth({
      gatewayAdminWorkloadAccountIds: ["333333333333"],
      withAuthorityManifest: false,
    })).toThrow(/protectedAuthorityManifest/i);
  });

  it("attaches authority guards to exact accounts before emitting business exceptions", () => {
    const t = synth({
      attachToWorkloadsOu: true,
      gatewayAdminWorkloadAccountIds: ["333333333333"],
    });
    const policies = t.findResources("AWS::Organizations::Policy");
    const guardIds = Object.keys(policies).filter((id) =>
      JSON.stringify(policies[id].Properties.TargetIds) === '["333333333333"]',
    );
    expect(guardIds.length).toBeGreaterThan(0);
    expect(guardIds.length).toBeLessThanOrEqual(9);
    for (const guardId of guardIds) {
      const json = JSON.stringify(policies[guardId].Properties.Content);
      expect(json.length).toBeLessThanOrEqual(5000);
      expect(json).toContain('"Effect":"Deny"');
    }
    for (const business of ouPolicies(t)) {
      expect(business.DependsOn).toEqual(expect.arrayContaining(guardIds));
    }
  });
});

describe('Phase 1 — Organization resource', () => {
  it('creates CfnOrganization with ALL features by default', () => {
    const t = synth();
    t.hasResourceProperties('AWS::Organizations::Organization', {
      FeatureSet: 'ALL',
    });
  });
});

describe('Phase 1 — Adopting an existing Organization', () => {
  function synthImported() {
    const app = new App();
    const stack = new OrgStack(app, 'TestOrgStackImported', {
      env: { account: '222222222222', region: 'us-west-2' },
      platformGuardrailAdminRoleArn: ADMIN_ROLE,
      importExistingOrganization: true,
      existingRootId: 'r-abcd',
    });
    return Template.fromStack(stack);
  }

  it('does not emit AWS::Organizations::Organization when importing an existing one', () => {
    synthImported().resourceCountIs('AWS::Organizations::Organization', 0);
  });

  it('parents every OU under the supplied existing root id', () => {
    const t = synthImported();
    t.resourceCountIs('AWS::Organizations::OrganizationalUnit', 5);
    const ous = t.findResources('AWS::Organizations::OrganizationalUnit');
    for (const ou of Object.values(ous)) {
      expect(ou.Properties.ParentId).toBe('r-abcd');
    }
  });

  it('refuses to import without the existing root id', () => {
    const app = new App();
    expect(
      () =>
        new OrgStack(app, 'TestOrgStackNoRoot', {
          env: { account: '222222222222', region: 'us-west-2' },
          platformGuardrailAdminRoleArn: ADMIN_ROLE,
          importExistingOrganization: true,
        }),
    ).toThrow(/existingRootId is required/);
  });
});

describe('Phase 1 — OU name overrides for roots that already hold a same-named OU', () => {
  function synthNamed(names: Record<string, string>) {
    const app = new App();
    const stack = new OrgStack(app, 'TestOrgStackNamed', {
      env: { account: '222222222222', region: 'us-west-2' },
      platformGuardrailAdminRoleArn: ADMIN_ROLE,
      importExistingOrganization: true,
      existingRootId: 'r-abcd',
      organizationalUnitNames: names as Partial<Record<OrganizationalUnitKey, string>>,
    });
    return Template.fromStack(stack);
  }

  const ouNames = (t: Template) =>
    Object.values(t.findResources('AWS::Organizations::OrganizationalUnit'))
      .map((r: Record<string, unknown>) => (r.Properties as Record<string, unknown>).Name as string)
      .sort();

  it('renames only the overridden OU and keeps the other four defaults', () => {
    const t = synthNamed({ security: 'AgenticAI-Security' });
    t.resourceCountIs('AWS::Organizations::OrganizationalUnit', 5);
    expect(ouNames(t)).toEqual([
      'AgenticAI-Platform',
      'AgenticAI-Sandbox',
      'AgenticAI-Security',
      'AgenticAI-Workloads',
      'SharedServices',
    ]);
    expect(DEFAULT_ORGANIZATIONAL_UNIT_NAMES.security).toBe('Security');
  });

  it('keeps every SCP attached to the renamed Sandbox OU', () => {
    const t = synthNamed({ sandbox: 'AgenticAI-Soak' });
    const [sandboxLogicalId] = Object.keys(
      t.findResources('AWS::Organizations::OrganizationalUnit', { Properties: { Name: 'AgenticAI-Soak' } }),
    );
    expect(sandboxLogicalId).toBeDefined();
    const policies = Object.values(t.findResources('AWS::Organizations::Policy'));
    expect(policies.length).toBeGreaterThan(0);
    for (const policy of policies) {
      expect((policy.Properties as Record<string, unknown>).TargetIds).toEqual([
        { 'Fn::GetAtt': [sandboxLogicalId, 'Id'] },
      ]);
    }
  });

  it('rejects unknown keys, blank names and two OUs sharing a name', () => {
    expect(() => synthNamed({ securityOu: 'AgenticAI-Security' })).toThrow(/unknown OU key 'securityOu'/);
    expect(() => synthNamed({ security: '   ' })).toThrow(/non-empty string/);
    expect(() => synthNamed({ security: 'SharedServices' })).toThrow(/distinct names/);
  });
});

describe('Phase 1 — management stage entrypoint (bin/agentic-ai-platform.ts)', () => {
  const REPO = path.resolve(__dirname, '..', '..');
  const STACK = 'AgenticAI-Management-OrgStack';
  type Resource = { Type: string; Properties: Record<string, unknown> };

  // Runs the real app the way an operator does, so the context keys, their
  // validation and the OrgStack prop forwarding are exercised end to end.
  function synthEntrypoint(
    context: Record<string, string>,
    manifestFile?: unknown,
  ) {
    const outDir = fs.mkdtempSync(path.join(os.tmpdir(), 'phase-1-management-'));
    // CDK overwrites CDK_DEFAULT_ACCOUNT in its app subprocess using the
    // caller's credentials. This harness supplies the synthetic test account
    // immediately before importing the real application. CLI context delivery
    // and production account validation still execute unchanged.
    const appFixturePath = path.join(outDir, "app-fixture.cjs");
    fs.writeFileSync(appFixturePath, [
      'process.env.CDK_DEFAULT_ACCOUNT = "222222222222";',
      'process.env.TS_NODE_PREFER_TS_EXTS = "true";',
      `require(${JSON.stringify(require.resolve("ts-node/register"))});`,
      `require(${JSON.stringify(require.resolve("tsconfig-paths/register"))});`,
      `require(${JSON.stringify(path.join(REPO, "bin/agentic-ai-platform.ts"))});`,
      "",
    ].join("\n"));
    const quoted = (value: string) => `'${value.replace(/'/g, "'\\''")}'`;
    // Prefix with a literal command so CDK does not treat quotes around the
    // first and last paths as quotes around the entire application string.
    const appCommand = `env ${quoted(process.execPath)} ${quoted(appFixturePath)}`;
    const contextWithFile = { ...context };
    if (manifestFile !== undefined) {
      const manifestPath = path.join(outDir, "authority.json");
      fs.writeFileSync(manifestPath, JSON.stringify(manifestFile));
      contextWithFile["agenticai/protectedAuthorityManifestPath"] = manifestPath;
    }
    const args = [
      'cdk',
      'synth',
      STACK,
      '--app',
      appCommand,
      '--quiet',
      '--no-staging',
      '--no-lookups',
      '--no-notices',
      '--output',
      outDir,
      '--context',
      'stage=management',
      '--context',
      'agenticai/defaultRegion=us-west-2',
    ];
    for (const [key, value] of Object.entries(contextWithFile)) {
      args.push('--context', `${key}=${value}`);
    }
    try {
      // Synchronous, so Jest's own timeout cannot interrupt it: bound the child.
      const result = spawnSync('npx', args, {
        cwd: REPO,
        encoding: 'utf8',
        timeout: 150_000,
        env: {
          ...process.env,
          CDK_DEFAULT_ACCOUNT: "222222222222",
          AWS_EC2_METADATA_DISABLED: "true",
        },
      });
      if (result.error) {
        throw result.error;
      }
      const templatePath = path.join(outDir, `${STACK}.template.json`);
      const template = fs.existsSync(templatePath)
        ? (JSON.parse(fs.readFileSync(templatePath, 'utf8')) as { Resources: Record<string, Resource> })
        : undefined;
      return { status: result.status, stderr: result.stderr, template };
    } finally {
      fs.rmSync(outDir, { recursive: true, force: true });
    }
  }

  const ofType = (template: { Resources: Record<string, Resource> }, type: string) =>
    Object.values(template.Resources).filter((r) => r.Type === type);

  it.each(['true', "false"])(
    "honors the actual CLI Workloads promotion string %s",
    (value) => {
      const run = synthEntrypoint({
        "agenticai/attachScpsToWorkloadsOu": value,
        "agenticai/gatewayAdminWorkloadAccountIds": '["333333333333"]',
        "agenticai/guardrailAdminRoleArn": ADMIN_ROLE,
        "agenticai/protectedAuthorityManifest": JSON.stringify(authorityFixture({
          managementAccountId: "222222222222",
          governedAccountIds: ["333333333333"],
        })),
      });
      if (run.status !== 0) {
        throw new Error(`Management CLI synthesis failed:\n${run.stderr}`);
      }
      expect(run.status).toBe(0);
      const policies = ofType(run.template!, 'AWS::Organizations::Policy')
        .filter((policy) => (policy.Properties.TargetIds as unknown[]).some(
          (target) => typeof target !== "string" || !/^[0-9]{12}$/.test(target),
        ));
      expect(
        policies.find(
          (policy) =>
            policy.Properties.Name ===
            "AgenticAI-SCP-09-GatewayMutationLockdown",
        ),
      ).toBeDefined();
      expect(
        policies.every(
          (policy) =>
            (policy.Properties.TargetIds as unknown[]).length ===
            (value === 'true' ? 2 : 1),
        ),
      ).toBe(true);
    },
    180_000,
  );

  it("refuses invalid promotion values and promotion with missing account IDs at the CLI", () => {
    const invalid = synthEntrypoint({
      "agenticai/attachScpsToWorkloadsOu": "TRUE",
    });
    expect(invalid.status).not.toBe(0);
    expect(invalid.stderr).toContain("must be true or false");
    const missing = synthEntrypoint({
      "agenticai/attachScpsToWorkloadsOu": 'true',
    });
    expect(missing.status).not.toBe(0);
    expect(missing.stderr).toContain("requires gatewayAdminWorkloadAccountIds");
  }, 330_000);

  it("forwards an approved manifest file through the actual management entrypoint", () => {
    const manifest = authorityFixture({
      managementAccountId: "222222222222",
      governedAccountIds: ["333333333333"],
    });
    const run = synthEntrypoint({
      "agenticai/gatewayAdminWorkloadAccountIds": '["333333333333"]',
      "agenticai/guardrailAdminRoleArn": ADMIN_ROLE,
    }, manifest);
    if (run.status !== 0) {
      throw new Error(`Management manifest-file synthesis failed:\n${run.stderr}`);
    }
    expect(run.status).toBe(0);
    const policies = ofType(run.template!, "AWS::Organizations::Policy");
    const guards = policies.filter((policy) =>
      JSON.stringify(policy.Properties.TargetIds) === '["333333333333"]',
    );
    expect(guards.length).toBeGreaterThan(0);
    const gateway = policies.find((policy) =>
      policy.Properties.Name === "AgenticAI-SCP-09-GatewayMutationLockdown",
    )!;
    expect(JSON.stringify(gateway.Properties.Content)).toContain("aws:userid");
  }, 180_000);

  it("rejects ambiguous manifest representations and malformed manifest files", () => {
    const manifest = authorityFixture({
      managementAccountId: "222222222222",
      governedAccountIds: ["333333333333"],
    });
    const ambiguous = synthEntrypoint({
      "agenticai/protectedAuthorityManifest": JSON.stringify(manifest),
    }, manifest);
    expect(ambiguous.status).not.toBe(0);
    expect(ambiguous.stderr).toMatch(/one|both|either/i);
    expect(ambiguous.template).toBeUndefined();
    const malformed = synthEntrypoint({}, {
      ...manifest,
      protectionAttached: true,
    });
    expect(malformed.status).not.toBe(0);
    expect(malformed.stderr).toMatch(/unknown field/i);
    expect(malformed.template).toBeUndefined();
  }, 330_000);

  it('adopts an existing organization and applies OU name overrides from context', () => {
    const run = synthEntrypoint({
      'agenticai/importExistingOrganization': 'true',
      'agenticai/existingRootId': 'r-abcd',
      'agenticai/organizationalUnitNames': '{"security":"AgenticAI-Security"}',
    });
    expect(run.stderr).not.toMatch(/Error:/);
    expect(run.status).toBe(0);
    expect(run.template).toBeDefined();
    expect(ofType(run.template!, 'AWS::Organizations::Organization')).toHaveLength(0);
    const ous = ofType(run.template!, 'AWS::Organizations::OrganizationalUnit');
    expect(ous).toHaveLength(5);
    expect(ous.every((ou) => ou.Properties.ParentId === 'r-abcd')).toBe(true);
    expect(ous.map((ou) => ou.Properties.Name).sort()).toEqual([
      'AgenticAI-Platform',
      'AgenticAI-Sandbox',
      'AgenticAI-Security',
      'AgenticAI-Workloads',
      'SharedServices',
    ]);
  }, 180_000);

  it('creates the Organization by default and refuses to import without a root id', () => {
    const created = synthEntrypoint({});
    expect(created.status).toBe(0);
    expect(created.template).toBeDefined();
    expect(ofType(created.template!, 'AWS::Organizations::Organization')).toHaveLength(1);
    const ous = ofType(created.template!, 'AWS::Organizations::OrganizationalUnit');
    expect(ous.map((ou) => ou.Properties.Name).sort()).toEqual(
      Object.values(DEFAULT_ORGANIZATIONAL_UNIT_NAMES).sort(),
    );

    const refused = synthEntrypoint({ 'agenticai/importExistingOrganization': 'true' });
    expect(refused.status).not.toBe(0);
    expect(refused.stderr).toContain("requires context 'agenticai/existingRootId'");
    expect(refused.template).toBeUndefined();
  }, 330_000);

  it("attaches the tenant-tag guard to the accounts named in context, and to nothing without it", () => {
    const guardOf = (template: { Resources: Record<string, Resource> }) =>
      ofType(template, "AWS::Organizations::Policy").filter(
        (policy) => policy.Properties.Name === TENANT_TAG_GUARD_POLICY_NAME,
      );
    // Opt-in: the stage as it was deploys no SCP-14.
    const plain = synthEntrypoint({});
    expect(plain.status).toBe(0);
    expect(guardOf(plain.template!)).toEqual([]);

    const named = synthEntrypoint({
      "agenticai/tenantTagGuardAccountIds": '["444444444444","333333333333"]',
    });
    if (named.status !== 0) {
      throw new Error(`Management synthesis with the tenant-tag guard failed:\n${named.stderr}`);
    }
    const [guard, ...others] = guardOf(named.template!);
    expect(others).toEqual([]);
    expect(guard.Properties.Type).toBe("SERVICE_CONTROL_POLICY");
    // Exactly the named accounts, as literal ids: no OU, no root.
    expect(guard.Properties.TargetIds).toEqual(["333333333333", "444444444444"]);
    expect(guard.Properties.Content).toEqual(scp14TenantTagGuard().body);
    // What the stage would hand to AWS Organizations is the policy that was measured live as an identity policy, key
    // for key in the order of the module: 3,773 characters as one document. (Its SHA-256 is pinned in the unit tests
    // of packages/organizations.)
    expect(JSON.stringify(guard.Properties.Content)).toBe(scp14TenantTagGuard().bodyJson);
    expect(JSON.stringify(guard.Properties.Content).length).toBe(3773);
    // The claim statement of that policy names the removal beside the tag request, which is what the fourth live
    // measurement called for.
    expect(
      (guard.Properties.Content as { Statement: { Sid: string; Action: unknown }[] }).Statement.find(
        (statement) => statement.Sid === "NoTenantPrincipalClaimsWhatNamesNoTenant",
      )?.Action,
    ).toEqual(["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"]);
    // Nothing else changed: the same OU policies as without the guard.
    const names = (template: { Resources: Record<string, Resource> }) =>
      ofType(template, "AWS::Organizations::Policy")
        .map((policy) => policy.Properties.Name as string)
        .filter((name) => name !== TENANT_TAG_GUARD_POLICY_NAME)
        .sort();
    expect(names(named.template!)).toEqual(names(plain.template!));
    expect(ofType(named.template!, "AWS::Organizations::OrganizationalUnit")).toHaveLength(5);

    // The three statements about a principal's own tenant tag are in unless the operator says otherwise.
    const sids = (policy: Resource): string[] =>
      (policy.Properties.Content as { Statement: { Sid: string }[] }).Statement.map((statement) => statement.Sid);
    expect(sids(guard)).toEqual([...TENANT_TAG_GUARD_RESOURCE_SIDS, ...TENANT_TAG_GUARD_PRINCIPAL_SIDS]);
    expect(sids(guard)).toHaveLength(10);
    // The statement the second live measurement called for is among them, after the spelling statement.
    expect(sids(guard).indexOf("TheTenantTagIsSetInOneSpellingOnly")).toBe(sids(guard).indexOf("TheTenantTagHasOneSpelling") + 1);
    const resourceOnly = synthEntrypoint({
      "agenticai/tenantTagGuardAccountIds": '["333333333333"]',
      "agenticai/tenantTagGuardProtectPrincipalTag": "false",
    });
    if (resourceOnly.status !== 0) {
      throw new Error(`Management synthesis without the principal tag statements failed:\n${resourceOnly.stderr}`);
    }
    // The seven statements about the tag of a Runtime or Gateway, the create among them, stay.
    expect(sids(guardOf(resourceOnly.template!)[0])).toEqual([...TENANT_TAG_GUARD_RESOURCE_SIDS]);
    expect(sids(guardOf(resourceOnly.template!)[0])).toHaveLength(7);
    expect(guardOf(resourceOnly.template!)[0].Properties.TargetIds).toEqual(["333333333333"]);
  }, 330_000);

  it("refuses a tenant-tag guard account that is malformed or is the management account, at the CLI", () => {
    const malformed = synthEntrypoint({
      "agenticai/tenantTagGuardAccountIds": '["33333333333"]',
    });
    expect(malformed.status).not.toBe(0);
    expect(malformed.stderr).toContain("tenantTagGuardAccountIds must be a list of exact 12-digit AWS account IDs");
    expect(malformed.template).toBeUndefined();
    // A bare account id is not a JSON array of strings.
    const bare = synthEntrypoint({ "agenticai/tenantTagGuardAccountIds": "333333333333" });
    expect(bare.status).not.toBe(0);
    expect(bare.stderr).toContain("must be a JSON array of non-empty strings");
    // The harness deploys the stage as account 222222222222.
    const management = synthEntrypoint({
      "agenticai/tenantTagGuardAccountIds": '["222222222222"]',
    });
    expect(management.status).not.toBe(0);
    expect(management.stderr).toContain("names the management account 222222222222");
    expect(management.template).toBeUndefined();
    // The switch is true or false, and it changes a guard that is there.
    const unclear = synthEntrypoint({
      "agenticai/tenantTagGuardAccountIds": '["333333333333"]',
      "agenticai/tenantTagGuardProtectPrincipalTag": "no",
    });
    expect(unclear.status).not.toBe(0);
    expect(unclear.stderr).toContain("Context 'agenticai/tenantTagGuardProtectPrincipalTag' must be true or false");
    const nothingToChange = synthEntrypoint({ "agenticai/tenantTagGuardProtectPrincipalTag": "false" });
    expect(nothingToChange.status).not.toBe(0);
    expect(nothingToChange.stderr).toContain("needs 'agenticai/tenantTagGuardAccountIds'");
    expect(nothingToChange.template).toBeUndefined();
  }, 420_000);
});

describe('Phase 1 — SCP-01 model allow-list comes from the SSOT', () => {
  it('embeds Claude Sonnet 4.5 + Claude Haiku 4.5 foundation-model ARNs', () => {
    const t = synth();
    const policies = t.findResources('AWS::Organizations::Policy', {
      Properties: { Name: 'AgenticAI-SCP-01-ModelAllowlist' },
    });
    const entries = Object.values(policies);
    expect(entries).toHaveLength(1);
    const policyProps = (entries[0] as Record<string, unknown>).Properties as Record<string, unknown>;
    const content = policyProps.Content;
    const body = typeof content === 'string' ? JSON.parse(content) : (content as any);
    // Allow-list lives on the resource (the old bedrock:FoundationModel condition key does not exist).
    const allow = body.Statement[0].NotResource;
    expect(JSON.stringify(body)).not.toContain('bedrock:FoundationModel');
    expect(allow).toContain(
      'arn:aws:bedrock:us-west-2::foundation-model/anthropic.claude-sonnet-4-5-20250929-v1:0',
    );
    expect(allow).toContain(
      'arn:aws:bedrock:us-west-2::foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0',
    );
  });
});

describe('Phase 1 — SCP-13 CloudWatch Omni telemetry lockdown (ADR-15)', () => {
  function synthWithOmni() {
    const app = new App();
    const stack = new OrgStack(app, 'TestOrgStackOmni', {
      env: { account: '222222222222', region: 'us-west-2' },
      platformGuardrailAdminRoleArn: ADMIN_ROLE,
      approvedAgentCoreVpceIds: ['vpce-0a1b2c3d4e5f60001'],
      approvedBedrockVpceIds: ['vpce-0a1b2c3d4e5f60002'],
      enableOmniTelemetryLockdown: true,
      protectedAuthorityManifest: authorityFixture({
        managementAccountId: "222222222222",
        governedAccountIds: ["333333333333"],
      }),
    });
    return Template.fromStack(stack);
  }

  it('is absent by default and adds one OU business policy plus account authority guards when enabled', () => {
    const names = (t: Template) =>
      Object.values(t.findResources('AWS::Organizations::Policy')).map(
        (r: Record<string, unknown>) => (r.Properties as Record<string, unknown>).Name as string,
      );
    expect(names(synth())).not.toContain('AgenticAI-SCP-13-OmniTelemetryLockdown');
    const t = synthWithOmni();
    expect(ouPolicies(t)).toHaveLength(9);
    expect(names(t)).toContain('AgenticAI-SCP-13-OmniTelemetryLockdown');
  });

  it('attaches SCP-13 to the OU targets with exact entity-bound telemetry authority', () => {
    const t = synthWithOmni();
    t.hasResourceProperties('AWS::Organizations::Policy', {
      Name: 'AgenticAI-SCP-13-OmniTelemetryLockdown',
      Type: 'SERVICE_CONTROL_POLICY',
      Content: Match.objectLike({
        Statement: Match.arrayWith([
          Match.objectLike({
            Sid: 'DenyTransactionSearchTamperingExceptPipelineArn',
            Action: Match.arrayWith(['xray:UpdateTraceSegmentDestination']),
            Condition: Match.objectLike({
              ArnNotEquals: {
                'aws:PrincipalArn': [
                  'arn:aws:iam::333333333333:role/cdk-protected-cfn-exec-role-333333333333-us-west-2',
                ],
              },
            }),
          }),
        ]),
      }),
    });
    const policy = Object.values(t.findResources("AWS::Organizations::Policy", {
      Properties: { Name: "AgenticAI-SCP-13-OmniTelemetryLockdown" },
    }))[0];
    const body = JSON.stringify(policy.Properties.Content);
    expect(body).toContain('"aws:userid":["AROA00000000000000002:*"]');
    expect(body).not.toContain("arn:aws:iam::*:");
    expect(body).not.toContain("cdk-*-cfn-exec-role-");
  });
});

describe("Phase 1 — SCP-14 tenant-tag guard (opt-in, attached to named accounts only)", () => {
  const MANAGEMENT = "222222222222";
  const SHARED = "333333333333";
  const OTHER_SHARED = "444444444444";
  type PolicyResource = { Properties: Record<string, unknown>; DependsOn?: string[] };

  /** The management stack as the stage builds it, with the guard attached the way the entry point does. */
  function orgStack(
    guardAccountIds?: readonly string[],
    opts: { governedAccountIds?: readonly string[]; managementAccountId?: string } = {},
  ): OrgStack {
    const stack = new OrgStack(new App(), "TestOrgStackGuard", {
      env: { account: opts.managementAccountId ?? MANAGEMENT, region: "us-west-2" },
      platformGuardrailAdminRoleArn: ADMIN_ROLE,
      approvedAgentCoreVpceIds: ["vpce-0a1b2c3d4e5f60001"],
      approvedBedrockVpceIds: ["vpce-0a1b2c3d4e5f60002"],
      gatewayAdminWorkloadAccountIds: opts.governedAccountIds,
      protectedAuthorityManifest: opts.governedAccountIds
        ? authorityFixture({ managementAccountId: MANAGEMENT, governedAccountIds: opts.governedAccountIds })
        : undefined,
    });
    if (guardAccountIds !== undefined) stack.organization.attachTenantTagGuard(guardAccountIds);
    return stack;
  }

  // The SCP set says on the console which optional policies it skipped; that is not this block's subject.
  let warn: jest.SpyInstance;
  beforeEach(() => {
    warn = jest.spyOn(console, "warn").mockImplementation(() => {});
  });
  afterEach(() => warn.mockRestore());

  const policiesOf = (stack: Stack): Record<string, PolicyResource> =>
    Template.fromStack(stack).findResources("AWS::Organizations::Policy") as Record<string, PolicyResource>;
  const guardsOf = (stack: Stack): [string, PolicyResource][] =>
    Object.entries(policiesOf(stack)).filter(([, policy]) => policy.Properties.Name === TENANT_TAG_GUARD_POLICY_NAME);
  /** The policies attached to an OU or the root: every target that is not a literal account id. */
  const ouPolicyNames = (stack: Stack): string[] =>
    Object.values(policiesOf(stack))
      .filter((policy) =>
        (policy.Properties.TargetIds as unknown[]).some(
          (target) => typeof target !== "string" || !/^[0-9]{12}$/.test(target),
        ),
      )
      .map((policy) => policy.Properties.Name as string)
      .sort();

  it("is absent unless accounts are named", () => {
    const plain = orgStack();
    expect(guardsOf(plain)).toEqual([]);
    expect(plain.organization.tenantTagGuard).toBeUndefined();
    expect(Object.keys(policiesOf(plain))).toHaveLength(8);
    // An empty list is the same as no list.
    const stack = new Stack(new App(), "EmptyGuardList", { env: { account: MANAGEMENT, region: "us-west-2" } });
    const organization = new OrganizationConstruct(stack, "Organization", {
      platformGuardrailAdminRoleArn: ADMIN_ROLE,
      tenantTagGuardAccountIds: [],
    });
    expect(organization.tenantTagGuard).toBeUndefined();
    expect(guardsOf(stack)).toEqual([]);
  });

  it("is one policy attached to exactly the named accounts, and to no OU and no root", () => {
    const stack = orgStack([OTHER_SHARED, SHARED, OTHER_SHARED]);
    const guards = guardsOf(stack);
    expect(guards).toHaveLength(1);
    const [logicalId, guard] = guards[0];
    expect(guard.Properties.Type).toBe("SERVICE_CONTROL_POLICY");
    // Each account once, in order, as a literal id. A reference to an OU or the root would be an object.
    expect(guard.Properties.TargetIds).toEqual([SHARED, OTHER_SHARED]);
    expect(guard.Properties.Content).toEqual(scp14TenantTagGuard().body);
    expect(guard.Properties.Description).toBe(scp14TenantTagGuard().description);
    expect(logicalId).toMatch(/Scp14/);
    expect(stack.organization.tenantTagGuard).toBeDefined();
    // It is not one of the OU policies, and it changes none of them.
    expect(stack.organization.scps.has("scp-14")).toBe(false);
    expect(stack.organization.scps.size).toBe(8);
    expect(ouPolicyNames(stack)).toEqual(ouPolicyNames(orgStack()));
    expect(ouPolicyNames(stack)).not.toContain(TENANT_TAG_GUARD_POLICY_NAME);
    expect(Object.keys(policiesOf(stack))).toHaveLength(9);
    // Deployed on its own: it waits for nothing and nothing waits for it.
    expect(guard.DependsOn).toBeUndefined();
    for (const [id, policy] of Object.entries(policiesOf(stack))) {
      if (id !== logicalId) expect(policy.DependsOn ?? []).not.toContain(logicalId);
    }
  });

  it("gives the same resource whether the accounts come as a prop or through the method", () => {
    const viaProp = new Stack(new App(), "TestOrgStackGuard", { env: { account: MANAGEMENT, region: "us-west-2" } });
    const organization = new OrganizationConstruct(viaProp, "Organization", {
      platformGuardrailAdminRoleArn: ADMIN_ROLE,
      approvedAgentCoreVpceIds: ["vpce-0a1b2c3d4e5f60001"],
      approvedBedrockVpceIds: ["vpce-0a1b2c3d4e5f60002"],
      primaryRegion: "us-west-2",
      tenantTagGuardAccountIds: [SHARED],
    });
    expect(organization.tenantTagGuard).toBeDefined();
    // Same logical id and same properties: moving the wiring replaces nothing.
    expect(guardsOf(viaProp)).toEqual(guardsOf(orgStack([SHARED])));
  });

  it("says at synthesis what the guard changes in the named accounts", () => {
    const stack = orgStack([SHARED, OTHER_SHARED]);
    const notes = Annotations.fromStack(stack).findInfo("*", Match.stringLikeRegexp("AgenticAI-SCP-14-TenantTagGuard"));
    expect(notes).toHaveLength(1);
    const note = String(notes[0].entry.data);
    expect(note).toContain("attached directly to 2 account(s) and to no OU");
    // What each kind of principal can still do, so that nobody learns it from a refused deployment.
    expect(note).toContain(TENANT_TAG_GUARD_EFFECT);
    expect(TENANT_TAG_GUARD_EFFECT).toContain("creates and tags an AgentCore Runtime or Tool Gateway only for its own tenant");
    expect(TENANT_TAG_GUARD_EFFECT).toContain("gives no tenant to one that names none");
    // What the claim statement refuses since it names the removal: a script that removes the tag without looking
    // first, and for some minutes after an assignment the resource's own tenant, learn it here.
    expect(TENANT_TAG_GUARD_EFFECT).toContain(
      "It removes no tenant-id tag from one on which none is seen either: for some minutes after a tenant is assigned to a Runtime or Tool Gateway, that includes the resource's own tenant.",
    );
    expect(TENANT_TAG_GUARD_EFFECT).toContain(
      "A principal without the tag (an administrator, a pipeline that deploys for several tenants) creates for any tenant and gives a tenant to one that names none",
    );
    expect(TENANT_TAG_GUARD_EFFECT).toContain("can no longer change or remove a tenant-id tag that is there");
    // What the fifth statement refuses to everybody: a pipeline that tags `Tenant-Id` learns it here.
    expect(TENANT_TAG_GUARD_EFFECT).toContain("Nobody sets the tag under another spelling, such as Tenant-Id, on an AgentCore resource there, alone or beside tenant-id.");
    // "Attached" is not "no tenant can act as another": the session tag passed from outside the account.
    expect(TENANT_TAG_GUARD_EFFECT).toContain("binds requests of the account's own principals");
    expect(TENANT_TAG_GUARD_EFFECT).toContain("as a session tag, and no service control policy refuses that");
    expect(note).not.toMatch(/[–—]/);
    // A note, not a warning: `cdk synth --strict` still passes.
    expect(Annotations.fromStack(stack).findWarning("*", Match.stringLikeRegexp("SCP-14"))).toEqual([]);
    expect(Annotations.fromStack(orgStack()).findInfo("*", Match.stringLikeRegexp("SCP-14"))).toEqual([]);
  });

  it.each([
    [["33333333333"]],
    [["3333333333333"]],
    [["333333333333 "]],
    [[" 333333333333"]],
    [["3333-3333-3333"]],
    [["*"]],
    [["ou-ab12-cdefghij"]],
    [["r-ab12"]],
    [[333333333333]],
    [[SHARED, "not-an-account"]],
    [[null]],
    ["333333333333"],
    [{ 0: SHARED }],
  ])("refuses the account list %j", (accountIds) => {
    expect(() => orgStack(accountIds as unknown as string[])).toThrow(/tenantTagGuardAccountIds must be a list of exact 12-digit/);
    const stack = new Stack(new App(), "RefusedGuardProp", { env: { account: MANAGEMENT, region: "us-west-2" } });
    expect(
      () =>
        new OrganizationConstruct(stack, "Organization", {
          platformGuardrailAdminRoleArn: ADMIN_ROLE,
          tenantTagGuardAccountIds: accountIds as unknown as string[],
        }),
    ).toThrow(/tenantTagGuardAccountIds must be a list of exact 12-digit/);
  });

  it("accepts well-formed account ids, including one that starts with zeros", () => {
    const stack = orgStack(["000000000001", SHARED]);
    expect(guardsOf(stack)[0][1].Properties.TargetIds).toEqual(["000000000001", SHARED]);
  });

  it("refuses the management account, where a service control policy binds nobody", () => {
    expect(() => orgStack([MANAGEMENT])).toThrow(/names the management account 222222222222/);
    expect(() => orgStack([SHARED, MANAGEMENT])).toThrow(/Name member accounts only/);
    // Twin: the same id is a member account when another account deploys the stage.
    const elsewhere = orgStack([MANAGEMENT], { managementAccountId: "999999999999" });
    expect(guardsOf(elsewhere)[0][1].Properties.TargetIds).toEqual([MANAGEMENT]);
    // A stack whose account is not known at synthesis cannot be checked this way.
    const unresolved = new Stack(new App(), "GuardWithoutAccount", { env: { region: "us-west-2" } });
    new OrganizationConstruct(unresolved, "Organization", {
      platformGuardrailAdminRoleArn: ADMIN_ROLE,
      tenantTagGuardAccountIds: [SHARED],
    });
    expect(guardsOf(unresolved)).toHaveLength(1);
  });

  it("refuses an empty list and a second attachment through the method", () => {
    expect(() => orgStack([])).toThrow(/needs at least one account id/);
    const stack = orgStack([SHARED]);
    expect(() => stack.organization.attachTenantTagGuard([OTHER_SHARED])).toThrow(/already attached/);
    // The first attachment stands.
    expect(guardsOf(stack)).toHaveLength(1);
    expect(guardsOf(stack)[0][1].Properties.TargetIds).toEqual([SHARED]);
    // The prop and the method are one attachment, not two.
    const viaProp = new Stack(new App(), "GuardTwice", { env: { account: MANAGEMENT, region: "us-west-2" } });
    const organization = new OrganizationConstruct(viaProp, "Organization", {
      platformGuardrailAdminRoleArn: ADMIN_ROLE,
      tenantTagGuardAccountIds: [SHARED],
    });
    expect(() => organization.attachTenantTagGuard([SHARED])).toThrow(/already attached/);
  });

  it("leaves out the principal tag statements only when they are switched off, and says what that costs", () => {
    const sidsOf = (stack: Stack): string[] =>
      (guardsOf(stack)[0][1].Properties.Content as { Statement: { Sid: string }[] }).Statement.map((statement) => statement.Sid);
    const full = orgStack([SHARED]);
    expect(sidsOf(full)).toEqual([...TENANT_TAG_GUARD_RESOURCE_SIDS, ...TENANT_TAG_GUARD_PRINCIPAL_SIDS]);
    const noteOf = (stack: Stack): string =>
      String(Annotations.fromStack(stack).findInfo("*", Match.stringLikeRegexp("AgenticAI-SCP-14-TenantTagGuard"))[0].entry.data);
    expect(noteOf(full)).not.toContain("switched off");

    const viaMethod = new OrgStack(new App(), "TestOrgStackGuard", {
      env: { account: MANAGEMENT, region: "us-west-2" },
      platformGuardrailAdminRoleArn: ADMIN_ROLE,
    });
    viaMethod.organization.attachTenantTagGuard([SHARED], { protectPrincipalTenantTag: false });
    expect(sidsOf(viaMethod)).toEqual([...TENANT_TAG_GUARD_RESOURCE_SIDS]);
    expect(guardsOf(viaMethod)[0][1].Properties.Content).toEqual(
      scp14TenantTagGuard({ protectPrincipalTenantTag: false }).body,
    );
    expect(noteOf(viaMethod)).toContain("principal tag statements are switched off");
    expect(noteOf(viaMethod)).toContain("reports the guard as not found");

    // The same through the props, where true and an absent value are the default.
    const withProp = (value?: boolean): Stack => {
      const stack = new Stack(new App(), "GuardSwitch", { env: { account: MANAGEMENT, region: "us-west-2" } });
      new OrganizationConstruct(stack, "Organization", {
        platformGuardrailAdminRoleArn: ADMIN_ROLE,
        tenantTagGuardAccountIds: [SHARED],
        tenantTagGuardProtectPrincipalTag: value,
      });
      return stack;
    };
    expect(sidsOf(withProp(false))).toEqual([...TENANT_TAG_GUARD_RESOURCE_SIDS]);
    expect(sidsOf(withProp(true))).toEqual(sidsOf(full));
    expect(sidsOf(withProp())).toEqual(sidsOf(full));
    // A word is not a switch.
    expect(() => withProp("false" as unknown as boolean)).toThrow(/protectPrincipalTenantTag must be a boolean/);
  });

  it("is held to the size limit of a service control policy like every other", () => {
    const real = tenantTagGuard.scp14TenantTagGuard;
    // The guard as it is, with one statement too long for AWS Organizations to accept.
    const spy = jest.spyOn(tenantTagGuard, "scp14TenantTagGuard").mockImplementation((opts) => {
      const guard = real(opts);
      const body = {
        ...guard.body,
        Statement: [
          ...(guard.body as { Statement: unknown[] }).Statement,
          { Sid: "TooLong", Effect: "Deny", Action: "iam:TagRole", Resource: "*", Condition: { StringEquals: { "aws:RequestTag/x": "y".repeat(5200) } } },
        ],
      };
      return { ...guard, body, bodyJson: JSON.stringify(body) };
    });
    try {
      expect(() => orgStack([SHARED])).toThrow(/AgenticAI-SCP-14-TenantTagGuard is \d+ chars — exceeds AWS hard limit of 5120/);
    } finally {
      spy.mockRestore();
    }
    // Twin: the guard as it is.
    expect(guardsOf(orgStack([SHARED]))).toHaveLength(1);
  });

  it("sits beside the protected-authority policies of the same account, and is counted with them", () => {
    const stack = orgStack([SHARED], { governedAccountIds: [SHARED] });
    const direct = Object.values(policiesOf(stack)).filter(
      (policy) => JSON.stringify(policy.Properties.TargetIds) === JSON.stringify([SHARED]),
    );
    const authority = direct.filter((policy) => String(policy.Properties.Name).startsWith("AgenticAI-ProtectedAuthority-"));
    expect(authority.length).toBeGreaterThan(0);
    expect(direct).toHaveLength(authority.length + 1);
    expect(direct.map((policy) => policy.Properties.Name)).toContain(TENANT_TAG_GUARD_POLICY_NAME);
    // The business SCPs still wait for the authority guards, and not for this one.
    const [guardId] = guardsOf(stack)[0];
    for (const policy of Object.values(policiesOf(stack))) {
      expect(policy.DependsOn ?? []).not.toContain(guardId);
    }
  });

  it("fails synthesis when one account would hold more directly attached policies than AWS Organizations allows", () => {
    const real = authorityPolicies.buildProtectedAuthorityPolicies;
    /** The manifest's own policies for the account, repeated until there are `count` of them. */
    const withAuthorityPolicies = (count: number) =>
      jest.spyOn(authorityPolicies, "buildProtectedAuthorityPolicies").mockImplementation((raw) => {
        const [first] = real(raw).filter((policy) => policy.accountId === SHARED);
        return Array.from({ length: count }, (_unused, index) => ({
          ...first,
          id: `authority-${SHARED}-${index + 1}`,
          name: `AgenticAI-ProtectedAuthority-${SHARED}-${index + 1}`,
        }));
      });
    let spy = withAuthorityPolicies(9);
    try {
      // Nine authority policies fill the account; the guard would be the tenth.
      expect(() => orgStack([SHARED], { governedAccountIds: [SHARED] })).toThrow(
        /would attach 10 SCPs directly to account 333333333333; AWS Organizations allows 9 plus FullAWSAccess/,
      );
      // The same nine without the guard are allowed, and the guard on another account is too.
      expect(() => orgStack(undefined, { governedAccountIds: [SHARED] })).not.toThrow();
      expect(() => orgStack([OTHER_SHARED], { governedAccountIds: [SHARED] })).not.toThrow();
      spy.mockRestore();
      spy = withAuthorityPolicies(8);
      const stack = orgStack([SHARED], { governedAccountIds: [SHARED] });
      const direct = Object.values(policiesOf(stack)).filter(
        (policy) => JSON.stringify(policy.Properties.TargetIds) === JSON.stringify([SHARED]),
      );
      expect(direct).toHaveLength(9);
    } finally {
      spy.mockRestore();
    }
  });
});
