// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import { afterEach, describe, expect, it, vi } from 'vitest';
import client, { ApiRequestError } from '../api/client';
import { withCause } from '../components/shared/sentence';
import panelSrc from './ActionFailurePanel.tsx?raw';
import tabSrc from './ContainmentTab.tsx?raw';
import { containmentApi, type ContainmentResult, type ContainmentView } from './containmentClient';
import viewSrc from './containmentView.ts?raw';
import {
  DIFFERS_NOTE,
  INCIDENT_RECORD_NOTE,
  NOT_ENABLED_NOTE,
  NOT_READABLE,
  NO_CONTAIN_AUTHORITY_NOTE,
  NO_RELEASE_AUTHORITY_NOTE,
  PARTIAL_NOTE,
  QUIET_BROKEN,
  REPEAT_REASON_FALLBACK,
  REPEAT_TICK_SECONDS,
  REPEAT_UNKNOWN_NOTE,
  SAME_PERSON_NOTE,
  STILL_DENIED_NOTE,
  SWEEP_POLL_LIMIT,
  SWEEP_POLL_SECONDS,
  UNKNOWN_STATE_NOTE,
  VERIFIED_REREAD_SECONDS,
  VERIFIED_UNREAD_NOTE,
  containEffects,
  CONTAIN_DELAY_SECONDS,
  RELEASE_DELAY_SECONDS,
  aboutDuration,
  containmentState,
  eventActionLabel,
  hasNoRuntime,
  hasRepeatSignal,
  incompleteWords,
  isPartial,
  offeredContainment,
  quietReadTellsPage,
  releaseEffects,
  repeatEffects,
  repeatReason,
  repeatUnknown,
  repeatWaitSeconds,
  resultHeadline,
  retryAfterSeconds,
  retryNote,
  sessionsMayRemain,
  sessionsStatus,
  sessionsText,
  settledView,
  showsIncidentRecord,
  splitReason,
  stateCard,
  stepStatusView,
  stepsFromFailure,
  sweepCounts,
  sweepLines,
  sweepOutcomeLabel,
  sweepsNotScheduled,
  sweepsPending,
  verificationSettled,
  verifiedAction,
  verifiedNote,
  viewFromResult,
  waitLeftSeconds,
  type VerifiedAction,
} from './containmentView';
import { FORBIDDEN_TITLE, classifyFailure, type AuditEvent } from './registrationsClient';
import { HISTORY_TRUNCATED_NOTE, historyRows, outcomeView } from './registrationView';

// A placeholder account id: one repeated digit.
const RUNTIME_ARN = `arn:aws:bedrock-agentcore:eu-west-1:${'1'.repeat(12)}:runtime/found-1`;

// The API's own containment rules, when its source is in the tree beside the front end.
const apiRuleSources = import.meta.glob('../../../api/portal_api/actions/containment_rules.py', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const apiRulesSrc = Object.values(apiRuleSources)[0] ?? '';

describe('containmentApi', () => {
  afterEach(() => vi.restoreAllMocks());

  it('reads with GET and writes with POST, only under the agent’s containment path', async () => {
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: {} });
    const post = vi.spyOn(client, 'post').mockResolvedValue({ data: {} });
    await containmentApi.get('agent 1');
    await containmentApi.contain('agent-1', 'Leaking customer data.');
    await containmentApi.release('agent-1', 'Fixed and reviewed.');
    expect(get.mock.calls).toEqual([['/agents/agent%201/containment']]);
    expect(post.mock.calls).toEqual([
      ['/agents/agent-1/containment/contain', { reason: 'Leaking customer data.' }],
      ['/agents/agent-1/containment/release', { reason: 'Fixed and reviewed.' }],
    ]);
  });

  it('stamps a view with the browser’s clock when it arrives, and sends nothing more for it', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(1_764_000_000_000);
    const get = vi.spyOn(client, 'get').mockResolvedValue({ data: { agent_id: 'a', state: 'contained', repeat_after_seconds: 600 } });
    const view = await containmentApi.get('a');
    expect(view).toEqual({ agent_id: 'a', state: 'contained', repeat_after_seconds: 600, received_at_ms: 1_764_000_000_000 });
    // A stamp the API might send is not trusted: the browser's own clock is what is counted from.
    get.mockResolvedValue({ data: { agent_id: 'a', state: 'contained', received_at_ms: 5 } });
    expect((await containmentApi.get('a')).received_at_ms).toBe(1_764_000_000_000);
    expect(get.mock.calls).toEqual([['/agents/a/containment'], ['/agents/a/containment']]);
  });

  it('names the runtime only when one is given, for an agent that has no registration', async () => {
    const post = vi.spyOn(client, 'post').mockResolvedValue({ data: {} });
    await containmentApi.contain('found-1', 'Unregistered.', RUNTIME_ARN);
    await containmentApi.contain('agent-1', 'Registered.', null);
    expect(post.mock.calls[0][1]).toEqual({ reason: 'Unregistered.', runtime_arn: RUNTIME_ARN });
    expect(post.mock.calls[1][1]).toEqual({ reason: 'Registered.' });
  });
});

describe('containmentState', () => {
  it('reads only the exact words', () => {
    expect(containmentState({ state: 'contained' })).toBe('contained');
    expect(containmentState({ state: ' CONTAINED ' })).toBe('contained');
    expect(containmentState({ state: 'not_contained' })).toBe('not_contained');
  });

  it('never reads an unknown or missing state as not contained', () => {
    for (const state of ['', 'unknown', 'partial', 'constructor', 'released']) {
      expect(containmentState({ state })).toBe('unknown');
    }
    expect(containmentState(null)).toBe('unknown');
  });
});

