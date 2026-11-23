import { describe, expect, it } from 'vitest';

import { type Block, cutRow, EMPTY_PLAN, type Geometry, keepTogether, type Line, linesOf, mapPlan, type Measure, NEW_END, pageCount, type Plan, revise, type Span, type Split } from './pages';

/* Pages 100 high with 20 between them: page 1's text is 0-100, the gap 100-120, page 2's text 120-220. */
const GEO: Geometry = { text: 100, gap: 20 };

const block = (pos: number, kind: Block['kind'], top: number, bottom: number, more: Partial<Block> = {}): Block => ({ pos, end: pos + 10, kind, heading: false, id: `b${pos}`, top, bottom, ...more });

/** A layout: the spacers and gaps stand where the plan puts them, the blocks where the test says. */
function layout(plan: Plan, blocks: Block[], more: Partial<Measure> & { splits?: Record<string, Split>; lineMap?: Record<string, Line[]>; rowMap?: Record<string, Span[]> } = {}): Measure {
  const struts: Span[] = [];
  const gaps: Span[] = [];
  let y = 0;
  for (let p = 0; p < pageCount(plan); p += 1) {
    const slack = plan.ends[p]?.slack ?? 0;
    struts.push({ top: y, bottom: y + GEO.text - slack });
    if (p < plan.ends.length) gaps.push({ top: y + GEO.text - slack, bottom: y + GEO.text + GEO.gap });
    y += GEO.text + GEO.gap;
  }
  const flow = blocks.filter((b) => b.kind !== 'float');
  return {
    struts,
    gaps,
    blocks,
    floats: blocks.filter((b) => b.kind === 'float'),
    bottom: Math.max(0, ...blocks.map((b) => b.bottom)),
    lines: (b) => more.lineMap?.[b.id] ?? [{ top: b.top, bottom: b.bottom }],
    split: (b) => more.splits?.[b.id] ?? null,
    rows: (b) => more.rowMap?.[b.id] ?? [],
    probe: (id) => {
      const at = flow.findIndex((b) => b.id === id);
      const found = flow[at];
      if (!found) return null;
      return { top: found.top, lines: (more.rowMap?.[id] ?? more.splits?.[id]?.lines ?? more.lineMap?.[id] ?? [0]).length, next: flow[at + 1]?.id };
    },
    ...more,
  };
}

const lines = (top: number, count: number, each = 10): Line[] => Array.from({ length: count }, (_, i) => ({ top: top + i * each + 1, bottom: top + (i + 1) * each - 1 }));
const ends = (count: number, more: Partial<Plan['ends'][number]> = {}): Plan => ({ ...EMPTY_PLAN, ends: Array.from({ length: count }, () => ({ ...NEW_END, ...more })) });

describe('how many pages', () => {
  it('adds the pages the content runs over, and takes away those it does not reach', () => {
    const grown = revise(EMPTY_PLAN, layout(EMPTY_PLAN, [block(0, 'text', 0, 250)]), GEO);
    expect(pageCount(grown)).toBe(3);
    const three = ends(2);
    expect(revise(three, layout(three, [block(0, 'text', 0, 90)]), GEO).ends).toHaveLength(0);
    expect(revise(three, layout(three, [block(0, 'text', 0, 130)]), GEO).ends).toHaveLength(1);
  });

  it('leaves a plan alone when the pages are full and nothing is out of place', () => {
    const plan = ends(1);
    expect(revise(plan, layout(plan, [block(0, 'text', 0, 95), block(10, 'text', 120, 180)]), GEO)).toBe(plan);
  });

  it('waits for the page to be drawn', () => {
    const plan = ends(2);
    const drawn = layout(ends(1), [block(0, 'text', 0, 500)]);
    expect(revise(plan, drawn, GEO)).toBe(plan);
  });
});

describe('a forced page break', () => {
  it('takes the rest of its page', () => {
    const plan = ends(1);
    const next = revise(plan, layout(plan, [block(0, 'text', 0, 30), block(10, 'break', 30, 30), block(11, 'text', 30, 60)]), GEO);
    expect(next.breaks).toEqual([{ pos: 10, height: 90 }]);
    const settled = layout(next, [block(0, 'text', 0, 30), block(10, 'break', 30, 120), block(11, 'text', 120, 150)]);
    expect(revise(next, settled, GEO)).toBe(next);
  });

  it('on the last page asks for a page more, and is forgotten when it is deleted', () => {
    const one = revise(EMPTY_PLAN, layout(EMPTY_PLAN, [block(0, 'text', 0, 40), block(10, 'break', 40, 40), block(11, 'text', 40, 60)]), GEO);
    expect(one.breaks).toEqual([{ pos: 10, height: 80 }]);
    const gone = revise(one, layout(one, [block(0, 'text', 0, 40)]), GEO);
    expect(gone.breaks).toEqual([]);
  });
});

