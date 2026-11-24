/* What a search is limited to ("only") and what it puts a little forward ("prefer"): the papers' tags and years. Kept in
   the search page's address, so a link or a reload keeps them. Tested in searchFilters.test.ts. */

import { splitTag } from './text';

export interface SearchFilters {
  only: string[];
  prefer: string[];
  from?: number;
  to?: number;
  /** only papers that have a source page: leaves out the papers indexed ahead of the wiki */
  wikiOnly?: boolean;
}

/** What the service says a search can be limited to: for each field, its tags with how many papers carry each. */
export interface FilterChoices {
  fields: Record<string, Record<string, number>>;
  years: [number, number] | null;
  /** how many indexed papers have a source page ("true") and how many were indexed ahead of the wiki ("false") */
  in_wiki?: { true: number; false: number };
}

export type FilterMode = 'prefer' | 'only';

const FIELD_ORDER = ['species', 'area', 'state', 'cell', 'mod', 'method'];

function year(text: string | null): number | undefined {
  const n = Number(text ?? '');
  return Number.isInteger(n) && n > 1500 && n < 2200 ? n : undefined;
}

export function readFilters(params: URLSearchParams): SearchFilters {
  const only = [...new Set(params.getAll('tag'))];
  const from = year(params.get('from'));
  const to = year(params.get('to'));
  return {
    only,
    prefer: [...new Set(params.getAll('prefer'))].filter((t) => !only.includes(t)),
    ...(from ? { from } : {}),
    ...(to ? { to } : {}),
    ...(params.get('in_wiki') === '1' ? { wikiOnly: true } : {}),
  };
}

/** The address's parameters with these filters in place of those it had; the query and anything else stays. */
export function writeFilters(params: URLSearchParams, filters: SearchFilters): URLSearchParams {
  const next = new URLSearchParams(params);
  for (const key of ['tag', 'prefer', 'from', 'to', 'in_wiki']) next.delete(key);
  filters.only.forEach((t) => next.append('tag', t));
  filters.prefer.forEach((t) => next.append('prefer', t));
  if (filters.from) next.set('from', String(filters.from));
  if (filters.to) next.set('to', String(filters.to));
  if (filters.wikiOnly) next.set('in_wiki', '1');
  return next;
}

/** A click on a tag: chosen in this mode, or, when it was chosen already, no longer. */
export function toggleTag(filters: SearchFilters, tag: string, mode: FilterMode): SearchFilters {
  const had = filters.only.includes(tag) || filters.prefer.includes(tag);
  const without = { ...filters, only: filters.only.filter((t) => t !== tag), prefer: filters.prefer.filter((t) => t !== tag) };
  if (had) return without;
  return mode === 'only' ? { ...without, only: [...without.only, tag] } : { ...without, prefer: [...without.prefer, tag] };
}

/** Whether the search leaves papers out (and with them the wiki's pages, which have no tags of this kind). */
export function limits(filters: SearchFilters): boolean {
  return filters.only.length > 0 || filters.from !== undefined || filters.to !== undefined;
}

export function countOf(filters: SearchFilters): number {
  return filters.only.length + filters.prefer.length + (filters.from ? 1 : 0) + (filters.to ? 1 : 0) + (filters.wikiOnly ? 1 : 0);
}

/** The fields in a steady order, each with its tags, most papers first. */
export function choiceGroups(choices: FilterChoices | undefined): { field: string; tags: { tag: string; count: number }[] }[] {
  const fields = Object.keys(choices?.fields ?? {});
  const rank = (f: string): number => (FIELD_ORDER.includes(f) ? FIELD_ORDER.indexOf(f) : FIELD_ORDER.length);
  return fields
    .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b))
    .map((field) => ({
      field,
      tags: Object.entries(choices?.fields[field] ?? {})
        .map(([name, count]) => ({ tag: `${field}/${name}`, count }))
        .sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag)),
    }));
}

function names(tags: string[], joiner: string): string {
  const shown = tags.map((t) => splitTag(t).name);
  if (shown.length < 2) return shown.join('');
  return `${shown.slice(0, -1).join(', ')} ${joiner} ${shown[shown.length - 1] ?? ''}`;
}

/** The filters in a sentence: "Only papers tagged mouse or rat, and a1, from 2015. Papers tagged v1 a little forward." */
export function describeFilters(filters: SearchFilters): string {
  const byField = new Map<string, string[]>();
  for (const t of filters.only) byField.set(splitTag(t).group, [...(byField.get(splitTag(t).group) ?? []), t]);
  const tagged = [...byField.values()].map((tags) => names(tags, 'or')).join(', and ');
  const years =
    filters.from && filters.to ? `from ${filters.from} to ${filters.to}` : filters.from ? `from ${filters.from}` : filters.to ? `up to ${filters.to}` : '';
  const parts: string[] = [];
  if (tagged || years) parts.push(`Only papers ${[tagged ? `tagged ${tagged}` : '', years].filter(Boolean).join(', ')}.`);
  if (filters.wikiOnly) parts.push('Only papers the wiki has a page for.');
  if (filters.prefer.length) parts.push(`Papers tagged ${names(filters.prefer, 'and')} a little forward.`);
  return parts.join(' ');
}
