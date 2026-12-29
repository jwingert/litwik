import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Estimates, QueueItem, RunRecord, RunsSettings } from '../runsApi';
import type { Ended } from '../updatesApi';
import {
  about,
  activityOf,
  addDays,
  allOf,
  capText,
  ceilingText,
  changesOf,
  costText,
  dateText,
  dayOf,
  dueOn,
  duration,
  everyText,
  flaggedText,
  formErrors,
  formOf,
  fromNow,
  inWiki,
  money,
  nextDiscovery,
  nextSearchText,
  nextText,
  otherFields,
  pagesOf,
  parseNumber,
  pct,
  queuedOf,
  queueState,
  questionsOf,
  readingParts,
  scheduleChanges,
  scheduleProblem,
  settingsMissing,
  shareText,
  stateBadge,
  timeOf,
  useText,
  weekText,
  whenText,
  whyText,
} from './runs';

const saved: RunsSettings = {
  runs: { weekly_cap_percent: 50, total_ceiling_percent: 90, weekly_cost_cap_usd: 0, paused: false, queue_requested: 0, queue_requested_from: '' },
  discovery: { every_weeks: 4, last_run: '' },
  schedule: { library: true, library_weeks: 1, library_day: 'sunday', library_time: '07:00', pages_weeks: 1, pages_day: 'sunday', pages_time: '07:00', pages_cap_usd: 100 },
};

const starting: Estimates = {
  points_per_paper: 0.35,
  points_measured: false,
  points_basis: "litwik's starting estimate",
  usd_per_paper: 5,
  usd_measured: false,
  usd_basis: "litwik's starting estimate",
  usd_per_point: 14.29,
  usd_per_point_measured: false,
};

const run = (more: Partial<RunRecord>): RunRecord => ({ state: 'done', points_used: null, minutes: null, stale: false, ...more });

describe('the settings form', () => {
  it('starts from the saved settings and sends nothing until something changes', () => {
    const form = formOf(saved);
    expect(form).toEqual({ weekly_cap_percent: '50', total_ceiling_percent: '90', weekly_cost_cap_usd: '0', paused: false, every_weeks: '4' });
    expect(changesOf(saved, form)).toEqual({});
    expect(formErrors(form)).toEqual({});
  });
  it('sends only what changed, as numbers and true or false', () => {
    const form = { ...formOf(saved), weekly_cap_percent: ' 40 ', paused: true, every_weeks: '2' };
    expect(changesOf(saved, form)).toEqual({ runs: { weekly_cap_percent: 40, paused: true }, discovery: { every_weeks: 2 } });
    expect(changesOf(saved, { ...formOf(saved), weekly_cost_cap_usd: '250.50' })).toEqual({ runs: { weekly_cost_cap_usd: 250.5 } });
    expect(changesOf(saved, { ...formOf(saved), weekly_cap_percent: '50.0' })).toEqual({});
  });
  it('reads only plain numbers of 0 or more', () => {
    expect(parseNumber('50')).toBe(50);
    expect(parseNumber(' .5 ')).toBe(0.5);
    expect(parseNumber('')).toBeNull();
    expect(parseNumber('-1')).toBeNull();
    expect(parseNumber('1e3')).toBeNull();
    expect(parseNumber('fifty')).toBeNull();
  });
  it('marks a percentage outside 0-100, a negative or huge dollar cap, and weeks that are not whole or under 1', () => {
    const errors = formErrors({ weekly_cap_percent: '101', total_ceiling_percent: '', weekly_cost_cap_usd: '-5', paused: false, every_weeks: '1.5' });
    expect(Object.keys(errors).sort()).toEqual(['every_weeks', 'total_ceiling_percent', 'weekly_cap_percent', 'weekly_cost_cap_usd']);
    expect(errors.weekly_cap_percent).toBe('A percentage from 0 to 100.');
    expect(formErrors({ ...formOf(saved), weekly_cost_cap_usd: '100001' }).weekly_cost_cap_usd).toBe('Dollars from 0 to 100,000; 0 for no dollar cap.');
    expect(formErrors({ ...formOf(saved), every_weeks: '0' }).every_weeks).toBe('A whole number of weeks from 1 to 52.');
    expect(formErrors({ ...formOf(saved), every_weeks: '53' }).every_weeks).toBeDefined();
    expect(formErrors({ ...formOf(saved), weekly_cap_percent: '0', total_ceiling_percent: '100', weekly_cost_cap_usd: '0', every_weeks: '52' })).toEqual({});
  });
  it('can send every setting, to write the ones wiki.toml does not hold yet', () => {
    expect(allOf(formOf(saved))).toEqual({
      runs: { paused: false, weekly_cap_percent: 50, total_ceiling_percent: 90, weekly_cost_cap_usd: 0 },
      discovery: { every_weeks: 4 },
    });
    const runs = ['weekly_cap_percent', 'total_ceiling_percent', 'weekly_cost_cap_usd', 'paused'];
    const schedule = Object.keys(saved.schedule);
    expect(settingsMissing({ runs: [], discovery: [], schedule: [] })).toBe(true);
    expect(settingsMissing({ runs, discovery: ['last_run'], schedule })).toBe(true);
    expect(settingsMissing({ runs, discovery: ['every_weeks'], schedule: [] })).toBe(true); // a file without [schedule]
    expect(settingsMissing({ runs, discovery: ['every_weeks'], schedule })).toBe(false);
  });
  it("takes the limits from the service's spec when it gives them", () => {
    const spec = { runs: { weekly_cap_percent: { kind: 'percent' as const, default: 50, min: 10, max: 60, about: '' } }, discovery: {}, schedule: {} };
    expect(formErrors({ ...formOf(saved), weekly_cap_percent: '70' }, spec).weekly_cap_percent).toBe('A percentage from 10 to 60.');
  });
});

