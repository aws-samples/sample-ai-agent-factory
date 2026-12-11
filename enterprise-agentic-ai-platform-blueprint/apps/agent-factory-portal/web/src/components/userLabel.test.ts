// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import { userEmail, userGroups, userLabel } from './userLabel';

const SUBJECT = 'a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d';

describe('userLabel', () => {
  it('prefers the display name from the API, then its name, then its email', () => {
    expect(userLabel({ display_name: 'Example Reviewer', name: 'x', email: 'r@example.com' }, null)).toBe('Example Reviewer');
    expect(userLabel({ display_name: null, name: 'Reviewer', email: 'r@example.com' }, null)).toBe('Reviewer');
    expect(userLabel({ name: '  ', email: 'r@example.com' }, null)).toBe('r@example.com');
  });

  it('never shows a token subject, wherever it arrives', () => {
    expect(userLabel({ display_name: SUBJECT, name: SUBJECT, email: 'r@example.com' }, { username: SUBJECT })).toBe('r@example.com');
    expect(userLabel({ name: SUBJECT }, { name: SUBJECT, username: SUBJECT })).toBe('Signed in');
  });

  it('falls back to what the identity provider supplied when the API read failed', () => {
    expect(userLabel(null, { name: 'Provider Name', username: 'p@example.com' })).toBe('Provider Name');
    expect(userLabel(null, { username: 'p@example.com' })).toBe('p@example.com');
    expect(userLabel(null, null)).toBe('Signed in');
  });
});

describe('userEmail', () => {
  it('returns an address only when one is known', () => {
    expect(userEmail({ email: 'r@example.com' }, null)).toBe('r@example.com');
    expect(userEmail(null, { username: 'p@example.com' })).toBe('p@example.com');
    expect(userEmail(null, { username: SUBJECT })).toBeNull();
    expect(userEmail({ email: 'not-an-address' }, null)).toBeNull();
  });
});

describe('userGroups', () => {
  // What a sign-in through AWS IAM Identity Center leaves in the profile, as measured: the ids
  // of the person's groups. The group the user pool keeps for the identity provider is not
  // among them: the API leaves it out.
  const SECURITY = '1a2b3c4d-1111-4222-8333-a1b2c3d4e5f6';
  const DEVELOPER = '9f8e7d6c-4444-4555-8666-f6e5d4c3b2a1';

  it('lists the groups the API’s profile holds, in its order', () => {
    expect(userGroups({ groups: [DEVELOPER, SECURITY] })).toEqual([DEVELOPER, SECURITY]);
    // Twin: a user of the user pool itself, whose groups an administrator gave.
    expect(userGroups({ groups: ['platform-engineering', 'finops'] })).toEqual(['platform-engineering', 'finops']);
  });

  it('lists none where the profile says none, or does not say', () => {
    expect(userGroups({ groups: [] })).toEqual([]);
    expect(userGroups({ groups: null })).toEqual([]);
    expect(userGroups({})).toEqual([]);
    expect(userGroups(null)).toEqual([]);
    expect(userGroups(undefined)).toEqual([]);
  });

  it('takes only names from an answer that holds something else, and never throws', () => {
    expect(userGroups({ groups: 'admins' })).toEqual([]);
    expect(userGroups({ groups: { 0: 'admins' } })).toEqual([]);
    expect(userGroups({ groups: ['ok', 7, '', '  ', null, { name: 'x' }, ' spaced '] })).toEqual(['ok', 'spaced']);
  });
});
