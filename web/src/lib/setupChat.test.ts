import { describe, expect, it } from 'vitest';

import { changesSetup, SETUP_REQUESTS, SETUP_START } from './build';
import { toolSummary, viewContext } from './chat';

describe('setting a wiki up with the chat', () => {
  it('offers requests for each Build tab, each saying to show the proposal before saving', () => {
    expect(SETUP_REQUESTS.scope.map((r) => r.id)).toEqual(['rules', 'probes', 'searches', 'all']);
    expect(SETUP_REQUESTS.questions.map((r) => r.id)).toEqual(['tags', 'verdict']);
    for (const request of [...SETUP_REQUESTS.scope, ...SETUP_REQUESTS.questions.slice(0, 1)]) expect(request.prompt).toContain('before you save anything');
    expect(SETUP_REQUESTS.scope.find((r) => r.id === 'searches')?.prompt).toContain('try_search');
    expect(SETUP_REQUESTS.scope.find((r) => r.id === 'all')?.prompt).toBe(SETUP_START);
    expect(SETUP_START).toContain('my account of its goal and coverage');
    expect(SETUP_START).toContain('Ask me what you need to know');
  });

  it('knows which tools change the setup, whichever agent names them', () => {
    expect(changesSetup('save_scope')).toBe(true);
    expect(changesSetup('mcp__litwik-setup__save_questions')).toBe(true);
    expect(changesSetup('mcp__litwik-setup__save_checks')).toBe(true);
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
    expect(viewContext('/mgb/build', '?tab=pipeline')).toContain('the user starts its steps');
    expect(viewContext('/mgb/build', '')).toBe(''); // the list of wikis is not one wiki's setup
    expect(viewContext('/mgb/build', '?tab=models')).toBe('');
  });

  it('shows a change by its reason when it has nothing shorter to show', () => {
    expect(toolSummary({ queries: { pubmed: { a: 'x' } }, note: 'Feedback studies were missing.' })).toBe('Feedback studies were missing.');
    expect(toolSummary({ source: 'pubmed', query: '"medial geniculate"[tiab]' })).toBe('"medial geniculate"[tiab]');
  });
});
