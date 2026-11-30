// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import * as callerSubject from './callerSubject';
import source from './callerSubject.ts?raw';
import { CALLER_HEADER, isSameOriginTarget } from './callerSubject';

describe('the caller header', () => {
  it('has the name the API and the firewall know', () => {
    expect(CALLER_HEADER).toBe('X-Portal-Caller');
    // The portal stack's conformance test reads the name from this line of this file.
    expect(source).toMatch(/^export const CALLER_HEADER = 'X-Portal-Caller';$/m);
  });

  it('is not made from a token: nothing here reads a token or names a subject claim', () => {
    expect(Object.keys(callerSubject).sort()).toEqual(['CALLER_HEADER', 'isSameOriginTarget']);
    // What would read a token's payload: decoding it, or a claim name in quotes.
    expect(source).not.toMatch(/atob|JSON\.parse|TextDecoder|split\('\.'\)/);
    expect(source).not.toMatch(/['"](sub|oid)['"]/);
  });
});

describe('isSameOriginTarget', () => {
  const page = 'https://portal.example.com';

  it('treats a path as same-origin wherever the page is served', () => {
    expect(isSameOriginTarget('/api/v1', page)).toBe(true);
    expect(isSameOriginTarget('/api/v1', undefined)).toBe(true);
    expect(isSameOriginTarget('/api/v1', 'http://localhost:5173')).toBe(true);
    expect(isSameOriginTarget('/api/v1/agents/a%2F1?x=1', page)).toBe(true);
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

  it('is false for a value that looks like a path and that a browser resolves to another host', () => {
    // A browser reads a backslash as a slash, and drops tabs and line breaks, before it resolves.
    for (const target of ['/\\api.example.com/api/v1', '/\t/api.example.com/api/v1', '/\n/api.example.com/api/v1', '/\r\\api.example.com/api/v1']) {
      expect(isSameOriginTarget(target, page)).toBe(false);
      expect(isSameOriginTarget(target, undefined)).toBe(false);
      // What the browser would request: another origin, which is why the answer must be false.
      expect(new URL(target, page).origin).toBe('https://api.example.com');
    }
    // The twins: a backslash or a tab later in a path does not change the host.
    expect(isSameOriginTarget('/api/v1\\x', page)).toBe(true);
    expect(isSameOriginTarget('/api\t/v1', page)).toBe(true);
  });

  it('is false when the page has no origin of its own', () => {
    // A page opened from a file reports the origin "null".
    expect(isSameOriginTarget('/api/v1', 'null')).toBe(false);
    expect(isSameOriginTarget('https://portal.example.com/api/v1', 'null')).toBe(false);
  });
});
