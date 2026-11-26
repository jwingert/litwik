import { describe, expect, it } from 'vitest';

import { BY_PICKED, BY_STAGE, colouring, NONE, OTHER, PALETTE, SEVERAL, tagGroups, toScreen, zoomAbout } from './map';

const point = (stage: 'scope' | 'fulltext' | 'search' | 'wiki', tags: string[]) => ({ stage, tags });

describe('colouring', () => {
  const points = [point('wiki', ['state/arousal', 'area/a1']), point('search', ['state/arousal', 'state/sleep']), point('scope', ['area/a1']), point('scope', [])];

  it('colours by stage, furthest first, and leaves out a stage no work stands at', () => {
    const c = colouring(points, BY_STAGE);
    expect(c.of).toEqual(['wiki', 'search', 'scope', 'scope']);
    expect(c.categories.map((x) => [x.key, x.count])).toEqual([['wiki', 1], ['search', 1], ['scope', 2]]);
  });

  it('has no wiki stage for a wiki that builds no pages', () => {
    expect(colouring(points, BY_STAGE, false).of[0]).toBe('search');
  });

  it('gives a work with several tags of the group its rarest one, and counts the works without one last', () => {
    const c = colouring(points, 'state');
    expect(c.of).toEqual(['state/arousal', 'state/sleep', NONE, NONE]);
    expect(c.categories.map((x) => x.label)).toEqual(['arousal', 'sleep', 'no state tag']);
    expect(c.categories.at(-1)?.count).toBe(2);
  });

  it('gathers the categories past the palette under one entry', () => {
    const many = Array.from({ length: PALETTE.length + 3 }, (_, i) => point('scope', [`area/a${String(i).padStart(2, '0')}`]));
    const c = colouring([...many, point('scope', ['area/a00'])], 'area');
    expect(c.categories).toHaveLength(PALETTE.length + 1);
    expect(c.categories.at(-1)).toMatchObject({ key: OTHER, count: 3 });
    expect(c.of.filter((k) => k === OTHER)).toHaveLength(3);
    expect(c.categories[0]).toMatchObject({ key: 'area/a00', count: 2 });
  });
});

describe('colouring by the picked tags', () => {
  const points = [point('wiki', ['state/arousal', 'area/a1']), point('search', ['state/arousal', 'state/sleep']), point('scope', ['state/sleep']), point('scope', [])];

  it('gives each picked tag a colour, the works with several one of their own, and the rest grey', () => {
    const c = colouring(points, BY_PICKED, true, ['state/arousal', 'state/sleep']);
    expect(c.of).toEqual(['state/arousal', SEVERAL, 'state/sleep', NONE]);
    expect(c.categories.map((x) => [x.label, x.count])).toEqual([['arousal only', 1], ['sleep only', 1], ['several of them', 1], ['none of them', 1]]);
    expect(new Set(c.categories.map((x) => x.color)).size).toBe(4);
  });

  it('names one picked tag plainly', () => {
    expect(colouring(points, BY_PICKED, true, ['area/a1']).categories.map((x) => x.label)).toEqual(['a1', 'none of them']);
  });
});

describe('tagGroups', () => {
  it('lists the groups by how many works carry one', () => {
    expect(tagGroups([{ tags: ['area/a1', 'area/v1', 'state/x'] }, { tags: ['state/y'] }, { tags: ['state/x'] }])).toEqual(['state', 'area']);
  });
});

describe('the view', () => {
  it('centres the map as a square', () => {
    const [x, y] = toScreen(0.5, 0.5, 800, 400, { k: 1, ox: 0, oy: 0 });
    expect([Math.round(x), Math.round(y)]).toEqual([400, 200]);
  });

  it('keeps the place under the pointer where it is while zooming', () => {
    const view = { k: 1, ox: 0, oy: 0 };
    const before = toScreen(0.3, 0.7, 800, 600, view);
    const after = toScreen(0.3, 0.7, 800, 600, zoomAbout(view, 2, before[0], before[1], 800, 600));
    expect(after[0]).toBeCloseTo(before[0]);
    expect(after[1]).toBeCloseTo(before[1]);
  });
});
