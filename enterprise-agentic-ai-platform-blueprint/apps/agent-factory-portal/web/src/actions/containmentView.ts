// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { ContainmentResult, ContainmentStep, ContainmentView } from './containmentClient';
import type { AuditEvent } from './registrationsClient';

/** Pure view rules for containment: wording, and which action a caller is offered. */

export type ContainmentState = 'contained' | 'not_contained' | 'unknown';

/** Narrows the state. Only `contained` reads as contained; an unknown value is never "not contained". */
export function containmentState(view: Pick<ContainmentView, 'state'> | null | undefined): ContainmentState {
  const raw = (view?.state ?? '').trim().toLowerCase();
  if (raw === 'contained') return 'contained';
  if (raw === 'not_contained') return 'not_contained';
  return 'unknown';
}

export const STATE_VIEW: Record<ContainmentState, { heading: string; body: string; cls: string }> = {
  contained: {
    heading: 'Contained',
    body: 'Invocations of this agent are denied. Nothing was deleted, and it can be released.',
    cls: 'border-red-300 bg-red-50',
  },
  // What the portal knows, and no more: its own statement is not in the policy. It does not say
  // that the agent can be invoked. A statement with the portal's identifier in another shape,
  // or one written by other means, may deny invocation, and the API says so in `detail`.
  not_contained: { heading: 'Not contained', body: 'Invocations of this agent are not denied by the portal.', cls: 'border-slate-200 bg-white' },
  unknown: {
    heading: 'Containment state unknown',
    body: 'The runtime’s resource policy could not be read.',
    cls: 'border-slate-300 bg-slate-50',
  },
};

/** True when the API says the agent has no runtime: there is nothing to contain. */
export function hasNoRuntime(view: Pick<ContainmentView, 'runtime_arn'> | null | undefined): boolean {
  return !!view && (view.runtime_arn === null || view.runtime_arn === '');
}

export const NOT_READABLE = {
  heading: 'Not readable',
  body: 'The portal has no role in this agent’s account, so it cannot read its state or contain it.',
  cls: 'border-slate-300 bg-slate-50',
};

/**
 * The state card. An unknown state gives the API's own reason when it sent one, and never
 * reads as "not contained".
 */
export function stateCard(
  view: Pick<ContainmentView, 'state' | 'detail' | 'runtime_arn'>,
): { heading: string; body: string; cls: string; note: string | null } {
  const state = containmentState(view);
  const detail = view.detail?.trim();
  // With a known state the API's sentence is something to know about it, shown as sent: a
  // statement with the portal's identifier that is not the one the portal writes (it may or may
  // not deny invocation), or a holder that could not be established.
  if (state !== 'unknown') return { ...STATE_VIEW[state], note: detail || null };
  if (hasNoRuntime(view)) {
    return { heading: 'No runtime to contain', body: detail || 'This agent has no runtime.', cls: STATE_VIEW.unknown.cls, note: null };
  }
  return {
    heading: STATE_VIEW.unknown.heading,
    body: `${detail || STATE_VIEW.unknown.body} Whether the agent can be invoked is therefore not known.`,
    cls: STATE_VIEW.unknown.cls,
    note: null,
  };
}

// Neither change is instant, and the two directions differ. The API says how long each can
// take; these are what it measured, used only when it sends no number.
export const CONTAIN_DELAY_SECONDS = 90;
export const RELEASE_DELAY_SECONDS = 300;

/** A delay in words: "about 90 seconds", "about 5 minutes". Never "now". */
export function aboutDuration(seconds: number | null | undefined, fallback: number): string {
  const value = typeof seconds === 'number' && Number.isFinite(seconds) && seconds > 0 ? seconds : fallback;
  if (value >= 120) {
    const minutes = Math.round(value / 60);
    return `about ${minutes} minutes`;
  }
  return `about ${Math.round(value)} seconds`;
}

/** What "Contain agent" does, stated before the user confirms. */
export function containEffects(delaySeconds: number | null | undefined): string[] {
  return [
    // The deny spreads host by host: the page does not promise more than the service does.
    `New invocations of this agent are denied. An occasional call can still get through for ${aboutDuration(delaySeconds, CONTAIN_DELAY_SECONDS)}.`,
    'Sessions that are running are stopped.',
    'Nothing is deleted: the runtime, its configuration and its data stay as they are.',
    'It is reversible: a different person with the authority to release can release the agent.',
  ];
}

