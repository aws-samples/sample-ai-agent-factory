// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { matchRoutes, type RouteObject } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import readme from '../../../README.md?raw';
import appSrc from '../../App.tsx?raw';
import registrationsSrc from '../../actions/GovernedActions.tsx?raw';
import proposalsSrc from '../../actions/Proposals.tsx?raw';
import { agentPath, catalogPath, endsLikeFile, idSegment, proposalPath, registrationEditPath, registrationPath, releaseEvidencePath, toolGatewayPath } from './pagePaths';
import pagePathsSrc from './pagePaths.ts?raw';

/**
 * Every route of the application that takes a value in its path, with what the value is and
 * the function that writes the address. The list is held equal to the routes the application
 * declares, so a page that is added with an id in its address fails here until it is listed,
 * and with it the question whether its id can hold a dot or a slash.
 *
 * Why it matters: the application is one document, and the host serves that document for
 * every address that is not a file. It tells a file by the last segment of the path, and a
 * page address whose last segment looks like one cannot be loaded again, bookmarked or opened
 * from a link (W5R-01).
 */
interface IdRoute {
  /** The route, as the application declares it. */
  pattern: string;
  /** The parameter of the route that holds the value. */
  param: string;
  /** True when the value is the last segment of the path: the one a host reads. */
  last: boolean;
  /** What the value is, and whether it can hold a dot or a slash as its maker writes it. */
  holds: string;
  path: (id: string) => string;
}

const ID_ROUTES: readonly IdRoute[] = [
  { pattern: '/agents/:id', param: 'id', last: true, holds: 'Agent.id: a Registry record id or an AgentCore Runtime id. Letters, digits, "_" and "-": no dot, no slash.', path: agentPath },
  { pattern: '/tool-gateways/:id', param: 'id', last: true, holds: 'McpServer.id: an AgentCore gateway id. Lower-case letters, digits and "-": no dot, no slash.', path: toolGatewayPath },
  { pattern: '/release-evidence/:agentId', param: 'agentId', last: true, holds: 'Agent.id, as above.', path: releaseEvidencePath },
  { pattern: '/catalog/:section', param: 'section', last: true, holds: 'A section of the catalog: one of four words of the application itself.', path: catalogPath },
  { pattern: '/registrations/:id', param: 'id', last: true, holds: 'A Registry record id: letters and digits, no dot, no slash.', path: registrationPath },
  { pattern: '/registrations/:id/edit', param: 'id', last: false, holds: 'A Registry record id, as above.', path: registrationEditPath },
  { pattern: '/proposals/:id', param: 'id', last: true, holds: 'A proposal id: <tenant>.<agent id>.<serial>. It always holds dots, and no slash.', path: proposalPath },
];

/** The paths a source declares as `<Route path="...">`. An index route declares none. */
function declared(source: string): string[] {
  return [...source.matchAll(/<Route\s+path="([^"]+)"/g)].map((match) => match[1]);
}

/** The routes that are declared in a file of their own, under a route of the application that ends in `/*`. */
const NESTED: Record<string, string> = { '/registrations/*': registrationsSrc, '/proposals/*': proposalsSrc };

/** Every route of the application as a full pattern, the nested ones under their parent. */
function allPatterns(): string[] {
  return declared(appSrc).flatMap((path) => {
    if (!path.endsWith('/*')) return [path];
    const children = NESTED[path];
    if (children === undefined) throw new Error(`The routes under ${path} are not read by this test: add its file to NESTED.`);
    const base = path.slice(0, -2);
    return [base, ...declared(children).map((child) => `${base}/${child}`)];
  });
}

/** The routes as the router takes them, to match an address the way the application does. */
const ROUTES: RouteObject[] = allPatterns().map((path) => ({ path }));

/** The route that takes an address, and the parameters the application reads from it. Null when no route takes it. */
function taken(address: string): { pattern: string; params: Record<string, string | undefined> } | null {
  const matches = matchRoutes(ROUTES, address.split('?')[0]);
  const last = matches?.[matches.length - 1];
  return last ? { pattern: last.route.path ?? '', params: last.params } : null;
}

/** The last segment of the path of an address, as it is sent to a host: without the query. */
function lastSegment(address: string): string {
  const path = address.split('?')[0];
  return path.slice(path.lastIndexOf('/') + 1);
}

/**
 * How hosts of a single-page application tell a file from a page, by the path alone. Each
 * returns true for a path it would look up as a file, and answer with an error when no such
 * file exists, instead of serving the application.
 */
