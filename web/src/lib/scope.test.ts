import { describe, expect, it } from 'vitest';

import type { BuilderState } from '../builderApi';
import {
  addQuestion,
  addTag,
  cutOf,
  cutSaid,
  filtersSaid,
  hasCitationFilter,
  hasSearch,
  queriesToSave,
  queryName,
  questionsSaid,
  removeOption,
  removeTag,
  renameOption,
  scopeChanges,
  scopeDraft,
  scopeProblem,
  screenQuestion,
  sourcesSaid,
  tagGroups,
  tagsOf,
  withCut,
} from './scope';

const state = (): Pick<BuilderState, 'scope' | 'facets'> => ({
  scope: {
    path: '',
    exists: true,
    topic: 'How sleep consolidates memory',
    brief: 'How sleep consolidates memory. For a review; rodents and humans.',
    rules: 'IN SCOPE: sleep and memory. OUT OF SCOPE: clinical sleep medicine.',
    limits: {},
    sources: [
      { id: 'openalex', label: 'OpenAlex', syntax: '', note: '', queries: {} },
      { id: 'pubmed', label: 'PubMed', syntax: '', note: '', queries: { replay: 'hippocampal replay[tiab]', spindles: 'sleep spindles memory' } },
    ],
    changelog: {},
  },
  facets: {
    path: '',
    exists: true,
    version: 'v1',
    changes: '',
    questions: {
      holistic_in_scope: { type: 'noul', instructions: 'Is the paper about sleep and memory?', criteria: { true: 'yes', false: 'no' }, answered: 40 },
      species: { type: 'choice', instructions: 'Which species is recorded from?', criteria: { mouse: 'Mice', human: 'People' }, answered: 12 },
      awake: { type: 'noul', instructions: 'Are the recordings made in awake animals?', criteria: { true: 'Awake', false: 'Not' }, answered: 12 },
    },
    sets: { screen: ['holistic_in_scope'], tags: ['species', 'awake'] },
    tag_map: { 'species/mouse': ['species=mouse'], 'species/human': ['species=human'], 'prep/awake': ['awake'] },
    thresholds: {},
    groups: ['species', 'prep'],
  },
});

describe('the scope as Build edits it', () => {
  const saved = scopeDraft(state(), { tags: ['species/mouse'], ties: 3 });

  it('is read from what is saved: one box for the purpose, each source with its searches, the questions, the filters', () => {
    expect(saved.prompt).toBe('How sleep consolidates memory. For a review; rodents and humans.');
    expect(saved.queries).toEqual({ openalex: [], pubmed: [{ name: 'replay', query: 'hippocampal replay[tiab]' }, { name: 'spindles', query: 'sleep spindles memory' }] });
    expect(screenQuestion(saved.facets)).toBe('holistic_in_scope');
    expect(cutOf(saved.facets)).toBe(0.5); // a wiki that sets no cut of its own takes a paper in at 0.5
    expect(saved.coreTags).toEqual(['species/mouse']);
    expect(saved.ties).toBe(3);
    expect(scopeDraft(state(), undefined).ties).toBe(0); // a service older than the app does not say: the filter shows as off
  });

  it('says which parts differ from what is saved, and nothing for a tidied space or an empty row', () => {
    expect(scopeChanges(saved, saved).any).toBe(false);
    expect(scopeChanges(saved, { ...saved, prompt: `${saved.prompt}  ` }).any).toBe(false);
    expect(scopeChanges(saved, { ...saved, queries: { ...saved.queries, openalex: [{ name: '', query: '  ' }] } }).any).toBe(false);
    expect(scopeChanges(saved, { ...saved, rules: 'IN SCOPE: sleep.' })).toMatchObject({ rules: true, prompt: false, searches: false, facets: false, filter: false, any: true });
    expect(scopeChanges(saved, { ...saved, queries: { ...saved.queries, openalex: [{ name: '', query: 'sleep AND memory' }] } }).searches).toBe(true);
    expect(scopeChanges(saved, { ...saved, facets: withCut(saved.facets, 0.3) })).toMatchObject({ facets: true, filter: false });
    expect(scopeChanges(saved, { ...saved, ties: 8 }).filter).toBe(true);
    expect(scopeChanges(saved, { ...saved, coreTags: ['prep/awake'] }).filter).toBe(true);
  });

  it('says what moving the cut would do: more in below the saved number, some out above it', () => {
    const counted = { counted: true, at: { '0.3': 120, '0.5': 40 }, taken_in: { at: { '0.5': 0, '0.7': 1250 } } };
    expect(cutSaid(counted, 0.5, 0.5)).toBe('');
    expect(cutSaid(counted, 0.3, 0.5)).toBe('+120 in scope');
    expect(cutSaid(counted, 0.7, 0.5)).toBe('−1,250 in scope');
    expect(cutSaid(counted, 0.6, 0.5)).toBe(''); // not counted at that stop
    expect(cutSaid({ counted: true, at: { '0.3': 120 } }, 0.7, 0.5)).toBe(''); // a service that does not count what would leave
    expect(cutSaid({ counted: false }, 0.3, 0.5)).toBe('');
    expect(cutSaid(undefined, 0.3, 0.5)).toBe('');
  });

  it('names a new search from its own words, and keeps the names there are', () => {
    expect(queryName('"sleep spindles" AND memory[tiab]', [])).toBe('sleep-spindles-memory');
    expect(queryName('sleep AND memory', ['sleep-memory'])).toBe('sleep-memory-2');
    expect(queryName('***', [])).toBe('search');
    const out = queriesToSave({ pubmed: [{ name: 'replay', query: ' hippocampal   replay[tiab] ' }, { name: '', query: 'sleep AND memory' }, { name: '', query: ' ' }], openalex: [] });
    expect(out).toEqual({ pubmed: { replay: 'hippocampal replay[tiab]', 'sleep-memory': 'sleep AND memory' }, openalex: {} }); // an emptied source is sent empty, so that its searches are removed
  });

  it('says the first thing that is wrong, or nothing', () => {
    expect(scopeProblem(saved)).toBe('');
    expect(scopeProblem({ ...saved, prompt: 'Sleep' })).toBe('Say in a sentence what the wiki is about.');
    expect(scopeProblem({ ...saved, rules: ' ' })).toBe('Say what is in and what is out.');
    expect(scopeProblem({ ...saved, ties: 4, coreTags: [] })).toBe('The citation filter needs its core tags.');
    expect(scopeProblem({ ...saved, ties: 0, coreTags: [] })).toBe('');
    // a built wiki with no purpose on file: its cut can be moved; an emptied purpose is still a problem
    const bare = { ...saved, prompt: '' };
    expect(scopeProblem({ ...bare, facets: withCut(bare.facets, 0.3) }, bare)).toBe('');
    expect(scopeProblem({ ...saved, prompt: '' }, saved)).toBe('Say in a sentence what the wiki is about.');
    const unworded = addQuestion(saved.facets, 'noul').facets;
    expect(scopeProblem({ ...saved, facets: unworded })).toContain('needs its wording');
  });

  it('puts each part in a few words', () => {
    expect(sourcesSaid(state().scope.sources, saved.queries)).toBe('PubMed 2');
    expect(sourcesSaid(state().scope.sources, { openalex: [], pubmed: [] })).toBe('none yet');
    expect(questionsSaid(saved.facets)).toBe('3 tags · 3 questions');
    expect(filtersSaid(saved)).toBe('screening 0.50 · citation filter 3');
    expect(filtersSaid({ ...saved, ties: 0, facets: withCut(saved.facets, 0.3) })).toBe('screening 0.30 · citation filter off');
    expect(filtersSaid({ ...saved, ties: 0 }, false)).toBe('screening 0.50'); // a wiki with no citation filter is not told of one
    expect(tagGroups(['species/mouse', 'prep/awake', 'species/human'])).toEqual([
      ['species', ['species/mouse', 'species/human']],
      ['prep', ['prep/awake']],
    ]);
  });

  it('shows the citation filter only on a wiki whose scope file holds one', () => {
    const none = { on: false, core: '', tags: [], ties: 0, questions: 0, words: false, keep: 0 };
    expect(hasCitationFilter(undefined)).toBe(false); // not read yet, or a service that does not say
    expect(hasCitationFilter(none)).toBe(false); // a new wiki: narrowed by what its scope says
    expect(hasCitationFilter({ ...none, on: true, ties: 8, tags: ['area/a1'] })).toBe(true);
    expect(hasCitationFilter({ ...none, core: 'the auditory system', tags: ['area/a1'] })).toBe(true); // turned off, its definition kept
    expect(hasCitationFilter({ ...none, keep: 2 })).toBe(true); // papers kept by hand are part of one
  });
});

