import { describe, expect, it } from 'vitest';

import { answersRequest, changeRequest, changesSetup, draftProgress, lastTurn, SETUP_DRAFT, SETUP_REQUESTS } from './build';
import type { AskedQuestion } from '../agentApi';
import { answerQuestion, applyEvent, type Block, questionAnswers, toolSummary, viewContext } from './chat';

describe('setting a wiki up with the chat', () => {
  it('offers requests for each Build tab, each saying to show the proposal before saving', () => {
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

  it('tells the agent that Build is open, at which tab, and how the setup is read and changed', () => {
    const scope = viewContext('/mgb/build', '?tab=scope');
    expect(scope).toContain('Build open, at Scope and sources');
    expect(scope).toContain('setup_status');
    expect(scope).toContain('save_scope');
    expect(scope).toContain('when it may not, give what you propose in your answer');
    expect(viewContext('/mgb/build', '?tab=questions')).toContain('Tags and questions');
    expect(viewContext('/mgb/build', '?tab=advanced&open=questions')).toContain('Tags and questions');
    expect(viewContext('/mgb/build', '?tab=pipeline')).toContain('one button updates the wiki'); // the Pipeline tab is the Updates page now
    expect(viewContext('/mgb/build', '')).toContain('Updates (one button'); // Build opens at Updates
    expect(viewContext('/mgb/build', '?tab=wikis')).toBe(''); // the list of wikis is not one wiki's setup
    expect(viewContext('/mgb/build', '?tab=models')).toBe('');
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

describe('the start page: a wiki drafted in one run', () => {
  it('asks for the whole setup at once, with nothing asked of the person', () => {
    expect(SETUP_DRAFT).toContain('This is a setup run');
    expect(SETUP_DRAFT).toContain('without asking me anything');
    expect(SETUP_DRAFT).toContain('Try every one');
    expect(SETUP_DRAFT).toContain('start_summary');
    expect(SETUP_DRAFT).toContain('at most three choices');
    expect(SETUP_DRAFT).not.toContain('probe');
  });

  it('turns the answers that differ from the defaults into one request, and a wanted change into another', () => {
    const asked = answersRequest([
      { question: 'Should reviews be in scope?', answer: 'No, primary papers only' },
      { question: 'Which years?', answer: 'From 2000 on' },
    ]);
    expect(asked).toContain('"Should reviews be in scope?": No, primary papers only; "Which years?": From 2000 on.');
    expect(asked).toContain('start_summary again');
    expect(asked).toContain('Ask nothing');
    expect(changeRequest('  Leave out studies of birds. ')).toContain('without asking: Leave out studies of birds. Then call start_summary again');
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
