import { describe, expect, it } from 'vitest';

import { choiceGroups, countOf, describeFilters, limits, readFilters, toggleTag, writeFilters } from './searchFilters';

describe('search filters in the address', () => {
  it('are read and written, and leave the rest of the address alone', () => {
    const params = new URLSearchParams('q=tone+responses&tag=species/mouse&tag=area/a1&prefer=state/locomotion&from=2015');
    const filters = readFilters(params);
    expect(filters).toEqual({ only: ['species/mouse', 'area/a1'], prefer: ['state/locomotion'], from: 2015 });
    expect(writeFilters(params, filters).toString()).toBe(new URLSearchParams('q=tone+responses&tag=species/mouse&tag=area/a1&prefer=state/locomotion&from=2015').toString());
    expect(writeFilters(params, { only: [], prefer: [] }).toString()).toBe('q=tone+responses');
  });
  it('hold a tag once: what is limited to is not also preferred', () => {
    expect(readFilters(new URLSearchParams('tag=area/a1&tag=area/a1&prefer=area/a1&prefer=area/v1'))).toEqual({ only: ['area/a1'], prefer: ['area/v1'] });
  });
  it('take only years that can be one', () => {
    expect(readFilters(new URLSearchParams('from=soon&to=20'))).toEqual({ only: [], prefer: [] });
  });
  it('can keep a search to the papers the wiki has a page for', () => {
    const params = new URLSearchParams('q=tone&in_wiki=1&tag=species/mouse');
    const filters = readFilters(params);
    expect(filters).toEqual({ only: ['species/mouse'], prefer: [], wikiOnly: true });
    expect(writeFilters(params, filters).toString()).toBe('q=tone&tag=species%2Fmouse&in_wiki=1');
    expect(writeFilters(params, { ...filters, wikiOnly: false }).toString()).toBe('q=tone&tag=species%2Fmouse');
    expect(countOf({ only: [], prefer: [], wikiOnly: true })).toBe(1);
    // it leaves papers out, not the wiki's own pages: only a tag or a year does that
    expect(limits({ only: [], prefer: [], wikiOnly: true })).toBe(false);
    expect(describeFilters({ only: [], prefer: [], wikiOnly: true })).toBe('Only papers the wiki has a page for.');
    expect(readFilters(new URLSearchParams('in_wiki=0'))).toEqual({ only: [], prefer: [] });
  });
});

describe('choosing tags', () => {
  const none = { only: [], prefer: [] };
  it('a click chooses a tag in the mode, a second click lets it go whatever the mode', () => {
    const preferred = toggleTag(none, 'area/a1', 'prefer');
    expect(preferred).toEqual({ only: [], prefer: ['area/a1'] });
    expect(toggleTag(preferred, 'area/a1', 'only')).toEqual(none);
    expect(toggleTag(none, 'area/a1', 'only')).toEqual({ only: ['area/a1'], prefer: [] });
  });
  it('preferring leaves nothing out; a tag or a year to keep to does', () => {
    expect(limits({ only: [], prefer: ['area/a1'] })).toBe(false);
    expect(limits({ only: ['area/a1'], prefer: [] })).toBe(true);
    expect(limits({ only: [], prefer: [], to: 2010 })).toBe(true);
    expect(countOf({ only: ['area/a1'], prefer: ['area/v1'], from: 2000 })).toBe(3);
  });
  it('fields come in a steady order, their tags by how many papers carry them', () => {
    const groups = choiceGroups({ fields: { method: { ephys: 5 }, species: { rat: 1, mouse: 9 }, odd: { x: 1 } }, years: [2000, 2020] });
    expect(groups.map((g) => g.field)).toEqual(['species', 'method', 'odd']);
    expect(groups[0]?.tags).toEqual([
      { tag: 'species/mouse', count: 9 },
      { tag: 'species/rat', count: 1 },
    ]);
    expect(choiceGroups(undefined)).toEqual([]);
  });
});

describe('the filters in words', () => {
  it('say what is left out and what is put forward', () => {
    expect(describeFilters({ only: ['species/mouse', 'species/rat', 'area/a1'], prefer: [], from: 2015 })).toBe('Only papers tagged mouse or rat, and a1, from 2015.');
    expect(describeFilters({ only: [], prefer: ['area/a1', 'area/v1'] })).toBe('Papers tagged a1 and v1 a little forward.');
    expect(describeFilters({ only: [], prefer: ['area/a1'], from: 2010, to: 2012 })).toBe('Only papers from 2010 to 2012. Papers tagged a1 a little forward.');
    expect(describeFilters({ only: [], prefer: [], to: 1999 })).toBe('Only papers up to 1999.');
    expect(describeFilters({ only: [], prefer: [] })).toBe('');
  });
});
