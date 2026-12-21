import { describe, expect, it } from 'vitest';

import { type Block, carriedOver, type Closing, cutRow, divide, EMPTY_PLAN, floatsOnPage, type Geometry, keepTogether, kindOf, type Line, linesOf, mapPlan, type Measure, NEW_END, type Note, pageCount, type Plan, revise, room, type Span, spaceStop, type Split, textEnd } from './pages';

/* Pages 100 high with 20 between them: page 1's text is 0-100, the gap 100-120, page 2's text 120-220. The rule above a page's notes takes 6. */
const GEO: Geometry = { text: 100, gap: 20, rule: 6 };

const block = (pos: number, kind: Block['kind'], top: number, bottom: number, more: Partial<Block> = {}): Block => ({ pos, end: pos + 10, kind, heading: false, id: `b${pos}`, top, bottom, ...more });

/** A layout: the spacers and gaps stand where the plan puts them, the blocks where the test says. */
function layout(plan: Plan, blocks: Block[], more: Partial<Measure> & { splits?: Record<string, Split>; lineMap?: Record<string, Line[]>; rowMap?: Record<string, Span[]> } = {}): Measure {
  const struts: Span[] = [];
  const gaps: Span[] = [];
  let y = 0;
  for (let p = 0; p < pageCount(plan); p += 1) {
    const text = textEnd(plan.ends[p], GEO, plan.tail);
    struts.push({ top: y, bottom: y + text });
    if (p < plan.ends.length) gaps.push({ top: y + text, bottom: y + GEO.text + GEO.gap });
    y += GEO.text + GEO.gap;
  }
  const flow = blocks.filter((b) => b.kind !== 'float');
  return {
    struts,
    gaps,
    blocks,
    floats: blocks.filter((b) => b.kind === 'float'),
    bottom: Math.max(0, ...blocks.map((b) => b.bottom)),
    notes: [],
    lines: (b) => more.lineMap?.[b.id] ?? [{ top: b.top, bottom: b.bottom }],
    split: (b) => more.splits?.[b.id] ?? null,
    closing: () => null,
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

describe('floatsOnPage', () => {
  it('is so for a picture at the left or at the right, and for no other', () => {
    expect(floatsOnPage('left')).toBe(true);
    expect(floatsOnPage('right')).toBe(true);
    for (const wrap of ['none', 'both', '', null, undefined]) expect(floatsOnPage(wrap), String(wrap)).toBe(false);
  });
});

describe('kindOf', () => {
  it('test_kind_of_box', () => {
    expect(kindOf('textBox', null)).toBe('figure');
    expect(kindOf('textBox', 'left')).toBe('float');
    expect(kindOf('textBox', 'both')).toBe('figure');
    expect(kindOf('figure', 'right')).toBe('float');
    expect(kindOf('mathDisplay', null)).toBe('figure');
    expect(kindOf('paragraph', null)).toBe('text');
  });
});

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

  it('adds no page for a picture taller than a page that starts the last one: the next page would carry it down again', () => {
    const plan = ends(1); // page 2's text is 120-220
    const tall = [block(0, 'text', 0, 90), block(10, 'figure', 120, 250), block(20, 'text', 250, 280)];
    expect(revise(plan, layout(plan, tall), GEO)).toBe(plan);
    // one that fits still has its page, and one lower down still asks for the page after
    expect(pageCount(revise(plan, layout(plan, [block(0, 'text', 0, 90), block(10, 'figure', 120, 200), block(20, 'text', 200, 280)]), GEO))).toBe(3);
    expect(pageCount(revise(plan, layout(plan, [block(0, 'text', 0, 90), block(10, 'text', 120, 160), block(20, 'figure', 160, 260)]), GEO))).toBe(3);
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
    expect(next.ends[0]?.stop).toBe(92.5); // the page's text stops above the fourth line (just inside its box)
    expect(next.ends[0]?.why).toEqual([{ id: 'b10', lines: 5, top: 60 }]);
    // laid out again: three lines above, two below, and the reason still holds
    const after: Split = { ...at, lines: [...lines(60, 3), { top: 121, bottom: 129 }, { top: 131, bottom: 139 }] };
    const settled = layout(next, [block(0, 'text', 0, 55), block(10, 'text', 60, 140)], { splits: { b10: after } });
    expect(revise(next, settled, GEO)).toBe(next);
    // a line more in the paragraph: decided afresh
    const longer: Split = { ...after, lines: [...after.lines, { top: 141, bottom: 149 }] };
    const changed = revise(next, layout(next, [block(0, 'text', 0, 55), block(10, 'text', 60, 150)], { splits: { b10: longer } }), GEO);
    expect(changed.ends[0]).toMatchObject({ stop: null, why: [] });
  });

  it('takes a heading over with the paragraph it heads', () => {
    const plan = ends(1);
    const head = block(10, 'text', 70, 85, { heading: true });
    const para = block(20, 'text', 90, 160);
    const whole: Split = { id: 'b20', top: 90, lines: lines(120, 4), first: true }; // no line of it fits above the gap
    const before = layout(plan, [block(0, 'text', 0, 60), head, para], { splits: { b20: whole }, lineMap: { b10: [{ top: 72, bottom: 84 }] } });
    const next = revise(plan, before, GEO);
    expect(next.ends[0]?.stop).toBe(73.5); // the page's text stops above the heading's line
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
    expect(revise(next, between, GEO).ends[0]).toMatchObject({ stop: null, why: [] });
  });

  it('leaves a heading that starts its page where it is', () => {
    const plan = ends(1);
    const head = block(0, 'text', 0, 15, { heading: true });
    const whole: Split = { id: 'b20', top: 20, lines: lines(120, 12), first: true };
    const next = revise(plan, layout(plan, [head, block(20, 'text', 20, 240)], { splits: { b20: whole } }), GEO);
    expect(next.ends[0]?.stop ?? null).toBeNull();
  });
});

