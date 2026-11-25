import { describe, expect, it } from 'vitest';

import type { Line, Schedule, Spend, UpdateStep } from '../updatesApi';
import {
  cutCounts,
  cutProblem,
  dollars,
  limitProblem,
  lineText,
  mainAction,
  monthName,
  needLink,
  runningStep,
  scheduleText,
  showSetup,
  spendText,
  stateBadge,
  tabOf,
  updateText,
  wantsYes,
} from './updates';

const step = (over: Partial<UpdateStep>): UpdateStep => ({
  line: 'find',
  step: 'query',
  label: "Run the sources' searches",
  state: 'done',
  why: '3 searches',
  said: 'query: 2 new records',
  log: 'x.log',
  started: '',
  ended: '',
  spend: null,
  ...over,
});

const line = (over: Partial<Line>): Line => ({ id: 'find', title: 'Find new papers', about: '', state: 'done', steps: [], summary: '', last: { when: '', summary: '' }, numbers: [], ...over });

const spend = (over: Partial<Spend>): Spend => ({
  monthly_limit_usd: 10,
  is_set: true,
  default: 10,
  month: '2026-11',
  spent_usd: 1.5,
  left_usd: 8.5,
  reached: false,
  calls: 40,
  this_wiki_usd: 1.5,
  by_wiki: { mgb: 1.5 },
  by_tool: {},
  unpriced_calls: 0,
  unpriced_tokens: 0,
  file: '',
  ledger: '',
  note: '',
  ...over,
});

describe('the tabs of Build', () => {
  it('opens at Updates, and reads the addresses of the tabs that were', () => {
    expect(tabOf(null)).toEqual({ tab: 'updates', open: null });
    expect(tabOf('pipeline').tab).toBe('updates'); // the Pipeline and Weekly run tabs are the Updates page
    expect(tabOf('runs').tab).toBe('updates');
    expect(tabOf('questions')).toEqual({ tab: 'advanced', open: 'questions' }); // Tags and questions, and Models, are under Advanced
    expect(tabOf('models')).toEqual({ tab: 'advanced', open: 'models' });
    expect(tabOf('advanced', 'models')).toEqual({ tab: 'advanced', open: 'models' });
    expect(tabOf('advanced', 'nonsense')).toEqual({ tab: 'advanced', open: null });
    expect(tabOf('scope').tab).toBe('scope');
    expect(tabOf('wikis').tab).toBe('wikis');
    expect(tabOf('prefilter').tab).toBe('updates');
  });

  it('shows Setup only when something is missing', () => {
    expect(showSetup(0, true, false)).toBe(false);
    expect(showSetup(1, true, false)).toBe(true);
    expect(showSetup(0, false, false)).toBe(true); // no OpenAlex key: searches stop at 200 hits
    expect(showSetup(0, true, true)).toBe(true); // an address that names it still opens it
  });
});

describe('what a line and a step say', () => {
  it('names each state in plain words', () => {
    expect(stateBadge('skipped')).toEqual({ label: 'nothing to do', tone: '' });
    expect(stateBadge('waiting')).toEqual({ label: 'waits for an agent', tone: 'accent' });
    expect(stateBadge('partial').label).toBe('part done: the limit');
    expect(stateBadge('failed').tone).toBe('bad');
    expect(stateBadge('never').label).toBe('not run yet');
  });

  it('shows what a line did, or, when it had nothing to do, what it last did', () => {
    expect(lineText(line({ summary: '2 new candidates (8 in all)' }))).toEqual({ text: '2 new candidates (8 in all)', when: '', old: false });
    expect(lineText(line({ state: 'skipped', last: { when: '2026-11-24 10:00:00', summary: '2 new candidates (8 in all)' } }))).toEqual({
      text: '2 new candidates (8 in all)',
      when: '2026-11-24 10:00:00',
      old: true,
    });
    expect(lineText(line({ state: 'never' })).text).toBe('Not run yet.');
    expect(lineText(line({ state: 'skipped' })).text).toBe('Nothing to do.');
    expect(lineText(line({ state: 'running', steps: [step({ state: 'running' })] })).text).toBe("Run the sources' searches: 3 searches");
    expect(runningStep([line({}), line({ id: 'screen', steps: [step({ step: 'embed', state: 'running' })] })])?.step).toBe('embed');
  });

  it('makes the one button Update now, Stop, or Try again', () => {
    expect(mainAction({ running: false, can_resume: false, update: null })).toEqual({ label: 'Update now', how: 'start' });
    expect(mainAction({ running: true, can_resume: false, update: null }).how).toBe('stop');
    const failed = { id: 'a', started: '', ended: '', state: 'failed' as const, resumed: '', search: false, failed: null };
    expect(mainAction({ running: false, can_resume: true, update: failed })).toEqual({ label: 'Try again', how: 'resume' });
    expect(mainAction({ running: false, can_resume: true, update: { ...failed, state: 'stopped' } }).label).toBe('Go on');
    expect(updateText(null)).toBe('No update has run yet.');
    expect(updateText({ ...failed, ended: '2026-11-24 10:00:00' })).toContain('stopped at a step that failed');
  });
});

