import { describe, expect, it } from 'vitest';

import { DEFAULT_PAGE, fromUnit, pageBox, pageStarts, parsePoints, textHeight, toUnit } from './page';

describe('page geometry', () => {
  it('gives the sheet in points, turned for landscape', () => {
    expect(pageBox(DEFAULT_PAGE)).toEqual({ width: 612, height: 792 });
    expect(pageBox({ ...DEFAULT_PAGE, size: 'a4', orientation: 'landscape' })).toEqual({ width: 841.9, height: 595.3 });
  });
  it('gives the text area of one page', () => {
    expect(textHeight(DEFAULT_PAGE)).toBe(648);
    expect(textHeight({ ...DEFAULT_PAGE, margins: { top: 36, right: 72, bottom: 54, left: 72 } })).toBe(702);
  });
  it('marks where each further page starts', () => {
    expect(pageStarts(600, DEFAULT_PAGE)).toEqual([]);
    expect(pageStarts(1400, DEFAULT_PAGE)).toEqual([648, 1296]);
    expect(pageStarts(648, DEFAULT_PAGE)).toEqual([]);
  });
});

describe('lengths', () => {
  it('shows points in inches or centimetres and reads them back', () => {
    expect(toUnit(36, 'in')).toBe(0.5);
    expect(toUnit(36, 'cm')).toBe(1.27);
    expect(fromUnit(0.5, 'in')).toBe(36);
    expect(fromUnit(2.54, 'cm')).toBe(72);
  });
  it('reads the lengths a document carries', () => {
    expect(parsePoints('36pt')).toBe(36);
    expect(parsePoints('0.5in')).toBe(36);
    expect(parsePoints('48px')).toBe(36);
    expect(parsePoints('-18pt')).toBe(-18);
    expect(parsePoints('')).toBeNull();
    expect(parsePoints('auto')).toBeNull();
  });
});
