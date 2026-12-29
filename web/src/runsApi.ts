/* The run settings (runs.py), kept in the wiki's wiki.toml: the limits and the search interval of the outside run, a
   Claude desktop scheduled task that the app never starts, and litwik's own two schedules (schedule.py). Also what each
   run recorded under <kb dir>/runs/, the queue, and what is read next (pages.py). */

import { ApiError } from './api';
import { headersFor } from './lib/request';

/** done, stopped (at a limit or by the user), failed, paused, or running; "unknown" when a record says nothing. */
export type RunState = string;

export interface RunStep {
  step?: string;
  state?: string;
  papers?: number;
  cost_usd?: number;
  allowance_after?: number;
  [other: string]: unknown;
}

/** One run as it recorded itself, with what the service works out from it. Every recorded field may be missing. */
export interface RunRecord {
  /** "litwik" for litwik's own runs; the outside run gives none */
  by?: string;
  started?: string;
  ended?: string;
  state: RunState;
  /** the account's weekly use in percent, as Claude's usage meter gave it, before and after the run */
  allowance_before?: number | null;
  allowance_after?: number | null;
  cost_usd?: number | null;
  papers_ingested?: number | null;
  /** papers the full-text read found out of scope */
  papers_excluded?: number | null;
  /** page names (slugs) the run made, and the pages it split */
  pages_created?: string[];
  pages_split?: string[];
  /** items the reviewer flagged: one count, or counts by kind ({claims: 12, general_findings: 3}) */
  flagged?: number | Record<string, number>;
  discovery_ran?: boolean;
  /** empty when the run did what it planned */
  stopped_on?: string;
  /** what the run needs the user to decide, when there is something */
  question?: string | string[];
  /** relative to the wiki folder */
  digest?: string;
  next_run?: string;
  steps?: RunStep[];
  /** worked out: allowance points the run used (after minus before) */
  points_used: number | null;
  minutes: number | null;
  /** still "running" a day after it started: it most likely stopped without recording its end */
  stale: boolean;
  [other: string]: unknown;
}

/** When litwik itself updates the wiki. */
export interface ScheduleSettings {
  library: boolean;
  library_weeks: number;
  /** monday to sunday */
  library_day: string;
  /** HH:MM, local time */
  library_time: string;
  pages_weeks: number;
  pages_day: string;
  pages_time: string;
  /** the most page reading may cost a week, in list-price dollars */
  pages_cap_usd: number;
}

export interface RunsSettings {
  runs: { weekly_cap_percent: number; total_ceiling_percent: number; weekly_cost_cap_usd: number; paused: boolean; queue_requested: number; queue_requested_from: string };
  discovery: { every_weeks: number; last_run: string };
  schedule: ScheduleSettings;
}

export interface KeySpec {
  kind: 'percent' | 'usd' | 'weeks' | 'papers' | 'bool' | 'date' | 'name' | 'day' | 'time';
  default: number | boolean | string;
  min?: number;
  max?: number;
  about: string;
  /** "run": written by the run, not set in the app */
  set_by?: string;
}

export interface Estimates {
  points_per_paper: number;
  points_measured: boolean;
  points_basis: string;
  usd_per_paper: number;
  usd_measured: boolean;
  usd_basis: string;
  usd_per_point: number;
  usd_per_point_measured: boolean;
}

/** What the wiki's runs have used since the week began (the last scheduled start), and what the caps leave. */
export interface WeekUse {
  since: string;
  runs: number;
  points_used: number;
  cost_usd: number;
  papers_ingested: number;
  /** a run still going is counted with what it has recorded so far */
  includes_running: boolean;
  points_left: number;
  /** null when there is no dollar cap */
  usd_left: number | null;
}

export interface NextRun {
  /** ISO 8601 with the offset, to the minute */
  at: string;
  /** run: the time the last run recorded from the scheduled task; schedule: worked out from Sundays at 06:00 */
  source: 'run' | 'schedule';
  schedule: string;
  running: boolean;
  paused: boolean;
}

export interface DiscoveryPlan {
  last_run: string;
  every_weeks: number;
  /** the day of the next run that searches for new sources (YYYY-MM-DD) */
  next_on: string;
  at_next_run: boolean;
  due_today: boolean;
  /** a search is due this many days before the weeks are up, so that a late run does not push it back a week */
  slack_days: number;
}

