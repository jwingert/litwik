/* Pure helpers for the wiki's runs: the settings forms and their checks, litwik's own schedules in words, what past
   runs and updates did, and the days and times shown. The limits mirror the service's (runs.py), which checks every
   value again. */

import type { Estimates, KeySpec, QueueItem, RunRecord, RunsChanges, RunsSettings, ScheduleSettings, Table, WeekUse } from '../runsApi';
import type { Ended } from '../updatesApi';
import type { Stretch } from './layout';

/** The form as typed: numbers stay text until they are saved, so a field can be empty or wrong for a while. */
export interface RunsForm {
  weekly_cap_percent: string;
  total_ceiling_percent: string;
  weekly_cost_cap_usd: string;
  paused: boolean;
  every_weeks: string;
}

export type Spec = Record<Table, Record<string, KeySpec>>;
export type FormErrors = Partial<Record<keyof RunsForm, string>>;

export function formOf(s: RunsSettings): RunsForm {
  return {
    weekly_cap_percent: String(s.runs.weekly_cap_percent),
    total_ceiling_percent: String(s.runs.total_ceiling_percent),
    weekly_cost_cap_usd: String(s.runs.weekly_cost_cap_usd),
    paused: s.runs.paused,
    every_weeks: String(s.discovery.every_weeks),
  };
}

const NUMBER = /^(\d+(\.\d*)?|\.\d+)$/;

/** A number typed in a field, or null when the text is not a plain number of 0 or more (empty, signed, words, 1e3). */
export function parseNumber(text: string): number | null {
  const t = text.trim();
  return NUMBER.test(t) ? Number(t) : null;
}

function bounds(spec: Spec | undefined, table: Table, key: string, low: number, high: number): [number, number] {
  const s = spec?.[table]?.[key];
  return [s?.min ?? low, s?.max ?? high];
}

/** What is wrong with each field, by the limits the service checks: percentages 0-100, dollars 0 or more, whole weeks from 1. */
export function formErrors(form: RunsForm, spec?: Spec): FormErrors {
  const errors: FormErrors = {};
  for (const key of ['weekly_cap_percent', 'total_ceiling_percent'] as const) {
    const [low, high] = bounds(spec, 'runs', key, 0, 100);
    const n = parseNumber(form[key]);
    if (n === null || n < low || n > high) errors[key] = `A percentage from ${low} to ${high}.`;
  }
  const [uLow, uHigh] = bounds(spec, 'runs', 'weekly_cost_cap_usd', 0, 100_000);
  const usd = parseNumber(form.weekly_cost_cap_usd);
  if (usd === null || usd < uLow || usd > uHigh) errors.weekly_cost_cap_usd = `Dollars from ${uLow} to ${uHigh.toLocaleString('en-US')}; 0 for no dollar cap.`;
  const [wLow, wHigh] = bounds(spec, 'discovery', 'every_weeks', 1, 52);
  const weeks = parseNumber(form.every_weeks);
  if (weeks === null || !Number.isInteger(weeks) || weeks < wLow || weeks > wHigh) errors.every_weeks = `A whole number of weeks from ${wLow} to ${wHigh}.`;
  return errors;
}

/** The settings that differ from the saved ones, as the service takes them: {} when nothing changed. */
export function changesOf(saved: RunsSettings, form: RunsForm): RunsChanges {
  const runs: NonNullable<RunsChanges['runs']> = {};
  for (const key of ['weekly_cap_percent', 'total_ceiling_percent', 'weekly_cost_cap_usd'] as const) {
    const n = parseNumber(form[key]);
    if (n !== null && n !== saved.runs[key]) runs[key] = n;
  }
  if (form.paused !== saved.runs.paused) runs.paused = form.paused;
  const weeks = parseNumber(form.every_weeks);
  const discovery = weeks !== null && weeks !== saved.discovery.every_weeks ? { every_weeks: weeks } : null;
  return { ...(Object.keys(runs).length ? { runs } : {}), ...(discovery ? { discovery } : {}) };
}