describe('footnotes at the foot of the page', () => {
  const note = (index: number, top: number, height: number, block = 'b0'): Note => ({ index, top, bottom: top + 10, height, block });
  const para = (bottom: number): Block[] => [block(0, 'text', 0, bottom)];

  it('keeps room on the page for the notes whose numbers stand on it', () => {
    const plan = ends(1);
    const next = revise(plan, layout(plan, para(95), { notes: [note(0, 20, 14), note(1, 50, 10)] }), GEO);
    expect(next.ends[0]).toMatchObject({ reserve: 6 + 14 + 10, stop: null });
    // laid out again the text ends at 70, above the notes, and both numbers are still on the page
    expect(textEnd(next.ends[0], GEO)).toBe(70);
    const two = [...para(70), block(10, 'text', 120, 150)];
    expect(revise(next, layout(next, two, { notes: [note(0, 20, 14), note(1, 50, 10)] }), GEO)).toBe(next);
    // a note is deleted: the room goes with it
    expect(revise(next, layout(next, two, { notes: [note(0, 20, 14)] }), GEO).ends[0]?.reserve).toBe(20);
  });

  it('carries a line over with its note when the note does not fit, and stops the page before that line', () => {
    const plan = ends(1);
    // the second number stands on the line at 70-80; with the first note (14) and its own (30) the page would need 80 + 6 + 44
    const whole: Split = { id: 'b0', top: 0, lines: lines(0, 10), first: true };
    const before = layout(plan, para(95), { notes: [note(0, 20, 14), note(1, 70, 30)], splits: { b0: whole } });
    const next = revise(plan, before, GEO);
    expect(next.ends[0]).toMatchObject({ reserve: 20, stop: 71.5, note: { index: 1, height: 30, before: 14 } });
    expect(next.ends[0]?.why).toEqual([{ id: 'b0', lines: 10, top: 0 }]);
    // laid out again: that line and its note are on the next page, and the plan holds
    const carried: Split = { id: 'b0', top: 0, lines: [...lines(0, 7), ...lines(120, 3)], first: true };
    const there = { notes: [note(0, 20, 14), note(1, 120, 30)], splits: { b0: carried }, lineMap: { b0: [{ top: 0, bottom: 10 }] } };
    const settled = revise(next, layout(next, [block(0, 'text', 0, 150)], there), GEO);
    expect(settled).toEqual({ ...next, tail: 36 }); // the note now stands at the foot of the last page
    expect(revise(settled, layout(settled, [block(0, 'text', 0, 150)], there), GEO)).toBe(settled);
    // the note is made shorter: the page is decided afresh
    const shorter = layout(settled, [block(0, 'text', 0, 150)], { ...there, notes: [note(0, 20, 14), note(1, 120, 8)] });
    expect(revise(settled, shorter, GEO).ends[0]).toMatchObject({ stop: null, note: null, reserve: 20 });
  });

  it('takes the notes of one line together: the line is what fits or does not', () => {
    const plan = ends(1);
    const whole: Split = { id: 'b0', top: 0, lines: lines(0, 10), first: true };
    // three numbers on the line at 70-80: the first two notes would fit (80 + 6 + 4 + 4), the third (30) would not
    const three = [note(0, 70, 4), note(1, 70, 4), note(2, 70, 30)];
    const next = revise(plan, layout(plan, para(95), { notes: three, splits: { b0: whole } }), GEO);
    expect(next.ends[0]).toMatchObject({ reserve: 0, stop: 71.5, note: { index: 0, height: 38, before: 0 } });
    // carried over, all three stand on the next page and the plan holds
    const carried: Split = { id: 'b0', top: 0, lines: [...lines(0, 7), ...lines(120, 3)], first: true };
    const there = { notes: [note(0, 120, 4), note(1, 120, 4), note(2, 120, 30)], splits: { b0: carried }, lineMap: { b0: [{ top: 0, bottom: 10 }] } };
    const settled = revise(next, layout(next, [block(0, 'text', 0, 150)], there), GEO);
    expect(settled).toEqual({ ...next, tail: 6 + 38 });
    expect(revise(settled, layout(settled, [block(0, 'text', 0, 150)], there), GEO)).toBe(settled);
  });

  it('keeps a note with the first line of a page however long it is', () => {
    const plan = ends(1);
    const next = revise(plan, layout(plan, para(95), { notes: [note(0, 0, 400)] }), GEO);
    expect(next.ends[0]).toMatchObject({ reserve: 90, stop: null, note: null }); // all the page but that line
  });

  it('gives the last page room for its notes, and another page when text and notes do not fit', () => {
    const one = revise(EMPTY_PLAN, layout(EMPTY_PLAN, para(60), { notes: [note(0, 30, 20)] }), GEO);
    expect(one.tail).toBe(26);
    expect(revise(one, layout(one, para(60), { notes: [note(0, 30, 20)] }), GEO)).toBe(one);
    const two = revise(one, layout(one, para(90), { notes: [note(0, 30, 20)] }), GEO);
    expect(pageCount(two)).toBe(2);
    expect(two.tail).toBe(0);
    // a page fewer: the last page's notes are the notes of the page that was before it
    const back = revise({ ...ends(1, { reserve: 26 }), tail: 0 }, layout({ ...ends(1, { reserve: 26 }), tail: 0 }, para(60), { notes: [note(0, 30, 20)] }), GEO);
    expect(pageCount(back)).toBe(1);
    expect(back.tail).toBe(26);
  });
});