/** What "Release agent" does. A release takes longer to apply everywhere than a contain. */
export function releaseEffects(delaySeconds: number | null | undefined): string[] {
  return [
    `The agent can be invoked again. Some calls can still be refused for ${aboutDuration(delaySeconds, RELEASE_DELAY_SECONDS)} while the change spreads.`,
    'Sessions that were stopped are not restarted.',
  ];
}

/**
 * What "Stop remaining sessions" does. It is the contain request sent again: the API leaves the
 * policy alone, stops the sessions it finds and, where the portal has a sweep queue, schedules
 * the background sweeps again. `withSweeps` says whether this containment has sweeps at all.
 */
export function repeatEffects(withSweeps: boolean): string[] {
  const effects = [
    'The agent stays contained. Its policy is not changed.',
    'Sessions that the portal can find and that are still running are stopped.',
  ];
  if (withSweeps) effects.push('Background sweeps are scheduled again.');
  effects.push('Nothing is deleted, and who may release the agent does not change.');
  return effects;
}

/**
 * How long until a contain does its work again, in seconds, when the API answered that this one
 * came too soon after the last and therefore did nothing. Zero otherwise.
 */
export function retryAfterSeconds(result: Pick<ContainmentResult, 'retry_after_seconds'> | null | undefined): number {
  const seconds = result?.retry_after_seconds;
  return typeof seconds === 'number' && Number.isFinite(seconds) && seconds > 0 ? Math.ceil(seconds) : 0;
}

/** Said beside "Stop remaining sessions" after such an answer, until that time has passed. */
export function retryNote(seconds: number): string {
  return `Sessions can be swept again in ${aboutDuration(seconds, seconds)}.`;
}

export const NOT_ENABLED_NOTE = 'Containment is not available for this agent. Its cell has not given the portal the authority to contain it.';
export const SAME_PERSON_NOTE = 'You contained this agent. A different person must release it.';
export const NO_CONTAIN_AUTHORITY_NOTE = 'Containing an agent needs the containment authority, which you do not hold.';
export const NO_RELEASE_AUTHORITY_NOTE = 'Releasing an agent needs the authority to release, which you do not hold.';
export const UNKNOWN_STATE_NOTE = 'No action is offered while the containment state cannot be read.';
export const OTHER_MEANS_NOTE =
  'This agent was contained by other means than the portal, so who contained it, when and why are not recorded here.';
/** Said with every reason to think that a session is left: the deny holds whatever the sessions do. */
export const STILL_DENIED_NOTE = 'Invocations are denied all the same, including on a session that is still running.';
export const PARTIAL_NOTE = 'Not every session that was running was stopped. ' + STILL_DENIED_NOTE;
export const INCIDENT_RECORD_NOTE = 'Who contained this agent, why, and the history are shown to the security, platform and SRE roles.';

/**
 * The background sweeps of the containment that holds, as two whole numbers. `done` is never
 * more than `scheduled`, and a missing or malformed count is zero.
 */
export function sweepCounts(view: Pick<ContainmentView, 'sweeps'> | null | undefined): { scheduled: number; done: number } {
  const whole = (n: unknown) => (typeof n === 'number' && Number.isFinite(n) && n > 0 ? Math.floor(n) : 0);
  const scheduled = whole(view?.sweeps?.scheduled);
  return { scheduled, done: Math.min(whole(view?.sweeps?.done), scheduled) };
}

/** True while a background sweep of a contained agent has not run yet: the state is worth reading again. */
export function sweepsPending(view: Pick<ContainmentView, 'state' | 'sweeps'> | null | undefined): boolean {
  if (containmentState(view) !== 'contained') return false;
  const { scheduled, done } = sweepCounts(view);
  return done < scheduled;
}

/** How often the state is read again while a sweep is pending, and for how many reads at most. */
export const SWEEP_POLL_SECONDS = 20;
export const SWEEP_POLL_LIMIT = 120;

type RepeatFields = Partial<Pick<ContainmentView, 'repeat_reason' | 'repeat_detail' | 'repeat_after_seconds'>>;
type SessionFacts = Pick<ContainmentView, 'state' | 'partial' | 'sweeps' | 'quiet_at'> & RepeatFields;

/**
 * Whether the API sent its signal about sessions that may be left (`repeat_reason`, with
 * `repeat_detail` and `repeat_after_seconds`). The API always sends the three, null when there
 * is nothing to say, so a view that carries none of them can only come from an older API.
 */
export function hasRepeatSignal(view: RepeatFields | null | undefined): boolean {
  return !!view && (view.repeat_reason !== undefined || view.repeat_detail !== undefined || view.repeat_after_seconds !== undefined);
}

