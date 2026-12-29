/* Pure helpers for the app's layout: what the navigation shows and where a wiki opens, the person's words as topic and
   brief, how far a build has come, and what an update moved. */

import type { WikiInfo } from '../api';
import type { Ended, Need, PagesSchedule, Progress, UpdateInfo } from '../updatesApi';
import type { DraftProgress } from './build';
import { switchPath } from './chat';
import { dateText, nextText } from './runs';

export type NavItem = 'library' | 'manage' | 'wiki' | 'write' | 'agents' | 'servers' | 'build';

/** Whether a wiki's build has begun. A service older than the app does not say: a wiki with candidates has begun. */
export function hasStarted(wiki: Pick<WikiInfo, 'started' | 'works'>): boolean {
  return wiki.started ?? wiki.works.candidates > 0;
}

/** The navigation of one wiki. Manage exists once a build has begun, and Wiki too for a wiki that builds pages. A lab
    server wiki has no Build: Library, Manage (its progress, read only) once its build has begun, Wiki when it builds
    pages, Write (the member's own documents, citing the server's wiki) and Agents. Lab servers is in every list. */
export function navItems(wiki: Pick<WikiInfo, 'started' | 'works' | 'has_wiki' | 'remote'> | undefined): NavItem[] {
  if (!wiki) return ['library', 'write', 'agents', 'servers', 'build'];
  const started = hasStarted(wiki);
  if (wiki.remote === true)
    return ['library', ...(started ? (['manage'] as const) : []), ...(wiki.has_wiki !== false ? (['wiki'] as const) : []), 'write', 'agents', 'servers'];
  return ['library', ...(started ? (['manage'] as const) : []), ...(started && wiki.has_wiki !== false ? (['wiki'] as const) : []), 'write', 'agents', 'servers', 'build'];
}

/** Whether a wiki is a lab server wiki, read through the relay: it has no build, PDF or update routes. */
export function isRemote(wiki?: WikiInfo): boolean {
  return wiki?.remote === true;
}

/** What a chat does when the wiki changes: between local wikis it switches; to, from or between lab server wikis it
    starts a new chat, so a chat on a server wiki stays on it. */
export function chatMoves(from?: WikiInfo, to?: WikiInfo): 'switch' | 'new' {
  return !isRemote(from) && !isRemote(to) ? 'switch' : 'new';
}

/** Where the wiki drop-down goes: the same view in the chosen wiki (switchPath), lab server wikis too, since every wiki
    has Write: an open document or the document list stays open. */
export function chosenPath(pathname: string, to: string): string {
  return switchPath(pathname, to);
}

/** Where a wiki opens: its Library, or Build while nothing is built yet. */
export function homeOf(wiki: Pick<WikiInfo, 'started' | 'works'>): 'library' | 'build' {
  return hasStarted(wiki) ? 'library' : 'build';
}

/** The one box on Build, from what is saved: the brief when it carries the topic, else the topic and then the brief. */
export function promptOf(topic: string, brief: string): string {
  const t = topic.trim().replace(/\.+$/, '');
  const b = brief.trim();
  if (!b) return t;
  if (!t || b.toLowerCase().startsWith(t.toLowerCase())) return b;
  return `${t}. ${b}`;
}

const ABBREVIATIONS = new Set(['e.g', 'i.e', 'vs', 'etc', 'cf', 'al', 'approx', 'fig', 'no', 'dr', 'st']);

/**
 * The person's words in one box, as the two things a setup is drafted from: the first sentence is the topic (screening
 * is told "a knowledge base on ..."), and the whole text is the brief. A sentence ends at a full stop, question mark or
 * exclamation mark that is followed by a space, is at least 15 characters in, and does not close an abbreviation.
 */
