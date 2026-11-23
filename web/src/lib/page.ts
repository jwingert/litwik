/* Page geometry and the lists the formatting toolbar offers. Lengths are in points (72 to the inch), as Word counts them. */

export interface PageSetup {
  size: 'letter' | 'a4' | 'legal';
  orientation: 'portrait' | 'landscape';
  margins: { top: number; right: number; bottom: number; left: number };
  /** the document's body font and size: what text has until it is given another */
  font: string;
  font_size: number;
  /** line spacing as a multiple of the font size, and the space after each paragraph in points */
  line_spacing: number;
  space_after: number;
  /** the unit lengths are shown in */
  unit: 'in' | 'cm';
  /** a line of text at the top and at the foot of every page: at the left, in the centre, at the right */
  header: Band;
  footer: Band;
  page_number: PageNumber;
  /** the first page has no header, footer or page number */
  first_page_different: boolean;
}

export type Slot = 'left' | 'center' | 'right';
export type Band = Record<Slot, string>;

export interface PageNumber {
  place: 'none' | 'header' | 'footer';
  align: Slot;
  /** n: "1"; page: "Page 1"; of: "1 of 9" */
  format: 'n' | 'page' | 'of';
  /** the number of the first page */
  start: number;
}

export const PAPER: Record<PageSetup['size'], { label: string; width: number; height: number }> = {
  letter: { label: 'Letter (8.5 × 11 in)', width: 612, height: 792 },
  a4: { label: 'A4 (21 × 29.7 cm)', width: 595.3, height: 841.9 },
  legal: { label: 'Legal (8.5 × 14 in)', width: 612, height: 1008 },
};

export const DEFAULT_PAGE: PageSetup = {
  size: 'letter',
  orientation: 'portrait',
  margins: { top: 72, right: 72, bottom: 72, left: 72 },
  font: 'Times New Roman',
  font_size: 12,
  line_spacing: 1.5,
  space_after: 8,
  unit: 'in',
  header: { left: '', center: '', right: '' },
  footer: { left: '', center: '', right: '' },
  page_number: { place: 'none', align: 'center', format: 'n', start: 1 },
  first_page_different: false,
};

export const FONTS = ['Times New Roman', 'Arial', 'Calibri', 'Cambria', 'Georgia', 'Garamond', 'Helvetica', 'Verdana', 'Tahoma', 'Courier New', 'Consolas'];
export const FONT_SIZES = [8, 9, 10, 10.5, 11, 12, 14, 16, 18, 20, 24, 28, 36, 48, 72];
export const LINE_SPACINGS = [1, 1.15, 1.5, 2, 2.5, 3];
export const MARGIN_PRESETS: { label: string; margins: PageSetup['margins'] }[] = [
  { label: 'Normal (1 in)', margins: { top: 72, right: 72, bottom: 72, left: 72 } },
  { label: 'Narrow (0.5 in)', margins: { top: 36, right: 36, bottom: 36, left: 36 } },
  { label: 'Moderate (1 in, 0.75 in sides)', margins: { top: 72, right: 54, bottom: 72, left: 54 } },
  { label: 'Wide (1 in, 2 in sides)', margins: { top: 72, right: 144, bottom: 72, left: 144 } },
];

/** The sheet's width and height in points, turned for landscape. */
export function pageBox(page: PageSetup): { width: number; height: number } {
  const paper = PAPER[page.size] ?? PAPER.letter;
  return page.orientation === 'landscape' ? { width: paper.height, height: paper.width } : { width: paper.width, height: paper.height };
}

/** The height of the text area of one page, in points. */
export function textHeight(page: PageSetup): number {
  return pageBox(page).height - page.margins.top - page.margins.bottom;
}

const PER_UNIT = { in: 72, cm: 72 / 2.54 };

/** Points as a number in the shown unit, rounded for display: 36 → 0.5 (in), 1.27 (cm). */
export function toUnit(points: number, unit: PageSetup['unit']): number {
  return Math.round((points / PER_UNIT[unit]) * 100) / 100;
}