describe('the limits', () => {
  it('says the month’s limit and what was spent', () => {
    expect(monthName('2026-11')).toBe('November 2026');
    expect(dollars(1.5)).toBe('$1.50');
    expect(spendText(spend({}))).toBe('Services billed by use: at most $10 a month. $1.50 spent in November 2026.');
    expect(spendText(spend({ by_wiki: { mgb: 1.5, ac: 2 }, spent_usd: 3.5 }))).toContain('$1.50 of it for this wiki');
    expect(spendText(spend({ monthly_limit_usd: 0 }))).toContain('nothing may be spent');
  });

  it('checks a limit as it is typed', () => {
    expect(limitProblem('10')).toBe('');
    expect(limitProblem('12.50')).toBe('');
    expect(limitProblem('0')).toBe('');
    expect(limitProblem('ten')).not.toBe('');
    expect(limitProblem('-5')).not.toBe('');
    expect(limitProblem('1.234')).not.toBe('');
    expect(limitProblem('200000')).toBe('At most $100,000.');
  });

  it('says when the wiki is next updated without you, and when it never is', () => {
    const now = new Date('2026-11-24T10:00:00');
    const none: Schedule = { scheduled: false, paused: false };
    expect(scheduleText(none, now)).toBe('This wiki has no scheduled run: it is updated when you press Update now.');
    const next = { at: '2026-11-29T07:00:00', source: 'schedule', schedule: 'Sundays at 07:00 local time', running: false, paused: false };
    expect(scheduleText({ scheduled: true, paused: false, next_run: next }, now)).toBe('Next scheduled run: Sun 2026-11-29, 07:00 (in 5 days).');
    expect(scheduleText({ scheduled: true, paused: true, next_run: next }, now)).toContain('paused');
    expect(scheduleText({ scheduled: true, paused: false, next_run: { ...next, running: true } }, now)).toContain('going on now');
  });

  it('sends each thing that needs you to where it is settled', () => {
    expect(needLink('mgb', { to: 'agents' })).toEqual({ to: '/mgb/agents', label: 'Agents' });
    expect(needLink('mgb', { to: 'models' })?.to).toBe('/mgb/build?tab=advanced&open=models');
    expect(needLink('mgb', { to: 'setup' })?.to).toBe('/mgb/build?tab=setup');
    expect(needLink('mgb', { to: 'library' })?.to).toBe('/mgb/library?pdf=missing');
    expect(needLink('mgb', { to: 'limit' })).toBeNull(); // the limit is raised in place, with one click
  });
});

describe('steps that want a yes first', () => {
  it('asks before a billed step and before one that rewrites a lot, not before a practice run', () => {
    expect(wantsYes({ paid: true, asks: '' })).toBe('billed');
    expect(wantsYes({ paid: true, asks: '' }, { backend: 'mock' })).toBe('');
    expect(wantsYes({ paid: false, asks: 'It rebuilds every paper.' })).toBe('rewrites');
    expect(wantsYes({ paid: false, asks: 'It rebuilds every paper.' }, { backend: 'mock' })).toBe('rewrites');
    expect(wantsYes({ paid: false, asks: '' })).toBe('');
    // a step that can run as a count only asks nothing when it only counts
    expect(wantsYes({ paid: false, asks: 'It decides every candidate.', dry: 'dry' }, {})).toBe('rewrites');
    expect(wantsYes({ paid: false, asks: 'It decides every candidate.', dry: 'dry' }, { dry: 'yes' })).toBe('');
  });
});

describe('the cut on the in-scope probability', () => {
  it('lists what each cut would take in, and marks the one chosen', () => {
    const at = { '0.3': 180, '0.5': 123, '0.4': 150 };
    expect(cutCounts(at, 0.5)).toEqual([
      { cut: '0.3', n: 180, chosen: false },
      { cut: '0.4', n: 150, chosen: false },
      { cut: '0.5', n: 123, chosen: true },
    ]);
    expect(cutCounts(undefined, 0.5)).toEqual([]);
  });

  it('checks the number as it is typed', () => {
    expect(cutProblem('0.5')).toBe('');
    expect(cutProblem('0.25')).toBe('');
    expect(cutProblem('')).not.toBe('');
    expect(cutProblem('1')).not.toBe('');
    expect(cutProblem('0')).not.toBe('');
    expect(cutProblem('half')).not.toBe('');
  });
});
