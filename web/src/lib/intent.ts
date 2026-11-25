/* What Build was asked to do for a wiki and has not finished: draft its setup and then begin, or begin now. It is kept
   in memory, so that it holds while the person looks at another page of the app, and ends with a reload, as the
   chat that drafts does. */

import { useSyncExternalStore } from 'react';

export type BuildPhase = '' | 'draft' | 'begin';

const phases = new Map<string, BuildPhase>();
const failures = new Map<string, string>();
const listeners = new Set<() => void>();

function tell(): void {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

export const buildIntent = {
  phase: (wiki: string): BuildPhase => phases.get(wiki) ?? '',
  failure: (wiki: string): string => failures.get(wiki) ?? '',
  /** ask for a build: 'draft' when the setup is to be drafted first, 'begin' when it is ready */
  want(wiki: string, phase: BuildPhase): void {
    phases.set(wiki, phase);
    failures.delete(wiki);
    tell();
  },
  /** it has begun, or the person stopped it */
  clear(wiki: string): void {
    phases.delete(wiki);
    tell();
  },
  /** it could not begin: the page says why, with Try again */
  fail(wiki: string, why: string): void {
    phases.delete(wiki);
    failures.set(wiki, why);
    tell();
  },
};

export function useBuildPhase(wiki: string): BuildPhase {
  return useSyncExternalStore(subscribe, () => buildIntent.phase(wiki));
}

export function useBuildFailure(wiki: string): string {
  return useSyncExternalStore(subscribe, () => buildIntent.failure(wiki));
}
