// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import apiContract from '../API_CONTRACT.md?raw';
import readme from '../README.md?raw';

/**
 * Guards the properties of milestone 1 that are easy to break by accident: the UI is
 * read-only, makes no third-party request, reads no build-time configuration, and every source
 * file carries a licence header.
 */
const sources = import.meta.glob('./**/*.{ts,tsx,css}', { query: '?raw', import: 'default', eager: true }) as Record<
  string,
  string
>;
const SELF = './hygiene.test.ts';
const ACTIONS_CLIENT = './actions/registrationsClient.ts';
const CONTAINMENT_CLIENT = './actions/containmentClient.ts';
const RELEASE_CLIENT = './actions/releaseClient.ts';
const PROPOSALS_CLIENT = './actions/proposalsClient.ts';
const WRITE_CLIENTS = [ACTIONS_CLIENT, CONTAINMENT_CLIENT, RELEASE_CLIENT, PROPOSALS_CLIENT];
/** The one path a client may name without its helper: the collection it creates in. */
const COLLECTION: Record<string, string | null> = {
  [ACTIONS_CLIENT]: "'/registrations'",
  [CONTAINMENT_CLIENT]: null,
  [RELEASE_CLIENT]: null,
  [PROPOSALS_CLIENT]: "'/proposals'",
};
const production = Object.entries(sources).filter(([path]) => !path.endsWith('.test.ts'));
const all = Object.entries(sources).filter(([path]) => path !== SELF);

function offenders(entries: [string, string][], pattern: RegExp): string[] {
  return entries.filter(([, text]) => pattern.test(text)).map(([path]) => path);
}

