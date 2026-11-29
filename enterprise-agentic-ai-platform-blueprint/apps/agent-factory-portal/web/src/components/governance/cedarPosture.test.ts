// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { describe, expect, it } from 'vitest';
import tabSrc from './CedarPoliciesTab.tsx?raw';
import {
  ENFORCE_POSTURE_WARNING,
  LOG_ONLY_POLICY_CHIP,
  UNKNOWN_ENFORCEMENT_VIEW,
  UNKNOWN_POLICY_MODE_CHIP,
  enforcementLabel,
  enforcementView,
  policyModeChip,
  postureWarning,
  toEnforcementMode,
} from './cedarPosture';

describe('toEnforcementMode', () => {
  it('narrows the three known modes, tolerating case and padding', () => {
    expect(toEnforcementMode('enforce')).toBe('enforce');
    expect(toEnforcementMode(' LOG_ONLY ')).toBe('log_only');
    expect(toEnforcementMode('None')).toBe('none');
  });

  it('answers null for anything else, including prototype keys', () => {
    for (const raw of [undefined, null, '', 'enforced', 'disabled', 'constructor', '__proto__', 'toString']) {
      expect(toEnforcementMode(raw)).toBeNull();
    }
  });
});

describe('enforcementView', () => {
  it('describes each mode without naming per-user grants', () => {
    expect(enforcementView('none').heading).toBe('No policy engine attached');
    expect(enforcementView('log_only').heading).toBe('Logging only');
    expect(enforcementView('enforce').heading).toBe('Enforcing (default deny)');
    for (const mode of ['none', 'log_only', 'enforce']) {
      expect(enforcementView(mode).body).not.toMatch(/assigned user|every user/i);
    }
  });

  it('says log-only blocks nothing', () => {
    expect(enforcementView('log_only').body).toMatch(/nothing is blocked/);
  });

  it('never presents an unknown mode as enforcing', () => {
    expect(enforcementView('mystery')).toBe(UNKNOWN_ENFORCEMENT_VIEW);
    expect(enforcementLabel(undefined)).toBe('Enforcement mode unknown');
  });
});

describe('postureWarning', () => {
  it('warns only while enforcing', () => {
    expect(postureWarning('enforce')).toBe(ENFORCE_POSTURE_WARNING);
    expect(postureWarning('log_only')).toBeNull();
    expect(postureWarning('none')).toBeNull();
    expect(postureWarning(undefined)).toBeNull();
  });

  it('states that uncovered calls are blocked and that an empty list blocks everything', () => {
    expect(ENFORCE_POSTURE_WARNING).toMatch(/not covered by a policy below is blocked/);
    expect(ENFORCE_POSTURE_WARNING).toMatch(/empty policy list under enforcement blocks every call/);
  });
});

describe('policyModeChip', () => {
  it('marks a policy that only logs, whatever the case of the word', () => {
    expect(policyModeChip('LOG_ONLY')).toBe(LOG_ONLY_POLICY_CHIP);
    expect(policyModeChip(' log_only ')).toBe(LOG_ONLY_POLICY_CHIP);
    expect(LOG_ONLY_POLICY_CHIP.label).toBe('Logs only');
    expect(LOG_ONLY_POLICY_CHIP.hint).toContain('not enforced, whatever the mode of the gateway');
  });

  it('adds nothing for an active policy, or when the API sends no mode', () => {
    for (const raw of ['ACTIVE', 'active', '', null, undefined]) {
      expect(policyModeChip(raw)).toBeNull();
    }
  });

  it('says that a mode it does not know is not known, and never takes it for active', () => {
    expect(policyModeChip('SHADOW')).toBe(UNKNOWN_POLICY_MODE_CHIP);
    expect(UNKNOWN_POLICY_MODE_CHIP.label).toBe('Policy mode not known');
  });
});

describe('the Policies tab', () => {
  it('is a view: no form control and no handler that changes a policy', () => {
    expect(tabSrc).not.toMatch(/<(input|select|textarea|form)\b/);
    expect(tabSrc).not.toMatch(/setEnforcement|\.add\(|\.remove\(/);
    expect(tabSrc).toContain('cannot be changed from this portal');
  });

  it('shows a policy’s own mode next to its effect', () => {
    expect(tabSrc).toContain('const ownMode = policyModeChip(policy.policy_mode);');
    expect(tabSrc).toContain('<Badge cls={ownMode.cls} label={ownMode.label} title={ownMode.hint} />');
  });

  it('offers the promotion check only once the mode is known to be log-only', () => {
    expect(tabSrc).toContain('{!modePending && offersPromotionCheck(mode) && <PromotionCheckCard gatewayId={mcp.id} />}');
  });
});