/** Every setting the form holds, as the service takes them: what a save sends to write settings that wiki.toml
    does not hold yet. Fields that are not valid numbers are left out. */
export function allOf(form: RunsForm): RunsChanges {
  const runs: NonNullable<RunsChanges['runs']> = { paused: form.paused };
  for (const key of ['weekly_cap_percent', 'total_ceiling_percent', 'weekly_cost_cap_usd'] as const) {
    const n = parseNumber(form[key]);
    if (n !== null) runs[key] = n;
  }
  const weeks = parseNumber(form.every_weeks);
  return { runs, ...(weeks !== null ? { discovery: { every_weeks: weeks } } : {}) };
}

/** Whether wiki.toml leaves out a setting the app sets, so that the defaults stand in for it. */
export function settingsMissing(inFile: Record<Table, string[]>): boolean {
  const runs = ['weekly_cap_percent', 'total_ceiling_percent', 'weekly_cost_cap_usd', 'paused'];
  const schedule = ['library', 'pages'].flatMap((kind) => ['weeks', 'day', 'time'].map((key) => `${kind}_${key}`)).concat('library', 'pages_cap_usd');
  return runs.some((key) => !inFile.runs.includes(key)) || !inFile.discovery.includes('every_weeks') || schedule.some((key) => !inFile.schedule.includes(key));
}

// ------------------------------------------------------------------------------------------------ litwik's own schedules
export type ScheduleKind = 'library' | 'pages';

/** One schedule's fields as typed. */
export interface ScheduleForm {
  weeks: string;
  day: string;
  time: string;
}

export const WEEK_DAYS = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday'];

/** A day's name as it is shown: "Sunday". */
export function dayName(day: string): string {
  return `${day.slice(0, 1).toUpperCase()}${day.slice(1)}`;
}

/** An interval: "Every week", "Every 2 weeks". */
export function weeksText(weeks: number): string {
  return weeks === 1 ? 'Every week' : `Every ${weeks} weeks`;
}

/** 07:00 as "7 am", 13:30 as "1:30 pm". */
function clockText(time: string): string {
  const [h = 0, m = 0] = time.split(':').map(Number);
  return `${h % 12 || 12}${m ? `:${two(m)}` : ''} ${h < 12 ? 'am' : 'pm'}`;
}

/** When a schedule starts: "Every Sunday, 7 am", "Every 2 weeks, Sunday, 7 am". */
export function whenText(weeks: number, day: string, time: string): string {
  return `${weeks === 1 ? `Every ${dayName(day)}` : `${weeksText(weeks)}, ${dayName(day)}`}, ${clockText(time)}`;
}

/** The next start, in the browser's time zone: "Next Sun, Jan 3"; '' when the schedule is off or has none. */
export function nextText(plan: { on: boolean; next: string | null; why: string } | undefined): string {
  if (!plan?.on || !plan.next) return '';
  return `Next ${new Date(plan.next).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' })}`;
}

/** Reasons for passing a set time over that hold only while there is no next start (schedule.py keeps them in its record
    until the next set time), and "stopped", which stands on the last result. */
const PASSED = ['switched off', 'paused', 'no searches in its scope', 'no knowledge base yet', 'search only: no pages', 'stopped'];

/** Why a schedule that is on does not start, or why its latest start did not work; '' when it is off, when an outside
    run stands in the next start's place, and when the reason no longer holds. */
export function whyText(plan: { on: boolean; next: string | null; why: string; outside: string } | undefined): string {
  if (!plan?.on || plan.outside) return '';
  return plan.next && (PASSED.includes(plan.why) || plan.why.startsWith('outside run on')) ? '' : plan.why;
}

export function scheduleFormOf(kind: ScheduleKind, saved: ScheduleSettings): ScheduleForm {
  return { weeks: String(saved[`${kind}_weeks`]), day: saved[`${kind}_day`], time: saved[`${kind}_time`] };
}

