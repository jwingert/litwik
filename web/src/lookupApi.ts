/* Identifiers typed or pasted into a search (lookup.py): the works they name among the wiki's candidates, and where
   each stands. Search and the Library show these above their own results. */

import { ApiError, type Work } from './api';

export type IdentifierKind = 'pmid' | 'pmcid' | 'doi' | 'openalex';

/** ingested: in the wiki; included: in scope, not read yet; excluded: screened out; unscreened: found, not screened;
    not-found: not among the candidates. */
export type LookupStatus = 'ingested' | 'included' | 'excluded' | 'unscreened' | 'not-found';

export interface LookupResult {
  kind: IdentifierKind;
  value: string;
  status: LookupStatus;
  /** the record kept for the work, as a work row takes it; null when nothing was found */
  work: Work | null;
  /** the record the identifier named, when it is another version of the work (a preprint, say) */
  via: { id: string; relation: string } | null;
  /** why it was screened out, when it was */
  reason: string;
  screened_by?: string;
}

export interface Lookup {
  identifiers: { kind: IdentifierKind; value: string }[];
  results: LookupResult[];
}

async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, { signal: signal ?? null });
  const data = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) throw new ApiError(response.status, data.error ?? `${response.status} ${response.statusText}`);
  return data;
}

export const lookupApi = {
  find: (wiki: string, q: string, signal?: AbortSignal) => get<Lookup>(`/api/wikis/${encodeURIComponent(wiki)}/lookup?q=${encodeURIComponent(q)}`, signal),
};