/** The API's reason word, or null when it sent none. A word this page does not know is still a reason. */
export function repeatReason(view: Pick<ContainmentView, 'repeat_reason'> | null | undefined): string | null {
  const word = view?.repeat_reason;
  return typeof word === 'string' && word.trim() !== '' ? word.trim() : null;
}

/**
 * The reasons that take the certainty of `quiet_at` away: a sweep failed, or never reported,
 * after the one that found the agent quiet. The API keeps `quiet_at` for the whole containment.
 */
export const QUIET_BROKEN: ReadonlySet<string> = new Set(['sweep_failed', 'sweep_not_reported']);

/** Shown when the API gives a reason word and no sentence for it. */
export const REPEAT_REASON_FALLBACK = 'Sessions of this agent may still be running.';

/**
 * Said to a caller who may contain when the API did not send the signal (an older API) and the
 * view itself gives no ground to offer the remedy (see `sessionsMayRemain`): the page then
 * offers nothing and says why.
 */
export const REPEAT_UNKNOWN_NOTE =
  'The API did not say whether sessions of this agent may still be running, so stopping the remaining sessions is not offered on this page.';

/**
 * What is left of a wait of `seconds` that began at `atMs` on the browser's clock, in whole
 * seconds, never below zero. Without a start or a clock (zero) nothing is counted as elapsed.
 */
export function waitLeftSeconds(seconds: number | null | undefined, atMs: number | null | undefined, nowMs: number): number {
  const wait = typeof seconds === 'number' && Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
  const began = typeof atMs === 'number' && Number.isFinite(atMs) && atMs > 0 ? atMs : 0;
  const elapsed = began && nowMs ? Math.max(0, (nowMs - began) / 1000) : 0;
  return Math.max(0, Math.ceil(wait - elapsed));
}

/**
 * Seconds until a contain does its work again, by the view: the API's figure, counted down from
 * when the view arrived. Zero means now. The figure is the API's rule; the page has none of its own.
 */
export function repeatWaitSeconds(
  view: Pick<ContainmentView, 'repeat_after_seconds' | 'received_at_ms'> | null | undefined,
  nowMs: number,
): number {
  return waitLeftSeconds(view?.repeat_after_seconds, view?.received_at_ms, nowMs);
}

/** How often the wait beside "Stop remaining sessions" is counted down on screen. */
export const REPEAT_TICK_SECONDS = 15;

export interface SessionsStatus {
  /**
   * Set once a complete sweep has run and nothing later takes its certainty away. It is the later
   * and stronger statement, so it replaces the partial warning.
   */
  quiet: string | null;
  /**
   * Said in its place when the API says that a later sweep failed or never reported: what that
   * complete sweep found at the time, and no more.
   */
  quietOnce: string | null;
  /** The contain request did not stop every session it found, and no sweep has since confirmed that none is running. */
  partial: boolean;
  /** For example "Background sweeps: 1 of 2 done." Null when none was scheduled. */
  sweeps: string | null;
  /** Why sessions may be left, in the API's sentence as sent. Null when the API gives no reason. */
  why: string | null;
}

/**
 * What is known about the running sessions of a contained agent. Every role is shown this: it
 * is part of the state, not of the incident record. An agent that is not contained has nothing
 * to say here. The page applies no clock and reads no event for it: the reason is the API's.
 */
export function sessionsStatus(view: SessionFacts | null | undefined, formatTime: (iso: string) => string): SessionsStatus {
  if (!view || containmentState(view) !== 'contained') {
    return { quiet: null, quietOnce: null, partial: false, sweeps: null, why: null };
  }
  const { scheduled, done } = sweepCounts(view);
  const quietAt = (view.quiet_at ?? '').trim();
  const reason = repeatReason(view);
  // `quiet_at` is the first time the agent was known to be quiet and stays set. A sweep that
  // failed after it, or one that never reported, was there to catch a session that started
  // late: "no running session since" would then say more than is known.
  const broken = reason !== null && QUIET_BROKEN.has(reason);
  return {
    quiet:
      quietAt && !broken
        ? `No running session since ${formatTime(quietAt)}. Every session the portal could find has ended or was stopped.`
        : null,
    quietOnce: quietAt && broken ? `A background sweep at ${formatTime(quietAt)} left no session running.` : null,
    // The API's sentence for `sessions_left` says the same, so the page's own is not added to it.
    partial: !quietAt && view.partial === true && reason !== 'sessions_left',
    sweeps: scheduled > 0 ? `Background sweeps: ${done} of ${scheduled} done.` : null,
    why: reason ? (typeof view.repeat_detail === 'string' && view.repeat_detail.trim()) || REPEAT_REASON_FALLBACK : null,
  };
}

