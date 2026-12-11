// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import { AUTH_401_HALT_MESSAGE } from '../api/authRetry';
import { API_UNREACHABLE_MESSAGE } from '../api/client';
import appSrc from '../App.tsx?raw';
import { NO_PROFILE_CAUSE, PROFILE_GATE_REASON, PROFILE_GATE_TITLE, profileGateCause } from './profileGateView';
import viewSrc from './profileGateView.ts?raw';

describe('profileGateCause', () => {
  it('closes the cause with the helper every other card uses, which is tested with it', () => {
    // `asSentence` lives in components/shared/sentence.ts; its own rules are in sentence.test.ts.
    expect(viewSrc).toContain("import { asSentence } from '../components/shared/sentence';");
    expect(viewSrc).toContain('return asSentence((error ?? \'\').trim() || NO_PROFILE_CAUSE);');
    expect(viewSrc).not.toMatch(/export function asSentence|const CLOSED/);
  });

  it('is the reason of the failure as one sentence', () => {
    expect(profileGateCause('The caller could not be verified, so nothing was read. Try again shortly.')).toBe(
      'The caller could not be verified, so nothing was read. Try again shortly.',
    );
    expect(profileGateCause('Request failed with status code 500')).toBe('Request failed with status code 500.');
  });

  it('says that the API could not be reached for a request that got no answer, not the transport’s words', () => {
    expect(profileGateCause(API_UNREACHABLE_MESSAGE)).toBe('The portal API could not be reached.');
  });

  it('says that no data was returned when there is no reason', () => {
    expect(NO_PROFILE_CAUSE).toBe('No data was returned.');
    for (const none of [null, undefined, '', '   ']) expect(profileGateCause(none)).toBe(NO_PROFILE_CAUSE);
  });

  it('reads as two sentences with the fixed one, whatever the cause', () => {
    expect(PROFILE_GATE_TITLE).toBe('Your profile could not be read');
    expect(PROFILE_GATE_REASON).toBe('Your role decides what the portal offers you, so nothing is shown until it is known.');
    for (const cause of ['Network Error', 'Request failed with status code 502', 'The caller could not be verified.', AUTH_401_HALT_MESSAGE, null]) {
      const read = `${profileGateCause(cause)} ${PROFILE_GATE_REASON}`;
      expect(read).toMatch(/[.!?…]["'”’)\]]* Your role decides/);
    }
  });
});

describe('the page a 401 that persists ends on', () => {
  it('says that the session could not be verified, as the cause of the card, word for word', () => {
    // The API client gives this sentence for a 401 that came back after the one reload.
    expect(profileGateCause(AUTH_401_HALT_MESSAGE)).toBe(AUTH_401_HALT_MESSAGE);
    expect(profileGateCause(AUTH_401_HALT_MESSAGE).startsWith('Your session could not be verified.')).toBe(true);
    expect(profileGateCause(AUTH_401_HALT_MESSAGE)).toContain('Sign out and sign in again.');
  });

  it('offers Sign out in the same card, next to Retry, for every cause', () => {
    const gate = appSrc.slice(appSrc.indexOf('function ProfileGate('), appSrc.indexOf('function AuthGate('));
    const card = gate.slice(gate.indexOf('role="alert">'), gate.indexOf('</main>'));
    expect(card).toContain('{profileGateCause(error)}');
    expect(card).toContain('<button type="button" className={SECONDARY} onClick={() => void signOut()}>Sign out</button>');
    expect(card).toContain('<button type="button" className={PRIMARY} onClick={reload}>Retry</button>');
    // Neither button depends on what the cause is: no branch stands between the card and them.
    expect(card).not.toMatch(/\?\s*\(|&&/);
    expect(gate).toContain('const { signOut } = useAuth();');
  });
});