describe('offeredContainment', () => {
  const both = { canContain: true, canRelease: true };
  const containOnly = { canContain: true, canRelease: false };
  const neither = { canContain: false, canRelease: false };
  const none = { contain: false, release: false, repeat: false, releaseBlocked: false };

  it('offers Contain to a holder of the authority when the agent is not contained', () => {
    expect(offeredContainment({ state: 'not_contained' }, containOnly)).toEqual({ ...none, contain: true, note: null });
    expect(offeredContainment({ state: 'not_contained' }, neither)).toEqual({ ...none, note: NO_CONTAIN_AUTHORITY_NOTE });
  });

  it('offers Release to a different person who holds the authority to release', () => {
    expect(offeredContainment({ state: 'contained', contained_by_me: false }, both)).toEqual({ ...none, release: true, note: null });
    expect(offeredContainment({ state: 'contained' }, both).release).toBe(true);
  });

  it('shows Release as unavailable to the person who contained the agent, with the reason', () => {
    expect(offeredContainment({ state: 'contained', contained_by_me: true }, both)).toEqual({ ...none, releaseBlocked: true, note: SAME_PERSON_NOTE });
    expect(SAME_PERSON_NOTE).toBe('You contained this agent. A different person must release it.');
  });

  it('does not show Release at all to someone who may contain but not release', () => {
    expect(offeredContainment({ state: 'contained', contained_by_me: false }, containOnly)).toEqual({ ...none, note: NO_RELEASE_AUTHORITY_NOTE });
    // Not holding the authority comes first: the two-person rule is not the reason then.
    expect(offeredContainment({ state: 'contained', contained_by_me: true }, containOnly)).toEqual({ ...none, note: NO_RELEASE_AUTHORITY_NOTE });
  });

  it('offers nothing when the agent’s cell has not enabled containment, and says why', () => {
    expect(offeredContainment({ state: 'not_contained', enabled: false }, both)).toEqual({ ...none, note: NOT_ENABLED_NOTE });
    expect(offeredContainment({ state: 'contained', enabled: false }, both).release).toBe(false);
    expect(offeredContainment({ state: 'contained', enabled: false, contained_by_me: true }, both).releaseBlocked).toBe(false);
    expect(offeredContainment({ state: 'not_contained', enabled: true }, both).contain).toBe(true);
    expect(NOT_ENABLED_NOTE).toBe('Containment is not available for this agent. Its cell has not given the portal the authority to contain it.');
  });

  it('offers nothing while the state is unknown', () => {
    expect(offeredContainment({ state: 'unknown' }, both)).toEqual({ ...none, note: UNKNOWN_STATE_NOTE });
    expect(offeredContainment(null, both)).toEqual({ ...none, note: UNKNOWN_STATE_NOTE });
    expect(offeredContainment({ state: 'unknown' }, neither).note).toBeNull();
  });

  it('gives the unreadable state as the reason, not the cell, when a state that cannot be read comes with enabled false', () => {
    // A registration that spells its runtime's ARN another way: the API sends unknown, its own
    // sentence in detail, and enabled false. The cell may well have enabled containment.
    const view = { state: 'unknown', enabled: false, runtime_arn: RUNTIME_ARN, detail: 'The registration names its Runtime by an ARN whose partition is not the one of the Runtime’s cell, so its containment state was not read.' };
    expect(offeredContainment(view, both)).toEqual({ ...none, note: UNKNOWN_STATE_NOTE });
    expect(offeredContainment(view, both).note).not.toBe(NOT_ENABLED_NOTE);
    expect(offeredContainment(view, neither).note).toBeNull();
    // A state that was read keeps the cell's reason.
    expect(offeredContainment({ ...view, state: 'not_contained' }, both).note).toBe(NOT_ENABLED_NOTE);
    expect(offeredContainment({ ...view, state: 'contained' }, both).note).toBe(NOT_ENABLED_NOTE);
  });

  it('offers nothing for an agent that has no runtime, and leaves the explanation to the state card', () => {
    expect(offeredContainment({ state: 'unknown', enabled: false, runtime_arn: null }, both)).toEqual({ ...none, note: null });
    // An API that does not send the field is not read as "no runtime": the state is unknown, and the page says that.
    expect(offeredContainment({ state: 'unknown', enabled: false }, both).note).toBe(UNKNOWN_STATE_NOTE);
  });

  describe('stopping the sessions that are left', () => {
    // The API says why containing again is worth it; the page follows that and nothing else.
    const left = { state: 'contained', partial: true, sweeps: { scheduled: 0, done: 0 }, quiet_at: null, repeat_reason: 'sessions_left' };

    it('offers the contain again to whoever may contain, beside the release', () => {
      expect(offeredContainment(left, both)).toEqual({ ...none, repeat: true, release: true, note: null });
      // The role that may contain but not release keeps its remedy.
      expect(offeredContainment(left, containOnly)).toEqual({ ...none, repeat: true, note: NO_RELEASE_AUTHORITY_NOTE });
      expect(offeredContainment(left, neither).repeat).toBe(false);
      // The same view with no reason: nothing to offer.
      expect(offeredContainment({ ...left, repeat_reason: null }, both)).toEqual({ ...none, release: true, note: null });
    });

    it('offers it to the person who contained the agent too: it does not change who holds the containment', () => {
      expect(offeredContainment({ ...left, contained_by_me: true }, both)).toEqual({
        ...none,
        repeat: true,
        releaseBlocked: true,
        note: SAME_PERSON_NOTE,
      });
    });

    it('follows the API’s reason whatever the sweep counts and the quiet time say', () => {
      for (const sweeps of [{ scheduled: 3, done: 1 }, { scheduled: 3, done: 3 }, { scheduled: 0, done: 0 }]) {
        expect(offeredContainment({ ...left, sweeps }, both)).toMatchObject({ repeat: true, release: true });
        expect(offeredContainment({ ...left, sweeps, repeat_reason: null }, both).repeat).toBe(false);
        // Never offered to someone who may not contain.
        expect(offeredContainment({ ...left, sweeps }, neither).repeat).toBe(false);
      }
      // A sweep failed after the quiet one: the reason stands although `quiet_at` is set.
      const quiet = { ...left, partial: false, quiet_at: '2026-11-28T01:30:00Z' };
      expect(offeredContainment({ ...quiet, repeat_reason: 'sweep_failed' }, both).repeat).toBe(true);
      expect(offeredContainment({ ...quiet, repeat_reason: null }, both).repeat).toBe(false);
      // A word this page does not know is still a reason; an empty one is none.
      expect(offeredContainment({ ...quiet, repeat_reason: 'something_new' }, both).repeat).toBe(true);
      expect(offeredContainment({ ...quiet, repeat_reason: '  ' }, both).repeat).toBe(false);
    });

    it('offers it for each of the API’s reasons, and for none of them to a role that may not contain', () => {
      const words = ['result_missing', 'no_background_sweeps', 'sweeps_missing', 'sweep_failed', 'sweep_not_reported', 'sessions_left', 'not_confirmed_quiet'];
      for (const word of words) {
        const view = { state: 'contained', partial: false, sweeps: { scheduled: 2, done: 1 }, quiet_at: null, repeat_reason: word };
        expect(sessionsMayRemain(view)).toBe(true);
        expect(offeredContainment(view, containOnly).repeat).toBe(true);
        expect(offeredContainment(view, neither).repeat).toBe(false);
        expect(sessionsMayRemain({ ...view, repeat_reason: null })).toBe(false);
      }
    });

    it('applies no clock and reads no event: the half hour and the 15 minutes are the API’s', () => {
      // What the page used to work out for itself is gone from the rules and from the tab.
      for (const name of ['sweepsOverdue', 'lastSweepFailed', 'lastWorkingContain', 'repeatMayComeTooSoon', 'SWEEPS_GIVEN_UP_SECONDS', 'REPEAT_AFTER_SECONDS', 'REPEAT_TOO_SOON_CAVEAT', 'SWEEPS_OVERDUE', 'SWEEP_FAILED_LATER_NOTE', 'SWEEPS_UNCONFIRMED_NOTE']) {
        expect(viewSrc).not.toContain(name);
        expect(tabSrc).not.toContain(name);
      }
      // Neither figure, as a number of its own (a colour class such as amber-900 is not one).
      expect(viewSrc).not.toMatch(/(?<![-\w])(900|1800)\b/);
      expect(tabSrc).not.toMatch(/(?<![-\w])(900|1800)\b/);
      expect(offeredContainment.length).toBe(2);
      expect(sessionsStatus.length).toBe(2);
      expect(sessionsMayRemain.length).toBe(1);
      // A containment whose sweeps never reported, with its events: without the API's word, no offer.
      const began = '2026-11-28T01:00:00.000000Z';
      const contain: AuditEvent = {
        event_id: 'c1', request_id: 'r1', at: began, phase: 'result', action: 'contain', outcome: 'allowed', reason: '', actor_label: 'sam@example.com', sessions_found: 2,
      };
      const failedSweep: AuditEvent = { ...contain, event_id: 's3', action: 'sweep', outcome: 'failed', at: '2026-11-28T01:15:10.000000Z' };
      const lost = { state: 'contained', partial: false, sweeps: { scheduled: 2, done: 0 }, quiet_at: null, contained_at: began, events: [failedSweep, contain], repeat_reason: null };
      expect(offeredContainment(lost, both).repeat).toBe(false);
      expect(offeredContainment({ ...lost, repeat_reason: 'sweep_not_reported' }, both).repeat).toBe(true);
    });

    it('keeps a remedy against an older API that sends no reason: partial and not quiet, with no clock', () => {
      // An API rolled back on its own: none of the three repeat fields is in the view.
      const old: Partial<ContainmentView> & { state: string } = { state: 'contained', partial: true, sweeps: { scheduled: 2, done: 2 }, quiet_at: null };
      expect(hasRepeatSignal(old)).toBe(false);
      expect(sessionsMayRemain(old)).toBe(true);
      expect(offeredContainment(old, both)).toEqual({ ...none, repeat: true, release: true, note: null });
      expect(offeredContainment(old, containOnly)).toEqual({ ...none, repeat: true, note: NO_RELEASE_AUTHORITY_NOTE });
      // The person who contained it keeps the remedy too.
      expect(offeredContainment({ ...old, contained_by_me: true }, both)).toMatchObject({ repeat: true, releaseBlocked: true });
      // The card carries the partial warning beside it, and no sentence of the API's.
      expect(sessionsStatus(old, (iso) => iso)).toMatchObject({ partial: true, why: null, quiet: null });
      // A quiet time missing, or blank, is not quiet.
      expect(sessionsMayRemain({ ...old, quiet_at: undefined })).toBe(true);
      expect(sessionsMayRemain({ ...old, quiet_at: '  ' })).toBe(true);
      // Never to a role that may not contain, and the note is not said beside the button.
      expect(offeredContainment(old, neither).repeat).toBe(false);
      expect(offeredContainment(old, { canContain: false, canRelease: true }).repeat).toBe(false);
      expect(repeatUnknown(old, { canContain: true })).toBe(false);
      expect(repeatUnknown(old, { canContain: false })).toBe(false);
      // Not for another state, a cell that has not enabled containment, or no runtime.
      expect(offeredContainment({ ...old, state: 'not_contained' }, both).repeat).toBe(false);
      expect(offeredContainment({ ...old, state: 'unknown' }, both).repeat).toBe(false);
      expect(offeredContainment({ ...old, enabled: false }, both).repeat).toBe(false);
      expect(offeredContainment({ ...old, runtime_arn: null }, both).repeat).toBe(false);
      // The fallback is for an API that sent no repeat field at all. One of the three, null
      // included, is the API's word: with it `partial` and `quiet_at` decide nothing.
      for (const sent of [{ repeat_reason: null }, { repeat_detail: null }, { repeat_after_seconds: null }, { repeat_after_seconds: 600 }]) {
        expect(hasRepeatSignal({ ...old, ...sent })).toBe(true);
        expect(sessionsMayRemain({ ...old, ...sent })).toBe(false);
        expect(offeredContainment({ ...old, ...sent }, both).repeat).toBe(false);
        expect(repeatUnknown({ ...old, ...sent }, { canContain: true })).toBe(false);
      }
      // The tab offers what the rules offer, and nothing of its own beside them.
      expect(tabSrc).toContain('const offerRepeat = offered.repeat;');
      expect(tabSrc).not.toContain('retrySweeps');
    });

    it('offers nothing against an older API whose view gives no ground for it, and says that it cannot tell', () => {
      const old: Partial<ContainmentView> & { state: string } = { state: 'contained', partial: false, sweeps: { scheduled: 2, done: 2 }, quiet_at: null };
      expect(hasRepeatSignal(old)).toBe(false);
      // Not partial: nothing says that a session was left.
      expect(sessionsMayRemain(old)).toBe(false);
      expect(offeredContainment(old, both)).toEqual({ ...none, release: true, note: null });
      // Partial, and a sweep has since found the agent quiet: the stronger statement stands.
      const quiet = { ...old, partial: true, quiet_at: '2026-11-28T01:02:05Z' };
      expect(sessionsMayRemain(quiet)).toBe(false);
      expect(offeredContainment(quiet, both).repeat).toBe(false);
      // `partial` absent, or anything but the boolean true, is not partial.
      expect(sessionsMayRemain({ state: 'contained' })).toBe(false);
      expect(sessionsMayRemain({ state: 'contained', partial: 'true' as unknown as boolean })).toBe(false);
      // The tab then says so to a caller who may contain, and to nobody else.
      for (const view of [old, quiet]) {
        expect(repeatUnknown(view, { canContain: true })).toBe(true);
        expect(repeatUnknown(view, { canContain: false })).toBe(false);
      }
      // With the signal, null included, the page can tell: nothing is said.
      expect(hasRepeatSignal({ repeat_reason: null })).toBe(true);
      expect(hasRepeatSignal({ repeat_reason: 'sweep_failed' })).toBe(true);
      expect(hasRepeatSignal({})).toBe(false);
      expect(hasRepeatSignal(null)).toBe(false);
      expect(repeatUnknown({ ...old, repeat_reason: null }, { canContain: true })).toBe(false);
      expect(repeatUnknown({ ...old, repeat_reason: 'sessions_left' }, { canContain: true })).toBe(false);
      // Not for a state that is not contained, a cell that has not enabled containment, or no runtime.
      expect(repeatUnknown({ ...old, state: 'not_contained' }, { canContain: true })).toBe(false);
      expect(repeatUnknown({ ...old, state: 'unknown' }, { canContain: true })).toBe(false);
      expect(repeatUnknown({ ...old, enabled: false }, { canContain: true })).toBe(false);
      expect(repeatUnknown({ ...old, runtime_arn: null }, { canContain: true })).toBe(false);
      expect(repeatUnknown(null, { canContain: true })).toBe(false);
      expect(REPEAT_UNKNOWN_NOTE).toBe(
        'The API did not say whether sessions of this agent may still be running, so stopping the remaining sessions is not offered on this page.',
      );
      expect(tabSrc).toContain('const repeatNotKnown = repeatUnknown(view, who);');
      expect(tabSrc).toContain('{repeatNotKnown && <p className="text-sm text-slate-700">{REPEAT_UNKNOWN_NOTE}</p>}');
    });

    it('reads the reason word as sent, trimmed, and nothing from a malformed one', () => {
      expect(repeatReason({ repeat_reason: ' sweep_failed ' })).toBe('sweep_failed');
      expect(repeatReason({ repeat_reason: '' })).toBeNull();
      expect(repeatReason({ repeat_reason: null })).toBeNull();
      expect(repeatReason({})).toBeNull();
      expect(repeatReason({ repeat_reason: 7 as unknown as string })).toBeNull();
      expect(repeatReason(null)).toBeNull();
    });

    it('says in the state card why sessions may be left, in the API’s sentence, to every role', () => {
      const time = (iso: string) => `<${iso}>`;
      const view = { state: 'contained', partial: false, sweeps: { scheduled: 2, done: 0 }, quiet_at: null };
      const detail = 'A background sweep of this containment never reported.';
      expect(sessionsStatus({ ...view, repeat_reason: 'sweep_not_reported', repeat_detail: ` ${detail} ` }, time)).toEqual({
        quiet: null,
        quietOnce: null,
        partial: false,
        sweeps: 'Background sweeps: 0 of 2 done.',
        why: detail,
      });
      // No reason: no sentence, whatever detail came with it.
      expect(sessionsStatus({ ...view, repeat_reason: null, repeat_detail: detail }, time).why).toBeNull();
      expect(sessionsStatus(view, time).why).toBeNull();
      // A reason with no sentence, or a word this page does not know, still says something true.
      expect(sessionsStatus({ ...view, repeat_reason: 'sweep_failed', repeat_detail: null }, time).why).toBe(REPEAT_REASON_FALLBACK);
      expect(sessionsStatus({ ...view, repeat_reason: 'something_new', repeat_detail: '  ' }, time).why).toBe(REPEAT_REASON_FALLBACK);
      expect(sessionsStatus({ ...view, repeat_reason: 'something_new', repeat_detail: 'A new sentence.' }, time).why).toBe('A new sentence.');
      expect(REPEAT_REASON_FALLBACK).toBe('Sessions of this agent may still be running.');
      // Nothing is said about another state.
      expect(sessionsStatus({ ...view, state: 'not_contained', repeat_reason: 'sweep_failed', repeat_detail: detail }, time).why).toBeNull();
      // One amber line for every role, with what the deny still does; not said twice beside the partial warning.
      expect(tabSrc).toContain('const sessions = sessionsStatus(view, (iso) => formatDate(iso));');
      expect(tabSrc).toContain('{sessions.why && (');
      expect(tabSrc).toContain("{sessions.partial ? '' : ` ${STILL_DENIED_NOTE}`}");
      expect(STILL_DENIED_NOTE).toBe('Invocations are denied all the same, including on a session that is still running.');
      expect(PARTIAL_NOTE).toBe(
        'Not every session that was running was stopped. Invocations are denied all the same, including on a session that is still running.',
      );
      // The line does not depend on the incident record or on the authority.
      const card = tabSrc.slice(tabSrc.indexOf('{sessions.why && ('), tabSrc.indexOf("{state === 'contained' && incident && (view.contained_by_label"));
      expect(card.length).toBeGreaterThan(50);
      expect(card).not.toMatch(/incident|canContain/);
    });

    it('says what a complete sweep found at the time when a later sweep failed or never reported', () => {
      // `quiet_at` is set by the first complete sweep, normally sweep 2, and stays set. Sweep 3 is
      // there for a session that started late: if it fails or is lost, the API says so.
      const time = (iso: string) => `<${iso}>`;
      const quiet = { state: 'contained', partial: false, sweeps: { scheduled: 2, done: 2 }, quiet_at: '2026-11-28T01:02:05.000000Z' };
      const since = 'No running session since <2026-11-28T01:02:05.000000Z>. Every session the portal could find has ended or was stopped.';
      const once = 'A background sweep at <2026-11-28T01:02:05.000000Z> left no session running.';
      expect([...QUIET_BROKEN].sort()).toEqual(['sweep_failed', 'sweep_not_reported']);
      for (const word of ['sweep_failed', 'sweep_not_reported']) {
        const status = sessionsStatus({ ...quiet, repeat_reason: word, repeat_detail: 'The latest background sweep did not complete.' }, time);
        expect(status).toEqual({ quiet: null, quietOnce: once, partial: false, sweeps: 'Background sweeps: 2 of 2 done.', why: 'The latest background sweep did not complete.' });
      }
      // No reason: quiet, as before.
      expect(sessionsStatus({ ...quiet, repeat_reason: null }, time)).toMatchObject({ quiet: since, quietOnce: null, why: null });
      // A reason that does not take the quiet time away keeps it, with the reason under it.
      expect(sessionsStatus({ ...quiet, repeat_reason: 'sweeps_missing', repeat_detail: 'Not every background sweep of this containment could be scheduled.' }, time)).toMatchObject({
        quiet: since,
        quietOnce: null,
        why: 'Not every background sweep of this containment could be scheduled.',
      });
      // An older API: what `quiet_at` says.
      expect(sessionsStatus(quiet, time)).toMatchObject({ quiet: since, quietOnce: null, why: null });
      // Without a quiet time there is nothing to qualify.
      expect(sessionsStatus({ ...quiet, quiet_at: null, repeat_reason: 'sweep_failed' }, time)).toMatchObject({ quiet: null, quietOnce: null });
      expect(tabSrc).toContain('{sessions.quietOnce && <p className="mt-2 text-sm text-slate-900">{sessions.quietOnce}</p>}');
    });

    it('does not warn of a contain that can come too soon: the button is unavailable for as long as the API says', () => {
      expect(tabSrc).not.toMatch(/tooSoonCaveat|repeat-too-soon/);
      expect(tabSrc).toContain('aria-describedby="containment-reason-hint"');
      expect(tabSrc).toMatch(/const open = \(action: Confirming\) => \{[^}]*setClock\(Date\.now\(\)\);/);
    });

    it('does not offer it when nothing suggests that a session is left', () => {
      expect(offeredContainment({ state: 'contained', partial: false, repeat_reason: null }, both).repeat).toBe(false);
      // A clean contain whose sweeps are still to run. The API can send a wait with no reason then; it offers nothing.
      expect(offeredContainment({ state: 'contained', partial: false, sweeps: { scheduled: 2, done: 1 }, repeat_reason: null, repeat_after_seconds: 840 } as ContainmentView, both).repeat).toBe(false);
      expect(offeredContainment({ ...left, enabled: false }, both).repeat).toBe(false);
      expect(offeredContainment({ ...left, state: 'not_contained' }, both).repeat).toBe(false);
      expect(offeredContainment({ ...left, state: 'unknown' }, both).repeat).toBe(false);
    });
  });
});