/** The background sweeps of the containment that holds, newest first: the sweep events since it began. */
function sweepsSince(view: Pick<ContainmentView, 'contained_at' | 'events'>): AuditEvent[] {
  const began = (view.contained_at ?? '').trim();
  // A containment made by other means has no sweeps of the portal's.
  if (!began) return [];
  return (view.events ?? []).filter((event) => event.action === 'sweep' && event.at >= began);
}

/**
 * True when the API says that sessions of a contained agent may still be running. Its remedy is
 * to contain the agent again, which leaves the policy alone and sweeps the sessions once more.
 *
 * With the signal the page decides nothing: it follows `repeat_reason`, whatever `quiet_at` and
 * the sweep counts say, and a word it does not know is still a reason. The API works the reason
 * out for every role from the history, so a role that is not sent the events is told as well.
 *
 * Without the signal (an older API, for example after a rollback of the API alone) the page
 * keeps one remedy, on what such an API does send and with no clock: the contain that holds
 * left sessions (`partial`) and no sweep has since found the agent quiet (`quiet_at`). For
 * every other view of an older API the page does not guess: see `repeatUnknown`.
 */
export function sessionsMayRemain(view: SessionFacts | null | undefined): boolean {
  if (!view || containmentState(view) !== 'contained') return false;
  if (hasRepeatSignal(view)) return repeatReason(view) !== null;
  return view.partial === true && !(view.quiet_at ?? '').trim();
}

/**
 * True when "Stop remaining sessions" cannot be decided because the API sent no signal: a
 * contained agent that the caller could contain, read from an older API, whose view gives no
 * ground of its own to offer the button. The tab then says so. When the fallback of
 * `sessionsMayRemain` offers the button, nothing is said: the note would deny what is offered.
 */
export function repeatUnknown(
  view: (Pick<ContainmentView, 'state' | 'enabled' | 'runtime_arn'> & Partial<Pick<ContainmentView, 'partial' | 'sweeps' | 'quiet_at'>> & RepeatFields) | null | undefined,
  who: { canContain: boolean },
): boolean {
  if (!view || !who.canContain || containmentState(view) !== 'contained') return false;
  if (view.enabled === false || hasNoRuntime(view)) return false;
  return !hasRepeatSignal(view) && !sessionsMayRemain(view);
}

export interface SweepLine {
  key: string;
  /** "Sweep 2", or "Sweep" when the event carries no number. */
  label: string;
  at: string;
  /** For example "3 checked, 2 stopped, 0 already ended, 1 failed". Empty when the sweep ended before it listed any session. */
  counts: string;
  /** "Complete", "Incomplete" or "Skipped". */
  outcome: string;
}

const SWEEP_OUTCOME: Record<string, string> = { allowed: 'Complete', failed: 'Incomplete', skipped: 'Skipped' };

/**
 * A sweep's outcome in words. A sweep is the portal's own act, not a decision: it is not
 * "allowed" or "denied". It is complete when it read every source to its end and left no
 * session unstopped. An unknown outcome is shown as recorded.
 */
export function sweepOutcomeLabel(outcome: string): string {
  return Object.prototype.hasOwnProperty.call(SWEEP_OUTCOME, outcome) ? SWEEP_OUTCOME[outcome] : outcome || 'Unknown';
}

/**
 * Each background sweep of the containment that holds, oldest first, with its time and counts.
 * A sweep has to try every session of the last eight hours, ended or not, so its first count is
 * what it checked, not what was running.
 */
export function sweepLines(view: Pick<ContainmentView, 'state' | 'contained_at' | 'events'> | null | undefined): SweepLine[] {
  if (!view || containmentState(view) !== 'contained') return [];
  const number = (n: number | null | undefined) => (typeof n === 'number' && Number.isFinite(n) ? n : 0);
  return sweepsSince(view)
    .slice()
    .reverse()
    .map((event) => ({
      key: event.event_id,
      label: typeof event.sweep === 'number' ? `Sweep ${event.sweep}` : 'Sweep',
      at: event.at,
      counts:
        typeof event.sessions_found === 'number'
          ? `${event.sessions_found} checked, ${number(event.sessions_stopped)} stopped, ${number(event.sessions_not_active)} already ended, ${number(event.sessions_failed)} failed`
          : '',
      outcome: sweepOutcomeLabel(event.outcome),
    }));
}

/**
 * True when the incident record (who, why, the history) is shown. The API sends it only to a
 * caller whose role can contain or release; whatever it did send is shown.
 */
