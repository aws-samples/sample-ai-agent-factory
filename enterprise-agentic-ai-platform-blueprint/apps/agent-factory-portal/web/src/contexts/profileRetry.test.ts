// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { describe, expect, it } from 'vitest';
import { PROFILE_RETRY_MS, profileRetryDelay } from './profileRetry';
import contextSrc from './UserContext.tsx?raw';
import appSrc from '../App.tsx?raw';

describe('profileRetryDelay', () => {
  it('waits one second, then three', () => {
    expect([...PROFILE_RETRY_MS]).toEqual([1000, 3000]);
  });

  it.each([undefined, 429, 500, 502, 503, 504])('reads again twice, then stops, for status %s', (status) => {
    expect(profileRetryDelay(0, status)).toBe(1000);
    expect(profileRetryDelay(1, status)).toBe(3000);
    expect(profileRetryDelay(2, status)).toBeNull();
    expect(profileRetryDelay(3, status)).toBeNull();
  });

  it.each([400, 401, 403, 404, 422])('does not read again unasked for status %s', (status) => {
    expect(profileRetryDelay(0, status)).toBeNull();
    expect(profileRetryDelay(1, status)).toBeNull();
  });

  it('gives no delay for an attempt that is not a count', () => {
    expect(profileRetryDelay(-1, 503)).toBeNull();
    expect(profileRetryDelay(Number.NaN, 503)).toBeNull();
  });
});

describe('the profile read (source text of UserContext.tsx)', () => {
  it('exposes reload beside user, isLoading and error', () => {
    expect(contextSrc).toContain('reload: () => void;');
    expect(contextSrc).toContain('value={{ user, isLoading, error, reload }}');
  });

  it('asks the pure rule with the attempt and the status of the failure', () => {
    expect(contextSrc).toContain(
      'profileRetryDelay(read.attempt, err instanceof ApiRequestError ? err.status : undefined)',
    );
  });

  it('stays loading and says nothing while a quiet re-read is pending', () => {
    const failure = contextSrc.slice(contextSrc.indexOf('.catch('), contextSrc.indexOf('return () =>'));
    const quiet = failure.slice(failure.indexOf('if (delay !== null) {'), failure.indexOf('setUser(null);'));
    expect(quiet).toContain('setTimeout(() => setRead({ nonce: read.nonce + 1, attempt: read.attempt + 1 }), delay)');
    expect(quiet).toContain('return;');
    expect(quiet).not.toContain('setError');
    expect(quiet).not.toContain('setIsLoading');
    // Only after the re-reads are used up is the failure reported.
    const reported = failure.slice(failure.indexOf('setUser(null);'));
    expect(reported).toContain('setError(');
    expect(reported).toContain('setIsLoading(false);');
  });

  it('ends loading on success, the positive twin of the failure path', () => {
    const success = contextSrc.slice(contextSrc.indexOf('.then('), contextSrc.indexOf('.catch('));
    expect(success).toContain('setUser(info);');
    expect(success).toContain('setIsLoading(false);');
  });

  it('reads once per change of the read state and clears a pending timer', () => {
    expect(contextSrc).toContain('}, [read]);');
    expect(contextSrc).toContain('if (timer !== undefined) clearTimeout(timer);');
    expect(contextSrc.match(/getCurrentUser\(\)/g)).toHaveLength(1);
  });

  it('starts over with both quiet re-reads when asked', () => {
    const reload = contextSrc.slice(contextSrc.indexOf('const reload = useCallback('), contextSrc.indexOf('return <UserContext.Provider'));
    expect(reload).toContain('setError(null);');
    expect(reload).toContain('setIsLoading(true);');
    expect(reload).toContain('setRead((current) => ({ nonce: current.nonce + 1, attempt: 0 }));');
  });
});

describe('the profile gate (source text of App.tsx)', () => {
  const gate = appSrc.slice(appSrc.indexOf('function ProfileGate('), appSrc.indexOf('function AuthGate('));

  it('renders the portal only when the profile is known', () => {
    expect(gate).toContain('if (user) return <>{children}</>;');
    expect(gate.match(/\{children\}/g)).toHaveLength(1);
    expect(gate.indexOf('if (user) return')).toBeLessThan(gate.indexOf('if (isLoading)'));
  });

  it('shows the cause of the failure and the reason on two lines, never run together', () => {
    expect(gate).toContain('{PROFILE_GATE_TITLE}</h1>');
    const cause = gate.indexOf('<p className="text-sm text-slate-700 mt-1">{profileGateCause(error)}</p>');
    const reason = gate.indexOf('<p className="text-sm text-slate-600 mt-1">{PROFILE_GATE_REASON}</p>');
    expect(cause).toBeGreaterThan(-1);
    expect(reason).toBeGreaterThan(cause);
    // No template joins the two, and the fixed sentence is not written into the page a second time.
    expect(gate).not.toMatch(/\$\{error/);
    expect(gate).not.toContain('Your role decides');
    expect(appSrc).not.toContain('ErrorCard');
  });

  it('offers Retry and Sign out side by side inside the card, Retry first and as the primary one', () => {
    const card = gate.slice(gate.indexOf('role="alert">'), gate.indexOf('</main>'));
    const row = card.slice(card.indexOf('<div className="mt-4 flex flex-wrap items-center gap-2">'));
    const retry = row.indexOf('<button type="button" className={PRIMARY} onClick={reload}>Retry</button>');
    const signOut = row.indexOf('<button type="button" className={SECONDARY} onClick={() => void signOut()}>Sign out</button>');
    expect(retry).toBeGreaterThan(-1);
    expect(signOut).toBeGreaterThan(retry);
    // Both are in the one row, and the row is in the card: nothing follows the card but its end.
    expect(signOut).toBeLessThan(row.indexOf('</div>'));
    expect(gate.match(/<button\b/g)).toHaveLength(2);
    expect(card.match(/<\/div>/g)).toHaveLength(2);
    expect(gate.slice(gate.indexOf('role="alert">')).match(/<button\b/g)).toHaveLength(2);
    // The two buttons differ, and neither carries a margin that would push it under the card.
    expect(appSrc).toMatch(/const PRIMARY = 'px-3\.5 py-1\.5 rounded-lg bg-blue-700 text-white /);
    expect(appSrc).toMatch(/const SECONDARY = 'px-3\.5 py-1\.5 rounded-lg bg-white border border-slate-300 /);
  });

  it('holds the features, the sidebar and every route inside the gate, under the provider', () => {
    const shell = appSrc.slice(appSrc.indexOf('function AuthGate('));
    const open = shell.indexOf('<ProfileGate>');
    const close = shell.indexOf('</ProfileGate>');
    expect(shell.indexOf('<UserProvider>')).toBeGreaterThan(-1);
    expect(shell.indexOf('<UserProvider>')).toBeLessThan(open);
    expect(close).toBeLessThan(shell.indexOf('</UserProvider>'));
    for (const inside of ['<FeaturesProvider', '<Sidebar', '<Routes>', '</Routes>', '</FeaturesProvider>']) {
      expect(shell.indexOf(inside)).toBeGreaterThan(open);
      expect(shell.indexOf(inside)).toBeLessThan(close);
    }
    // The sign-in page stays outside: it needs no profile.
    expect(shell.indexOf('<SignInPage')).toBeLessThan(open);
  });
});