describe('the wait before a contain does its work again', () => {
  const arrived = 1_764_000_000_000;
  const view = (after: number | null | undefined, at: number | undefined = arrived) => ({ repeat_after_seconds: after, received_at_ms: at });

  it('counts the API’s figure down from when the view arrived, in whole seconds', () => {
    expect(repeatWaitSeconds(view(600), arrived)).toBe(600);
    expect(repeatWaitSeconds(view(600), arrived + 15_000)).toBe(585);
    expect(repeatWaitSeconds(view(600), arrived + 599_100)).toBe(1);
    expect(repeatWaitSeconds(view(600), arrived + 600_000)).toBe(0);
    // Part of a second is rounded up: the button is not offered early.
    expect(repeatWaitSeconds(view(0.2), arrived)).toBe(1);
  });

  it('never goes below zero, also when the browser’s clock was set back', () => {
    expect(repeatWaitSeconds(view(600), arrived + 3_600_000)).toBe(0);
    // A clock that went backwards counts nothing as elapsed; it never adds to the wait.
    expect(repeatWaitSeconds(view(600), arrived - 60_000)).toBe(600);
  });

  it('gives the full figure without a stamp or a clock, and none without a figure', () => {
    expect(repeatWaitSeconds({ repeat_after_seconds: 600 }, arrived + 60_000)).toBe(600);
    expect(repeatWaitSeconds(view(600), 0)).toBe(600);
    for (const after of [null, undefined, 0, -5, Number.NaN, Number.POSITIVE_INFINITY, '600' as unknown as number]) {
      expect(repeatWaitSeconds(view(after), arrived)).toBe(0);
    }
    expect(repeatWaitSeconds(null, arrived)).toBe(0);
    expect(repeatWaitSeconds(undefined, arrived)).toBe(0);
  });

  it('counts the answer of a contain that came too soon down the same way', () => {
    expect(waitLeftSeconds(612, arrived, arrived + 12_000)).toBe(600);
    expect(waitLeftSeconds(612, arrived, arrived + 700_000)).toBe(0);
    expect(waitLeftSeconds(undefined, undefined, arrived)).toBe(0);
    expect(waitLeftSeconds(612, Number.NaN, arrived)).toBe(612);
  });

  it('words the wait as the API does, also for the half minutes', () => {
    // The API rounds a half minute up, as the page does: the two sentences agree.
    const halves: [number, number][] = [[150, 3], [270, 5], [390, 7], [510, 9], [630, 11], [750, 13], [870, 15]];
    for (const [seconds, minutes] of halves) {
      expect(aboutDuration(seconds, 1)).toBe(`about ${minutes} minutes`);
      expect(retryNote(seconds)).toBe(`Sessions can be swept again in about ${minutes} minutes.`);
    }
    for (let seconds = 120; seconds <= 3600; seconds += 1) {
      expect(aboutDuration(seconds, 1)).toBe(`about ${Math.floor(seconds / 60 + 0.5)} minutes`);
    }
    expect(aboutDuration(119, 1)).toBe('about 119 seconds');
    expect(aboutDuration(90, 1)).toBe('about 90 seconds');
  });
});

describe('the state card after an action on this page', () => {
  const result = (over: Partial<ContainmentResult> = {}): ContainmentResult => ({
    action: 'contain', outcome: 'allowed', request_id: 'req-1', state: 'contained', runtime_arn: RUNTIME_ARN, sweeps_scheduled_in_seconds: [120, 900], ...over,
  });
  const before: ContainmentView = {
    agent_id: 'a-1', state: 'not_contained', enabled: true, runtime_arn: RUNTIME_ARN, enforcement_delay_seconds: 90, release_delay_seconds: 300,
    events: [{ event_id: 'old', request_id: 'r0', at: '2026-11-27T10:00:00Z', phase: 'result', action: 'release', outcome: 'allowed', reason: '', actor_label: 'kim@example.com' }],
  };
  const atMs = 1_764_000_000_000;
  const contained = verifiedAction('a-1', result(), before, atMs) as VerifiedAction;
  const released = verifiedAction('a-1', result({ action: 'release', state: 'not_contained', sweeps_scheduled_in_seconds: null }), { ...before, state: 'contained' }, atMs) as VerifiedAction;
  const both = { canContain: true, canRelease: true };

  it('keeps a result only when it verified one of the two known states', () => {
    expect(contained).toEqual({ agentId: 'a-1', state: 'contained', result: result(), before, atMs });
    expect(released.state).toBe('not_contained');
    for (const state of ['unknown', '', 'partial']) expect(verifiedAction('a-1', result({ state }), before, atMs)).toBeNull();
  });

  it('shows the read when there is no verified action, or one of another agent', () => {
    expect(settledView(before, null, 'a-1', false)).toEqual({ view: before, standing: 'read' });
    expect(settledView(null, null, 'a-1', false)).toEqual({ view: null, standing: 'read' });
    expect(settledView(before, contained, 'a-2', false)).toEqual({ view: before, standing: 'read' });
    expect(settledView(null, contained, 'a-2', true)).toEqual({ view: null, standing: 'read' });
  });

  it('shows the read as soon as it says what the action verified', () => {
    const fresh = { ...before, state: 'contained', contained_at: '2026-11-28T01:00:00Z', contained_by_label: 'sam@example.com' };
    expect(settledView(fresh, contained, 'a-1', false)).toEqual({ view: fresh, standing: 'read' });
    expect(settledView(fresh, contained, 'a-1', true)).toEqual({ view: fresh, standing: 'read' });
    // Stop remaining sessions: the view before the action already says contained.
    const repeat = verifiedAction('a-1', result({ outcome: 'unchanged' }), fresh, atMs) as VerifiedAction;
    expect(settledView(fresh, repeat, 'a-1', false)).toEqual({ view: fresh, standing: 'read' });
  });

  it('shows what the action verified while the read is the one from before, is missing, or is unknown', () => {
    // The reload is in flight: the previous view is still the read.
    for (const holdOver of [false, true]) {
      const slow = settledView(before, contained, 'a-1', holdOver);
      expect(slow.standing).toBe('verified');
      expect(slow.view?.state).toBe('contained');
      // The read failed.
      const failed = settledView(null, contained, 'a-1', holdOver);
      expect(failed.standing).toBe('verified');
      expect(failed.view).toEqual(viewFromResult(before, contained));
      // A newer read that could not tell.
      const unknown = settledView({ ...before, state: 'unknown', detail: 'The policy could not be read.' }, contained, 'a-1', holdOver);
      expect(unknown.standing).toBe('verified');
      expect(unknown.view?.state).toBe('contained');
      expect(unknown.view?.detail).toBeNull();
    }
  });

  it('prefers the action over a newer read that says the opposite only until the re-reads are over', () => {
    // Another object than `before`: a read made after the action, still returning the old state.
    const stale = { ...before };
    const held = settledView(stale, contained, 'a-1', false);
    expect(held.standing).toBe('verified');
    expect(held.view?.state).toBe('contained');
    // After the hold the read is believed, and the card says that it differs.
    expect(settledView(stale, contained, 'a-1', true)).toEqual({ view: stale, standing: 'differs' });
    // The same for a release that a later read contradicts.
    const again = { ...before, state: 'contained' };
    expect(settledView(again, released, 'a-1', false)).toMatchObject({ standing: 'verified', view: { state: 'not_contained' } });
    expect(settledView(again, released, 'a-1', true)).toEqual({ view: again, standing: 'differs' });
    // Positive twin: the same newer read, agreeing, is simply the read.
    expect(settledView({ ...stale, state: 'contained' }, contained, 'a-1', true).standing).toBe('read');
  });

  it('builds the view of a contain from its result, and claims no more than the result says', () => {
    const view = viewFromResult(before, contained);
    expect(view).toEqual({
      ...before,
      state: 'contained',
      enabled: true,
      detail: null,
      contained_at: null,
      contained_by_label: null,
      reason: null,
      quiet_at: null,
      repeat_after_seconds: null,
      repeat_reason: null,
      repeat_detail: null,
      contained_by_me: true,
      partial: false,
      sweeps: { scheduled: 2, done: 0 },
    });
    // The person who contained it is shown Release as unavailable, and no remedy without the API's word.
    expect(offeredContainment(view, both)).toEqual({ contain: false, release: false, repeat: false, releaseBlocked: true, note: SAME_PERSON_NOTE });
    expect(repeatUnknown(view, both)).toBe(false);
    // Its sweeps are watched from the start, and the card says nothing it does not know.
    expect(sweepsPending(view)).toBe(true);
    expect(sessionsStatus(view, (iso) => iso)).toEqual({ quiet: null, quietOnce: null, partial: false, sweeps: 'Background sweeps: 0 of 2 done.', why: null });
    expect(sweepLines(view)).toEqual([]);
  });

  it('carries a partial contain over as partial, but not one whose sweeps could not be scheduled', () => {
    const sessionsLeft = result({ partial: true, steps: [{ id: 'sessions', label: 'Stop', status: 'partial' }] });
    expect(viewFromResult(before, verifiedAction('a-1', sessionsLeft, before, atMs) as VerifiedAction).partial).toBe(true);
    const noSweeps = result({ partial: true, sweeps_scheduled_in_seconds: [], steps: [{ id: 'background', label: 'Sweeps', status: 'failed' }] });
    const view = viewFromResult(before, verifiedAction('a-1', noSweeps, before, atMs) as VerifiedAction);
    expect(view.partial).toBe(false);
    expect(view.sweeps).toEqual({ scheduled: 0, done: 0 });
    // A result without the list, and no view to build on.
    const bare = viewFromResult(null, verifiedAction('a-1', result({ sweeps_scheduled_in_seconds: undefined, runtime_arn: undefined }), null, atMs) as VerifiedAction);
    expect(bare).toMatchObject({ agent_id: 'a-1', state: 'contained', sweeps: { scheduled: 0, done: 0 }, events: [], contained_by_me: true });
    expect(hasNoRuntime(bare)).toBe(false);
  });

  it('does not make the caller the holder after a contain of an agent that was already contained', () => {
    // Another person contained the agent; this caller may contain and release.
    const others: ContainmentView = {
      ...before, state: 'contained', contained_by_me: false, partial: true, contained_at: '2026-11-28T01:00:00Z', contained_by_label: 'sam@example.com',
      sweeps: { scheduled: 2, done: 2 }, repeat_reason: 'sweep_failed', repeat_detail: 'The latest background sweep did not complete.', repeat_after_seconds: null,
    };
    const swept = result({ outcome: 'unchanged', sessions: { discovery: 'ok', found: 1, stopped: 1 } });
    const repeat = verifiedAction('a-1', swept, others, atMs) as VerifiedAction;
    // While the view from before is still the read it agrees, and is shown as it is.
    expect(settledView(others, repeat, 'a-1', false)).toEqual({ view: others, standing: 'read' });
    // The read after "Stop remaining sessions" failed, or could not tell: the card shows what
    // the action verified, for as long as that lasts.
    const unread = [null, { ...others, state: 'unknown', detail: 'The policy could not be read.' }];
    for (const read of unread) {
      for (const holdOver of [false, true]) {
        const { view, standing } = settledView(read, repeat, 'a-1', holdOver);
        expect(standing).toBe('verified');
        expect(view).toMatchObject({ state: 'contained', contained_by_me: false, partial: true });
        // Release is offered, not shown as blocked with "You contained this agent."
        expect(offeredContainment(view, both)).toEqual({ contain: false, release: true, repeat: false, releaseBlocked: false, note: null });
      }
    }
    // Twin: the person who holds the containment sweeps again and stays the holder.
    const mine = { ...others, contained_by_me: true, partial: false };
    const own = verifiedAction('a-1', swept, mine, atMs) as VerifiedAction;
    for (const read of [null, { ...mine, state: 'unknown' }]) {
      const { view, standing } = settledView(read, own, 'a-1', true);
      expect(standing).toBe('verified');
      expect(view).toMatchObject({ state: 'contained', contained_by_me: true, partial: false });
      expect(offeredContainment(view, both)).toMatchObject({ release: false, releaseBlocked: true, note: SAME_PERSON_NOTE });
    }
    // `partial` describes the contain that holds: a repeat that left a session does not change it, either way.
    const leftOne = result({ outcome: 'unchanged', partial: true, steps: [{ id: 'sessions', label: 'Stop', status: 'partial' }] });
    expect(viewFromResult(mine, verifiedAction('a-1', leftOne, mine, atMs) as VerifiedAction).partial).toBe(false);
    expect(viewFromResult(others, verifiedAction('a-1', leftOne, others, atMs) as VerifiedAction).partial).toBe(true);
    // An agent the page showed as not contained, that somebody else had contained meanwhile:
    // the API answers `unchanged`, and no view says who holds it. The caller is not claimed to.
    const late = verifiedAction('a-1', result({ outcome: 'unchanged' }), before, atMs) as VerifiedAction;
    for (const read of [before, null, { ...before }]) {
      const { view, standing } = settledView(read, late, 'a-1', false);
      expect(standing).toBe('verified');
      expect(view?.contained_by_me).toBe(false);
      expect(offeredContainment(view, both)).toMatchObject({ release: true, releaseBlocked: false });
    }
    // Twin: the contain that began the containment makes the caller its holder, as before.
    for (const read of [before, null, { ...before }]) {
      const { view } = settledView(read, contained, 'a-1', false);
      expect(view?.contained_by_me).toBe(true);
      expect(offeredContainment(view, both)).toMatchObject({ release: false, releaseBlocked: true, note: SAME_PERSON_NOTE });
    }
    // A release claims no holder, whatever the view before said.
    expect(viewFromResult(mine, released).contained_by_me).toBe(false);
  });

  it('builds the view of a release with everything of the containment cleared', () => {
    const held: ContainmentView = {
      ...before, state: 'contained', contained_by_me: true, partial: true, contained_at: '2026-11-28T01:00:00Z', contained_by_label: 'sam@example.com', reason: 'Leak.',
      quiet_at: '2026-11-28T01:02:05Z', sweeps: { scheduled: 2, done: 2 }, repeat_reason: 'sweep_failed', repeat_detail: 'The latest background sweep did not complete.', repeat_after_seconds: 30,
      detail: 'Who contained the agent could not be established.',
    };
    const view = viewFromResult(held, released);
    expect(view).toMatchObject({
      state: 'not_contained', contained_by_me: false, partial: false, contained_at: null, contained_by_label: null, reason: null, quiet_at: null,
      sweeps: { scheduled: 0, done: 0 }, repeat_reason: null, repeat_detail: null, repeat_after_seconds: null, detail: null, enabled: true,
    });
    // The delays and the history on screen are kept until the read brings new ones.
    expect(view.release_delay_seconds).toBe(300);
    expect(view.events).toBe(held.events);
    // Contain is offered again to who may contain.
    expect(offeredContainment(view, both)).toEqual({ contain: true, release: false, repeat: false, releaseBlocked: false, note: null });
    expect(offeredContainment(view, { canContain: false, canRelease: true }).note).toBe(NO_CONTAIN_AUTHORITY_NOTE);
    expect(sessionsStatus(view, (iso) => iso)).toEqual({ quiet: null, quietOnce: null, partial: false, sweeps: null, why: null });
    expect(repeatWaitSeconds(view, atMs)).toBe(0);
  });

  it('drops the verified action once a read made after it agrees, and not before', () => {
    const fresh = { ...before, state: 'contained' };
    expect(verificationSettled(fresh, contained, 'a-1')).toBe(true);
    // The read from before the action, a failed read, a stale read and an unknown one settle nothing.
    expect(verificationSettled(before, contained, 'a-1')).toBe(false);
    expect(verificationSettled(null, contained, 'a-1')).toBe(false);
    expect(verificationSettled({ ...before }, contained, 'a-1')).toBe(false);
    expect(verificationSettled({ ...before, state: 'unknown' }, contained, 'a-1')).toBe(false);
    // The view from before a repeated contain agrees but is not a read made after it.
    const repeat = verifiedAction('a-1', result({ outcome: 'unchanged' }), fresh, atMs) as VerifiedAction;
    expect(verificationSettled(fresh, repeat, 'a-1')).toBe(false);
    expect(verificationSettled({ ...fresh }, repeat, 'a-1')).toBe(true);
    // Another agent's action is dropped at once; nothing to drop without one.
    expect(verificationSettled(null, contained, 'a-2')).toBe(true);
    expect(verificationSettled(fresh, null, 'a-1')).toBe(false);
  });

  it('reads again after 2, 4, 8 and 16 seconds, and words the three notes', () => {
    expect([...VERIFIED_REREAD_SECONDS]).toEqual([2, 4, 8, 16]);
    expect(verifiedNote('28 Nov 2026, 01:00')).toBe('As verified by your action at 28 Nov 2026, 01:00. The state is being read again.');
    expect(VERIFIED_UNREAD_NOTE).toBe('The state could not be read again since your action. What is shown is what the action verified.');
    expect(DIFFERS_NOTE).toBe('This state was read after your action and differs from what the action verified. The history shows what was done since.');
  });
});

