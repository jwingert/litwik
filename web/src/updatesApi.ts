/* An update (updates.py): the one chain that finds new papers, screens them, makes them searchable and checks the
   result; what it needs from the person; what waits for an agent; and the month's limit for what is billed by use
   (spend.py). */

import { ApiError } from './api';
import { headersFor } from './lib/request';

export type LineId = 'find' | 'screen' | 'search' | 'wiki' | 'check';

/** running, done, skipped (nothing to do), partial (the month's limit stopped it part way), waiting (for an agent),
    failed, stopped (by the person, or with the service). */
export type StepState = 'running' | 'done' | 'skipped' | 'partial' | 'waiting' | 'failed' | 'stopped' | 'pending';

/** What a billed tool did and what it left (the `spend:` line it prints last). */
export interface SpendReport {
  tool: string;
  what: string;
  done: number;
  left: number;
  left_usd: number | null;
  usd: number;
  limit_usd: number;
  month_usd: number;
  limit_reached: boolean;
  free: boolean;
  priced: boolean;
  basis: string;
}

export interface Batch {
  name: string;
  file: string;
  n: number;
}

/** One round of screening, as `litwik.screen status` gives it. */
export interface Round {
  round: number;
  state: string;
  pool: number;
  floor: number | null;
  read: number;
  found: number;
  left: number;
  skipped: number;
  checked: number;
  check_found: number;
  missed: number;
  missed_low: number;
  missed_high: number;
  share_missed: number;
}

export interface UpdateStep {
  line: LineId;
  step: string;
  label: string;
  state: StepState;
  /** why it was due, or why it was skipped */
  why: string;
  /** the tool's closing words, or why it failed */
  said: string;
  /** the name of its log file, for its output */
  log: string;
  started: string;
  ended: string;
  spend: SpendReport | null;
  /** what only the person can supply for it: "decision" (the decision model) */
  needs?: string;
  result?: { do?: string; n?: number; note?: string; batches?: Batch[]; took_in?: number; rounds?: Round[]; in?: number; parked?: number; without?: number; waiting?: number; cut?: number; model?: string };
}

/** A candidate with its decision's reason and the decision model's probability. */
export interface Judged {
  openalex: string;
  title: string;
  year: number | null;
  reason: string;
  score: number | null;
  screened_by: string | null;
  updated: string;
}

/** What the wiki's cut on the in-scope probability does, counted by `litwik.screen accept --dry-run`. */
export interface CutPreview {
  question: string;
  cut: number;
  default: number;
  model: string;
  /** false: there was nothing to count yet, or it could not be counted (note says which) */
  counted: boolean;
  note: string;
  in?: number;
  parked?: number;
  without?: number;
  waiting?: number;
  /** how many of the undecided candidates the model has answered each cut would take in */
  at?: Record<string, number>;
  /** the works in scope on the decision model's own word, judged again at the saved cut (`litwik.screen rejudge --dry-run`):
   * how many would be parked again and stay, and how many have no answer under the present wording (they keep their
   * verdict); `at` is how many each cut would park */
  taken_in?: { works?: number; parked?: number; stay?: number; unanswered?: number; at?: Record<string, number> };
}

export interface Line {
  id: LineId;
  title: string;
  about: string;
  /** never: no update has run yet */
  state: StepState | 'never';
  /** this line's steps in the update that is running, or the last one */
  steps: UpdateStep[];
  /** what it did in that update; empty when it had nothing to do */
  summary: string;
  /** the last time it did something */
  last: { when: string; summary: string };
  numbers: { label: string; value: number }[];
}

export interface Need {
  id: string;
  kind: 'key' | 'sign-in' | 'setup' | 'pdfs' | 'money';
  text: string;
  /** where it is settled: agents, models, setup, library, or limit (raise the month's limit) */
  to: 'agents' | 'models' | 'setup' | 'library' | 'limit';
  raise_to?: number;
  left_usd?: number | null;
}

