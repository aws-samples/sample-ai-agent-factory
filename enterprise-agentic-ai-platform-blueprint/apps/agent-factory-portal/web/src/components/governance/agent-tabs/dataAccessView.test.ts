// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import type { AgentDataAccess } from '../../../api/client';
import {
  AGENT_DATA_ACCESS_DETAIL,
  AGENT_DATA_ACCESS_NO_DETAIL,
  AGENT_DATA_ACCESS_NOT_READABLE,
  AGENT_DATA_ACCESS_NOT_REGISTERED,
} from '../../../api/wireFixtures';
import tabSrc from './DataAccessTab.tsx?raw';
import viewSrc from './dataAccessView.ts?raw';
import {
  CODE_ARTIFACT_NOTE,
  CONDITIONAL_NOTE,
  DATA_ACCESS_DETAIL_BY_TENANT_ROLES,
  DATA_ACCESS_DETAIL_NOTE,
  DATA_ACCESS_DETAIL_ROLES,
  DATA_ACCESS_KEPT_MINUTES,
  DATA_ACCESS_NOT_READABLE_FALLBACK,
  DATA_ACCESS_RISK_NOTE,
  DATA_ACCESS_SCOPE_NOTE,
  DATA_ACCESS_STALE_NOTE,
  DEFAULT_LIMITS,
  GUARDRAIL_NOT_KNOWN,
  LIMITS_HEADING,
  NONE_DECLARED,
  NOT_COMPARED,
  NOT_COMPARED_NOTE,
  NOT_JUDGED_NOTE,
  NOT_KNOWN,
  NO_FINDING_NOTE,
  NO_REGISTRATION_FINDING_NOTE,
  NO_REGISTRATION_NOTE,
  NO_STORE_NAMED,
  NO_TAG_READ,
  PARTIAL_FINDING_NOTE,
  UNSTATED_FINDING_NOTE,
  UPPER_BOUND_NOTE,
  accessLabel,
  basisText,
  classificationLabel,
  comparisonOf,
  declaredView,
  findingRows,
  guardrailLines,
  kindCounts,
  kindCountsText,
  kindLabel,
  limitsList,
  memoryRows,
  noFindingText,
  notReadableText,
  policiesReadText,
  showsDetail,
  storeRows,
  unboundedKinds,
  unboundedText,
  withheldText,
} from './dataAccessView';