export function fromUnit(value: number, unit: PageSetup['unit']): number {
  return Math.round(value * PER_UNIT[unit] * 100) / 100;
}

/** A CSS length as points, or null: '36pt', '0.5in', '1.27cm', '48px'. */
export function parsePoints(css: string | null | undefined): number | null {
  const m = /^\s*(-?\d+(?:\.\d+)?)\s*(pt|px|in|cm|mm)?\s*$/.exec(css ?? '');
  if (!m) return null;
  const per = { pt: 1, px: 0.75, in: 72, cm: 72 / 2.54, mm: 72 / 25.4 }[m[2] ?? 'pt'] ?? 1;
  return Math.round(Number(m[1]) * per * 100) / 100;
}

/** CSS pixels in a point. */
export const PX = 96 / 72;

const LINES = new Map<string, number>();

/**
 * The height of one line of a font, as a multiple of its size: what Word calls single spacing, and what "1.5 lines"
 * is one and a half of. It is the font's own figure (ascent, descent and line gap), so it is measured, not assumed:
 * about 1.15 for Times New Roman and Arial, 1.22 for Calibri.
 */
export function naturalLine(font: string): number {
  const had = LINES.get(font);
  if (had) return had;
  let ratio = 0;
  if (typeof document !== 'undefined' && document.body) {
    // Measured very large: the browser counts a font's ascent, descent and gap in whole pixels, so at 400 pixels
    // Calibri's 1.2207 read 1.22, and a page of its lines came out a quarter of a point short of Word's.
    const probe = document.createElement('div');
    probe.style.cssText = `position:fixed;left:0;top:0;width:0;overflow:hidden;visibility:hidden;white-space:nowrap;font-size:4000px;line-height:normal;font-family:'${font.replace(/['"\\]/g, '')}','Times New Roman',serif`;
    probe.textContent = 'Ag';
    document.body.appendChild(probe);
    const size = parseFloat(getComputedStyle(probe).fontSize) || 4000;
    ratio = probe.getBoundingClientRect().height / size;
    probe.remove();
  }
  const out = ratio > 0.8 && ratio < 2 ? Math.round(ratio * 100000) / 100000 : 1.15;
  if (ratio > 0) LINES.set(font, out);
  return out;
}

/** Style rules that give a run set in another font that font's line height: `.sheet [style*="Arial"] { --ratio: 1.149 }`. */
export function fontLineRules(fonts: string[] = FONTS): string {
  return fonts.map((font) => `.sheet [style*="${font}"] { --ratio: ${naturalLine(font)}; }`).join('\n');
}

/** How a page's number reads. `index` counts pages from 0; `count` is how many pages the document has. */
export function pageNumberText(page: PageSetup, index: number, count: number): string {
  const number = page.page_number ?? DEFAULT_PAGE.page_number;
  const n = (Number(number.start) || 0) + index;
  return number.format === 'page' ? `Page ${n}` : number.format === 'of' ? `${n} of ${count}` : String(n);
}

/** What stands in the header and the footer of one page: its text, with the page number where page setup puts it. */
export function bands(page: PageSetup, index: number, count: number): { header: Band; footer: Band } {
  const number = page.page_number ?? DEFAULT_PAGE.page_number;
  const band = (which: 'header' | 'footer'): Band => {
    const out: Band = { left: '', center: '', right: '' };
    if (page.first_page_different && index === 0) return out;
    for (const slot of ['left', 'center', 'right'] as const) out[slot] = (page[which]?.[slot] ?? '').trim();
    if (number.place === which) {
      const slot = number.align ?? 'center';
      out[slot] = [out[slot], pageNumberText(page, index, count)].filter(Boolean).join(' ');
    }
    return out;
  };
  return { header: band('header'), footer: band('footer') };
}

/** A header or footer on one line, for a small label: "Running title · 3". */
export function bandLine(band: Band): string {
  return [band.left, band.center, band.right].filter(Boolean).join(' · ');
}

/** How far from the paper's edge the header and the footer stand, in points: half an inch, or half the margin when that is less. */
export function bandEdge(margin: number): number {
  return Math.min(36, margin / 2);
}
