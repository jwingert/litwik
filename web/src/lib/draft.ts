/* Helpers for the writer's documents: citations as the document stores them, and text coming in from the chat.

   A citation in draft.html is <span data-cite="key#p7;other-key"></span>: one or more works, each optionally with
   the passage it rests on. In running text (a chat answer, an older Markdown draft) the same thing is written
   [@key#p7; @other-key]. */

import MarkdownIt from 'markdown-it';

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

export function wordCount(html: string): number {
  const text = html.replace(/<[^>]*>/g, ' ').replace(/&[a-z#0-9]+;/gi, ' ');
  return (text.match(/[\p{L}\p{N}][\p{L}\p{N}'’-]*/gu) ?? []).length;
}

/**
 * Text from the chat (simple Markdown, citations as [@key#p7]) as HTML the editor can take in: bold, italic, lists
 * and headings are kept, and each citation becomes a citation of the document.
 */
export function chatToHtml(text: string): string {
  const rendered = md.render(text.trim());
  return rendered.replace(GROUP, (whole, inner: string) => {
    const cites = [...inner.matchAll(ONE)].map((m) => (m[2] ? `${m[1]}#${m[2]}` : (m[1] ?? '')));
    return cites.length ? `<span data-cite="${cites.join(';')}"></span>` : whole;
  });
}
