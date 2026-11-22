import { describe, expect, it } from 'vitest';

import type { SetupItem } from '../builderApi';
import { groupItems, keyWhere, trySummary } from './setup';

const item = (id: string, group: string): SetupItem => ({ id, group, label: id, state: 'ok', detail: '', used_for: '', fix: '' });

describe('groupItems', () => {
  it('keeps the groups in the order they first appear, and the items in theirs', () => {
    const grouped = groupItems([item('a', 'Search'), item('b', 'Writing'), item('c', 'Search')]);
    expect(grouped.map(([group, items]) => [group, items.map((i) => i.id)])).toEqual([
      ['Search', ['a', 'c']],
      ['Writing', ['b']],
    ]);
  });
});

describe('keyWhere', () => {
  it('offers the shared file unless the wiki has a key file of its own', () => {
    expect(keyWhere({ own_file: false, can_be_shared: true })).toBe('shared');
    expect(keyWhere({ own_file: true, can_be_shared: true })).toBe('wiki');
  });
  it("keeps an agent's key in its one place", () => {
    expect(keyWhere({ own_file: false, can_be_shared: false })).toBe('wiki');
  });
});

describe('trySummary', () => {
  it('says when a run would take everything', () => {
    expect(trySummary({ total: 43, would_take: 43, limit: 5000, items: [] })).toBe('43 hits. A run would take all of them.');
    expect(trySummary({ total: 1, would_take: 1, limit: 5000, items: [] })).toBe('1 hit. A run would take all of them.');
  });
  it('says when the limit cuts the search short', () => {
    expect(trySummary({ total: 12345, would_take: 500, limit: 500, items: [] })).toBe('12,345 hits. A run would take the first 500 (the limit).');
  });
  it('says so when nothing matches or the source gives no count', () => {
    expect(trySummary({ total: 0, would_take: 0, limit: 500, items: [] })).toBe('No hits.');
    expect(trySummary({ total: null, would_take: null, limit: 500, items: [] })).toBe('No hits.');
    expect(trySummary({ total: null, would_take: null, limit: 500, items: [{ title: 't', year: '', venue: '', id: '' }] })).toBe(
      'The source does not say how many hits there are. The first few:',
    );
  });
});