const HOST_RULES: Record<string, (path: string) => boolean> = {
  // A dot anywhere in the last segment: the rule of this blueprint's distribution before it
  // was corrected, and of the history fallback of common development servers.
  'a dot in the last segment': (path) => path.slice(path.lastIndexOf('/') + 1).includes('.'),
  // The form of a file name, of a kind the bundle holds: the rule of this blueprint's distribution.
  'a file name of a kind the bundle holds': (path) => endsLikeFile(path) && /\.(css|html|js|json|svg)$/.test(path),
  // The form of a file name, whatever the bundle holds: the distribution of a bundle with other kinds of file.
  'a file name of any kind': endsLikeFile,
};

/** A proposal id as the API makes one. It holds no run of twelve digits. */
const PROPOSAL_ID = 'ws1.alpha-agent.20261130T080213Z-7f9358b110df';

/** Ids as their makers write them, and ids no maker writes today: the address has to be right for each. */
const IDS: readonly string[] = [
  'RecAbc123Def4',
  'orders_assistant-AbCdEf0123',
  'ws1-tools-0a1b2c3d4e',
  PROPOSAL_ID,
  'report.json',
  'bundle.min.js',
  'v1.2',
  'index.html',
  'ends-with-a-dot.',
  'a/b',
  'a/b.css',
  'with space',
  'q?x=1#frag',
  '100%',
  '%2E',
];

describe('the routes that take an id', () => {
  it('are the ones this test lists: every route with a parameter, and no other', () => {
    const withParameter = allPatterns().filter((pattern) => pattern.includes(':'));
    expect([...withParameter].sort()).toEqual(ID_ROUTES.map((route) => route.pattern).sort());
    // The parameter each is listed with is the one the route declares, and "last" says where it stands.
    for (const route of ID_ROUTES) {
      const segments = route.pattern.split('/');
      expect(segments.filter((segment) => segment.startsWith(':'))).toEqual([`:${route.param}`]);
      expect(segments[segments.length - 1] === `:${route.param}`).toBe(route.last);
      expect(route.holds.length).toBeGreaterThan(10);
    }
  });

  it('lists the routes whose last segment is an id, which is the segment a host tells a file by', () => {
    expect(ID_ROUTES.filter((route) => route.last).map((route) => route.pattern)).toEqual([
      '/agents/:id',
      '/tool-gateways/:id',
      '/release-evidence/:agentId',
      '/catalog/:section',
      '/registrations/:id',
      '/proposals/:id',
    ]);
  });

  it('reads the routes that are declared in a file of their own', () => {
    expect(allPatterns()).toContain('/registrations/:id/edit');
    expect(allPatterns()).toContain('/proposals/new');
    expect(declared(appSrc).filter((path) => path.endsWith('/*')).sort()).toEqual(Object.keys(NESTED).sort());
  });
});

