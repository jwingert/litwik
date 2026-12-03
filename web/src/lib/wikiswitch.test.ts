import { describe, expect, it } from 'vitest';

import { applyEvent, type Block, switchPath } from './chat';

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
});
