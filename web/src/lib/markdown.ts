/* Render a wiki page (Obsidian-flavoured Markdown) to HTML.

The wiki's pages use [[wikilinks]], ![[image embeds]] and callouts (> [!warning] Title). markdown-it handles
the rest. Raw HTML in a page is not passed through; HTML comments, which Obsidian hides, are taken out first.
Tested in markdown.test.ts. */

import MarkdownIt from 'markdown-it';

export interface PageTarget {
  /** Where a [[slug]] leads inside the app, or null when no such page exists. */
  link: (slug: string) => string | null;
  /** The address of an embedded image file. */
  image: (name: string) => string;
}

const md = new MarkdownIt({ html: false, linkify: true, typographer: false });

/** The service's routes that give pictures: a wiki's figures and assets, and a document's files. */
const PICTURE_ROUTE = /^\/api\/wikis\/[^/]+\/(asset|figure\/image|documents\/[^/]+\/file)$/;

/** Whether a picture's address may be loaded: a picture in the text itself, or one of the service's picture routes, or
    a page of the app (where nothing runs). A picture from another site is not loaded: its address could carry what a
    chat answer was led to put there, and loading it would send that away without a click (the page's
    Content-Security-Policy holds to the same rule, service.py). Nor is any other route of the service: a picture's
    address is fetched without a click, and some routes start work. */