export function showsIncidentRecord(
  view: Pick<ContainmentView, 'contained_by_label' | 'reason' | 'events'> | null | undefined,
  who: { canContain: boolean; canRelease: boolean },
): boolean {
  return who.canContain || who.canRelease || (view?.events?.length ?? 0) > 0 || !!view?.contained_by_label || !!view?.reason;
}

export interface OfferedContainment {
  contain: boolean;
  release: boolean;
  /**
   * "Stop remaining sessions": the contain request sent again for an agent that is contained
   * while some of its sessions may still be running.
   */
  repeat: boolean;
  /**
   * True for the person who contained the agent: Release is shown, visibly unavailable, with the
   * reason next to it, instead of being hidden or failing on click.
   */
  releaseBlocked: boolean;
  /** Why an action is not offered. */
  note: string | null;
}

/**
 * Which action to offer. This only decides what is shown: the server enforces the authority,
 * the tenant and the two-person rule itself, and its refusal is displayed if a request is made
 * anyway.
 */
export function offeredContainment(
  view:
    | (Pick<ContainmentView, 'state' | 'contained_by_me' | 'enabled' | 'runtime_arn' | 'partial' | 'sweeps' | 'quiet_at'> & RepeatFields)
    | null
    | undefined,
  who: { canContain: boolean; canRelease: boolean },
): OfferedContainment {
  const none = { contain: false, release: false, repeat: false, releaseBlocked: false };
  const state = containmentState(view);
  // The state card already says that there is no runtime.
  if (hasNoRuntime(view)) return { ...none, note: null };
  // A state that cannot be read comes first: that is why nothing is offered, and the state card
  // gives the API's reason. The API also sends `enabled: false` for some of those states (a
  // registration that spells its runtime's ARN another way), where "the cell has not given the
  // portal the authority" would not be the reason.
  if (state === 'unknown') return { ...none, note: who.canContain || who.canRelease ? UNKNOWN_STATE_NOTE : null };
  if (view?.enabled === false) return { ...none, note: NOT_ENABLED_NOTE };
  if (state === 'not_contained') {
    return who.canContain ? { ...none, contain: true, note: null } : { ...none, note: NO_CONTAIN_AUTHORITY_NOTE };
  }
  if (state === 'contained') {
    // Containing again is open to whoever may contain, including the person who contained it:
    // it does not change who holds the containment. Whether it is worth it is the API's call
    // (`repeat_reason`; for an older API, `partial` and not quiet); when it would come too soon
    // the tab shows the button disabled for the API's `repeat_after_seconds`.
    const repeat = who.canContain && sessionsMayRemain(view);
    if (!who.canRelease) return { ...none, repeat, note: NO_RELEASE_AUTHORITY_NOTE };
    // The two-person rule: the person who contained an agent cannot release it.
    if (view?.contained_by_me === true) return { ...none, repeat, releaseBlocked: true, note: SAME_PERSON_NOTE };
    return { ...none, repeat, release: true, note: null };
  }
  return { ...none, note: null };
}

const STEP_STATUS: Record<string, { label: string; cls: string; ok: boolean }> = {
  done: { label: 'Done', cls: 'bg-emerald-50 text-emerald-800', ok: true },
  unchanged: { label: 'No change needed', cls: 'bg-slate-100 text-slate-700', ok: true },
  skipped: { label: 'Skipped', cls: 'bg-slate-100 text-slate-700', ok: true },
  // The background sweeps a contain leaves on the queue: they run after the request.
  scheduled: { label: 'Scheduled', cls: 'bg-blue-50 text-blue-800', ok: true },
  partial: { label: 'Partly done', cls: 'bg-amber-50 text-amber-900', ok: false },
  failed: { label: 'Failed', cls: 'bg-red-50 text-red-800', ok: false },
};

/** A step's status in words. An unrecognised status is shown as recorded and counts as not done. */
export function stepStatusView(status: string | null | undefined): { label: string; cls: string; ok: boolean } {
  const key = (status ?? '').trim().toLowerCase();
  return Object.prototype.hasOwnProperty.call(STEP_STATUS, key)
    ? STEP_STATUS[key]
    : { label: status?.trim() || 'Unknown', cls: 'bg-slate-100 text-slate-700', ok: false };
}

/**
 * True when part of the action did not complete: the API says so, a step is not done, or a
 * session could not be stopped. A partial result is always shown as partial, never as success.
 */
