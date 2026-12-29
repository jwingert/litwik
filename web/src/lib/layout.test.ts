import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { WikiInfo } from '../api';
import type { Ended, Need, PagesSchedule, Progress } from '../updatesApi';
import type { DraftProgress } from './build';
import { barParts, barState, builtNumbers, chatMoves, chosenPath, databaseStats, draftPart, fraction, hasStarted, homeOf, movedText, navItems, needLink, needsFor, needText, pagesText, promptOf, promptParts, promptProblem, sentence, signed, stretchLabel, stretches, updatedText } from './layout';

const wiki = (over: Partial<Pick<WikiInfo, 'started' | 'has_wiki'>> & { candidates?: number }): Pick<WikiInfo, 'started' | 'works' | 'has_wiki'> => ({
  works: { included: 0, ingested: 0, with_embedding: 0, candidates: over.candidates ?? 0 },
  ...('started' in over ? { started: over.started as boolean } : {}),
  ...('has_wiki' in over ? { has_wiki: over.has_wiki as boolean } : {}),
});

/** A whole wiki as the service lists it, for the helpers that take one. */
const info = (over: Partial<WikiInfo> = {}): WikiInfo => ({
  name: 'w', title: 'W', folder: '', database: true, embed_model: '', rerank_model: '', mcp: '', documents_dir: '',
  works: { included: 0, ingested: 0, with_embedding: 0, candidates: 0 },
  ...over,
});

describe('the navigation', () => {
  it('shows Manage and Wiki only once a build has started', () => {
    expect(navItems(wiki({ started: false }))).toEqual(['library', 'write', 'agents', 'servers', 'build']);
    expect(navItems(wiki({ started: true }))).toEqual(['library', 'manage', 'wiki', 'write', 'agents', 'servers', 'build']);
    expect(navItems(undefined)).toEqual(['library', 'write', 'agents', 'servers', 'build']);
  });

  it('shows no Wiki for a wiki that builds no pages', () => {
    expect(navItems(wiki({ started: true, has_wiki: false }))).toEqual(['library', 'manage', 'write', 'agents', 'servers', 'build']);
  });

  it('navItems remote wiki', () => {
    expect(navItems({ ...wiki({ started: true }), remote: true })).toEqual(['library', 'manage', 'wiki', 'write', 'agents', 'servers']);
  });

  it('navItems remote search-only', () => {
    expect(navItems({ ...wiki({ has_wiki: false }), remote: true })).toEqual(['library', 'write', 'agents', 'servers']);
  });

  it('navItems remote search-only, built: Manage without Wiki', () => {
    expect(navItems({ ...wiki({ started: true, has_wiki: false }), remote: true })).toEqual(['library', 'manage', 'write', 'agents', 'servers']);
  });

  it('navItems: Manage in a local, a remote and a search-only wiki, Database in none', () => {
    for (const w of [wiki({ started: true }), { ...wiki({ started: true }), remote: true }, wiki({ started: true, has_wiki: false })]) {
      expect(navItems(w)).toContain('manage');
      expect(navItems(w)).not.toContain('database');
    }
  });

  it('databaseStats: the four numbers, narrowing, with Library links on all but Found', () => {
    const stages = { scope: 10, fulltext: 0, search: 18, wiki: 12 };
    const built = info({ name: 'lab-ac', works: { included: 40, ingested: 11, with_embedding: 0, candidates: 900, stages }, papers: 30, passages: 5000 });
    expect(databaseStats(built).map((s) => [s.label, s.value, s.to])).toEqual([
      ['Found', 900, undefined],
      ['In scope', 40, '/lab-ac/library'],
      ['Searchable', 30, '/lab-ac/library?stage=search'],
      ['In the wiki', 12, '/lab-ac/library?stage=wiki'],
    ]);
    expect(databaseStats(info()).map((s) => s.value)).toEqual([0, 0, 0, 0]); // a wiki without papers yet
    expect(databaseStats({ ...built, has_wiki: false }).map((s) => s.label)).toEqual(['Found', 'In scope', 'Searchable']); // no pages, so nothing is in them
  });

  it('barParts: the shares of what is in scope, never past it', () => {
    const works = { included: 40, ingested: 10, with_embedding: 0, candidates: 900 };
    expect(barParts(info({ works, papers: 30 }))).toEqual({ searchable: 0.75, wiki: 0.25 });
    expect(barParts(info({ works, papers: 90, has_wiki: false }))).toEqual({ searchable: 1, wiki: null });
    expect(barParts(info({ works: { ...works, included: 0 }, papers: 30 }))).toEqual({ searchable: 0, wiki: 0 });
  });

  it('navItems local unchanged', () => {
    expect(navItems(wiki({ started: true }))).toEqual(['library', 'manage', 'wiki', 'write', 'agents', 'servers', 'build']);
  });

  it('chatMoves local to local', () => {
    expect(chatMoves(info({ started: true }), info({ started: false }))).toBe('switch');
  });

  it('chatMoves local to remote', () => {
    expect(chatMoves(info(), info({ remote: true }))).toBe('new');
  });

  it('chatMoves remote to remote', () => {
    expect(chatMoves(info({ started: true, remote: true }), info({ has_wiki: false, remote: true }))).toBe('new');
  });

  it('reads a service that does not say whether a build has started by its candidates', () => {
    expect(hasStarted(wiki({ candidates: 12 }))).toBe(true);
    expect(hasStarted(wiki({ candidates: 0 }))).toBe(false);
    expect(hasStarted(wiki({ started: true, candidates: 0 }))).toBe(true); // Build was pressed: nothing is found yet
  });

  it('opens a wiki on its Library, or on Build while nothing is built', () => {
    expect(homeOf(wiki({ started: true }))).toBe('library');
    expect(homeOf(wiki({ started: false }))).toBe('build');
  });
});