export interface Held {
  openalex: string;
  citekey: string;
  title: string;
  why: string;
  when: string;
  batch: string;
  state: 'left out' | 'taken in' | 'in the wiki';
}

export interface Kind {
  kind: string;
  n: number;
  examples: { openalex: string; title: string; year: number | null; venue: string; reason: string }[];
}

export interface Spend {
  monthly_limit_usd: number;
  /** false: the limit is litwik's default, not yet set by the person */
  is_set: boolean;
  default: number;
  /** 2026-11 */
  month: string;
  spent_usd: number;
  left_usd: number;
  reached: boolean;
  calls: number;
  this_wiki_usd: number | null;
  by_wiki: Record<string, number>;
  by_tool: Record<string, number>;
  unpriced_calls: number;
  unpriced_tokens: number;
  /** work done on a plan, at list prices: not money spent, and not counted */
  estimated_usd?: number;
  estimated_pieces?: number;
  free_pieces?: number;
  estimate_note?: string;
  file: string;
  ledger: string;
  note: string;
  recent?: { day: string; wiki: string; tool: string; provider: string; model: string; calls: number; input_tokens: number; output_tokens: number; usd: number | null }[];
}

/** One of litwik's own two schedules, as it stands. */
export interface OwnSchedule {
  on: boolean;
  /** when it starts next (ISO 8601); null when it is off or cannot start */
  next: string | null;
  /** why it does not start, or, with a next start, what its record says of the latest set time, which can hold no
      longer (runs.ts whyText); '' otherwise */
  why: string;
  /** the pages': the day (YYYY-MM-DD) of the outside run that holds them back; '' without one */
  outside: string;
}

export interface PagesSchedule extends OwnSchedule {
  /** the pages job at work, whoever started it, and what it is doing; '' without one */
  job: string;
  stage: string;
  /** what page reading has cost since the week's set time; null when that cannot be read */
  spent_usd: number | null;
}

export interface Schedule {
  /** whether the wiki has an outside run: its record holds a run that litwik did not do */
  scheduled: boolean;
  next_run?: { at: string; source: string; schedule: string; running: boolean; paused: boolean } | null;
  paused: boolean;
  every_weeks?: number;
  last_search?: string;
  search_due?: boolean;
  problem?: string;
  /** the latest run, whoever did it */
  latest?: { started: string | null; ended: string | null; state: string | null; papers_ingested: number | null; stopped_on: string | null } | null;
  /** litwik's own schedules; absent from a service older than the app */
  library?: OwnSchedule;
  pages?: PagesSchedule;
}

export interface UpdateInfo {
  id: string;
  started: string;
  ended: string;
  state: 'running' | 'done' | 'failed' | 'stopped' | 'interrupted';
  /** the update this one went on from */
  resumed: string;
  search: boolean;
  /** it began by parsing and indexing every paper again (Manage, Rebuild from scratch) */
  rebuild?: boolean;
  failed: { line: string; line_title: string; step: string; label: string; reason: string } | null;
}

/** How far the update that is running, or the last one, has come: entries of its chain finished, in all and by line. */
export interface Progress {
  done: number;
  total: number;
  /** the lines of the update, with 'rebuild' first when it began by indexing everything again */
  lines: { id: LineId | 'rebuild'; title: string; done: number; total: number }[];
  /** the line and the step in hand; '' when none is running */
  line: LineId | 'rebuild' | '';
  label: string;
  rebuild: boolean;
}

/** An update that has ended, as one line: when, how it ended, what it moved; `lines` is what it opens to. */
export interface Ended {
  id: string;
  ended: string;
  state: UpdateInfo['state'];
  moved: { candidates: number; in_scope: number; searchable: number; pages: number };
  now: { candidates: number; in_scope: number; searchable: number; pages: number };
  lines: { id: LineId; title: string; summary: string }[];
}

