// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import contractSrc from '../../API_CONTRACT.md?raw';
import { DATA_ACCESS_KEPT_MINUTES } from '../components/governance/agent-tabs/dataAccessView';
import { GUARDDUTY_WINDOW_DAYS } from '../components/governance/agent-tabs/postureView';
import typesSrc from '../types/index.ts?raw';
import clientSrc from './client.ts?raw';
import {
  AGENT_DATA_ACCESS_DETAIL,
  AGENT_DATA_ACCESS_NO_DETAIL,
  AGENT_DATA_ACCESS_NOT_READABLE,
  AGENT_DATA_ACCESS_NOT_REGISTERED,
  AGENT_POSTURE_DETAIL,
  AGENT_POSTURE_NO_DETAIL,
  FLEET_POSTURE_FLEET_READER,
  FLEET_POSTURE_ONE_TENANT,
  FLEET_SHARED_ACCOUNTS_FLEET_READER,
  WIRE_FIXTURES,
} from './wireFixtures';

/**
 * Holds three things equal for the security posture, data access, posture sources and shared
 * accounts reads: what the API sends (its own answers, copied into `wireFixtures.ts`), what the
 * typed client declares, and what `API_CONTRACT.md` says. A field or a word that is in one and
 * not in the others fails here, instead of on a screen or in a test written from the contract.
 */

// The API's own files, when they are in the tree beside the front end. Read as they are.
const apiFiles = import.meta.glob('../../../api/tests/fixtures/wire/*.json', { eager: true, import: 'default' }) as Record<string, unknown>;
const apiAnswers = Object.fromEntries(Object.entries(apiFiles).map(([path, answer]) => [path.slice(path.lastIndexOf('/') + 1), answer]));

/** A source text without its comments, so that a brace or a colon in a comment is not read as code. */
function withoutComments(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
}

/** The index of the brace that closes the one at `open`. */
function closing(text: string, open: number): number {
  let depth = 0;
  for (let i = open; i < text.length; i++) {
    if (text[i] === '{') depth++;
    else if (text[i] === '}' && --depth === 0) return i;
  }
  throw new Error('unbalanced braces');
}

interface Fields {
  /** The names declared at the first level. */
  own: string[];
  /** For a field whose type is written in place as `{ ... }`: the names declared in it. */
  inner: Record<string, string[]>;
}

/** The fields a body of declarations names, read as `name?: type;` one after the other. */
function declared(body: string): Fields {
  const fields: Fields = { own: [], inner: {} };
  const head = /\s*(\w+)\??:\s*/y;
  let at = 0;
  for (;;) {
    head.lastIndex = at;
    const found = head.exec(body);
    if (!found) break;
    at = head.lastIndex;
    fields.own.push(found[1]);
    if (body[at] === '{') {
      const end = closing(body, at);
      fields.inner[found[1]] = declared(body.slice(at + 1, end)).own;
      at = end + 1;
    }
    // The rest of the type, up to the semicolon that ends the declaration.
    for (let depth = 0; at < body.length; at++) {
      if (body[at] === '{') depth++;
      else if (body[at] === '}') depth--;
      else if (body[at] === ';' && depth === 0) break;
    }
    at++;
  }
  return fields;
}

/** The fields of an interface as a source text declares it. */
function interfaceFields(source: string, name: string): Fields {
  const text = withoutComments(source);
  const start = text.search(new RegExp(`\\binterface ${name} \\{`));
  if (start === -1) throw new Error(`no interface ${name}`);
  const open = text.indexOf('{', start);
  return declared(text.slice(open + 1, closing(text, open)));
}

/** Every key the given objects carry. Null, and anything that is not an object, carries none. */
function keysOf(objects: readonly unknown[]): string[] {
  const keys = new Set<string>();
  for (const object of objects) {
    if (typeof object === 'object' && object !== null && !Array.isArray(object)) Object.keys(object).forEach((key) => keys.add(key));
  }
  return [...keys];
}

const sorted = (names: readonly string[]) => [...names].sort();

const postures = [AGENT_POSTURE_DETAIL, AGENT_POSTURE_NO_DETAIL];
const sources = postures.flatMap((answer) => answer.sources ?? []);
const dataAnswers = [AGENT_DATA_ACCESS_DETAIL, AGENT_DATA_ACCESS_NO_DETAIL, AGENT_DATA_ACCESS_NOT_REGISTERED, AGENT_DATA_ACCESS_NOT_READABLE];
const observed = dataAnswers.map((answer) => answer.observed);
const fleets = [FLEET_POSTURE_FLEET_READER, FLEET_POSTURE_ONE_TENANT];

