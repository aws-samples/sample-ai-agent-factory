// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import contractSrc from '../../API_CONTRACT.md?raw';
import { KNOWN_WORDS } from '../components/cost/costView';
import clientSrc from './client.ts?raw';

/**
 * Holds three things equal for the two billed cost reads: what the API's models declare, what
 * the typed client declares, and what `API_CONTRACT.md` lists. A field or a state word that is
 * in one and not in the others fails here, by name, instead of on a screen.
 *
 * The API's answer files for these reads (copied as `costWireFixtures.ts`, and drawn by
 * `components/cost/costWire.test.ts`) show what it sends in the states its test fleet
 * reaches. What it can send is said by its models and by its lists of state words, so those
 * are read here, from its source, when that is in the tree beside the front end. Without
 * it, the client and the contract are still held equal to each other.
 */
const apiSources = import.meta.glob('../../../api/portal_api/{models/cost,cost/view,cost/snapshot}.py', { query: '?raw', import: 'default', eager: true }) as Record<
  string,
  string
>;
const apiFile = (name: string) => Object.entries(apiSources).find(([path]) => path.endsWith(`/${name}`))?.[1] ?? '';
const models = apiFile('models/cost.py');
const view = apiFile('cost/view.py');
const snapshot = apiFile('cost/snapshot.py');
const hasApi = models !== '' && view !== '' && snapshot !== '';

/** The fields a class of the API's models declares: its `    name: type` lines, up to the next top-level statement. */
function modelFields(source: string, className: string): string[] {
  const start = source.indexOf(`\nclass ${className}(BaseModel):`);
  if (start < 0) return [];
  const fields: string[] = [];
  for (const line of source.slice(start + 1).split('\n').slice(1)) {
    if (/^\S/.test(line)) break;
    const found = /^ {4}([a-z_][a-z0-9_]*)\s*:/.exec(line);
    if (found) fields.push(found[1]);
  }
  return fields;
}

/** The fields an interface declares at its first level, as a source text writes it. Comments are not read. */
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
    } else if (depth === 1 && expectName && /\w/.test(ch)) {
      const found = /^(\w+)\??:/.exec(text.slice(at));
      if (found) fields.push(found[1]);
      expectName = false;
    }
  }
  return fields;
}

/** The words a line of the contract gives for a field of an interface, read from the quoted list in its comment. */
function contractWords(interfaceName: string, field: string): string[] {
  const start = contractSrc.search(new RegExp(`\\binterface ${interfaceName} \\{`));
  if (start === -1) throw new Error(`no interface ${interfaceName} in the contract`);
  const block = contractSrc.slice(start, contractSrc.indexOf('\n}', start));
  const line = block.split('\n').find((candidate) => new RegExp(`^\\s*${field}\\??:`).test(candidate)) ?? '';
  return [...line.slice(line.indexOf('//')).matchAll(/'([a-z_]+)'/g)].map((found) => found[1]);
}

/** The text a module of the API assigns to each of its constants: `A = "a"` and `A, B = "a", "b"`. */
function constantsOf(source: string): Record<string, string> {
  const found: Record<string, string> = {};
  for (const line of source.split('\n')) {
    const match = /^([A-Z][A-Z0-9_]*(?:, [A-Z][A-Z0-9_]*)*) = ("[^"]*"(?:, "[^"]*")*)\s*(?:#.*)?$/.exec(line);
    if (!match) continue;
    const values = [...match[2].matchAll(/"([^"]*)"/g)].map((value) => value[1]);
    match[1].split(', ').forEach((name, index) => {
      found[name] = values[index];
    });
  }
  return found;
}

/**
 * The words of a tuple a module of the API declares as `NAME: tuple[str, ...] = (A, B, *other.C)`.
 * A name is looked up in the module's own constants, then in those of the module it imports
 * as `snap`; `*snap.C` takes in a tuple of that module. Null when the module declares no such tuple.
 */
function tupleOf(source: string, name: string, imported = ''): string[] | null {
  const found = new RegExp(`^${name}: tuple\\[str, \\.\\.\\.\\] = \\(([\\s\\S]*?)\\)$`, 'm').exec(source);
  if (!found) return null;
  const own = constantsOf(source);
  const others = constantsOf(imported);
  const words: string[] = [];
  for (const item of found[1].split(',').map((entry) => entry.trim()).filter(Boolean)) {
    const bare = item.replace(/^\*/, '').replace(/^snap\./, '');
    if (item.startsWith('*')) words.push(...(tupleOf(item.includes('snap.') ? imported : source, bare) ?? [`unresolved ${item}`]));
    else words.push((item.startsWith('snap.') ? others[bare] : (own[bare] ?? others[bare])) ?? `unresolved ${item}`);
  }
  return words;
}

