// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import type { GatewayToolAccess, ToolAccess } from '../../api/client';
import panelSrc from './ToolAccessPanel.tsx?raw';
import tabSrc from './AgentToolSubscriptionsTab.tsx?raw';
import {
  DEFAULT_NOT_EVALUATED,
  MODE_UNKNOWN_NOTE,
  NOT_KNOWN,
  RUNTIME_ROLE_UNKNOWN_NOTE,
  TOOL_ACCESS_SCOPE_NOTE,
  WOULD_BE_NOT_KNOWN,
  catalogueLabel,
  declaredLabel,
  effectiveVerdict,
  linkSourceText,
  modeNote,
  notEvaluatedList,
  policyLabel,
  principalText,
  reasonTexts,
  shownNotes,
  showsWouldBe,
  targetText,
  wouldBeText,
} from './toolAccessView';

const tool = (over: Partial<ToolAccess> = {}): ToolAccess => ({ tool_name: 'echo', policy: 'permit', effective: 'allowed', ...over });
const gateway = (over: Partial<GatewayToolAccess> = {}): GatewayToolAccess => ({
  mcp_id: 'gw-1',
  mcp_name: 'Tool gateway',
  enforcement_mode: 'enforce',
  tools: [tool()],
  ...over,
});

describe('effectiveVerdict', () => {
  it('words every verdict the API sends', () => {
    expect(effectiveVerdict('allowed').label).toBe('Allowed');
    expect(effectiveVerdict('conditional').label).toBe('Allowed for some users');
    expect(effectiveVerdict('allowed_unenforced').label).toBe('Allowed, not enforced');
    expect(effectiveVerdict('denied').label).toBe('Denied');
  });

  it('says "Denied" only for the word denied, and "Allowed" only for the word allowed', () => {
    const words = ['allowed', 'conditional', 'allowed_unenforced', 'denied', 'unknown', 'forbidden', 'none', '', null, undefined];
    expect(words.filter((w) => effectiveVerdict(w).label === 'Denied')).toEqual(['denied']);
    expect(words.filter((w) => effectiveVerdict(w).label === 'Allowed')).toEqual(['allowed']);
  });

  it('shows unknown, a missing verdict and a word it does not know as "Not known", never as denied or none', () => {
    for (const raw of ['unknown', 'UNKNOWN', 'forbidden', 'none', '', null, undefined]) {
      expect(effectiveVerdict(raw)).toBe(NOT_KNOWN);
    }
    expect(NOT_KNOWN.label).toBe('Not known');
    expect(NOT_KNOWN.label).not.toMatch(/denied|none/i);
    expect(NOT_KNOWN.hint).toContain('It is not known whether a call is allowed');
  });

  it('says that nothing is enforced for a call that passes only because no engine enforces', () => {
    expect(effectiveVerdict('allowed_unenforced').hint).toContain('every caller that IAM authorises can call the tool');
    // The twin: an enforced permit is worded as enforced.
    expect(effectiveVerdict('allowed').hint).toContain('the policy engine enforces');
  });

  it('tolerates case and padding', () => {
    expect(effectiveVerdict(' Denied ').label).toBe('Denied');
  });
});

describe('wouldBeText', () => {
  it('words what enforcing would decide', () => {
    expect(wouldBeText('allowed')).toBe('Would be allowed');
    expect(wouldBeText('conditional')).toBe('Would be allowed for some users');
    expect(wouldBeText('denied')).toBe('Would be denied');
  });

  it('is "Not known" for unknown, for no value and for a word it does not know: none of them reads as a denial', () => {
    for (const raw of ['unknown', null, undefined, '', 'blocked']) {
      expect(wouldBeText(raw)).toBe(WOULD_BE_NOT_KNOWN);
    }
    expect(WOULD_BE_NOT_KNOWN).toBe('Not known');
  });
});

describe('policyLabel', () => {
  it('words the five policy states', () => {
    expect(['permit', 'no_permit', 'conditional', 'not_analysed', 'not_evaluated'].map(policyLabel)).toEqual([
      'Permit',
      'No permit',
      'Conditional permit',
      'Not analysed',
      'Not evaluated',
    ]);
  });

  it('is "Not known" for anything else, and never "No permit"', () => {
    for (const raw of ['forbid', '', null, undefined]) expect(policyLabel(raw)).toBe('Not known');
  });
});

