import { describe, expect, it } from 'vitest';

import { citationsIn, citationText, renderDraft, wordCount } from './draft';

const target = {
  label: (key: string) => ({ 'schneider-2014-corollary-discharge': 'Schneider et al. 2014', 'zhou-2014-scaling-down': 'Zhou et al. 2014' })[key] ?? null,
  link: (c: { key: string; pid: string | null }) => (c.key.startsWith('schneider') ? `/ac/paper/${c.key}${c.pid ? `?p=${c.key}%23${c.pid}` : ''}` : null),
  file: (path: string) => `/api/wikis/ac/documents/d/file?path=${encodeURIComponent(path)}`,
};

describe('draft citations', () => {
  it('finds citations with and without a passage part, and skips code and e-mail addresses', () => {
    const text = 'One [@schneider-2014-corollary-discharge#p12; @zhou-2014-scaling-down]. Write to a@b.org.\n`[@not-this]`\n```\n[@nor-this]\n```\n@in-text says.';
    expect(citationsIn(text)).toEqual([
      { key: 'schneider-2014-corollary-discharge', pid: 'p12' },
      { key: 'zhou-2014-scaling-down', pid: null },
      { key: 'in-text', pid: null },
    ]);
  });

  it('writes a citation from a key and a passage ID in either form', () => {
    expect(citationText('x-2014-y')).toBe('[@x-2014-y]');
    expect(citationText('x-2014-y', 'p3')).toBe('[@x-2014-y#p3]');
    expect(citationText('x-2014-y', 'x-2014-y#fig2')).toBe('[@x-2014-y#fig2]');
  });
});

describe('draft preview', () => {
  it('shows a citation group as labelled chips, linked to the passage when the paper is in the corpus', () => {
    const html = renderDraft('Movement suppresses responses [@schneider-2014-corollary-discharge#p12; @zhou-2014-scaling-down].', target);
    expect(html).toContain('<span class="cites">(');
    expect(html).toContain('<a class="cite cite--anchored" href="/ac/paper/schneider-2014-corollary-discharge?p=schneider-2014-corollary-discharge%23p12"');
    expect(html).toContain('>Schneider et al. 2014</a>; <span class="cite" title="zhou-2014-scaling-down">Zhou et al. 2014</span>)');
    expect(html).not.toContain('[@');
  });

  it('marks a key that is not in the bibliography', () => {
    const html = renderDraft('See [@unknown-2020-key].', target);
    expect(html).toContain('class="cite cite--unknown"');
    expect(html).toContain('unknown-2020-key (not in the bibliography)');
  });

  it('leaves citation syntax alone in code and ordinary brackets alone', () => {
    const html = renderDraft('`[@schneider-2014-corollary-discharge]` and [a link](https://example.org) and [plain brackets].', target);
    expect(html).toContain('<code>[@schneider-2014-corollary-discharge]</code>');
    expect(html).toContain('<a href="https://example.org" target="_blank" rel="noreferrer">a link</a>');
    expect(html).toContain('[plain brackets]');
  });

  it('loads embedded figures from the document folder and shows the caption', () => {
    const html = renderDraft('![Figure 1 of Schneider](figures/schneider-fig1.jpg)', target);
    expect(html).toContain('<figure class="draftfig"><img src="/api/wikis/ac/documents/d/file?path=figures%2Fschneider-fig1.jpg" alt="">');
    expect(html).toContain('<figcaption>Figure 1 of Schneider</figcaption>');
  });

  it('does not pass raw HTML through', () => {
    expect(renderDraft('<script>alert(1)</script> [@x<img>]', target)).not.toContain('<script>');
  });
});

describe('word count', () => {
  it('counts prose words, not keys, code or image syntax', () => {
    expect(wordCount('# A title\n\nTwo words [@schneider-2014-corollary-discharge#p12].\n\n```\ncode here\n```\n![cap](figures/x.png)')).toBe(4);
  });
});
