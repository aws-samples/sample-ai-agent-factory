import { useSyncExternalStore } from 'react';

/**
 * What the reader ticked in the self-check, for as long as the page stays open.
 *
 * The ticks live in this module's memory and nowhere else: no web storage, no cookie, no request.
 * They survive a move from one page of the site to another, so the concept page can show how many
 * statements of a question are ticked, and they are gone on a reload. The prerender never ticks
 * anything, so the page it writes and the first render in the browser agree.
 */
const EMPTY: ReadonlySet<string> = new Set();

let ticked: ReadonlySet<string> = EMPTY;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function getSnapshot(): ReadonlySet<string> {
  return ticked;
}

function getServerSnapshot(): ReadonlySet<string> {
  return EMPTY;
}

/** Tick a statement or clear its tick. A call that changes nothing notifies nobody. */
export function setTicked(id: string, on: boolean): void {
  if (ticked.has(id) === on) return;
  const next = new Set(ticked);
  if (on) next.add(id);
  else next.delete(id);
  ticked = next;
  emit();
}

/** Clear every tick. */
export function clearTicked(): void {
  if (ticked.size === 0) return;
  ticked = EMPTY;
  emit();
}

/** The ids of the ticked statements. The set is replaced, never changed, on every tick. */
export function useTicked(): ReadonlySet<string> {
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}