/** What is wrong with a schedule's fields, by the limits the service checks; '' when nothing is. */
export function scheduleProblem(form: ScheduleForm): string {
  const weeks = parseNumber(form.weeks);
  if (weeks === null || !Number.isInteger(weeks) || weeks < 1 || weeks > 52) return 'Weeks from 1 to 52';
  if (!WEEK_DAYS.includes(form.day)) return 'No such day';
  return /^([01]\d|2[0-3]):[0-5]\d$/.test(form.time) ? '' : 'No time set';
}

/** The fields that differ from the saved ones, as the service takes them: {} when nothing changed. */
export function scheduleChanges(kind: ScheduleKind, form: ScheduleForm, saved: ScheduleSettings): RunsChanges {
  const changes: Partial<ScheduleSettings> = {
    ...(Number(form.weeks) !== saved[`${kind}_weeks`] ? { [`${kind}_weeks`]: Number(form.weeks) } : {}),
    ...(form.day !== saved[`${kind}_day`] ? { [`${kind}_day`]: form.day } : {}),
    ...(form.time !== saved[`${kind}_time`] ? { [`${kind}_time`]: form.time } : {}),
  };
  return Object.keys(changes).length ? { schedule: changes } : {};
}

/** What a pages run does, in order, as pages.py names it (STAGE_NAMES). */
const READING = ['Choosing papers', 'Reading', 'Writing pages', 'Checking'];

/** A pages run's bar: its four parts, those before the stage in hand done. A run with no stage yet is at the first. */
export function readingParts(stage: string): Stretch[] {
  const at = Math.max(READING.indexOf(stage), 0);
  return READING.map((label, i) => ({ id: label, label, weight: 1, part: i < at ? 1 : 0, state: i < at ? 'done' : i === at ? 'now' : 'todo' }));
}

// ------------------------------------------------------------------------------------------------ what was done
/** One thing litwik or the outside run did: an update of the library, or a run that read papers. */
export type Activity = { kind: 'library'; at: string; update: Ended } | { kind: 'pages'; at: string; run: RunRecord };

/** The updates that ended and the runs, newest first by the time they ended; a run without one stands by its start. */
export function activityOf(updates: Ended[], runs: RunRecord[]): Activity[] {
  const all: Activity[] = [
    ...updates.map((update) => ({ kind: 'library' as const, at: update.ended, update })),
    ...runs.map((run) => ({ kind: 'pages' as const, at: run.ended || run.started || '', run })),
  ];
  const time = (a: Activity): number => momentOf(a.at)?.getTime() ?? 0;
  return all.sort((a, b) => time(b) - time(a));
}

// ------------------------------------------------------------------------------------------------ words
/** A count as it is said: exact under 20, to the nearest 5 under 100, to the nearest 10 above. */
export function about(n: number): number {
  const step = n < 20 ? 1 : n < 100 ? 5 : 10;
  return Math.floor(n / step + 0.5) * step;
}

export function plural(n: number, word: string): string {
  return `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;
}

export function pct(n: number): string {
  return `${Number.isInteger(n) ? n : Number(n.toFixed(1))}%`;
}

/** A part of 1 in whole percent; one that is there but rounds to none is "<1%". */
export function shareText(part: number): string {
  const n = Math.round(part * 100);
  return n === 0 && part > 0 ? '<1%' : `${n}%`;
}

export function money(n: number): string {
  return `$${n.toLocaleString('en-US', { minimumFractionDigits: Number.isInteger(n) ? 0 : 2, maximumFractionDigits: 2 })}`;
}

/** Allowance points: one point is one percent of a week's allowance. */
export function points(n: number): string {
  const shown = Number.isInteger(n) ? String(n) : n.toFixed(1);
  return `${shown} point${n === 1 ? '' : 's'}`;
}

/** The weekly cap in words: the share of the allowance and roughly how many papers it pays for. */
export function capText(cap: number, est: Estimates): string {
  if (cap === 0) return "The wiki's runs may use none of the allowance: every run stops before its first step.";
  const papers = about(cap / est.points_per_paper);
  return (
    `Up to ${pct(cap)} of each week's allowance: about ${plural(papers, 'paper')} a week, at ${Number(est.points_per_paper.toFixed(2))}% of the allowance a paper ` +
    `with linking and integration (${est.points_basis}). Past it the run stops and asks you.`
  );
}

