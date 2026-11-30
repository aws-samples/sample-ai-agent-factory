// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import contractSrc from '../../API_CONTRACT.md?raw';
import { REASON_MAX, REASON_MIN } from '../actions/decisionRules';
import proposalsClientSrc from '../actions/proposalsClient.ts?raw';
import releaseClientSrc from '../actions/releaseClient.ts?raw';
import { RELEASE_DECIDE_ROLES, TWO_PERSON_NOTE, releaseState } from '../actions/releaseView';
import { RELEASE_APPROVAL_DOC } from '../components/decisionDocs';
import clientSrc from './client.ts?raw';

/**
 * Holds three things equal for release approval: what the API's models declare, what the
 * typed clients declare, and what `API_CONTRACT.md` lists. A field or a state word that is in
 * one and not in the others fails here, by name, instead of on a screen. For change proposals,
 * whose API is not in the tree yet, the clients and the contract are held equal to each other.
 *
 * The API's source is read when it is in the tree beside the front end. Without it, the
 * clients and the contract are still held equal to each other.
 */
const apiSources = import.meta.glob('../../../api/portal_api/{models/release,models/wire,models/portal,release,authorities}.py', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>;
const apiFile = (name: string) => Object.entries(apiSources).find(([path]) => path.endsWith(`/portal_api/${name}`))?.[1] ?? '';
const models = apiFile('models/release.py');
const wire = apiFile('models/wire.py');
const portal = apiFile('models/portal.py');
const rules = apiFile('release.py');
const authorities = apiFile('authorities.py');
const hasApi = models !== '' && rules !== '';

/** The fields a class of the API's models declares: its `    name: type` lines, up to the next top-level statement. */
function modelFields(source: string, className: string): string[] {
  const start = source.indexOf(`\nclass ${className}(BaseModel):`);
  if (start < 0) return [];
  const fields: string[] = [];
  for (const line of source.slice(start + 1).split('\n').slice(1)) {
    if (/^\S/.test(line)) break;
    const found = /^ {4}([a-z_][a-z0-9_]*)\s*:/.exec(line);
    if (found && found[1] !== 'model_config') fields.push(found[1]);
  }
  return fields;
}

/** The fields an interface declares at its first level, as a source text writes it. Comments and an index signature are not read. */
function interfaceFields(source: string, name: string): string[] {
  const text = source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  const start = text.search(new RegExp(`\\binterface ${name} \\{`));
  if (start === -1) throw new Error(`no interface ${name}`);
  const fields: string[] = [];
  let depth = 0;
  let expectName = false;
  for (let at = text.indexOf('{', start); at < text.length; at++) {
    const ch = text[at];
    if (ch === '{') {
      depth++;
      expectName = depth === 1;
    } else if (ch === '}') {
      if (--depth === 0) break;
    } else if (depth === 1 && ch === ';') {
      expectName = true;
    } else if (depth === 1 && expectName && ch === '[') {
      // An index signature names no field.
      expectName = false;
    } else if (depth === 1 && expectName && /\w/.test(ch)) {
      const found = /^(\w+)\??:/.exec(text.slice(at));
      if (found) fields.push(found[1]);
      expectName = false;
    }
  }
  return fields;
}

const sorted = (names: readonly string[]) => [...names].sort();

/** The answers of the read: [the class of the API's models, the interface of the client and of the contract]. */
const READ_SHAPES: readonly string[] = ['PendingApproval', 'ReleaseCell', 'ReleaseGate', 'ReleaseRegistration', 'ReleaseEvidence', 'ReleaseApproval'];

describe('the release approval shapes', () => {
  it.each(READ_SHAPES)('lists the same fields for %s in the client and in the contract', (name) => {
    expect(sorted(interfaceFields(contractSrc, name))).toEqual(sorted(interfaceFields(clientSrc, name)));
  });

  it.skipIf(!hasApi).each(READ_SHAPES)('reads every field the API’s %s declares, and no field it does not', (name) => {
    expect(modelFields(models, name).length).toBeGreaterThan(0);
    expect(sorted(interfaceFields(clientSrc, name))).toEqual(sorted(modelFields(models, name)));
  });

  it('lists the same fields for the body and the answer of a decision in the release client and in the contract', () => {
    for (const name of ['ReleaseDecisionInput', 'ReleaseDecisionResult']) {
      expect(sorted(interfaceFields(contractSrc, name))).toEqual(sorted(interfaceFields(releaseClientSrc, name)));
    }
  });

  it.skipIf(!hasApi)('sends exactly the fields the API’s body of a decision takes, which refuses any other', () => {
    expect(sorted(interfaceFields(releaseClientSrc, 'ReleaseDecisionInput'))).toEqual(sorted(modelFields(models, 'ReleaseDecisionInput')));
    expect(models).toMatch(/class ReleaseDecisionInput\(BaseModel\):[\s\S]*?model_config = \{"extra": "forbid"\}/);
  });

  it.skipIf(!hasApi)('reads of the answer of a decision only fields the API’s answer declares', () => {
    const declared = modelFields(models, 'ReleaseDecisionResult');
    for (const field of interfaceFields(releaseClientSrc, 'ReleaseDecisionResult')) expect(declared).toContain(field);
  });

  it.skipIf(portal === '')('reads of a release decision in the history only fields the API’s audit event declares', () => {
    const declared = modelFields(portal, 'AuditEvent');
    expect(declared.length).toBeGreaterThan(0);
    for (const field of interfaceFields(clientSrc, 'ReleaseDecisionEvent')) expect(declared).toContain(field);
    expect(sorted(interfaceFields(contractSrc, 'ReleaseDecisionEvent'))).toEqual(sorted(interfaceFields(clientSrc, 'ReleaseDecisionEvent')));
  });

  it.skipIf(wire === '' || !hasApi)('reads the five fields the API adds to the release evidence, and its word on the profile', () => {
    const added = ['pending_approval', 'release_evidence', 'release_approval', 'release_decisions', 'release_decisions_truncated'];
    for (const field of added) {
      expect(modelFields(wire, 'EvalRuns')).toContain(field);
      expect(interfaceFields(clientSrc, 'EvalRuns')).toContain(field);
      expect(interfaceFields(contractSrc, 'EvalRuns')).toContain(field);
    }
    expect(modelFields(wire, 'UserInfo')).toContain('can_approve_release');
    expect(modelFields(wire, 'UserInfo')).toContain('portal_role');
    for (const field of ['can_approve_release', 'portal_role']) {
      expect(interfaceFields(clientSrc, 'CurrentUser')).toContain(field);
      expect(interfaceFields(contractSrc, 'CurrentUser')).toContain(field);
    }
  });

  it.skipIf(!hasApi)('has wording for every state of the API, and for no state the API does not send', () => {
    const literal = /^ReleaseApprovalState = Literal\[([^\]]*)\]$/m.exec(models);
    expect(literal).not.toBeNull();
    const words = [...(literal?.[1] ?? '').matchAll(/"([a-z_]+)"/g)].map((match) => match[1]);
    expect(sorted(words)).toEqual(['no_pipeline', 'none', 'not_active', 'not_decidable', 'not_readable', 'waiting']);
    const pending = { execution_id: '11111111-2222-4333-8444-555555555555' };
    for (const word of words) {
      expect(releaseState({ release_approval: { state: word }, pending_approval: word === 'waiting' ? pending : null })).toBe(word);
    }
    // The contract names the same words.
    const line = contractSrc.split('\n').find((candidate) => /^\s*state: string;/.test(candidate) && candidate.includes("'waiting'")) ?? '';
    expect(sorted([...line.matchAll(/'([a-z_]+)'/g)].map((match) => match[1]))).toEqual(sorted(words));
  });

  it.skipIf(!hasApi)('asks for a reason of the length the API takes, and states the window of the two-person rule the API applies', () => {
    const bounds = /^REASON_MIN, REASON_MAX = (\d+), (\d+)$/m.exec(rules);
    expect(bounds?.slice(1).map(Number)).toEqual([REASON_MIN, REASON_MAX]);
    const days = /^PROPOSER_WINDOW_DAYS = (\d+)$/m.exec(rules)?.[1];
    expect(days).toBe('30');
    expect(TWO_PERSON_NOTE).toContain(`in the last ${days} days`);
    expect(RELEASE_APPROVAL_DOC.join(' ')).toContain(`in the last ${days} days`);
  });

  it.skipIf(authorities === '' || !/^RELEASE_APPROVER_ROLES = /m.test(authorities))('names the roles the API lets decide a release', () => {
    // The API gives the release the roles that decide a registration.
    expect(authorities).toMatch(/^RELEASE_APPROVER_ROLES = APPROVER_ROLES$/m);
    const approvers = /^APPROVER_ROLES = frozenset\(\{([^}]*)\}\)/m.exec(authorities);
    expect(sorted([...(approvers?.[1] ?? '').matchAll(/"([a-z_]+)"/g)].map((match) => match[1]))).toEqual(sorted(RELEASE_DECIDE_ROLES));
  });

  it.skipIf(!hasApi)('addresses a decision as the API’s route takes it: the cell’s agent id in the path', () => {
    expect(models).toContain('# What a decision is addressed to: POST /agents/{cell.agent_id}/release/approve or /reject,');
    expect(releaseClientSrc).toContain("const path = (agentId: string, suffix = '') => `/agents/${encodeURIComponent(agentId)}/release${suffix}`;");
    expect(contractSrc).toContain('| 52 | POST | `/agents/{cell agent id}/release/approve` | `ReleaseDecisionInput` | `ReleaseDecisionResult` |');
    expect(contractSrc).toContain('| 53 | POST | `/agents/{cell agent id}/release/reject` | `ReleaseDecisionInput` | `ReleaseDecisionResult` |');
  });
});

