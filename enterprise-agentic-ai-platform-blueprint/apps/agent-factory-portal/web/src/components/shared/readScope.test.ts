// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import app from '../../App.tsx?raw';
import notice from './ScopeNotice.tsx?raw';
import fleet from '../Fleet.tsx?raw';
import agentsList from '../governance/AgentsList.tsx?raw';
import agentDetail from '../governance/AgentDetail.tsx?raw';
import gatewayDetail from '../governance/McpServerDetail.tsx?raw';
import registrationDetail from '../../actions/RegistrationDetail.tsx?raw';
import {
  NO_TENANT_NOTICE,
  SCOPED_EXPORT_NOTE,
  SCOPED_TOTALS_HEADING,
  SCOPED_UNNAMED_NOTICE,
  SCOPE_WORDING,
  agentsShownLine,
  documentScoped,
  downloadScoped,
  exportSavedMessage,
  isScoped,
  readScopeOf,
  scopeNotice,
  scopeWording,
  type ScopeWordingKey,
} from './readScope';

const SCOPED = { read_scope: { mode: 'tenants', tenants: ['ws1', 'ws2'] } };
const FLEET = { read_scope: { mode: 'fleet', tenants: [] } };
const NO_TENANT = { read_scope: { mode: 'tenants', tenants: [] } };
/** An API that does not scope reads sends no `read_scope`. */
const OLDER: { registration_tenants: string[]; read_scope?: unknown } = { registration_tenants: ['ws1'] };

describe('readScopeOf', () => {
  it('reads the two modes the API sends', () => {
    expect(readScopeOf(FLEET.read_scope)).toEqual({ mode: 'fleet' });
    expect(readScopeOf(SCOPED.read_scope)).toEqual({ mode: 'tenants', tenants: ['ws1', 'ws2'] });
    expect(readScopeOf({ mode: ' Tenants ', tenants: [' ws1 ', 'ws1', 7, ''] })).toEqual({ mode: 'tenants', tenants: ['ws1'] });
  });

  it('takes a scoped answer whose tenant list cannot be read as scoped, with the tenants not known', () => {
    expect(readScopeOf({ mode: 'tenants' })).toEqual({ mode: 'tenants', tenants: null });
    expect(readScopeOf({ mode: 'tenants', tenants: 'ws1' })).toEqual({ mode: 'tenants', tenants: null });
  });

  it('says nothing for a missing value or a word it does not know', () => {
    for (const raw of [undefined, null, '', 'tenants', 7, [], {}, { mode: 'cell' }, { mode: null, tenants: ['ws1'] }, { tenants: ['ws1'] }]) {
      expect(readScopeOf(raw)).toBeNull();
    }
  });
});

describe('isScoped', () => {
  it('is true only for a holder that says tenants', () => {
    expect(isScoped(SCOPED)).toBe(true);
    expect(isScoped(NO_TENANT)).toBe(true);
    expect(isScoped(FLEET)).toBe(false);
    expect(isScoped(OLDER)).toBe(false);
    expect(isScoped({})).toBe(false);
    expect(isScoped(null)).toBe(false);
    expect(isScoped(undefined)).toBe(false);
  });
});

