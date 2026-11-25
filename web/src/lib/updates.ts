/* Pure helpers for Build > Updates and Advanced: which tab an address means, what a state is called, the limit and
   the schedule in words, and which steps want a yes before they start. */

import type { Step } from '../builderApi';
import type { Line, Need, Schedule, Spend, StepState, UpdateInfo, UpdatesPage, UpdateStep } from '../updatesApi';
import { fromNow, money, plural, timeOf, type Tone } from './runs';

export const BUILD_TABS = ['updates', 'scope', 'wikis', 'setup', 'advanced'] as const;
export type BuildTab = (typeof BUILD_TABS)[number];

/** The sections of Advanced that an address can open. */
export const ADVANCED_SECTIONS = ['steps', 'questions', 'models'] as const;
export type AdvancedSection = (typeof ADVANCED_SECTIONS)[number];

/** The tab an address names, and the section of Advanced to open. Addresses from before the Updates page still work:
    the Pipeline and Weekly run tabs are the Updates page now; Tags and questions, and Models, are under Advanced. */
export function tabOf(tab: string | null, open: string | null = null): { tab: BuildTab; open: AdvancedSection | null } {
  const section = (ADVANCED_SECTIONS as readonly string[]).includes(open ?? '') ? (open as AdvancedSection) : null;
  switch (tab) {
    case 'pipeline':
    case 'runs':
    case 'updates':
    case null:
    case '':
      return { tab: 'updates', open: null };
    case 'questions':
      return { tab: 'advanced', open: 'questions' };
    case 'models':
      return { tab: 'advanced', open: 'models' };
    case 'advanced':
      return { tab: 'advanced', open: section };
    case 'scope':
    case 'wikis':
    case 'setup':
      return { tab, open: null };
    default:
      return { tab: 'updates', open: null };
  }
}

/** Whether the Setup tab is shown: only when something is missing (or it is the tab that is open). */
export function showSetup(missing: number, openalexKey: boolean, open: boolean): boolean {
  return open || missing > 0 || !openalexKey;
}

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