/** The ceiling in words, and whether it, not the weekly cap, is the limit that stops the run. */
export function ceilingText(ceiling: number, cap: number): string {
  const base = `No step starts that would take the week's total use, this wiki's runs and all your other Claude use together, past ${pct(ceiling)}`;
  const left = ceiling >= 100 ? ': nothing is kept back for your other work.' : `, so the runs leave the last ${pct(100 - ceiling)} to your other work.`;
  const note = ceiling < cap ? ` It is below the weekly cap (${pct(cap)}), so this is the limit that stops the run.` : '';
  return base + left + note;
}

/** The dollar cap in words: the papers it pays for, and which limit a week reaches first. */
export function costText(usd: number, cap: number, est: Estimates): string {
  if (usd === 0) return `No dollar cap: the ${pct(cap)} share alone limits each week.`;
  const head = `At most ${money(usd)} a week at list prices: about ${plural(about(usd / est.usd_per_paper), 'paper')}, at ${money(est.usd_per_paper)} a paper (${est.usd_basis}).`;
  if (cap === 0) return head;
  const share = about(cap * est.usd_per_point);
  const which =
    usd < cap * est.usd_per_point
      ? ` The ${pct(cap)} share comes to about ${money(share)}, so this cap is reached first.`
      : ` The ${pct(cap)} share, about ${money(share)}, is reached first.`;
  return `${head}${which} Whichever limit a week reaches first stops the run.`;
}

/** The wiki's use this week in words, against its caps. */
export function weekText(week: WeekUse, cap: number, usdCap: number): string {
  if (week.runs === 0) return `No run yet this week (since ${timeOf(week.since)}): the full ${pct(cap)} is there for the next one.`;
  const runs = `${plural(week.runs, 'run')} since ${timeOf(week.since)}${week.includes_running ? ', one still going,' : ''}`;
  const dollars = usdCap ? ` and ${money(week.cost_usd)} of the ${money(usdCap)} dollar cap` : ` (${money(week.cost_usd)} at list prices)`;
  return `This week, ${runs} used ${points(week.points_used)} of the ${pct(cap)} cap${dollars}, and ingested ${plural(week.papers_ingested, 'paper')}. ${points(week.points_left)} left.`;
}

/** How often the weekly run also searches for new sources, in words. */
export function everyText(weeks: number): string {
  const how =
    weeks === 1 ? 'Every weekly run' : `Every ${weeks} weeks${weeks === 2 ? ' (every other week)' : weeks === 4 ? ' (about once a month)' : ''}, the weekly run`;
  return `${how} also searches for new sources: the scope's OpenAlex queries, citation snowballing from included papers, and screening of what they find.`;
}

/** When the last search was and when the next one comes. `nextOn` and `nextRunDay` are days (YYYY-MM-DD). */
export function nextSearchText(lastRun: string, nextOn: string, nextRunDay: string): string {
  const when = nextOn === nextRunDay ? `at the next run (${dayOf(nextOn)})` : `with the run of ${dayOf(nextOn)}`;
  return lastRun ? `Last search ${dayOf(lastRun)}; the next one is ${when}.` : `No search recorded yet: the next one is ${when}.`;
}

// ------------------------------------------------------------------------------------------------ days and times
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