const sorted = (names: readonly string[]) => [...names].sort();

/** The shapes of the two answers: [the class of the API's models, the interface of the client and of the contract]. */
const SHAPES: readonly (readonly [string, string])[] = [
  ['CostSummary', 'CostSummary'],
  ['CostAccountRow', 'CostAccount'],
  ['CostTagRow', 'CostTag'],
  ['CostAllocation', 'CostAllocation'],
  ['CostAgentRow', 'CostAgentRow'],
  ['CostRow', 'CostRow'],
  ['CostBudget', 'CostBudget'],
  ['ResourceTagCoverage', 'ResourceTagCoverage'],
  ['AgentCost', 'AgentCost'],
];

/** The shapes the client and the contract write in place: [the class of the API's models, the interface, its field]. */
const INLINE: readonly (readonly [string, string, string])[] = [
  ['CostTotals', 'CostSummary', 'totals'],
  ['ResourceTagCount', 'ResourceTagCoverage', 'by_key'],
  ['AgentCostTag', 'AgentCost', 'tag'],
  ['AgentCostTag', 'AgentCost', 'tenant_tag'],
  ['AgentCostDay', 'AgentCost', 'daily'],
];

/** The line on which an interface declares a field, in a source text. */
function declarationOf(source: string, interfaceName: string, field: string): string {
  const start = source.search(new RegExp(`\\binterface ${interfaceName} \\{`));
  const block = source.slice(start, source.indexOf('\n}', start));
  return block.split('\n').find((candidate) => new RegExp(`^\\s*${field}\\??:`).test(candidate)) ?? '';
}

describe('the fields of the two billed cost reads', () => {
  it('are the same in the typed client and in the contract', () => {
    for (const [, name] of SHAPES) {
      expect(sorted(interfaceFields(contractSrc, name)), name).toEqual(sorted(interfaceFields(clientSrc, name)));
      expect(interfaceFields(clientSrc, name).length, name).toBeGreaterThan(2);
    }
  });

  it.skipIf(!hasApi)('are the ones the API’s models declare', () => {
    for (const [model, name] of SHAPES) {
      const declared = modelFields(models, model);
      expect(declared.length, model).toBeGreaterThan(2);
      // A field the API adds fails here until the client declares it and a page words it, or says that it is not read.
      expect(sorted(interfaceFields(clientSrc, name)), `${model} and ${name}`).toEqual(sorted(declared));
    }
  });

  it.skipIf(!hasApi)('hold, where a shape is written in place, the fields of the API’s model of it', () => {
    for (const [model, name, field] of INLINE) {
      const declared = modelFields(models, model);
      expect(declared.length, model).toBeGreaterThan(0);
      for (const source of [clientSrc, contractSrc]) {
        const line = declarationOf(source, name, field);
        for (const inner of declared) expect(line, `${name}.${field} holds ${inner}`).toMatch(new RegExp(`\\b${inner}\\??:`));
      }
    }
  });

  it('reads a declaration as it is written: a field, a field written in place, and no word of a comment', () => {
    const sample = `/** A { brace } in a comment. */
      export interface Sample {
        one: string; // not_a_field: 1
        two?: { inner?: number | null; other: string } | null;
        three?: Record<string, { tagged?: number | null }> | null;
        /** four: not this one */
        five: 'a' | (string & {});
      }
      export interface Other { six: string }`;
    expect(interfaceFields(sample, 'Sample')).toEqual(['one', 'two', 'three', 'five']);
    expect(interfaceFields(sample, 'Other')).toEqual(['six']);
    expect(() => interfaceFields(sample, 'Missing')).toThrow('no interface Missing');
    const model = ['"""Doc."""', '', 'class First(BaseModel):', '    """Doc: with a colon."""', '', '    one: str', '    # two: not this one', '    three: int | None = None  # a note: with a colon', '', '', 'class Second(BaseModel):', '    four: str', ''].join('\n');
    expect(modelFields(model, 'First')).toEqual(['one', 'three']);
    expect(modelFields(model, 'Second')).toEqual(['four']);
    expect(modelFields(model, 'Third')).toEqual([]);
  });
});

