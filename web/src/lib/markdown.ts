/* Render a wiki page (Obsidian-flavoured Markdown) to HTML.

The wiki's pages use [[wikilinks]], ![[image embeds]] and callouts (> [!warning] Title). markdown-it handles
the rest. Raw HTML in a page is not passed through. Tested in markdown.test.ts. */

import MarkdownIt from 'markdown-it';

export interface PageTarget {
  /** Where a [[slug]] leads inside the app, or null when no such page exists. */
  link: (slug: string) => string | null;
  /** The address of an embedded image file. */
  image: (name: string) => string;
}

const md = new MarkdownIt({ html: false, linkify: true, typographer: false });

/** The page body without its YAML frontmatter. */
export function stripFrontmatter(text: string): string {
  if (!text.startsWith('---')) return text;
  const end = text.indexOf('\n---', 3);
  if (end < 0) return text;
  const after = text.indexOf('\n', end + 4);
  return after < 0 ? '' : text.slice(after + 1);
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

export function renderPage(markdown: string, target: PageTarget): string {
  const html = md.render(expandWikiSyntax(stripFrontmatter(markdown), target));
  return callouts(html)
    .replace(/<a href="#missing:([^"]*)"/g, '<a class="missing" title="No such page" data-missing="$1"')
    .replace(/<table>/g, '<div class="table-wrap"><table>')
    .replace(/<\/table>/g, '</table></div>')
    .replace(/<a href="(https?:[^"]*)"/g, '<a href="$1" target="_blank" rel="noreferrer"');
}