export function isPartial(result: Pick<ContainmentResult, 'partial' | 'steps' | 'sessions'> | null | undefined): boolean {
  if (!result) return false;
  if (result.partial === true) return true;
  if ((result.steps ?? []).some((step) => !stepStatusView(step.status).ok)) return true;
  const sessions = result.sessions;
  return !!sessions && (sessions.discovery !== 'ok' || (sessions.failed ?? 0) > 0 || (sessions.not_attempted ?? 0) > 0);
}

/**
 * True when a contain could not leave its background sweeps on the queue: its `background` step
 * is not done. The headline names it, and the view says it afterwards as `repeat_reason`
 * `sweeps_missing`.
 */
export function sweepsNotScheduled(result: Pick<ContainmentResult, 'steps'> | null | undefined): boolean {
  return (result?.steps ?? []).some((step) => step.id === 'background' && !stepStatusView(step.status).ok);
}

/**
 * What did not complete, as a clause, or an empty string when everything did. The API calls a
 * contain partial for two reasons: its session step was not clean, or the background sweeps
 * could not be scheduled.
 */
export function incompleteWords(result: Pick<ContainmentResult, 'partial' | 'steps' | 'sessions'> | null | undefined): string {
  if (!result || !isPartial(result)) return '';
  const notOk = (id: string) => (result.steps ?? []).some((step) => step.id === id && !stepStatusView(step.status).ok);
  const sessions = result.sessions;
  const sessionsLeft =
    notOk('sessions') || (!!sessions && (sessions.discovery !== 'ok' || (sessions.failed ?? 0) > 0 || (sessions.not_attempted ?? 0) > 0));
  const sweepsLeft = sweepsNotScheduled(result);
  const parts: string[] = [];
  if (sessionsLeft || (result.partial === true && !sweepsLeft)) parts.push('not every running session was stopped');
  if (sweepsLeft) parts.push('the background sweeps could not all be scheduled');
  return parts.length > 0 ? parts.join(' and ') : 'a step did not complete';
}

const capitalised = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const sentence = (text: string) => (/[.!?]$/.test(text) ? text : `${text}.`);

/**
 * Where the sessions were found, for example " (3 in logs)" or " (2 in traces, 3 in logs)".
 * Only the sources the API names are given: traces are a source a cell opts in to, and one that
 * was not asked is not shown as zero. Empty when no source is named.
 */
function sourcesText(sources: NonNullable<ContainmentResult['sessions']>['sources']): string {
  const parts: string[] = [];
  if (typeof sources?.spans === 'number') parts.push(`${sources.spans} in traces`);
  if (typeof sources?.log_streams === 'number') parts.push(`${sources.log_streams} in logs`);
  return parts.length > 0 ? ` (${parts.join(', ')})` : '';
}

/**
 * What happened to the running sessions, in one or two sentences, or null when the answer
 * carries no session result. The API's step list says the same in its own words; this is what
 * the page falls back to when a step has no sentence.
 *
 * `discovery` is `ok`, `ok; <what was incomplete>`, or a reason why nothing was listed or
 * stopped. Only the first is clean.
 */
export function sessionsText(sessions: ContainmentResult['sessions']): string | null {
  if (!sessions) return null;
  const discovery = (sessions.discovery ?? '').trim();
  if (!/^ok\b/i.test(discovery)) {
    return sentence(`Running sessions were not stopped: ${discovery || 'no reason was given'}`);
  }
  const found = sessions.found ?? 0;
  let text = 'No recent session was found to stop.';
  if (found > 0) {
    const errors = (sessions.stop_errors ?? []).filter(Boolean);
    const parts = [`${plural(found, 'session', 'sessions')} found${sourcesText(sessions.sources)}`, `${sessions.stopped ?? 0} stopped`];
    if ((sessions.not_active ?? 0) > 0) parts.push(`${sessions.not_active} already ended`);
    if ((sessions.failed ?? 0) > 0) parts.push(`${sessions.failed} could not be stopped${errors.length > 0 ? ` (${errors.join(', ')})` : ''}`);
    if ((sessions.not_attempted ?? 0) > 0) parts.push(`${sessions.not_attempted} not tried before the time limit`);
    text = `${parts.join(', ')}.`;
  }
  const incomplete = discovery.replace(/^ok\s*;?\s*/i, '');
  return incomplete ? `${text} ${sentence(`Session discovery was incomplete: ${incomplete}`)}` : text;
}

/**
 * The headline for a finished action. It claims containment only when the verified state says so.
 * `repeat` is true for "Stop remaining sessions": the contain sent again for an agent that is
 * already contained. Its result is not "Contained": the policy was left alone and the sessions
 * were swept again.
 */