/** What the API sends for each shape, by the name the front end gives the shape. */
const SENT: Record<string, readonly unknown[]> = {
  AgentPosture: postures,
  PostureRuntime: postures.map((answer) => answer.runtime),
  PostureSource: sources,
  PostureItem: sources.flatMap((source) => source.items ?? []),
  AgentDataAccess: dataAnswers,
  DataStore: observed.flatMap((side) => side?.stores ?? []),
  ObservedMemory: observed.flatMap((side) => side?.memory ?? []),
  ObservedGuardrail: observed.map((side) => side?.guardrail),
  FleetPosture: fleets,
  FleetPostureAccount: fleets.flatMap((answer) => answer.accounts),
  SharedAccount: FLEET_SHARED_ACCOUNTS_FLEET_READER,
  TenantTagGuard: FLEET_SHARED_ACCOUNTS_FLEET_READER.map((row) => row.tenant_tag_guard),
};

/** The shapes that are written in place, inside another one: [the shape, its field, what the API sends there]. */
const SENT_INNER: readonly (readonly [string, string, readonly unknown[]])[] = [
  ['AgentDataAccess', 'declared', dataAnswers.map((answer) => answer.declared)],
  ['AgentDataAccess', 'observed', observed],
  ['ObservedGuardrail', 'sensitive_information', observed.map((side) => side?.guardrail?.sensitive_information)],
];

describe('the copy of the API’s own answers', () => {
  it('holds one answer for each of the four reads, and more than one where a field takes several forms', () => {
    expect(sorted(Object.keys(WIRE_FIXTURES))).toEqual([
      'agent-data-access.detail.json',
      'agent-data-access.no-detail.json',
      'agent-data-access.not-readable.json',
      'agent-data-access.not-registered.json',
      'agent-posture.detail.json',
      'agent-posture.no-detail.json',
      'fleet-posture.fleet-reader.json',
      'fleet-posture.one-tenant.json',
      'fleet-shared-accounts.fleet-reader.json',
    ]);
  });

  // Without the API's files beside it (the front end checked out alone) there is nothing to compare with.
  it.skipIf(Object.keys(apiAnswers).length === 0)('is word for word what the API’s files hold now', () => {
    // After the API changed an answer: `node scripts/sync-wire-fixtures.mjs`, then the type check and the tests.
    expect(sorted(Object.keys(apiAnswers))).toEqual(sorted(Object.keys(WIRE_FIXTURES)));
    for (const [name, answer] of Object.entries(apiAnswers)) {
      expect(WIRE_FIXTURES[name], name).toEqual(answer);
    }
  });

  it('carries every field of every shape at least once, so that a field is never judged from its absence', () => {
    for (const [shape, objects] of Object.entries(SENT)) {
      expect(keysOf(objects).length, shape).toBeGreaterThan(0);
    }
    for (const [shape, field, objects] of SENT_INNER) {
      expect(keysOf(objects).length, `${shape}.${field}`).toBeGreaterThan(0);
    }
  });
});

describe('the fields of the four reads', () => {
  it('are the same in what the API sends and in what the typed client declares', () => {
    for (const [shape, objects] of Object.entries(SENT)) {
      expect(sorted(interfaceFields(clientSrc, shape).own), shape).toEqual(sorted(keysOf(objects)));
    }
    for (const [shape, field, objects] of SENT_INNER) {
      expect(sorted(interfaceFields(clientSrc, shape).inner[field]), `${shape}.${field}`).toEqual(sorted(keysOf(objects)));
    }
    expect(sorted(interfaceFields(clientSrc, 'DataFinding').own)).toEqual(sorted(keysOf(dataAnswers.flatMap((answer) => answer.findings ?? []))));
    expect(sorted(interfaceFields(typesSrc, 'ReadScope').own)).toEqual(sorted(keysOf(fleets.map((answer) => answer.read_scope))));
  });

  it('are the same in what the API sends and in what the contract lists', () => {
    for (const [shape, objects] of Object.entries(SENT)) {
      expect(sorted(interfaceFields(contractSrc, shape).own), shape).toEqual(sorted(keysOf(objects)));
    }
    for (const [shape, field, objects] of SENT_INNER) {
      expect(sorted(interfaceFields(contractSrc, shape).inner[field]), `${shape}.${field}`).toEqual(sorted(keysOf(objects)));
    }
    // The contract writes a finding in place.
    expect(sorted(interfaceFields(contractSrc, 'AgentDataAccess').inner.findings)).toEqual(
      sorted(keysOf(dataAnswers.flatMap((answer) => answer.findings ?? []))),
    );
  });

  it('reads a declaration as it is written: a field, a field written in place, and no word of a comment', () => {
    const fields = interfaceFields(
      `/** A { brace } in a comment. */
       export interface Sample {
         one: string; // not_a_field: 1
         two?: { inner?: number | null; other: string } | null;
         three?: Record<string, string> | { source: string; state: string }[] | null;
         /** four: not this one */
         five: 'a' | (string & {});
       }`,
      'Sample',
    );
    expect(fields).toEqual({ own: ['one', 'two', 'three', 'five'], inner: { two: ['inner', 'other'] } });
    expect(() => interfaceFields('interface Other {}', 'Sample')).toThrow('no interface Sample');
  });
});