describe('catalogueLabel and declaredLabel', () => {
  it('words the catalog standing, and shows another record status as recorded', () => {
    expect(catalogueLabel('approved')).toBe('Approved');
    expect(catalogueLabel('deprecated')).toBe('Deprecated');
    expect(catalogueLabel('not_registered')).toBe('Not in the tools catalog');
    expect(catalogueLabel('PENDING_APPROVAL')).toBe('PENDING APPROVAL');
    expect(catalogueLabel(null)).toBe('Not known');
  });

  it('tells "not declared" from "no registration to compare with"', () => {
    expect(declaredLabel(true)).toBe('Declared');
    expect(declaredLabel(false)).toBe('Not declared');
    expect(declaredLabel(null)).toBe('No registration');
    expect(declaredLabel(undefined)).toBe('No registration');
  });
});

describe('principalText', () => {
  it('names who a permit is for', () => {
    expect(principalText(tool({ principal_match: 'runtime_role' }))).toBe('Names the role this agent runs as');
    expect(principalText(tool({ principal_match: 'any_oauth_user' }))).toBe('Names any authenticated user');
    expect(principalText(tool({ policy: 'conditional', principal_match: 'oauth_groups', groups: ['claims-admins', 'claims-ops'] }))).toBe(
      'Names users in claims-admins, claims-ops',
    );
    expect(principalText(tool({ policy: 'conditional', principal_match: 'oauth_groups', groups: [] }))).toBe('Names users in the groups a policy lists');
  });

  it('says that no permit names the agent only when the policies were matched and none did', () => {
    expect(principalText(tool({ policy: 'no_permit', principal_match: 'none' }))).toBe('No permit names this agent');
  });

  it('says nothing about who when the policies were not matched against a caller', () => {
    for (const policy of ['not_analysed', 'not_evaluated', 'mystery', '']) {
      expect(principalText(tool({ policy, principal_match: 'none' }))).toBeNull();
    }
  });

  it('says that the principal is not known for a match word it does not know', () => {
    expect(principalText(tool({ principal_match: 'unknown' }))).toBe('Who the permit names is not known');
    expect(principalText(tool({ principal_match: null }))).toBe('Who the permit names is not known');
  });
});

describe('the gateway above its tools', () => {
  it('says what each policy mode means for every tool', () => {
    expect(modeNote('none')).toContain('No policy engine is attached');
    expect(modeNote('log_only')).toContain('blocks nothing');
    expect(modeNote('enforce')).toContain('a call that no policy permits is blocked');
  });

  it('says that an unknown mode is not known, and never words it as "none"', () => {
    for (const raw of ['unknown', 'mystery', '', null, undefined]) {
      expect(modeNote(raw)).toBe(MODE_UNKNOWN_NOTE);
    }
    expect(MODE_UNKNOWN_NOTE).toContain('not known');
  });

  it('shows the "If enforced" column while the engine only logs, and not while it enforces or is absent', () => {
    expect(showsWouldBe(gateway({ enforcement_mode: 'log_only' }))).toBe(true);
    expect(showsWouldBe(gateway({ enforcement_mode: 'enforce' }))).toBe(false);
    expect(showsWouldBe(gateway({ enforcement_mode: 'none' }))).toBe(false);
    // A verdict the API sent is never hidden, whatever the mode word.
    expect(showsWouldBe(gateway({ enforcement_mode: 'unknown', tools: [tool({ would_be: 'denied' })] }))).toBe(true);
    expect(showsWouldBe({ enforcement_mode: 'enforce', tools: undefined as unknown as ToolAccess[] })).toBe(false);
  });

  it('says how the agent is linked to the gateway, and nothing for a source it does not know', () => {
    expect(linkSourceText('registry')).toBe('Named by the agent’s registration.');
    expect(linkSourceText('runtime_env')).toBe('Configured on the agent’s runtime.');
    expect(linkSourceText('tags')).toBe('Matched by its tenant, agent and environment tags.');
    expect(linkSourceText('guess')).toBeNull();
    expect(linkSourceText(null)).toBeNull();
  });

  it('names the target that serves a tool, with its status as recorded', () => {
    expect(targetText({ target_name: 'orders', target_status: 'READY' })).toBe('Target orders (READY)');
    expect(targetText({ target_name: 'orders' })).toBe('Target orders');
    expect(targetText({ target_name: ' ', target_status: 'FAILED' })).toBeNull();
  });
});