export function ownPicture(src: string): boolean {
  if (/^data:image\//i.test(src)) return true;
  // an encoded slash, backslash or dot, or a backslash, in the path: the service decodes a path before it routes it, so
  // these could spell a route the check below does not see
  if (/%2[fe]|%5c|\\/i.test(src.split(/[?#]/)[0] ?? '')) return false;
  let url: URL;
  try {
    url = new URL(src, 'http://here.invalid/'); // from the top: any '..' climbs no further than a browser's would
  } catch {
    return false;
  }
  if (url.origin !== 'http://here.invalid') return false; // another host, or any scheme
  let path: string;
  try {
    path = decodeURIComponent(url.pathname);
  } catch {
    return false;
  }
  if (path.startsWith('/api/') || path.startsWith('/mcp/')) return PICTURE_ROUTE.test(path);
  return true;
}

const shownImage = md.renderer.rules.image!;
md.renderer.rules.image = (tokens, idx, options, env, self) => {
  const token = tokens[idx]!;
  const src = String(token.attrGet('src') ?? '');
  if (ownPicture(src)) return shownImage(tokens, idx, options, env, self);
  let host = '';
  try {
    host = new URL(src, 'http://localhost').host;
  } catch {
    host = '';
  }
  const alt = self.renderInlineAsText(token.children ?? [], options, env);
  const said = `picture${host ? ` from ${host}` : ''} not shown${alt ? `: ${alt}` : ''}`;
  return `<span class="picture-blocked" title="Pictures from other sites are not loaded here">[${md.utils.escapeHtml(said)}]</span>`;
};

/** The page body without its YAML frontmatter. */
export function stripFrontmatter(text: string): string {
  if (!text.startsWith('---')) return text;
  const end = text.indexOf('\n---', 3);
  if (end < 0) return text;
  const after = text.indexOf('\n', end + 4);
  return after < 0 ? '' : text.slice(after + 1);
}

const FENCE = /^\s*(`{3,}|~{3,})/;
const COMMENT = /<!--[\s\S]*?-->/g;
const INLINE_CODE = /`[^`\n]*`/g;

/** Text with its comments taken out where they are not code. A code span is held aside while the comments go. */
function stripOutsideCode(text: string): string {
  const held: string[] = [];
  return text
    .replace(INLINE_CODE, (code) => `\u0000${held.push(code) - 1}\u0000`)
    .replace(COMMENT, '')
    .replace(/\u0000(\d+)\u0000/g, (_m, i: string) => held[Number(i)] ?? '');
}

/** The text without its HTML comments, as Obsidian shows a page: litwik's generated-region markers
 * (<!-- litwik:generated start: topics -->) and notes left in a page. A comment that fills its line leaves the line
 * empty, so that a list or table above it ends there. Comments inside code fences and code spans are code and stay,
 * and so does a "<!--" that is never closed. */
export function stripComments(text: string): string {
  const out: string[] = [];
  let prose: string[] = [];
  let fence: string | null = null; // the open fence's marker: ``` or ~~~, or longer
  const flush = (): void => {
    if (prose.length) out.push(stripOutsideCode(prose.join('\n')));
    prose = [];
  };
  for (const line of text.split('\n')) {
    const marker = FENCE.exec(line)?.[1];
    if (fence === null) {
      if (marker) {
        flush();
        fence = marker;
        out.push(line);
      } else prose.push(line);
      continue;
    }
    out.push(line);
    // a fence closes on a line of its own character, at least as long, with nothing after it
    if (marker && marker[0] === fence[0] && marker.length >= fence.length && /^\s*[`~]+\s*$/.test(line)) fence = null;
  }
  flush(); // an unclosed fence runs to the end of the page, as Markdown reads it, so what follows it is code
  return out.join('\n');
}

const IMAGE = /\.(jpe?g|png|gif|svg|webp|tiff?)$/i;

/** Turn Obsidian links and embeds into standard Markdown before parsing. Code spans and fences are left alone. */
export function expandWikiSyntax(text: string, target: PageTarget): string {
  const out: string[] = [];
  let fenced = false;
  for (const line of text.split('\n')) {
    if (/^\s*(```|~~~)/.test(line)) {
      fenced = !fenced;
      out.push(line);
      continue;
    }
    if (fenced) {
      out.push(line);
      continue;
    }
    // split on inline code so `[[not a link]]` stays as written
    const parts = line.split(/(`[^`]*`)/);
    out.push(
      parts
        .map((part) => {
          if (part.startsWith('`')) return part;
          return part
            .replace(/!\[\[([^\]|]+?)(?:\|([^\]]*))?\]\]/g, (_m, name: string, alt?: string) => {
              const file = name.trim();
              if (!IMAGE.test(file)) return linkFor(file, alt?.trim() || file, target); // an embedded page: link to it
              return `![${escapeText(alt?.trim() || file)}](${encodeURI(target.image(file))})`;
            })
            .replace(/\[\[([^\]|#]+?)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]/g, (_m, slug: string, alias?: string) =>
              linkFor(slug.trim(), alias?.trim() || slug.trim(), target),
            );
        })
        .join(''),
    );
  }
  return out.join('\n');
}

function escapeText(text: string): string {
  return text.replace(/[[\]\\]/g, '\\$&');
}

function linkFor(slug: string, label: string, target: PageTarget): string {
  const href = target.link(slug);
  // a link to a page that does not exist stays visible, marked as missing
  return href ? `[${escapeText(label)}](${encodeURI(href)})` : `[${escapeText(label)}](#missing:${encodeURIComponent(slug)})`;
}

const CALLOUT = /^<p>\[!(\w+)\]\s*([^\n<]*)(?:\n|<br>)?/;

/** Obsidian callouts: a blockquote whose first line is [!kind] Title. */
function callouts(html: string): string {
  return html.replace(/<blockquote>\s*([\s\S]*?)<\/blockquote>/g, (whole, inner: string) => {
    const m = CALLOUT.exec(inner);
    if (!m) return whole;
    const kind = (m[1] ?? 'note').toLowerCase();
    const title = (m[2] ?? '').trim() || kind[0]!.toUpperCase() + kind.slice(1);
    const rest = inner.replace(CALLOUT, '<p>').replace(/^<p>\s*<\/p>\s*/, '');
    return `<aside class="callout callout--${kind}"><div class="callout__title">${title}</div>${rest}</aside>`;
  });
}

const PASSAGE_ID =
  /(^|[\s(["'*])([a-z0-9]+(?:-[a-z0-9]+)+#(?:p\d+(?:\.\d+)?|a\d+|fig[\w-]+|edfig\d+|table\d+|supp[\w.-]*))(?=$|[\s).,;:"'\]*])/g;

/** Turn bare passage IDs (schneider-2014-corollary-discharge#p12) into links to that passage in the reader.
 * IDs inside code spans, code fences and existing links are left alone. */
export function linkPassageIds(text: string, paperLink: (citekey: string, pid: string) => string): string {
  let fenced = false;
  return text
    .split('\n')
    .map((line) => {
      if (/^\s*(```|~~~)/.test(line)) {
        fenced = !fenced;
        return line;
      }
      if (fenced) return line;
      return line
        .split(/(`[^`]*`|\[[^\]]*\]\([^)]*\))/)
        .map((part) =>
          part.startsWith('`') || part.startsWith('[')
            ? part
            : part.replace(
                PASSAGE_ID,
                (_m, before: string, pid: string) =>
                  `${before}[${pid}](${encodeURI(paperLink(pid.split('#')[0] ?? '', pid)).replace(/#/g, '%23')})`,
              ),
        )
        .join('');
    })
    .join('\n');
}

export function renderPage(markdown: string, target: PageTarget): string {
  const html = md.render(expandWikiSyntax(stripComments(stripFrontmatter(markdown)), target));
  return callouts(html)
    .replace(/<a href="#missing:([^"]*)"/g, '<a class="missing" title="No such page" data-missing="$1"')
    .replace(/<table>/g, '<div class="table-wrap"><table>')
    .replace(/<\/table>/g, '</table></div>')
    .replace(/<a href="(https?:[^"]*)"/g, '<a href="$1" target="_blank" rel="noreferrer"');
}
