// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import contractSrc from '../../API_CONTRACT.md?raw';
import { AUTHORITY_RULES, REASON_MAX, REASON_MIN, refusalRule } from '../actions/decisionRules';
import { LIST_CUT_NOTE, LIST_SCOPE_NOTE } from '../actions/Proposals';
import { LIST_TRUNCATED_HEADER, PROPOSALS_NOT_ACTIVE_DETAIL } from '../actions/proposalsClient';
import proposalsClientSrc from '../actions/proposalsClient.ts?raw';
import { STATE_OPTIONS, proposalState } from '../actions/proposalView';
import releaseClientSrc from '../actions/releaseClient.ts?raw';
import { RECEIPT_RULE, RELEASE_DECIDE_ROLES, TWO_PERSON_NOTE, beforeApproval, releaseState } from '../actions/releaseView';
import { RELEASE_APPROVAL_DOC } from '../components/decisionDocs';
import clientSrc from './client.ts?raw';

/**
 * Holds three things equal for release approval and for change proposals: what the API's
 * models declare, what the typed clients declare, and what `API_CONTRACT.md` lists. A field
 * or a state word that is in one and not in the others fails here, by name, instead of on a
 * screen.
 *
 * The API's source is read when it is in the tree beside the front end. Without it, the
 * clients and the contract are still held equal to each other.
 */
