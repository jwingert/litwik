/* The builder's routes (builder.py, jobs.py): the wikis on this machine, one wiki's settings, scope and questions,
   and the steps that can be started by hand (Build > Advanced). */

export interface Counts {
  papers?: number;
  passages?: number;
  candidates?: number;
  included?: number;
  ingested?: number;
  no_abstract?: number;
  by_status?: Record<string, number>;
  by_decision?: Record<string, number>;
  by_source?: Record<string, number>;
}

export interface WikiRow {
  name: string;
  path: string;
  registered: boolean;
  served: boolean;
  title?: string;
  root?: string;
  kb_dir?: string;
  has_kb?: boolean;
  pages?: number;
  counts?: Counts;
  /** why the wiki cannot be read: its folder is missing, or its wiki.toml is unreadable */
  error?: string;
  note?: string;
}

export interface KeyState {
  service: string;
  label: string;
  used_for: string;
  file: string;
  present: boolean;
  in_environment: boolean;
  env: string;
}

/** What one search would find in one source, without taking it. */
export interface TrySearch {
  source: string;
  label: string;
  /** the search as it was sent, with its spaces tidied */
  query: string;
  /** hits the source reports; null when it does not say */
  total: number | null;
  items: { title: string; year: string; venue: string; id: string }[];
  /** how the source read the query, where it says */
  read_as: string;
  /** the most hits a run would take from this search */
  limit: number;
  would_take: number | null;
  note: string;
}

/** A key litwik can use: where it is kept and whether one is there. Never the key. */
export interface KeySlot extends KeyState {
  id: string;
  /** the file every wiki shares for this service */
  shared: string;
  /** this wiki has a key file of its own, which it reads first */
  own_file: boolean;
  can_be_shared: boolean;
  /** what Check does, in a sentence */
  check: string;
}

export interface KeyCheck {
  id: string;
  /** true: accepted; false: refused or none on file; null: the service's answer says nothing about the key */
  ok: boolean | null;
  detail: string;
}

export interface SetupItem {
  id: string;
  group: string;
  label: string;
  state: 'ok' | 'missing' | 'optional' | 'unknown';
  detail: string;
  used_for: string;
  /** what to do about it; empty when nothing is needed */
  fix: string;
}

export interface Setup {
  items: SetupItem[];
  counts: Record<string, number>;
  keys: KeySlot[];
  python: string;
  home: string;
}

export interface Seat {
  provider?: string;
  model?: string;
  agent?: string;
}

export interface Settings {
  name: string;
  title: string;
  root: string;
  config: string;
  kb_dir: string;
  db: string;
  has_kb: boolean;
  documents_dir: string;
  models: { embed: string; rerank: string };
  /** whether the wiki layer is built, and whether wiki.toml says so (else it is read from the folder) */
  layers?: { wiki: boolean; chosen: boolean };
  seats: { decision: Seat; reading: Seat; chat: Seat };
  seat_notes: Record<string, string>;
  files: Record<string, { path: string; exists: boolean }>;
  keys: KeyState[];
  note?: string;
}

export interface SourceInfo {
  id: string;
  label: string;
  syntax: string;
  note: string;
  queries: Record<string, string>;
}

export interface Scope {
  path: string;
  exists: boolean;
  topic: string;
  /** the person's own account of the goal and of what to cover and leave out; the rest is drafted from it */
  brief?: string;
  rules: string;
  limits: Record<string, number>;
  sources: SourceInfo[];
  changelog: Record<string, string>;
}

/** A choice the draft leaves open, on the start page: the default is the option the saved rules already follow. */
export interface StartQuestion {
  question: string;
  options: string[];
  default: string;
  why?: string;
}

/** What the start page shows of a wiki that has not been built yet (buildtools.py start_state). */
export interface StartState {
  wiki: { name: string; title: string; builds_wiki: boolean };
  topic: string;
  brief: string;
  /** what the wiki will hold, in plain words, as the agent wrote it at the end of its draft; null until then */
  summary: { made: string; in_scope: string[]; out_of_scope: string[]; examples_in: string[]; examples_out: string[]; questions: StartQuestion[] } | null;
  /** the saved searches, and the records the ones that were tried would bring (a paper found twice counts twice) */
  searches: { count: number; sources: string[]; counted: number; records: number };
  tags: number;
  tag_groups: string[];
  /** the first screening at the decision model; usd is null when its price is the endpoint's own */
  cost: { records: number; tokens: number; provider: string; model: string; usd: number | null; free?: boolean; basis?: string };
  /** the month's limit for everything billed by use, and whether the first screening fits in what is left of it */
  limit?: { monthly_usd: number; spent_usd: number; left_usd: number; fits: boolean };
  /** whether the decision model can be asked yet, and why not */
  decision?: { ready: boolean; why: string };
  /** rules and searches are saved */
  drafted: boolean;
  /** and the summary is written: Start can be pressed */
  ready: boolean;
  /** Start was pressed, or candidates are in */
  started: boolean;
  candidates: number;
}