describe('the explanations', () => {
  it('says how many papers the weekly cap pays for', () => {
    expect(capText(50, starting)).toContain('Up to 50% of each week');
    expect(capText(50, starting)).toContain('about 140 papers a week, at 0.35% of the allowance a paper');
    expect(capText(30, starting)).toContain('about 85 papers');
    expect(capText(0, starting)).toContain('stops before its first step');
    expect(capText(50, { ...starting, points_per_paper: 0.28, points_basis: 'measured: the last 2 runs, 100 papers' })).toContain(
      'about 180 papers a week, at 0.28% of the allowance a paper with linking and integration (measured: the last 2 runs, 100 papers)',
    );
  });
  it('says what the ceiling leaves free, and when it is the limit that stops the run', () => {
    expect(ceilingText(90, 50)).toContain('past 90%, so the runs leave the last 10% to your other work.');
    expect(ceilingText(90, 50)).not.toContain('below');
    expect(ceilingText(40, 50)).toContain('It is below the weekly cap (50%), so this is the limit that stops the run.');
    expect(ceilingText(100, 50)).toContain('nothing is kept back');
  });
  it('says what a dollar cap pays for and which limit a week reaches first', () => {
    expect(costText(0, 50, starting)).toBe('No dollar cap: the 50% share alone limits each week.');
    const low = costText(300, 50, starting);
    expect(low).toContain('At most $300 a week at list prices: about 60 papers, at $5 a paper');
    expect(low).toContain('The 50% share comes to about $710, so this cap is reached first.');
    expect(costText(2000, 50, starting)).toContain('The 50% share, about $710, is reached first.');
    expect(costText(612.4, 0, starting)).toBe("At most $612.40 a week at list prices: about 120 papers, at $5 a paper (litwik's starting estimate).");
  });
  it('says how often new sources are searched for', () => {
    expect(everyText(1)).toMatch(/^Every weekly run also searches/);
    expect(everyText(4)).toMatch(/^Every 4 weeks \(about once a month\), the weekly run also searches/);
    expect(everyText(2)).toContain('(every other week)');
    expect(everyText(3)).toMatch(/^Every 3 weeks, the weekly run/);
  });
  it('rounds counts as they are said', () => {
    expect(about(50 / 0.35)).toBe(140);
    expect(about(30 / 0.35)).toBe(85);
    expect(about(14.3)).toBe(14);
    expect(about(145)).toBe(150);
  });
  it('writes amounts plainly', () => {
    expect(money(300)).toBe('$300');
    expect(money(612.4)).toBe('$612.40');
    expect(money(12500)).toBe('$12,500');
    expect(pct(37.5)).toBe('37.5%');
    expect(pct(50)).toBe('50%');
  });
});