describe('the address of a page for an id', () => {
  it.each(ID_ROUTES.map((route) => [route.pattern, route] as const))('%s: the application reads back the id the address was written for', (_pattern, route) => {
    for (const id of IDS) {
      const address = route.path(id);
      // The same route takes it, and the id comes back whole: a slash in it did not split the path.
      expect(taken(address)?.pattern, `${route.pattern} for ${id}`).toBe(route.pattern);
      expect(taken(address)?.params[route.param], `${route.pattern} for ${id}`).toBe(id);
    }
  });

  it.each(ID_ROUTES.filter((route) => route.last).map((route) => [route.pattern, route] as const))(
    '%s: no id makes an address a host could take for a file',
    (_pattern, route) => {
      for (const id of IDS) {
        const address = route.path(id);
        // The last segment holds no dot, also not an encoded one: a browser built on Chromium
        // decodes "%2E" in a path before it sends the request.
        expect(lastSegment(address), `${route.pattern} for ${id}`).not.toMatch(/\.|%2e/i);
        for (const [rule, isFile] of Object.entries(HOST_RULES)) expect(isFile(address), `${rule}: ${address}`).toBe(false);
      }
    },
  );

  it('ends the address of a proposal in a slash: its id holds dots', () => {
    expect(proposalPath(PROPOSAL_ID)).toBe(`/proposals/${PROPOSAL_ID}/`);
    expect(taken(proposalPath(PROPOSAL_ID))).toEqual({ pattern: '/proposals/:id', params: expect.objectContaining({ id: PROPOSAL_ID }) });
    // The same page is read from the address without the slash: a link that was written by hand, or before.
    expect(taken(`/proposals/${PROPOSAL_ID}`)?.params.id).toBe(PROPOSAL_ID);
    // That form is the one a host can take for a file, by the first of its rules.
    expect(HOST_RULES['a dot in the last segment'](`/proposals/${PROPOSAL_ID}`)).toBe(true);
    expect(HOST_RULES['a dot in the last segment'](proposalPath(PROPOSAL_ID))).toBe(false);
    // Twin: an id without a dot is addressed as before, with no slash after it.
    expect(proposalPath('p-0001')).toBe('/proposals/p-0001');
  });

  it('keeps the address of every page whose id holds no dot as it was', () => {
    expect(agentPath('RecAbc123Def4')).toBe('/agents/RecAbc123Def4');
    expect(agentPath('orders_assistant-AbCdEf0123')).toBe('/agents/orders_assistant-AbCdEf0123');
    expect(toolGatewayPath('ws1-tools-0a1b2c3d4e')).toBe('/tool-gateways/ws1-tools-0a1b2c3d4e');
    expect(releaseEvidencePath('RecAbc123Def4')).toBe('/release-evidence/RecAbc123Def4');
    expect(catalogPath('tools')).toBe('/catalog/tools');
    expect(registrationPath('RecAbc123Def4')).toBe('/registrations/RecAbc123Def4');
    expect(registrationEditPath('RecAbc123Def4')).toBe('/registrations/RecAbc123Def4/edit');
  });

  it('encodes an id as one segment: a slash, a question mark and a hash stay inside it', () => {
    expect(idSegment('a/b')).toBe('a%2Fb');
    expect(idSegment('q?x=1#frag')).toBe('q%3Fx%3D1%23frag');
    expect(idSegment('with space')).toBe('with%20space');
    expect(idSegment('RecAbc123Def4')).toBe('RecAbc123Def4');
    // A dot is left as it is: encoded, a browser would decode it again before the host sees it.
    expect(idSegment('report.json')).toBe('report.json');
    expect(agentPath('report.json')).toBe('/agents/report.json/');
    expect(agentPath('a/b.css')).toBe('/agents/a%2Fb.css/');
    // An id in the middle of a path is followed by a segment of the application's own, and needs no slash of its own.
    expect(registrationEditPath('a.b')).toBe('/registrations/a.b/edit');
    expect(taken(registrationEditPath('a.b'))?.params.id).toBe('a.b');
  });

  it('carries a query after the address, slash included', () => {
    expect(taken(`${agentPath('report.json')}?tab=cost`)?.params.id).toBe('report.json');
    expect(taken(`${toolGatewayPath('ws1-tools-0a1b2c3d4e')}?tab=policies`)?.params.id).toBe('ws1-tools-0a1b2c3d4e');
  });
});

describe('what the distribution takes for the name of a file', () => {
  it('is a dot that is not the first character, with letters and digits after the last one', () => {
    const names: readonly (readonly [string, boolean])[] = [
      ['index.html', true],
      ['index-BiwO2f1O.js', true],
      ['vendor.min.js', true],
      ['.eslintrc.json', true],
      ['archive.tar.gz', true],
      ['photo.JPG', true],
      ['site.webmanifest', true],
      ['v1.2', true],
      // No dot, a name that begins with its only dot, and a dot with nothing after it.
      ['LICENSE', false],
      ['.env', false],
      ['trailing.', false],
      // What follows the last dot is not letters and digits, or is longer than an extension.
      ['notes.txt~', false],
      ['a.b-c', false],
      ['a.abcdefghijklmnopq', false],
      // An encoded dot is no dot to the distribution: it reads the path as it was sent.
      ['report%2Ejson', false],
      // The id of a proposal: what follows its last dot is its serial, which holds a hyphen.
      [PROPOSAL_ID, false],
      ['', false],
    ];
    for (const [name, isFile] of names) {
      expect([name, endsLikeFile(`/assets/${name}`)]).toEqual([name, isFile]);
      expect([name, endsLikeFile(name)]).toEqual([name, isFile]);
    }
    // Only the last segment is read: a dot in a segment before it makes no file.
    expect(endsLikeFile('/proposals/ws1.alpha-agent/history')).toBe(false);
    expect(endsLikeFile('/agents/report.json/')).toBe(false);
  });

  it('keeps the line the conformance suite of the blueprint reads, in the form it reads it', () => {
    // phase 27 of the conformance suite reads this line of the file and holds the expression
    // equal to the distribution's own rule for a file name, so the web's tests and the
    // distribution mean the same by one. It also expects the file to say why a dot is not encoded.
    const line = /^const FILE_NAME = \/(.+)\/;$/m.exec(pagePathsSrc);
    expect(line?.[1]).toBe('.\\.[A-Za-z0-9]{1,16}$');
    expect(pagePathsSrc).toContain('`%2E`');
  });

  it('is never needed to write an address: the rule for the slash is the wider one', () => {
    // Every id that ends like a file name holds a dot, so the slash that follows a dot covers it.
    for (const id of IDS) if (endsLikeFile(`/agents/${idSegment(id)}`)) expect(idSegment(id)).toContain('.');
    expect(pagePathsSrc).toContain("return segment.includes('.') ? `${segment}/` : segment;");
  });
});

