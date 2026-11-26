import { describe, expect, it } from 'vitest';

import { lineBetween, NEAR, onSheet } from './dropline';

const column = { left: 100, right: 700, top: 0, bottom: 2000 };
const box = (top: number, bottom: number, left = 100, right = 700) => ({ left, right, top, bottom });

describe('lineBetween', () => {
  it('lies in the middle of the room between two blocks that follow each other', () => {
    expect(lineBetween(column, box(100, 180), box(192, 260), 150)).toEqual({ left: 100, right: 700, y: 186 });
  });

  it('is as wide as the text, whatever the width of the block before it', () => {
    const narrow = box(100, 180, 400, 700); // a picture that takes a share of the width
    expect(lineBetween(column, narrow, box(190, 260), 150)).toMatchObject({ left: 100, right: 700 });
  });

  it('lies at the end of the last block and at the start of the first', () => {
    expect(lineBetween(column, box(100, 180), null, 400)?.y).toBe(180);
    expect(lineBetween(column, null, box(72, 140), 10)?.y).toBe(72);
  });

  it('lies on the page the pointer is on, where a page ends between the two blocks', () => {
    const last = box(800, 960); // the foot of one page
    const first = box(1120, 1200); // the head of the next
    expect(first.top - last.bottom).toBeGreaterThan(NEAR);
    expect(lineBetween(column, last, first, 950)?.y).toBe(960);
    expect(lineBetween(column, last, first, 1130)?.y).toBe(1120);
    expect(lineBetween(column, last, first, 1040)?.y).toBe(960); // (half way: the page it would be put on if it fits)
  });

  it('lies where the second block begins, where the two stand side by side', () => {
    const picture = box(300, 620, 400, 700); // the text flows around it
    const text = box(304, 520);
    expect(lineBetween(column, picture, text, 400)?.y).toBe(304);
  });

  it('is none where there is no block on either side', () => {
    expect(lineBetween(column, null, null, 0)).toBeNull();
  });
});

describe('onSheet', () => {
  it("counts from the sheet's own corner, in the sheet's own measure", () => {
    expect(onSheet(350, 150, 1)).toBe(200);
    expect(onSheet(350, 150, 2)).toBe(100);
    expect(onSheet(350, 150, 0.5)).toBe(400);
  });

  it('takes a zoom that is no number for none', () => {
    expect(onSheet(350, 150, 0)).toBe(200);
    expect(onSheet(350, 150, Number.NaN)).toBe(200);
  });
});