describe('background sweeps', () => {
  const at = (iso: string) => `<${iso}>`;
  const held = (over: Partial<ContainmentView> = {}): ContainmentView => ({ agent_id: 'a', state: 'contained', ...over });

  it('counts whole sweeps, never more done than scheduled, and nothing from a malformed answer', () => {
    expect(sweepCounts(held({ sweeps: { scheduled: 2, done: 1 } }))).toEqual({ scheduled: 2, done: 1 });
    expect(sweepCounts(held({ sweeps: { scheduled: 2, done: 5 } }))).toEqual({ scheduled: 2, done: 2 });
    expect(sweepCounts(held({ sweeps: { scheduled: -1, done: 1 } }))).toEqual({ scheduled: 0, done: 0 });
    expect(sweepCounts(held({ sweeps: null }))).toEqual({ scheduled: 0, done: 0 });
    expect(sweepCounts(held())).toEqual({ scheduled: 0, done: 0 });
    expect(sweepCounts(null)).toEqual({ scheduled: 0, done: 0 });
    expect(sweepCounts(held({ sweeps: { scheduled: Number.NaN, done: 1 } }))).toEqual({ scheduled: 0, done: 0 });
  });

  it('is pending only while a sweep of a contained agent has not run', () => {
    expect(sweepsPending(held({ sweeps: { scheduled: 2, done: 1 } }))).toBe(true);
    expect(sweepsPending(held({ sweeps: { scheduled: 2, done: 2 } }))).toBe(false);
    expect(sweepsPending(held({ sweeps: { scheduled: 0, done: 0 } }))).toBe(false);
    // After a release nothing is watched: a late sweep stops nothing.
    expect(sweepsPending(held({ state: 'not_contained', sweeps: { scheduled: 2, done: 0 } }))).toBe(false);
    expect(sweepsPending(held({ state: 'unknown', sweeps: { scheduled: 2, done: 0 } }))).toBe(false);
    expect(sweepsPending(null)).toBe(false);
  });

  it('reads the state again every 20 seconds, for at most 40 minutes', () => {
    expect(SWEEP_POLL_SECONDS).toBe(20);
    // The last sweep starts 15 minutes after the contain and can run for 15 more.
    expect(SWEEP_POLL_SECONDS * SWEEP_POLL_LIMIT).toBeGreaterThanOrEqual(30 * 60);
  });

  it('says how many sweeps have run', () => {
    expect(sessionsStatus(held({ sweeps: { scheduled: 2, done: 1 } }), at)).toEqual({
      quiet: null,
      quietOnce: null,
      partial: false,
      sweeps: 'Background sweeps: 1 of 2 done.',
      why: null,
    });
    expect(sessionsStatus(held({ sweeps: { scheduled: 0, done: 0 } }), at).sweeps).toBeNull();
  });

  it('says since when no session is running, in place of the partial warning', () => {
    const status = sessionsStatus(held({ partial: true, sweeps: { scheduled: 3, done: 2 }, quiet_at: '2026-11-28T01:32:10Z' }), at);
    expect(status.quiet).toBe('No running session since <2026-11-28T01:32:10Z>. Every session the portal could find has ended or was stopped.');
    expect(status.partial).toBe(false);
    expect(status.why).toBeNull();
    expect(status.sweeps).toBe('Background sweeps: 2 of 3 done.');
  });

  it('keeps the partial warning until a sweep has confirmed that no session is running', () => {
    expect(sessionsStatus(held({ partial: true }), at)).toEqual({ quiet: null, quietOnce: null, partial: true, sweeps: null, why: null });
    expect(sessionsStatus(held({ partial: true, sweeps: { scheduled: 3, done: 1 } }), at).partial).toBe(true);
    expect(sessionsStatus(held({ partial: true, quiet_at: '  ' }), at).partial).toBe(true);
  });

  it('leaves the partial warning to the API’s sentence when that says the same, and keeps it beside any other reason', () => {
    const detail = 'The contain left sessions running, and no background sweep has confirmed since that none is.';
    expect(sessionsStatus(held({ partial: true, repeat_reason: 'sessions_left', repeat_detail: detail }), at)).toMatchObject({ partial: false, why: detail });
    // While sweeps are still due the API gives no reason yet: the partial warning stands alone.
    expect(sessionsStatus(held({ partial: true, sweeps: { scheduled: 3, done: 1 }, repeat_reason: null }), at)).toMatchObject({ partial: true, why: null });
    for (const word of ['result_missing', 'no_background_sweeps', 'sweeps_missing', 'sweep_failed', 'sweep_not_reported', 'not_confirmed_quiet']) {
      expect(sessionsStatus(held({ partial: true, repeat_reason: word }), at).partial).toBe(true);
    }
    // Every sweep ran and none confirmed quiet: the API's word, not a count on the page.
    expect(sessionsStatus(held({ sweeps: { scheduled: 2, done: 2 } }), at).why).toBeNull();
    expect(sessionsStatus(held({ sweeps: { scheduled: 2, done: 2 }, repeat_reason: 'not_confirmed_quiet', repeat_detail: 'Every background sweep has run, and none confirmed that no session is still running.' }), at).why).toBe(
      'Every background sweep has run, and none confirmed that no session is still running.',
    );
  });

  it('says nothing about sessions for an agent that is not contained', () => {
    const nothing = { quiet: null, quietOnce: null, partial: false, sweeps: null, why: null };
    expect(sessionsStatus(held({ state: 'not_contained', partial: true, sweeps: { scheduled: 2, done: 2 }, quiet_at: 'x', repeat_reason: 'sweep_failed' }), at)).toEqual(nothing);
    expect(sessionsStatus(held({ state: 'unknown', partial: true, repeat_reason: 'sessions_left' }), at)).toEqual(nothing);
    expect(sessionsStatus(null, at)).toEqual(nothing);
  });

  it('knows when sessions may be left: when the API gives a reason, and without its word only for partial and not quiet', () => {
    expect(sessionsMayRemain(held({ repeat_reason: 'sessions_left' }))).toBe(true);
    // Whatever the counts and the quiet time say.
    expect(sessionsMayRemain(held({ partial: false, sweeps: { scheduled: 2, done: 1 }, quiet_at: '2026-11-28T01:32:10Z', repeat_reason: 'sweep_failed' }))).toBe(true);
    expect(sessionsMayRemain(held({ partial: true, sweeps: { scheduled: 3, done: 3 }, repeat_reason: null }))).toBe(false);
    expect(sessionsMayRemain(held({ partial: true, repeat_reason: null }))).toBe(false);
    // An older API sends none of the repeat fields: partial and not quiet is the one ground left.
    expect(sessionsMayRemain(held({ partial: true }))).toBe(true);
    expect(sessionsMayRemain(held({ partial: true, quiet_at: '2026-11-28T01:32:10Z' }))).toBe(false);
    expect(sessionsMayRemain(held({ partial: false, sweeps: { scheduled: 2, done: 2 } }))).toBe(false);
    // An agent that is not contained has no sessions to stop, whatever came with it.
    expect(sessionsMayRemain(held({ state: 'not_contained', repeat_reason: 'sessions_left' }))).toBe(false);
    expect(sessionsMayRemain(held({ state: 'unknown', repeat_reason: 'sessions_left' }))).toBe(false);
    expect(sessionsMayRemain(null)).toBe(false);
  });

  it('says what stopping the remaining sessions does, and mentions sweeps only where there are any', () => {
    expect(repeatEffects(false)).toEqual([
      'The agent stays contained. Its policy is not changed.',
      'Sessions that the portal can find and that are still running are stopped.',
      'Nothing is deleted, and who may release the agent does not change.',
    ]);
    expect(repeatEffects(true)[2]).toBe('Background sweeps are scheduled again.');
    expect(repeatEffects(true)).toHaveLength(4);
  });

  it('knows from a result that the sweeps could not be scheduled, for the headline', () => {
    const step = (status: string) => ({ id: 'background', label: 'Stop remaining sessions in the background', status });
    expect(sweepsNotScheduled({ steps: [step('failed')] })).toBe(true);
    expect(sweepsNotScheduled({ steps: [step('scheduled')] })).toBe(false);
    // Without a sweep queue the step does not exist.
    expect(sweepsNotScheduled({ steps: [{ id: 'sessions', label: 'x', status: 'failed' }] })).toBe(false);
    expect(sweepsNotScheduled({})).toBe(false);
    expect(sweepsNotScheduled(null)).toBe(false);
    // The remedy after such a result is offered on the API's word (`sweeps_missing` on the view),
    // so it is also there after a reload and for another person. The tab keeps no rule of its own.
    expect(tabSrc).not.toMatch(/retrySweeps|sweepsNotScheduled/);
  });
});