describe('the change proposal shapes', () => {
  const SHAPES = ['Proposal', 'ProposalChange', 'ProposalCheck', 'ChangeDescriptor', 'ProposalInput', 'ProposalCreated', 'ProposalDecision'];

  it.each(SHAPES)('lists the same fields for %s in the proposals client and in the contract', (name) => {
    expect(sorted(interfaceFields(contractSrc, name))).toEqual(sorted(interfaceFields(proposalsClientSrc, name)));
  });

  it('lists the six requests in the contract as the client makes them', () => {
    for (const row of [
      '| 54 | GET | `/proposals` |',
      '| 55 | GET | `/proposals/{proposal_id}` |',
      '| 56 | POST | `/proposals` | `ProposalInput` |',
      '| 57 | POST | `/proposals/{proposal_id}/approve` | `{ reason }` |',
      '| 58 | POST | `/proposals/{proposal_id}/reject` | `{ reason }` |',
      '| 59 | POST | `/proposals/{proposal_id}/withdraw` | `{ reason }` |',
    ]) {
      expect(contractSrc).toContain(row);
    }
    expect(proposalsClientSrc).toContain("const path = (proposalId: string, suffix = '') => `/proposals/${encodeURIComponent(proposalId)}${suffix}`;");
  });

  it('reads the two words of the profile that say who may propose and who may decide', () => {
    for (const field of ['can_propose', 'can_decide_proposals']) {
      expect(interfaceFields(clientSrc, 'CurrentUser')).toContain(field);
      expect(interfaceFields(contractSrc, 'CurrentUser')).toContain(field);
    }
  });
});
