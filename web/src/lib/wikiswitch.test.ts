import { describe, expect, it } from 'vitest';

import { applyEvent, type Block, switchPath } from './chat';
import { sentenceVerdict } from './draft';

describe('switching wiki', () => {
  it('test_switch_keeps_document', () => {
    expect(switchPath('/ac/write/review-draft', 'mgb')).toBe('/mgb/write/review-draft');
  });

  it('test_switch_other_view_goes_home', () => {
    expect(switchPath('/ac/paper/smith-2020', 'mgb')).toBe('/mgb');
  });

  it('test_switch_keeps_encoding', () => {
    expect(switchPath('/ac/write/a%20b', 'mgb')).toBe('/mgb/write/a%20b');
  });

  it('test_wiki_event_line', () => {
    const blocks: Block[] = applyEvent([], { type: 'wiki', wiki: 'mgb', title: 'MGB' });
    const last = blocks[blocks.length - 1];
    expect(last?.kind === 'line' ? last.text : undefined).toBe('Now on MGB');
  });

  it('describes a citation of another wiki by that wiki\'s cutoff', () => {
    const sentence = { sentence: 'Neurons respond to sounds while animals run.', flags: [], suggestion: null };
    const fromB = { key: 'smith-2020-2', in_corpus: true, in_bibliography: true, pid: 'smith-2020#p1', relevance: 0.7, wiki: 'b', cutoff: 0.5 };
    expect(sentenceVerdict({ ...sentence, citations: [fromB] }, 0.9).text).toBe('Matches what it cites (relevance 0.70; a clear match starts at 0.50).');
    const fromA = { key: 'jones-2019', in_corpus: true, in_bibliography: true, pid: 'jones-2019#p2', relevance: 0.95, wiki: 'a', cutoff: 0.9 };
    expect(sentenceVerdict({ ...sentence, citations: [fromA, fromB] }, 0.9).text).toBe(
      'Matches what it cites (relevance 0.95 in a, where a clear match starts at 0.90; relevance 0.70 in b, where a clear match starts at 0.50).',
    );
  });
});
