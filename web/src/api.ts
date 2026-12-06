/* Typed access to the litwik service (service.py). Every route is read-only. */

import type { MapPoint } from './lib/map';
import type { FilterChoices, SearchFilters } from './lib/searchFilters';
import type { PdfLinks, WorkPdf } from './pdfsApi';

/** How far a work has come (status.py): known by title and abstract only, full text on disk, searchable, in the wiki. */
export type Stage = 'scope' | 'fulltext' | 'search' | 'wiki';

export interface WorkCounts {
  included: number;
  ingested: number;
  /** how many works stand at each stage (absent from a service older than the app) */
  stages?: Record<Stage, number>;
  with_embedding: number;
  candidates: number;
}

export interface WikiInfo {
  name: string;
  title: string;
  folder: string;
  database: boolean;
  papers?: number;
  passages?: number;
  embed_model: string;
  rerank_model: string;
  mcp: string;
  works: WorkCounts;
  documents_dir: string;
  /** whether this wiki builds the wiki layer (pages) on top of the search; false: search only. Absent from a
      service older than the app, which is read as true. */
  has_wiki?: boolean;
  /** whether its build has begun (candidates are in, or Build was pressed): its Database page, and its Wiki page when
      it builds pages, exist from then on. Absent from a service older than the app. */
  started?: boolean;
  /** the wiki's chat seat: the agent and model the chat pane starts with when none was chosen there */
  chat?: { agent?: string; model?: string };
  /** a lab server wiki this computer is connected to (litwik connect): its reads go to the server */
  remote?: boolean;
  /** whether the wiki can only be read here: a lab server wiki is read-only */
  read_only?: boolean;
  /** the host of the lab server that serves the wiki */
  server?: string;
  /** whether the lab server did not answer when the wikis were listed */
  offline?: boolean;
}

export interface Health {
  status: string;
  version: string;
  models: Record<string, string>;
  wikis: string[];
}

export interface Hit {
  /** a passage of a paper; absent in answers from before the wiki's pages were searchable */
  layer?: 'paper';
  pid: string;
  cite: string;
  journal: string;
  doi: string;
  kind: string;
  section: string;
  text: string;
  score: number;
  relevance?: number;
  label?: string;
  figures_mentioned?: string[];
  /** how much of what the search prefers (tags, years) the hit's paper has, 0 to 1 */
  boosted?: number;
  /** false, and only then sent: the paper was indexed ahead of the wiki and has no source page */
  in_wiki?: boolean;
}

/** One section of one of the wiki's own pages: the wiki's synthesis, not a source. */
export interface WikiHit {
  layer: 'wiki';
  /** wiki:<page>#<section> */
  pid: string;
  /** the page's frontmatter type: concept, debate, source, hub, ... */
  type: string;
  page: string;
  title: string;
  section: string;
  text: string;
  score: number;
  relevance?: number;
}

export interface SearchResult {
  query: string;
  reranked: boolean;
  ms: number;
  hits: (Hit | WikiHit)[];
}

export interface PaperRow {
  citekey: string;
  cite: string;
  title: string;
  journal: string;
  year: number;
  species: string;
  areas: string;
  state_variables: string;
  evidence_basis: string;
  figures_status: string;
}

export interface FigureRef {
  id: string;
  label: string;
  legend_start: string;
  has_image: boolean;
}

export interface Paper extends PaperRow {
  authors: string;
  doi: string;
  pmid: string;
  pmcid: string;
  methods: string;
  abstract: string[];
  figures: FigureRef[];
  n_references: number;
  cites_in_corpus: string[];
  cited_by_in_corpus: string[];
  work: string | null;
  pdf: string | null;
  /** false: indexed ahead of the wiki, with no source page. Absent from a service older than the app. */
  in_wiki?: boolean;
}

export interface Passage {
  pid: string;
  kind: string;
  section: string;
  label: string;
  text: string;
  ord: number;
  has_image: boolean;
  figures: string[];
}