export interface UpdatesPage {
  wiki: string;
  title: string;
  builds_wiki: boolean;
  has_kb: boolean;
  running: boolean;
  update: UpdateInfo | null;
  can_resume: boolean;
  /** absent from a service older than the app */
  progress?: Progress;
  /** the probability at which the decision model's word takes a paper in, and the question it is kept with */
  cut?: { value: number; question: string; default: number };
  /** the updates that have ended, newest first */
  history?: Ended[];
  lines: Line[];
  needs: Need[];
  agent: { items: { id: string; text: string }[]; request: string };
  spend: Spend;
  schedule: Schedule;
  held: Held[];
  coming: { in: Kind[]; out: Kind[]; in_scope: number; left_out: number } | null;
  searches: number;
  folder: string;
}

export interface LineRecord {
  line: LineId;
  history: { id: string; started: string; ended: string; state: string; summary: string }[];
  // find
  by_source?: Record<string, number>;
  candidates?: number;
  no_abstract?: number;
  last_search?: string;
  every_weeks?: number;
  searches?: Record<string, number>;
  // screen
  in_scope?: number;
  /** judged by the decision model and left out: under the cut */
  parked?: number;
  /** left out by a reader (a re-read, or the full text) */
  excluded_n?: number;
  undecided?: number;
  merged?: number;
  /** the probability at which the model's word takes a paper in, and the model */
  cut?: number;
  model?: string;
  /** batches of record pairs that may be one work, and of works with differing decisions, left apart */
  pairs_apart?: number;
  conflicts_apart?: number;
  /** out with agents for a re-read */
  out_now?: number;
  /** the rounds of an optional re-read, when there was one */
  rounds?: Round[];
  excluded?: Judged[];
  included?: Judged[];
  /** parked, the nearest to the cut first */
  near?: Judged[];
  report?: string;
  // search
  searchable?: number;
  passages?: number;
  left?: { state: string; n: number; why: string }[];
  waiting?: number;
  untried?: number;
  // wiki
  pages?: number;
}

async function send<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    method,
    signal: signal ?? null,
    headers: headersFor(body),
    body: body === undefined ? null : JSON.stringify(body),
  });
  const data = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) throw new ApiError(response.status, data.error ?? `${response.status} ${response.statusText}`);
  return data;
}

const of = (wiki: string): string => `/api/wikis/${encodeURIComponent(wiki)}/updates`;

export const updatesApi = {
  get: (wiki: string, signal?: AbortSignal) => send<UpdatesPage>(of(wiki), 'GET', undefined, signal),
  /** resume: go on from the step the last update failed or was stopped at; search: look for new papers now, due or not;
      rebuild (with confirmed, the person's yes): parse and index every paper again first */
  start: (wiki: string, how: { resume?: boolean; search?: boolean; rebuild?: boolean; confirmed?: boolean } = {}) => send<UpdatesPage>(of(wiki), 'POST', how),
  stop: (wiki: string) => send<UpdatesPage>(`${of(wiki)}/stop`, 'POST', {}),
  record: (wiki: string, line: LineId, signal?: AbortSignal) => send<LineRecord>(`${of(wiki)}/record/${line}`, 'GET', undefined, signal),
  log: (wiki: string, file: string) => send<{ file: string; log: string }>(`${of(wiki)}/log?file=${encodeURIComponent(file)}`),
  cut: (wiki: string, signal?: AbortSignal) => send<CutPreview>(`${of(wiki)}/cut`, 'GET', undefined, signal),
  takeIn: (wiki: string, openalex: string) => send<{ held: Held[] }>(`${of(wiki)}/held`, 'POST', { openalex }),
  spend: (wiki: string) => send<Spend>(`/api/spend?wiki=${encodeURIComponent(wiki)}`),
  setLimit: (usd: number) => send<Spend>('/api/spend', 'PUT', { monthly_limit_usd: usd }),
};

export const updatesKey = (wiki: string): string[] => ['updates', wiki];