describe('the state words of the two billed cost reads', () => {
  it('are named by the contract as this build words them', () => {
    expect(sorted(contractWords('CostSummary', 'state'))).toEqual(sorted(KNOWN_WORDS.summaryStates));
    expect(sorted(contractWords('CostAccount', 'state'))).toEqual(sorted(KNOWN_WORDS.accountStates));
    expect(sorted(contractWords('CostTag', 'status'))).toEqual(sorted(KNOWN_WORDS.tagStatuses));
    expect(sorted(contractWords('CostTag', 'source'))).toEqual(sorted(KNOWN_WORDS.tagSources));
    expect(sorted(contractWords('CostBudget', 'state'))).toEqual(sorted(KNOWN_WORDS.budgetStates));
    expect(sorted(contractWords('AgentCost', 'state'))).toEqual(sorted(KNOWN_WORDS.agentStates));
  });

  it.skipIf(!hasApi)('are the API’s: every word it can send has wording here, and no wording is for a word it does not send', () => {
    // A state the API adds fails here until it is worded: it would otherwise be drawn as "Not known".
    expect(sorted(tupleOf(view, 'SUMMARY_STATES', snapshot) ?? [])).toEqual(sorted(KNOWN_WORDS.summaryStates));
    expect(sorted(tupleOf(view, 'ACCOUNT_STATES', snapshot) ?? [])).toEqual(sorted(KNOWN_WORDS.accountStates));
    expect(sorted(tupleOf(view, 'AGENT_STATES', snapshot) ?? [])).toEqual(sorted(KNOWN_WORDS.agentStates));
    expect(sorted(tupleOf(snapshot, 'TAG_STATUSES') ?? [])).toEqual(sorted(KNOWN_WORDS.tagStatuses));
    expect(sorted(tupleOf(snapshot, 'TAG_SOURCES') ?? [])).toEqual(sorted(KNOWN_WORDS.tagSources));
    expect(sorted(tupleOf(snapshot, 'BUDGET_STATES') ?? [])).toEqual(sorted(KNOWN_WORDS.budgetStates));
  });

  it('reads the constants and the tuples of a module as they are written', () => {
    const other = ['OK = "ok"', 'FAILED, LATE = "failed", "late"  # two at once', 'OUTCOMES: tuple[str, ...] = (OK, FAILED, LATE)', ''].join('\n');
    const module = [
      'OK, STALE = "ok", "stale"',
      'NOT_COLLECTED = "not_collected"',
      '# HIDDEN = "hidden"',
      'STATES: tuple[str, ...] = (OK, STALE)',
      'LONG: tuple[str, ...] = (',
      '    OK,',
      '    NOT_COLLECTED,',
      ')',
      'ACCOUNT_STATES: tuple[str, ...] = (*snap.OUTCOMES, NOT_COLLECTED, snap.LATE)',
      'BROKEN: tuple[str, ...] = (MISSING,)',
      '',
    ].join('\n');
    expect(constantsOf(module)).toEqual({ OK: 'ok', STALE: 'stale', NOT_COLLECTED: 'not_collected' });
    expect(tupleOf(module, 'STATES')).toEqual(['ok', 'stale']);
    expect(tupleOf(module, 'LONG')).toEqual(['ok', 'not_collected']);
    expect(tupleOf(module, 'ACCOUNT_STATES', other)).toEqual(['ok', 'failed', 'late', 'not_collected', 'late']);
    // A name that cannot be resolved is not dropped: the comparison then fails and names it.
    expect(tupleOf(module, 'BROKEN')).toEqual(['unresolved MISSING']);
    expect(tupleOf(module, 'NOT_THERE')).toBeNull();
  });
});

describe('the sentences the front end states beside the API’s', () => {
  it.skipIf(!hasApi)('gives, for a tag that is not active, the sentence the API gives', async () => {
    const { ACTIVATE_TAG_NOTE, COST_LAG_NOTE } = await import('../components/cost/costView');
    // The API's sentences are written over two lines of source; the words are compared without the breaks.
    const flat = view.replace(/"\s*\n\s*"/g, '');
    expect(flat).toContain(ACTIVATE_TAG_NOTE);
    expect(flat).toContain(COST_LAG_NOTE);
  });

  it.skipIf(!hasApi)('is refused the cost overview with the two sentences the contract quotes', () => {
    for (const refusal of ['The cost overview requires the finops or platform role', 'The cost overview is of the whole fleet, and you read by tenant']) {
      expect(view).toContain(`"${refusal}"`);
      expect(contractSrc.replace(/\s+/g, ' ')).toContain(refusal);
    }
  });
});