export interface Work {
  id: string;
  title: string;
  first_author: string | null;
  /** every author in order, as the source spells them; in a list the first nine and the last of a longer one. Absent
      from a service older than the app. */
  authors?: string[];
  n_authors?: number;
  year: number | null;
  venue: string | null;
  type: string | null;
  cited_by: number | null;
  doi: string | null;
  pmid: string | null;
  citekey: string | null;
  oa_status: string | null;
  stage?: Stage;
  tags: string[];
  status: string;
  score?: number;
  /** With the "Missing PDFs" filter: where to get the paper's PDF. */
  pdf?: WorkPdf;
  /** With the "Missing full text" filter: where to get the work's PDF, and how many calls on the lab server asked for it. */
  fulltext?: { links: PdfLinks; requests: number };
}

export interface WorkDetail extends Work {
  abstract: string;
  pmcid: string | null;
  links: Record<string, string>;
  basis: string;
  screening: { decision: string | null; reason: string | null; by: string | null; themes: string | null };
  has_embedding: boolean;
  n_cites: number;
  n_cited_by: number;
}

/** The Library's map (workmap.py). `making`: a layout is being made for the works that have no place yet. */
export interface WorkMapData {
  points: MapPoint[];
  unplaced: number;
  with_embedding: number;
  state: 'ready' | 'making' | 'failed';
  error: string;
}

export interface WorkList {
  total: number;
  ranked_by: string;
  items: Work[];
}

export interface Citations {
  cites: Work[];
  cited_by: Work[];
  unresolved: { cites: number; cited_by: number };
}

export interface Reference {
  ref_id: string;
  doi: string;
  pmid: string;
  title: string;
  year: string;
  source: string;
  text: string;
  target: string | null;
  work: Work | null;
}

export interface TagCount {
  tag: string;
  count: number;
}

export interface PageInfo {
  slug: string;
  path: string;
  type: string;
  title: string;
  updated: string;
  tags: string;
}

export interface Page {
  slug: string;
  path: string;
  frontmatter: Record<string, string>;
  markdown: string;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, { signal: signal ?? null });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const body = (await response.json()) as { error?: string };
      if (body.error) message = body.error;
    } catch {
      /* not JSON: keep the status line */
    }
    throw new ApiError(response.status, message);
  }
  return (await response.json()) as T;
}

/** `?a=1&b=2` from the entries that have a value; arrays repeat the key. */
export function query(params: Record<string, string | number | boolean | string[] | undefined | null>): string {
  const out = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    if (Array.isArray(value)) value.forEach((v) => out.append(key, v));
    else out.set(key, String(value));
  }
  const text = out.toString();
  return text ? `?${text}` : '';
}

const wikiBase = (wiki: string): string => `/api/wikis/${encodeURIComponent(wiki)}`;
const seg = encodeURIComponent;

export interface WorkFilters {
  q?: string;
  contains?: string;
  /** part of the name of any author of the work */
  author?: string;
  tags?: string[];
  kind?: string;
  ingested?: boolean;
  year_from?: number;
  year_to?: number;
  sort?: string;
  /** 'missing': only the papers read in full text whose PDF the wiki does not have yet; 'fulltext': only the works known
      by abstract only, most requested first */
  pdf?: string;
  /** only the works that stand at this stage */
  stage?: string;
  limit?: number;
  offset?: number;
}