describe('the two numbers the front end states in a sentence', () => {
  // The API's own source, when it is in the tree beside the front end.
  const apiSources = import.meta.glob('../../../api/portal_api/{service,posture}.py', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
  const apiSource = (file: string) => Object.entries(apiSources).find(([path]) => path.endsWith(`/${file}`))?.[1] ?? '';
  /** The whole number a module of the API assigns to a name, or null. */
  const assigned = (file: string, name: string): number | null => {
    const found = new RegExp(`^${name} = (\\d+)$`, 'm').exec(apiSource(file));
    return found ? Number(found[1]) : null;
  };

  it.skipIf(Object.keys(apiSources).length === 0)('are the API’s: how long a role’s read is kept, and the window of the GuardDuty read', () => {
    // "What is read of the role is kept for up to 15 minutes" on the Data access tab.
    expect(assigned('service.py', 'DATA_ACCESS_TTL_SECONDS')).toBe(DATA_ACCESS_KEPT_MINUTES * 60);
    // "Unarchived findings of the last 30 days" on the Security posture tab.
    expect(assigned('posture.py', 'GUARDDUTY_WINDOW_DAYS')).toBe(GUARDDUTY_WINDOW_DAYS);
  });
});

describe('the words of the four reads', () => {
  /** The section of the contract for one endpoint, from its heading to the next one. */
  const section = (number: number) => {
    const start = contractSrc.indexOf(`\n## ${number}. `);
    return contractSrc.slice(start, contractSrc.indexOf('\n## ', start + 1));
  };

  /** The words a line of the contract gives for a field, read from the `'a' | 'b'` list in its comment. */
  const wordsFor = (text: string, field: string): string[] => {
    const line = text.split('\n').find((candidate) => new RegExp(`^\\s*${field}\\??:`).test(candidate)) ?? '';
    return [...line.slice(line.indexOf('//')).matchAll(/'([A-Za-z0-9_]+)'/g)].map((found) => found[1]);
  };

  it('are named by the contract as the API sends them', () => {
    const posture = section(46);
    for (const word of ['external_access', 'non_compliant', 'inbound_authorizer', 'informational']) {
      expect(posture, word).toContain(word);
    }
    // Every key a source counts by is one the contract gives for `counts`.
    const countKeys = posture.split('\n').find((line) => /^\s*counts\?:/.test(line)) ?? '';
    for (const key of keysOf(sources.map((source) => source.counts))) {
      expect(countKeys, key).toContain(key);
    }
    expect(wordsFor(posture, 'inbound_authorizer')).toEqual(['AWS_IAM', 'CUSTOM_JWT']);
    for (const answer of postures) {
      expect([...wordsFor(posture, 'inbound_authorizer'), null]).toContain(answer.runtime?.inbound_authorizer ?? null);
    }

    const data = section(47);
    expect(wordsFor(data, 'access')).toEqual(['read', 'write', 'read_write']);
    expect(wordsFor(data, 'comparison')).toEqual(['complete', 'partial', 'not_registered']);
    expect(wordsFor(data, 'unbounded')).toEqual(['s3_bucket', 'knowledge_base', 'memory', 'dynamodb_table', 'secret']);
    expect(wordsFor(data, 'kind')).toEqual(wordsFor(data, 'unbounded'));
    // Every word the API's answers hold for these fields is one of them, and the answers hold the ones the review missed.
    const stores = observed.flatMap((side) => side?.stores ?? []);
    for (const store of stores) {
      expect(wordsFor(data, 'access'), String(store.access)).toContain(store.access);
      expect(wordsFor(data, 'kind'), store.kind).toContain(store.kind);
    }
    for (const kind of observed.flatMap((side) => side?.unbounded ?? [])) {
      expect(wordsFor(data, 'unbounded'), String(kind)).toContain(kind);
    }
    for (const answer of dataAnswers) {
      expect([...wordsFor(data, 'comparison'), null], String(answer.comparison)).toContain(answer.comparison ?? null);
    }
    expect(stores.map((store) => store.access)).toContain('read_write');
    expect(dataAnswers.map((answer) => answer.comparison)).toEqual(expect.arrayContaining(['partial', 'not_registered', null]));

    const fleet = section(48);
    expect(fleet).toContain('source_details');
  });

  it('are not ones the API never sends', () => {
    // A row of the fleet's posture sources has no field `account_findings_not_attributed`: that name is on an agent's GuardDuty source.
    expect(section(48)).not.toContain('account_findings_not_attributed');
    // `unbounded` holds the kind's own word. The contract no longer gives a service word as what the API sends.
    expect(section(47)).not.toContain("a word ('s3'");
    // The counts of a source are not always per severity.
    expect(section(46)).not.toContain('findings about this agent per severity: critical, high, medium, low');
    // Nothing says that the most severe were read first.
    expect(section(46)).not.toMatch(/The most severe were read\s+first/);
  });
});
