import { describe, expect, it } from 'vitest';

import { cropLayout, cropValue, dragCrop, KEPT, parseCrop, widthAfterCrop } from './crop';

const none = { left: 0, top: 0, right: 0, bottom: 0 };

describe('parseCrop', () => {
  it('reads four amounts: left, top, right, bottom', () => {
    expect(parseCrop('10 0 12.5 5')).toEqual({ left: 10, top: 0, right: 12.5, bottom: 5 });
    expect(parseCrop(' 10,0, 12.5 ,5 ')).toEqual({ left: 10, top: 0, right: 12.5, bottom: 5 });
  });

  it('is none for no crop, a crop of nothing, and anything that is not four amounts', () => {
    for (const value of [null, undefined, '', '0 0 0 0', '10 0 12', '10 0 12 5 1', 'a b c d', '10 -2 0 0', '10 0 NaN 0']) {
      expect(parseCrop(value), String(value)).toBeNull();
    }
  });

  it('never cuts a picture away: something of its width and of its height is left', () => {
    const crop = parseCrop('70 60 70 60');
    expect(crop).toEqual({ left: 70, top: 60, right: 25, bottom: 35 });
    expect(100 - (crop?.left ?? 0) - (crop?.right ?? 0)).toBe(KEPT);
    expect(parseCrop('120 0 0 0')).toEqual({ left: 95, top: 0, right: 0, bottom: 0 });
  });
});

describe('cropValue', () => {
  it('writes a crop as it is read, to two decimals', () => {
    expect(cropValue({ left: 10, top: 0, right: 12.5, bottom: 5 })).toBe('10 0 12.5 5');
    expect(cropValue({ left: 33.33333, top: 0.004, right: 0, bottom: 0 })).toBe('33.33 0 0 0');
    expect(parseCrop(cropValue({ left: 7.25, top: 1, right: 2, bottom: 3 }))).toEqual({ left: 7.25, top: 1, right: 2, bottom: 3 });
  });

  it('is empty when nothing is cut', () => {
    expect(cropValue(null)).toBe('');
    expect(cropValue(none)).toBe('');
    expect(cropValue({ left: 0.001, top: 0, right: 0, bottom: 0 })).toBe('');
  });
});

describe('dragCrop', () => {
  it('moves the side that is held, and no other', () => {
    expect(dragCrop(none, 'w', 12, 30)).toEqual({ left: 12, top: 0, right: 0, bottom: 0 });
    expect(dragCrop(none, 'e', -12, 30)).toEqual({ left: 0, top: 0, right: 12, bottom: 0 });
    expect(dragCrop(none, 'n', 30, 8)).toEqual({ left: 0, top: 8, right: 0, bottom: 0 });
    expect(dragCrop(none, 's', 30, -8)).toEqual({ left: 0, top: 0, right: 0, bottom: 8 });
  });

  it('moves two sides by a corner', () => {
    expect(dragCrop(none, 'nw', 10, 20)).toEqual({ left: 10, top: 20, right: 0, bottom: 0 });
    expect(dragCrop({ left: 10, top: 10, right: 10, bottom: 10 }, 'se', 4, -6)).toEqual({ left: 10, top: 10, right: 6, bottom: 16 });
  });

  it("stops a side at the picture's edge and short of the opposite side", () => {
    expect(dragCrop({ left: 10, top: 0, right: 20, bottom: 0 }, 'w', -50, 0).left).toBe(0);
    expect(dragCrop({ left: 10, top: 0, right: 20, bottom: 0 }, 'w', 500, 0).left).toBe(100 - KEPT - 20);
    expect(dragCrop({ left: 10, top: 0, right: 20, bottom: 0 }, 'e', 500, 0).right).toBe(0);
    expect(dragCrop({ left: 0, top: 30, right: 0, bottom: 0 }, 's', 0, -500).bottom).toBe(100 - KEPT - 30);
  });

  it('moves the whole frame without changing its size, as far as the edges', () => {
    const start = { left: 10, top: 20, right: 30, bottom: 40 };
    expect(dragCrop(start, 'move', 5, -5)).toEqual({ left: 15, top: 15, right: 25, bottom: 45 });
    const far = dragCrop(start, 'move', 500, 500);
    expect(far).toEqual({ left: 40, top: 60, right: 0, bottom: 0 });
    expect(far.left + far.right).toBe(start.left + start.right);
    expect(dragCrop(start, 'move', -500, -500)).toEqual({ left: 0, top: 0, right: 40, bottom: 60 });
  });
});

describe('cropLayout', () => {
  it('gives the box the shape of the part that is kept', () => {
    expect(cropLayout({ left: 25, top: 0, right: 25, bottom: 0 }, 800, 400).ratio).toBe(1); // half the width of a 2:1 picture
    expect(cropLayout({ left: 0, top: 50, right: 0, bottom: 0 }, 800, 400).ratio).toBe(4);
    expect(cropLayout(none, 800, 400).ratio).toBe(2);
  });

  it('places the whole picture so that only the kept part shows', () => {
    // the middle half of the width: the picture is twice as wide as the box and starts half a box to the left
    expect(cropLayout({ left: 25, top: 0, right: 25, bottom: 0 }, 800, 400).picture).toEqual({ left: '-50%', top: '0%', width: '200%', height: '100%' });
    // the lower right quarter
    expect(cropLayout({ left: 50, top: 50, right: 0, bottom: 0 }, 800, 400).picture).toEqual({ left: '-100%', top: '-100%', width: '200%', height: '200%' });
    expect(cropLayout({ left: 10, top: 20, right: 30, bottom: 0 }, 800, 400).picture).toEqual({ left: '-16.667%', top: '-25%', width: '166.667%', height: '125%' });
  });
});

describe('widthAfterCrop', () => {
  it('keeps what is left at the size it was on the page', () => {
    expect(widthAfterCrop(80, null, { left: 25, top: 0, right: 25, bottom: 0 })).toBe(40);
    expect(widthAfterCrop(80, null, { left: 0, top: 40, right: 0, bottom: 10 })).toBe(80); // cut from above and below only
  });

  it('gives the width back when the crop is taken back, and follows a crop that is changed', () => {
    const half = { left: 25, top: 0, right: 25, bottom: 0 };
    expect(widthAfterCrop(40, half, null)).toBe(80);
    expect(widthAfterCrop(40, half, { left: 25, top: 0, right: 0, bottom: 0 })).toBe(60);
    expect(widthAfterCrop(40, half, half)).toBe(40);
  });

  it("stays a figure's width: between 10 and 100 percent", () => {
    expect(widthAfterCrop(20, null, { left: 90, top: 0, right: 0, bottom: 0 })).toBe(10);
    expect(widthAfterCrop(90, { left: 50, top: 0, right: 0, bottom: 0 }, null)).toBe(100);
  });
});