export interface Question {
  type: 'noul' | 'choice';
  instructions: string;
  criteria: Record<string, string>;
  /** papers that have an answer to this exact wording */
  answered?: number;
}

export interface Facets {
  path: string;
  exists: boolean;
  version: string;
  changes: string;
  questions: Record<string, Question>;
  sets: Record<string, string[]>;
  tag_map: Record<string, string[]>;
  thresholds: Record<string, number>;
  groups: string[];
}

/** A wiki's focus (ties.py): a core topic, and how many core works any other work must be tied to by citation. */
export interface Focus {
  /** ties is above 0 */
  on: boolean;
  /** the core topic's name, for people */
  core: string;
  /** a work with one of these tags is core */
  tags: string[];
  /** 0: no focus applies */
  ties: number;
  /** what else makes a work core, and the papers kept by hand: set in the scope file, counted here */
  questions: number;
  words: boolean;
  keep: number;
}

/** What the saved focus keeps, at its own number of ties and at others (`litwik.ties report --json`). */
export interface FocusReport {
  focus: boolean;
  core_name?: string;
  ties?: number;
  /** works in scope, and how many of them are core */
  works?: number;
  core?: number;
  /** for each number of ties asked about: the works in scope that would stay */
  at?: Record<string, { works: number; wiki: number }>;
}

export interface BuilderState {
  name: string;
  settings: Settings;
  scope: Scope;
  facets: Facets;
}

export interface StepOption {
  /** flag: a switch with no value */
  kind: 'choice' | 'int' | 'float' | 'flag';
  label: string;
  choices?: string[];
  min?: number;
  max?: number;
  default?: number;
}

export interface Step {
  id: string;
  /** the line of an update it belongs to: find, screen, search, wiki, check */
  line: string;
  /** a sub-heading under that line ("Duplicates", "Tags"), or '' */
  group: string;
  label: string;
  about: string;
  calls: string[];
  /** billed by use: it wants a yes first, and is held to the month's limit */
  paid: boolean;
  /** what it rewrites, when it rewrites a lot: it wants a yes first. '' otherwise */
  asks: string;
  /** the option with which it only counts and changes nothing, so that it asks nothing; '' when it has none */
  dry?: string;
  command: string;
  options?: Record<string, StepOption>;
}

export interface Job {
  id: string;
  wiki: string;
  step: string;
  label: string;
  command: string;
  started: string;
  ended: string;
  /** "update" for a step an update started */
  by?: string;
  running: boolean;
  ok: boolean | null;
  returncode: number | null;
  stopped: boolean;
  log?: string;
}

/** One layer of a wiki's knowledge (jobs.py LAYERS): what it holds, what shows it, what it costs, how much is in it. */
export interface Layer {
  id: 'scope' | 'search' | 'wiki';
  title: string;
  about: string;
  shows: string;
  cost: string;
  /** false for the wiki layer of a search-only wiki */
  on: boolean;
  numbers: { label: string; value: number }[];
}

export interface StepGroup {
  /** '' when the line has no sub-headings */
  title: string;
  steps: Step[];
  /** what to ask the chat agent, for work an agent does */
  agent_request: string;
}

/** One of the five lines of an update, with every step that belongs to it. */
export interface StepLine {
  id: string;
  title: string;
  about: string;
  /** the layer it builds; '' for the checks, which concern all of them */
  layer: string;
  numbers: { label: string; value: number }[];
  groups: StepGroup[];
  agent_request: string;
}

export interface Pipeline {
  /** absent from a service older than the app */
  builds_wiki?: boolean;
  /** false: wiki.toml does not say, and builds_wiki was read from the folder (a wiki with pages builds them) */
  wiki_chosen?: boolean;
  layers?: Layer[];
  has_kb: boolean;
  counts: Counts;
  by_source: Record<string, number>;
  decision_seat: Seat;
  keys: KeyState[];
  lines: StepLine[];
  /** why no step can be started by hand just now (an update is running), or '' */
  held: string;
  running: Job | null;
  recent: Job[];
}

