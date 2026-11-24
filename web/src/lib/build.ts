/* Pure helpers for the Build screens: names, the questions draft, and what a tag can be assigned from. */

import type { Facets, Question, Settings } from '../builderApi';

export const WIKI_NAME = /^[a-z][a-z0-9-]{1,30}$/;
export const QUESTION_NAME = /^[a-z][a-z0-9_]{0,60}$/;
export const QUERY_NAME = /^[a-z0-9][a-z0-9-]{0,60}$/;
export const TAG_NAME = /^[a-z][a-z0-9-]*\/[a-z0-9][a-z0-9-]*$/;

/** A short lowercase name from a title: "Sleep and memory (2026)" → "sleep-and-memory-2026". */
export function slug(text: string, joiner: '-' | '_' = '-'): string {
  return text
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, joiner)
    .replace(new RegExp(`^\\${joiner}+|\\${joiner}+$`, 'g'), '')
    .slice(0, 30);
}

/** The questions, sets, tags and cuts being edited: what a save sends. */
export interface FacetsDraft {
  questions: Record<string, Question>;
  sets: Record<string, string[]>;
  tag_map: Record<string, string[]>;
  thresholds: Record<string, number>;
}

export function draftOf(facets: Facets): FacetsDraft {
  const questions: Record<string, Question> = {};
  for (const [name, q] of Object.entries(facets.questions)) questions[name] = { type: q.type, instructions: q.instructions, criteria: { ...q.criteria } };
  return {
    questions,
    sets: Object.fromEntries(Object.entries(facets.sets).map(([k, v]) => [k, [...v]])),
    tag_map: Object.fromEntries(Object.entries(facets.tag_map).map(([k, v]) => [k, [...v]])),
    thresholds: { ...facets.thresholds },
  };
}

/** Whether a question's wording differs from the saved one: a reworded question is asked again. */
export function reworded(saved: Question | undefined, now: Question): boolean {
  if (!saved) return false;
  const same = (a: Record<string, string>, b: Record<string, string>): boolean => {
    const keys = Object.keys(a);
    return keys.length === Object.keys(b).length && keys.every((k) => (a[k] ?? '').trim() === (b[k] ?? '').trim());
  };
  return saved.type !== now.type || saved.instructions.trim().replace(/\s+/g, ' ') !== now.instructions.trim().replace(/\s+/g, ' ') || !same(saved.criteria, now.criteria);
}

/** How many stored answers a save would stop using: the papers answered, summed over the reworded and removed questions. */
export function answersLost(facets: Facets, draft: FacetsDraft): { questions: string[]; answers: number } {
  const hit = Object.entries(facets.questions).filter(([name, saved]) => (saved.answered ?? 0) > 0 && (!draft.questions[name] || reworded(saved, draft.questions[name])));
  return { questions: hit.map(([name]) => name), answers: hit.reduce((sum, [, q]) => sum + (q.answered ?? 0), 0) };
}

/** Rename a question everywhere it is used: the sets, the tags assigned from it, its cut. */
export function renameQuestion(draft: FacetsDraft, from: string, to: string): FacetsDraft {
  if (from === to || !draft.questions[from] || draft.questions[to]) return draft;
  const questions: Record<string, Question> = {};
  for (const [name, q] of Object.entries(draft.questions)) questions[name === from ? to : name] = q;
  const swap = (source: string): string => (source === from ? to : source.startsWith(`${from}=`) ? `${to}${source.slice(from.length)}` : source);
  const thresholds = { ...draft.thresholds };
  if (from in thresholds) {
    thresholds[to] = thresholds[from] as number;
    delete thresholds[from];
  }
  return {
    questions,
    sets: Object.fromEntries(Object.entries(draft.sets).map(([k, v]) => [k, v.map((n) => (n === from ? to : n))])),
    tag_map: Object.fromEntries(Object.entries(draft.tag_map).map(([k, v]) => [k, v.map(swap)])),
    thresholds,
  };
}

/** Remove a question and everything that points at it. */
export function removeQuestion(draft: FacetsDraft, name: string): FacetsDraft {
  const questions = { ...draft.questions };
  delete questions[name];
  const thresholds = { ...draft.thresholds };
  delete thresholds[name];
  const tag_map: Record<string, string[]> = {};
  for (const [tag, sources] of Object.entries(draft.tag_map)) {
    const kept = sources.filter((s) => s !== name && !s.startsWith(`${name}=`));
    if (kept.length) tag_map[tag] = kept;
  }
  return { questions, sets: Object.fromEntries(Object.entries(draft.sets).map(([k, v]) => [k, v.filter((n) => n !== name)])), tag_map, thresholds };
}

/** What a tag can be assigned from: each yes/no question, and each option of each choice. */
export function tagSources(questions: Record<string, Question>): { value: string; label: string }[] {
  const out: { value: string; label: string }[] = [];
  for (const [name, q] of Object.entries(questions)) {
    if (q.type === 'noul') out.push({ value: name, label: `${name}: yes` });
    else for (const option of Object.keys(q.criteria)) out.push({ value: `${name}=${option}`, label: `${name}: ${option}` });
  }
  return out;
}