describe('when the next search for new sources comes', () => {
  it('counts days across months and years', () => {
    expect(addDays('2026-11-29', 28)).toBe('2026-12-27');
    expect(addDays('2026-12-27', 7)).toBe('2027-01-03');
    expect(dayOf('2026-11-29')).toBe('Sun 2026-11-29');
  });
  it('is the next run when none is recorded', () => {
    expect(nextDiscovery('', 4, 3, '2026-11-29')).toBe('2026-11-29');
  });
  it('is the run four weeks after the last search, as the service decides it', () => {
    expect(nextDiscovery('2026-11-29', 4, 3, '2026-12-06')).toBe('2026-12-27');
    expect(nextDiscovery('2026-11-30', 4, 3, '2026-12-06')).toBe('2026-12-27'); // a search a day late does not push the next one back a week
    expect(dueOn('2026-11-30', 4, 3, '2026-12-25')).toBe(true);
    expect(dueOn('2026-11-30', 4, 3, '2026-12-24')).toBe(false);
    expect(nextDiscovery('2026-11-29', 1, 3, '2026-12-06')).toBe('2026-12-06');
  });
  it('says it in words', () => {
    expect(nextSearchText('', '2026-11-29', '2026-11-29')).toBe('No search recorded yet: the next one is at the next run (Sun 2026-11-29).');
    expect(nextSearchText('2026-11-29', '2026-12-27', '2026-12-06')).toBe('Last search Sun 2026-11-29; the next one is with the run of Sun 2026-12-27.');
  });
});