async function send<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? null : JSON.stringify(body),
  });
  const data = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) throw new Error(data.error ?? `${response.status} ${response.statusText}`);
  return data;
}

const of = (wiki: string): string => `/api/wikis/${encodeURIComponent(wiki)}`;

export const builderApi = {
  /** default_root: where a new wiki's folder is made when none is given (absent from a service older than the app) */
  wikis: () => send<{ wikis: WikiRow[]; registry: string; default_kb: string; default_root?: string }>('/api/builder/wikis'),
  create: (wiki: { name: string; title: string; folder: string; topic: string; brief?: string; kb_dir: string; wiki_layer: boolean }) =>
    send<WikiRow>('/api/builder/wikis', 'POST', wiki),
  register: (path: string, name: string) => send<WikiRow>('/api/builder/wikis/register', 'POST', { path, name }),
  forget: (name: string) => send<{ forgotten: string; note: string }>(`/api/builder/wikis/${encodeURIComponent(name)}`, 'DELETE'),
  state: (wiki: string) => send<BuilderState>(`${of(wiki)}/builder`),
  saveSettings: (wiki: string, changes: Record<string, unknown>) => send<Settings>(`${of(wiki)}/builder/settings`, 'PUT', changes),
  saveScope: (wiki: string, scope: { topic: string; brief?: string; rules: string; queries: Record<string, Record<string, string>>; limits: Record<string, number>; note: string }) =>
    send<Scope>(`${of(wiki)}/builder/scope`, 'PUT', scope),
  /** the parts of the scope that were edited on Build; a changed topic or rule words an auto-made in-scope question again */
  saveScopeParts: (wiki: string, parts: { topic?: string; brief?: string; rules?: string; queries?: Record<string, Record<string, string>> }) =>
    send<Scope>(`${of(wiki)}/builder/scope`, 'PUT', { ...parts, reword: true, note: '' }),
  saveFacets: (
    wiki: string,
    facets: { questions: Record<string, Question>; sets: Record<string, string[]>; tag_map: Record<string, string[]>; thresholds: Record<string, number>; note: string; version: string },
  ) => send<Facets>(`${of(wiki)}/builder/facets`, 'PUT', facets),
  startState: (wiki: string) => send<StartState>(`${of(wiki)}/builder/start`),
  /** the person pressed Start: the wiki's first update runs, from the searches on */
  begin: (wiki: string) => send<{ update: { id: string; state: string }; state: StartState }>(`${of(wiki)}/builder/start/begin`, 'POST', {}),
  /** the probability at which the decision model's word takes a paper in: the in-scope question's entry among the cuts */
  saveCuts: (wiki: string, thresholds: Record<string, number>, note: string) => send<Facets>(`${of(wiki)}/builder/facets`, 'PUT', { thresholds, note }),
  focus: (wiki: string) => send<Focus>(`${of(wiki)}/builder/focus`),
  saveFocus: (wiki: string, focus: { core: string; tags: string[]; ties: number }) => send<Focus>(`${of(wiki)}/builder/focus`, 'PUT', focus),
  focusReport: (wiki: string, at: number[]) => send<FocusReport>(`${of(wiki)}/builder/focus/report?at=${at.join(',')}`),
  trySearch: (wiki: string, source: string, query: string) => send<TrySearch>(`${of(wiki)}/builder/try-search`, 'POST', { source, query }),
  setup: (wiki: string) => send<Setup>(`${of(wiki)}/builder/setup`),
  saveKey: (wiki: string, slot: string, key: string, where: 'shared' | 'wiki') =>
    send<{ id: string; saved_to: string; in_use: boolean; note: string }>(`${of(wiki)}/builder/keys/${encodeURIComponent(slot)}`, 'PUT', { key, where }),
  checkKey: (wiki: string, slot: string) => send<KeyCheck>(`${of(wiki)}/builder/keys/${encodeURIComponent(slot)}/check`, 'POST', {}),
  pipeline: (wiki: string) => send<Pipeline>(`${of(wiki)}/pipeline`),
  /** confirmed: the yes a billed step, or one that rewrites a lot, wants first */
  start: (wiki: string, step: string, options: Record<string, string | number | boolean>, confirmed = false) =>
    send<Job>(`${of(wiki)}/jobs`, 'POST', { step, options, confirmed }),
  job: (id: string) => send<Job>(`/api/jobs/${id}`),
  stop: (id: string) => send<Job>(`/api/jobs/${id}/stop`, 'POST', {}),
};
