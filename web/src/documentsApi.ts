/* The writer's routes (documents.py): documents, their bibliography and figures, checking and export. */

import type { Hit, Work } from './api';
import type { PageSetup } from './lib/page';
import { headersFor } from './lib/request';

export interface DocumentRow {
  id: string;
  title: string;
  words: number;
  citations: number;
  updated: string;
}

export interface RefEntry {
  key: string;
  label: string;
  title: string;
  incomplete: boolean;
  /** the wiki the work was cited from, and its citekey there (refs.json "wiki" and "citekey") */
  wiki: string;
  citekey: string;
}

export interface DocumentFull {
  id: string;
  title: string;
  created: string;
  style: string;
  template: string;
  path: string;
  /** the document as the editor writes it (richdoc.py describes the format) */
  html: string;
  page: PageSetup;
  stamp: string;
  refs: RefEntry[];
  figures: string[];
  context: string[];
  /** folders of the user's own working files linked to this document (linked.py) */
  folders: LinkedFolder[];
  can_export: { docx: boolean; pdf: boolean };
  /** exports/<doc>.docx is rebuilt by itself once the draft has not changed for 30 s (docxcopy.py) */
  docx_copy: boolean;
  docx_copy_state: 'off' | 'waiting' | 'current' | 'warnings' | 'open' | 'failed';
  /** what the last rebuild of the copy left out, when docx_copy_state is 'warnings' */
  docx_copy_warnings: string[];
  /** the relevance from which the corpus clearly covers a statement */
  cutoff: number;
  conflict?: boolean;
}

/** What an import from Word says: the file it was made from, and what was not carried over as it was. */
export interface Imported {
  file: string;
  notes: string[];
  pictures: number;
}

export interface LinkedFolder {
  name: string;
  path: string;
  /** false when the folder is no longer there (a drive that is not connected, a folder renamed), or may not be linked */
  exists: boolean;
  /** why the folder may not be linked (a drive, the home folder, a program's own folder, a network share) */
  refused?: string;
}

/** One file of a linked folder, named "<folder name>/<path inside it>". */
export interface LinkedFile {
  file: string;
  kind: 'picture' | 'text' | 'notebook' | 'pdf' | 'word' | 'other';
  size: number;
  modified: number;
}

export interface LinkedListing {
  folders: LinkedFolder[];
  files: LinkedFile[];
  /** the folders hold more files than are listed */
  more: boolean;
}

/** Passages that could be cited for a claim, each with how well it fits, and works close by abstract. */
export interface Support {
  claim: string;
  cutoff: number;
  passages: (Hit & { citekey: string; relevance: number; fit: 'strong' | 'plausible' | 'weak'; in_bibliography: boolean })[];
  works: Work[];
}

export interface Version {
  name: string;
  at: string;
  why: string;
  words: number;
}

export interface SaveResult {
  id: string;
  stamp: string;
  conflict: boolean;
  title: string;
  style: string;
  page: PageSetup;
  html?: string;
  folders?: LinkedFolder[];
  docx_copy: boolean;
}

export interface CheckedCitation {
  key: string;
  in_corpus: boolean;
  in_bibliography: boolean;
  pid?: string;
  relevance?: number;
  suggested?: boolean;
  note?: string;
  /** the wiki the work was cited from, where it is checked */
  wiki?: string;
  /** that wiki's cutoff, which this citation is held to; null when the wiki is not on this computer */
  cutoff?: number | null;
}

export interface CheckedSentence {
  sentence: string;
  citations: CheckedCitation[];
  flags: string[];
  suggestion: (Hit & { relevance: number }) | null;
}

export interface CheckReport {
  /** the whole draft, or the part that was asked about (the selected sentences, or the paragraph the cursor is in) */
  scope?: 'document' | 'selection';
  cutoff: number;
  sentences: CheckedSentence[];
  summary: { sentences: number; cited: number; flagged: number; could_cite: number };
}

/** The citations of a document as its citation style sets them, and its reference list. */
export interface CitationPreview {
  style: string;
  /** the citations it was made for, as written, in the order of the text */
  cites: string[];
  /** how each reads, as HTML */
  citations: string[];
  bibliography: string[];
  title: string;
  /** false: Pandoc was not found, and the citations are in a plain form */
  processor: boolean;
  notes: string[];
}

export interface ExportResult {
  name: string;
  warnings: string[];
  path: string;
  url: string;
}

/* Rounds of review in Word: what was sent, the copies that came back, what was decided on each change. */

export interface DiffRun {
  op: 'same' | 'del' | 'ins';
  text: string;
}

/** 'in part': what had a certain place was merged, the rest is named for the author; 'by hand': nothing could be placed */
export type Outcome = 'accepted' | 'in part' | 'rejected' | 'resolved' | 'by hand';