describe('scopeNotice', () => {
  it('names the tenants of a scoped caller', () => {
    expect(scopeNotice(SCOPED)).toEqual({
      text: 'You are shown the agents, Tool Gateways and registrations of: ws1, ws2. Totals count only these.',
      empty: false,
    });
  });

  it('adds a tenant’s name when it has one that differs from its id', () => {
    const tenants = [
      { id: 'ws1', name: 'Payments' },
      { id: 'ws2', name: 'ws2' },
      { id: 'ws9', name: 'Not held' },
    ];
    expect(scopeNotice({ ...SCOPED, tenants })?.text).toBe(
      'You are shown the agents, Tool Gateways and registrations of: Payments (ws1), ws2. Totals count only these.',
    );
    expect(scopeNotice({ ...SCOPED, tenants: null })?.text).toContain('of: ws1, ws2.');
  });

  it('says why nothing is listed for a caller who holds no tenant', () => {
    expect(scopeNotice(NO_TENANT)).toEqual({ text: NO_TENANT_NOTICE, empty: true });
    expect(NO_TENANT_NOTICE).toBe(
      'No tenant is assigned to your groups, so nothing is listed. Ask the platform team to add your group to the tenant map.',
    );
  });

  it('still says the view is scoped when the tenant list cannot be read', () => {
    expect(scopeNotice({ read_scope: { mode: 'tenants' } })).toEqual({ text: SCOPED_UNNAMED_NOTICE, empty: false });
  });

  it('shows nothing to a fleet reader, and nothing against an API that does not scope reads', () => {
    expect(scopeNotice(FLEET)).toBeNull();
    expect(scopeNotice(OLDER)).toBeNull();
    expect(scopeNotice({ read_scope: null })).toBeNull();
    expect(scopeNotice({ read_scope: { mode: 'cell', tenants: ['ws1'] } })).toBeNull();
    expect(scopeNotice(null)).toBeNull();
    expect(scopeNotice(undefined)).toBeNull();
  });

  it('uses no dash as punctuation', () => {
    for (const text of [NO_TENANT_NOTICE, SCOPED_UNNAMED_NOTICE, SCOPED_EXPORT_NOTE, scopeNotice(SCOPED)?.text ?? '']) {
      expect(text).not.toMatch(/[\u2013\u2014]/);
    }
  });
});

describe('documentScoped', () => {
  it('follows the document’s own word', () => {
    expect(documentScoped(SCOPED, FLEET)).toBe(true);
    expect(documentScoped(FLEET, SCOPED)).toBe(false);
  });

  it('falls back to the profile when the document says nothing', () => {
    expect(documentScoped({}, SCOPED)).toBe(true);
    expect(documentScoped(null, SCOPED)).toBe(true);
    expect(documentScoped({ read_scope: { mode: 'cell' } }, SCOPED)).toBe(true);
    expect(documentScoped({}, FLEET)).toBe(false);
  });

  it('is not scoped when neither says anything', () => {
    expect(documentScoped({}, OLDER)).toBe(false);
    expect(documentScoped(undefined, null)).toBe(false);
  });
});

describe('downloadScoped', () => {
  it('follows the header of the file', () => {
    expect(downloadScoped('tenants', FLEET)).toBe(true);
    expect(downloadScoped(' Tenants ', null)).toBe(true);
    expect(downloadScoped('fleet', SCOPED)).toBe(false);
  });

  it('falls back to the profile when the header is absent, unreadable or unknown', () => {
    expect(downloadScoped(null, SCOPED)).toBe(true);
    expect(downloadScoped('', SCOPED)).toBe(true);
    expect(downloadScoped('cell', SCOPED)).toBe(true);
    expect(downloadScoped(null, FLEET)).toBe(false);
    expect(downloadScoped(undefined, OLDER)).toBe(false);
  });
});

