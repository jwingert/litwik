import { describe, expect, it } from 'vitest';

import { expandWikiSyntax, ownPicture, renderPage, stripComments, stripFrontmatter } from './markdown';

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

describe('comments, which Obsidian hides', () => {
  // a hub page as litwik writes it: each generated region between two markers, the end marker right under the list
  const hub = [
    '## Topic pages',
    '<!-- litwik:generated start: topics -->',
    '- [[overview]] (concept): one.',
    '- [[schneider-2014-corollary-discharge]] (circuit): two.',
    '<!-- litwik:generated end -->',
    '',
    '## Papers',
    '<!-- litwik:generated start: papers -->',
    '| Paper | Year |',
    '| --- | --- |',
    '| A | 2020 |',
    '<!-- litwik:generated end -->',
    '',
  ].join('\n');

  it("hides litwik's generated-region markers and keeps what is between them", () => {
    const html = renderPage(hub, target);
    expect(html).not.toContain('litwik:generated');
    expect(html).not.toContain('&lt;!--');
    expect(html).toContain('<li><a href="/ac/wiki/schneider-2014-corollary-discharge">schneider-2014-corollary-discharge</a> (circuit): two.</li>');
    expect(html).toContain('<td>2020</td>');
  });

  it('takes a comment out of running text and over several lines, leaving its lines empty', () => {
    expect(stripComments('a <!-- x --> b')).toBe('a  b');
    expect(stripComments('a\n<!-- one\ntwo -->\nb')).toBe('a\n\nb');
    expect(stripComments('no comment here\n')).toBe('no comment here\n');
  });

  it('leaves a comment that is never closed as text, so it cannot swallow the rest of the page', () => {
    expect(stripComments('before <!-- never closed\n\n## After')).toBe('before <!-- never closed\n\n## After');
    expect(renderPage('before <!-- never closed\n\n## After', target)).toContain('<h2>After</h2>');
  });

  it('leaves comments in code alone: fences of backticks or tildes, a fence inside a list item, and code spans', () => {
    const fenced = '```\n<!-- litwik:generated end -->\n```';
    expect(stripComments(fenced)).toBe(fenced);
    const tilde = '~~~html\n<!-- a comment shown as code -->\n~~~\n<!-- gone -->';
    expect(stripComments(tilde)).toBe('~~~html\n<!-- a comment shown as code -->\n~~~\n');
    const inList = '- an item\n\n  ```\n  <!-- inside the item -->\n  ```\n- next <!-- gone -->';
    expect(stripComments(inList)).toBe('- an item\n\n  ```\n  <!-- inside the item -->\n  ```\n- next ');
    expect(stripComments('the `<!-- marker -->` line <!-- gone -->')).toBe('the `<!-- marker -->` line ');
    expect(stripComments('```\n~~~\n<!-- still code -->\n```\n<!-- gone -->')).toBe('```\n~~~\n<!-- still code -->\n```\n');
    expect(renderPage('```\n<!-- shown -->\n```', target)).toContain('&lt;!-- shown --&gt;');
  });

  it('runs an unclosed fence to the end of the page, as Markdown reads it', () => {
    expect(stripComments('```\n<!-- code -->')).toBe('```\n<!-- code -->');
  });

  it('still escapes other raw HTML', () => {
    expect(renderPage('<b>bold?</b> <!-- gone -->', target)).toContain('&lt;b&gt;bold?&lt;/b&gt;');
  });
});

describe('pictures from other sites', () => {
  it("loads the service's own pictures and pictures in the text", () => {
    expect(renderPage('![[schneider-2014-corollary-discharge-fig2.jpg]]', target)).toContain('<img src="/api/wikis/ac/asset?name=');
    expect(ownPicture('/api/wikis/ac/asset?name=a.jpg')).toBe(true);
    expect(ownPicture('figures/a.png')).toBe(true);
    expect(ownPicture('data:image/png;base64,AAAA')).toBe(true);
  });

  it('does not load a picture from another site, and says so in its place', () => {
    const html = renderPage('Answer. ![leak](https://evil.example/p?d=secret)', target);
    expect(html).not.toContain('<img');
    expect(html).not.toContain('evil.example/p');
    expect(html).toContain('picture from evil.example not shown: leak');
    for (const src of ['//evil.example/x.png', 'http://evil.example/x.png', 'javascript:alert(1)', 'blob:http://x/1', 'file:///c:/x.png']) {
      expect(ownPicture(src)).toBe(false);
    }
  });

  it("loads no route of the service but its picture routes: a picture's address is fetched without a click", () => {
    expect(ownPicture('/api/wikis/ac/figure/image?id=x-fig2')).toBe(true);
    expect(ownPicture('/api/wikis/ac/documents/draft/file?path=figures%2Fa.png')).toBe(true);
    for (const src of ['/api/wikis/ac/updates/cut?x=1', '/api/wikis/ac/builder/focus/report', '/mcp/ac/', '../../../../../../../../../../api/wikis/ac/updates/cut',
      '%2e%2e/%2e%2e/%2e%2e/%2e%2e/%2e%2e/%2e%2e/%2e%2e/%2e%2e/%2e%2e/api/wikis/ac/search?q=x', '\\api\\wikis\\ac\\updates\\cut']) {
      expect(ownPicture(src)).toBe(false);
    }
    expect(renderPage('![x](/api/wikis/ac/updates/cut?go=1)', target)).not.toContain('<img');
    for (const src of ['../../api/wikis/ac/updates/cut', '../../../../api/wikis/ac/builder/focus/report', '/api%2Fwikis%2Fac%2Fupdates%2Fcut',
      '/api/wikis/ac/asset%2F..%2F..%2Fupdates%2Fcut', 'figures%2F..%2F..%2Fapi']) {
      expect(ownPicture(src)).toBe(false);
    }
    expect(ownPicture('figures/a.png')).toBe(true);
  });
});
