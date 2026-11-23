import { describe, expect, it } from 'vitest';

import { bandEdge, bandLine, bands, DEFAULT_PAGE, fontLineRules, fromUnit, naturalLine, pageBox, pageNumberText, type PageSetup, parsePoints, textHeight, toUnit } from './page';

describe('page geometry', () => {
  it('gives the sheet in points, turned for landscape', () => {
    expect(pageBox(DEFAULT_PAGE)).toEqual({ width: 612, height: 792 });
    expect(pageBox({ ...DEFAULT_PAGE, size: 'a4', orientation: 'landscape' })).toEqual({ width: 841.9, height: 595.3 });
  });
  it('gives the text area of one page', () => {
    expect(textHeight(DEFAULT_PAGE)).toBe(648);
    expect(textHeight({ ...DEFAULT_PAGE, margins: { top: 36, right: 72, bottom: 54, left: 72 } })).toBe(702);
  });
  it('takes a font\'s line height from the font, with a usual figure where nothing can be measured', () => {
    expect(naturalLine('Times New Roman')).toBe(1.15); // no layout in the test's page
    expect(fontLineRules(['Arial'])).toBe('.sheet [style*="Arial"] { --ratio: 1.15; }');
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

describe('header, footer and page numbers', () => {
  const page: PageSetup = {
    ...DEFAULT_PAGE,
    header: { left: 'Running title', center: '', right: 'Draft' },
    footer: { left: '', center: 'Lab', right: '' },
    page_number: { place: 'footer', align: 'center', format: 'of', start: 1 },
  };
  it('reads a page number in each format, counting from the first page\'s number', () => {
    expect(pageNumberText(DEFAULT_PAGE, 2, 5)).toBe('3');
    expect(pageNumberText({ ...page, page_number: { ...page.page_number, format: 'page', start: 5 } }, 2, 5)).toBe('Page 7');
    expect(pageNumberText(page, 0, 5)).toBe('1 of 5');
  });
  it('puts the number where page setup says, after any text already there', () => {
    expect(bands(page, 1, 4)).toEqual({ header: { left: 'Running title', center: '', right: 'Draft' }, footer: { left: '', center: 'Lab 2 of 4', right: '' } });
    expect(bands({ ...page, page_number: { ...page.page_number, place: 'header', align: 'right', format: 'n' } }, 2, 4).header.right).toBe('Draft 3');
    expect(bandLine(bands(DEFAULT_PAGE, 0, 1).footer)).toBe('');
  });
  it('leaves the first page bare when it is set to differ', () => {
    const titled = { ...page, first_page_different: true };
    expect(bandLine(bands(titled, 0, 3).header)).toBe('');
    expect(bandLine(bands(titled, 0, 3).footer)).toBe('');
    expect(bandLine(bands(titled, 1, 3).header)).toBe('Running title · Draft');
  });
  it('stands the header half an inch from the edge, or half the margin when that is less', () => {
    expect(bandEdge(72)).toBe(36);
    expect(bandEdge(40)).toBe(20);
  });
});
