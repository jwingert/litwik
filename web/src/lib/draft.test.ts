import { describe, expect, it } from 'vitest';

import { chatToHtml, citeLabel, citesIn, citeValue, citeValues, noteStats, parseCites, sentenceVerdict, splitNotes, styledCitation, wordCount } from './draft';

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
  it('drops HTML comments from a chat answer and keeps other raw HTML as text', () => {
    const html = chatToHtml('Point made <!-- a note for the agent --> here.\n\n<b>raw</b>');
    expect(html).not.toContain('a note for the agent');
    expect(html).not.toContain('&lt;!--');
    expect(html).toContain('Point made');
    expect(html).toContain('&lt;b&gt;raw&lt;/b&gt;');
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

describe('what the check says about one sentence', () => {
  const base = { sentence: 'Locomotion suppresses tone-evoked responses.', citations: [], flags: [], suggestion: null };
  const cited = (relevance?: number) => ({ key: 'k', in_corpus: relevance !== undefined, in_bibliography: true, ...(relevance === undefined ? {} : { pid: 'k#p1', relevance }) });

  it('says a cited sentence matches, by its weakest citation', () => {
    const verdict = sentenceVerdict({ ...base, citations: [cited(0.91), cited(0.74)] }, 0.5);
    expect(verdict.tone).toBe('ok');
    expect(verdict.text).toBe('Matches what it cites (relevance 0.74; a clear match starts at 0.50).');
  });

  it('leaves a flagged sentence to its flags', () => {
    expect(sentenceVerdict({ ...base, citations: [cited(0.2)], flags: ['k: this sentence does not clearly match the cited passage'] }, 0.5)).toEqual({ tone: '', text: '' });
  });

  it('tells apart a work that cannot be checked, a passage that could be cited, and nothing at all', () => {
    expect(sentenceVerdict({ ...base, citations: [cited()] }, 0.5).text).toContain('not read in full text');
    const suggestion = { pid: 'k#p3', relevance: 0.8 } as never;
    expect(sentenceVerdict({ ...base, suggestion }, 0.5)).toEqual({ tone: 'warn', text: 'Not cited. The corpus has a passage on the same thing:' });
    expect(sentenceVerdict(base, 0.5)).toEqual({ tone: 'warn', text: 'Not cited, and nothing in the corpus clearly covers it.' });
  });
});

describe('citations as the document\'s style sets them', () => {
  const html = '<p>One <span data-cite="a-2020-x#p3;b-2021-y"></span> two<span data-footnote="true">Note <span data-cite="c-2022-z"></span></span> <span data-cite="a-2020-x"></span></p>';
  const styled = { cites: ['a-2020-x#p3;b-2021-y', 'c-2022-z', 'a-2020-x'], html: ['<sup>1,2</sup>', '<sup>3</sup>', ''], bibliography: ['1. Abel…'], title: 'References' };

  it('lists the citations as written, in the order of the text, those in footnotes among them', () => {
    expect(citeValues(html)).toEqual(['a-2020-x#p3;b-2021-y', 'c-2022-z', 'a-2020-x']);
    expect(citeValues('<p>none</p>')).toEqual([]);
  });

  it('shows a citation in the style only when the styled text was made for it', () => {
    expect(styledCitation(styled, 0, 'a-2020-x#p3;b-2021-y')).toBe('<sup>1,2</sup>');
    expect(styledCitation(styled, 1, 'c-2022-z')).toBe('<sup>3</sup>');
    expect(styledCitation(styled, 1, 'd-2023-q')).toBeNull(); // the text has changed since
    expect(styledCitation(styled, 2, 'a-2020-x')).toBeNull(); // nothing came back for it
    expect(styledCitation(styled, -1, 'a-2020-x')).toBeNull();
    expect(styledCitation(null, 0, 'a-2020-x#p3;b-2021-y')).toBeNull();
  });
});