describe('lines kept together', () => {
  it('does not divide a paragraph that would leave one line alone', () => {
    const five = lines(0, 5);
    expect(keepTogether(five, 3)).toBeNull(); // 3 and 2
    expect(keepTogether(five, 4)).toBe(five[3]?.top); // a last line alone: the fourth goes with it
    expect(keepTogether(five, 1)).toBe(five[0]?.top); // a first line alone: all go
    expect(keepTogether(lines(0, 3), 2)).toBe(1); // three lines cannot be divided
    expect(keepTogether(lines(0, 2), 1)).toBe(1);
    expect(keepTogether(five, 0)).toBeNull();
    expect(keepTogether(five, 5)).toBeNull();
  });

  it('ends the page early for a widow, and takes that back when the paragraph changes', () => {
    const plan = ends(1);
    // five lines from 60: four fit above the gap at 100, the fifth is below it
    const para = block(10, 'text', 60, 130);
    const at: Split = { id: 'b10', top: 60, lines: [...lines(60, 4), { top: 121, bottom: 129 }], first: true };
    const next = revise(plan, layout(plan, [block(0, 'text', 0, 55), para], { splits: { b10: at } }), GEO);
    expect(next.ends[0]?.slack).toBe(100 - 91); // the page ends above the fourth line
    expect(next.ends[0]?.why).toEqual([{ id: 'b10', lines: 5, top: 60 }]);
    // laid out again: three lines above, two below, and the reason still holds
    const after: Split = { ...at, lines: [...lines(60, 3), { top: 121, bottom: 129 }, { top: 131, bottom: 139 }] };
    const settled = layout(next, [block(0, 'text', 0, 55), block(10, 'text', 60, 140)], { splits: { b10: after } });
    expect(revise(next, settled, GEO)).toBe(next);
    // a line more in the paragraph: decided afresh
    const longer: Split = { ...after, lines: [...after.lines, { top: 141, bottom: 149 }] };
    const changed = revise(next, layout(next, [block(0, 'text', 0, 55), block(10, 'text', 60, 150)], { splits: { b10: longer } }), GEO);
    expect(changed.ends[0]).toMatchObject({ slack: 0, why: [] });
  });

  it('takes a heading over with the paragraph it heads', () => {
    const plan = ends(1);
    const head = block(10, 'text', 70, 85, { heading: true });
    const para = block(20, 'text', 90, 160);
    const whole: Split = { id: 'b20', top: 90, lines: lines(120, 4), first: true }; // no line of it fits above the gap
    const before = layout(plan, [block(0, 'text', 0, 60), head, para], { splits: { b20: whole }, lineMap: { b10: [{ top: 72, bottom: 84 }] } });
    const next = revise(plan, before, GEO);
    expect(next.ends[0]?.slack).toBe(28); // the page ends above the heading's line
    expect(next.ends[0]?.why).toEqual([
      { id: 'b20', lines: 4, top: null },
      { id: 'b10', lines: 1, top: 70, next: 'b20' },
    ]);
    // the heading is now on the next page; its box still starts where it did, and the paragraph follows it
    const headOver: Split = { id: 'b10', top: 70, lines: [{ top: 121, bottom: 133 }], first: true };
    const after = layout(next, [block(0, 'text', 0, 60), block(10, 'text', 70, 134, { heading: true }), block(20, 'text', 140, 180)], {
      splits: { b10: headOver, b20: { ...whole, top: 140, lines: lines(140, 4) } },
      lineMap: { b10: [{ top: 121, bottom: 133 }] },
    });
    expect(revise(next, after, GEO)).toBe(next);
    // another paragraph is put between them: the heading no longer heads what went over
    const between = layout(next, [block(0, 'text', 0, 60), block(10, 'text', 70, 134, { heading: true }), block(15, 'text', 136, 138), block(20, 'text', 140, 180)], {
      splits: { b10: headOver, b20: { ...whole, top: 140, lines: lines(140, 4) } },
      lineMap: { b10: [{ top: 121, bottom: 133 }] },
    });
    expect(revise(next, between, GEO).ends[0]).toMatchObject({ slack: 0, why: [] });
  });

  it('leaves a heading that starts its page where it is', () => {
    const plan = ends(1);
    const head = block(0, 'text', 0, 15, { heading: true });
    const whole: Split = { id: 'b20', top: 20, lines: lines(120, 12), first: true };
    const next = revise(plan, layout(plan, [head, block(20, 'text', 20, 240)], { splits: { b20: whole } }), GEO);
    expect(next.ends[0]?.slack ?? 0).toBe(0);
  });
});