export type Table = 'runs' | 'discovery' | 'schedule';

export interface RunsOverview {
  wiki: string;
  title: string;
  /** the wiki folder, which a run's digest path is relative to */
  root: string;
  config: string;
  folder: string;
  settings: RunsSettings;
  /** the keys wiki.toml holds; the others take their defaults */
  in_file: Record<Table, string[]>;
  /** keys in the tables that are not settings: left as they are */
  other_keys: Record<Table, string[]>;
  spec: Record<Table, Record<string, KeySpec>>;
  estimates: Estimates;
  week: WeekUse;
  next_run: NextRun;
  discovery: DiscoveryPlan;
  latest: RunRecord | null;
  /** newest first, the latest included */
  history: RunRecord[];
  files: { status: string; history: string };
  /** values in wiki.toml the run cannot use (their defaults apply), and lines of the history that cannot be read */
  problems: string[];
  /** after a save: the keys written, as "table.key" */
  saved?: string[];
}

/** queued: waiting for a run; selected: in the batch being ingested; ingested; excluded at full text;
    no-fulltext: no PMC full text, so it waits for the PDF parser. */
export type QueueState = 'queued' | 'selected' | 'ingested' | 'excluded' | 'no-fulltext' | string;

/** A paper in the ingest queue (runs.py: <kb dir>/runs/queue.jsonl, with the state the run wrote). */
export interface QueueItem {
  position: number;
  /** the candidate's key: an OpenAlex id, or DOI:... or PMID:... */
  openalex: string;
  doi: string;
  title: string;
  year: number | null;
  first_author: string;
  /** when it was queued (ISO 8601) */
  added: string;
  note: string;
  state: QueueState;
  batch: string;
  state_when: string;
  /** the run's reason, or the citekey once ingested */
  why: string;
  /** set once the paper is in the wiki */
  citekey: string;
  links: { doi?: string; open_access_pdf?: string; pmc?: string };
}

export interface QueueList {
  items: QueueItem[];
  problems: string[];
  file: string;
  state_file: string;
  added?: { openalex: string; title: string };
  removed?: { openalex: string; title: string };
}

export interface RunsChanges {
  runs?: Partial<RunsSettings['runs']>;
  discovery?: Partial<Pick<RunsSettings['discovery'], 'every_weeks'>>;
  schedule?: Partial<ScheduleSettings>;
}

/** What is read next (`litwik pages ahead`): the first papers of the order a batch is picked in, and how many wait. */
export interface Ahead {
  papers: { openalex: string; title: string; year: number | null; source: 'queue' | 'new' | 'priority' }[];
  total: number;
  /** tags that no topic page covers and that have the findings for one */
  suggested: { tag: string; findings: number; papers: number }[];
  /** why it could not be worked out */
  problem?: string;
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

const of = (wiki: string): string => `/api/wikis/${encodeURIComponent(wiki)}/runs`;

export const runsApi = {
  get: (wiki: string, signal?: AbortSignal) => send<RunsOverview>(of(wiki), 'GET', undefined, signal),
  save: (wiki: string, changes: RunsChanges) => send<RunsOverview>(of(wiki), 'PUT', changes),
  queue: (wiki: string, signal?: AbortSignal) => send<QueueList>(`${of(wiki)}/queue`, 'GET', undefined, signal),
  /** `id`: a candidate's key, an OpenAlex id or a DOI */
  enqueue: (wiki: string, id: string, note = '') => send<QueueList>(`${of(wiki)}/queue`, 'POST', { id, note }),
  /** pass a paper over: no run reads it until it is queued again */
  skip: (wiki: string, id: string) => send<QueueList>(`${of(wiki)}/queue/skip`, 'POST', { id }),
  ahead: (wiki: string, signal?: AbortSignal) => send<Ahead>(`${of(wiki)}/ahead`, 'GET', undefined, signal),
  dequeue: (wiki: string, key: string) => send<QueueList>(`${of(wiki)}/queue/${encodeURIComponent(key)}`, 'DELETE'),
};

/** The React Query key of what a wiki reads next. */
export const aheadKey = (wiki: string): string[] => ['runs-ahead', wiki];

/** The React Query key of a wiki's ingest queue, shared by the queue buttons and the Wiki page. */
export const queueKey = (wiki: string): string[] => ['runs-queue', wiki];
