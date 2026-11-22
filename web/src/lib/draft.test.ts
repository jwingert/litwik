import { describe, expect, it } from 'vitest';

import { chatToHtml, citeLabel, citesIn, citeValue, noteStats, parseCites, splitNotes, wordCount } from './draft';

describe('citations as the document stores them', () => {
  it('reads the works and passages of one citation', () => {
    expect(parseCites('schneider-2014-corollary-discharge#p7;zhou-2014-scaling-down')).toEqual([
      { key: 'schneider-2014-corollary-discharge', pid: 'p7' },
      { key: 'zhou-2014-scaling-down', pid: null },
    ]);
    expect(parseCites('')).toEqual([]);
  });
  it('writes one work with its passage, from a passage ID or a bare part', () => {
    expect(citeValue('a-2020-x', 'a-2020-x#p12')).toBe('a-2020-x#p12');
    expect(citeValue('a-2020-x', 'fig2')).toBe('a-2020-x#fig2');
    expect(citeValue('a-2020-x')).toBe('a-2020-x');
  });
  it('labels a citation from the reference list, and shows the key of a work that has no entry', () => {
    const labels: Record<string, string> = { 'a-2020-x': 'Abel et al. 2020', 'b-2021-y': 'Baker 2021' };
    const of = (key: string): string | null => labels[key] ?? null;
    expect(citeLabel('a-2020-x#p3;b-2021-y', of)).toBe('(Abel et al. 2020; Baker 2021)');
    expect(citeLabel('c-2022-z', of)).toBe('(c-2022-z?)');
  });
  it('finds every citation in a document', () => {
    const html = '<p>One <span data-cite="a-2020-x#p3"></span> and two <span data-cite="b-2021-y;a-2020-x"></span>.</p>';
    expect(citesIn(html).map((c) => c.key)).toEqual(['a-2020-x', 'b-2021-y', 'a-2020-x']);
  });
});

describe('text', () => {
  it('counts words, not tags', () => {
    expect(wordCount('<h1 data-id="b1">Movement and cortex</h1><p style="margin-left: 36pt">It <strong>suppresses</strong> tone-evoked responses.</p>')).toBe(7);
  });
  it('turns a chat answer into document content, with its citations', () => {
    const html = chatToHtml('Locomotion **suppresses** responses [@schneider-2014-corollary-discharge#p7; @zhou-2014-scaling-down].');
    expect(html).toContain('<strong>suppresses</strong>');
    expect(html).toContain('<span data-cite="schneider-2014-corollary-discharge#p7;zhou-2014-scaling-down"></span>');
    expect(chatToHtml('An address [a@b.org] stays text.')).toContain('[a@b.org]');
  });
});

describe('footnotes in a document', () => {
  const html =
    '<p data-id="a">One two.<span data-id="n1" data-footnote="true">Three <span style="color: #c00000">four</span> <span data-cite="k#p1"></span> five.</span> Six.</p>' +
    '<p><span style="font-size: 14pt">Seven</span><span data-footnote="true" data-id="n2">Eight.</span></p>';
  it('takes the notes out of the text, however many spans a note holds', () => {
    const { body, notes } = splitNotes(html);
    expect(notes).toEqual(['Three <span style="color: #c00000">four</span> <span data-cite="k#p1"></span> five.', 'Eight.']);
    expect(body).toBe('<p data-id="a">One two. Six.</p><p><span style="font-size: 14pt">Seven</span></p>');
    expect(splitNotes('<p>No notes here.</p>')).toEqual({ body: '<p>No notes here.</p>', notes: [] });
  });
  it('counts the words of the text and of the notes apart', () => {
    expect(wordCount(html)).toBe(4);
    expect(noteStats(html)).toEqual({ count: 2, words: 4 });
    expect(noteStats('<p>None.</p>')).toEqual({ count: 0, words: 0 });
  });
  it('still finds the citations inside a note', () => {
    expect(citesIn(html)).toEqual([{ key: 'k', pid: 'p1' }]);
  });
});
