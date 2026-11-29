// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import {
  FIREWALL_BLOCKED_MESSAGE,
  GATEWAY_FORBIDDEN_MESSAGE,
  TOO_MANY_REQUESTS_MESSAGE,
  gatewayErrorMessage,
} from './gatewayErrors';

describe('gatewayErrorMessage', () => {
  it('leaves a body with a detail to the API’s own sentence, whatever the status', () => {
    for (const status of [403, 429, 500]) {
      expect(gatewayErrorMessage(status, { detail: 'Too many requests. Wait a minute and try again.' })).toBeUndefined();
      expect(gatewayErrorMessage(status, { detail: [{ loc: ['query', 'x'], msg: 'bad' }] })).toBeUndefined();
    }
  });

  it('names the gateway for its 403 body', () => {
    expect(gatewayErrorMessage(403, { message: 'Forbidden' })).toBe(GATEWAY_FORBIDDEN_MESSAGE);
    // An empty detail is no detail.
    expect(gatewayErrorMessage(403, { message: 'Forbidden', detail: '' })).toBe(GATEWAY_FORBIDDEN_MESSAGE);
  });

  it('names the firewall for a 403 whose body is not a JSON object', () => {
    expect(gatewayErrorMessage(403, '<html><body>Request blocked.</body></html>')).toBe(FIREWALL_BLOCKED_MESSAGE);
    expect(gatewayErrorMessage(403, undefined)).toBe(FIREWALL_BLOCKED_MESSAGE);
    expect(gatewayErrorMessage(403, '')).toBe(FIREWALL_BLOCKED_MESSAGE);
    expect(FIREWALL_BLOCKED_MESSAGE).toBe("The request was blocked by the portal's firewall.");
  });

  it('says nothing for a 403 with some other JSON body', () => {
    expect(gatewayErrorMessage(403, { message: 'Missing Authentication Token' })).toBeUndefined();
    expect(gatewayErrorMessage(403, {})).toBeUndefined();
  });

  it('asks to wait for a 429 without a detail', () => {
    expect(gatewayErrorMessage(429, { message: 'Too Many Requests' })).toBe(TOO_MANY_REQUESTS_MESSAGE);
    expect(gatewayErrorMessage(429, undefined)).toBe(TOO_MANY_REQUESTS_MESSAGE);
  });

  it('says nothing for other statuses, so the status sentence stands', () => {
    expect(gatewayErrorMessage(401, { message: 'Unauthorized' })).toBeUndefined();
    expect(gatewayErrorMessage(500, { message: 'Internal Server Error' })).toBeUndefined();
    expect(gatewayErrorMessage(404, { message: 'Not Found' })).toBeUndefined();
    expect(gatewayErrorMessage(504, '<html></html>')).toBeUndefined();
    expect(gatewayErrorMessage(undefined, undefined)).toBeUndefined();
  });

  it('uses plain sentences with no status code and no em-dash', () => {
    for (const text of [GATEWAY_FORBIDDEN_MESSAGE, FIREWALL_BLOCKED_MESSAGE, TOO_MANY_REQUESTS_MESSAGE]) {
      expect(text).not.toMatch(/\d{3}/);
      expect(text.endsWith('.')).toBe(true);
    }
  });
});
