/* Pure helpers for what an update shows on the Database page: what a state is called, money, and the two numbers a
   person sets there (the month's limit and the cut on the in-scope probability). */

import type { StepState, UpdateInfo } from '../updatesApi';
import type { Tone } from './runs';

export function stateBadge(state: StepState | 'never' | UpdateInfo['state']): { label: string; tone: Tone } {
  switch (state) {
    case 'running':
      return { label: 'running', tone: 'accent' };
    case 'done':
      return { label: 'done', tone: 'ok' };
    case 'skipped':
      return { label: 'nothing to do', tone: '' };
    case 'partial':
      return { label: 'part done: the limit', tone: 'warn' };
    case 'waiting':
      return { label: 'waits for an agent', tone: 'accent' };
    case 'failed':
      return { label: 'failed', tone: 'bad' };
    case 'stopped':
      return { label: 'stopped', tone: 'warn' };
    case 'interrupted':
      return { label: 'cut off', tone: 'warn' };
    case 'never':
      return { label: 'not run yet', tone: '' };
    default:
      return { label: state, tone: '' };
  }
}

export function dollars(n: number): string {
  return `$${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

/** The limit typed in a field, or why it cannot be one. */
export function limitProblem(text: string): string {
  const t = text.trim();
  if (!/^(\d+(\.\d{0,2})?|\.\d{1,2})$/.test(t)) return 'A number of dollars, such as 10 or 12.50.';
  return Number(t) > 100_000 ? 'At most $100,000.' : '';
}

/** A cut typed in a field, or why it cannot be one. */
export function cutProblem(text: string): string {
  const n = Number(text.trim());
  return text.trim() === '' || !Number.isFinite(n) || n <= 0 || n >= 1 ? 'A probability between 0 and 1, such as 0.5.' : '';
}