describe('where the addresses are written', () => {
  const sources = import.meta.glob('../../**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
  const production = Object.entries(sources).filter(([path]) => !path.endsWith('.test.ts'));
  /** The files that write the path of a request to the API, which has routes of the same names. They write no page address. */
  const API_CLIENTS = /\/api\/client\.ts$|\/actions\/[A-Za-z]+Client\.ts$/;
  const SELF = /(^|\/)pagePaths\.ts$/;
  const bases = [...new Set(ID_ROUTES.map((route) => route.pattern.split('/')[1]))];
  /** A path under one of the id routes that is put together from a value on the spot. */
  const BY_HAND = new RegExp(`['"\`]/(${bases.join('|')})/(\\$\\{|['"\`]\\s*\\+)`);

  it('finds the source files, and knows the first segment of every id route', () => {
    expect(production.length).toBeGreaterThan(40);
    expect([...bases].sort()).toEqual(['agents', 'catalog', 'proposals', 'registrations', 'release-evidence', 'tool-gateways']);
    // The pattern finds an address that is put together on the spot, in both ways one can be.
    expect(BY_HAND.test('to={`/agents/${encodeURIComponent(agent.id)}`}')).toBe(true);
    expect(BY_HAND.test("navigate('/catalog/' + id)")).toBe(true);
    expect(BY_HAND.test('to="/proposals/new"')).toBe(false);
    expect(BY_HAND.test('to={agentPath(agent.id)}')).toBe(false);
  });

  it('puts no id into a page address by hand: every page with an id is addressed through its path helper', () => {
    const offenders = production.filter(([path, text]) => !API_CLIENTS.test(path) && !SELF.test(path) && BY_HAND.test(text)).map(([path]) => path);
    expect(offenders).toEqual([]);
  });

  it('writes every value in the path of a request to the API as one encoded segment', () => {
    // The paths of the API are no page addresses: the host hands them to the API as they are,
    // dots included. A slash, a question mark or a hash in an id would still address another
    // route, so every value in such a path is encoded where the path is written.
    const clients = production.filter(([path]) => API_CLIENTS.test(path));
    expect(clients.map(([path]) => path.slice(path.lastIndexOf('/') + 1)).sort()).toEqual([
      'client.ts',
      'containmentClient.ts',
      'proposalsClient.ts',
      'registrationsClient.ts',
      'releaseClient.ts',
    ]);
    const values: string[] = [];
    for (const [, text] of clients) {
      for (const literal of text.matchAll(/`(\/[^`\n]*\$\{[^`\n]*)`/g)) {
        for (const value of literal[1].matchAll(/\$\{([^}]*)\}/g)) values.push(value[1]);
      }
    }
    // Every agent, gateway, principal, template, record and proposal id the clients put in a path.
    expect(values.length).toBeGreaterThan(20);
    // `suffix` is a part of the path the client itself writes ('/approve', '/sweep'), not a value.
    const unencoded = values.filter((value) => value !== 'suffix' && !/^encodeURIComponent\(\w+\)$/.test(value));
    expect(unencoded).toEqual([]);
  });

  it('keeps the list of agents from being linked under another address than the agent page', () => {
    const list = sources['../governance/AgentsList.tsx'];
    expect(list).toContain('<Link to={agentPath(a.id)}');
    expect(list).not.toContain('linkBase');
  });
});

describe('what the host must do, as the README states it', () => {
  it('says that every address that is not a file of the bundle is a page, also one whose last segment holds a dot', () => {
    expect(readme).toContain('The host must answer every path that is not a file of the bundle with `index.html`');
    expect(readme).toContain('`/proposals/<tenant>.<agent id>.<serial>/`');
  });
});