describe('a footnote too long for the room under its number', () => {
  // a note of `lines` lines of 10, its number on the line at `top` (10 tall)
  const long = (index: number, top: number, lines: number, more: Partial<Note> = {}): Note => ({ index, top, bottom: top + 10, height: lines * 10, line: 10, block: 'b0', ...more });
  const para = (bottom: number): Block[] => [block(0, 'text', 0, bottom)];

  it('is divided between whole lines, with at least two on each side', () => {
    const six = long(0, 0, 6);
    expect(divide(six, 45)).toBe(40); // four lines fit, and two are left
    expect(divide(six, 59)).toBe(40); // five would fit, but one line would go over alone
    expect(divide(six, 25)).toBe(20);
    expect(divide(six, 19)).toBeNull(); // one line alone under the number: not divided
    expect(divide(long(0, 0, 3), 25)).toBeNull(); // three lines cannot leave two on each side
    expect(divide({ ...six, line: undefined }, 45)).toBeNull(); // its lines are not known
  });

  it('keeps what fits under the number and gives the rest to the next page', () => {
    const plan = ends(1);
    // the number stands on the line at 50-60: the rule (6) and the whole note (60) would need 126 of the page's 100
    const notes = [long(0, 50, 6)];
    const next = revise(plan, layout(plan, para(95), { notes }), GEO);
    expect(next.ends[0]).toMatchObject({ reserve: 6 + 30, carry: { index: 0, kept: 30 }, stop: null, note: null });
    expect(carriedOver(next.ends[0], notes)).toBe(30);
    // laid out again the text ends at 64, and the last page keeps room for the rule and the rest
    const settled = revise(next, layout(next, para(60), { notes }), GEO);
    expect(settled).toEqual({ ...next, tail: 36 });
    // the page that holds only the rest of the note is not taken away as empty
    expect(revise(settled, layout(settled, para(60), { notes }), GEO)).toBe(settled);
    // the note is made short enough to stand whole: nothing is carried over
    const whole = revise(settled, layout(settled, para(60), { notes: [long(0, 50, 3)] }), GEO);
    expect(whole.ends[0]).toMatchObject({ reserve: 36, carry: null });
  });

  it('sends the line over with its note when two lines of it do not fit, and lets no later note stand under a divided one', () => {
    const plan = ends(1);
    const whole: Split = { id: 'b0', top: 0, lines: lines(0, 10), first: true };
    // at 80-90 there is room for one line of the note only
    const low = revise(plan, layout(plan, para(95), { notes: [long(0, 80, 6)], splits: { b0: whole } }), GEO);
    expect(low.ends[0]).toMatchObject({ reserve: 0, carry: null, stop: 81.5, note: { index: 0, height: 60, before: 0 } });
    // a first note is divided; the number two lines further down has no room left for its own
    const two = [long(0, 50, 6), long(1, 70, 2)];
    const next = revise(plan, layout(plan, para(95), { notes: two, splits: { b0: whole } }), GEO);
    expect(next.ends[0]).toMatchObject({ reserve: 36, carry: { index: 0, kept: 30 }, stop: 71.5, note: { index: 1, height: 20, before: 30 } });
  });

  it('takes the lines that go together as one: their notes fit under the last of them or all go over', () => {
    const plan = ends(1);
    const whole: Split = { id: 'b0', top: 0, lines: lines(0, 10), first: true };
    // a paragraph's last two lines, at 50-60 and 60-70, each with a number; 8 is kept after the paragraph
    const pair = [long(0, 50, 2, { lead: 0, trail: 1, after: 8 }), long(1, 60, 2, { lead: 1, trail: 0, after: 8 })];
    // under them: 70 + 8 + the rule 6 + 40 of notes = 124. The first note would stand whole and the second be divided,
    // but only 16 - 20 is left for it: both lines go over, from the top of the first
    const next = revise(plan, layout(plan, para(95), { notes: pair, splits: { b0: whole } }), GEO);
    expect(next.ends[0]).toMatchObject({ reserve: 0, carry: null, stop: 51.5, note: { index: 0, height: 40, before: 0 } });
    // with shorter text above there is room: the notes stand whole, and the room kept does not reach into the lines
    const high = [long(0, 20, 2, { lead: 0, trail: 1, after: 8 }), long(1, 30, 2, { lead: 1, trail: 0, after: 8 })];
    expect(revise(plan, layout(plan, para(95), { notes: high }), GEO).ends[0]).toMatchObject({ reserve: 46, carry: null, stop: null });
  });

  it('counts text as it is measured against the page at its nominal size', () => {
    // the browser sets lines a little short (snap < 1): a line that ends at 79.9 as measured ends at 80.06 by the
    // sizes Word adds up, and its note of 14 with the rule of 6 no longer fits in 100
    const snug: Geometry = { ...GEO, snap: 0.998 };
    const plan = ends(1);
    const notes = [long(0, 69.9, 1, { height: 14, line: 14 })];
    expect(revise(plan, layout(plan, para(95), { notes }), GEO).ends[0]).toMatchObject({ reserve: 20, stop: null });
    expect(revise(plan, layout(plan, para(95), { notes, splits: { b0: { id: 'b0', top: 0, lines: lines(0, 10), first: true } } }), snug).ends[0]).toMatchObject({ reserve: 0, stop: 71.4 });
    expect(room(20, snug)).toBeCloseTo(80 * 0.998, 6);
  });
});

