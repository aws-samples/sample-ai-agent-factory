// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import { MAX_CALLER_KEY_LENGTH, PROFILE_PATH, callerKeyOf, isProfileRequest, withoutCallerKey } from './callerKey';

/** The form the API issues: 43 characters of the base64url alphabet, no padding. Made up, and built so that it reads as such. */
const KEY = `${'Ab3-_'.repeat(8)}xyz`;

describe('callerKeyOf', () => {
  it('reads the key the API hands out with the profile', () => {
    expect(KEY).toHaveLength(43);
    expect(callerKeyOf({ email: 'a@example.com', role: 'viewer', caller_key: KEY })).toBe(KEY);
  });

  it('gives null for an API that sends none: absent or null', () => {
    expect(callerKeyOf({ email: 'a@example.com', role: 'viewer' })).toBeNull();
    expect(callerKeyOf({ caller_key: null })).toBeNull();
    expect(callerKeyOf({ caller_key: undefined })).toBeNull();
  });

  it.each([
    ['empty', ''],
    ['a number', 42],
    ['a list', [KEY]],
    ['an object', { value: KEY }],
    ['text with a space', 'two words'],
    ['text with a line break', `${KEY}\r\nX-Other: b`],
    ['text with a tab', `${KEY}\t`],
    ['text outside ASCII', 'clé'],
    ['longer than the limit', 'a'.repeat(MAX_CALLER_KEY_LENGTH + 1)],
  ])('gives null for a key that is %s, so it is never put in a header', (_name, value) => {
    expect(callerKeyOf({ caller_key: value })).toBeNull();
  });

  it('accepts any plain header text up to the limit: the key is opaque here', () => {
    expect(callerKeyOf({ caller_key: 'a'.repeat(MAX_CALLER_KEY_LENGTH) })).toHaveLength(MAX_CALLER_KEY_LENGTH);
    // A later form of the key needs no change here, as long as it is header text.
    expect(callerKeyOf({ caller_key: 'v2.abc+/=' })).toBe('v2.abc+/=');
  });

  it.each([null, undefined, 'a page', 7, [], [{ caller_key: KEY }]])('gives null for an answer that is not an object (%s) and never throws', (answer) => {
    expect(callerKeyOf(answer)).toBeNull();
  });
});

describe('withoutCallerKey', () => {
  it('hands the pages the profile without the key', () => {
    const answer = { email: 'a@example.com', role: 'viewer', caller_key: KEY };
    const profile = withoutCallerKey(answer);
    expect(profile).toEqual({ email: 'a@example.com', role: 'viewer' });
    expect(JSON.stringify(profile)).not.toContain(KEY);
    // The answer itself is left as it was.
    expect(answer.caller_key).toBe(KEY);
  });

  it('drops the field also when it is null, and leaves a profile without one as it is', () => {
    expect(withoutCallerKey({ email: 'a@example.com', caller_key: null })).toEqual({ email: 'a@example.com' });
    const older = { email: 'a@example.com', role: 'viewer' };
    expect(withoutCallerKey(older)).toBe(older);
  });

  it('returns an answer that is not an object as it is', () => {
    expect(withoutCallerKey('a page')).toBe('a page');
    expect(withoutCallerKey(null)).toBeNull();
    expect(withoutCallerKey(undefined)).toBeUndefined();
  });
});

describe('isProfileRequest', () => {
  it('is the GET of the profile path, with or without a query string', () => {
    expect(PROFILE_PATH).toBe('/users/me');
    expect(isProfileRequest('get', '/users/me')).toBe(true);
    expect(isProfileRequest('GET', '/users/me')).toBe(true);
    expect(isProfileRequest(undefined, '/users/me')).toBe(true);
    expect(isProfileRequest('get', '/users/me?x=1')).toBe(true);
    expect(isProfileRequest('get', '/users/me#top')).toBe(true);
  });

  it.each([
    ['another method', 'post', '/users/me'],
    ['a longer path', 'get', '/users/me/agents'],
    ['a path that only ends alike', 'get', '/agents/users/me'],
    ['a path with a trailing slash', 'get', '/users/me/'],
    ['another read of the caller', 'get', '/me/agents'],
    ['a path without the leading slash', 'get', 'users/me'],
    ['an absolute URL', 'get', 'https://portal.example.com/api/v1/users/me'],
    ['the path only in the query string', 'get', '/agents?next=/users/me'],
    ['no URL', 'get', undefined],
  ])('is not %s: that request needs the caller header', (_name, method, url) => {
    expect(isProfileRequest(method, url)).toBe(false);
  });
});