describe('what the wiki is about, in one box', () => {
  it('takes the first sentence as the topic and the whole text as the brief', () => {
    const parts = promptParts('How sleep stages and replay consolidate memories.  For a review; rodents and humans.\nNo clinical sleep medicine.');
    expect(parts.topic).toBe('How sleep stages and replay consolidate memories');
    expect(parts.brief).toBe('How sleep stages and replay consolidate memories. For a review; rodents and humans. No clinical sleep medicine.');
  });

  it('has no brief when one sentence is all there is', () => {
    expect(promptParts('How sleep stages and replay consolidate memories.')).toEqual({ topic: 'How sleep stages and replay consolidate memories', brief: '' });
    expect(promptParts('  Sleep and memory in rodents  ')).toEqual({ topic: 'Sleep and memory in rodents', brief: '' });
  });

  it('does not end the topic at an abbreviation or an initial', () => {
    expect(promptParts('How sleep stages (e.g. REM) shape memory in mice. Rodents only.').topic).toBe('How sleep stages (e.g. REM) shape memory in mice');
    expect(promptParts('Work by A. Smith et al. on sleep and replay. From 2000 on.').topic).toBe('Work by A. Smith et al. on sleep and replay');
  });

  it('asks for a sentence when there is too little to go on', () => {
    expect(promptProblem('Sleep')).not.toBe('');
    expect(promptProblem('')).not.toBe('');
    expect(promptProblem('Sleep and memory in rodents')).toBe('');
  });

  it('shows what is saved as one text, and gives it back unchanged', () => {
    expect(promptOf('How sleep consolidates memory', '')).toBe('How sleep consolidates memory');
    expect(promptOf('How sleep consolidates memory', 'For a review. Rodents and humans.')).toBe('How sleep consolidates memory. For a review. Rodents and humans.');
    const whole = 'How sleep consolidates memory. For a review. Rodents and humans.';
    const parts = promptParts(whole);
    expect(promptOf(parts.topic, parts.brief)).toBe(whole); // what was typed comes back as it was saved
  });
});

const progress = (done: Record<string, number>): Progress => ({
  done: Object.values(done).reduce((a, b) => a + b, 0),
  total: 23,
  lines: [
    { id: 'find', title: 'Find new papers', done: done.find ?? 0, total: 6 },
    { id: 'screen', title: 'Screen them', done: done.screen ?? 0, total: 8 },
    { id: 'search', title: 'Make them searchable', done: done.search ?? 0, total: 6 },
    { id: 'check', title: 'Check the result', done: done.check ?? 0, total: 3 },
  ],
  line: '',
  label: '',
  rebuild: false,
});