describe('times and runs', () => {
  it("shows a time on this computer's clock, and how far ahead it is", () => {
    const six = new Date(2026, 10, 29, 6, 0);
    expect(timeOf(six.toISOString())).toBe('Sun 2026-11-29, 06:00');
    expect(timeOf('not a time')).toBe('not a time');
    expect(fromNow(six.toISOString(), new Date(2026, 10, 23, 6, 0))).toBe('in 6 days');
    expect(fromNow(six.toISOString(), new Date(2026, 10, 29, 1, 0))).toBe('in 5 hours');
    expect(fromNow(six.toISOString(), new Date(2026, 10, 29, 5, 40))).toBe('in 20 minutes');
    expect(fromNow(six.toISOString(), new Date(2026, 10, 29, 7, 0))).toBe('now');
    expect(duration(45)).toBe('45 min');
    expect(duration(192)).toBe('3 h 12 min');
    expect(duration(120)).toBe('2 h');
  });
  it('gives each state its colour, and a run that went quiet a warning', () => {
    expect(stateBadge(run({ state: 'done' }))).toEqual({ label: 'done', tone: 'ok' });
    expect(stateBadge(run({ state: 'stopped' })).tone).toBe('warn');
    expect(stateBadge(run({ state: 'failed' })).tone).toBe('bad');
    expect(stateBadge(run({ state: 'running' })).tone).toBe('accent');
    expect(stateBadge(run({ state: 'running', stale: true }))).toEqual({ label: 'no word since it started', tone: 'warn' });
    expect(stateBadge(run({ state: 'paused' }))).toEqual({ label: 'paused', tone: '' });
  });
  it('shows the weekly use a run saw, and whatever else it recorded', () => {
    expect(useText(run({ allowance_before: 2, allowance_after: 47 }))).toBe('2% → 47%');
    expect(useText(run({ allowance_after: 47 }))).toBe('→ 47%');
    expect(useText(run({}))).toBe('');
    expect(flaggedText({ claims: 12, general_findings: 3 })).toBe('12 claims, 3 general findings');
    expect(flaggedText({ claims: 1, general_findings: 0 })).toBe('1 claim');
    expect(flaggedText(4)).toBe('4 flagged items');
    expect(flaggedText(0)).toBe('');
    expect(flaggedText('many')).toBe('');
    expect(pagesOf(['stimulus-specific-adaptation', 7, ''])).toEqual(['stimulus-specific-adaptation']);
    expect(pagesOf('not a list')).toEqual([]);
    expect(questionsOf(run({ question: 'Split auditory-cortex-arousal?' }))).toEqual(['Split auditory-cortex-arousal?']);
    expect(questionsOf(run({ question: ['One?', ' ', 'Two?'] }))).toEqual(['One?', 'Two?']);
    expect(questionsOf(run({}))).toEqual([]);
    expect(otherFields(run({ started: 'x', cost_usd: 3, question: 'Asked?', batch: 'batch3', notes: '', retries: { ingest: 2 } }))).toEqual([
      ['batch', 'batch3'],
      ['retries', '{"ingest":2}'],
    ]);
  });
  it("says what the wiki's runs have used this week, against the caps", () => {
    const since = new Date(2026, 10, 22, 6, 0).toISOString();
    const week = { since, runs: 0, points_used: 0, cost_usd: 0, papers_ingested: 0, includes_running: false, points_left: 50, usd_left: null };
    expect(weekText(week, 50, 0)).toBe('No run yet this week (since Sun 2026-11-22, 06:00): the full 50% is there for the next one.');
    expect(weekText({ ...week, runs: 1, points_used: 14, cost_usd: 200, papers_ingested: 40, points_left: 36 }, 50, 0)).toBe(
      'This week, 1 run since Sun 2026-11-22, 06:00 used 14 points of the 50% cap ($200 at list prices), and ingested 40 papers. 36 points left.',
    );
    expect(weekText({ ...week, runs: 2, includes_running: true, points_used: 7, papers_ingested: 1, points_left: 3, usd_left: 500 }, 10, 500)).toBe(
      'This week, 2 runs since Sun 2026-11-22, 06:00, one still going, used 7 points of the 10% cap and $0 of the $500 dollar cap, and ingested 1 paper. 3 points left.',
    );
  });
  it('says where a queued paper stands, plainly', () => {
    expect(queueState({ state: 'queued', batch: '', why: '' })).toMatchObject({ label: 'queued', tone: 'accent' });
    expect(queueState({ state: 'ingested', batch: '4', why: 'smith-2020-arousal' })).toEqual({ label: 'ingested', tone: 'ok', about: 'In the wiki (batch 4).' });
    expect(queueState({ state: 'excluded', batch: '4', why: 'no state variable' }).about).toBe('The full-text reader found it out of scope (batch 4): no state variable.');
    expect(queueState({ state: 'no-fulltext', batch: '', why: '' }).about).toContain('waits for the PDF parser');
    const items = [{ openalex: 'W1' }, { openalex: 'DOI:10.1101/x' }] as QueueItem[];
    expect(queuedOf(items, 'DOI:10.1101/x')).toBe(items[1]);
    expect(queuedOf(items, 'W9')).toBeUndefined();
    expect(queuedOf(undefined, 'W1')).toBeUndefined();
  });
  it("puts a digest's path inside the wiki folder", () => {
    expect(inWiki('G:\\My Drive\\AC_wiki', 'discovery/digest-2026-11-29.md')).toBe('G:\\My Drive\\AC_wiki\\discovery\\digest-2026-11-29.md');
    expect(inWiki('/home/me/wiki/', 'discovery/d.md')).toBe('/home/me/wiki/discovery/d.md');
  });
});

