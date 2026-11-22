import { describe, expect, it } from 'vitest';

import { expandWikiSyntax, renderPage, stripFrontmatter } from './markdown';

const target = {
  link: (slug: string) => (['overview', 'schneider-2014-corollary-discharge'].includes(slug) ? `/ac/wiki/${slug}` : null),
  image: (name: string) => `/api/wikis/ac/asset?name=${name}`,
};

describe('wiki page rendering', () => {
  it('removes the frontmatter and keeps the body', () => {
    expect(stripFrontmatter('---\ntype: concept\ntitle: T\n---\n\n# T\n')).toBe('\n# T\n');
    expect(stripFrontmatter('# No frontmatter')).toBe('# No frontmatter');
    expect(stripFrontmatter('---\nnever closed')).toBe('---\nnever closed');
  });

  it('turns wikilinks into links inside the app, with or without an alias', () => {
    const out = expandWikiSyntax('See [[overview]] and [[schneider-2014-corollary-discharge|Schneider 2014]].', target);
    expect(out).toBe('See [overview](/ac/wiki/overview) and [Schneider 2014](/ac/wiki/schneider-2014-corollary-discharge).');
  });

  it('marks a link to a page that does not exist', () => {
    expect(renderPage('[[no-such-page]]', target)).toContain('class="missing"');
    expect(renderPage('[[no-such-page]]', target)).toContain('data-missing="no-such-page"');
  });

  it('turns image embeds into images served by the wiki', () => {
    const html = renderPage('![[schneider-2014-corollary-discharge-fig2.jpg]]', target);
    expect(html).toContain('<img src="/api/wikis/ac/asset?name=schneider-2014-corollary-discharge-fig2.jpg"');
  });

  it('leaves wiki syntax alone inside code', () => {
    expect(expandWikiSyntax('`[[overview]]` and [[overview]]', target)).toBe('`[[overview]]` and [overview](/ac/wiki/overview)');
    expect(expandWikiSyntax('```\n[[overview]]\n```', target)).toBe('```\n[[overview]]\n```');
  });

  it('renders callouts with their kind and title', () => {
    const html = renderPage('> [!warning] Contradiction\n> Locomotion enhances V1 gain but suppresses A1.', target);
    expect(html).toContain('class="callout callout--warning"');
    expect(html).toContain('<div class="callout__title">Contradiction</div>');
    expect(html).toContain('Locomotion enhances V1 gain');
    expect(html).not.toContain('[!warning]');
  });

  it('keeps an ordinary blockquote as a blockquote', () => {
    expect(renderPage('> just a quote', target)).toContain('<blockquote>');
  });

  it('does not pass raw HTML or script links through', () => {
    const html = renderPage('<script>alert(1)</script>\n\n[x](javascript:alert(1))', target);
    expect(html).not.toContain('<script>');
    expect(html).not.toContain('href="javascript:');
  });

  it('opens outside links in a new tab and wraps tables for scrolling', () => {
    expect(renderPage('[doi](https://doi.org/10.1038/nature13724)', target)).toContain('target="_blank" rel="noreferrer"');
    expect(renderPage('| a | b |\n|---|---|\n| 1 | 2 |', target)).toContain('<div class="table-wrap"><table>');
  });
});