export interface ReviewItem {
  id: string;
  kind: 'edit' | 'added' | 'removed' | 'comment' | 'equation';
  unit?: string | null;
  /** an equation item: which equation of the paragraph changed (0 = the first), null when equations were added or removed */
  index?: number | null;
  after?: string | null;
  author: string;
  date: string;
  /** the paragraph the item is at, as it was sent (its place in the draft comes from `marks`) */
  where: string;
  /** an equation item's LaTeX: null when there is none (index null) or, for revised, when Word's equation could not be read */
  sent?: string | null;
  revised?: string | null;
  diff?: DiffRun[];
  /** an edit made without change tracking, found by comparing with what was sent */
  untracked?: boolean;
  tracked?: boolean;
  text?: string;
  quote?: string;
  structural?: boolean;
  /** the item is about a footnote's text */
  note?: boolean;
  /** a comment: the part of its paragraph's text, as it was sent, that it is on (missing in older records) */
  start?: number;
  end?: number;
}

/** Where an item of a returned copy is in the draft as it stands. Places are counted in units of the block's text (see
    editor/reviewmarks.ts). */
export interface Mark {
  /** the block's id; null when it has none (or, with `after`, before the first block) */
  block: string | null;
  /** how many units the block has */
  size: number;
  runs: { from: number; to: number; new: string }[];
  /** the block itself is the change */
  whole: boolean;
  /** a new paragraph comes after the block */
  after: boolean;
  /** why the item, or a part of it, has no certain place */
  why: string;
}

export interface ReviewDecision {
  outcome: Outcome;
  why: string;
  at: string;
  /** its change is in the draft */
  applied?: boolean;
}

export interface ReturnedCopy {
  file: string;
  name: string;
  received: string;
  items: ReviewItem[];
  decisions: Record<string, ReviewDecision>;
  /** words at a paragraph's end that only repeat its own ending: left out of the items */
  repeats?: { unit: string; text: string }[];
}

export interface ReviewRound {
  n: number;
  sent: string;
  note: string;
  file: string;
  tracked: boolean;
  returned: ReturnedCopy[];
}

export interface RoundRow {
  n: number;
  sent: string;
  note: string;
  file: string;
  tracked: boolean;
  returned: { name: string; received: string; items: number; open: number }[];
  open: number;
  /** the round's copy in the document's share/ folder ('share/<doc>-round-N.docx'), '' for a round sent before there was one */
  shared: string;
}

export interface SentRound {
  n: number;
  file: string;
  path: string;
  units: number;
  warnings: string[];
  url: string;
  /** the copy written to the document's share/ folder, for a co-author to edit in place */
  shared: string;
}

/** What a check of the shared copies found for one round: its share file and what became of it. */
export type SharedRound = { n: number; file: string } & ({ state: 'missing' | 'unchanged' | 'seen' } | { state: 'taken'; returned: number; items: number } | { state: 'unreadable'; why: string });

export interface SharedCheck {
  rounds: SharedRound[];
}

export interface Decided {
  item: string;
  outcome: Outcome | '';
  why: string;
  stamp: string;
  html: string;
}

export type Decision = 'accept' | 'reject' | 'resolve' | 'reopen';

async function send<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: headersFor(body),
    body: body === undefined ? null : JSON.stringify(body),
  });
  const data = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) throw new Error(data.error ?? `${response.status} ${response.statusText}`);
  return data;
}

const root = (wiki: string): string => `/api/wikis/${encodeURIComponent(wiki)}/documents`;
const one = (wiki: string, doc: string): string => `${root(wiki)}/${encodeURIComponent(doc)}`;