describe('the bar', () => {
  const none: DraftProgress = { read: false, rules: false, tried: 0, searches: false, tags: false, summary: false, failed: '' };

  it('moves through the draft by its saved parts, and by the searches tried in between', () => {
    expect(draftPart(none, false)).toBe(0);
    expect(draftPart({ ...none, read: true, rules: true }, false)).toBeCloseTo(0.4);
    const trying = draftPart({ ...none, read: true, rules: true, tried: 6 }, false);
    expect(trying).toBeGreaterThan(0.4);
    expect(trying).toBeLessThan(0.6);
    expect(draftPart({ ...none, read: true, rules: true, tried: 9, searches: true, tags: true, summary: true }, false)).toBeLessThan(1); // not done until the setup is ready
    expect(draftPart(none, true)).toBe(1);
  });

  it('has a stretch for the draft and one for each line of the update, and names them shortly', () => {
    const list = stretches(progress({}), 0.4, true);
    expect(list.map((s) => s.label)).toEqual(['Draft', 'Find', 'Screen', 'Index', 'Check']);
    expect(list.map((s) => s.state)).toEqual(['now', 'todo', 'todo', 'todo', 'todo']);
    expect(stretches(progress({}), null, false).map((s) => s.id)).toEqual(['find', 'screen', 'search', 'check']); // a refresh drafts nothing
  });

  it('marks the first unfinished stretch as the one in hand, only while something runs', () => {
    const running = stretches(progress({ find: 6, screen: 2 }), 1, true);
    expect(running.map((s) => s.state)).toEqual(['done', 'done', 'now', 'todo', 'todo']);
    expect(stretches(progress({ find: 6, screen: 2 }), 1, false).map((s) => s.state)).toEqual(['done', 'done', 'todo', 'todo', 'todo']);
  });

  it('follows the step in hand, and gives a rebuild a stretch of its own', () => {
    const rebuilding: Progress = { ...progress({}), lines: [{ id: 'rebuild', title: 'Rebuild', done: 1, total: 2 }, ...progress({}).lines], line: 'rebuild' };
    const list = stretches(rebuilding, null, true);
    expect(list.map((s) => s.label)).toEqual(['Rebuild', 'Find', 'Screen', 'Index', 'Check']);
    expect(list[0]).toMatchObject({ state: 'now', part: 0.5 });
    // a step of a later line that runs while an earlier one has entries left (a resumed update) is the one lit
    const later = stretches({ ...progress({ find: 5, screen: 8 }), line: 'search' }, null, true);
    expect(later.map((s) => s.state)).toEqual(['todo', 'done', 'now', 'todo']);
  });

  it('is full when every entry is done, and when the wiki was built before its updates were recorded', () => {
    expect(fraction(stretches(progress({ find: 6, screen: 8, search: 6, check: 3 }), 1, false))).toBe(1);
    expect(fraction(stretches(progress({}), 1, false, true))).toBe(1);
    expect(fraction(stretches(progress({}), 0, false))).toBe(0);
    const half = fraction(stretches(progress({ find: 6, screen: 4 }), 1, true));
    expect(half).toBeGreaterThan(0.4);
    expect(half).toBeLessThan(0.6);
  });

  it('takes its state from the update', () => {
    expect(barState(true, { state: 'running' })).toBe('running');
    expect(barState(false, null)).toBe('idle');
    expect(barState(false, null, true)).toBe('done');
    expect(barState(false, { state: 'done' })).toBe('done');
    expect(barState(false, { state: 'failed' })).toBe('failed');
    expect(barState(false, { state: 'stopped' })).toBe('stopped');
    expect(barState(false, { state: 'interrupted' })).toBe('stopped');
  });
});

describe('what was built, and what an update moved', () => {
  it('reads the few counts from the lines of an update', () => {
    const lines = [
      { id: 'find', numbers: [{ label: 'candidates', value: 1240 }] },
      { id: 'screen', numbers: [{ label: 'in scope', value: 312 }] },
      { id: 'search', numbers: [{ label: 'searchable papers', value: 180 }] },
      { id: 'wiki', numbers: [{ label: 'with a source page', value: 12 }] },
    ];
    expect(builtNumbers(lines, true)).toEqual([
      { label: 'found', value: 1240 },
      { label: 'in scope', value: 312 },
      { label: 'searchable', value: 180 },
      { label: 'pages', value: 12 },
    ]);
    expect(builtNumbers(lines, false).map((n) => n.label)).toEqual(['found', 'in scope', 'searchable']);
    expect(builtNumbers([], false).every((n) => n.value === 0)).toBe(true);
  });

  it('says what an update moved as a few counts', () => {
    const moved = (m: Partial<Ended['moved']>): Pick<Ended, 'moved'> => ({ moved: { candidates: 0, in_scope: 0, searchable: 0, pages: 0, ...m } });
    expect(movedText(moved({ candidates: 900, in_scope: 312, searchable: 180 }))).toBe('+312 in scope · +180 searchable');
    expect(movedText(moved({ candidates: 40 }))).toBe('+40 found');
    expect(movedText(moved({}))).toBe('no change');
    expect(signed(1240)).toBe('+1,240');
    expect(signed(-4)).toBe('−4');
  });
});