export function resultHeadline(action: string, result: ContainmentResult, repeat = false): string {
  const contain = action === 'contain';
  const reached = contain ? result.state === 'contained' : result.state === 'not_contained';
  // The result carries the delay of the action it reports.
  const delay = `within ${aboutDuration(result.enforcement_delay_seconds, CONTAIN_DELAY_SECONDS)}`;
  if (!reached) {
    return contain ? 'The agent could not be confirmed as contained.' : 'The agent could not be confirmed as released.';
  }
  const incomplete = contain ? incompleteWords(result) : '';
  if (result.outcome === 'unchanged') {
    // The portal's statement was not there to remove. Another statement may still deny
    // invocation; the API's step says so when it found one, and the headline claims no more.
    if (!contain) return 'This agent was not contained by the portal. Nothing was changed.';
    // Contained a moment ago: the API answered at once and did nothing. The step says when it will.
    if (retryAfterSeconds(result) > 0) return 'The agent was already contained. Nothing more was done.';
    // The sessions were swept again when the answer carries a session result.
    if (repeat && result.sessions) return incomplete ? `Sessions swept again. ${capitalised(incomplete)}.` : 'Sessions swept again.';
    // A repeated contain leaves the policy alone but still stops the sessions it finds.
    return incomplete
      ? `The agent was already contained, and its policy was not changed. ${capitalised(incomplete)}.`
      : 'The agent was already contained. Its policy was not changed.';
  }
  if (contain) {
    return incomplete ? `Contained, but ${incomplete}. Invocations are blocked ${delay}.` : `Contained. Invocations are blocked ${delay}.`;
  }
  return `Released. Some calls can still be refused for ${aboutDuration(result.enforcement_delay_seconds, RELEASE_DELAY_SECONDS)}.`;
}

/** Steps carried by a failed request (a 502 says what was and was not done). Never throws. */
export function stepsFromFailure(body: unknown): ContainmentStep[] {
  if (typeof body !== 'object' || body === null) return [];
  const steps = (body as { steps?: unknown }).steps;
  if (!Array.isArray(steps)) return [];
  return steps
    .filter((s): s is Record<string, unknown> => typeof s === 'object' && s !== null)
    .map((s, i) => ({
      id: typeof s.id === 'string' ? s.id : `step-${i}`,
      label: typeof s.label === 'string' ? s.label : typeof s.id === 'string' ? s.id : 'Step',
      status: typeof s.status === 'string' ? s.status : '',
      detail: typeof s.detail === 'string' ? s.detail : null,
    }));
}

/**
 * A recorded reason in two parts. The API writes the caller's reason followed by what was done
 * in square brackets; the page shows the reason first and what was done under it.
 */
export function splitReason(text: string | null | undefined): { reason: string; done: string } {
  const full = (text ?? '').trim();
  const at = full.indexOf(' [');
  if (at === -1 || !full.endsWith(']')) return { reason: full, done: '' };
  return { reason: full.slice(0, at).trim(), done: full.slice(at + 2, -1).trim() };
}

// A sweep is the portal's own act after a contain; its row says which sweep it was in its reason.
const EVENT_ACTION: Record<string, string> = { contain: 'Contain', release: 'Release', sweep: 'Background sweep' };

export function eventActionLabel(action: string): string {
  return Object.prototype.hasOwnProperty.call(EVENT_ACTION, action) ? EVENT_ACTION[action] : action;
}

/** A contain or release made on this page that succeeded, with the state it verified. */
export interface VerifiedAction {
  agentId: string;
  /** `result.state`, kept only when it is one of the two known states. */
  state: 'contained' | 'not_contained';
  result: ContainmentResult;
  /** The view on screen when the action answered. A read is newer only when it is another object. */
  before: ContainmentView | null;
  /** The browser's clock when the action answered. */
  atMs: number;
}

/** After how many seconds the state is read again, one read after the other, while the card shows what an action verified. */
export const VERIFIED_REREAD_SECONDS = [2, 4, 8, 16] as const;

/**
 * Where the view on screen comes from: `read` is what the API returned; `verified` is what an
 * action on this page verified, shown until a read made after it agrees; `differs` is a read
 * made after the action that says the opposite and was kept to.
 */
export type Standing = 'read' | 'verified' | 'differs';

/** The successful action as a `VerifiedAction`, or null when its state is not one of the two known ones. */
export function verifiedAction(agentId: string, result: ContainmentResult, before: ContainmentView | null, atMs: number): VerifiedAction | null {
  const state = containmentState(result);
  return state === 'unknown' ? null : { agentId, state, result, before, atMs };
}