describe('each sweep of the containment that holds', () => {
  const sweepEvent = (over: Partial<AuditEvent>): AuditEvent => ({
    event_id: 'e',
    request_id: 'req-1',
    at: '2026-11-28T01:02:05.000000Z',
    phase: 'result',
    action: 'sweep',
    outcome: 'allowed',
    reason: '',
    actor_label: 'Agent Factory Portal (background sweep)',
    actor_role: 'system',
    ...over,
  });
  const view = (events: AuditEvent[], over: Partial<ContainmentView> = {}): ContainmentView => ({
    agent_id: 'a',
    state: 'contained',
    contained_at: '2026-11-28T01:00:00.000000Z',
    events,
    ...over,
  });

  it('lists them oldest first, with what each checked, stopped, found ended and failed', () => {
    const lines = sweepLines(
      view([
        sweepEvent({ event_id: 's2', sweep: 2, at: '2026-11-28T01:02:05.000000Z', sessions_found: 3, sessions_stopped: 0, sessions_not_active: 3, sessions_failed: 0 }),
        sweepEvent({ event_id: 's1', sweep: 1, at: '2026-11-28T01:00:04.000000Z', outcome: 'failed', sessions_found: 3, sessions_stopped: 2, sessions_not_active: 0, sessions_failed: 1 }),
        // The contain itself is not a sweep.
        { ...sweepEvent({ event_id: 'c', action: 'contain', at: '2026-11-28T01:00:00.000000Z' }) },
      ]),
    );
    expect(lines).toEqual([
      { key: 's1', label: 'Sweep 1', at: '2026-11-28T01:00:04.000000Z', counts: '3 checked, 2 stopped, 0 already ended, 1 failed', outcome: 'Incomplete' },
      { key: 's2', label: 'Sweep 2', at: '2026-11-28T01:02:05.000000Z', counts: '3 checked, 0 stopped, 3 already ended, 0 failed', outcome: 'Complete' },
    ]);
  });

  it('leaves out the sweeps of an earlier containment, and says nothing for an agent that is not contained', () => {
    const earlier = sweepEvent({ event_id: 'old', sweep: 3, at: '2026-11-27T20:15:00.000000Z', outcome: 'failed' });
    expect(sweepLines(view([earlier]))).toEqual([]);
    expect(sweepLines(view([sweepEvent({})], { state: 'not_contained' }))).toEqual([]);
    // Contained by other means: no containment of the portal's whose sweeps these could be.
    expect(sweepLines(view([sweepEvent({})], { contained_at: null }))).toEqual([]);
    expect(sweepLines(null)).toEqual([]);
  });

  it('gives no counts for a sweep that ended before it listed any session, and no number when there is none', () => {
    const [line] = sweepLines(view([sweepEvent({ event_id: 's', outcome: 'skipped', sweep: null, sessions_found: null })]));
    expect(line).toMatchObject({ label: 'Sweep', counts: '', outcome: 'Skipped' });
  });

  it('words a sweep’s outcome as complete or not: it is not a decision', () => {
    expect(sweepOutcomeLabel('allowed')).toBe('Complete');
    expect(sweepOutcomeLabel('failed')).toBe('Incomplete');
    expect(sweepOutcomeLabel('skipped')).toBe('Skipped');
    expect(sweepOutcomeLabel('paused')).toBe('paused');
    expect(sweepOutcomeLabel('')).toBe('Unknown');
  });

  it('lists a failed sweep as incomplete and draws no conclusion from it: that is the API’s', () => {
    const failed = sweepEvent({ event_id: 's2', sweep: 2, outcome: 'failed' });
    const clean = sweepEvent({ event_id: 's1', sweep: 1, at: '2026-11-28T01:00:04.000000Z' });
    const cleanContain = { ...view([failed, clean]), partial: false, sweeps: { scheduled: 2, done: 1 }, quiet_at: null };
    expect(sweepLines(cleanContain).map((line) => line.outcome)).toEqual(['Complete', 'Incomplete']);
    // The events alone offer nothing; the API's reason does.
    expect(sessionsMayRemain({ ...cleanContain, repeat_reason: null })).toBe(false);
    expect(offeredContainment({ ...cleanContain, repeat_reason: null }, { canContain: true, canRelease: false }).repeat).toBe(false);
    expect(offeredContainment({ ...cleanContain, repeat_reason: 'sweep_failed' }, { canContain: true, canRelease: false }).repeat).toBe(true);
  });
});

describe('the incident record', () => {
  const responder = { canContain: true, canRelease: false };
  const reader = { canContain: false, canRelease: false };

  it('is shown to a role that can contain or release', () => {
    expect(showsIncidentRecord({ events: [] }, responder)).toBe(true);
    expect(showsIncidentRecord({ events: [] }, { canContain: false, canRelease: true })).toBe(true);
  });

  it('is not shown to another role, which the API sends none of it', () => {
    expect(showsIncidentRecord({ events: [], contained_by_label: null, reason: null }, reader)).toBe(false);
    expect(showsIncidentRecord({}, reader)).toBe(false);
    expect(showsIncidentRecord(null, reader)).toBe(false);
    expect(INCIDENT_RECORD_NOTE).toBe('Who contained this agent, why, and the history are shown to the security, platform and SRE roles.');
  });

  it('shows whatever the API did send', () => {
    expect(showsIncidentRecord({ events: [{ event_id: 'e' } as AuditEvent] }, reader)).toBe(true);
    expect(showsIncidentRecord({ contained_by_label: 'sam@example.com' }, reader)).toBe(true);
    expect(showsIncidentRecord({ reason: 'Leaking data.' }, reader)).toBe(true);
  });
});

describe('stateCard', () => {
  it('describes the two known states in fixed words', () => {
    expect(stateCard({ state: 'contained' })).toMatchObject({
      heading: 'Contained',
      body: 'Invocations of this agent are denied. Nothing was deleted, and it can be released.',
    });
    expect(stateCard({ state: 'not_contained' })).toMatchObject({ heading: 'Not contained', body: 'Invocations of this agent are not denied by the portal.', note: null });
  });

  it('adds what the API says about a state it knows, as sent', () => {
    // A statement that carries the portal's identifier and is not the one the portal writes: not
    // contained by the portal. It may or may not deny invocation, and the API's sentence says so.
    const decoy = 'A statement with the portal’s identifier is in the Runtime’s resource policy, but it is not the statement the portal writes and may or may not deny invocation; contain the agent to replace it.';
    const card = stateCard({ state: 'not_contained', detail: decoy });
    expect(card).toMatchObject({ heading: 'Not contained', body: 'Invocations of this agent are not denied by the portal.', note: decoy });
    // The page's own sentence must not say more than the API's: it never says that the agent can be invoked.
    expect(`${card.heading} ${card.body}`).not.toMatch(/can be invoked/i);
    expect(stateCard({ state: 'not_contained' }).body).not.toMatch(/can be invoked/i);
    const holder = 'Who contained the agent could not be established: the Runtime’s history holds more than 2000 events since its last contain or release.';
    expect(stateCard({ state: 'contained', detail: ` ${holder} ` })).toMatchObject({ heading: 'Contained', note: holder });
    expect(stateCard({ state: 'contained', detail: ' ' }).note).toBeNull();
    // For an unknown state the sentence is the body, not a second note.
    expect(stateCard({ state: 'unknown', runtime_arn: RUNTIME_ARN, detail: 'The policy could not be read.' }).note).toBeNull();
    expect(stateCard({ state: 'unknown', runtime_arn: null, detail: 'This agent has no Runtime.' }).note).toBeNull();
  });

  it('gives the API’s reason for an unknown state, and never calls it not contained', () => {
    const noReader = 'There is no reader in this agent’s account, so its containment state cannot be read.';
    expect(stateCard({ state: 'unknown', runtime_arn: RUNTIME_ARN, detail: noReader })).toMatchObject({
      heading: 'Containment state unknown',
      body: `${noReader} Whether the agent can be invoked is therefore not known.`,
    });
    expect(stateCard({ state: 'unknown' }).body).toBe(
      'The runtime’s resource policy could not be read. Whether the agent can be invoked is therefore not known.',
    );
    expect(stateCard({ state: 'something-new', detail: ' ' }).heading).toBe('Containment state unknown');
  });

  it('closes a reason that is only an error code or a status before the sentence that follows it', () => {
    const follows = 'Whether the agent can be invoked is therefore not known.';
    expect(stateCard({ state: 'unknown', runtime_arn: RUNTIME_ARN, detail: 'AccessDeniedException' }).body).toBe(`AccessDeniedException. ${follows}`);
    expect(stateCard({ state: 'unknown', runtime_arn: RUNTIME_ARN, detail: 'The policy could not be read (AccessDeniedException)' }).body).toBe(
      `The policy could not be read (AccessDeniedException). ${follows}`,
    );
    // The twins: a reason that is a sentence is left as it is, and so is one that ends inside a bracket.
    expect(stateCard({ state: 'unknown', runtime_arn: RUNTIME_ARN, detail: 'The policy could not be read.' }).body).toBe(`The policy could not be read. ${follows}`);
    expect(stateCard({ state: 'unknown', runtime_arn: RUNTIME_ARN, detail: 'The policy could not be read (try again later.)' }).body).toBe(
      `The policy could not be read (try again later.) ${follows}`,
    );
    // The view keeps no rule of its own for where a sentence ends.
    expect(viewSrc).toContain("import { asSentence } from '../components/shared/sentence';");
    expect(viewSrc).not.toMatch(/const sentence = /);
  });

  it('says there is nothing to contain when the agent has no runtime', () => {
    expect(stateCard({ state: 'unknown', runtime_arn: null, detail: 'This agent has no Runtime.' })).toMatchObject({
      heading: 'No runtime to contain',
      body: 'This agent has no Runtime.',
    });
    expect(stateCard({ state: 'unknown', runtime_arn: '' }).body).toBe('This agent has no runtime.');
    expect(hasNoRuntime({ runtime_arn: null })).toBe(true);
    expect(hasNoRuntime({ runtime_arn: RUNTIME_ARN })).toBe(false);
    expect(hasNoRuntime({})).toBe(false);
    expect(hasNoRuntime(null)).toBe(false);
  });
});

