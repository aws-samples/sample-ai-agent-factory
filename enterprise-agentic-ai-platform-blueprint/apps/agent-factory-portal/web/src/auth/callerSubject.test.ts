// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import { CALLER_HEADER, MAX_SUBJECT_LENGTH, SUBJECT_CLAIM, isSameOriginTarget, subjectOf } from './callerSubject';

const b64url = (text: string): string => {
  const bytes = new TextEncoder().encode(text);
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
};
/** An unsigned token: the header and signature are never read here. */
const tokenWith = (payload: unknown): string => `${b64url('{"alg":"RS256"}')}.${b64url(JSON.stringify(payload))}.sig`;

describe('subjectOf', () => {
  const both = tokenWith({ sub: 'subject-of-cognito', oid: 'object-id-of-entra', email: 'a@example.com' });

  it('names the header and the claim per provider as the API does', () => {
    expect(CALLER_HEADER).toBe('X-Portal-Caller');
    expect(SUBJECT_CLAIM).toEqual({ cognito: 'sub', entra: 'oid' });
  });

  it('reads sub for Amazon Cognito and oid for Microsoft Entra ID', () => {
    expect(subjectOf(both, 'cognito')).toBe('subject-of-cognito');
    expect(subjectOf(both, 'entra')).toBe('object-id-of-entra');
  });

  it('does not fall back to the other claim when the provider’s claim is absent', () => {
    expect(subjectOf(tokenWith({ sub: 's' }), 'entra')).toBeNull();
    expect(subjectOf(tokenWith({ oid: 'o' }), 'cognito')).toBeNull();
    // The twins: each is read under its own provider.
    expect(subjectOf(tokenWith({ sub: 's' }), 'cognito')).toBe('s');
    expect(subjectOf(tokenWith({ oid: 'o' }), 'entra')).toBe('o');
  });

  it('decodes a payload whose base64url uses - and _ and needs padding', () => {
    // Chosen so the encoded payload contains both URL-safe characters.
    const payload = { sub: 'abc', note: '>>>???' };
    const token = tokenWith(payload);
    expect(token.split('.')[1]).toMatch(/[-_]/);
    expect(subjectOf(token, 'cognito')).toBe('abc');
    for (const sub of ['a', 'ab', 'abc', 'abcd']) expect(subjectOf(tokenWith({ sub }), 'cognito')).toBe(sub);
  });

  it('gives null without a token or without a provider', () => {
    expect(subjectOf(null, 'cognito')).toBeNull();
    expect(subjectOf(undefined, 'cognito')).toBeNull();
    expect(subjectOf('', 'cognito')).toBeNull();
    expect(subjectOf(both, null)).toBeNull();
    expect(subjectOf(both, undefined)).toBeNull();
    expect(subjectOf(both, 'other' as never)).toBeNull();
  });

  it.each([
    ['not three parts', 'cached-token'],
    ['two parts', `${b64url('{}')}.${b64url('{"sub":"s"}')}`],
    ['four parts', `a.${b64url('{"sub":"s"}')}.c.d`],
    ['an empty payload', 'a..c'],
    ['a payload that is not base64', 'a.!!!.c'],
    ['a payload that is not JSON', `a.${b64url('not json')}.c`],
    ['a payload that is not UTF-8', `a.${btoa('\xff\xfe')}.c`],
    ['a payload that is a list', `a.${b64url('["s"]')}.c`],
    ['a payload that is null', `a.${b64url('null')}.c`],
  ])('gives null for %s and never throws', (_name, token) => {
    expect(subjectOf(token, 'cognito')).toBeNull();
  });

  it.each([
    ['missing', {}],
    ['a number', { sub: 42 }],
    ['empty', { sub: '' }],
    ['null', { sub: null }],
    ['text with a space', { sub: 'two words' }],
    ['text with a line break', { sub: 'a\r\nX-Other: b' }],
    ['text outside ASCII', { sub: 'café' }],
    ['longer than the limit', { sub: 'a'.repeat(MAX_SUBJECT_LENGTH + 1) }],
  ])('gives null for a subject that is %s', (_name, payload) => {
    expect(subjectOf(tokenWith(payload), 'cognito')).toBeNull();
  });

  it('accepts a subject at the length limit and the shapes the providers issue', () => {
    expect(subjectOf(tokenWith({ sub: 'a'.repeat(MAX_SUBJECT_LENGTH) }), 'cognito')).toHaveLength(MAX_SUBJECT_LENGTH);
    const guid = '3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b';
    expect(subjectOf(tokenWith({ sub: guid }), 'cognito')).toBe(guid);
    expect(subjectOf(tokenWith({ oid: guid }), 'entra')).toBe(guid);
  });
});

describe('isSameOriginTarget', () => {
  const page = 'https://portal.example.com';

  it('treats a path as same-origin wherever the page is served', () => {
    expect(isSameOriginTarget('/api/v1', page)).toBe(true);
    expect(isSameOriginTarget('/api/v1', undefined)).toBe(true);
  });

  it('treats an absolute URL as same-origin only when it is the page’s origin', () => {
    expect(isSameOriginTarget('https://portal.example.com/api/v1', page)).toBe(true);
    expect(isSameOriginTarget('https://PORTAL.example.com:443/api/v1', page)).toBe(true);
    expect(isSameOriginTarget('https://api.example.com/api/v1', page)).toBe(false);
    expect(isSameOriginTarget('http://portal.example.com/api/v1', page)).toBe(false);
    expect(isSameOriginTarget('https://portal.example.com:8443/api/v1', page)).toBe(false);
    expect(isSameOriginTarget('https://portal.example.com.evil.example/api/v1', page)).toBe(false);
  });

  it('is false for a protocol-relative URL, an unknown page origin, and anything unusable', () => {
    expect(isSameOriginTarget('//api.example.com/api/v1', page)).toBe(false);
    expect(isSameOriginTarget('https://portal.example.com/api/v1', undefined)).toBe(false);
    expect(isSameOriginTarget('', page)).toBe(false);
    expect(isSameOriginTarget(undefined, page)).toBe(false);
    expect(isSameOriginTarget('api/v1', page)).toBe(false);
  });
});