describe('read-only unless governed actions are on', () => {
  it('finds the source files', () => {
    expect(production.length).toBeGreaterThan(40);
  });

  it('ships no test data: the copy of the API’s own answers is imported by tests only', () => {
    // `api/wireFixtures.ts` holds answers of the API's test fleet. Nothing the portal ships reads it.
    expect(sources['./api/wireFixtures.ts']).toContain('Test data: nothing the portal ships imports this module.');
    expect(offenders(production, /from '[^']*wireFixtures'/)).toEqual([]);
  });

  it('issues writes from the four action clients only', () => {
    expect(offenders(production, /\.(post|put|patch|delete)\s*[<(]/).sort()).toEqual([...WRITE_CLIENTS].sort());
    expect(offenders(production, /method:\s*['"](post|put|patch|delete)['"]/i)).toEqual([]);
    expect(offenders(production, /\.patch\s*[<(]/)).toEqual([]);
  });

  it('writes only to /registrations, to an agent’s containment, to an agent’s release and to /proposals', () => {
    for (const file of WRITE_CLIENTS) {
      const client = sources[file];
      const targets = [...client.matchAll(/client\.(post|put|delete)(?:<[^>]*>)?\(\s*([^,)]+)/g)].map((m) => m[2].trim());
      expect(targets.length).toBeGreaterThan(0);
      for (const target of targets) {
        expect(target === COLLECTION[file] || target.startsWith('path(')).toBe(true);
      }
    }
    expect(sources[ACTIONS_CLIENT]).toContain('const path = (recordId: string, suffix = \'\') => `/registrations/${encodeURIComponent(recordId)}${suffix}`;');
    expect(sources[CONTAINMENT_CLIENT]).toContain(
      'const path = (agentId: string, suffix = \'\') => `/agents/${encodeURIComponent(agentId)}/containment${suffix}`;',
    );
    expect(sources[RELEASE_CLIENT]).toContain('const path = (agentId: string, suffix = \'\') => `/agents/${encodeURIComponent(agentId)}/release${suffix}`;');
    expect(sources[PROPOSALS_CLIENT]).toContain('const path = (proposalId: string, suffix = \'\') => `/proposals/${encodeURIComponent(proposalId)}${suffix}`;');
    // A client names a collection only where it creates in one, and only its own.
    expect(sources[CONTAINMENT_CLIENT]).not.toContain("'/registrations'");
    expect(sources[RELEASE_CLIENT]).not.toMatch(/'\/(registrations|proposals)'/);
    expect(sources[PROPOSALS_CLIENT]).not.toContain("'/registrations'");
  });

  it('answers a release with approve or reject and nothing else, and makes, approves, rejects or withdraws a proposal and nothing else', () => {
    const writes = (file: string) => [...sources[file].matchAll(/client\.(post|put|delete)(?:<[^>]*>)?\(\s*('[^']*'|path\([^)]*\))/g)].map((m) => `${m[1]} ${m[2]}`);
    expect(writes(RELEASE_CLIENT)).toEqual(["post path(agentId, '/approve')", "post path(agentId, '/reject')"]);
    expect(writes(PROPOSALS_CLIENT)).toEqual([
      "post '/proposals'",
      "post path(proposalId, '/approve')",
      "post path(proposalId, '/reject')",
      "post path(proposalId, '/withdraw')",
    ]);
    // Neither client names a repository host, a secret or a pull request, and neither has a
    // field for a token: an approved proposal is a file, and the pipeline's approval token stays with the API.
    for (const file of [RELEASE_CLIENT, PROPOSALS_CLIENT]) {
      expect(sources[file]).not.toMatch(/github|secret|pull_request_url|\b\w*token\w*\??:/i);
    }
  });

  it('keeps the actions feature unreachable unless it is switched on', () => {
    // Nothing outside the folder imports from it statically.
    const outside = production.filter(([path]) => !path.startsWith('./actions/'));
    expect(offenders(outside, /from\s+'[^']*\/actions\//)).toEqual([]);
    // The only ways in are dynamic imports in three files, each rendered behind the flag.
    expect(offenders(outside, /import\('[^']*\/actions\//).sort()).toEqual([
      './App.tsx',
      './components/governance/AgentDetail.tsx',
      './components/governance/agent-tabs/EvaluationsTab.tsx',
    ]);
    const app = sources['./App.tsx'];
    expect(app).toContain('{governedActions && <Route path="/registrations/*" element={<GovernedActions />} />}');
    expect(app).toContain('{governedActions && <Route path="/approvals" element={<Approvals />} />}');
    expect(app).toContain('const governedActions = config.features.governedActions;');
    // Change proposals have a switch of their own, which counts only together with the first.
    expect(app).toContain('{changeProposals && <Route path="/proposals/*" element={<Proposals />} />}');
    expect(app).toContain('const changeProposals = governedActions && config.features.changeProposals === true;');
    expect(app).toContain('const releaseApproval = governedActions && config.features.releaseApproval === true;');
    expect(app.match(/import\('[^']*\/actions\//g)).toHaveLength(3);
    // The release decision is the one lazy import of the Release evidence view: rendered only
    // with the flag on, and only when the API's answer carries something of a release approval
    // or a decision was just sent from here.
    const evidence = sources['./components/governance/agent-tabs/EvaluationsTab.tsx'];
    expect(evidence.match(/import\('[^']*\/actions\//g)).toHaveLength(1);
    expect(evidence.match(/<ReleaseApprovalPanel\b/g)).toHaveLength(1);
    expect(evidence).toContain('governedActions && (showsReleaseApproval(shown) || decidedHere) ? (');
    const detail = sources['./components/governance/AgentDetail.tsx'];
    expect(detail.match(/<ContainmentTab\b/g)).toHaveLength(1);
    expect(detail).toContain("activeTab.id === 'containment' && governedActions ? (");
    // The registration panel (review and retirement) is the second lazy import, behind the same flag.
    expect(detail.match(/import\('[^']*\/actions\//g)).toHaveLength(2);
    expect(detail.match(/<AgentRegistrationPanel\b/g)).toHaveLength(1);
    expect(detail).toContain('governedActions && registered ? (');
    expect(detail).toContain('const tabs = visibleTabs(agent.origin, { governedActions });');
    // Inside the folder, only the four clients issue requests that write.
    const inside = production.filter(([path]) => path.startsWith('./actions/') && !WRITE_CLIENTS.includes(path));
    expect(offenders(inside, /\.(post|put|patch|delete)\s*[<(]/)).toEqual([]);
  });
});

describe('configuration and credentials', () => {
  it('reads no build-time environment variable', () => {
    expect(offenders(production, /import\.meta\.env|VITE_/)).toEqual([]);
  });

  it('keeps no token in local storage and sends no identity header', () => {
    expect(offenders(production, /localStorage/)).toEqual([]);
    expect(offenders(production, /x-user-email|auth_token/i)).toEqual([]);
  });

  it('decodes no token, and writes the caller header in one place', () => {
    // The caller header carries a key the API hands out, never a claim: nothing decodes a token.
    expect(offenders(production, /\batob\s*\(/)).toEqual([]);
    expect(offenders(production, /CALLER_HEADER/).sort()).toEqual(['./api/client.ts', './auth/callerSubject.ts']);
    // The key itself is named in the API client and its pure rules only, so no page can hold it.
    expect(offenders(production, /caller_key|callerKey/).sort()).toEqual(['./api/callerKey.ts', './api/client.ts', './auth/callerSubject.ts']);
  });

  it('imports an identity provider library only inside its own provider folder', () => {
    const msal = offenders(production, /from '@azure\/msal-/).filter((p) => !p.startsWith('./auth/entra/'));
    const oidc = offenders(production, /from 'oidc-client-ts'/).filter((p) => !p.startsWith('./auth/cognito/'));
    expect(msal).toEqual([]);
    expect(oidc).toEqual([]);
  });
});

describe('public-repository hygiene', () => {
  it('makes no request to a third-party host', () => {
    expect(offenders(production, /fonts\.(googleapis|gstatic)\.com|@import\s+url\(/)).toEqual([]);
    expect(offenders(production, /<iframe/i)).toEqual([]);
  });

  it('opens every link to another site in a new tab that cannot reach the portal’s window', () => {
    const opened = production.flatMap(([path, text]) => [...text.matchAll(/<a\b[^>]*target="_blank"[^>]*>/gs)].map((m) => [path, m[0]] as const));
    expect(opened.length).toBeGreaterThan(0);
    expect(opened.filter(([, tag]) => !/rel="noopener noreferrer"/.test(tag)).map(([path]) => path)).toEqual([]);
    // The change descriptor's link is one of them: the repository's own page, opened by the person.
    expect(opened.map(([path]) => path)).toContain('./actions/ProposalDetail.tsx');
  });

  it('draws no text in a translucent colour, and the failure card in the amber of its title', () => {
    // A text colour with an opacity is as light as what lies behind it lets it be: whether it
    // can be read is then not in the class. The sentence of a failure card was drawn so.
    expect(offenders(production, /\btext-[a-z]+-\d+\/\d+/)).toEqual([]);
    const card = sources['./components/governance/agent-tabs/ObsEmptyCard.tsx'];
    expect(card).toContain("const bodyFg = tone === 'amber' ? 'text-amber-900' : 'text-slate-600';");
    // Twin: the card without a failure is drawn as it was.
    expect(card).toContain("const titleFg = tone === 'amber' ? 'text-amber-900' : 'text-slate-900';");
  });

  it('carries a licence header on every source file', () => {
    const missing = all.filter(([, text]) => !/SPDX-License-Identifier: (Apache-2\.0|MIT-0)/.test(text.slice(0, 400)));
    expect(missing.map(([path]) => path)).toEqual([]);
  });

  it('marks every Apache-2.0 file as derived and modified', () => {
    const unmarked = all.filter(
      ([, text]) =>
        text.slice(0, 400).includes('SPDX-License-Identifier: Apache-2.0') &&
        !text.slice(0, 400).includes('Derived from Agentic Governance Platform (Apache-2.0); modified for the Agent Factory Portal.'),
    );
    expect(unmarked.map(([path]) => path)).toEqual([]);
  });

  it('uses no em-dash: an empty value is said in words and prose uses plain punctuation', () => {
    const dash = String.fromCharCode(0x2014);
    expect(all.filter(([, text]) => text.includes(dash)).map(([path]) => path)).toEqual([]);
    expect(readme.includes(dash)).toBe(false);
    expect(apiContract.includes(dash)).toBe(false);
  });

  it('contains no account-shaped number and no absolute local path', () => {
    // The repository's leak guard rejects any twelve digits in a row, even inside a longer
    // number, unless they are one repeated digit (a placeholder account id).
    const accountShaped = (text: string): boolean =>
      [...text.matchAll(/\d{12,}/g)].some(([run]) => {
        for (let i = 0; i + 12 <= run.length; i++) if (new Set(run.slice(i, i + 12)).size > 1) return true;
        return false;
      });
    expect(all.filter(([, text]) => accountShaped(text)).map(([path]) => path)).toEqual([]);
    expect(accountShaped(['17000', '00000', '000'].join(''))).toBe(true);
    expect(accountShaped('1'.repeat(12))).toBe(false);
    expect(offenders(all, /\/(Users|home)\/[a-z]/)).toEqual([]);
  });
});
