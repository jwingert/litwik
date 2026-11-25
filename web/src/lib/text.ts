/* Small pure helpers shared by the views. Tested in text.test.ts. */

import type { Passage, Work } from '../api';

/** 'state/arousal' -> { group: 'state', name: 'arousal' }. A tag without a prefix is its own group. */
export function splitTag(tag: string): { group: string; name: string } {
  const at = tag.indexOf('/');
  return at < 0 ? { group: '', name: tag } : { group: tag.slice(0, at), name: tag.slice(at + 1) };
}

/** '[mouse, ferret]' or 'mouse, ferret' -> ['mouse', 'ferret'] (how frontmatter lists reach the app). */
export function listField(value: string | null | undefined): string[] {
  if (!value) return [];
  return value
    .replace(/^\[|\]$/g, '')
    .split(',')
    .map((s) => s.trim().replace(/^["']|["']$/g, ''))
    .filter(Boolean);
}

/** 'McGinley MJ, David SV, McCormick DA' -> 'McGinley MJ, David SV, McCormick DA' or 'First A, Second B … Last Z'. */
export function authorLine(authors: string, max = 6): string {
  const names = listField(authors);
  if (names.length <= max) return names.join(', ');
  return `${names.slice(0, max - 1).join(', ')} … ${names[names.length - 1] ?? ''}`;
}

/** A work's authors in a row: all of up to four, else the first two and the last (often the senior author) with
    the number in all. '' when only the first author is known, which the short citation already gives. */
export function authorsShort(work: Pick<Work, 'authors' | 'n_authors'>): string {
  const names = work.authors ?? [];
  const total = work.n_authors ?? names.length;
  if (total < 2 || names.length < 2) return '';
  if (total <= 4 && names.length === total) return names.join(', ');
  return `${names.slice(0, 2).join(', ')} … ${names[names.length - 1] ?? ''} (${total})`;
}

/** 'Carsen Stringer' + 2019 -> 'Stringer 2019'; a 'Surname AB' form keeps the surname. */
export function shortCite(work: Pick<Work, 'first_author' | 'year'>): string {
  const author = (work.first_author ?? '').trim();
  if (!author) return work.year ? String(work.year) : '';
  const parts = author.split(/\s+/);
  const last = parts[parts.length - 1] ?? author;
  const initials = /^[A-Z]{1,3}$/.test(last); // PubMed style: 'Poulet JF'
  const surname = initials ? (parts[0] ?? author) : last;
  return work.year ? `${surname} ${work.year}` : surname;
}

export interface Section {
  title: string; // the deepest heading
  path: string[]; // full heading path
  level: number;
  passages: Passage[];
}

/** The kinds of text in a paper's file that the search leaves out, with the heading the reader gives each: a
    peer-review file and the replies to it, and a paper's back matter (funding, contributions, data availability).
    They can still be read here and fetched by ID. */
export const LEFT_OUT: Record<string, string> = { review: 'Peer review and replies', back: 'Back matter' };

export interface LeftOut {
  kind: string;
  title: string;
  passages: Passage[];
}

/** A paper's passages as its own text, and what the search leaves out of it, kind by kind. */
export function ownAndLeftOut(passages: Passage[]): { own: Passage[]; leftOut: LeftOut[] } {
  const own = passages.filter((p) => !Object.hasOwn(LEFT_OUT, p.kind));
  const leftOut = Object.entries(LEFT_OUT)
    .map(([kind, title]) => ({ kind, title, passages: passages.filter((p) => p.kind === kind) }))
    .filter((group) => group.passages.length > 0);
  return { own, leftOut };
}

/** Group a paper's passages (document order) into runs that share a section heading. */
export function sections(passages: Passage[]): Section[] {
  const out: Section[] = [];
  for (const p of passages) {
    const path = p.section ? p.section.split(' > ').map((s) => s.trim()) : [];
    const last = out[out.length - 1];
    if (last && last.path.join('\u0000') === path.join('\u0000')) last.passages.push(p);
    else out.push({ title: path[path.length - 1] ?? '', path, level: Math.max(1, path.length), passages: [p] });
  }
  return out;
}

/** 'citekey#fig2' -> 'Fig. 2', '#edfig3' -> 'Ext. Data Fig. 3', '#figS4' -> 'Fig. S4', '#fig1-supp2' -> 'Fig. 1 supp. 2'. */
export function figureLabel(figureId: string): string {
  const key = figureId.split('#')[1] ?? figureId;
  let m = /^edfig(\d+)$/.exec(key);
  if (m) return `Ext. Data Fig. ${m[1]}`;
  m = /^fig(\d+)-supp(\d+)$/.exec(key);
  if (m) return `Fig. ${m[1]} supp. ${m[2]}`;
  m = /^figS(\d+)$/.exec(key);
  if (m) return `Fig. S${m[1]}`;
  m = /^fig(\d+)$/.exec(key);
  if (m) return `Fig. ${m[1]}`;
  m = /^table(\d+)$/.exec(key);
  if (m) return `Table ${m[1]}`;
  return key;
}

const STOP = new Set(
  ('and are but for from has have its not than that the their then there these this those was were what when where which who ' +
    'with does did how into about can may our out per via').split(' '),
);

/** Split text around the query's words so matches can be marked: whole words only (a plural -s or -es counts),
 * ignoring very short and very common words. */
export function highlight(text: string, queryText: string): { text: string; hit: boolean }[] {
  const words = [...new Set(queryText.toLowerCase().match(/[a-z0-9][a-z0-9-]{2,}/g) ?? [])].filter((w) => !STOP.has(w));
  if (!words.length) return [{ text, hit: false }];
  const pattern = new RegExp(`\\b((?:${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})(?:e?s)?)\\b`, 'gi');
  const out: { text: string; hit: boolean }[] = [];
  let at = 0;
  for (const m of text.matchAll(pattern)) {
    if (m.index > at) out.push({ text: text.slice(at, m.index), hit: false });
    out.push({ text: m[0], hit: true });
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push({ text: text.slice(at), hit: false });
  return out;
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`;
}

/** A wiki page's Markdown as plain words for a search result: links keep their visible text, markup goes. */
export function wikiText(markdown: string): string {
  return markdown
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/!\[\[[^\]]*\]\]/g, ' ')
    .replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, '$2')
    .replace(/\[\[([^\]]+)\]\]/g, '$1')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^\s*>\s*\[!\w+\]\s*/gm, '')
    .replace(/^\s*>\s?/gm, '')
    .replace(/^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/gm, ' ')
    .replace(/\\?\|/g, ' ')
    .replace(/(\*\*|__|\*|`|~~)/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}