const apiSources = import.meta.glob(
  '../../../api/portal_api/{models/release,models/proposals,models/wire,models/portal,mappers/proposals,release,proposals,authorities}.py',
  { query: '?raw', import: 'default', eager: true },
) as Record<string, string>;
const apiContracts = import.meta.glob('../../../api/PROPOSALS_CONTRACT.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const proposalsContract = Object.values(apiContracts)[0] ?? '';
const apiFile = (name: string) => Object.entries(apiSources).find(([path]) => path.endsWith(`/portal_api/${name}`))?.[1] ?? '';
const models = apiFile('models/release.py');
const wire = apiFile('models/wire.py');
const portal = apiFile('models/portal.py');
const rules = apiFile('release.py');
const authorities = apiFile('authorities.py');
const proposalModels = apiFile('models/proposals.py');
const proposalRules = apiFile('proposals.py');
const proposalMapper = apiFile('mappers/proposals.py');
const hasApi = models !== '' && rules !== '';
const hasProposalsApi = proposalModels !== '' && proposalRules !== '';

/**
 * The fields a class of the API's models declares: its `    name: type` lines, up to the next
 * top-level statement. `base` is the class it is derived from, as its head names it.
 */
function modelFields(source: string, className: string, base = 'BaseModel'): string[] {
  const start = source.indexOf(`\nclass ${className}(${base}):`);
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
const READ_SHAPES: readonly string[] = ['PendingApproval', 'ReleaseCell', 'ReleaseGate', 'ReleaseRegistration', 'ReleaseEvidence', 'ReleaseApproval', 'ReleasePause'];

/**
 * Fields the front end reads whose absence it tolerates, one by one: an API that does not
 * declare one (a build before the field) is still held equal in everything else. Each is read
 * so that its absence claims nothing. As soon as the API declares the field it is held equal
 * like every other, and a field the API declares under another name fails below, by that name.
 */
const AWAITED: Record<string, readonly string[]> = {
  // What the execution that waits deployed before the approval (REL-WEB-1).
  PendingApproval: ['deployed_before'],
};

describe('the release approval shapes', () => {
  it.each(READ_SHAPES)('lists the same fields for %s in the client and in the contract', (name) => {
    expect(sorted(interfaceFields(contractSrc, name))).toEqual(sorted(interfaceFields(clientSrc, name)));
  });

  it.skipIf(!hasApi).each(READ_SHAPES)('reads every field the API’s %s declares, and no field it does not', (name) => {
    const api = modelFields(models, name);
    expect(api.length).toBeGreaterThan(0);
    // A field the front end awaits counts only once the API declares it.
    const awaited = (AWAITED[name] ?? []).filter((field) => !api.includes(field));
    expect(sorted(interfaceFields(clientSrc, name).filter((field) => !awaited.includes(field)))).toEqual(sorted(api));
  });

  it('tolerates the absence only of fields the client declares, reads them so that their absence claims nothing, and names each in the contract', () => {
    for (const [name, fields] of Object.entries(AWAITED)) {
      for (const field of fields) {
        expect(interfaceFields(clientSrc, name)).toContain(field);
        expect(interfaceFields(contractSrc, name)).toContain(field);
      }
    }
    expect(Object.keys(AWAITED)).toEqual(['PendingApproval']);
    // Without the field nothing is said of what was deployed before the approval, and never that nothing was.
    expect(beforeApproval({ execution_id: '11111111-2222-4333-8444-555555555555' })).toBeNull();
    expect(contractSrc).toContain('**An API that does not send `deployed_before`**');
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
    expect(sorted(words)).toEqual(['no_pipeline', 'none', 'not_active', 'not_decidable', 'not_readable', 'paused_elsewhere', 'waiting']);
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

/** The rule ids a module of the API assigns to a name as `NAME = frozenset({...})`, sorted. Null when it assigns none. */
function ruleIdsOf(source: string, name: string): string[] | null {
  const found = new RegExp(`^${name} = frozenset\\(\\{([^}]*)\\}\\)`, 'm').exec(source);
  return found ? [...found[1].matchAll(/"([A-Z]+-\d{2})"/g)].map((match) => match[1]).sort() : null;
}

describe('the rules whose refusal is about who asks', () => {
  it('are named by the rule id that ends the API’s sentence', () => {
    expect(refusalRule('the person who made a proposal cannot approve or reject it; a second person decides (PRO-03-N)')).toBe('PRO-03');
    expect(refusalRule('the evaluation gate of this execution is Failed; an approval needs it to have succeeded (REL-04-N)')).toBe('REL-04');
    // A rule that held, a sentence without a rule and no sentence at all name none.
    for (const text of ['the role may decide (REL-01-P)', 'Workstream not found', '', null, undefined]) expect(refusalRule(text)).toBeNull();
    expect([...AUTHORITY_RULES].sort()).toEqual(['PRO-01', 'PRO-02', 'PRO-03', 'PRO-07', 'REL-01', 'REL-03']);
  });

  // The API names them in one line of each rules module, for a client's tests to read.
  it.skipIf(ruleIdsOf(rules, 'AUTHORITY_RULES') === null || ruleIdsOf(proposalRules, 'AUTHORITY_RULES') === null)('are the API’s own two lists, of a release and of a proposal', () => {
    const api = [...(ruleIdsOf(rules, 'AUTHORITY_RULES') ?? []), ...(ruleIdsOf(proposalRules, 'AUTHORITY_RULES') ?? [])].sort();
    expect(api).toEqual([...AUTHORITY_RULES].sort());
  });

  // The one rule by which the API takes no approval for what the pipeline is: the page words it by that id.
  it.skipIf(!rules.includes('\nRECEIPT_REQUIRED = (\n'))('names the rule of a pipeline that takes its approval only with a release receipt as the API’s two sentences end', () => {
    const sentenceOf = (name: string): string => {
      const found = new RegExp(`^${name} = \\(\\n((?:    ".*"\\n)+)\\)$`, 'm').exec(rules);
      return [...(found?.[1] ?? '').matchAll(/^ {4}"(.*)"$/gm)].map((match) => match[1]).join('');
    };
    for (const name of ['RECEIPT_REQUIRED', 'RECEIPT_NOT_KNOWN']) {
      const sentence = sentenceOf(name);
      expect(sentence).not.toBe('');
      expect(refusalRule(sentence)).toBe(RECEIPT_RULE);
      // Both leave a rejection open, which is what the page offers beside them.
      expect(sentence).toContain('; a rejection can (REL-05-N)');
    }
    // No other sentence of the API's rules ends on that id, and it is no rule about who asks.
    expect(rules.match(/\(REL-05-N\)/g)).toHaveLength(2);
    expect(AUTHORITY_RULES.has(RECEIPT_RULE)).toBe(false);
    expect(ruleIdsOf(rules, 'AUTHORITY_RULES')).not.toContain(RECEIPT_RULE);
  });

  it('reads a list of rule ids from the API’s source as it is written, and nothing from a comment', () => {
    const sample = ['# AUTHORITY_RULES = frozenset({"REL-09"})', 'AUTHORITY_RULES = frozenset({"REL-03", "REL-01"})', ''].join('\n');
    expect(ruleIdsOf(sample, 'AUTHORITY_RULES')).toEqual(['REL-01', 'REL-03']);
    expect(ruleIdsOf(sample, 'RULES')).toBeNull();
    expect(ruleIdsOf('', 'AUTHORITY_RULES')).toBeNull();
  });
});

describe('the change proposal shapes', () => {
  const SHAPES = ['Proposal', 'ProposalChange', 'ProposalCheckTotals', 'ProposalCheck', 'ProposalCheckGateway', 'ChangeDescriptor', 'ProposalInput', 'ProposalCreated', 'ProposalDecision'];

  it.each(SHAPES)('lists the same fields for %s in the proposals client and in the contract', (name) => {
    expect(sorted(interfaceFields(contractSrc, name))).toEqual(sorted(interfaceFields(proposalsClientSrc, name)));
  });

  // The three answers: every field the API's model declares is one the client declares, and no other.
  it.skipIf(!hasProposalsApi).each(['Proposal', 'ProposalCreated', 'ProposalDecision'])('reads every field the API’s %s declares, and no field it does not', (name) => {
    expect(modelFields(proposalModels, name).length).toBeGreaterThan(0);
    expect(sorted(interfaceFields(proposalsClientSrc, name))).toEqual(sorted(modelFields(proposalModels, name)));
  });

  it.skipIf(!hasProposalsApi)('sends exactly the fields the API’s body of a proposal takes, which refuses any other', () => {
    // The API's body is one of two classes on a common base, told apart by the kind.
    const base = modelFields(proposalModels, '_ProposalInput');
    expect(base.length).toBeGreaterThan(0);
    for (const kind of ['PolicyModeInput', 'ToolSubscriptionInput']) {
      const own = modelFields(proposalModels, kind, '_ProposalInput');
      expect(own.length).toBeGreaterThan(0);
      expect(sorted(interfaceFields(proposalsClientSrc, 'ProposalInput'))).toEqual(sorted([...new Set([...base, ...own])]));
    }
    expect(proposalModels).toMatch(/class _ProposalInput\(BaseModel\):\s*model_config = \{"extra": "forbid"\}/);
  });

  // The check of a promotion is a stored document, which the API's contract describes in its own interface.
  it.skipIf(proposalsContract === '')('reads every field the API’s contract lists for the check of a promotion', () => {
    expect(sorted(interfaceFields(proposalsClientSrc, 'ProposalCheck'))).toEqual(sorted(interfaceFields(proposalsContract, 'ProposalCheck')));
    expect(sorted(interfaceFields(proposalsContract, 'Proposal'))).toEqual(sorted(interfaceFields(proposalsClientSrc, 'Proposal')));
  });

  it('knows the four statuses the API sends, and names no other in the contract', () => {
    const line = contractSrc.split('\n').find((candidate) => /^\s*status: string;/.test(candidate) && candidate.includes("'proposed'")) ?? '';
    expect(sorted([...line.matchAll(/'([a-z_]+)'/g)].map((match) => match[1]))).toEqual(['approved', 'proposed', 'rejected', 'withdrawn']);
    // The word of an earlier design for an approval is not one of them, in the contract or in the client.
    expect(contractSrc).not.toMatch(/'descriptor' reads as approved|'descriptor' \| 'approved'/);
    expect(proposalsClientSrc).not.toMatch(/`descriptor` is read as approved|`descriptor` or `approved`/);
    // The stale statement that the API was not in the tree is gone, and the API's own contract is named.
    expect(contractSrc).not.toContain('was not in the tree');
    expect(contractSrc).toContain('`../api/PROPOSALS_CONTRACT.md`');
  });

  it.skipIf(!hasProposalsApi)('names the statuses, the sentence of a deployment that takes no proposals and the header of a cut list as the API does', () => {
    // The API assigns the four statuses in one line, and lists them as STATUSES.
    const assigned = /^PROPOSED, APPROVED, REJECTED, WITHDRAWN = (.+)$/m.exec(proposalRules)?.[1] ?? '';
    expect([...assigned.matchAll(/"([a-z_]+)"/g)].map((match) => match[1])).toEqual(STATE_OPTIONS.map((option) => option.value));
    for (const status of STATE_OPTIONS) expect(proposalState(status.value)).toBe(status.value);
    expect(/^NOT_ACTIVE = "([^"]+)"$/m.exec(proposalMapper)?.[1]).toBe(PROPOSALS_NOT_ACTIVE_DETAIL);
    const header = /^LIST_TRUNCATED_HEADER = "([^"]+)"$/m.exec(proposalMapper)?.[1];
    // An API that cuts no list names no such header, and there is nothing to compare with.
    if (header !== undefined) expect(header.toLowerCase()).toBe(LIST_TRUNCATED_HEADER);
    // The two bounds the page names where a list was cut are the API's own.
    const total = /^LIST_TOTAL = (\d+)$/m.exec(proposalRules)?.[1];
    const counted = /^COUNT_LIMIT = (\d+)$/m.exec(proposalRules)?.[1];
    if (total !== undefined) expect(LIST_CUT_NOTE).toContain(`It lists at most ${Number(total).toLocaleString('en-US')} proposals`);
    if (counted !== undefined) expect(LIST_CUT_NOTE).toContain(`looks at the newest ${Number(counted).toLocaleString('en-US')} of each Workstream`);
    // And the number of a Workstream's newest proposals a list holds, which the page says under every list.
    const listed = /^LIST_LIMIT = (\d+)$/m.exec(proposalRules)?.[1];
    if (listed !== undefined) expect(LIST_SCOPE_NOTE).toContain(`the list holds the newest ${Number(listed).toLocaleString('en-US')} proposals`);
  });

  it('lists the seven requests in the contract, and the six the client makes', () => {
    for (const row of [
      '| 54 | GET | `/proposals` |',
      '| 55 | GET | `/proposals/{proposal_id}` |',
      '| 56 | POST | `/proposals` | `ProposalInput` |',
      '| 57 | POST | `/proposals/{proposal_id}/approve` | `{ reason }` |',
      '| 58 | POST | `/proposals/{proposal_id}/reject` | `{ reason }` |',
      '| 59 | POST | `/proposals/{proposal_id}/withdraw` | `{ reason }` |',
      // The download the API serves. The front end writes the same file from the proposal and does not call it.
      '| 60 | GET | `/proposals/{proposal_id}/descriptor` | none |',
    ]) {
      expect(contractSrc).toContain(row);
    }
    expect(proposalsClientSrc).not.toContain('/descriptor');
    expect(proposalsClientSrc).toContain("const path = (proposalId: string, suffix = '') => `/proposals/${encodeURIComponent(proposalId)}${suffix}`;");
  });

  it('reads the two words of the profile that say who may propose and who may decide', () => {
    for (const field of ['can_propose', 'can_decide_proposals']) {
      expect(interfaceFields(clientSrc, 'CurrentUser')).toContain(field);
      expect(interfaceFields(contractSrc, 'CurrentUser')).toContain(field);
    }
  });
});