export function promptParts(text: string): { topic: string; brief: string } {
  const whole = text.trim().split(/\s+/).join(' ');
  let end = whole.length;
  for (const match of whole.matchAll(/[.!?](?=\s)/g)) {
    const at = match.index;
    const word = (whole.slice(0, at).split(/[\s(]/).pop() ?? '').toLowerCase();
    if (at < 15 || word.length <= 1 || ABBREVIATIONS.has(word)) continue;
    end = at;
    break;
  }
  const topic = whole.slice(0, end).replace(/[.!?]+$/, '');
  return { topic, brief: end < whole.length ? whole : '' };
}

/** What a build cannot begin without, in a few words; '' when it can. */
export function promptProblem(text: string): string {
  return promptParts(text).topic.length < 15 ? 'Say in a sentence what it is about.' : '';
}

export interface Stretch {
  id: string;
  label: string;
  /** its share of the bar's length */
  weight: number;
  /** how much of it is done, 0 to 1 */
  part: number;
  state: 'done' | 'now' | 'todo';
}

const LABEL: Record<string, string> = { draft: 'Draft', rebuild: 'Rebuild', find: 'Find', screen: 'Screen', search: 'Index', wiki: 'Pages', check: 'Check' };
const WEIGHT: Record<string, number> = { draft: 3, rebuild: 5, find: 4, screen: 5, search: 6, wiki: 2, check: 2 };

/** A line of an update by the name of its stretch of the bar: "screen" is Screen. */
export function stretchLabel(line: string): string {
  return LABEL[line] ?? line;
}

/** Why a step failed, as a sentence of its own. */
export function sentence(text: string): string {
  const t = text.trim();
  return t ? `${t[0]?.toUpperCase() ?? ''}${t.slice(1)}${/[.!?]$/.test(t) ? '' : '.'}` : '';
}

/** How far a setup run has come, of five: the topic read, rules, searches, tags, the summary. Tried searches move it meanwhile. */
export function draftPart(draft: DraftProgress, ready: boolean): number {
  if (ready) return 1;
  const steps = [draft.read, draft.rules, draft.searches, draft.tags, draft.summary].filter(Boolean).length;
  const trying = draft.searches ? 0 : Math.min(draft.tried, 12) / 12; // between the rules and the saved searches, the count of tried ones is all that moves
  return Math.min((steps + trying * 0.9) / 5, 0.98);
}

/**
 * The bar's stretches. `draft`: how much of the setup run is done (null: the bar has no Draft stretch, as on a
 * refresh). `whole`: everything is built, whatever the last update's record says (a wiki built before the app kept one).
 */
export function stretches(progress: Progress | undefined, draft: number | null, active: boolean, whole = false): Stretch[] {
  const out: Stretch[] = [];
  if (draft !== null) out.push({ id: 'draft', label: LABEL.draft ?? '', weight: WEIGHT.draft ?? 1, part: whole ? 1 : draft, state: 'todo' });
  for (const line of progress?.lines ?? []) {
    out.push({ id: line.id, label: LABEL[line.id] ?? line.title, weight: WEIGHT[line.id] ?? 2, part: whole ? 1 : line.total ? line.done / line.total : 0, state: 'todo' });
  }
  // the stretch in hand while something is running: the one the running step belongs to, else the first that is not finished
  const named = out.findIndex((s) => s.id === progress?.line && s.part < 1);
  const now = named >= 0 ? named : out.findIndex((s) => s.part < 1);
  return out.map((s, i) => ({ ...s, state: s.part >= 1 ? 'done' : active && i === now ? 'now' : 'todo' }));
}

/** How much of the whole bar is done, 0 to 1. */
export function fraction(list: Stretch[]): number {
  const all = list.reduce((sum, s) => sum + s.weight, 0);
  return all ? list.reduce((sum, s) => sum + s.weight * s.part, 0) / all : 0;
}

export type BarState = 'idle' | 'running' | 'done' | 'failed' | 'stopped';

/** What the bar is doing, from the update's own state. */
export function barState(running: boolean, update: Pick<UpdateInfo, 'state'> | null, whole = false): BarState {
  if (running) return 'running';
  if (!update) return whole ? 'done' : 'idle';
  if (update.state === 'done') return 'done';
  if (update.state === 'failed') return 'failed';
  return 'stopped'; // stopped by the person, or cut off with the service
}

/** A count with its sign: "+312", "-4". */
export function signed(n: number): string {
  return `${n > 0 ? '+' : n < 0 ? '−' : ''}${Math.abs(n).toLocaleString('en-US')}`;
}

/** What an ended update moved, as a few counts: "+312 in scope · +180 searchable". "no change" when it moved nothing. */
export function movedText(entry: Pick<Ended, 'moved'>): string {
  const parts = [
    entry.moved.in_scope ? `${signed(entry.moved.in_scope)} in scope` : '',
    entry.moved.searchable ? `${signed(entry.moved.searchable)} searchable` : '',
    entry.moved.pages ? `${signed(entry.moved.pages)} pages` : '',
  ].filter(Boolean);
  if (parts.length) return parts.join(' · ');
  return entry.moved.candidates ? `${signed(entry.moved.candidates)} found` : 'no change';
}

/** The Library's line on its latest update: "Updated Dec 27 · 9 new", the count only when works came into scope; '' without one. */
export function updatedText(entry: Ended | undefined): string {
  if (!entry) return '';
  const added = entry.moved.in_scope;
  return `Updated ${dateText(entry.ended)}${added > 0 ? ` · ${added.toLocaleString('en-US')} new` : ''}`;
}

/** The Wiki page's word on the reading of papers: at work, off, held back by an outside run, or when it starts next. */
export function pagesText(plan: PagesSchedule | undefined): string {
  if (!plan) return '';
  if (plan.job) return 'Reading';
  if (!plan.on) return 'Paused';
  return plan.outside ? `Outside run ${dateText(plan.outside)}` : nextText(plan);
}

/** Where a thing only the person can supply is settled, when that is another page. Keys, models and missing pieces are
    settled on Build itself; a limit is raised in place. */
export function needLink(wiki: string, need: Pick<Need, 'to' | 'kind'>): { to: string; label: string } | null {
  if (need.to === 'library') return { to: `/${wiki}/library?pdf=missing`, label: 'Library' };
  if (need.kind === 'sign-in' || need.to === 'agents') return { to: `/${wiki}/agents`, label: 'Agents' };
  return null;
}

/** Which of the things that need the person Build shows: all but the PDFs. Manage shows them all. */
export function needsFor(needs: Need[]): Need[] {
  return needs.filter((n) => n.kind !== 'pdfs');
}

/** A need in a few words, for its line. */
export function needText(need: Pick<Need, 'id' | 'kind' | 'text'>): string {
  if (need.id === 'openalex') return 'No OpenAlex key: searches stop at 200 hits';
  if (need.kind === 'money') return need.text.split('. ')[0]?.replace(/\.$/, '') ?? need.text;
  if (need.kind === 'pdfs') return need.text.split(',')[0]?.replace(/ of the wiki (has|have) no PDF on file/, ' without a PDF') ?? need.text;
  return (need.text.split('. ')[0] ?? need.text).replace(/\s*\((Agents|Advanced, Models|Setup)\)/g, '').replace(/\.$/, '');
}

/** The few counts that say what is built: found, in scope, searchable, and pages for a wiki that builds them. */
export function builtNumbers(lines: { id: string; numbers: { label: string; value: number }[] }[], pages: boolean): { label: string; value: number }[] {
  const of = (line: string, label: string): number => lines.find((l) => l.id === line)?.numbers.find((n) => n.label === label)?.value ?? 0;
  return [
    { label: 'found', value: of('find', 'candidates') },
    { label: 'in scope', value: of('screen', 'in scope') },
    { label: 'searchable', value: of('search', 'searchable papers') },
    ...(pages ? [{ label: 'pages', value: of('wiki', 'with a source page') }] : []),
  ];
}

/** The numbers of Manage's progress, which narrow from left to right: each is a part of the one before it. All but the
    first open the Library. A lab server wiki shows the same, from the server's own wiki entry. */
export interface DatabaseStat {
  id: 'found' | 'scope' | 'search' | 'wiki';
  value: number;
  label: string;
  to?: string;
}

type Built = Pick<WikiInfo, 'name' | 'works' | 'papers' | 'has_wiki'>;

/** A wiki that builds no pages has no `In the wiki`. */
export function databaseStats(wiki: Built): DatabaseStat[] {
  const library = `/${wiki.name}/library`;
  return [
    { id: 'found', value: wiki.works.candidates, label: 'Found' },
    { id: 'scope', value: wiki.works.included, label: 'In scope', to: library },
    { id: 'search', value: wiki.papers ?? 0, label: 'Searchable', to: `${library}?stage=search` },
    ...(wiki.has_wiki !== false ? [{ id: 'wiki' as const, value: wiki.works.stages?.wiki ?? wiki.works.ingested, label: 'In the wiki', to: `${library}?stage=wiki` }] : []),
  ];
}

/** The parts of the progress bar, whose full length is what is in scope: 0 to 1 each. `wiki` is null without pages. */
export function barParts(wiki: Built): { searchable: number; wiki: number | null } {
  const part = (id: DatabaseStat['id']): number | null => {
    const stat = databaseStats(wiki).find((s) => s.id === id);
    if (!stat) return null;
    return wiki.works.included ? Math.min(stat.value / wiki.works.included, 1) : 0;
  };
  return { searchable: part('search') ?? 0, wiki: part('wiki') };
}
