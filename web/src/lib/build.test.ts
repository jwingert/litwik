import { describe, expect, it } from 'vitest';

import type { Facets, Settings } from '../builderApi';
import { answersLost, draftOf, facetsProblem, QUERY_NAME, removeQuestion, renameQuestion, reworded, settingsChanges, slug, TAG_NAME, tagSources, WIKI_NAME } from './build';

const facets: Facets = {
  path: 'config/facets.json',
  exists: true,
  version: 'v2-2026-11-21',
  changes: '',
  questions: {
    in_scope: { type: 'noul', instructions: 'Is the paper in scope for this wiki?', criteria: { true: 'It is.', false: 'It is not.' }, answered: 120 },
    sleep_recorded: { type: 'noul', instructions: 'Does the study record sleep?', criteria: { true: 'Recorded.', false: 'Not recorded.' }, answered: 40 },
    species: { type: 'choice', instructions: 'Which species does it use?', criteria: { human: 'Humans', rodent: 'Rats or mice' }, answered: 0 },
  },
  sets: { screen: ['in_scope'], tags: ['sleep_recorded', 'species'] },
  tag_map: { 'method/polysomnography': ['sleep_recorded'], 'species/human': ['species=human'] },
  thresholds: { sleep_recorded: 0.6 },
  groups: ['method', 'species'],
};

describe('names', () => {
  it('makes a short name from a title', () => {
    expect(slug('Sleep and memory (2026)')).toBe('sleep-and-memory-2026');
    expect(slug('  Café  crème ')).toBe('cafe-creme');
    expect(slug('Sleep recorded?', '_')).toBe('sleep_recorded');
  });
  it('knows what a wiki, a search and a tag may be called', () => {
    expect(WIKI_NAME.test('sleep-memory')).toBe(true);
    expect(WIKI_NAME.test('Sleep')).toBe(false);
    expect(QUERY_NAME.test('ac-movement-state')).toBe(true);
    expect(QUERY_NAME.test('bad name')).toBe(false);
    expect(TAG_NAME.test('method/fmri')).toBe(true);
    expect(TAG_NAME.test('fmri')).toBe(false);
  });
});