describe('partial results', () => {
  const contained = (over: Partial<ContainmentResult> = {}): ContainmentResult => ({
    action: 'contain',
    outcome: 'allowed',
    request_id: 'req-1',
    state: 'contained',
    changed: true,
    partial: false,
    enforcement_delay_seconds: 90,
    steps: [
      { id: 'policy', label: 'Deny invocation of the Runtime', status: 'done', detail: null },
      { id: 'verify', label: 'Verify the policy', status: 'done', detail: null },
      { id: 'sessions', label: 'Stop the Runtime’s running sessions', status: 'done', detail: '3 sessions stopped.' },
    ],
    sessions: { discovery: 'ok', found: 3, stopped: 3, not_active: 0, failed: 0, not_attempted: 0 },
    ...over,
  });

  it('is complete when the API says so and every step is done, unchanged or skipped', () => {
    expect(isPartial(contained())).toBe(false);
    expect(isPartial({ steps: [{ id: 'policy', label: 'x', status: 'unchanged' }, { id: 'sessions', label: 'y', status: 'skipped' }] })).toBe(false);
    expect(isPartial(null)).toBe(false);
  });

  it('is partial when the API says so, a step is partial or failed, or a session was not stopped', () => {
    expect(isPartial(contained({ partial: true }))).toBe(true);
    expect(isPartial({ steps: [{ id: 'sessions', label: 'x', status: 'partial' }] })).toBe(true);
    expect(isPartial({ steps: [{ id: 'sessions', label: 'x', status: 'failed' }] })).toBe(true);
    expect(isPartial({ sessions: { discovery: 'ok', found: 3, stopped: 2, failed: 1 } })).toBe(true);
    expect(isPartial({ sessions: { discovery: 'ok', found: 300, stopped: 200, not_attempted: 100 } })).toBe(true);
    expect(isPartial({ sessions: { discovery: 'The telemetry query was refused.' } })).toBe(true);
    // One source of session ids could not be read: the counts stand, the discovery was not clean.
    expect(isPartial({ sessions: { discovery: 'ok; spans could not be queried (AccessDeniedException)', found: 2, stopped: 2 } })).toBe(true);
  });

  it('reads the scheduled background sweeps as done for the request, not as a partial result', () => {
    const background = { id: 'background', label: 'Stop remaining sessions in the background', status: 'scheduled', detail: 'Later sweeps are scheduled.' };
    const withSweeps = contained({ steps: [...(contained().steps ?? []), background], sweeps_scheduled_in_seconds: [120, 900] });
    expect(stepStatusView('scheduled')).toMatchObject({ label: 'Scheduled', ok: true });
    expect(isPartial(withSweeps)).toBe(false);
    expect(incompleteWords(withSweeps)).toBe('');
    expect(resultHeadline('contain', withSweeps)).toBe('Contained. Invocations are blocked within about 90 seconds.');
  });

  it('names what did not complete: the sessions, the scheduling of the sweeps, or both', () => {
    const steps = contained().steps ?? [];
    const failed = { id: 'background', label: 'Stop remaining sessions in the background', status: 'failed', detail: 'Background sweeps could not be scheduled.' };
    const sweepsOnly = contained({ partial: true, steps: [...steps, failed] });
    expect(incompleteWords(sweepsOnly)).toBe('the background sweeps could not all be scheduled');
    expect(resultHeadline('contain', sweepsOnly)).toBe(
      'Contained, but the background sweeps could not all be scheduled. Invocations are blocked within about 90 seconds.',
    );
    const sessionsPartial = [...steps.slice(0, 2), { id: 'sessions', label: 'Stop the Runtime’s running sessions', status: 'partial', detail: '2 of 3 stopped.' }];
    expect(incompleteWords(contained({ partial: true, steps: sessionsPartial }))).toBe('not every running session was stopped');
    expect(incompleteWords(contained({ partial: true, steps: [...sessionsPartial, failed] }))).toBe(
      'not every running session was stopped and the background sweeps could not all be scheduled',
    );
    expect(resultHeadline('contain', contained({ outcome: 'unchanged', changed: false, partial: true, steps: [...steps, failed] }))).toBe(
      'The agent was already contained, and its policy was not changed. The background sweeps could not all be scheduled.',
    );
    // A step this page does not know, not done: said without guessing which.
    expect(incompleteWords({ steps: [{ id: 'x', label: 'x', status: 'timed_out' }] })).toBe('a step did not complete');
    expect(incompleteWords(contained())).toBe('');
    expect(incompleteWords(null)).toBe('');
  });

  it('counts an unrecognised step status as not done and shows it as recorded', () => {
    expect(stepStatusView('timed_out')).toMatchObject({ label: 'timed_out', ok: false });
    expect(isPartial({ steps: [{ id: 'x', label: 'x', status: 'timed_out' }] })).toBe(true);
    expect(stepStatusView('done').label).toBe('Done');
    expect(stepStatusView('partial').label).toBe('Partly done');
    expect(stepStatusView(null)).toMatchObject({ label: 'Unknown', ok: false });
  });

  it('says how long a contain can take, from the result, never "now"', () => {
    expect(resultHeadline('contain', contained())).toBe('Contained. Invocations are blocked within about 90 seconds.');
    expect(resultHeadline('contain', contained({ enforcement_delay_seconds: 45 }))).toBe('Contained. Invocations are blocked within about 45 seconds.');
    // Without a number from the API the measured value is used.
    expect(resultHeadline('contain', contained({ enforcement_delay_seconds: null }))).toMatch(/within about 90 seconds/);
  });

  it('says that after a release some calls can still be refused, and for how long', () => {
    const released = { ...contained(), action: 'release', state: 'not_contained', sessions: null, enforcement_delay_seconds: 300 };
    expect(resultHeadline('release', released)).toBe('Released. Some calls can still be refused for about 5 minutes.');
    expect(resultHeadline('release', { ...released, enforcement_delay_seconds: undefined })).toBe('Released. Some calls can still be refused for about 5 minutes.');
    expect(resultHeadline('release', { ...released, enforcement_delay_seconds: 60 })).toBe('Released. Some calls can still be refused for about 60 seconds.');
  });

  it('words a delay in seconds below two minutes and in minutes from there', () => {
    expect(aboutDuration(90, 1)).toBe('about 90 seconds');
    expect(aboutDuration(119, 1)).toBe('about 119 seconds');
    expect(aboutDuration(120, 1)).toBe('about 2 minutes');
    expect(aboutDuration(300, 1)).toBe('about 5 minutes');
    expect(aboutDuration(null, CONTAIN_DELAY_SECONDS)).toBe('about 90 seconds');
    expect(aboutDuration(0, RELEASE_DELAY_SECONDS)).toBe('about 5 minutes');
    expect(aboutDuration(Number.NaN, RELEASE_DELAY_SECONDS)).toBe('about 5 minutes');
  });

  it('says so in the headline when not every session was stopped', () => {
    expect(resultHeadline('contain', contained({ partial: true }))).toBe(
      'Contained, but not every running session was stopped. Invocations are blocked within about 90 seconds.',
    );
  });

  it('does not claim containment or release when the verified state says otherwise', () => {
    expect(resultHeadline('contain', contained({ state: 'not_contained' }))).toBe('The agent could not be confirmed as contained.');
    expect(resultHeadline('release', { ...contained(), action: 'release', state: 'contained' })).toBe('The agent could not be confirmed as released.');
  });

  it('reports a repeated contain as leaving the policy alone, without claiming that nothing happened', () => {
    // A repeated contain does not touch the policy but still stops the sessions it finds.
    expect(resultHeadline('contain', contained({ outcome: 'unchanged', changed: false }))).toBe(
      'The agent was already contained. Its policy was not changed.',
    );
    expect(resultHeadline('contain', contained({ outcome: 'unchanged', changed: false, partial: true }))).toBe(
      'The agent was already contained, and its policy was not changed. Not every running session was stopped.',
    );
    expect(resultHeadline('release', { ...contained(), action: 'release', outcome: 'unchanged', state: 'not_contained', sessions: null, steps: [] })).toBe(
      'This agent was not contained by the portal. Nothing was changed.',
    );
  });

  it('labels the contain sent again as a sweep of the sessions, not as a containment', () => {
    const again = contained({ outcome: 'unchanged', changed: false });
    expect(resultHeadline('contain', again, true)).toBe('Sessions swept again.');
    expect(resultHeadline('contain', contained({ outcome: 'unchanged', changed: false, partial: true }), true)).toBe(
      'Sessions swept again. Not every running session was stopped.',
    );
    // The same answer to an ordinary contain keeps its own words.
    expect(resultHeadline('contain', again)).toBe('The agent was already contained. Its policy was not changed.');
    // If the agent had been released meanwhile, it was contained: the headline says that.
    expect(resultHeadline('contain', contained(), true)).toBe('Contained. Invocations are blocked within about 90 seconds.');
    // An answer that carries no session result does not claim a sweep.
    expect(resultHeadline('contain', contained({ outcome: 'unchanged', changed: false, sessions: null }), true)).toBe(
      'The agent was already contained. Its policy was not changed.',
    );
  });

  it('says that nothing more was done when the API answers that the contain came too soon', () => {
    const steps = [
      { id: 'policy', label: 'Deny invocation', status: 'unchanged', detail: 'The Runtime was already contained.' },
      { id: 'verify', label: 'Read the policy back', status: 'done', detail: null },
      { id: 'sessions', label: 'Stop the sessions', status: 'skipped', detail: 'The background sweeps of this containment are still running, so nothing more was done.' },
    ];
    const tooSoon = contained({ outcome: 'unchanged', changed: false, sessions: null, steps, retry_after_seconds: 612 });
    expect(retryAfterSeconds(tooSoon)).toBe(612);
    expect(isPartial(tooSoon)).toBe(false);
    // Whether it was asked as a contain or as "Stop remaining sessions": no sweep is claimed.
    expect(resultHeadline('contain', tooSoon)).toBe('The agent was already contained. Nothing more was done.');
    expect(resultHeadline('contain', tooSoon, true)).toBe('The agent was already contained. Nothing more was done.');
    expect(retryNote(612)).toBe('Sessions can be swept again in about 10 minutes.');
    expect(retryNote(45)).toBe('Sessions can be swept again in about 45 seconds.');
    // Absent, zero or malformed: the contain did its work.
    expect(retryAfterSeconds(contained())).toBe(0);
    expect(retryAfterSeconds({ retry_after_seconds: 0 })).toBe(0);
    expect(retryAfterSeconds({ retry_after_seconds: null })).toBe(0);
    expect(retryAfterSeconds({ retry_after_seconds: Number.NaN })).toBe(0);
    expect(retryAfterSeconds({ retry_after_seconds: 0.2 })).toBe(1);
    expect(retryAfterSeconds(null)).toBe(0);
  });

  it('names only the session sources the API names', () => {
    // Traces are a source a cell opts in to: when it is not asked, it is not shown as zero.
    expect(sessionsText({ discovery: 'ok', found: 3, stopped: 3, sources: { log_streams: 3 } })).toBe('3 sessions found (3 in logs), 3 stopped.');
    expect(sessionsText({ discovery: 'ok', found: 3, stopped: 3, sources: { spans: 0, log_streams: 3 } })).toBe(
      '3 sessions found (0 in traces, 3 in logs), 3 stopped.',
    );
    expect(sessionsText({ discovery: 'ok', found: 1, stopped: 1, sources: {} })).toBe('1 session found, 1 stopped.');
    expect(sessionsText({ discovery: 'ok', found: 1, stopped: 1, sources: null })).toBe('1 session found, 1 stopped.');
    const text = sessionsText({ discovery: 'ok', found: 2, stopped: 2, sources: { log_streams: 2 } }) ?? '';
    expect(text).not.toMatch(/traces|undefined|NaN/);
  });

  it('puts the session counts in one sentence', () => {
    expect(sessionsText({ discovery: 'ok', found: 0 })).toBe('No recent session was found to stop.');
    expect(sessionsText({ discovery: 'ok', found: 3, stopped: 1, not_active: 1, failed: 1 })).toBe(
      '3 sessions found, 1 stopped, 1 already ended, 1 could not be stopped.',
    );
    expect(sessionsText({ discovery: 'ok', found: 1, stopped: 1 })).toBe('1 session found, 1 stopped.');
    expect(sessionsText(null)).toBeNull();
    expect(sessionsText(undefined)).toBeNull();
  });

  it('says where the sessions were found and which errors stopped a stop', () => {
    expect(
      sessionsText({
        discovery: 'ok',
        sources: { spans: 2, log_streams: 3 },
        found: 3,
        stopped: 2,
        not_active: 0,
        failed: 1,
        not_attempted: 0,
        stop_errors: ['ThrottlingException'],
      }),
    ).toBe('3 sessions found (2 in traces, 3 in logs), 2 stopped, 1 could not be stopped (ThrottlingException).');
    expect(sessionsText({ discovery: 'ok', found: 250, stopped: 200, not_attempted: 50 })).toBe(
      '250 sessions found, 200 stopped, 50 not tried before the time limit.',
    );
  });

  it('keeps the counts and names what was incomplete when one source could not be read', () => {
    expect(
      sessionsText({ discovery: 'ok; spans could not be queried (AccessDeniedException)', sources: { spans: 0, log_streams: 2 }, found: 2, stopped: 2 }),
    ).toBe('2 sessions found (0 in traces, 2 in logs), 2 stopped. Session discovery was incomplete: spans could not be queried (AccessDeniedException).');
    expect(sessionsText({ discovery: 'ok; endpoints could not be listed (ThrottlingException), only DEFAULT was checked', found: 0 })).toBe(
      'No recent session was found to stop. Session discovery was incomplete: endpoints could not be listed (ThrottlingException), only DEFAULT was checked.',
    );
  });

  it('says that nothing was stopped when the sessions could not be listed or stopped', () => {
    expect(sessionsText({ discovery: 'sessions could not be listed (spans could not be queried (X); log streams could not be listed (Y))' })).toBe(
      'Running sessions were not stopped: sessions could not be listed (spans could not be queried (X); log streams could not be listed (Y)).',
    );
    expect(sessionsText({ discovery: 'The telemetry query was refused.' })).toBe('Running sessions were not stopped: The telemetry query was refused.');
    expect(sessionsText({ discovery: '' })).toBe('Running sessions were not stopped: no reason was given.');
    // A word that merely starts with "ok" is not the clean marker.
    expect(sessionsText({ discovery: 'okay-ish' })).toMatch(/^Running sessions were not stopped/);
  });
});

describe('splitReason', () => {
  it('separates what the person wrote from what was done', () => {
    expect(
      splitReason('Returning other customers’ orders. [Invocation of the Runtime is denied (statement written and verified; enforced within about 90 seconds). 2 of 2 recent session(s) stopped.]'),
    ).toEqual({
      reason: 'Returning other customers’ orders.',
      done: 'Invocation of the Runtime is denied (statement written and verified; enforced within about 90 seconds). 2 of 2 recent session(s) stopped.',
    });
  });

  it('splits at the first bracket only, so a bracket inside what was done stays', () => {
    expect(splitReason('Why [done [nested] more]')).toEqual({ reason: 'Why', done: 'done [nested] more' });
  });

  it('leaves a reason without a bracketed part whole', () => {
    expect(splitReason('The Runtime was already contained; its policy was not changed.')).toEqual({
      reason: 'The Runtime was already contained; its policy was not changed.',
      done: '',
    });
    expect(splitReason('Half [open')).toEqual({ reason: 'Half [open', done: '' });
    expect(splitReason(null)).toEqual({ reason: '', done: '' });
    expect(splitReason('  ')).toEqual({ reason: '', done: '' });
  });
});

describe('stepsFromFailure', () => {
  it('reads the steps a failed request carries', () => {
    expect(
      stepsFromFailure({ detail: 'x', steps: [{ id: 'policy', label: 'Deny invocation', status: 'failed', detail: 'AccessDeniedException. Nothing was changed.' }] }),
    ).toEqual([{ id: 'policy', label: 'Deny invocation', status: 'failed', detail: 'AccessDeniedException. Nothing was changed.' }]);
  });

  it('never throws on a body without usable steps', () => {
    for (const body of [null, undefined, 'text', {}, { steps: 'none' }, { steps: [null, 7] }]) {
      expect(stepsFromFailure(body)).toEqual([]);
    }
    expect(stepsFromFailure({ steps: [{ status: 'failed' }] })).toEqual([{ id: 'step-0', label: 'Step', status: 'failed', detail: null }]);
  });
});