describe('scope wording', () => {
  it('heads the fleet totals "Your tenants" for a scoped summary and "Inventory" otherwise', () => {
    expect(SCOPED_TOTALS_HEADING).toBe('Your tenants');
    expect(scopeWording('inventoryHeading', true)).toBe('Your tenants');
    expect(scopeWording('inventoryHeading', false)).toBe('Inventory');
  });

  it('never says "every" or "the fleet" to a scoped caller, and names their tenants instead', () => {
    for (const key of Object.keys(SCOPE_WORDING) as ScopeWordingKey[]) {
      const scoped = scopeWording(key, true);
      expect(scoped).not.toMatch(/\bevery agent\b|\bacross the fleet\b|\bFleet health\b/i);
      expect(scoped).toMatch(/your tenants/i);
      expect(scoped).not.toMatch(/[\u2013\u2014]/);
    }
  });

  it('keeps the wording a fleet reader had before', () => {
    expect(scopeWording('fleetSubtitle', false)).toBe(
      'Every agent the factory knows about, registered or only detected, and what needs attention first. Cells change only through their pipeline.',
    );
    expect(scopeWording('agentsSubtitle', false)).toMatch(/^One inventory of every agent/);
    expect(scopeWording('healthHeading', false)).toBe('Fleet health');
    expect(scopeWording('noAgents', false)).toBe('No agents in the inventory yet.');
    expect(scopeWording('noGateways', false)).toBe('No tool gateway was read or detected.');
    expect(scopeWording('noCells', false)).toBe('No Workstream cells are reporting yet.');
    expect(scopeWording('noRegistrations', false)).toBe('No registrations yet.');
    expect(scopeWording('observabilitySubtitle', false)).toMatch(/across the fleet/);
    expect(scopeWording('graphScope', false)).toBe('');
  });

  it('says what the agents count is a count of', () => {
    expect(agentsShownLine(3, 5, true)).toBe('3 of 5 agents of your tenants shown');
    expect(agentsShownLine(3, 5, false)).toBe('3 of 5 agents shown');
  });

  it('says what a scoped export holds', () => {
    expect(exportSavedMessage('agents-scoped-2026-11-28.csv', true)).toBe('Saved agents-scoped-2026-11-28.csv. It holds only the agents of your tenants.');
    expect(exportSavedMessage('agents-2026-11-28.csv', false)).toBe('Saved agents-2026-11-28.csv.');
  });
});

describe('where the scope is said', () => {
  it('renders the notice once, in the shell, above the routed page', () => {
    expect(app.match(/<ScopeNotice\b/g)).toHaveLength(1);
    expect(app.indexOf('<ScopeNotice />')).toBeGreaterThan(app.indexOf('<main id="main-content"'));
    expect(app.indexOf('<ScopeNotice />')).toBeLessThan(app.indexOf('<Routes>'));
    // Inside the profile gate, so it is never drawn before the profile is known.
    expect(app.indexOf('<ScopeNotice />')).toBeGreaterThan(app.indexOf('<ProfileGate>'));
  });

  it('takes its text from the profile only, and renders nothing when there is none', () => {
    expect(notice).toContain('const notice = scopeNotice(user);');
    expect(notice).toContain('if (!notice) return null;');
  });

  it('words the fleet page from each document’s own scope', () => {
    expect(fleet).toContain("scopeWording('inventoryHeading', summaryScoped)");
    expect(fleet).toContain('const summaryScoped = documentScoped(summary.data, user);');
    expect(fleet).toContain('const healthScoped = documentScoped(health.data, user);');
    expect(fleet).toContain('const observedScoped = documentScoped(observed.data, user);');
  });

  it('takes the export’s scope from the file’s own header', () => {
    expect(agentsList).toContain('const scoped = downloadScoped(file.readScope, user);');
    expect(agentsList).toContain('exportFilename(file.contentDisposition, format, scoped)');
  });
});

describe('a hidden item looks like an unknown one', () => {
  // The API answers 404 with the body of an unknown id. The pages keep their one not-found
  // state and add no copy that hints the item may exist in another tenant.
  const HINT = /another tenant|other tenant|not in a tenant|your tenants|not allowed|not permitted|no access|hidden|scope/i;
  const notFoundBlock = (source: string): string => {
    const start = source.indexOf('if (isNotFound(cause)) {');
    expect(start).toBeGreaterThan(-1);
    return source.slice(start, source.indexOf('\n  }\n', start));
  };

  it('keeps the agent, tool gateway and registration not-found states free of any hint', () => {
    for (const source of [agentDetail, gatewayDetail, registrationDetail]) {
      const block = notFoundBlock(source);
      expect(block).toMatch(/not found|No registration|does not exist/i);
      expect(block).not.toMatch(HINT);
    }
  });

  it('decides not-found from the status alone, before anything of the item is read', () => {
    expect(agentDetail.indexOf('if (isNotFound(cause)) {')).toBeLessThan(agentDetail.indexOf('if (error || !agent) {'));
    expect(gatewayDetail.indexOf('if (isNotFound(cause)) {')).toBeLessThan(gatewayDetail.indexOf('gatewayReference(mcp)'));
  });
});
