// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import contractSrc from '../../API_CONTRACT.md?raw';
import clientSrc from '../api/client.ts?raw';
import type { CurrentUser } from '../api/client';
import { sessionUser } from '../auth/cognito/cognitoConfig';
import { GROUPS_INLINE_MAX, ProfileMenu } from './Sidebar';
import sidebarSrc from './Sidebar.tsx?raw';
import { userEmail, userGroups, userLabel } from './userLabel';

/**
 * The groups a person is shown in the profile menu. They are the ones the API's profile lists
 * (`GET /users/me`, `groups`), which is what the role and the tenants follow from. The token
 * is not read for them.
 *
 * The token below has the shape a sign-in through AWS IAM Identity Center left, as measured
 * on a deployed portal: `cognito:groups` of the ID token holds exactly the group the user pool
 * keeps for the identity provider (`<user pool id>_<provider name>`), and `custom:groups`
 * holds the ids the identity provider sent (`[<id>, <id>]` for a person in two groups). The
 * profile is what the API answers for such a token: those ids, and not the user pool's own
 * group, which it leaves out. The values here are made up.
 */
const sources = import.meta.glob('../**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const production = Object.entries(sources).filter(([path]) => !path.endsWith('.test.ts'));
const apiSources = import.meta.glob('../../../api/portal_api/models/wire.py', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const apiWire = Object.values(apiSources)[0] ?? '';

const POOL = 'eu-west-1_EXAMPLE';
const PROVIDER_GROUP = `${POOL}_workforce`;
const SECURITY = '1a2b3c4d-1111-4222-8333-a1b2c3d4e5f6';
const DEVELOPER = '9f8e7d6c-4444-4555-8666-f6e5d4c3b2a1';

/** The claims of a federated person's ID token, as the user pool issues them. */
const FEDERATED_TOKEN = {
  sub: 'b7c8d9e0-aaaa-4bbb-8ccc-d1e2f3a4b5c6',
  email: 'dana@example.com',
  'cognito:username': 'workforce_dana',
  'cognito:groups': [PROVIDER_GROUP],
  'custom:groups': `[${DEVELOPER}, ${SECURITY}]`,
  identities: [{ providerName: 'workforce', providerType: 'SAML' }],
};
/** What the API answers that person: the groups the identity provider sent, and no other. */
const FEDERATED_PROFILE: CurrentUser = {
  email: 'dana@example.com',
  role: 'operator',
  role_level: 1,
  can_deploy: false,
  oid: FEDERATED_TOKEN.sub,
  name: 'dana@example.com',
  tenants: [{ id: 'ws1', name: 'ws1', line_of_business: '', stages: {} }],
  portal_role: 'security',
  groups: [DEVELOPER, SECURITY],
};
/** A user of the user pool itself: the token's groups and the profile's are the same names. */
const LOCAL_TOKEN = { sub: 'c1d2e3f4-bbbb-4ccc-8ddd-e1f2a3b4c5d6', email: 'lee@example.com', 'cognito:groups': ['platform-engineering', 'finops'] };
const LOCAL_PROFILE: CurrentUser = { ...FEDERATED_PROFILE, email: 'lee@example.com', name: 'lee@example.com', oid: LOCAL_TOKEN.sub, portal_role: 'platform', groups: ['platform-engineering', 'finops'] };

const textOf = (markup: string) =>
  markup
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ')
    .replace(/ ([.,:;])/g, '$1')
    .trim();

/** The menu as the sidebar draws it for a session and a profile: each line from where the sidebar takes it. */
function drawn(token: Record<string, unknown>, profile: CurrentUser): string {
  const session = sessionUser({ expired: false, profile: token });
  return renderToStaticMarkup(
    createElement(ProfileMenu, {
      email: userEmail(profile, session),
      role: profile.role,
      tenants: profile.tenants.map((tenant) => tenant.name).join(', '),
      groups: userGroups(profile),
      onSignOut: () => undefined,
    }),
  );
}

describe('the groups in the profile menu', () => {
  it('are the ones the API’s profile lists for a person who signs in at the organization’s identity source, never the user pool’s own group', () => {
    const page = textOf(drawn(FEDERATED_TOKEN, FEDERATED_PROFILE));
    expect(page).toBe(`dana@example.com Role: operator Tenants: ws1 Groups: ${DEVELOPER}, ${SECURITY} Sign out`);
    expect(page).not.toContain(PROVIDER_GROUP);
    expect(page).not.toContain(POOL);
  });

  it('twin: are the same names as before for a user of the user pool itself', () => {
    expect(textOf(drawn(LOCAL_TOKEN, LOCAL_PROFILE))).toBe('lee@example.com Role: operator Tenants: ws1 Groups: platform-engineering, finops Sign out');
  });

  it('are not taken from the token where the profile lists none: the line is then left out', () => {
    for (const groups of [[], null, undefined]) {
      const page = textOf(drawn(FEDERATED_TOKEN, { ...FEDERATED_PROFILE, groups }));
      expect(page).toBe('dana@example.com Role: operator Tenants: ws1 Sign out');
    }
  });

  it('keeps nothing of the token’s groups in the session the portal holds', () => {
    // The session carries what is shown before the profile is read: the address and the name.
    expect(sessionUser({ expired: false, profile: FEDERATED_TOKEN })).toEqual({ username: 'dana@example.com', name: undefined });
    expect(sessionUser({ expired: false, profile: LOCAL_TOKEN })).toEqual({ username: 'lee@example.com', name: undefined });
    expect(sessionUser({ expired: false, profile: { ...LOCAL_TOKEN, name: 'Lee Example' } })).toEqual({ username: 'lee@example.com', name: 'Lee Example' });
    // Twins: no session, and one that has expired, are no user at all, as before.
    expect(sessionUser(null)).toBeNull();
    expect(sessionUser({ expired: true, profile: LOCAL_TOKEN })).toBeNull();
    // The label of the person is unchanged: the profile's, then the session's.
    expect(userLabel(FEDERATED_PROFILE, sessionUser({ expired: false, profile: FEDERATED_TOKEN }))).toBe('dana@example.com');
  });

  it('reads the claims of the token that name groups nowhere in what the portal ships', () => {
    // Outside comments. The API reads them, on a token it has verified, and says what it read.
    const uncommented = (text: string) => text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
    const reading = production.filter(([, text]) => /cognito:groups|custom:groups/.test(uncommented(text))).map(([path]) => path);
    expect(reading).toEqual([]);
    // Nor is either claim named as the key of a property anywhere, a comment included.
    expect(production.filter(([, text]) => /['"](cognito|custom):groups['"]/.test(text)).map(([path]) => path)).toEqual([]);
    // And no session carries groups for a page to show.
    expect(sources['../auth/authShape.ts']).not.toMatch(/\bgroups\??:/);
  });

  it('are handed to the menu by the sidebar from the profile, and from nowhere else', () => {
    expect(sidebarSrc).toContain('groups={userGroups(currentUser)}');
    expect(sidebarSrc).not.toMatch(/authUser\??\.groups/);
    expect(sidebarSrc.match(/<ProfileMenu\b/g)).toHaveLength(1);
  });
});

describe('a person in many groups', () => {
  // A workforce directory sends every group of the person, and a custom attribute of the user
  // pool holds 2,048 characters: 53 ids in the form the user pool stores them.
  const MANY = Array.from({ length: 53 }, (_, index) => `${String(index).padStart(8, 'a')}-1111-4222-8333-a1b2c3d4e5f6`);
  const menu = (groups: string[]) => renderToStaticMarkup(createElement(ProfileMenu, { email: 'dana@example.com', role: 'operator', tenants: 'ws1', groups, onSignOut: () => undefined }));
  const groupsLine = (markup: string) => /<div([^>]*)>Groups: [^<]*<\/div>/.exec(markup)?.[1] ?? null;

  it('is shown every group in a part of the menu that is bounded and can be scrolled with the keyboard, so that Sign out stays in reach', () => {
    const markup = menu(MANY);
    expect(textOf(markup)).toContain(`Groups: ${MANY.join(', ')}`);
    const attributes = groupsLine(markup);
    expect(attributes).toMatch(/\bmax-h-24\b/);
    expect(attributes).toMatch(/\boverflow-y-auto\b/);
    // A part that scrolls takes the keyboard focus, and says what it is.
    expect(attributes).toContain('tabindex="0"');
    expect(attributes).toContain('role="group"');
    expect(attributes).toContain('aria-label="Your groups"');
    // The way out follows the list.
    expect(markup.indexOf('Sign out')).toBeGreaterThan(markup.indexOf('Groups: '));
    expect([...markup.matchAll(/<button\b/g)]).toHaveLength(1);
  });

  it('twin: a short list is a plain line, drawn as it always was, with no stop of its own for the keyboard', () => {
    const attributes = groupsLine(menu(['platform-engineering', 'finops']));
    expect(attributes).toBe(' class="text-xs text-slate-600"');
    // So is one id, as AWS IAM Identity Center sends it for a person in one group.
    expect(groupsLine(menu([SECURITY]))).toBe(' class="text-xs text-slate-600"');
    // The bound is by the length of what is drawn: one character more than a plain line holds is bounded.
    expect(GROUPS_INLINE_MAX).toBe(60);
    const fits = 'g'.repeat(GROUPS_INLINE_MAX);
    expect(groupsLine(menu([fits]))).toBe(' class="text-xs text-slate-600"');
    expect(groupsLine(menu([`${fits}g`]))).toContain('tabindex="0"');
  });

  it('bounds the two ids of a person in two groups too: in a narrow menu they are many lines', () => {
    // The sidebar can be collapsed, and the menu is then drawn narrow: what is not bounded there grows with every character.
    const attributes = groupsLine(menu([DEVELOPER, SECURITY]));
    expect(attributes).toMatch(/\bmax-h-24\b/);
    expect(attributes).toContain('tabindex="0"');
  });

  it('breaks a long value inside the bounded part, and leaves a plain line to wrap as it did', () => {
    expect(groupsLine(menu(MANY))).toMatch(/\bbreak-words\b/);
    expect(groupsLine(menu(['platform-engineering']))).not.toMatch(/break-/);
  });
});

describe('the profile’s groups in the contract', () => {
  /** Whether an interface of a source text declares a field at its first level. */
  const declares = (source: string, name: string, field: string) => {
    const start = source.search(new RegExp(`\\binterface ${name} \\{`));
    return start >= 0 && new RegExp(`^  ${field}\\??:`, 'm').test(source.slice(start, source.indexOf('\n}', start)));
  };

  it('are declared by the typed client and listed in the contract document', () => {
    expect(declares(clientSrc, 'CurrentUser', 'groups')).toBe(true);
    expect(declares(contractSrc, 'CurrentUser', 'groups')).toBe(true);
    // The contract no longer says that a claim of the token is read for display.
    expect(contractSrc).not.toMatch(/`cognito:groups` claim is read for display/);
  });

  it.skipIf(apiWire === '')('are a field of the profile the API answers', () => {
    const start = apiWire.indexOf('\nclass UserInfo(BaseModel):');
    expect(start).toBeGreaterThan(-1);
    const model = apiWire.slice(start, apiWire.indexOf('\nclass ', start + 1));
    expect(model).toMatch(/^ {4}groups: list\[str\]/m);
  });
});
