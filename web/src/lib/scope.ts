/* Pure helpers for the scope as Build shows and edits it: what the wiki is about, what is in and out, its sources and
   searches, its tags and the questions behind them, and its filters (how sure the screening must be and, on a wiki
   that has one, the citation filter). */

import type { BuilderState, Focus, SourceInfo } from '../builderApi';
import { draftOf, type FacetsDraft, facetsProblem, QUERY_NAME, slug } from './build';
import { promptOf, promptParts } from './layout';
import { splitTag } from './text';

export interface QueryRow {
  /** the search's name in the scope file; '' for a new one, which is named from its text when saved */
  name: string;
  query: string;
}

/** The scope being edited: what a save sends, part by part. */
export interface ScopeDraft {
  /** what the wiki is about: its first sentence is the topic, the whole text the brief */
  prompt: string;
  rules: string;
  /** each source's searches, in order */
  queries: Record<string, QueryRow[]>;
  /** questions, sets, tags and cuts; the in-scope question's cut is the screening filter */
  facets: FacetsDraft;
  /** the citation filter: papers with one of these tags are the core, and any other paper needs `ties` citation links to core papers (0: off) */
  coreTags: string[];
  ties: number;
}

export const DEFAULT_CUT = 0.5;

/** The in-scope question's name: the first question of the set every found paper is asked. '' when there is none. */
export function screenQuestion(facets: Pick<FacetsDraft, 'sets' | 'questions'>): string {
  return (facets.sets.screen ?? []).find((n) => n in facets.questions) ?? '';
}

/** The probability at which the decision model's word takes a paper in. */
export function cutOf(facets: FacetsDraft): number {
  return facets.thresholds[screenQuestion(facets)] ?? DEFAULT_CUT;
}

/** What moving the cut would do to the works in scope, in a few words: a lower number takes in undecided papers the
 * model has answered, a higher one parks again what the model took in below it. '' when it is as saved, when
 * nothing was counted, and when the move changes nothing. The tool counts at each tenth, the slider's stops. */
export function cutSaid(
  preview: { counted?: boolean; at?: Record<string, number>; taken_in?: { at?: Record<string, number> } } | undefined,
  cut: number,
  savedCut: number,
): string {
  if (!preview?.counted || Math.abs(cut - savedCut) < 0.0001) return '';
  const stop = String(Number(cut.toFixed(1)));
  const n = cut < savedCut ? preview.at?.[stop] : preview.taken_in?.at?.[stop];
  return n ? `${cut < savedCut ? '+' : '−'}${n.toLocaleString('en-US')} in scope` : '';
}

export function withCut(facets: FacetsDraft, cut: number): FacetsDraft {
  const name = screenQuestion(facets);
  return name ? { ...facets, thresholds: { ...facets.thresholds, [name]: cut } } : facets;
}

/** The scope as it is saved, in the shape the page edits. */
export function scopeDraft(state: Pick<BuilderState, 'scope' | 'facets'>, focus: Pick<Focus, 'tags' | 'ties'> | undefined): ScopeDraft {
  return {
    prompt: promptOf(state.scope.topic ?? '', state.scope.brief ?? ''),
    rules: state.scope.rules,
    queries: Object.fromEntries(state.scope.sources.map((s) => [s.id, Object.entries(s.queries).map(([name, query]) => ({ name, query }))])),
    facets: draftOf(state.facets),
    coreTags: [...(focus?.tags ?? [])],
    ties: focus?.ties ?? 0,
  };
}

const same = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b);
const tidy = (text: string): string => text.trim().split(/\s+/).join(' ');

/** A source's searches as they would be saved: empty rows dropped, spaces tidied. */
function kept(rows: QueryRow[]): [string, string][] {
  return rows.filter((r) => r.query.trim()).map((r) => [r.name, tidy(r.query)]);
}

/** Which parts of the scope differ from what is saved. */
export function scopeChanges(saved: ScopeDraft, now: ScopeDraft): { prompt: boolean; rules: boolean; searches: boolean; facets: boolean; filter: boolean; any: boolean } {
  const sources = [...new Set([...Object.keys(saved.queries), ...Object.keys(now.queries)])];
  const out = {
    prompt: tidy(saved.prompt) !== tidy(now.prompt),
    rules: saved.rules.trim() !== now.rules.trim(),
    searches: sources.some((s) => !same(kept(saved.queries[s] ?? []), kept(now.queries[s] ?? []))),
    facets: !same(saved.facets, now.facets),
    filter: saved.ties !== now.ties || !same([...saved.coreTags].sort(), [...now.coreTags].sort()),
  };
  return { ...out, any: Object.values(out).some(Boolean) };
}