function dateOf(day: string): Date {
  const [y = 1970, m = 1, d = 1] = day.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

export function addDays(day: string, n: number): string {
  const t = dateOf(day);
  t.setUTCDate(t.getUTCDate() + n);
  return t.toISOString().slice(0, 10);
}

/** A day with its weekday: "Sun 2026-11-29". */
export function dayOf(day: string): string {
  return `${DAYS[dateOf(day).getUTCDay()]} ${day}`;
}

/** Whether a run on `day` also searches: as the service decides it, `slackDays` early so a late run does not push the search back a week. */
export function dueOn(lastRun: string, everyWeeks: number, slackDays: number, day: string): boolean {
  return !lastRun || day >= addDays(lastRun, everyWeeks * 7 - slackDays);
}

/** The day of the next run that searches, counting the weekly runs from the next one. */
export function nextDiscovery(lastRun: string, everyWeeks: number, slackDays: number, nextRunDay: string): string {
  let day = nextRunDay;
  for (let i = 0; i < 60 && !dueOn(lastRun, everyWeeks, slackDays, day); i++) day = addDays(day, 7);
  return day;
}

const two = (n: number): string => String(n).padStart(2, '0');

/** A recorded time: ISO 8601, "2026-12-27 07:12:00" by the local clock, or a day alone, which is that day here too. */
function momentOf(when: string): Date | null {
  const t = new Date(/^\d{4}-\d{2}-\d{2}$/.test(when) ? `${when}T00:00` : when.replace(' ', 'T'));
  return Number.isNaN(t.getTime()) ? null : t;
}

/** The day of a recorded time as people say it: "Dec 27", with the year when it is not this one. */
export function dateText(when: string, now = new Date()): string {
  const t = momentOf(when);
  return t?.toLocaleDateString('en-US', { month: 'short', day: 'numeric', ...(t.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }) }) ?? '';
}

/** A time from ISO 8601, as this computer's clock shows it: "Sun 2026-11-29, 06:00". */
export function timeOf(iso: string): string {
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return iso;
  return `${DAYS[t.getDay()]} ${t.getFullYear()}-${two(t.getMonth() + 1)}-${two(t.getDate())}, ${two(t.getHours())}:${two(t.getMinutes())}`;
}

/** How far ahead a time is: "in 20 minutes", "in 5 hours", "in 6 days"; "now" once it has come. */
export function fromNow(iso: string, now: Date): string {
  const ms = new Date(iso).getTime() - now.getTime();
  if (Number.isNaN(ms)) return '';
  const minutes = Math.round(ms / 60_000);
  if (minutes <= 0) return 'now';
  if (minutes < 60) return `in ${plural(minutes, 'minute')}`;
  const hours = Math.round(minutes / 60);
  return hours < 36 ? `in ${plural(hours, 'hour')}` : `in ${plural(Math.round(hours / 24), 'day')}`;
}

