/* Pure helpers for identifier hits: how an identifier is named, and what the app says about the work it found. */

import type { IdentifierKind, LookupResult } from '../lookupApi';

/** An identifier as it is usually written: "PMID 36967108", "DOI 10.1093/...", "PMC10267650", "OpenAlex W4360976106". */
export function identifierLabel(kind: IdentifierKind, value: string): string {
  switch (kind) {
    case 'pmid':
      return `PMID ${value}`;
    case 'doi':
      return `DOI ${value}`;
    case 'openalex':
      return `OpenAlex ${value}`;
    default:
      return value;
  }
}

/** What the app says above the work an identifier found: where it stands and what can be done with it. */
export function hitNote(r: Pick<LookupResult, 'kind' | 'value' | 'status' | 'via' | 'reason'>): string {
  const id = identifierLabel(r.kind, r.value);
  const via = r.via ? ` (another record of this work${r.via.relation ? `, its ${r.via.relation}` : ''})` : '';
  switch (r.status) {
    case 'ingested':
      return `${id}${via}: in the wiki, read in full.`;
    case 'included':
      return `${id}${via}: in scope, not read in full yet. Ingest first puts it at the head of the next weekly run.`;
    case 'excluded':
      return `${id}${via}: screened out of scope${r.reason ? ` (${r.reason})` : ''}. Queued anyway, it is read in full and the reader decides.`;
    case 'unscreened':
      return `${id}${via}: found by discovery, not screened yet. Queued, it is read in full and the reader decides.`;
    default:
      return `${id} is not among this wiki's candidates: discovery has not found it.`;
  }
}