/** A name for a new search, from its own words: lowercase letters, digits and hyphens, unlike the names taken. */
export function queryName(query: string, taken: string[]): string {
  const base = slug(query.replace(/\b(AND|OR|NOT)\b/g, ' ').replace(/\[[^\]]*\]/g, ' ')).slice(0, 24).replace(/-+$/, '') || 'search';
  let name = base;
  for (let i = 2; taken.includes(name); i += 1) name = `${base}-${i}`;
  return name;
}

/** Each source's searches as the scope file keeps them ({source: {name: query}}), new ones named from their text. */
export function queriesToSave(queries: Record<string, QueryRow[]>): Record<string, Record<string, string>> {
  const out: Record<string, Record<string, string>> = {};
  for (const [source, rows] of Object.entries(queries)) {
    const named: Record<string, string> = {};
    for (const row of rows) {
      if (!row.query.trim()) continue;
      const taken = Object.keys(named);
      const name = row.name && QUERY_NAME.test(row.name) && !taken.includes(row.name) ? row.name : queryName(row.query, taken);
      named[name] = tidy(row.query);
    }
    out[source] = named;
  }
  return out;
}

/** The first thing wrong with the scope as edited, in words; '' when it can be saved. A part that is as it was
 * saved is not held against a change to another part: a wiki made before the app has no purpose on file, and its
 * cut can still be moved. */
export function scopeProblem(draft: ScopeDraft, saved?: ScopeDraft): string {
  const asSaved = (part: 'prompt' | 'rules'): boolean => saved !== undefined && saved[part].trim() === draft[part].trim();
  if (!asSaved('prompt') && promptParts(draft.prompt).topic.length < 15) return 'Say in a sentence what the wiki is about.';
  if (!asSaved('rules') && !draft.rules.trim()) return 'Say what is in and what is out.';
  const asked = (f: FacetsDraft): unknown => [f.questions, f.sets, f.tag_map];
  const facets = saved !== undefined && same(asked(saved.facets), asked(draft.facets)) ? '' : facetsProblem(draft.facets);
  if (facets) return facets;
  const cut = cutOf(draft.facets);
  if (!(cut > 0 && cut < 1)) return 'The screening is a probability between 0 and 1.';
  if (!Number.isInteger(draft.ties) || draft.ties < 0 || draft.ties > 1000) return 'The citation filter takes a whole number; 0 turns it off.';
  return draft.ties > 0 && draft.coreTags.length === 0 ? 'The citation filter needs its core tags.' : '';
}

/** Whether any search is written: without one, a build finds nothing. */
export function hasSearch(queries: Record<string, QueryRow[]>): boolean {
  return Object.values(queries).some((rows) => rows.some((row) => row.query.trim() !== ''));
}

/** The tags under their groups, in the order the groups first appear: [["species", ["species/mouse", ...]], ...]. */
export function tagGroups(tags: string[]): [string, string[]][] {
  const groups = new Map<string, string[]>();
  for (const tag of tags) {
    const group = splitTag(tag).group || 'other';
    groups.set(group, [...(groups.get(group) ?? []), tag]);
  }
  return [...groups.entries()];
}

/** How many searches each source has, as a line: "PubMed 2 · OpenAlex 4"; "none yet" without any. */
export function sourcesSaid(sources: Pick<SourceInfo, 'id' | 'label'>[], queries: Record<string, QueryRow[]>): string {
  const parts = sources.map((s) => [s.label, kept(queries[s.id] ?? []).length] as const).filter(([, n]) => n > 0);
  return parts.length ? parts.map(([label, n]) => `${label} ${n}`).join(' · ') : 'none yet';
}

/** The tags and questions as a line: "8 tags · 5 questions". */
export function questionsSaid(facets: FacetsDraft): string {
  const tags = Object.keys(facets.tag_map).length;
  const questions = Object.keys(facets.questions).length;
  return `${tags} ${tags === 1 ? 'tag' : 'tags'} · ${questions} ${questions === 1 ? 'question' : 'questions'}`;
}

