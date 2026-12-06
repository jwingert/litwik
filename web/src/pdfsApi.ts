/* The papers whose PDF a wiki still needs (pdfs.py): the Library's "Missing PDFs" filter, and the links on a paper's
   page. A PDF reaches the wiki through litwik's browser extension (a repository of its own), or by being dropped in
   raw/inbox/; the service files it from there by itself. */

import { ApiError } from './api';

/** missing: no PDF anywhere; waiting: in raw/inbox, about to be filed; extract: filed, but its figures are not yet images. */
export type PdfStatus = 'missing' | 'waiting' | 'extract' | 'filed';

export interface PdfLinks {
  doi?: string;
  open_access?: string;
  pmc?: string;
  europe_pmc?: string;
  pubmed?: string;
}

export interface PdfNeed {
  citekey: string;
  title: string;
  cite: string;
  year: string;
  journal: string;
  doi: string;
  pmid: string;
  pmcid: string;
  figures: string;
  version: string;
  want: string;
  status: PdfStatus;
  note: string;
  preprint_pdf: boolean;
  citations: number;
  cited_on: string[];
  links: PdfLinks;
  /** When the waiting PDF was dropped in raw/inbox under a name of its own: that name, and how the wiki knew it. */
  waiting_file?: string;
  identified?: string;
}

/** A PDF in raw/inbox named for a paper but not the one its page wants: a supplement, or a preprint beside a published
    page (filed too), or the published PDF of a page read from its preprint (left for the agent's upgrade). */
export interface OtherWaiting {
  citekey: string;
  cite: string;
  file: string;
  kind: 'supplement' | 'preprint' | 'published';
  identified?: string;
}

export interface PdfNeeds {
  wiki: string;
  counts: Record<PdfStatus | 'sources', number>;
  items: PdfNeed[];
  others_waiting: OtherWaiting[];
  /** PDFs in raw/inbox that are for no paper of the wiki, or for one whose PDF is there already, with why. */
  inbox_unmatched: { file: string; why: string }[];
  /** Files in raw/inbox that are not PDFs. */
  inbox_other: string[];
  extension_id: string;
  /** PDFs handed over for papers the wiki has not read, waiting to be taken into the search (litwik ahead index). */
  for_search?: number;
  /** The browser extension: its ID, and its page, where getting and installing it is described. */
  extension: { id: string; url: string };
  /** The service filing what lands in raw/inbox: whether it does, what it filed lately, what it had to leave. */
  filing: InboxFiling;
}

export interface InboxFiling {
  on: boolean;
  /** another litwik service on this computer files this wiki's inbox */
  elsewhere?: boolean;
  every?: number;
  looked?: string;
  recent?: { at: string; citekey: string; cite: string; kind: string; file: string; figures: number; figures_value: string }[];
  left?: { file: string; citekey: string; cite: string; why: string }[];
  error?: string;
}

/** What the Library's "Missing PDFs" filter adds to a work: where to get its PDF, and how much the wiki uses it. */
export interface WorkPdf {
  rank: number;
  figures: string;
  links: PdfLinks;
  note: string;
  citations: number;
  cited_on: number;
}

async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, { signal: signal ?? null });
  const data = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) throw new ApiError(response.status, data.error ?? `${response.status} ${response.statusText}`);
  return data;
}

const of = (wiki: string): string => `/api/wikis/${encodeURIComponent(wiki)}`;

export const pdfsApi = {
  needs: (wiki: string, signal?: AbortSignal) => get<PdfNeeds>(`${of(wiki)}/pdfs`, signal),
  one: (wiki: string, citekey: string, signal?: AbortSignal) => get<PdfNeed>(`${of(wiki)}/pdfs/${encodeURIComponent(citekey)}`, signal),
};

/** The links in the order to try them: the publisher's page, then an open-access copy, then PMC, then Europe PMC. */
export const LINK_ORDER: { key: keyof PdfLinks; label: string; title: string }[] = [
  { key: 'doi', label: 'Open source', title: "The paper's page at its publisher (doi.org), where your own access applies" },
  { key: 'open_access', label: 'Open access', title: 'A free copy OpenAlex knows of, often the PDF itself' },
  { key: 'pmc', label: 'PMC', title: "PubMed Central's copy: its PDF link, when it has one" },
  { key: 'europe_pmc', label: 'Europe PMC PDF', title: "Europe PMC's PDF, free to read in the browser; the extension saves it" },
];