describe('wording', () => {
  it('states the four effects of containing an agent before the user confirms', () => {
    const effects = containEffects(90);
    const text = effects.join(' ');
    expect(effects).toHaveLength(4);
    // The deny spreads host by host: the page does not promise that nothing gets through at once.
    expect(effects[0]).toBe('New invocations of this agent are denied. An occasional call can still get through for about 90 seconds.');
    expect(text).toMatch(/running are stopped/);
    expect(text).toMatch(/Nothing is deleted/);
    expect(text).toMatch(/reversible/);
  });

  it('says that a release does not restart sessions and takes longer to apply than a contain', () => {
    expect(releaseEffects(300)).toEqual([
      'The agent can be invoked again. Some calls can still be refused for about 5 minutes while the change spreads.',
      'Sessions that were stopped are not restarted.',
    ]);
    // An older API that sends no release delay: the measured value, not the contain delay.
    expect(releaseEffects(undefined)[0]).toMatch(/about 5 minutes/);
  });

  it('labels history actions, showing an unknown one as recorded', () => {
    expect(eventActionLabel('contain')).toBe('Contain');
    expect(eventActionLabel('release')).toBe('Release');
    expect(eventActionLabel('sweep')).toBe('Background sweep');
    expect(eventActionLabel('escalate')).toBe('escalate');
  });

  it('labels the outcome of a sweep that found its agent released', () => {
    expect(outcomeView('skipped').label).toBe('Skipped');
  });
});

describe('the history of a containment with background sweeps', () => {
  const event = (over: Partial<AuditEvent>): AuditEvent => ({
    event_id: 'e',
    request_id: 'req-1',
    at: '2026-11-28T01:00:00Z',
    phase: 'result',
    action: 'contain',
    outcome: 'allowed',
    reason: '',
    actor_label: 'sam@example.com',
    actor_role: 'security',
    status_before: 'not_contained',
    status_after: 'contained',
    ...over,
  });
  const sweep = (id: string, over: Partial<AuditEvent> = {}) =>
    event({
      event_id: id,
      action: 'sweep',
      actor_label: 'Agent Factory Portal (background sweep)',
      actor_role: 'system',
      status_before: 'contained',
      reason: 'Background sweep 2 found no session of the lookback window.',
      ...over,
    });

  it('gives each sweep a row of its own beside the contain that scheduled it', () => {
    const rows = historyRows([
      sweep('s2', { at: '2026-11-28T01:02:05Z' }),
      event({ event_id: 'r1' }),
      event({ event_id: 'i1', phase: 'intent', at: '2026-11-28T00:59:59Z' }),
    ]);
    expect(rows.map((row) => [row.key, row.action, row.outcome])).toEqual([
      ['s2', 'sweep', 'allowed'],
      ['r1', 'contain', 'allowed'],
    ]);
    expect(rows[0]).toMatchObject({ actor: 'Agent Factory Portal (background sweep)', role: 'system' });
  });

  it('never lets a sweep stand in for the result of its contain', () => {
    // The contain's result event was not written; its sweeps carry the same request id.
    const rows = historyRows([sweep('s2', { at: '2026-11-28T01:02:05Z' }), event({ event_id: 'i1', phase: 'intent' })]);
    expect(rows.map((row) => [row.key, row.action, row.outcome])).toEqual([
      ['s2', 'sweep', 'allowed'],
      ['i1', 'contain', 'incomplete'],
    ]);
  });

  it('shows a skipped sweep as recorded', () => {
    const rows = historyRows([sweep('s3', { outcome: 'skipped', reason: 'Background sweep 3 stopped nothing: the Runtime is no longer contained.' })]);
    expect(rows[0].outcome).toBe('skipped');
    expect(outcomeView(rows[0].outcome).label).toBe('Skipped');
  });
});