/**
 * The view an action verified, for the state card and the offers until a read agrees. It claims
 * only what the result says: the state, and for a contain that began the containment who made
 * it, whether sessions were left and how many sweeps it scheduled. Who, when and why come with
 * the next read, and so does the API's signal about remaining sessions.
 *
 * A contain of an agent that was already contained (a repeat, or one the API answered
 * `unchanged`) began nothing: who holds the containment, and whether the contain that holds
 * left sessions, stay as they were on the view that already said contained. The caller is not
 * made the holder by it, so Release is not shown as blocked to a different person.
 */
export function viewFromResult(base: ContainmentView | null | undefined, verified: VerifiedAction): ContainmentView {
  const { result } = verified;
  const contained = verified.state === 'contained';
  // The view that already showed the containment this contain found: the one given, else the
  // one on screen when the action answered.
  const held = contained ? ([base, verified.before].find((view) => !!view && containmentState(view) === 'contained') ?? null) : null;
  return {
    ...(base ?? {}),
    agent_id: verified.agentId,
    state: verified.state,
    // The action succeeded, so the cell has given the portal the authority.
    enabled: true,
    detail: null,
    runtime_arn: result.runtime_arn ?? base?.runtime_arn,
    contained_at: null,
    contained_by_label: null,
    reason: null,
    quiet_at: null,
    repeat_after_seconds: null,
    repeat_reason: null,
    repeat_detail: null,
    events: base?.events ?? [],
    // Without such a view, an `unchanged` contain found a containment somebody else may hold.
    contained_by_me: contained && (held ? held.contained_by_me === true : result.outcome !== 'unchanged'),
    // `partial` on the view is about sessions only; a contain that could not schedule its sweeps
    // is partial for another reason. It describes the contain that holds and does not change.
    partial: contained && (held ? held.partial === true : isPartial(result) && !sweepsNotScheduled(result)),
    sweeps: { scheduled: contained ? (result.sweeps_scheduled_in_seconds?.length ?? 0) : 0, done: 0 },
  };
}

/**
 * Which view the tab shows after an action on this page, and where it comes from.
 *
 * 1. No verified action, or one of another agent: the read.
 * 2. The read says what the action verified: the read.
 * 3. There is no read, the read is the one that was on screen before the action, the read's
 *    state is unknown, or the re-reads are not over (`holdOver` false): what the action verified.
 * 4. Otherwise a read made after the action says the opposite and the re-reads are over: the
 *    read, marked as differing.
 */
export function settledView(
  read: ContainmentView | null | undefined,
  verified: VerifiedAction | null | undefined,
  agentId: string,
  holdOver: boolean,
): { view: ContainmentView | null; standing: Standing } {
  const current = read ?? null;
  if (!verified || verified.agentId !== agentId) return { view: current, standing: 'read' };
  const state = current ? containmentState(current) : 'unknown';
  if (current && state === verified.state) return { view: current, standing: 'read' };
  if (!current || current === verified.before || state === 'unknown' || !holdOver) {
    return { view: viewFromResult(current ?? verified.before, verified), standing: 'verified' };
  }
  return { view: current, standing: 'differs' };
}

/**
 * True once the verified action has nothing more to add and can be dropped: it is of another
 * agent, or a read made after it (another object than the one on screen before) agrees with it.
 * From then on the card follows the reads alone, also when someone else reverses the action later.
 */
export function verificationSettled(
  read: ContainmentView | null | undefined,
  verified: VerifiedAction | null | undefined,
  agentId: string,
): boolean {
  if (!verified) return false;
  if (verified.agentId !== agentId) return true;
  return !!read && read !== verified.before && containmentState(read) === verified.state;
}

/**
 * Whether a quiet read that found another state than the one shown is handed to the page, whose
 * badge and flags then follow it (somebody else released the agent meanwhile). Not while the
 * card shows what an action verified: a read made during that hold can still return the state
 * from before, and the page would keep it. Once the hold is over a differing read is shown as
 * such, and the tab hands it over then.
 */
export function quietReadTellsPage(standing: Standing, next: Pick<ContainmentView, 'state'>, shownState: ContainmentState): boolean {
  return standing !== 'verified' && containmentState(next) !== shownState;
}

/** Said in the state card while it shows what the action verified and the state is read again. */
export const verifiedNote = (time: string) => `As verified by your action at ${time}. The state is being read again.`;
/** Said once the re-reads are over and none returned a state. */
export const VERIFIED_UNREAD_NOTE =
  'The state could not be read again since your action. What is shown is what the action verified.';
/** Said when a read made after the action says the opposite. */
export const DIFFERS_NOTE =
  'This state was read after your action and differs from what the action verified. The history shows what was done since.';