describe('a table across a page end', () => {
  const rows = (top: number, heights: number[]): Span[] => {
    let y = top;
    return heights.map((h) => {
      const row = { top: y, bottom: y + h };
      y += h;
      return row;
    });
  };

  it('finds the first row that does not fit', () => {
    expect(cutRow(rows(40, [20, 20, 30, 20]), 4, 40, 100)).toBe(2); // 40-60, 60-80, 80-110: the third
    expect(cutRow(rows(40, [20, 20]), 2, 40, 100)).toBeNull();
    // a space already stands before the third row, which is therefore measured further down
    const parted = [...rows(40, [20, 20]), ...rows(120, [30, 20])];
    expect(cutRow(parted, 2, 40, 100)).toBe(2);
    expect(cutRow(parted, 2, 40, 115)).toBe(3); // more room: the third row now fits, the fourth does not
  });

  it('puts a space before that row, as tall as the rest of the page and the gap, and keeps the table\'s place as tall', () => {
    const plan: Plan = { ...ends(1), tables: [{ pos: 10, height: 90 }] };
    const table = block(10, 'table', 40, 130);
    const next = revise(plan, layout(plan, [block(0, 'text', 0, 35), table], { rowMap: { b10: rows(40, [20, 20, 30, 20]) } }), GEO);
    expect(next.ends[0]?.split).toEqual({ table: 10, row: 2, height: 40 }); // 20 left on the page, 20 of gap
    expect(next.tables).toEqual([{ pos: 10, height: 130 }]);
    const parted = [...rows(40, [20, 20]), ...rows(120, [30, 20])];
    const settled = layout(next, [block(0, 'text', 0, 35), block(10, 'table', 40, 170)], { rowMap: { b10: parted } });
    expect(revise(next, settled, GEO)).toBe(next);
  });

  it('first makes the table\'s place as tall as the table', () => {
    const plan = ends(1);
    const next = revise(plan, layout(plan, [block(10, 'table', 0, 60)], { rowMap: { b10: rows(0, [30, 30]) } }), GEO);
    expect(next.tables).toEqual([{ pos: 10, height: 60 }]);
    expect(next.ends).toBe(plan.ends);
  });

  it('lets a row taller than a page run on', () => {
    const plan: Plan = { ...ends(1), tables: [{ pos: 10, height: 150 }] };
    const table = block(10, 'table', 0, 150);
    const next = revise(plan, layout(plan, [table], { rowMap: { b10: rows(0, [150]) } }), GEO);
    expect(next.ends[0]?.split).toBeNull();
  });
});

describe('pictures that text wraps around', () => {
  it('puts the gap after a picture that fits on the page, and before one that does not', () => {
    const plan = ends(1);
    const fits = block(10, 'float', 30, 70, { flow: 30, outer: 44 });
    const next = revise(plan, layout(plan, [block(0, 'text', 0, 28), fits, block(20, 'text', 30, 150)]), GEO);
    expect(next.ends[0]?.anchor).toBe(20);
    // text is added above: the picture now reaches below the page's end
    const low = block(10, 'float', 70, 110, { flow: 68, outer: 44 });
    const back = revise(next, layout(next, [block(0, 'text', 0, 66), low, block(20, 'text', 70, 150)]), GEO);
    expect(back.ends[0]).toMatchObject({ anchor: 10, held: { pos: 10, top: 68 } });
    // it is carried below the gap, and is not tried again while nothing above it moves
    const carried = block(10, 'float', 122, 162, { flow: 68, outer: 44 });
    expect(revise(back, layout(back, [block(0, 'text', 0, 66), carried, block(20, 'text', 70, 170)]), GEO)).toBe(back);
  });
});

describe('lines and positions', () => {
  it('groups the boxes of a paragraph into its lines', () => {
    expect(
      linesOf([
        { top: 0, bottom: 10 },
        { top: 2, bottom: 8 }, // a smaller run on the first line
        { top: 12, bottom: 22 },
        { top: 5, bottom: 5 }, // nothing
        { top: 24, bottom: 34 },
      ]),
    ).toEqual([
      { top: 0, bottom: 10 },
      { top: 12, bottom: 22 },
      { top: 24, bottom: 34 },
    ]);
  });

  it('moves a plan with the text, and drops what was deleted', () => {
    const plan: Plan = {
      ends: [{ ...NEW_END, anchor: 20, split: { table: 40, row: 2, height: 30 }, held: { pos: 60, top: 5 } }],
      breaks: [{ pos: 80, height: 50 }],
      tables: [{ pos: 40, height: 90 }],
    };
    const moved = mapPlan(plan, (pos) => (pos === 60 ? null : pos + 5));
    expect(moved.ends[0]).toMatchObject({ anchor: 25, split: { table: 45, row: 2, height: 30 }, held: null });
    expect(moved.breaks).toEqual([{ pos: 85, height: 50 }]);
    expect(moved.tables).toEqual([{ pos: 45, height: 90 }]);
  });
});