export function duration(minutes: number): string {
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ''}`;
}

// ------------------------------------------------------------------------------------------------ runs
export type Tone = '' | 'ok' | 'warn' | 'bad' | 'accent';

export function stateBadge(run: Pick<RunRecord, 'state' | 'stale'>): { label: string; tone: Tone } {
  if (run.stale) return { label: 'no word since it started', tone: 'warn' };
  switch (run.state) {
    case 'done':
      return { label: 'done', tone: 'ok' };
    case 'running':
      return { label: 'running', tone: 'accent' };
    case 'stopped':
      return { label: 'stopped', tone: 'warn' };
    case 'failed':
      return { label: 'failed', tone: 'bad' };
    default:
      return { label: run.state || 'unknown', tone: '' };
  }
}

export function num(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** The weekly use a run saw: "2% → 47%"; one end alone when the other was not recorded. */
export function useText(run: RunRecord): string {
  const before = num(run.allowance_before);
  const after = num(run.allowance_after);
  if (before !== null && after !== null) return `${pct(before)} → ${pct(after)}`;
  if (after !== null) return `→ ${pct(after)}`;
  return before !== null ? `${pct(before)} →` : '';
}

const KNOWN = new Set([
  'started', 'ended', 'state', 'allowance_before', 'allowance_after', 'cost_usd', 'papers_ingested', 'papers_excluded',
  'pages_created', 'pages_split', 'flagged', 'discovery_ran', 'stopped_on', 'question', 'digest', 'next_run', 'steps',
  'points_used', 'minutes', 'stale', 'by',
]);

/** Page names a run recorded under one of its list fields; anything that is not a name is left out. */
export function pagesOf(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((p): p is string => typeof p === 'string' && p.trim() !== '') : [];
}

/** The items a run's reviewer flagged, in words: "12 claims, 3 general findings"; empty when there are none. */
export function flaggedText(flagged: unknown): string {
  if (typeof flagged === 'number') return flagged > 0 ? plural(flagged, 'flagged item') : '';
  if (!flagged || typeof flagged !== 'object') return '';
  return Object.entries(flagged as Record<string, unknown>)
    .filter((entry): entry is [string, number] => typeof entry[1] === 'number' && entry[1] > 0)
    .map(([kind, n]) => {
      const words = kind.replace(/_/g, ' ');
      return `${n.toLocaleString('en-US')} ${n === 1 ? words.replace(/s$/, '') : words}`;
    })
    .join(', ');
}

/** What a run did, as counts: "3 papers · 2 new pages"; '' when it recorded none. */
export function runText(run: Pick<RunRecord, 'papers_ingested' | 'pages_created'>): string {
  const papers = num(run.papers_ingested);
  const pages = pagesOf(run.pages_created).length;
  return [papers === null ? '' : plural(papers, 'paper'), pages ? plural(pages, 'new page') : ''].filter(Boolean).join(' · ');
}

/** What a run asks the user, as a list (it may record one question or several); empty when it asks nothing. */
export function questionsOf(run: Pick<RunRecord, 'question'>): string[] {
  const asked = Array.isArray(run.question) ? run.question : run.question ? [run.question] : [];
  return asked.filter((q) => typeof q === 'string' && q.trim() !== '');
}

/** Fields a run recorded that the tab has no place for, so that nothing it wrote is hidden. */
export function otherFields(run: RunRecord): [string, string][] {
  return Object.entries(run)
    .filter(([key, value]) => !KNOWN.has(key) && value !== null && value !== undefined && value !== '')
    .map(([key, value]) => [key, typeof value === 'string' ? value : JSON.stringify(value)]);
}

// ------------------------------------------------------------------------------------------------ the ingest queue
/** A queued paper's state as a badge, with what it means for the user. */
export function queueState(item: Pick<QueueItem, 'state' | 'batch' | 'why'>): { label: string; tone: Tone; about: string } {
  const batch = item.batch ? ` (batch ${item.batch})` : '';
  switch (item.state) {
    case 'queued':
      return { label: 'queued', tone: 'accent', about: 'The next weekly run takes it first, before the papers chosen by priority.' };
    case 'selected':
      return { label: 'being ingested', tone: 'accent', about: `In the batch being ingested${batch}.` };
    case 'ingested':
      return { label: 'ingested', tone: 'ok', about: `In the wiki${batch}.` };
    case 'excluded':
      return { label: 'out of scope', tone: 'warn', about: `The full-text reader found it out of scope${batch}${item.why ? `: ${item.why}` : ''}.` };
    case 'no-fulltext':
      return {
        label: 'no full text yet',
        tone: 'warn',
        about: 'PubMed Central has no full text of it, and the ingest reads that XML; it waits for the PDF parser. You can still read it at the publisher.',
      };
    default:
      return { label: item.state || 'unknown', tone: '', about: item.why };
  }
}

/** Where a work stands in the queue: its entry, or undefined when it is not queued. */
export function queuedOf(items: QueueItem[] | undefined, id: string): QueueItem | undefined {
  return items?.find((item) => item.openalex === id);
}

/** A path inside the wiki folder, with the folder's own separator. */
export function inWiki(root: string, relative: string): string {
  const sep = root.includes('\\') ? '\\' : '/';
  return `${root.replace(/[\\/]+$/, '')}${sep}${relative.replace(/^[\\/]+/, '').replace(/[\\/]/g, sep)}`;
}