export const api = {
  health: (signal?: AbortSignal) => get<Health>('/api/health', signal),
  wikis: (signal?: AbortSignal) => get<WikiInfo[]>('/api/wikis', signal),
  search: (
    wiki: string,
    q: string,
    options: { k?: number; rerank?: boolean; paper?: string[]; kind?: string[]; layer?: 'paper' | 'wiki' | 'both'; filters?: SearchFilters },
    signal?: AbortSignal,
  ) =>
    get<SearchResult>(
      `${wikiBase(wiki)}/search${query({ q, k: options.k ?? 10, rerank: options.rerank === false ? 0 : 1, paper: options.paper, kind: options.kind, layer: options.layer, tag: options.filters?.only, prefer: options.filters?.prefer, year_from: options.filters?.from, year_to: options.filters?.to, in_wiki: options.filters?.wikiOnly ? 1 : undefined })}`,
      signal,
    ),
  /** the tags and years a search can be limited to, or put forward */
  searchFilters: (wiki: string, signal?: AbortSignal) => get<FilterChoices>(`${wikiBase(wiki)}/search/filters`, signal),
  papers: (wiki: string, signal?: AbortSignal) => get<PaperRow[]>(`${wikiBase(wiki)}/papers`, signal),
  paper: (wiki: string, citekey: string, signal?: AbortSignal) => get<Paper>(`${wikiBase(wiki)}/papers/${seg(citekey)}`, signal),
  passages: (wiki: string, citekey: string, signal?: AbortSignal) =>
    get<Passage[]>(`${wikiBase(wiki)}/papers/${seg(citekey)}/passages`, signal),
  paperSimilar: (wiki: string, citekey: string, k = 20, signal?: AbortSignal) =>
    get<Work[]>(`${wikiBase(wiki)}/papers/${seg(citekey)}/similar${query({ k })}`, signal),
  references: (wiki: string, citekey: string, signal?: AbortSignal) =>
    get<Reference[]>(`${wikiBase(wiki)}/papers/${seg(citekey)}/references`, signal),
  works: (wiki: string, f: WorkFilters, signal?: AbortSignal) =>
    get<WorkList>(
      `${wikiBase(wiki)}/works${query({ q: f.q, contains: f.contains, author: f.author, tag: f.tags, kind: f.kind, ingested: f.ingested === undefined ? undefined : f.ingested ? 1 : 0, year_from: f.year_from, year_to: f.year_to, sort: f.sort, pdf: f.pdf, stage: f.stage, limit: f.limit ?? 50, offset: f.offset ?? 0 })}`,
      signal,
    ),
  workMap: (wiki: string, signal?: AbortSignal) => get<WorkMapData>(`${wikiBase(wiki)}/works/map`, signal),
  /** which works the Library's filters keep (with `q`: the hundred closest), for the map to light up */
  workMapMatch: (wiki: string, f: WorkFilters, signal?: AbortSignal) =>
    get<{ total: number; ranked_by: string; ids: string[] }>(
      `${wikiBase(wiki)}/works/map/match${query({ q: f.q, contains: f.contains, author: f.author, tag: f.tags, kind: f.kind, year_from: f.year_from, year_to: f.year_to, pdf: f.pdf, stage: f.stage })}`,
      signal,
    ),
  workTags: (wiki: string, signal?: AbortSignal) => get<{ counts: WorkCounts; tags: TagCount[] }>(`${wikiBase(wiki)}/works/tags`, signal),
  work: (wiki: string, id: string, signal?: AbortSignal) => get<WorkDetail>(`${wikiBase(wiki)}/works/${seg(id)}`, signal),
  workSimilar: (wiki: string, id: string, k = 20, signal?: AbortSignal) =>
    get<Work[]>(`${wikiBase(wiki)}/works/${seg(id)}/similar${query({ k })}`, signal),
  workCitations: (wiki: string, id: string, signal?: AbortSignal) => get<Citations>(`${wikiBase(wiki)}/works/${seg(id)}/citations`, signal),
  pages: (wiki: string, signal?: AbortSignal) => get<PageInfo[]>(`${wikiBase(wiki)}/pages`, signal),
  page: (wiki: string, slug: string, signal?: AbortSignal) => get<Page>(`${wikiBase(wiki)}/pages/${seg(slug)}`, signal),
  // addresses the browser loads itself
  figureImage: (wiki: string, figureId: string, max?: number) => `${wikiBase(wiki)}/figure/image${query({ id: figureId, max })}`,
  assetImage: (wiki: string, name: string) => `${wikiBase(wiki)}/asset${query({ name })}`,
  pdf: (wiki: string, citekey: string) => `${wikiBase(wiki)}/papers/${seg(citekey)}/pdf`,
};
