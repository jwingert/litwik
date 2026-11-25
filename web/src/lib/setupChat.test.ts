import { describe, expect, it } from 'vitest';

import { changesSetup, draftProgress, lastTurn, SETUP_DRAFT, SETUP_REQUESTS } from './build';
import type { AskedQuestion } from '../agentApi';
import { answerQuestion, applyEvent, type Block, questionAnswers, toolSummary, viewContext } from './chat';

describe('setting a wiki up with the chat', () => {
  it('has requests about the scope and the questions, each saying to show the proposal before saving', () => {
    expect(SETUP_REQUESTS.scope.map((r) => r.id)).toEqual(['rules', 'searches']);
    expect(SETUP_REQUESTS.questions.map((r) => r.id)).toEqual(['tags', 'verdict']);
    for (const request of [...SETUP_REQUESTS.scope, ...SETUP_REQUESTS.questions.slice(0, 1)]) expect(request.prompt).toContain('before you save anything');
    expect(SETUP_REQUESTS.scope.find((r) => r.id === 'searches')?.prompt).toContain('try_search');
  });

  it('knows which tools change the setup, whichever agent names them', () => {
    expect(changesSetup('save_scope')).toBe(true);
    expect(changesSetup('mcp__litwik-setup__save_questions')).toBe(true);
    expect(changesSetup('mcp__litwik-setup__save_checks')).toBe(true);
    expect(changesSetup('mcp__litwik-setup__start_summary')).toBe(true);
    expect(changesSetup('read_scope')).toBe(false);
    expect(changesSetup('try_search')).toBe(false);
    expect(changesSetup('mcp__litwik-docs__edit_document')).toBe(false);
  });

  it('tells the agent that Build or Database is open, and how the setup is read and changed', () => {
    const build = viewContext('/mgb/build', '');
    expect(build).toContain('Build open');
    expect(build).toContain('setup_status');
    expect(build).toContain('save_scope');
    expect(build).toContain('when it may not, give what you propose in your answer');
    expect(viewContext('/mgb/build', '?tab=scope')).toBe(build); // an address from before the tabs went still opens Build
    const database = viewContext('/mgb/database', '');
    expect(database).toContain('Database open');
    expect(database).toContain('read_questions');
  });

  it('shows a change by its reason when it has nothing shorter to show', () => {
    expect(toolSummary({ queries: { pubmed: { a: 'x' } }, note: 'Feedback studies were missing.' })).toBe('Feedback studies were missing.');
    expect(toolSummary({ source: 'pubmed', query: '"medial geniculate"[tiab]' })).toBe('"medial geniculate"[tiab]');
  });
});

describe("the agent's questions to the person", () => {
  const questions: AskedQuestion[] = [
    { question: 'Which species should the wiki cover?', header: 'Species', multiSelect: true, options: [{ label: 'Rodents', description: 'Mice, rats' }, { label: 'Humans', description: 'EEG, fMRI' }] },
    { question: 'Should reviews be in scope?', header: 'Reviews', multiSelect: false, options: [{ label: 'Yes', description: '' }, { label: 'No', description: '' }] },
  ];

  it('become a block of the chat, which then holds the answers or says that none were given', () => {
    const asked = applyEvent([], { type: 'question', request_id: 'r1', questions });
    expect(asked).toEqual([{ kind: 'question', requestId: 'r1', questions }]);
    const answered = answerQuestion(asked, 'r1', { 'Should reviews be in scope?': 'Yes' });
    expect((answered[0] as Extract<Block, { kind: 'question' }>).answers).toEqual({ 'Should reviews be in scope?': 'Yes' });
    expect((answerQuestion(asked, 'r1', null)[0] as Extract<Block, { kind: 'question' }>).answers).toBeNull();
    expect(answerQuestion(asked, 'other', null)).toEqual(asked);
  });

  it('are ready to send once each has an option or the person\'s own words', () => {
    expect(questionAnswers(questions, {}, {})).toEqual({ answers: {}, ready: false });
    expect(questionAnswers(questions, { 'Which species should the wiki cover?': ['Rodents'] }, {}).ready).toBe(false);
    const both = questionAnswers(questions, { 'Which species should the wiki cover?': ['Rodents', 'Humans'], 'Should reviews be in scope?': ['No'] }, {});
    expect(both).toEqual({ answers: { 'Which species should the wiki cover?': ['Rodents', 'Humans'], 'Should reviews be in scope?': 'No' }, ready: true });
  });

  it('take the person\'s own words in place of one option, and beside several', () => {
    const typed = questionAnswers(
      questions,
      { 'Which species should the wiki cover?': ['Rodents'], 'Should reviews be in scope?': ['No'] },
      { 'Which species should the wiki cover?': ' ferrets too ', 'Should reviews be in scope?': 'Only reviews after 2015' },
    );
    expect(typed.answers).toEqual({ 'Which species should the wiki cover?': ['Rodents', 'ferrets too'], 'Should reviews be in scope?': 'Only reviews after 2015' });
    expect(typed.ready).toBe(true);
    expect(questionAnswers([], {}, {}).ready).toBe(false);
  });
});

describe('Build: a wiki drafted in one run', () => {
  it('asks for the whole setup at once, with nothing asked of the person', () => {
    expect(SETUP_DRAFT).toContain('This is a setup run');
    expect(SETUP_DRAFT).toContain('without asking me anything');
    expect(SETUP_DRAFT).toContain('Try every one');
    expect(SETUP_DRAFT).toContain('start_summary');
    expect(SETUP_DRAFT).toContain('at most three choices');
    expect(SETUP_DRAFT).not.toContain('probe');
  });

  it('reads how far a run has come from the tools it used', () => {
    const tool = (name: string, input: Record<string, unknown> = {}, ok: boolean | undefined = true): Block => ({ kind: 'tool', id: name, name, input, ...(ok === undefined ? {} : { ok }) });
    const run: Block[] = [
      { kind: 'user', text: 'an earlier message' },
      tool('mcp__litwik-setup__save_questions'),
      { kind: 'user', text: SETUP_DRAFT },
      tool('mcp__litwik-setup__setup_status'),
      tool('mcp__litwik-setup__save_scope', { rules: 'IN SCOPE: ...' }),
      tool('mcp__litwik-setup__try_search', { source: 'pubmed', query: 'a' }),
      tool('try_search', { source: 'openalex', query: 'b' }, false),
      tool('try_search', { source: 'openalex', query: 'c' }, undefined),
    ];
    expect(lastTurn(run)).toHaveLength(6);
    expect(draftProgress(lastTurn(run))).toEqual({ read: true, rules: true, tried: 3, searches: false, tags: false, summary: false, failed: '' });
    const done = [...run, tool('save_scope', { queries: { pubmed: { a: 'a' } } }), tool('save_questions'), tool('start_summary', {}, false), tool('start_summary')];
    expect(draftProgress(lastTurn(done))).toMatchObject({ searches: true, tags: true, summary: true, failed: '' });
    expect(draftProgress([...lastTurn(run), { kind: 'error', message: 'the agent stopped answering' }]).failed).toBe('the agent stopped answering');
    expect(draftProgress([])).toEqual({ read: false, rules: false, tried: 0, searches: false, tags: false, summary: false, failed: '' });
  });
});