describe('the space after a paragraph that ends above a page\'s footnotes', () => {
  const note = (index: number, top: number, height: number, block = 'b0'): Note => ({ index, top, bottom: top + 10, height, block });
  // a paragraph of six lines that ends at 60, with 8 kept after it, and one that begins the next page
  const six: Closing = { id: 'b0', top: 0, lines: lines(0, 6), after: 8 };
  const blocks = [block(0, 'text', 0, 60), block(10, 'text', 68, 150)];

  it('fits when the notes leave room for it, and may hang on a page without notes', () => {
    expect(spaceStop(six, 0, 70)).toBeNull(); // 59 + 8 is above 70
    const plan = ends(1, { reserve: 30 }); // the rule (6) and a note of 24: text may run to 70
    const fits = layout(plan, blocks, { notes: [note(0, 20, 24)], closing: () => six });
    expect(revise(plan, fits, GEO)).toBe(plan);
    // no notes on the page: a paragraph that ends at its very foot stays, whatever space it keeps after it
    const bare = ends(1);
    const foot: Closing = { id: 'b0', top: 0, lines: lines(0, 10), after: 8 };
    expect(revise(bare, layout(bare, [block(0, 'text', 0, 100), block(10, 'text', 108, 150)], { closing: () => foot }), GEO)).toBe(bare);
  });

  it('sends the last line over when it does not fit, and the line before it with it', () => {
    expect(spaceStop(six, 0, 64)).toBe(41); // the fifth line's top: the sixth alone would be a widow
    expect(spaceStop({ ...six, lines: lines(0, 3) }, 0, 34)).toBe(1); // three lines are not divided: all go over
    expect(spaceStop({ ...six, lines: [{ top: 0, bottom: 10 }] }, 0, 12)).toBeNull(); // a line that starts its page has no earlier place
    const plan = ends(1, { reserve: 36 }); // the rule and a note of 30: text may run to 64, and 59 + 8 does not fit
    const tight = layout(plan, blocks, { notes: [note(0, 20, 30)], closing: () => six });
    const next = revise(plan, tight, GEO);
    expect(next.ends[0]).toMatchObject({ reserve: 36, stop: 42.5 });
    expect(next.ends[0]?.why).toEqual([{ id: 'b0', lines: 6, top: 0, notes: 30 }]);
    // laid out again: two lines stand on the next page, and the plan holds
    const over: Split = { id: 'b0', top: 0, lines: [...lines(0, 4), ...lines(120, 2)], first: true };
    const there = { notes: [note(0, 20, 30)], splits: { b0: over } };
    const moved = [block(0, 'text', 0, 140), block(10, 'text', 148, 200)];
    expect(revise(next, layout(next, moved, there), GEO)).toBe(next);
    // the note is made shorter: the page is decided afresh
    const shorter = revise(next, layout(next, moved, { ...there, notes: [note(0, 20, 12)] }), GEO);
    expect(shorter.ends[0]).toMatchObject({ reserve: 18 });
    expect(revise(shorter, layout(shorter, moved, { ...there, notes: [note(0, 20, 12)] }), GEO).ends[0]).toMatchObject({ stop: null, why: [] });
  });

  it('asks for a page more when the last paragraph does not keep its space above the last page\'s notes', () => {
    const plan = { ...EMPTY_PLAN, tail: 36 }; // the last page's notes leave the text 64
    const last = layout(plan, [block(0, 'text', 0, 60)], { notes: [note(0, 20, 30)], closing: () => six });
    expect(pageCount(revise(plan, last, GEO))).toBe(2);
    const roomy = { ...EMPTY_PLAN, tail: 26 };
    expect(revise(roomy, layout(roomy, [block(0, 'text', 0, 60)], { notes: [note(0, 20, 20)], closing: () => six }), GEO)).toBe(roomy);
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
    // it is carried below the gap, and the page stops where it would have begun, so the text after it goes with it
    const carried = block(10, 'float', 122, 162, { flow: 68, outer: 44 });
    const stopped = revise(back, layout(back, [block(0, 'text', 0, 66), carried, block(20, 'text', 70, 170)]), GEO);
    expect(stopped.ends[0]).toMatchObject({ anchor: 10, stop: 68, held: { pos: 10, top: 68 } });
    // and that holds while nothing above it moves
    expect(revise(stopped, layout(stopped, [block(0, 'text', 0, 66), carried, block(20, 'text', 122, 190)]), GEO)).toBe(stopped);
    // the picture is taken out: the page is free to end where its text does
    const gone = revise(stopped, layout(stopped, [block(0, 'text', 0, 66), block(20, 'text', 122, 190)]), GEO);
    expect(gone.ends[0]).toMatchObject({ held: null });
    expect(revise(gone, layout(gone, [block(0, 'text', 0, 66), block(20, 'text', 122, 190)]), GEO).ends[0]).toMatchObject({ stop: null });
  });
});