describe('the lines that link to Manage', () => {
  beforeEach(() => void vi.useFakeTimers({ now: new Date('2026-12-28T12:00:00') })); // (a day of another year is shown with its year)
  afterEach(() => void vi.useRealTimers());

  it('updatedText: the day of an update, and what it moved in scope', () => {
    const ended = (in_scope: number): Ended => ({
      id: 'u', ended: '2026-12-27 07:12:00', state: 'done', lines: [],
      moved: { candidates: 40, in_scope, searchable: 0, pages: 0 }, now: { candidates: 0, in_scope: 0, searchable: 0, pages: 0 },
    });
    expect(updatedText(ended(9))).toBe('Updated Dec 27 · 9 new');
    expect(updatedText(ended(0))).toBe('Updated Dec 27');
    expect(updatedText(ended(-4))).toBe('Updated Dec 27');
    expect(updatedText(undefined)).toBe('');
  });

  it('pagesText: one state of page reading', () => {
    const plan = (over: Partial<PagesSchedule> = {}): PagesSchedule => ({ on: true, next: '2027-01-03T12:00:00', why: '', outside: '', job: '', stage: '', spent_usd: 0, ...over });
    expect(pagesText(plan({ job: 'j', on: false }))).toBe('Reading');
    expect(pagesText(plan({ on: false, next: null, outside: '2026-12-27' }))).toBe('Paused');
    expect(pagesText(plan())).toBe('Next Sun, Jan 3');
    expect(pagesText(plan({ outside: '2026-12-27' }))).toBe('Outside run Dec 27');
    expect(pagesText(undefined)).toBe('');
  });
});

describe('a failure in words', () => {
  it('names a failure by its stretch of the bar and says the reason as a sentence', () => {
    expect(stretchLabel('screen')).toBe('Screen');
    expect(stretchLabel('search')).toBe('Index');
    expect(stretchLabel('rebuild')).toBe('Rebuild');
    expect(sentence('a service asked for fewer requests: try again in a few minutes')).toBe('A service asked for fewer requests: try again in a few minutes.');
    expect(sentence('It failed.')).toBe('It failed.');
    expect(sentence('  ')).toBe('');
  });
});

describe('what needs the person', () => {
  const need = (over: Partial<Need>): Need => ({ id: 'decision', kind: 'key', text: '', to: 'agents', ...over });

  it('leaves the PDFs to the pages that list them, on Build', () => {
    const all = [need({}), need({ id: 'pdfs', kind: 'pdfs', to: 'library' }), need({ id: 'money', kind: 'money', to: 'limit' }), need({ id: 'sign-in', kind: 'sign-in' })];
    expect(needsFor(all).map((n) => n.id)).toEqual(['decision', 'money', 'sign-in']);
  });

  it('links to another page only for what is settled there', () => {
    expect(needLink('mgb', { to: 'library', kind: 'pdfs' })).toEqual({ to: '/mgb/library?pdf=missing', label: 'Library' });
    expect(needLink('mgb', { to: 'agents', kind: 'sign-in' })).toEqual({ to: '/mgb/agents', label: 'Agents' });
    expect(needLink('mgb', { to: 'limit', kind: 'money' })).toBeNull(); // the limit is raised in place
    expect(needLink('mgb', { to: 'setup', kind: 'setup' })).toBeNull();
  });

  it('says each in a few words', () => {
    expect(needText({ id: 'openalex', kind: 'key', text: 'No OpenAlex key: each search stops at its first 200 hits. A key is free at openalex.org; paste it in under Setup.' })).toBe(
      'No OpenAlex key: searches stop at 200 hits',
    );
    expect(needText({ id: 'sign-in', kind: 'sign-in', text: 'The Claude Code on this computer is not signed in (Agents).' })).toBe(
      'The Claude Code on this computer is not signed in',
    );
    expect(needText({ id: 'money', kind: 'money', text: "The month's limit for services billed by use ($10.00) is reached: $10.02 spent in 2026-11. Nothing billed is sent until it is raised." })).toBe(
      "The month's limit for services billed by use ($10.00) is reached: $10.02 spent in 2026-11",
    );
    expect(needText({ id: 'pdfs', kind: 'pdfs', text: '12 papers of the wiki have no PDF on file, and only you can get them: the Library lists them (Missing PDFs), each one a click.' })).toBe('12 papers without a PDF');
  });
});

describe('the wiki drop-down', () => {
  it('keeps an open document when the chosen wiki is local', () => {
    expect(chosenPath('/ac/write/draft', 'mgb')).toBe('/mgb/write/draft');
    expect(chosenPath('/ac/write', 'mgb')).toBe('/mgb/write');
  });

  it('keeps an open document when the chosen wiki is a lab server wiki, since it has Write', () => {
    expect(chosenPath('/ac/write/draft', 'lab')).toBe('/lab/write/draft');
    expect(chosenPath('/ac/write', 'lab')).toBe('/lab/write');
    expect(chosenPath('/ac/agents', 'lab')).toBe('/lab/agents');
  });
});
