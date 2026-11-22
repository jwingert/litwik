/* The writer's routes (documents.py): documents, their bibliography and figures, checking and export. */

import type { Hit } from './api';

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
}

export interface DocumentFull {
  id: string;
  title: string;
  created: string;
  style: string;
  template: string;
  path: string;
  markdown: string;
  stamp: string;
  refs: RefEntry[];
  figures: string[];
  context: string[];
  can_export: { docx: boolean; pdf: boolean };
  conflict?: boolean;
}

export interface SaveResult {
  id: string;
  stamp: string;
  conflict: boolean;
  title: string;
  style: string;
  markdown?: string;
}

export interface CheckedCitation {
  key: string;
  in_corpus: boolean;
  in_bibliography: boolean;
  pid?: string;
  relevance?: number;
  suggested?: boolean;
  note?: string;
}

export interface CheckedSentence {
  sentence: string;
  citations: CheckedCitation[];
  flags: string[];
  suggestion: (Hit & { relevance: number }) | null;
}

export interface CheckReport {
  cutoff: number;
  sentences: CheckedSentence[];
  summary: { sentences: number; cited: number; flagged: number; could_cite: number };
}

export interface ExportResult {
  name: string;
  warnings: string[];
  path: string;
  url: string;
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

const root = (wiki: string): string => `/api/wikis/${encodeURIComponent(wiki)}/documents`;
const one = (wiki: string, doc: string): string => `${root(wiki)}/${encodeURIComponent(doc)}`;

export const documentsApi = {
  list: (wiki: string) => send<{ folder: string; documents: DocumentRow[] }>(root(wiki)),
  create: (wiki: string, title: string) => send<DocumentFull>(root(wiki), 'POST', { title }),
  get: (wiki: string, doc: string) => send<DocumentFull>(one(wiki, doc)),
  save: (wiki: string, doc: string, markdown: string, stamp: string | null, changes: { title?: string; style?: string } = {}) =>
    send<SaveResult>(one(wiki, doc), 'PUT', { markdown, stamp, ...changes }),
  cite: (wiki: string, doc: string, source: { citekey?: string; work?: string; doi?: string }) =>
    send<RefEntry>(`${one(wiki, doc)}/cite`, 'POST', source),
  addFigure: (wiki: string, doc: string, source: { figure?: string; name?: string; data?: string }) =>
    send<{ file: string; markdown: string }>(`${one(wiki, doc)}/figures`, 'POST', source),
  check: (wiki: string, doc: string) => send<CheckReport>(`${one(wiki, doc)}/check`, 'POST', {}),
  export: (wiki: string, doc: string, format: 'docx' | 'pdf') => send<ExportResult>(`${one(wiki, doc)}/export`, 'POST', { format }),
  fileUrl: (wiki: string, doc: string, path: string) => `${one(wiki, doc)}/file?path=${encodeURIComponent(path)}`,
};