/** The first thing wrong with the draft, in words, or "" when it can be saved. */
export function facetsProblem(draft: FacetsDraft): string {
  for (const [name, q] of Object.entries(draft.questions)) {
    if (!QUESTION_NAME.test(name)) return `"${name}": a question's name is lowercase letters, digits and underscores, starting with a letter`;
    if (q.instructions.trim().length < 10) return `"${name}" needs its wording: the question the model is asked`;
    if (q.type === 'noul' && (!(q.criteria.true ?? '').trim() || !(q.criteria.false ?? '').trim())) return `"${name}": say what counts as yes and what counts as no`;
    if (q.type === 'choice') {
      const options = Object.entries(q.criteria);
      if (options.length < 2) return `"${name}": a choice needs at least two options`;
      if (options.some(([k, v]) => !/^[a-z0-9_]+$/.test(k) || !v.trim())) return `"${name}": each option is a short lowercase name with a description`;
    }
  }
  for (const tag of Object.keys(draft.tag_map)) if (!TAG_NAME.test(tag)) return `"${tag}": a tag is group/name in lowercase, such as method/fmri`;
  return '';
}

/** The settings a save would change: only what differs from the saved ones. */
export function settingsChanges(saved: Settings, now: { title: string; embed: string; rerank: string; documents_dir: string; seats: Settings['seats'] }): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (now.title.trim() !== saved.title) out.title = now.title.trim();
  if (now.embed.trim() !== saved.models.embed) out.embed = now.embed.trim();
  if (now.rerank.trim() !== saved.models.rerank) out.rerank = now.rerank.trim();
  if (now.documents_dir.trim() !== saved.documents_dir) out.documents_dir = now.documents_dir.trim(); // empty: back to the usual folder
  const seats: Record<string, Record<string, string>> = {};
  for (const seat of ['decision', 'reading', 'chat'] as const) {
    for (const field of ['provider', 'model', 'agent'] as const) {
      const value = (now.seats[seat][field] ?? '').trim();
      if (value !== (saved.seats[seat][field] ?? '')) (seats[seat] ??= {})[field] = value;
    }
  }
  if (Object.keys(seats).length) out.seats = seats;
  return out;
}

/** A request about a wiki's setup, put to the chat with one click: it goes into the message box, to be changed or sent as it is. */
export interface SetupRequest {
  id: string;
  /** what the button says, after "Ask the chat to" */
  label: string;
  prompt: string;
}

const SHOW_FIRST = 'Show me what you propose and why before you save anything, and save it when I agree.';

/** What waits in the chat when a wiki has just been made. */
export const SETUP_START =
  'Help me set this wiki up. Read where its setup stands (setup_status) and my account of its goal and coverage. Ask me what you need to know that I have not said (species, methods, years, kinds of paper, what to leave out). Then work through what is still to do, one part at a time: the scope rules, the probes, the searches of each source (try each one), and the tags with their questions. ' +
  SHOW_FIRST;

/** The requests each Build tab offers. */
export const SETUP_REQUESTS: Record<'scope' | 'questions', SetupRequest[]> = {
  scope: [
    {
      id: 'rules',
      label: 'draft the rules',
      prompt:
        'Draft this wiki\'s scope rules from its topic and my account of its goal and coverage (read_scope): what is in, what is out, and the borderline cases with the side each falls on. Ask me first about coverage I have not stated. ' +
        SHOW_FIRST,
    },
    {
      id: 'probes',
      label: 'suggest probes',
      prompt: 'Suggest ten to twenty probes for this wiki: statements a paper in scope would support, one finding each, spanning the topic (read_scope has the rules and the probes there are). ' + SHOW_FIRST,
    },
    {
      id: 'searches',
      label: 'suggest searches',
      prompt:
        'Suggest searches for this wiki, for each literature source that suits the field, in that source\'s own syntax (read_scope lists the sources). Try each one with try_search and tell me how many hits it brings and whether its first titles are on topic; tighten or widen one that is off. ' +
        SHOW_FIRST,
    },
    { id: 'all', label: 'set it all up', prompt: SETUP_START },
  ],
  questions: [
    {
      id: 'tags',
      label: 'suggest tags',
      prompt:
        'Suggest a small tag vocabulary for this wiki (groups such as species/, method/ or topic/, from its scope) and, for each tag, the question whose answer assigns it: a yes/no question for something a paper has or lacks, one choice question where exactly one option applies. Show it as a table. ' +
        SHOW_FIRST,
    },
    {
      id: 'verdict',
      label: 'check the in-scope question',
      prompt:
        'Compare the in-scope question with the scope rules (read_questions, read_scope): where would its wording let in a paper the rules exclude, or keep one out that they include? Propose a better wording, and say how many stored answers a rewording would set aside.',
    },
  ],
};

/** Tools whose result means the setup on disk is no longer the one a Build tab shows. */
export function changesSetup(tool: string): boolean {
  return /(^|__)(save_scope|save_questions|save_checks)$/.test(tool);
}
