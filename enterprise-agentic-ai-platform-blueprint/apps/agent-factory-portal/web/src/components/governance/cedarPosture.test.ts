// SPDX-License-Identifier: Apache-2.0
// Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.
import { describe, expect, it } from 'vitest';
import tabSrc from './CedarPoliciesTab.tsx?raw';
import drawerSrc from './graph/GraphDetailDrawer.tsx?raw';
import {
  ENFORCE_POSTURE_WARNING,
  FORBID_CHIP,
  LOG_ONLY_POLICY_CHIP,
  NO_POLICY_SOURCE,
  PERMIT_CHIP,
  UNKNOWN_EFFECT_CHIP,
  UNKNOWN_ENFORCEMENT_VIEW,
  UNKNOWN_POLICY_MODE_CHIP,
  enforcementLabel,
  enforcementView,
  hasPolicySource,
  policyEffectChip,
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

describe('policyEffectChip', () => {
  const PERMIT = 'permit (principal, action, resource);';
  const FORBID = 'forbid (principal, action, resource) when { context.blocked };';

  it('words a permit and a forbid, in the API’s words or in Cedar’s own', () => {
    expect(policyEffectChip('allow', PERMIT)).toBe(PERMIT_CHIP);
    expect(policyEffectChip('permit', PERMIT)).toBe(PERMIT_CHIP);
    expect(policyEffectChip('deny', FORBID)).toBe(FORBID_CHIP);
    expect(policyEffectChip('forbid', FORBID)).toBe(FORBID_CHIP);
    expect(policyEffectChip(' ALLOW ', PERMIT)).toBe(PERMIT_CHIP);
    expect(PERMIT_CHIP.label).toBe('Permit');
    expect(FORBID_CHIP.label).toBe('Forbid');
  });

  it('says that the effect is not known for a word that is neither, and never shows a permit for it', () => {
    for (const raw of ['unknown', 'UNKNOWN', 'not_analysed', '', 'constructor', null, undefined]) {
      expect(policyEffectChip(raw, PERMIT)).toBe(UNKNOWN_EFFECT_CHIP);
    }
    expect(UNKNOWN_EFFECT_CHIP.label).toBe('Effect not known');
    expect(UNKNOWN_EFFECT_CHIP.cls).not.toBe(PERMIT_CHIP.cls);
    expect(UNKNOWN_EFFECT_CHIP.hint).toContain('does not say either');
  });

  it('does not show a permit for a row that says allow and carries no source', () => {
    // What an API sends for a policy whose statement it did not find, which can be a forbid.
    for (const text of ['', '   ', '\n', null, undefined]) {
      expect(policyEffectChip('allow', text)).toBe(UNKNOWN_EFFECT_CHIP);
      expect(hasPolicySource(text)).toBe(false);
    }
    // The twins: the same word with its source is a permit, and a forbid is a forbid either way.
    expect(policyEffectChip('allow', PERMIT)).toBe(PERMIT_CHIP);
    expect(hasPolicySource(PERMIT)).toBe(true);
    expect(policyEffectChip('deny', '')).toBe(FORBID_CHIP);
  });
});

describe('the Policies tab', () => {
  it('shows the effect of a policy in three words, on the tab and in the access graph', () => {
    expect(tabSrc).toContain('const effect = policyEffectChip(policy.effect, policy.cedar_text);');
    expect(tabSrc).toContain('<Badge cls={effect.cls} label={effect.label} title={effect.hint} />');
    expect(tabSrc).not.toMatch(/'Permit'|'Forbid'|effectBadge/);
    expect(drawerSrc).toContain('const effect = policyEffectChip(p.effect, p.cedar_text);');
    expect(drawerSrc).toContain('{effect.label}');
    // Neither page decides the colour from the word itself any more.
    expect(drawerSrc).not.toMatch(/p\.effect === 'deny'/);
    expect(drawerSrc).not.toContain('{p.effect}');
  });

  it('says that the source was not sent instead of showing an empty box', () => {
    expect(NO_POLICY_SOURCE).toContain('was not sent');
    const detail = tabSrc.slice(tabSrc.indexOf('{open && ('));
    expect(detail).toContain('{hasPolicySource(policy.cedar_text) ? (');
    expect(detail).toContain('{maskAccountIds(policy.cedar_text)}');
    expect(detail).toContain('{NO_POLICY_SOURCE}</p>');
  });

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