/** The filters as a line: "screening 0.50", and on a wiki with a citation filter "screening 0.50 · citation filter 8". */
export function filtersSaid(draft: Pick<ScopeDraft, 'facets' | 'ties'>, citation = true): string {
  const screening = `screening ${cutOf(draft.facets).toFixed(2)}`;
  return citation ? `${screening} · citation filter ${draft.ties > 0 ? draft.ties : 'off'}` : screening;
}

/**
 * Does the wiki's scope file hold a citation filter: one that is on, or one turned off whose definition is kept? Build
 * shows the filter only then. A wiki is narrowed by what its scope says; the citation filter serves a scope that takes
 * in work around a main topic, which a title and an abstract cannot settle, and no new wiki is given one.
 */
export function hasCitationFilter(focus: Focus | undefined): boolean {
  return focus !== undefined && (focus.on || (focus.tags?.length ?? 0) > 0 || Boolean(focus.core) || focus.questions > 0 || Boolean(focus.words) || focus.keep > 0);
}

/** The tags a question's answers assign: for a yes/no question the tags its yes sets, for a choice each option's. */
export function tagsOf(facets: FacetsDraft, question: string, option = ''): string[] {
  const source = option ? `${question}=${option}` : question;
  return Object.entries(facets.tag_map)
    .filter(([, sources]) => sources.includes(source))
    .map(([tag]) => tag);
}

/** Have an answer assign a tag (the tag is made when it is new). */
export function addTag(facets: FacetsDraft, tag: string, question: string, option = ''): FacetsDraft {
  const source = option ? `${question}=${option}` : question;
  const now = facets.tag_map[tag] ?? [];
  return now.includes(source) ? facets : { ...facets, tag_map: { ...facets.tag_map, [tag]: [...now, source] } };
}

/** Stop an answer assigning a tag; a tag nothing assigns any more is dropped. */
export function removeTag(facets: FacetsDraft, tag: string, question: string, option = ''): FacetsDraft {
  const source = option ? `${question}=${option}` : question;
  const left = (facets.tag_map[tag] ?? []).filter((s) => s !== source);
  const tag_map = { ...facets.tag_map };
  if (left.length) tag_map[tag] = left;
  else delete tag_map[tag];
  return { ...facets, tag_map };
}

/** A new question, asked of the works in scope to tag them. Its name is free among the ones there are. */
export function addQuestion(facets: FacetsDraft, type: 'noul' | 'choice'): { facets: FacetsDraft; name: string } {
  let name = 'new_question';
  for (let i = 2; facets.questions[name]; i += 1) name = `new_question_${i}`;
  const criteria: Record<string, string> = type === 'noul' ? { true: '', false: '' } : { option_one: '', option_two: '' };
  return {
    name,
    facets: { ...facets, questions: { ...facets.questions, [name]: { type, instructions: '', criteria } }, sets: { ...facets.sets, tags: [...(facets.sets.tags ?? []), name] } },
  };
}

/** Rename one option of a choice question, in its criteria and in the tags its answer assigns. */
export function renameOption(facets: FacetsDraft, question: string, from: string, to: string): FacetsDraft {
  const q = facets.questions[question];
  if (!q || from === to || !to || to in q.criteria) return facets;
  const criteria = Object.fromEntries(Object.entries(q.criteria).map(([k, v]) => [k === from ? to : k, v]));
  const tag_map = Object.fromEntries(Object.entries(facets.tag_map).map(([t, list]) => [t, list.map((s) => (s === `${question}=${from}` ? `${question}=${to}` : s))]));
  return { ...facets, tag_map, questions: { ...facets.questions, [question]: { ...q, criteria } } };
}

/** Remove one option of a choice question, with the tags only it assigned. */
export function removeOption(facets: FacetsDraft, question: string, option: string): FacetsDraft {
  const q = facets.questions[question];
  if (!q) return facets;
  let next: FacetsDraft = { ...facets, questions: { ...facets.questions, [question]: { ...q, criteria: Object.fromEntries(Object.entries(q.criteria).filter(([k]) => k !== option)) } } };
  for (const tag of tagsOf(facets, question, option)) next = removeTag(next, tag, question, option);
  return next;
}