describe('questions and the tags their answers assign', () => {
  const facets = scopeDraft(state(), undefined).facets;

  it('reads which tags a yes, or one option, assigns', () => {
    expect(tagsOf(facets, 'awake')).toEqual(['prep/awake']);
    expect(tagsOf(facets, 'species', 'mouse')).toEqual(['species/mouse']);
    expect(tagsOf(facets, 'holistic_in_scope')).toEqual([]);
  });

  it('assigns a tag and takes one away; a tag nothing assigns is dropped', () => {
    const more = addTag(facets, 'prep/behaving', 'awake');
    expect(tagsOf(more, 'awake')).toEqual(['prep/awake', 'prep/behaving']);
    expect(addTag(more, 'prep/behaving', 'awake')).toBe(more); // twice is once
    const less = removeTag(more, 'prep/awake', 'awake');
    expect('prep/awake' in less.tag_map).toBe(false);
    expect(tagsOf(less, 'awake')).toEqual(['prep/behaving']);
  });

  it('adds a question to the ones asked for tags, under a name that is free', () => {
    const one = addQuestion(facets, 'choice');
    expect(one.name).toBe('new_question');
    expect(one.facets.sets.tags).toEqual(['species', 'awake', 'new_question']);
    expect(Object.keys(one.facets.questions.new_question?.criteria ?? {})).toEqual(['option_one', 'option_two']);
    expect(addQuestion(one.facets, 'noul').name).toBe('new_question_2');
  });

  it('renames and removes an option of a choice with the tags that hang on it', () => {
    const renamed = renameOption(facets, 'species', 'human', 'people');
    expect(Object.keys(renamed.questions.species?.criteria ?? {})).toEqual(['mouse', 'people']);
    expect(renamed.tag_map['species/human']).toEqual(['species=people']);
    expect(renameOption(facets, 'species', 'human', 'mouse')).toBe(facets); // two options cannot share a name
    const removed = removeOption(facets, 'species', 'human');
    expect(Object.keys(removed.questions.species?.criteria ?? {})).toEqual(['mouse']);
    expect('species/human' in removed.tag_map).toBe(false);
  });
});

describe('a setup written by hand', () => {
  it('can be built once a search is written', () => {
    expect(hasSearch({})).toBe(false);
    expect(hasSearch({ pubmed: [{ name: '', query: '  ' }], openalex: [] })).toBe(false);
    expect(hasSearch({ pubmed: [], openalex: [{ name: 'wm', query: '"auditory working memory"' }] })).toBe(true);
  });
});