// The API's own lists of roles, when its source is in the tree beside the front end.
const apiSources = import.meta.glob('../../../../../api/portal_api/authorities.py', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const apiAuthorities = Object.values(apiSources)[0] ?? '';

/** The roles a module of the API assigns to a name as `NAME = frozenset({...})`, sorted. Empty when it assigns none. */
function rolesOf(source: string, name: string): string[] {
  const found = new RegExp(`^${name} = frozenset\\(\\{([^}]*)\\}\\)`, 'm').exec(source);
  return found ? [...found[1].matchAll(/"([a-z_]+)"/g)].map((match) => match[1]).sort() : [];
}

// A placeholder account id: one repeated digit, as the repository's leak guard requires.
const ACCOUNT = '1'.repeat(12);
const ROLE_ARN = `arn:aws:iam::${ACCOUNT}:role/travel-agent-runtime`;
const ASSETS_BUCKET = `arn:aws:s3:::cdk-assets-${ACCOUNT}-eu-west-1`;
const KB_ARN = `arn:aws:bedrock:eu-west-1:${ACCOUNT}:knowledge-base/KB1`;
const MEMORY_ARN = `arn:aws:bedrock-agentcore:eu-west-1:${ACCOUNT}:memory/trips-AbCd`;

/** The answer the design gives for the travel agent, with one knowledge base added. */
const DOCUMENT: AgentDataAccess = {
  agent_id: 'a1',
  assessed_at: '2026-11-29T10:00:00Z',
  readable: true,
  detail: null,
  details_shown: true,
  declared: { data_classification: 'internal', memory_id: null, registered: true },
  observed: {
    basis: 'identity policies of the Runtime’s execution role',
    role_arn: ROLE_ARN,
    policies_read: 1,
    policies_truncated: false,
    unbounded: [],
    stores: [
      { kind: 's3_bucket', resource: ASSETS_BUCKET, access: 'read', conditional: false, label: 'code_artifact', classification: null, declared: null },
      { kind: 'knowledge_base', resource: KB_ARN, access: 'read', conditional: true, label: null, classification: 'restricted', declared: null },
    ],
    memory: [],
    guardrail: { state: 'named', count: 1, sensitive_information: { pii_entity_types: 8, blocked: 5, anonymized: 3, regexes: 3 } },
  },
  findings: [],
  limits: [
    'Deny statements, conditions, permissions boundaries and organization policies were not evaluated.',
    'Data reached by a tool behind the Tool Gateway is reached with the tool’s identity and is not listed.',
  ],
};

describe('the limits of the comparison', () => {
  it('shows the API’s list as sent, once each', () => {
    expect(limitsList(DOCUMENT.limits)).toEqual(DOCUMENT.limits);
    expect(limitsList([' One limit. ', 'One limit.', '', null])).toEqual(['One limit.']);
  });

  it('is never empty: without a list from the API the page names the limits itself', () => {
    for (const absent of [undefined, null, [], ['', '  ']]) {
      expect(limitsList(absent)).toBe(DEFAULT_LIMITS);
    }
    expect(DEFAULT_LIMITS.length).toBeGreaterThanOrEqual(3);
    expect(DEFAULT_LIMITS.join(' ')).toContain('Deny statements, conditions, permissions boundaries and organization policies were not evaluated.');
    expect(DEFAULT_LIMITS.join(' ')).toContain('reached with the tool’s identity and is not listed');
  });

  it('masks an account id in a limit the API sends', () => {
    expect(limitsList([`Stores in account ${ACCOUNT} were not read.`])).toEqual(['Stores in account ••••1111 were not read.']);
  });

  it('is on the page whatever the findings are: the list is rendered outside every condition', () => {
    const card = tabSrc.slice(tabSrc.indexOf('{/* Always shown, with or without findings'));
    expect(card).toContain('<h3 className={H3}>Not covered by this comparison</h3>');
    expect(card).toContain('{limitsList(data.limits).map((limit) => (');
    // The card opens straight after the comment: no `&&` and no ternary stands in front of it.
    expect(card).toMatch(/^\{\/\* Always shown[^\n]*\*\/\}\n\s*<div className=\{`\$\{CARD\} p-4`\}>\n\s*<h3 className=\{H3\}>Not covered by this comparison<\/h3>/);
    expect(tabSrc.match(/limitsList\(/g)).toHaveLength(1);
    // It comes after the findings, and the findings' own empty state does not replace it.
    expect(tabSrc.indexOf('{findings.length === 0 ? (')).toBeLessThan(tabSrc.indexOf('limitsList(data.limits)'));
  });
});

describe('what is declared', () => {
  it('shows the classification and the Memory the registration declares', () => {
    expect(declaredView({ data_classification: 'confidential', memory_id: 'trips-AbCd', registered: true })).toEqual({
      note: null,
      rows: [
        { label: 'Data classification', value: 'Confidential', missing: false },
        { label: 'Memory', value: 'trips-AbCd', missing: false },
      ],
    });
  });

  it('says "None declared" for what the registration leaves out, never a guess', () => {
    expect(declaredView({ data_classification: null, memory_id: null, registered: true }).rows).toEqual([
      { label: 'Data classification', value: NONE_DECLARED, missing: true },
      { label: 'Memory', value: NONE_DECLARED, missing: true },
    ]);
  });

  it('says once that an agent with no registration declares nothing', () => {
    expect(declaredView({ data_classification: null, memory_id: null, registered: false })).toEqual({ note: NO_REGISTRATION_NOTE, rows: [] });
    expect(NO_REGISTRATION_NOTE).toContain('Only what its role can reach is shown.');
    // The twin: a registered agent has its rows and no such note.
    expect(declaredView(DOCUMENT.declared).note).toBeNull();
  });

  it('says so when the API sent nothing about what is declared', () => {
    expect(declaredView(null)).toEqual({ note: 'The API sent nothing about what is declared.', rows: [] });
    expect(declaredView(undefined).rows).toEqual([]);
  });

  it('words the four classifications, and shows another value as recorded', () => {
    expect(['public', 'Internal', 'CONFIDENTIAL', 'restricted'].map(classificationLabel)).toEqual(['Public', 'Internal', 'Confidential', 'Restricted']);
    expect(classificationLabel('secret-ish')).toBe('secret-ish');
    expect(classificationLabel('constructor')).toBe('constructor');
    expect(classificationLabel('')).toBeNull();
    expect(classificationLabel(null)).toBeNull();
  });
});

describe('what was observed', () => {
  it('says what it rests on and that it is an upper bound', () => {
    expect(basisText(DOCUMENT.observed)).toBe(`Observed is taken from identity policies of the Runtime’s execution role. ${UPPER_BOUND_NOTE}`);
    expect(basisText(null)).toBe(`Observed is taken from the identity policies of the role the Runtime runs as. ${UPPER_BOUND_NOTE}`);
    expect(UPPER_BOUND_NOTE).toBe('It is an upper bound: what the policies allow, not what the agent did.');
  });

  it('counts the policies that were read, and says when the role carries more', () => {
    expect(policiesReadText({ policies_read: 1 })).toBe('1 policy read');
    expect(policiesReadText({ policies_read: 4 })).toBe('4 policies read');
    expect(policiesReadText({ policies_read: 20, policies_truncated: true })).toBe(
      '20 policies read. The role carries more policies than were read, so what is listed can be incomplete.',
    );
    expect(policiesReadText({ policies_read: 0 })).toBe('0 policies read');
    expect(policiesReadText(null)).toBe(NOT_KNOWN);
    expect(policiesReadText({})).toBe(NOT_KNOWN);
  });

  it('names the kinds of store and what the policies allow on them', () => {
    expect(['s3_bucket', 'knowledge_base', 'memory', 'dynamodb_table', 'secret'].map((k) => kindLabel(k))).toEqual([
      'S3 bucket',
      'Knowledge base',
      'AgentCore Memory',
      'DynamoDB table',
      'Secret',
    ]);
    expect(kindLabel('s3_bucket', true)).toBe('S3 buckets');
    expect(kindLabel('vector_index')).toBe('Vector index');
    expect(kindLabel('constructor')).toBe('Constructor');
    expect(kindLabel('')).toBe('Store of an unnamed kind');
    expect(accessLabel('read')).toBe('Read');
    expect(accessLabel('WRITE')).toBe('Write');
    expect(accessLabel('read_write')).toBe('Read and write');
    expect(accessLabel('list_only')).toBe('List only');
    expect(accessLabel(null)).toBe('Not said');
  });
});

describe('the stores by kind', () => {
  it('uses the API’s own counts, and leaves out a kind with none', () => {
    const counts = kindCounts({ counts: { knowledge_base: 2, s3_bucket: 1, memory: 0 } }, false);
    expect(counts?.map((c) => [c.key, c.count])).toEqual([['s3_bucket', 1], ['knowledge_base', 2]]);
    expect(kindCountsText(counts)).toBe('1 S3 bucket, 2 knowledge bases');
  });

  it('counts the stores it was sent when the API sends no counts', () => {
    expect(kindCountsText(kindCounts(DOCUMENT.observed, true))).toBe('1 S3 bucket, 1 knowledge base');
  });

  it('keeps the names of the services as they are written, and names a kind it does not know after its count', () => {
    expect(kindCountsText(kindCounts({ counts: { memory: 1, dynamodb_table: 2, secret: 1, vector_index: 3 } }, false))).toBe(
      '1 AgentCore Memory, 2 DynamoDB tables, 1 secret, 3 of the kind “vector index”',
    );
  });

  it('says that the policies name no store only when that is known', () => {
    expect(kindCountsText(kindCounts({ stores: [] }, true))).toBe(NO_STORE_NAMED);
    expect(kindCountsText(kindCounts({ counts: {} }, false))).toBe(NO_STORE_NAMED);
    expect(kindCountsText(kindCounts({ counts: { s3_bucket: 0 } }, false))).toBe(NO_STORE_NAMED);
  });

  it('says "Not known" to a role that was sent neither the stores nor their counts: never "none"', () => {
    expect(kindCounts({ stores: [] }, false)).toBeNull();
    expect(kindCounts({}, false)).toBeNull();
    expect(kindCounts(null, true)).toBeNull();
    expect(kindCountsText(null)).toBe(NOT_KNOWN);
  });
});

describe('a reach the policies do not bound', () => {
  it('names the kinds, whether the API sends words or objects', () => {
    expect(unboundedKinds(['s3', 'knowledge_base', 'memory'])).toEqual(['S3 buckets', 'knowledge bases', 'AgentCore Memory resources']);
    expect(unboundedKinds([{ kind: 's3_bucket', reason: 'wildcard_resource' }, { service: 'bedrock' }, 's3'])).toEqual(['S3 buckets', 'knowledge bases']);
    expect(unboundedKinds(['dynamodb_table', 'vector_index'])).toEqual(['DynamoDB tables', 'vector index']);
  });

  it('says that the listed stores are then not the whole reach', () => {
    expect(unboundedText(['s3'])).toBe(
      'Not bounded by the role’s policies: S3 buckets. The policies allow every one of them, so the stores listed here are not the whole reach.',
    );
  });

  it('says nothing when nothing is unbounded', () => {
    for (const none of [[], null, undefined, [null, '', {}, 3]]) {
      expect(unboundedText(none)).toBeNull();
    }
    expect(unboundedText('s3' as unknown as unknown[])).toBeNull();
  });
});

describe('the guardrail', () => {
  it('states that a sensitive-information policy is present, with its counts, and does not judge it', () => {
    expect(guardrailLines(DOCUMENT.observed?.guardrail)).toEqual([
      'The role’s policies name 1 guardrail.',
      'A sensitive-information policy is present: 8 types of personal data (5 blocked, 3 anonymized) and 3 regular expressions.',
      NOT_JUDGED_NOTE,
    ]);
    const text = guardrailLines(DOCUMENT.observed?.guardrail).join(' ');
    expect(text).not.toMatch(/adequate|sufficient|compliant|protected|safe/i);
    expect(NOT_JUDGED_NOTE).toBe('Whether that policy is enough for the declared classification is not judged here.');
  });

  it('states that none is present when the named guardrails hold none', () => {
    expect(guardrailLines({ state: 'named', count: 1, sensitive_information: null })).toEqual(['The role’s policies name 1 guardrail.', 'It holds no sensitive-information policy.']);
    expect(guardrailLines({ state: 'named', count: 2, sensitive_information: null })).toEqual([
      'The role’s policies name 2 guardrails.',
      'None of them holds a sensitive-information policy.',
    ]);
  });

  it('says nothing about a policy the API said nothing about', () => {
    expect(guardrailLines({ state: 'named', count: 1 })).toEqual(['The role’s policies name 1 guardrail.']);
    expect(guardrailLines({ state: 'named' })).toEqual(['The role’s policies name one or more guardrails.']);
    expect(guardrailLines({ state: 'named', count: 1, sensitive_information: {} })).toEqual([
      'The role’s policies name 1 guardrail.',
      'A sensitive-information policy is present.',
      NOT_JUDGED_NOTE,
    ]);
  });

  it('says that the policies name no guardrail', () => {
    expect(guardrailLines({ state: 'none' })).toEqual(['The role’s policies name no guardrail.']);
  });

  it('shows the API’s sentence for a guardrail that cannot be attributed from the cell, and raises nothing of its own', () => {
    expect(guardrailLines({ state: 'not_attributable', detail: 'Applied at the inference gateway, not attributable from the cell.' })).toEqual([
      'Applied at the inference gateway, not attributable from the cell.',
    ]);
    expect(guardrailLines({ state: 'not_attributable' })).toEqual([GUARDRAIL_NOT_KNOWN]);
    expect(guardrailLines({ state: '' })).toEqual([GUARDRAIL_NOT_KNOWN]);
  });

  it('is "Not known" on the page when the API sent nothing about guardrails', () => {
    expect(guardrailLines(null)).toEqual([]);
    expect(guardrailLines(undefined)).toEqual([]);
    expect(tabSrc).toContain('<span className="text-slate-600">{NOT_KNOWN}</span>');
  });
});

describe('the stores the policies name', () => {
  it('lists them to a role the API says is shown them, with the ARN kept whole for the copy button', () => {
    const rows = storeRows(DOCUMENT.observed, true);
    expect(rows.map((r) => [r.kind, r.resource, r.access, r.classification])).toEqual([
      ['S3 bucket', ASSETS_BUCKET, 'Read', NOT_COMPARED],
      ['Knowledge base', KB_ARN, 'Read', 'Restricted'],
    ]);
  });

  it('lists nothing to a role that is not shown them, even if rows were sent', () => {
    expect(storeRows(DOCUMENT.observed, false)).toEqual([]);
    expect(showsDetail({ details_shown: true })).toBe(true);
    for (const flag of [false, undefined, null, 'true', 1]) {
      expect(showsDetail({ details_shown: flag })).toBe(false);
    }
  });

  it('marks the bucket of the Runtime’s own code, which takes part in no finding', () => {
    const [code] = storeRows(DOCUMENT.observed, true);
    expect(code.notes).toEqual([CODE_ARTIFACT_NOTE]);
    expect(code.classification).toBe(NOT_COMPARED);
    expect(CODE_ARTIFACT_NOTE).toContain('It takes part in no finding.');
  });

  it('says that a condition was not evaluated, and whether the registration names the store', () => {
    const [, kb] = storeRows(DOCUMENT.observed, true);
    expect(kb.notes).toEqual([CONDITIONAL_NOTE]);
    const rows = storeRows({ stores: [{ kind: 'memory', resource: MEMORY_ARN, access: 'write', declared: false }, { kind: 'memory', declared: true }] }, true);
    expect(rows[0].notes).toEqual(['Not named by the registration.']);
    expect(rows[1].notes).toEqual(['Named by the registration.']);
    expect(rows[1].resource).toBeNull();
  });

  it('does not word a store with no tag read as unclassified by decision', () => {
    const rows = storeRows({ stores: [{ kind: 's3_bucket', resource: 'arn:aws:s3:::reports', access: 'read', classification: null }] }, true);
    expect(rows[0].classification).toBe(NO_TAG_READ);
    expect(NO_TAG_READ).toBe('No classification tag read');
  });

  it('masks the account id on screen, also the one inside a bucket’s name', () => {
    expect(tabSrc).toContain('<MaskedCode value={store.resource} copyLabel={`ARN ${maskAccountIds(store.resource)}`} />');
    expect(tabSrc).toContain('<MaskedCode value={role} copyLabel="role ARN" />');
    expect(tabSrc).not.toContain('<CodeValue');
  });
});

describe('AgentCore Memory', () => {
  it('states what was read of its settings', () => {
    const rows = memoryRows({
      memory: [{ memory_id: 'trips-AbCd', resource: MEMORY_ARN, declared: false, granted: true, customer_managed_key: false, event_expiry_days: 30, strategies: 2, classification: 'internal' }],
    });
    expect(rows[0].name).toBe('trips-AbCd');
    expect(rows[0].facts).toEqual([
      'Not named by the registration.',
      'Granted by the role’s policies.',
      'Not encrypted with a customer managed key.',
      'Events expire after 30 days.',
      '2 strategies.',
      'Classification tag: Internal.',
    ]);
  });

  it('tells encryption that was not read from encryption that is off, and assumes nothing the API left out', () => {
    expect(memoryRows({ memory: [{ memory_id: 'm1', customer_managed_key: null }] })[0].facts).toEqual(['Its encryption was not read.']);
    expect(memoryRows({ memory: [{ memory_id: 'm1', customer_managed_key: true }] })[0].facts).toEqual(['Encrypted with a customer managed key.']);
    expect(memoryRows({ memory: [{ memory_id: 'm1' }] })[0].facts).toEqual(['Nothing was read of its settings.']);
  });

  it('names a Memory by its ARN with the account id masked when it has no id, and by nothing when neither was sent', () => {
    expect(memoryRows({ memory: [{ resource: MEMORY_ARN }] })[0].name).toBe('arn:aws:bedrock-agentcore:eu-west-1:••••1111:memory/trips-AbCd');
    expect(memoryRows({ memory: [{ declared: true }] })[0].name).toBeNull();
    expect(memoryRows({ memory: [] })).toEqual([]);
    expect(memoryRows(null)).toEqual([]);
  });
});

describe('the findings', () => {
  it('shows each with its severity, the API’s sentence and its code', () => {
    const rows = findingRows([
      { code: 'DATA_CLASSIFICATION_EXCEEDED', severity: 'high', detail: 'A named store carries a classification tag above the declared classification.' },
      { code: 'DATA_STORE_UNCLASSIFIED', severity: 'low', detail: '1 named store carries no classification tag, so it could not be compared.' },
    ]);
    expect(rows.map((r) => [r.severity, r.code])).toEqual([['High', 'DATA_CLASSIFICATION_EXCEEDED'], ['Low', 'DATA_STORE_UNCLASSIFIED']]);
    expect(rows[0].text).toBe('A named store carries a classification tag above the declared classification.');
  });

  it('spells out the code of a finding that has no sentence, and masks an account id', () => {
    expect(findingRows([{ code: 'MEMORY_NOT_DECLARED', severity: 'medium' }])[0].text).toBe('Memory not declared');
    expect(findingRows([{ code: 'X', severity: 'low', detail: `The role of account ${ACCOUNT} reaches it.` }])[0].text).toBe('The role of account ••••1111 reaches it.');
  });

  it('says that no difference was found only when the API says that the comparison is complete', () => {
    expect(noFindingText({ readable: true, comparison: 'complete', declared: { registered: true } })).toBe(NO_FINDING_NOTE);
    expect(noFindingText({ readable: true, comparison: ' Complete ' })).toBe(NO_FINDING_NOTE);
    expect(NO_FINDING_NOTE).toBe('No difference was found between what the registration declares and what the role’s policies allow.');
    expect(tabSrc).toContain('<p className="text-sm text-slate-600 mt-1">{noFindingText(data)}</p>');
    expect(findingRows(null)).toEqual([]);
    expect(findingRows([])).toEqual([]);
  });

  it('says that nothing was compared when what the role can reach could not be read, whatever else the answer says', () => {
    expect(noFindingText({ readable: false })).toBe(NOT_COMPARED_NOTE);
    expect(noFindingText({ readable: false, comparison: 'complete', declared: { registered: true } })).toBe(NOT_COMPARED_NOTE);
    expect(noFindingText({ readable: false, comparison: null, declared: { registered: false } })).toBe(NOT_COMPARED_NOTE);
    expect(NOT_COMPARED_NOTE).toContain('Nothing was compared');
  });

  it('says that nothing was compared for an agent with no registration: there is nothing to compare with', () => {
    expect(noFindingText({ readable: true, comparison: 'not_registered', declared: { registered: false } })).toBe(NO_REGISTRATION_FINDING_NOTE);
    // Either field says it: an API that sends no word for the comparison still says that the agent is not registered.
    expect(noFindingText({ readable: true, declared: { registered: false } })).toBe(NO_REGISTRATION_FINDING_NOTE);
    expect(noFindingText({ readable: true, comparison: 'not_registered' })).toBe(NO_REGISTRATION_FINDING_NOTE);
    // An answer that contradicts itself is never read as "no difference".
    expect(noFindingText({ readable: true, comparison: 'complete', declared: { registered: false } })).toBe(NO_REGISTRATION_FINDING_NOTE);
    expect(NO_REGISTRATION_FINDING_NOTE).toBe('Nothing was compared, because this agent has no registration to compare with.');
    expect(NO_REGISTRATION_FINDING_NOTE).not.toContain('what the registration declares');
    // The twin: a registered agent whose comparison is complete reads "no difference".
    expect(noFindingText({ readable: true, comparison: 'complete', declared: { registered: true } })).toBe(NO_FINDING_NOTE);
  });

  it('says that no finding was raised from what was read when not everything was read or compared', () => {
    expect(noFindingText({ readable: true, comparison: 'partial', declared: { registered: true } })).toBe(PARTIAL_FINDING_NOTE);
    expect(PARTIAL_FINDING_NOTE).toBe(
      'No finding was raised from what was read, but not everything was read or compared. What was left out is listed under “Not covered by this comparison”.',
    );
    // "Complete" beside policies that were not all read is a contradiction, and is read as the weaker claim.
    expect(noFindingText({ readable: true, comparison: 'complete', observed: { policies_truncated: true } })).toBe(PARTIAL_FINDING_NOTE);
    expect(noFindingText({ readable: true, comparison: 'complete', observed: { policies_truncated: false } })).toBe(NO_FINDING_NOTE);
    for (const note of [PARTIAL_FINDING_NOTE, UNSTATED_FINDING_NOTE, NO_REGISTRATION_FINDING_NOTE, NOT_COMPARED_NOTE]) {
      expect(note).not.toMatch(/No difference was found/);
    }
  });

  it('leaves the question open against an API that does not say whether the comparison is complete', () => {
    for (const unsaid of [undefined, null, '', 'done', 'COMPLETED', 'constructor']) {
      expect(noFindingText({ readable: true, comparison: unsaid, declared: { registered: true } })).toBe(UNSTATED_FINDING_NOTE);
    }
    expect(noFindingText({ readable: true })).toBe(UNSTATED_FINDING_NOTE);
    expect(UNSTATED_FINDING_NOTE).toContain('The API did not say whether everything was compared');
  });

  it('narrows the word for the comparison, and knows no other word', () => {
    expect(['complete', 'partial', 'not_registered', ' PARTIAL '].map(comparisonOf)).toEqual(['complete', 'partial', 'not_registered', 'partial']);
    for (const other of [null, undefined, '', 'full', 'none', 'toString']) {
      expect(comparisonOf(other)).toBeNull();
    }
  });

  it('points to the list of what the comparison leaves out by its heading on the page', () => {
    expect(LIMITS_HEADING).toBe('Not covered by this comparison');
    expect(tabSrc).toContain(`<h3 className={H3}>${LIMITS_HEADING}</h3>`);
    expect(PARTIAL_FINDING_NOTE).toContain(`“${LIMITS_HEADING}”`);
    expect(UNSTATED_FINDING_NOTE).toContain(`“${LIMITS_HEADING}”`);
  });

  it('says that the findings are not part of the risk level, and not that they are worked out when the tab is opened', () => {
    expect(DATA_ACCESS_RISK_NOTE).toContain('They are not part of the agent’s risk level.');
    expect(DATA_ACCESS_RISK_NOTE).toContain('from what was last read of the role');
    expect(DATA_ACCESS_RISK_NOTE).not.toMatch(/when this tab is opened/);
    expect(tabSrc).toContain('{DATA_ACCESS_RISK_NOTE}');
  });
});

describe('how old what the tab shows can be', () => {
  it('says how long what was read of the role is kept, beside the time it was read at', () => {
    expect(DATA_ACCESS_KEPT_MINUTES).toBe(15);
    expect(DATA_ACCESS_STALE_NOTE).toBe(
      'What is read of the role is kept for up to 15 minutes, so a finding whose cause was removed in that time can stay listed, and a new cause may not show yet.',
    );
    expect(tabSrc).toContain('{data.assessed_at && <>Assessed {formatDate(data.assessed_at)}. </>}');
    expect(tabSrc).toContain('{!unreadable && DATA_ACCESS_STALE_NOTE}');
  });

  it('says it for every answer that was read, with or without a time, and not for one that could not be read', () => {
    // The note does not hang on the time: an answer that was read and carries no time still says it.
    expect(tabSrc).toContain('{(data.assessed_at || !unreadable) && (');
    expect(tabSrc.indexOf('{(data.assessed_at || !unreadable) && (')).toBeLessThan(tabSrc.indexOf('{!unreadable && DATA_ACCESS_STALE_NOTE}'));
    // Nothing on the page says that the reads are made now.
    expect(`${tabSrc}${viewSrc}`).not.toMatch(/worked out when this tab is opened|read (just )?now/i);
  });
});

describe('an agent whose reach could not be read', () => {
  it('gives the API’s reason, masked, or says that it gave none', () => {
    expect(notReadableText({ readable: false, detail: 'The agent’s cell has not granted the data-access reads.' })).toBe('The agent’s cell has not granted the data-access reads.');
    expect(notReadableText({ readable: false, detail: `The reader in account ${ACCOUNT} could not be used.` })).toBe('The reader in account ••••1111 could not be used.');
    expect(notReadableText({ readable: false })).toBe(DATA_ACCESS_NOT_READABLE_FALLBACK);
    expect(notReadableText(DOCUMENT)).toBeNull();
  });

  it('shows nothing of the observed side then, and words it as not read', () => {
    expect(tabSrc).toContain('const observed = unreadable ? null : data.observed ?? null;');
    expect(tabSrc).toContain("{unreadable ? 'Not read.' : 'The API sent nothing about what was observed.'}");
  });
});

describe('an answer in a shape the page does not expect', () => {
  it('shows less, and never fails the tab', () => {
    const odd = { stores: 'none', memory: { m1: {} }, counts: [1, 2] } as unknown as NonNullable<AgentDataAccess['observed']>;
    expect(storeRows(odd, true)).toEqual([]);
    expect(memoryRows(odd)).toEqual([]);
    expect(kindCounts(odd, true)).toBeNull();
    expect(findingRows('none' as unknown as [])).toEqual([]);
    expect(findingRows([null, 'x'] as unknown as [])).toEqual([]);
    expect(limitsList('everything' as unknown as string[])).toBe(DEFAULT_LIMITS);
    expect(guardrailLines('named' as unknown as null)).toEqual([]);
  });
});

describe('the Data access tab', () => {
  it('says that the view is not available against an API that does not serve it, and shows any other failure with Retry', () => {
    expect(tabSrc).toContain('<EmptyCard title="Data access is not available here" body="The API of this deployment does not serve this view." />');
    expect(tabSrc).toContain('if (isRouteNotServed(cause)) {');
    expect(tabSrc.indexOf('if (isRouteNotServed(cause)) {')).toBeLessThan(tabSrc.indexOf('if (error || !data) {'));
    expect(tabSrc).toContain('<ErrorCard title="Couldn’t load the data access" message={error ?? \'No data was returned.\'} onRetry={reload} />');
  });

  it('does not take a 404 that names the agent for an API that does not serve the view', () => {
    // "Agent not found" is the API's own sentence about the agent: it is shown, with Retry.
    // Which 404 is which is decided in one place, and tested there (`isRouteNotServed`).
    expect(tabSrc).not.toMatch(/\bisNotFound\b/);
    expect(tabSrc.match(/isRouteNotServed\(/g)).toHaveLength(1);
  });

  it('only reads: one request, and no control of its own', () => {
    expect([...tabSrc.matchAll(/(\w+Api)\.(\w+)\(/g)].map((m) => `${m[1]}.${m[2]}`)).toEqual(['agentsApi.dataAccess']);
    expect(tabSrc.match(/<(a|button|input|select|textarea|form|Link)\b/g)).toBeNull();
    expect(tabSrc).not.toMatch(/href=|onClick=|window\.open|navigate\(/);
    expect(`${tabSrc}${viewSrc}`).not.toMatch(/https?:\/\//);
  });

  it('says what the portal reads and what it never reads', () => {
    expect(DATA_ACCESS_SCOPE_NOTE).toContain('It never reads an object, a document, a memory event or a secret.');
    expect(tabSrc).toContain('{DATA_ACCESS_SCOPE_NOTE}');
  });

  it('puts what is declared beside what is observed', () => {
    const declared = tabSrc.indexOf('<h3 className={H3}>Declared</h3>');
    const observed = tabSrc.indexOf('<h3 className={H3}>Observed</h3>');
    expect(declared).toBeGreaterThan(tabSrc.indexOf('<div className="grid grid-cols-1 lg:grid-cols-2 gap-4">'));
    expect(observed).toBeGreaterThan(declared);
  });

  it('tells a caller who is not shown the names who is: three roles for every agent, an approver only for the tenants held', () => {
    expect(DATA_ACCESS_DETAIL_NOTE).toBe(
      'The names of the role and of the stores are shown to the security, platform and SRE roles for every agent, and to an approver only where the approver’s groups hold every tenant of the agent. Being shown an agent is not enough for that. You are shown what is declared, the findings and how many stores of each kind the role can reach.',
    );
    expect(tabSrc).toContain('{!detailsShown && <p className="text-sm text-slate-600 mt-2">{DATA_ACCESS_DETAIL_NOTE}</p>}');
    // The approver is not listed with the roles that are shown the names of every agent.
    expect(DATA_ACCESS_DETAIL_NOTE).not.toContain('SRE and approver roles');
    expect(DATA_ACCESS_DETAIL_NOTE).not.toMatch(/approver[^.]*for every agent/);
  });

  it('names in that note every role the two lists hold, and no other', () => {
    const named = (role: string) => new RegExp(`\\b${role}\\b`, 'i').test(DATA_ACCESS_DETAIL_NOTE);
    expect([...DATA_ACCESS_DETAIL_ROLES]).toEqual(['security', 'platform', 'sre']);
    expect([...DATA_ACCESS_DETAIL_BY_TENANT_ROLES]).toEqual(['approver']);
    for (const role of [...DATA_ACCESS_DETAIL_ROLES, ...DATA_ACCESS_DETAIL_BY_TENANT_ROLES]) expect(named(role), role).toBe(true);
    // The other roles of the portal are sent no name, and the note does not say that they are.
    for (const role of ['developer', 'finops', 'readonly', 'registrar']) expect(named(role), role).toBe(false);
    // The three roles come before the words "for every agent"; the approver comes after them.
    const everyAgent = DATA_ACCESS_DETAIL_NOTE.indexOf('for every agent');
    for (const role of DATA_ACCESS_DETAIL_ROLES) expect(DATA_ACCESS_DETAIL_NOTE.toLowerCase().indexOf(role)).toBeLessThan(everyAgent);
    expect(DATA_ACCESS_DETAIL_NOTE.indexOf('approver')).toBeGreaterThan(everyAgent);
  });

  it.skipIf(apiAuthorities === '')('holds the two lists equal to the API’s own', () => {
    // `DATA_ACCESS_DETAIL_ROLES` of the API holds every role that can be sent the names;
    // `DATA_ACCESS_DETAIL_BY_TENANT_ROLES` those of them that are sent the names by tenant only.
    const all = rolesOf(apiAuthorities, 'DATA_ACCESS_DETAIL_ROLES');
    const byTenant = rolesOf(apiAuthorities, 'DATA_ACCESS_DETAIL_BY_TENANT_ROLES');
    expect(all.length).toBeGreaterThan(0);
    expect(byTenant).toEqual([...DATA_ACCESS_DETAIL_BY_TENANT_ROLES].sort());
    expect(all.filter((role) => !byTenant.includes(role))).toEqual([...DATA_ACCESS_DETAIL_ROLES].sort());
    for (const role of byTenant) expect(all).toContain(role);
  });

  it('reads a list of roles from the API’s source as it is written, and nothing from a comment', () => {
    const sample = ['# OTHER_ROLES = frozenset({"nobody"})', 'SOME_ROLES = frozenset({"sre", "approver"})', 'ONE_ROLE = frozenset({"approver"})', ''].join('\n');
    expect(rolesOf(sample, 'SOME_ROLES')).toEqual(['approver', 'sre']);
    expect(rolesOf(sample, 'ONE_ROLE')).toEqual(['approver']);
    expect(rolesOf(sample, 'OTHER_ROLES')).toEqual([]);
    expect(rolesOf(sample, 'ROLES')).toEqual([]);
  });

  it('words a name it was not sent as not shown to the caller, and one that could not be read as not known', () => {
    // Not "to your role": an approver is sent the names of some agents and not of others.
    expect(withheldText(false)).toBe('Not shown to you');
    expect(withheldText(false)).not.toContain('role');
    // The twin: a caller who is shown the names reads that a missing one is not known.
    expect(withheldText(true)).toBe(NOT_KNOWN);
  });
});

describe('the answers the API itself gives (its wire fixtures)', () => {
  it('reads the kinds, the access and the classification of the stores as the API words them', () => {
    const rows = storeRows(AGENT_DATA_ACCESS_DETAIL.observed, showsDetail(AGENT_DATA_ACCESS_DETAIL));
    expect(rows.map((row) => [row.kind, row.access, row.classification])).toEqual([
      ['S3 bucket', 'Read', 'Restricted'],
      ['S3 bucket', 'Read and write', NO_TAG_READ],
      ['Knowledge base', 'Read', 'Internal'],
      ['AgentCore Memory', 'Read and write', 'Confidential'],
    ]);
    expect(rows[3].notes).toEqual(['Named by the registration.']);
    expect(kindCountsText(kindCounts(AGENT_DATA_ACCESS_DETAIL.observed, true))).toBe('2 S3 buckets, 1 knowledge base, 1 AgentCore Memory');
  });

  it('names a kind the policies do not bound by the API’s own word for it', () => {
    expect(AGENT_DATA_ACCESS_DETAIL.observed?.unbounded).toEqual(['dynamodb_table']);
    expect(unboundedText(AGENT_DATA_ACCESS_DETAIL.observed?.unbounded)).toBe(
      'Not bounded by the role’s policies: DynamoDB tables. The policies allow every one of them, so the stores listed here are not the whole reach.',
    );
    // The five words the API has, each read.
    expect(unboundedKinds(['s3_bucket', 'knowledge_base', 'memory', 'dynamodb_table', 'secret'])).toEqual([
      'S3 buckets',
      'knowledge bases',
      'AgentCore Memory resources',
      'DynamoDB tables',
      'secrets',
    ]);
  });

  it('shows its findings, and would not word their absence as "no difference": the comparison is partial', () => {
    expect(findingRows(AGENT_DATA_ACCESS_DETAIL.findings).map((row) => [row.severity, row.code])).toEqual([
      ['High', 'DATA_CLASSIFICATION_EXCEEDED'],
      ['Medium', 'MEMORY_WITHOUT_CUSTOMER_KEY'],
      ['Low', 'DATA_STORE_UNCLASSIFIED'],
    ]);
    expect(AGENT_DATA_ACCESS_DETAIL.comparison).toBe('partial');
    const withoutFindings: AgentDataAccess = { ...AGENT_DATA_ACCESS_DETAIL, findings: [] };
    expect(noFindingText(withoutFindings)).toBe(PARTIAL_FINDING_NOTE);
    // What was left out is on the page as the API lists it: its standing entries and the ones of this answer.
    expect(limitsList(AGENT_DATA_ACCESS_DETAIL.limits)).toHaveLength(7);
  });

  it('says that nothing was compared for the agent that has no registration, beside the store its role can reach', () => {
    const answer = AGENT_DATA_ACCESS_NOT_REGISTERED;
    expect([answer.readable, answer.findings, answer.comparison]).toEqual([true, [], 'not_registered']);
    expect(noFindingText(answer)).toBe(NO_REGISTRATION_FINDING_NOTE);
    expect(declaredView(answer.declared)).toEqual({ note: NO_REGISTRATION_NOTE, rows: [] });
    expect(storeRows(answer.observed, true).map((row) => row.classification)).toEqual(['Restricted']);
    expect(limitsList(answer.limits)).toContain('The agent has no registration, so nothing is declared to compare with.');
  });

  it('says that nothing was compared for the agent whose role could not be read, and shows nothing of the observed side', () => {
    const answer = AGENT_DATA_ACCESS_NOT_READABLE;
    expect([answer.readable, answer.comparison, answer.observed]).toEqual([false, null, null]);
    expect(noFindingText(answer)).toBe(NOT_COMPARED_NOTE);
    expect(notReadableText(answer)).toBe('There is no reader in this agent\'s account, so what its role can reach cannot be read.');
    expect(limitsList(answer.limits)).toHaveLength(4);
  });

  it('lists no store and no name to a role the API says is not shown them, and still counts the stores', () => {
    const answer = AGENT_DATA_ACCESS_NO_DETAIL;
    expect(showsDetail(answer)).toBe(false);
    expect(storeRows(answer.observed, showsDetail(answer))).toEqual([]);
    expect(answer.observed?.role_arn).toBeNull();
    expect(kindCountsText(kindCounts(answer.observed, false))).toBe('2 S3 buckets, 1 knowledge base, 1 AgentCore Memory');
    expect(findingRows(answer.findings)).toHaveLength(3);
  });

  it('states what was read of the Memory and of the guardrail', () => {
    expect(memoryRows(AGENT_DATA_ACCESS_DETAIL.observed)[0].facts).toEqual([
      'Named by the registration.',
      'Granted by the role’s policies.',
      'Not encrypted with a customer managed key.',
      'Events expire after 90 days.',
      '1 strategy.',
      'Classification tag: Confidential.',
    ]);
    expect(guardrailLines(AGENT_DATA_ACCESS_DETAIL.observed?.guardrail)).toEqual([
      'The role’s policies name 1 guardrail.',
      'A sensitive-information policy is present: 1 type of personal data (0 blocked, 1 anonymized) and 0 regular expressions.',
      NOT_JUDGED_NOTE,
    ]);
  });
});
