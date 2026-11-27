/* Pure helpers for the Build screens: names, the questions draft, and what a tag can be assigned from. */

import type { Facets, Question, Settings } from '../builderApi';
import type { Block } from './chat';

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

/**
 * What Build sends for a wiki that has no setup yet: one run that drafts the whole of it and asks nothing. Its summary
 * (start_summary) marks the draft as ready, and is kept in config/start.json.
 */
export const SETUP_DRAFT =
  'This is a setup run. Draft this wiki\'s whole setup now, from its topic and my account of its goal and coverage (setup_status, read_scope), without asking me anything and without waiting for an answer. Decide every open point by what serves the stated goal. ' +
  '1. Write the scope rules: what is in, what is out, and the borderline cases with the side each falls on. Save them. ' +
  '2. Draft searches for the literature sources that suit the field, each in its source\'s own syntax. Try every one; keep those whose first titles are on topic and whose counts are workable, tighten or drop the rest, and try one or two broader searches to see titles the rules leave out. Save the searches you keep. ' +
  '3. Draft a small tag vocabulary and the question that assigns each tag. Save it. ' +
  '4. Call start_summary: what is in and what is out in plain words, example titles on each side copied from the searches you tried, and at most three choices that stay open, each with the option you built in as its default. ' +
  'Then say in two sentences what you set up.';

/** How far a setup run has come, read from the chat's blocks of that run. */
export interface DraftProgress {
  read: boolean;
  rules: boolean;
  tried: number;
  searches: boolean;
  tags: boolean;
  summary: boolean;
  /** what went wrong, when the run ended on an error */
  failed: string;
}

/** The blocks of the last message and its answer. */
export function lastTurn(blocks: Block[]): Block[] {
  for (let i = blocks.length - 1; i >= 0; i -= 1) if (blocks[i]?.kind === 'user') return blocks.slice(i);
  return blocks;
}

export function draftProgress(blocks: Block[]): DraftProgress {
  const out: DraftProgress = { read: false, rules: false, tried: 0, searches: false, tags: false, summary: false, failed: '' };
  for (const block of blocks) {
    if (block.kind === 'error') out.failed = block.message;
    if (block.kind !== 'tool') continue;
    const name = block.name.split('__').pop() ?? block.name;
    if (name === 'try_search') out.tried += 1;
    if (block.ok !== true) continue;
    if (name === 'setup_status' || name === 'read_scope') out.read = true;
    if (name === 'save_scope' && 'rules' in block.input) out.rules = true;
    if (name === 'save_scope' && 'queries' in block.input) out.searches = true;
    if (name === 'save_questions') out.tags = true;
    if (name === 'start_summary') out.summary = true;
  }
  return out;
}

/** What a setup run is doing, for the line under Build's bar: by the furthest step it has saved. */
export function draftLabel(run: DraftProgress): string {
  if (run.summary) return 'Starting';
  if (run.tags) return 'Summing up';
  if (run.searches) return 'Writing the tags and questions';
  if (run.tried) return `Trying searches · ${run.tried}`;
  if (run.rules) return 'Writing the searches';
  if (run.read) return 'Writing what is in and out';
  return 'Reading your description';
}

/* Whether Build drafts a wiki's setup itself before its first build: the switch on the form that makes a wiki and on
   Build. On unless the person turned it off for this wiki; kept in this browser. */
export const AUTO_SETUP_LABEL = 'Auto-generate scope and questions';
export const AUTO_SETUP_HELP = 'Build first writes what is in and out, the searches, and the tags and questions, from what you wrote. Off: you fill them in.';
const AUTO_SETUP = 'litwik.setup.auto.';
type Kept = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

function browserStore(): Kept | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null; // a browser that keeps nothing for this page
  }
}

export function autoSetup(wiki: string, kept: Kept | null = browserStore()): boolean {
  try {
    return kept?.getItem(AUTO_SETUP + wiki) !== '0';
  } catch {
    return true;
  }
}

export function keepAutoSetup(wiki: string, on: boolean, kept: Kept | null = browserStore()): void {
  try {
    if (on) kept?.removeItem(AUTO_SETUP + wiki);
    else kept?.setItem(AUTO_SETUP + wiki, '0');
  } catch {
    // nothing is kept: the switch holds while the page is open
  }
}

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
      id: 'searches',
      label: 'suggest searches',
      prompt:
        'Suggest searches for this wiki, for each literature source that suits the field, in that source\'s own syntax (read_scope lists the sources). Try each one with try_search and tell me how many hits it brings and whether its first titles are on topic; tighten or widen one that is off. ' +
        SHOW_FIRST,
    },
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
  return /(^|__)(save_scope|save_questions|save_checks|start_summary)$/.test(tool);
}
