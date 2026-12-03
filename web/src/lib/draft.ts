/* Helpers for the writer's documents: citations as the document stores them, and text coming in from the chat.

   A citation in draft.html is <span data-cite="key#p7;other-key"></span>: one or more works, each optionally with
   the passage it rests on. In running text (a chat answer, an older Markdown draft) the same thing is written
   [@key#p7; @other-key]. */

import MarkdownIt from 'markdown-it';

import type { CheckedSentence } from '../documentsApi';
import { stripComments } from './markdown';

const md = new MarkdownIt({ html: false, linkify: true, typographer: false });

const KEY = String.raw`[A-Za-z0-9](?:[A-Za-z0-9_:.-]*[A-Za-z0-9])?`;
const ONE = new RegExp(String.raw`(?<![\w.])@(${KEY})(?:#([A-Za-z0-9][A-Za-z0-9_.-]*))?`, 'g');
const GROUP = /\[([^[\]]*@[^[\]]*)\]/g;

export interface Cite {
  key: string;
  pid: string | null;
}

/** "key#p7;other" as its parts. */
export function parseCites(cites: string): Cite[] {
  return cites
    .split(/[;\s]+/)
    .map((part) => part.replace(/^@/, ''))
    .filter(Boolean)
    .map((part) => {
      const [key = '', pid] = part.split('#');
      return { key, pid: pid || null };
    });
}

/** The value of a citation's data-cite: one work, with the passage when it is known. */
export function citeValue(key: string, pid?: string | null): string {
  const passage = pid?.includes('#') ? pid.split('#')[1] : pid;
  return passage ? `${key}#${passage}` : key;
}

/** How a citation reads on the page: "(Schneider et al. 2014; Zhou 2014)". A work with no entry shows its key. */
export function citeLabel(cites: string, labelOf: (key: string) => string | null): string {
  const parts = parseCites(cites).map((c) => labelOf(c.key) ?? `${c.key}?`);
  return parts.length ? `(${parts.join('; ')})` : '(citation)';
}

/** Every citation in a document's HTML, in order. */
export function citesIn(html: string): Cite[] {
  return [...html.matchAll(/data-cite="([^"]*)"/g)].flatMap((m) => parseCites(m[1] ?? ''));
}

/** Every citation in a document's HTML as it is written there (its data-cite value), in the order of the text. */
export function citeValues(html: string): string[] {
  return [...html.matchAll(/data-cite="([^"]*)"/g)].map((m) => (m[1] ?? '').replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&'));
}

/** The citations of a document as its citation style sets them, and its reference list (documents.py makes them). */
export interface StyledCitations {
  /** the citations these were made for, as written (data-cite), in the order of the text */
  cites: string[];
  /** how each reads, as HTML: "(Schneider et al. 2014)", "<sup>3</sup>" */
  html: string[];
  /** the reference list, one entry each, as HTML */
  bibliography: string[];
  title: string;
}

/**
 * What the citation at place `index` of the text shows in the document's style: null when the styled ones were made
 * for other citations (the text has changed since and the new ones are on their way), or there are none.
 */
export function styledCitation(styled: StyledCitations | null, index: number, cites: string): string | null {
  if (!styled || index < 0 || styled.cites[index] !== cites) return null;
  return styled.html[index] || null;
}

function words(html: string): number {
  const text = html.replace(/<[^>]*>/g, ' ').replace(/&[a-z#0-9]+;/gi, ' ');
  return (text.match(/[\p{L}\p{N}][\p{L}\p{N}'’-]*/gu) ?? []).length;
}

/**
 * A document's HTML with its footnotes taken out, and the footnotes. A footnote is a <span data-footnote> that can
 * hold other spans (a citation, coloured text), so its end is found by counting spans, not by a pattern.
 */
export function splitNotes(html: string): { body: string; notes: string[] } {
  const notes: string[] = [];
  const tags = /<span\b[^>]*>|<\/span>/g;
  let body = '';
  let from = 0; // where the text not yet copied to `body` starts
  let depth = 0; // spans open inside the footnote being read
  let start = -1; // where that footnote's own text starts
  for (let m = tags.exec(html); m; m = tags.exec(html)) {
    const opens = m[0] !== '</span>';
    if (start < 0) {
      if (opens && /\sdata-footnote\b/.test(m[0])) {
        body += html.slice(from, m.index);
        start = m.index + m[0].length;
        depth = 0;
      }
    } else if (opens) depth += 1;
    else if (depth > 0) depth -= 1;
    else {
      notes.push(html.slice(start, m.index));
      from = m.index + m[0].length;
      start = -1;
    }
  }
  return { body: body + (start < 0 ? html.slice(from) : ''), notes };
}

/** The words of the text. Footnotes are not counted here: `noteStats` counts them apart. */
export function wordCount(html: string): number {
  return words(splitNotes(html).body);
}

/** How many footnotes a document has, and how many words they hold. */
export function noteStats(html: string): { count: number; words: number } {
  const { notes } = splitNotes(html);
  return { count: notes.length, words: notes.reduce((sum, note) => sum + words(note), 0) };
}

/**
 * Text from the chat (simple Markdown, citations as [@key#p7]) as HTML the editor can take in: bold, italic, lists
 * and headings are kept, and each citation becomes a citation of the document. HTML comments are dropped, as on a
 * wiki page (stripComments); other raw HTML stays text.
 */
export function chatToHtml(text: string): string {
  const rendered = md.render(stripComments(text).trim());
  return rendered.replace(GROUP, (whole, inner: string) => {
    const cites = [...inner.matchAll(ONE)].map((m) => (m[2] ? `${m[1]}#${m[2]}` : (m[1] ?? '')));
    return cites.length ? `<span data-cite="${cites.join(';')}"></span>` : whole;
  });
}

/**
 * What the check found for one sentence, in a line: for the check of a selection, where every sentence gets an
 * answer and not only the ones to look at. A sentence with flags is described by its flags, so it gets no line here.
 */
export function sentenceVerdict(sentence: CheckedSentence, cutoff: number): { tone: 'ok' | 'warn' | ''; text: string } {
  if (sentence.flags.length) return { tone: '', text: '' };
  // each citation is held to the cutoff of the wiki it was cited from; `cutoff` (the check's own) when it names none
  const scored = sentence.citations
    .filter((c) => typeof c.relevance === 'number')
    .map((c) => ({ relevance: c.relevance as number, cutoff: typeof c.cutoff === 'number' ? c.cutoff : cutoff, wiki: c.wiki ?? '' }));
  if (scored.length) {
    const cutoffs = new Set(scored.map((s) => s.cutoff));
    if (cutoffs.size === 1) {
      const weakest = Math.min(...scored.map((s) => s.relevance));
      return { tone: 'ok', text: `Matches what it cites (relevance ${weakest.toFixed(2)}; a clear match starts at ${scored[0]?.cutoff.toFixed(2)}).` };
    }
    const each = scored.map((s) => `relevance ${s.relevance.toFixed(2)}${s.wiki ? ` in ${s.wiki}` : ''}, where a clear match starts at ${s.cutoff.toFixed(2)}`);
    return { tone: 'ok', text: `Matches what it cites (${each.join('; ')}).` };
  }
  if (sentence.citations.length) return { tone: '', text: 'It cites a work that is not read in full text here, so it cannot be checked.' };
  if (sentence.suggestion) return { tone: 'warn', text: 'Not cited. The corpus has a passage on the same thing:' };
  return { tone: 'warn', text: 'Not cited, and nothing in the corpus clearly covers it.' };
}
