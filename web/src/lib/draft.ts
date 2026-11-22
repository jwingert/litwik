/* A draft's preview: Pandoc-style citations become readable chips, embedded images load from the document's
folder. Pure functions, tested in draft.test.ts. */

import MarkdownIt from 'markdown-it';

const md = new MarkdownIt({ html: false, linkify: true, typographer: false });

const KEY = String.raw`[A-Za-z0-9](?:[A-Za-z0-9_:.-]*[A-Za-z0-9])?`;
const ONE = new RegExp(String.raw`(?<![\w.])@(${KEY})(?:#([A-Za-z0-9][A-Za-z0-9_.-]*))?`, 'g');
const GROUP = /\[([^[\]]*@[^[\]]*)\]/g;
const OPEN = '';
const CLOSE = '';

export interface Citation {
  key: string;
  pid: string | null; // the passage part, e.g. 'p12'
}

/** Every citation in a draft, in order. Code spans and fences are skipped, as the backend does. */
export function citationsIn(markdown: string): Citation[] {
  const out: Citation[] = [];
  let fenced = false;
  for (const line of markdown.split('\n')) {
    if (/^\s*(```|~~~)/.test(line)) {
      fenced = !fenced;
      continue;
    }
    if (fenced) continue;
    for (const part of line.split(/(`[^`]*`)/)) {
      if (part.startsWith('`')) continue;
      for (const m of part.matchAll(ONE)) out.push({ key: m[1] ?? '', pid: m[2] ?? null });
    }
  }
  return out;
}

/** The Markdown for citing one work, with the passage it rests on when there is one. */
export function citationText(key: string, pid?: string | null): string {
  const part = pid ? `#${pid.includes('#') ? pid.split('#')[1] : pid}` : '';
  return `[@${key}${part}]`;
}

export interface DraftTarget {
  /** A short label for a key ('Schneider et al. 2014'), or null when the key is not known. */
  label: (key: string) => string | null;
  /** Where a citation leads in the app: the reader at the passage, or the paper, or null. */
  link: (citation: Citation) => string | null;
  /** The address of a file in the document's folder (figures/x.png). */
  file: (path: string) => string;
}

function escapeHtml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

/** Replace each bracketed citation group with a placeholder, so that Markdown parsing cannot disturb it. */
function liftCitations(markdown: string, target: DraftTarget): { text: string; chips: string[] } {
  const chips: string[] = [];
  let fenced = false;
  const text = markdown
    .split('\n')
    .map((line) => {
      if (/^\s*(```|~~~)/.test(line)) {
        fenced = !fenced;
        return line;
      }
      if (fenced) return line;
      return line
        .split(/(`[^`]*`)/)
        .map((part) =>
          part.startsWith('`')
            ? part
            : part.replace(GROUP, (whole, inner: string) => {
                const cites = [...inner.matchAll(ONE)];
                if (!cites.length) return whole;
                const html = cites
                  .map((m) => {
                    const citation = { key: m[1] ?? '', pid: m[2] ?? null };
                    const label = target.label(citation.key);
                    const href = target.link(citation);
                    const cls = `cite${label ? '' : ' cite--unknown'}${citation.pid ? ' cite--anchored' : ''}`;
                    const title = `${citation.key}${citation.pid ? `#${citation.pid}` : ''}${label ? '' : ' (not in the bibliography)'}`;
                    const body = escapeHtml(label ?? citation.key);
                    return href
                      ? `<a class="${cls}" href="${escapeHtml(href)}" title="${escapeHtml(title)}">${body}</a>`
                      : `<span class="${cls}" title="${escapeHtml(title)}">${body}</span>`;
                  })
                  .join('; ');
                chips.push(`<span class="cites">(${html})</span>`);
                return `${OPEN}${chips.length - 1}${CLOSE}`; // private-use characters: Markdown leaves them as they are
              }),
        )
        .join('');
    })
    .join('\n');
  return { text, chips };
}

/** The draft as HTML for the preview pane. */
export function renderDraft(markdown: string, target: DraftTarget): string {
  const { text, chips } = liftCitations(markdown, target);
  return md
    .render(text)
    .replace(new RegExp(`${OPEN}(\\d+)${CLOSE}`, 'g'), (_m, i: string) => chips[Number(i)] ?? '')
    .replace(/<p><img src="([^"]*)" alt="([^"]*)"[^>]*><\/p>/g, (_m, src: string, alt: string) => {
      const address = /^[a-z]+:|^\//i.test(src) ? src : target.file(decodeURIComponent(src));
      return `<figure class="draftfig"><img src="${escapeHtml(address)}" alt=""><figcaption>${alt}</figcaption></figure>`;
    })
    .replace(/<table>/g, '<div class="table-wrap"><table>')
    .replace(/<\/table>/g, '</table></div>')
    .replace(/<a href="(https?:[^"]*)"/g, '<a href="$1" target="_blank" rel="noreferrer"');
}

/** Words in the draft, not counting citation keys, code or image syntax. */
export function wordCount(markdown: string): number {
  const prose = markdown
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(GROUP, ' ')
    .replace(/[#*_>`|-]/g, ' ');
  return (prose.match(/[\p{L}\p{N}][\p{L}\p{N}'’-]*/gu) ?? []).length;
}