describe('what the analysis does not cover', () => {
  it('lists the layers the API names', () => {
    expect(notEvaluatedList(['The gateway resource policy', ' ', 'SCP-10'])).toEqual(['The gateway resource policy', 'SCP-10']);
  });

  it('is never empty: without a list from the API the default layers are named', () => {
    expect(notEvaluatedList([])).toBe(DEFAULT_NOT_EVALUATED);
    expect(notEvaluatedList(null)).toBe(DEFAULT_NOT_EVALUATED);
    expect(DEFAULT_NOT_EVALUATED.length).toBe(5);
  });

  it('says on the panel that this is one layer and not a full IAM evaluation', () => {
    expect(TOOL_ACCESS_SCOPE_NOTE).toContain('It is one layer, not a full IAM evaluation.');
    expect(panelSrc).toContain('{TOOL_ACCESS_SCOPE_NOTE}');
    expect(panelSrc).toContain('{notEvaluatedList(data.not_evaluated).map((layer) => (');
  });

  it('says when the role the agent runs as could not be read', () => {
    expect(RUNTIME_ROLE_UNKNOWN_NOTE).toContain('shown as not known');
    expect(panelSrc).toContain('{data.runtime_role_known === false && (');
  });
});

describe('reasonTexts', () => {
  it('gives the sentences, the code where a reason has no sentence, and each one once', () => {
    expect(
      reasonTexts({
        reasons: [
          { code: 'no_permit', text: 'No policy permits this tool for the role the agent runs as.' },
          { code: 'policy_not_parsed', text: '' },
          { code: 'no_permit', text: 'No policy permits this tool for the role the agent runs as.' },
        ],
      }),
    ).toEqual(['No policy permits this tool for the role the agent runs as.', 'policy_not_parsed']);
    expect(reasonTexts({})).toEqual([]);
  });
});

describe('account ids in what the API says', () => {
  // A placeholder account id: one repeated digit.
  const ACCOUNT = '1'.repeat(12);
  const ROLE = `arn:aws:sts::${ACCOUNT}:assumed-role/AgentRuntimeRole`;

  it('masks the account of a role a reason names, as every page masks it', () => {
    const [reason] = reasonTexts({ reasons: [{ code: 'other_role', text: `The permit names ${ROLE}, which is not the role this agent runs as.` }] });
    expect(reason).toBe('The permit names arn:aws:sts::••••1111:assumed-role/AgentRuntimeRole, which is not the role this agent runs as.');
    expect(reason).not.toContain(ACCOUNT);
  });

  it('masks it in a gateway note and in the list of what was not evaluated', () => {
    expect(shownNotes([`No reader role in account ${ACCOUNT}.`, '', null, `No reader role in account ${ACCOUNT}.`])).toEqual(['No reader role in account ••••1111.']);
    expect(notEvaluatedList([`The identity policy of ${ROLE}`])[0]).not.toContain(ACCOUNT);
    expect(panelSrc).toContain('<DataNotes notes={shownNotes(gateway.warnings)} />');
  });
});

describe('the panel against an API that does not serve the analysis', () => {
  it('shows nothing at all for a 404 of the route, and an error with Retry for any other failure', () => {
    expect(panelSrc).toContain('if (isRouteNotServed(cause)) return null;');
    expect(panelSrc).toContain('<ErrorCard title="Couldn’t load the effective access"');
    // The 404 is decided before anything is drawn.
    expect(panelSrc.indexOf('if (isRouteNotServed(cause)) return null;')).toBeLessThan(panelSrc.indexOf('<section'));
  });

  it('does not hide the panel for a 404 that names the agent: that is a failure, shown with the API’s sentence', () => {
    // Which 404 is which is decided in one place, and tested there (`isRouteNotServed`).
    expect(panelSrc).not.toMatch(/\bisNotFound\b/);
    expect(panelSrc.match(/isRouteNotServed\(/g)).toHaveLength(1);
  });

  it('is mounted on the Tool subscriptions tab, below the subscriptions', () => {
    expect(tabSrc).toContain('<ToolAccessPanel agentId={agent.id} />');
  });

  it('only reads', () => {
    expect([...panelSrc.matchAll(/(\w+Api)\.(\w+)\(/g)].map((m) => `${m[1]}.${m[2]}`)).toEqual(['agentsApi.toolAccess']);
    expect(panelSrc).not.toMatch(/<(input|select|textarea|form|button)\b/);
  });
});