describe('the last line of a page', () => {
  it('may hang below the text area by its extra line spacing, on a page without footnotes', () => {
    const geo: Geometry = { ...GEO, hang: 4 };
    expect(room(0, geo)).toBe(104);
    expect(room(30, geo)).toBe(70); // with footnotes the whole line stands above them
    expect(textEnd({ ...NEW_END }, geo)).toBe(104);
    expect(textEnd({ ...NEW_END, reserve: 30 }, geo)).toBe(70);
    expect(textEnd({ ...NEW_END, stop: 50 }, geo)).toBe(50);
    expect(textEnd(undefined, geo, 0)).toBe(104);
    // text that ends within the hang needs no further page
    const one = revise(EMPTY_PLAN, { ...layout(EMPTY_PLAN, [block(0, 'text', 0, 103)]), struts: [{ top: 0, bottom: 100 }] }, geo);
    expect(pageCount(one)).toBe(1);
    expect(pageCount(revise(EMPTY_PLAN, { ...layout(EMPTY_PLAN, [block(0, 'text', 0, 106)]), struts: [{ top: 0, bottom: 100 }] }, geo))).toBe(2);
  });
});

describe('a paragraph set tighter than the document', () => {
  // the page's spacer lets a line hang 6 below the text area; this paragraph's lines have only 2 of spacing to hang
  const loose: Geometry = { text: 100, gap: 20, rule: 6, hang: 6 };

  it('lets its last line on the page hang by its own spacing only', () => {
    const plan = ends(1);
    // six lines of 10 from 44: the sixth ends at 104, its letters at 102, past the text area's 100
    const tight: Split = { id: 'b0', top: 44, lines: lines(44, 8).map((l) => ({ top: l.top - 1, bottom: l.bottom + 1 })), first: true, extra: 2 };
    const blocks = [block(0, 'text', 44, 150)];
    // (the page as this geometry draws it: the spacer 106 tall, the gap after it)
    const drawn = { struts: [{ top: 0, bottom: 106 }, { top: 120, bottom: 220 }], gaps: [{ top: 106, bottom: 120 }] };
    const next = revise(plan, layout(plan, blocks, { ...drawn, splits: { b0: tight } }), loose);
    expect(next.ends[0]).toMatchObject({ stop: 95.5 });
    expect(next.ends[0]?.why).toEqual([{ id: 'b0', lines: 8, top: 44 }]);
    // a paragraph at the document's own spacing may hang as far as the spacer lets it
    expect(revise(plan, layout(plan, blocks, { ...drawn, splits: { b0: { ...tight, extra: 6 } } }), loose)).toBe(plan);
    expect(revise(plan, layout(plan, blocks, { ...drawn, splits: { b0: { ...tight, extra: undefined } } }), loose)).toBe(plan);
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
      tail: 12,
    };
    const moved = mapPlan(plan, (pos) => (pos === 60 ? null : pos + 5));
    expect(moved.ends[0]).toMatchObject({ anchor: 25, split: { table: 45, row: 2, height: 30 }, held: null });
    expect(moved.breaks).toEqual([{ pos: 85, height: 50 }]);
    expect(moved.tables).toEqual([{ pos: 45, height: 90 }]);
    expect(moved.tail).toBe(12);
  });
});