describe('the Containment tab', () => {
  it('renders the action buttons only behind what is offered', () => {
    expect(tabSrc).toContain('{offered.contain && (');
    expect(tabSrc).toContain('{offered.release && (');
    expect(tabSrc).toContain('{offerRepeat && !repeatWait && (');
    // The remedy is offered on the rules alone: the API's reason, or partial and not quiet for an older API.
    expect(tabSrc).toContain('const offerRepeat = offered.repeat;');
    expect(tabSrc).toContain('const offered = offeredContainment(shown, who);');
    expect(tabSrc).toContain("const who = { canContain: user?.can_contain === true, canRelease: user?.can_release === true };");
  });

  it('shows the effects before the button, and enables the button only once a reason is entered', () => {
    expect(tabSrc.indexOf('effects.map(')).toBeLessThan(tabSrc.indexOf('onClick={() => void run()}'));
    expect(tabSrc).toContain("const hasReason = reason.trim() !== '';");
    expect(tabSrc).toContain('disabled={busy || !hasReason}');
    // Nothing is sent without a reason even if the button were pressed.
    expect(tabSrc).toContain('if (!confirming || !trimmed) return;');
  });

  it('takes the release delay from the view for the release confirmation', () => {
    expect(tabSrc).toContain('releaseEffects(view.release_delay_seconds)');
    expect(tabSrc).toContain('containEffects(view.enforcement_delay_seconds)');
  });

  it('names the agent with its tenant and account in the confirmation', () => {
    expect(tabSrc).toContain('const named = context ? `${agent.name} (${context})` : agent.name;');
    expect(tabSrc).toContain('`Contain ${named}?`');
  });

  it('shows Release as a disabled button with the reason beside it, never hidden, for the person who contained the agent', () => {
    const blocked = tabSrc.slice(tabSrc.indexOf('{offered.releaseBlocked && ('));
    expect(blocked.slice(0, 400)).toContain('disabled aria-describedby="release-unavailable"');
    expect(blocked.slice(0, 500)).toContain('<p id="release-unavailable"');
  });

  it('asks the API nothing for an agent in an account with no reader role, and says so plainly', () => {
    expect(tabSrc).toContain("const noReader = readerState(agent) === 'none';");
    expect(tabSrc).toContain('() => (noReader ? Promise.resolve(null) : containmentApi.get(agent.id))');
    expect(NOT_READABLE).toMatchObject({
      heading: 'Not readable',
      body: 'The portal has no role in this agent’s account, so it cannot read its state or contain it.',
    });
  });

  it('reads the state again after a failure, as the contract requires', () => {
    const catchBlock = tabSrc.slice(tabSrc.indexOf('} catch (err) {'), tabSrc.indexOf('} finally {'));
    expect(catchBlock).toContain('reload();');
    expect(catchBlock).toContain('stepsFromFailure(err.body)');
  });

  it('uses no blocking browser dialog', () => {
    expect(tabSrc).not.toMatch(/window\.confirm|[^.]confirm\(/);
  });

  it('hands the verified state to the page after a success, and nothing after a failure', () => {
    const run = tabSrc.slice(tabSrc.indexOf('const run = async'), tabSrc.indexOf('} finally {'));
    expect(run.slice(0, run.indexOf('} catch (err) {'))).toContain('onChanged(result.state);');
    expect(run.slice(run.indexOf('} catch (err) {'))).toContain('onChanged();');
  });

  it('names the runtime only for an agent that has no registration', () => {
    expect(tabSrc).toContain('const runtimeArn = hasRegistration(agent) ? null : agent.agent_arn ?? null;');
  });

  it('sends the contain again to stop the remaining sessions, with the same confirmation and reason', () => {
    expect(tabSrc).toContain("const action = confirming === 'release' ? 'release' : 'contain';");
    expect(tabSrc).toContain("repeatEffects(sweepCounts(view).scheduled > 0 || repeatReason(view) === 'sweeps_missing')");
    expect(tabSrc).toContain('`Stop the remaining sessions of ${named}?`');
  });

  it('reads the state again quietly while a sweep is pending and once when a wait ends, and never fails the page on such a read', () => {
    const poll = tabSrc.slice(tabSrc.indexOf('const watching = '), tabSrc.indexOf('const [confirming, setConfirming]'));
    // Watching ends with the last sweep, with a release, and after a bounded number of reads.
    expect(poll).toContain('const watching = sweepsPending(shown) && polls < SWEEP_POLL_LIMIT;');
    // Every 20 seconds while watching; one second after a wait ends; the sooner of the two.
    expect(poll).toContain('const quietReadIn = watching ? (waiting ? Math.min(SWEEP_POLL_SECONDS, wait + 1) : SWEEP_POLL_SECONDS) : waiting ? wait + 1 : 0;');
    expect(poll).toContain('if (quietReadIn <= 0 || !loaded) return;');
    expect(poll).toContain('}, quietReadIn * 1000);');
    // The page says that it reads again only while it does.
    expect(tabSrc).toContain('{watching ? ` This is read again every ${SWEEP_POLL_SECONDS} seconds.` : \'\'}');
    expect(poll).toContain('window.clearTimeout(timer);');
    // A hidden page asks nothing, and a failed read only schedules the next one.
    expect(poll).toContain('if (document.hidden) {');
    expect(poll).not.toMatch(/setFailure|reload\(\)/);
    // Only GET: the quiet read uses the read of the containment view.
    expect(poll).toContain('containmentApi.get(agent.id)');
    expect(poll).not.toMatch(/containmentApi\.(contain|release)/);
  });

  it('does not hand a quiet read to the page header while the card holds what an action verified', () => {
    // The 20 second poll can land during the hold and return the state from before the action.
    expect(quietReadTellsPage('verified', { state: 'not_contained' }, 'contained')).toBe(false);
    expect(quietReadTellsPage('verified', { state: 'contained' }, 'not_contained')).toBe(false);
    expect(quietReadTellsPage('verified', { state: 'unknown' }, 'contained')).toBe(false);
    // Twin: with no action held, a read that found another state is handed over.
    for (const standing of ['read', 'differs'] as const) {
      expect(quietReadTellsPage(standing, { state: 'not_contained' }, 'contained')).toBe(true);
      expect(quietReadTellsPage(standing, { state: 'contained' }, 'not_contained')).toBe(true);
      expect(quietReadTellsPage(standing, { state: 'unknown' }, 'contained')).toBe(true);
      // The same state is nothing to hand over.
      expect(quietReadTellsPage(standing, { state: 'contained' }, 'contained')).toBe(false);
      expect(quietReadTellsPage(standing, { state: ' CONTAINED ' }, 'contained')).toBe(false);
    }
    // The poll asks the rule, with the standing of the render that armed it, and tells the page nothing otherwise.
    const poll = tabSrc.slice(tabSrc.indexOf('const watching = '), tabSrc.indexOf('const [confirming, setConfirming]'));
    expect(poll).toContain('if (quietReadTellsPage(standing, next, shownState)) notify.current(next.state);');
    expect(poll.match(/notify\.current\(/g)).toHaveLength(1);
    expect(poll).toContain('}, [quietReadIn, loaded, read, shownState, standing, rearm, agent.id]);');
    // Once the hold is over, the read that is kept and differs is handed over by its own effect.
    expect(tabSrc).toContain('if (differingState) notify.current(differingState);');
  });

  it('follows what a successful action verified until a read made after it agrees', () => {
    const run = tabSrc.slice(tabSrc.indexOf('const run = async'), tabSrc.indexOf('} finally {'));
    const ok = run.slice(0, run.indexOf('} catch (err) {'));
    const failed = run.slice(run.indexOf('} catch (err) {'));
    // The verified action is set before the read that follows the action, and with the view on screen.
    expect(ok).toContain('setVerified(verifiedAction(agent.id, result, read, answeredAt));');
    expect(ok).toContain('setRereads(0);');
    expect(ok.indexOf('setVerified(')).toBeGreaterThan(-1);
    expect(ok.indexOf('setVerified(')).toBeLessThan(ok.indexOf('reload();'));
    // A failed action verified nothing: the card shows what is read.
    expect(failed).toContain('setVerified(null);');
    expect(failed).not.toContain('verifiedAction(');
    // The view on screen is the settled one, and the reads are over only after the fourth.
    expect(tabSrc).toContain('const holdOver = rereads >= VERIFIED_REREAD_SECONDS.length && !loading;');
    expect(tabSrc).toContain('const settled = settledView(read, verified, agent.id, holdOver);');
    expect(tabSrc).toContain('const shown = settled.view;');
    expect(tabSrc).toContain('if (verificationSettled(read, verified, agent.id)) setVerified(null);');
  });

  it('reads again after an action with reads only, one after the other, and stops after four', () => {
    const effect = tabSrc.slice(tabSrc.indexOf("if (standing !== 'verified' || loading || rereads >= VERIFIED_REREAD_SECONDS.length) return;"), tabSrc.indexOf('}, [standing, loading, rereads, reload]);'));
    expect(effect.length).toBeGreaterThan(50);
    expect(effect).toContain('reload();');
    expect(effect).toContain('setRereads((n) => n + 1);');
    expect(effect).toContain('}, VERIFIED_REREAD_SECONDS[rereads] * 1000);');
    expect(effect).toContain('window.clearTimeout(timer)');
    // It only reads: no request of its own, and never a contain or a release.
    expect(effect).not.toMatch(/containmentApi|client\.|run\(|setFailure|setLast|notify/);
  });

  it('keeps the card and the result of the action when the read after it failed', () => {
    // The early returns look at the view that is shown, not at the read.
    expect(tabSrc).toContain('if (loading && !shown) return <Loading label="Reading the containment state…" />;');
    expect(tabSrc).toContain('if (isNotFound(cause) && !shown) {');
    expect(tabSrc).toContain('if (!shown) {');
    expect(tabSrc).not.toMatch(/if \((error \|\| )?!view\)/);
    expect(tabSrc).not.toContain('if (loading && !view)');
    // Everything below the early returns renders the shown view.
    expect(tabSrc).toContain('const view = shown;');
    expect(tabSrc.indexOf('const view = shown;')).toBeGreaterThan(tabSrc.indexOf('if (!shown) {'));
    expect(tabSrc.match(/const view\b/g)).toHaveLength(1);
  });

  it('says in the card where the state comes from when it is not simply the latest read', () => {
    const card = tabSrc.slice(tabSrc.indexOf('aria-labelledby="containment-state" className={`rounded-xl border p-5 ${stateView.cls}`}'), tabSrc.indexOf('{last && ('));
    expect(card).toContain("{standing === 'verified' && verified && !holdOver && (");
    expect(card).toContain('{verifiedNote(formatDate(new Date(verified.atMs).toISOString()))}');
    // Every read failed or could not tell: the note, the read's own error, and a Retry that starts the reads over.
    expect(card).toContain("{standing === 'verified' && holdOver && (");
    expect(card).toContain('{withCause(VERIFIED_UNREAD_NOTE, error)}');
    // The read's error is a sentence of its own, closed with a full stop when it has none.
    expect(withCause(VERIFIED_UNREAD_NOTE, 'Request failed with status code 502')).toBe(`${VERIFIED_UNREAD_NOTE} Request failed with status code 502.`);
    expect(withCause(VERIFIED_UNREAD_NOTE, 'The caller could not be verified.')).toBe(`${VERIFIED_UNREAD_NOTE} The caller could not be verified.`);
    expect(withCause(VERIFIED_UNREAD_NOTE, null)).toBe(VERIFIED_UNREAD_NOTE);
    expect(card).toContain('onClick={retryRead}');
    expect(tabSrc).toMatch(/const retryRead = \(\) => \{\s*setRereads\(0\);\s*refresh\(\);\s*\};/);
    // A read made after the action says the opposite: amber, and the page's badge follows the read.
    expect(card).toContain("{standing === 'differs' && <p className=\"mt-2 text-sm font-medium text-amber-900\">{DIFFERS_NOTE}</p>}");
    expect(tabSrc).toContain("const differingState = standing === 'differs' ? shown?.state : undefined;");
    expect(tabSrc).toContain('if (differingState) notify.current(differingState);');
  });

  it('shows each sweep with its time and counts to the roles that are sent the events, and makes sweep rows quieter', () => {
    expect(tabSrc).toContain('const sweeps = incident ? sweepLines(view) : [];');
    expect(tabSrc).toContain('<ul aria-label="Background sweeps so far"');
    // A sweep is not a decision: smaller, muted, and its outcome in words instead of a chip.
    expect(tabSrc).toContain("const quiet = row.action === 'sweep';");
    expect(tabSrc).toContain("const tone = quiet ? 'text-xs text-slate-600' : 'text-slate-700';");
    expect(tabSrc).toContain('{quiet ? sweepOutcomeLabel(row.outcome) : <Badge cls={`${outcome.cls} whitespace-nowrap`} label={outcome.label} />}');
  });

  it('shows the remedy as a disabled button with the reason beside it for as long as the API says a contain would do nothing', () => {
    // The larger of what the view says and what the last answer said, both counted down on the browser's clock.
    expect(tabSrc).toContain(
      'const wait = offerRepeat ? Math.max(repeatWaitSeconds(shown, clock), waitLeftSeconds(tooSoon?.seconds, tooSoon?.atMs, clock)) : 0;',
    );
    expect(tabSrc).toContain('const repeatWait = waiting ? retryNote(wait) : null;');
    // The button never depends on a count or a clock rule of the page's own.
    expect(tabSrc).not.toMatch(/repeatBlocked|REPEAT_PENDING_NOTE/);
    expect(tabSrc).toContain('const [clock, setClock] = useState(() => Date.now());');
    const blocked = tabSrc.slice(tabSrc.indexOf("{repeatWait && confirming !== 'repeat' && ("));
    expect(blocked.slice(0, 400)).toContain('disabled aria-describedby="repeat-unavailable"');
    expect(blocked.slice(0, 600)).toContain('<p id="repeat-unavailable" className="text-sm text-slate-800">{repeatWait}</p>');
    // The note is recounted every 15 seconds while a wait is shown, and is not a live region.
    expect(REPEAT_TICK_SECONDS).toBe(15);
    expect(tabSrc).toContain('const timer = window.setInterval(() => setClock(Date.now()), REPEAT_TICK_SECONDS * 1000);');
    expect(tabSrc).toContain('return () => window.clearInterval(timer);');
    expect(blocked.slice(0, 600)).not.toMatch(/aria-live|role="status"/);
    // What the API answered about when a contain does its work again is kept with the time it arrived.
    expect(tabSrc).toContain('const retryAfter = action === \'contain\' ? retryAfterSeconds(result) : 0;');
    expect(tabSrc).toContain('setTooSoon(retryAfter > 0 ? { seconds: retryAfter, atMs: answeredAt } : null);');
  });

  it('labels the result of the contain sent again from what was confirmed', () => {
    expect(tabSrc).toContain("const repeat = confirming === 'repeat';");
    expect(tabSrc).toContain('setLast({ action, repeat, result });');
    expect(tabSrc).toContain('resultHeadline(last.action, last.result, last.repeat)');
  });

  it('shows a role that is not sent the incident record since when the agent is contained, and no history table', () => {
    expect(tabSrc).toContain('const incident = showsIncidentRecord(view, who);');
    expect(tabSrc).toContain("{state === 'contained' && !incident && view.contained_at && (");
    expect(tabSrc).toContain('Contained since {formatDate(view.contained_at)}.');
    const history = tabSrc.slice(tabSrc.indexOf('id="containment-history"'));
    expect(history.indexOf('{!incident ? (')).toBeGreaterThan(-1);
    expect(history.indexOf('{!incident ? (')).toBeLessThan(history.indexOf('rows.length === 0'));
    // One muted line, not a card that could read as an empty history.
    expect(history).toContain('<p className="text-sm text-slate-600">{INCIDENT_RECORD_NOTE}</p>');
  });

  it('shows the quiet time, the partial warning and the sweeps to every role', () => {
    const card = tabSrc.slice(tabSrc.indexOf('aria-labelledby="containment-state" className={`rounded-xl border p-5 ${stateView.cls}`}'));
    expect(card).toContain('{sessions.quiet && ');
    expect(card).toContain('{sessions.partial && ');
    expect(card).toContain('{sessions.sweeps && (');
    expect(card).toContain('{sessions.why && (');
  });

  it('shows the API’s note on a known state, and does not then guess that the agent was contained by other means', () => {
    expect(tabSrc).toContain('{stateView.note && <p className="mt-2 text-sm font-medium text-amber-900">{stateView.note}</p>}');
    // Nor while the card shows what an action verified, which carries no time either.
    expect(tabSrc).toContain("{state === 'contained' && standing !== 'verified' && !view.contained_by_label && !view.contained_at && !stateView.note && (");
  });

  it('says so when the history lists only its newest entries, to a role that is shown the history', () => {
    expect(tabSrc).toContain('{incident && view.events_truncated === true && <p className="text-xs text-slate-600 mt-2">{HISTORY_TRUNCATED_NOTE}</p>}');
    expect(HISTORY_TRUNCATED_NOTE).toBe('Only the newest entries are listed. Older entries exist and are not shown here.');
  });

  it('shows its own session sentence only when the API’s session step has none', () => {
    expect(tabSrc).toContain("lastSteps.some((step) => step.id === 'sessions' && !!step.detail) ? null : sessionsText(last?.result.sessions)");
  });
});

describe('an agent in an account several tenants share', () => {
  it('shows one line about the tag that decides the tenant, and only when there is one', () => {
    expect(tabSrc).toContain("import { sharedAccountNote } from '../components/sharedAccountsView';");
    expect(tabSrc).toContain('const sharedNote = sharedAccountNote(view);');
    expect(tabSrc).toContain('{sharedNote && (');
    expect(tabSrc.match(/sharedNote/g)).toHaveLength(3);
    // Under the state card and above the result of an action: every role reads it.
    const at = tabSrc.indexOf('{sharedNote && (');
    expect(at).toBeGreaterThan(tabSrc.indexOf('aria-labelledby="containment-state" className={`rounded-xl border p-5 ${stateView.cls}`}'));
    expect(at).toBeLessThan(tabSrc.indexOf('{last && ('));
  });

  it('takes the line from the view that is shown, so it stays while the card holds what an action verified', () => {
    const before: ContainmentView = { agent_id: 'a-1', state: 'not_contained', enabled: true, shared_account: true, tenant_tag_guard: 'verified' };
    const action = verifiedAction('a-1', { action: 'contain', outcome: 'allowed', request_id: 'r1', state: 'contained' }, before, 1) as VerifiedAction;
    const held = viewFromResult(before, action);
    expect(held.state).toBe('contained');
    expect(held.shared_account).toBe(true);
    expect(held.tenant_tag_guard).toBe('verified');
    expect(tabSrc.indexOf('const sharedNote = sharedAccountNote(view);')).toBeGreaterThan(tabSrc.indexOf('const view = shown;'));
  });

  it('reports the guard only: it changes nothing about who is offered what', () => {
    // The rules that decide the offers never read the two fields.
    expect(viewSrc).not.toMatch(/shared_account|tenant_tag_guard|sharedAccountNote/);
    const who = { canContain: true, canRelease: true };
    const base: ContainmentView = { agent_id: 'a-1', state: 'not_contained', enabled: true };
    for (const guard of ['verified', 'not_found', 'unknown', null]) {
      const shared: ContainmentView = { ...base, shared_account: true, tenant_tag_guard: guard };
      expect(offeredContainment(shared, who)).toEqual(offeredContainment(base, who));
    }
    const contained: ContainmentView = { ...base, state: 'contained' };
    const unguarded: ContainmentView = { ...contained, shared_account: true, tenant_tag_guard: 'not_found' };
    expect(offeredContainment(unguarded, who)).toEqual(offeredContainment(contained, who));
    expect(offeredContainment(unguarded, who).release).toBe(true);
  });
});

describe('a Runtime whose tags name no tenant', () => {
  // What the API answers a responder who is not of the platform role: the rule, and before it the
  // cause where the Runtime's own tags are the cause. Both are the API's sentences, as it sends them.
  const RULE = 'an agent whose tenant cannot be determined can be acted on only by the platform role (CON-05-N)';
  const SEVERAL = "the Runtime's tags hold the tenant-id key in more than one spelling, so they name no tenant";
  const refused = (detail: string) => new ApiRequestError(detail, 403, detail, { detail, action: 'contain', request_id: 'req-5' });

  it('shows the API’s refusal whole when it says why the tenant cannot be determined: the cause, then the rule', () => {
    const said = `${SEVERAL}; ${RULE}`;
    const failure = classifyFailure(refused(said), 'The agent could not be contained');
    expect(failure).toMatchObject({ kind: 'forbidden', title: FORBIDDEN_TITLE, message: said, requestId: 'req-5' });
    // The tab words a failed action by that rule, and the panel draws the sentence as it was sent:
    // nothing is cut from it, and the page says nothing in its place.
    expect(tabSrc).toContain("setFailure(classifyFailure(err, action === 'contain' ? 'The agent could not be contained' : 'The agent could not be released'));");
    expect(tabSrc).toContain('<ActionFailurePanel failure={failure} onRefresh={refresh} />');
    expect(panelSrc).toContain('{failure.message && <p className="text-sm text-red-800 mt-1 break-words">{failure.message}</p>}');
    // The page has no wording of its own for the rule or for the cause: an API that names another cause is shown the same way.
    expect(`${tabSrc}${viewSrc}${panelSrc}`).not.toMatch(/CON-05|more than one spelling|cannot be determined/);
  });

  it('twin: shows the refusal of an API that names no cause as it is, and the cause on a release as on a contain', () => {
    expect(classifyFailure(refused(RULE), 'The agent could not be contained')).toMatchObject({ kind: 'forbidden', title: FORBIDDEN_TITLE, message: RULE });
    expect(classifyFailure(refused(`${SEVERAL}; ${RULE}`), 'The agent could not be released').message).toBe(`${SEVERAL}; ${RULE}`);
  });

  it('does not anticipate the rule: the same actions are offered, and the server’s refusal is what says it', () => {
    // The view carries nothing about the tags, so nothing about them can change an offer.
    const who = { canContain: true, canRelease: true };
    const view: ContainmentView = { agent_id: 'a-1', state: 'not_contained', enabled: true, shared_account: true, tenant_tag_guard: 'not_found' };
    expect(offeredContainment(view, who).contain).toBe(true);
    expect(offeredContainment({ ...view, state: 'contained' }, who).release).toBe(true);
  });

  it.skipIf(apiRulesSrc === '')('quotes the cause and the rule as the API’s source writes them', () => {
    expect(/^SEVERAL_SPELLINGS = "([^"]+)"$/m.exec(apiRulesSrc)?.[1]).toBe(SEVERAL);
    // A sentence the source writes over several lines, read as the one text it is.
    const joined = apiRulesSrc.replace(/"\s*\n\s*f?"/g, '');
    // The cause stands before the rule, with a semicolon between them.
    expect(joined).toContain('cause = f"{no_tenant_because}; " if no_tenant_because else ""');
    expect(joined).toContain(`f"{cause}${RULE}"`);
  });
});