export const documentsApi = {
  list: (wiki: string) => send<{ folder: string; documents: DocumentRow[] }>(root(wiki)),
  /** Set the one documents folder, for every wiki (an empty `dir` goes back to the default); the wikis not read again are named. */
  setFolder: (dir: string) => send<{ folder: string; not_reloaded: string[] }>('/api/documents/folder', 'PUT', { dir }),
  create: (wiki: string, title: string) => send<DocumentFull>(root(wiki), 'POST', { title }),
  /** A new document made from a Word file (.docx), sent as base64. */
  importWord: (wiki: string, name: string, data: string) => send<DocumentFull & { imported: Imported }>(`${root(wiki)}/import`, 'POST', { name, data }),
  get: (wiki: string, doc: string) => send<DocumentFull>(one(wiki, doc)),
  /** `html` null changes only the settings (title, citation style, page setup). */
  save: (wiki: string, doc: string, html: string | null, stamp: string | null, changes: { title?: string; style?: string; page?: PageSetup; folders?: { name?: string; path: string }[]; docx_copy?: boolean } = {}) =>
    send<SaveResult>(one(wiki, doc), 'PUT', { html, stamp, ...changes }),
  /** The files of the folders linked to a document. */
  linked: (wiki: string, doc: string) => send<LinkedListing>(`${one(wiki, doc)}/linked`),
  /** A linked picture, no larger than `side` pixels when given (a TIFF or a PDF's first page comes as a picture a browser shows). */
  linkedUrl: (wiki: string, doc: string, file: string, side = 0) => `${one(wiki, doc)}/linked/file?file=${encodeURIComponent(file)}${side ? `&side=${side}` : ''}`,
  /** The system's own dialog to choose a folder, opened on this computer by the service. '' when it is cancelled. */
  chooseFolder: (start = '') => send<{ path: string }>('/api/choose-folder', 'POST', { start }),
  cite: (wiki: string, doc: string, source: { citekey?: string; work?: string; doi?: string }) =>
    send<Omit<RefEntry, 'wiki' | 'citekey'>>(`${one(wiki, doc)}/cite`, 'POST', source),
  addFigure: (wiki: string, doc: string, source: { figure?: string; name?: string; data?: string; linked?: string }) =>
    /** `width`: the share of the text width the picture takes at its own size, within the page (figsize.py) */
    send<{ file: string; caption: string; width?: number }>(`${one(wiki, doc)}/figures`, 'POST', source),
  /** Check the draft's sentences against the corpus: all of them, or those of `part` (blocks by id, and the selected text). */
  check: (wiki: string, doc: string, part?: { blocks: string[]; text: string }) => send<CheckReport>(`${one(wiki, doc)}/check`, 'POST', part ?? {}),
  export: (wiki: string, doc: string, format: 'docx' | 'pdf') => send<ExportResult>(`${one(wiki, doc)}/export`, 'POST', { format }),
  /** How these citations (as written, in the order of the text) and the reference list read in the document's citation style. */
  citations: (wiki: string, doc: string, cites: string[]) => send<CitationPreview>(`${one(wiki, doc)}/citations`, 'POST', { citations: cites }),
  fileUrl: (wiki: string, doc: string, path: string) => `${one(wiki, doc)}/file?path=${encodeURIComponent(path)}`,

  support: (wiki: string, doc: string, claim: string) => send<Support>(`${one(wiki, doc)}/support`, 'POST', { claim }),
  history: (wiki: string, doc: string) => send<Version[]>(`${one(wiki, doc)}/history`),
  restore: (wiki: string, doc: string, name: string) => send<DocumentFull>(`${one(wiki, doc)}/history/restore`, 'POST', { name }),
  /** The address and body of a save, for a last write as the page closes. */
  saveRequest: (wiki: string, doc: string, html: string, stamp: string | null) => ({ url: one(wiki, doc), body: JSON.stringify({ html, stamp }) }),
  rounds: (wiki: string, doc: string) => send<RoundRow[]>(`${one(wiki, doc)}/reviews`),
  sendRound: (wiki: string, doc: string, note: string, tracked: boolean) => send<SentRound>(`${one(wiki, doc)}/reviews`, 'POST', { note, tracked }),
  round: (wiki: string, doc: string, n: number) => send<ReviewRound>(`${one(wiki, doc)}/reviews/${n}`),
  /** A reviewed copy that came back; the service files it under the round it was made from. */
  returned: (wiki: string, doc: string, name: string, data: string) => send<ReviewRound>(`${one(wiki, doc)}/reviews/returned`, 'POST', { name, data }),
  /** Take in each shared copy that changed since it was sent and was not taken in before. */
  checkShared: (wiki: string, doc: string) => send<SharedCheck>(`${one(wiki, doc)}/reviews/shared`, 'POST', {}),
  /** Where each item of a returned copy is in the draft as saved, and that draft's stamp. */
  marks: (wiki: string, doc: string, n: number, returned: number) => send<{ stamp: string; marks: Record<string, Mark> }>(`${one(wiki, doc)}/reviews/${n}/marks?returned=${returned}`),
  decide: (wiki: string, doc: string, n: number, returned: number, item: string, decision: Decision) =>
    send<Decided>(`${one(wiki, doc)}/reviews/${n}/decide`, 'POST', { returned, item, decision }),
  roundUrl: (wiki: string, doc: string, round: { n: number; file: string }) =>
    `${one(wiki, doc)}/file?path=${encodeURIComponent(round.file.startsWith('reviews/') ? round.file : `reviews/round-${round.n}/${round.file}`)}&download=1&as=${encodeURIComponent(`${doc}-round-${round.n}.docx`)}`,
};