describe('the questions being edited', () => {
  it('starts as a copy that can be changed without touching what was loaded', () => {
    const draft = draftOf(facets);
    (draft.questions.species as { criteria: Record<string, string> }).criteria.bat = 'Bats';
    draft.sets.tags?.push('in_scope');
    expect(Object.keys(facets.questions.species?.criteria ?? {})).toEqual(['human', 'rodent']);
    expect(facets.sets.tags).toEqual(['sleep_recorded', 'species']);
    expect('answered' in (draft.questions.in_scope ?? {})).toBe(false);
  });
  it('sees a rewording, and not a change of spacing', () => {
    const saved = facets.questions.sleep_recorded;
    expect(reworded(saved, { type: 'noul', instructions: 'Does the study  record sleep? ', criteria: { true: 'Recorded.', false: 'Not recorded.' } })).toBe(false);
    expect(reworded(saved, { type: 'noul', instructions: 'Does the study record sleep with EEG?', criteria: { true: 'Recorded.', false: 'Not recorded.' } })).toBe(true);
    expect(reworded(saved, { type: 'noul', instructions: 'Does the study record sleep?', criteria: { true: 'Recorded and staged.', false: 'Not recorded.' } })).toBe(true);
    expect(reworded(undefined, { type: 'noul', instructions: 'New?', criteria: {} })).toBe(false);
  });
  it('counts the stored answers a save would stop using', () => {
    const draft = draftOf(facets);
    expect(answersLost(facets, draft)).toEqual({ questions: [], answers: 0 });
    (draft.questions.in_scope as { instructions: string }).instructions = 'Is the paper within the scope rules?';
    expect(answersLost(facets, removeQuestion(draft, 'sleep_recorded'))).toEqual({ questions: ['in_scope', 'sleep_recorded'], answers: 160 });
  });
  it('renames a question everywhere it is used, and counts that as asking again', () => {
    const renamed = renameQuestion(draftOf(facets), 'sleep_recorded', 'psg');
    expect(Object.keys(renamed.questions)).toEqual(['in_scope', 'psg', 'species']);
    expect(renamed.sets.tags).toEqual(['psg', 'species']);
    expect(renamed.tag_map['method/polysomnography']).toEqual(['psg']);
    expect(renamed.thresholds).toEqual({ psg: 0.6 });
    expect(answersLost(facets, renamed)).toEqual({ questions: ['sleep_recorded'], answers: 40 });
    expect(renameQuestion(draftOf(facets), 'species', 'in_scope')).toEqual(draftOf(facets));
    const choice = renameQuestion(draftOf(facets), 'species', 'animal');
    expect(choice.tag_map['species/human']).toEqual(['animal=human']);
  });
  it('removes a question with the sets, tags and cut that point at it', () => {
    const left = removeQuestion(draftOf(facets), 'sleep_recorded');
    expect(left.sets.tags).toEqual(['species']);
    expect(left.tag_map).toEqual({ 'species/human': ['species=human'] });
    expect(left.thresholds).toEqual({});
  });
  it('lists what a tag can be set by', () => {
    expect(tagSources(facets.questions).map((s) => s.value)).toEqual(['in_scope', 'sleep_recorded', 'species=human', 'species=rodent']);
  });
  it('names the first thing that stops a save', () => {
    const draft = draftOf(facets);
    expect(facetsProblem(draft)).toBe('');
    expect(facetsProblem({ ...draft, questions: { ...draft.questions, empty: { type: 'noul', instructions: '', criteria: { true: 'a', false: 'b' } } } })).toContain('needs its wording');
    expect(facetsProblem({ ...draft, questions: { ...draft.questions, half: { type: 'noul', instructions: 'Is this a full question?', criteria: { true: 'yes', false: '' } } } })).toContain('counts as yes');
    expect(facetsProblem({ ...draft, questions: { ...draft.questions, one: { type: 'choice', instructions: 'Which one is it then?', criteria: { only: 'one' } } } })).toContain('two options');
    expect(facetsProblem({ ...draft, tag_map: { ...draft.tag_map, 'No Group': [] } })).toContain('group/name');
    expect(facetsProblem({ ...draft, questions: { 'Bad-Name': draft.questions.in_scope as never } })).toContain('lowercase');
  });
});

describe('settings', () => {
  const saved = {
    title: 'Sleep',
    documents_dir: 'C:/Docs/litwik/sleep',
    models: { embed: 'org/embed', rerank: 'org/rerank' },
    seats: { decision: { provider: 'typesafe', model: 'jev-1.14.0' }, reading: { agent: 'claude' }, chat: { agent: 'claude' } },
  } as Settings;
  const same = { title: 'Sleep', embed: 'org/embed', rerank: 'org/rerank', documents_dir: 'C:/Docs/litwik/sleep', seats: saved.seats };
  it('sends nothing when nothing changed', () => {
    expect(settingsChanges(saved, same)).toEqual({});
  });
  it('sends only what changed', () => {
    expect(settingsChanges(saved, { ...same, title: ' Sleep and memory ', rerank: 'org/other' })).toEqual({ title: 'Sleep and memory', rerank: 'org/other' });
    expect(settingsChanges(saved, { ...same, documents_dir: '' })).toEqual({ documents_dir: '' });
    expect(
      settingsChanges(saved, { ...same, seats: { ...saved.seats, decision: { provider: 'openai-compatible', model: 'some/model', agent: 'openrouter' }, chat: { agent: 'ollama' } } }),
    ).toEqual({ seats: { decision: { provider: 'openai-compatible', model: 'some/model', agent: 'openrouter' }, chat: { agent: 'ollama' } } });
  });
});