describe("litwik's own schedules", () => {
  afterEach(() => vi.unstubAllEnvs());

  it('whenText: the interval, the day and the time', () => {
    expect(whenText(1, 'sunday', '07:00')).toBe('Every Sunday, 7 am');
    expect(whenText(2, 'sunday', '07:00')).toBe('Every 2 weeks, Sunday, 7 am');
    expect(whenText(2, 'friday', '13:30')).toBe('Every 2 weeks, Friday, 1:30 pm');
    expect(whenText(1, 'monday', '00:00')).toBe('Every Monday, 12 am');
    expect(whenText(1, 'monday', '12:05')).toBe('Every Monday, 12:05 pm');
  });

  it("nextText: the next start in the browser's time zone, nothing when off", () => {
    vi.stubEnv('TZ', 'America/Los_Angeles');
    const next = '2027-01-03T07:00:00-08:00';
    expect(nextText({ on: true, next, why: '' })).toBe('Next Sun, Jan 3');
    expect(nextText({ on: false, next, why: 'paused' })).toBe('');
    expect(nextText({ on: true, next: null, why: 'no searches in its scope' })).toBe('');
    expect(nextText(undefined)).toBe('');
  });

  it('whyText: why it does not start, or how its latest start failed; no reason that no longer holds', () => {
    const next = '2027-01-17T07:00:00-08:00';
    const why = (text: string, at: string | null = next, outside = '', on = true): string => whyText({ on, next: at, why: text, outside });
    for (const passed of ['switched off', 'paused', 'no searches in its scope', 'no knowledge base yet', 'stopped']) expect(why(passed)).toBe('');
    expect(why('no searches in its scope', null)).toBe('no searches in its scope');
    expect(why('no knowledge base yet', null)).toBe('no knowledge base yet');
    expect(why('OSError: the disk is full')).toBe('OSError: the disk is full');
    expect(why('outside run on 2027-01-02', next, '2027-01-02')).toBe('');
    expect(why('outside run on 2027-01-02')).toBe('');
    expect(why('paused', null, '', false)).toBe('');
    expect(whyText(undefined)).toBe('');
  });

  it('scheduleProblem: an empty time, no weeks and a day that is none', () => {
    const form = { weeks: '1', day: 'sunday', time: '07:00' };
    expect(scheduleProblem(form)).toBe('');
    for (const wrong of [{ time: '' }, { weeks: '0' }, { day: 'x' }]) expect(scheduleProblem({ ...form, ...wrong })).not.toBe('');
  });

  it('scheduleChanges: only what changed', () => {
    const form = { weeks: '1', day: 'sunday', time: '07:00' };
    expect(scheduleChanges('library', { ...form, day: 'friday' }, saved.schedule)).toEqual({ schedule: { library_day: 'friday' } });
    expect(scheduleChanges('pages', { ...form, weeks: '4', time: '09:00' }, saved.schedule)).toEqual({ schedule: { pages_weeks: 4, pages_time: '09:00' } });
    expect(scheduleChanges('library', form, saved.schedule)).toEqual({});
  });

  it('readingParts: the four parts of a pages run, the one in hand lit', () => {
    expect(readingParts('Writing pages').map((s) => s.state)).toEqual(['done', 'done', 'now', 'todo']);
    expect(readingParts('').map((s) => s.state)).toEqual(['now', 'todo', 'todo', 'todo']); // started, and no stage yet
  });

  it('dateText: a day as people say it, with its year when that is another one', () => {
    const now = new Date(2026, 11, 28);
    expect(dateText('2026-12-27 07:12:00', now)).toBe('Dec 27');
    expect(dateText('2026-12-20', now)).toBe('Dec 20'); // a day alone is that day in every time zone
    expect(dateText('2025-12-27 07:12:00', now)).toBe('Dec 27, 2025');
    expect(dateText('', now)).toBe('');
  });

  it('shareText: a share in whole percent, and one that is there but small', () => {
    expect([0, 0.002, 0.054, 1].map(shareText)).toEqual(['0%', '<1%', '5%', '100%']);
  });
});

describe('the activity', () => {
  const update = (id: string, ended: string): Ended => {
    const none = { candidates: 0, in_scope: 0, searchable: 0, pages: 0 };
    return { id, ended, state: 'done', moved: none, now: none, lines: [] };
  };
  const local = (day: number, hour: number): string => new Date(2026, 11, day, hour).toISOString();

  it('activityOf: updates and runs together, newest first', () => {
    const got = activityOf([update('b', '2026-12-27 07:12:00'), update('a', '2026-12-20 07:12:00')], [run({ started: local(20, 9), ended: local(20, 11) })]);
    expect(got.map((a) => (a.kind === 'library' ? a.update.id : 'run'))).toEqual(['b', 'run', 'a']);
  });

  it('activityOf: a run without an end stands by its start', () => {
    const got = activityOf([update('b', '2026-12-27 07:12:00'), update('a', '2026-12-20 07:12:00')], [run({ state: 'running', started: local(27, 9) }), run({ started: local(1, 9), ended: local(23, 9) })]);
    expect(got.map((a) => (a.kind === 'library' ? a.update.id : a.run.state))).toEqual(['running', 'b', 'done', 'a']);
  });
});