/** What a line shows beside its title: what it did in this update, or, when it had nothing to do, what it last did. */
export function lineText(line: Line): { text: string; when: string; old: boolean } {
  const running = line.steps.find((s) => s.state === 'running');
  if (running) return { text: `${running.label}: ${running.why}`, when: '', old: false };
  if (line.summary) return { text: line.summary, when: '', old: false };
  if (line.last.summary) return { text: line.last.summary, when: line.last.when, old: true };
  if (line.state === 'never') return { text: 'Not run yet.', when: '', old: false };
  return { text: 'Nothing to do.', when: '', old: false };
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

/** "2026-11" as "November 2026". */
export function monthName(month: string): string {
  const [year, m] = month.split('-');
  const name = MONTHS[Number(m) - 1];
  return name ? `${name} ${year}` : month;
}

export function dollars(n: number): string {
  return `$${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

/** The month's limit for services billed by use, in a sentence. */
export function spendText(spend: Spend): string {
  const share = spend.this_wiki_usd !== null && Object.keys(spend.by_wiki).length > 1 ? `, ${dollars(spend.this_wiki_usd)} of it for this wiki` : '';
  const limit = spend.monthly_limit_usd === 0 ? 'nothing may be spent (the limit is $0)' : `at most ${money(spend.monthly_limit_usd)} a month`;
  return `Services billed by use: ${limit}. ${dollars(spend.spent_usd)} spent in ${monthName(spend.month)}${share}.`;
}

/** The limit typed in a field, or why it cannot be one. */
export function limitProblem(text: string): string {
  const t = text.trim();
  if (!/^(\d+(\.\d{0,2})?|\.\d{1,2})$/.test(t)) return 'A number of dollars, such as 10 or 12.50.';
  return Number(t) > 100_000 ? 'At most $100,000.' : '';
}

/** When the wiki is next updated without the person, in a sentence. */
export function scheduleText(schedule: Schedule, now: Date): string {
  if (!schedule.scheduled || !schedule.next_run) return 'This wiki has no scheduled run: it is updated when you press Update now.';
  const when = `${timeOf(schedule.next_run.at)} (${fromNow(schedule.next_run.at, now)})`;
  if (schedule.next_run.running) return `A scheduled run is going on now. The next one: ${when}.`;
  return schedule.paused ? `The scheduled run is paused. It would next start ${when}, and do nothing.` : `Next scheduled run: ${when}.`;
}

/** Where a thing the person must supply is settled: the address, and what the link says. A limit is raised in place. */
export function needLink(wiki: string, need: Pick<Need, 'to'>): { to: string; label: string } | null {
  switch (need.to) {
    case 'agents':
      return { to: `/${wiki}/agents`, label: 'Agents' };
    case 'models':
      return { to: `/${wiki}/build?tab=advanced&open=models`, label: 'Models' };
    case 'setup':
      return { to: `/${wiki}/build?tab=setup`, label: 'Setup' };
    case 'library':
      return { to: `/${wiki}/library?pdf=missing`, label: 'Missing PDFs' };
    default:
      return null;
  }
}

/** Whether a step wants a yes before it starts: it is billed (and this is not a practice run), or it rewrites a lot. */
export function wantsYes(step: Pick<Step, 'paid' | 'asks' | 'dry'>, options: Record<string, string> = {}): '' | 'billed' | 'rewrites' {
  if (step.asks && !(step.dry && options[step.dry])) return 'rewrites'; // a run that only counts changes nothing, and asks nothing
  return step.paid && options.backend !== 'mock' ? 'billed' : '';
}

/** What the page's one button does now. */
export function mainAction(page: Pick<UpdatesPage, 'running' | 'can_resume' | 'update'>): { label: string; how: 'start' | 'resume' | 'stop' } {
  if (page.running) return { label: 'Stop', how: 'stop' };
  if (page.can_resume) return { label: page.update?.state === 'failed' ? 'Try again' : 'Go on', how: 'resume' };
  return { label: 'Update now', how: 'start' };
}

/** The step that is running, for the line under the button. */
export function runningStep(lines: Line[]): UpdateStep | undefined {
  return lines.flatMap((line) => line.steps).find((s) => s.state === 'running');
}

/** How an ended update went, in a sentence. */
export function updateText(update: UpdateInfo | null): string {
  if (!update) return 'No update has run yet.';
  const when = timeOf((update.ended || update.started).replace(' ', 'T'));
  switch (update.state) {
    case 'running':
      return `Updating since ${timeOf(update.started.replace(' ', 'T'))}.`;
    case 'done':
      return `Last update: ${when}.`;
    case 'failed':
      return `The last update stopped at a step that failed (${when}).`;
    case 'stopped':
      return `The last update was stopped (${when}).`;
    default:
      return `The last update was cut off when the service stopped (${when}).`;
  }
}

/** What each cut on the in-scope probability would take in, around the wiki's own: "0.3: 180 · 0.4: 150 · 0.5: 123 · ...". */
export function cutCounts(at: Record<string, number> | undefined, cut: number): { cut: string; n: number; chosen: boolean }[] {
  return Object.entries(at ?? {})
    .map(([k, n]) => ({ cut: k, n, chosen: Math.abs(Number(k) - cut) < 0.0001 }))
    .sort((a, b) => Number(a.cut) - Number(b.cut));
}

/** A cut typed in a field, or why it cannot be one. */
export function cutProblem(text: string): string {
  const n = Number(text.trim());
  return text.trim() === '' || !Number.isFinite(n) || n <= 0 || n >= 1 ? 'A probability between 0 and 1, such as 0.5.' : '';
}

/** A count of papers in words: "1 paper", "12 papers". */
export function papers(n: number): string {
  return plural(n, 'paper');
}
