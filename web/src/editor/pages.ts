/* The document as pages.

   Nothing of this is in the document: the pages are drawn around the text with decorations.

   - Each page's text area is held open by a spacer of exactly its height: a float of no width (`.pagestrut`), so
     it takes no room from the text. After it comes the gap to the next page (`.pagegap`): a float as wide as the
     text, which no line can stand beside. A line that does not fit above the gap is carried below it by the
     browser, so a paragraph divides between two lines wherever the page ends, and typing moves text from page to
     page with no work here. The gap draws the foot of one sheet, the space between sheets and the head of the next,
     with their footer and header.
   - A picture that text wraps around is a float too, and a float cannot rise above one that comes before it in the
     document. So each gap is put after the last wrapped picture of its page.
   - A forced page break is given the height of the rest of its page. A picture standing in the text is carried
     over whole. A table is not moved by the gaps: it is lifted out of the flow of the text, inside a holder kept as
     tall as it is, and where it crosses a page end a space is put between two of its rows. (Left in the flow, a
     table too tall for the rest of its page would go to the next page whole, and its holder, which the browser
     fits beside the floats, would be squeezed to no width.)
   - A footnote's text stands at the foot of the page its number is on. The page's spacer is made shorter by the
     room its notes take, so the text ends above them; the notes themselves are rows of the notes layer over the
     sheet (footnote.ts makes them, each with an editor of its own), put where that room is. The last page has no
     gap after it and keeps its full spacer: text that would run into its notes asks for another page instead.
     (Nothing more is floated than the spacers and the gaps: every float holds down the pictures after it.)
   - A note too long for the room under its number is divided as the text is: inside its row a spacer of no width
     holds the lines that stay, and a gap as wide as the row, which no line can stand beside, carries the rest down
     to the head of the next page's notes. The row then lies across the page between its two parts, so it takes no
     clicks itself and its text is clipped to the two parts.
   - lib/pages.ts decides the rest from the page as measured: the number of pages, those heights, and where a page
     ends early so that no line or heading is left alone and a line goes over with a note that would not fit. It
     corrects one thing at a time; `settle` lays out and asks again until nothing changes. */

import { Extension } from '@tiptap/core';
import type { Node as ProseNode } from '@tiptap/pm/model';
import { Plugin, PluginKey, Selection } from '@tiptap/pm/state';
import { Decoration, DecorationSet, type EditorView } from '@tiptap/pm/view';

import type { Band } from '../lib/page';
import { type Block, carriedOver, EMPTY_PLAN, floatsOnPage, type Geometry, kindOf, type Line, linesOf, mapPlan, type Measure, type Note, pageCount, type Plan, revise, type Span, textEnd } from '../lib/pages';

export interface PagesStorage {
  /** a page's text height and the gap between two pages' text, in CSS pixels; null until the page is set up */
  geometry: Geometry | null;
  /** what stands in the header and the footer of page `index` of `count` */
  bands: (index: number, count: number) => { header: Band; footer: Band };
  onPages: (count: number) => void;
  /** the page setup changed: lay the pages out and draw their headers and footers again */
  refresh: () => void;
  count: number;
}

declare module '@tiptap/core' {
  interface Storage {
    pages: PagesStorage;
  }
}

const KEY = new PluginKey<Plan>('pages');
const TEXTBLOCKS = 'p, h1, h2, h3, pre';
/** how long one run of corrections may hold the page before it lets the browser draw and goes on */
const BUDGET_MS = 28;
/** Where no frames are drawn (a window that is covered, or a pane that is not shown) the work goes on by a timer
    instead, this long after a frame was asked for, and in longer runs: nobody is waiting for the next frame. */
const STARVED_MS = 150;
const IDLE_BUDGET_MS = 250;
const MAX_PASSES = 1500;
/** a divided note's first part is held open this much taller than its lines, so that a rounding does not carry its
    last line over with the rest */
const SLACK = 0.5;

/** One boundary's elements: the gap after a page (none before the first) and the spacer of the page that follows. */
interface Part {
  flow: HTMLElement;
  gap: HTMLElement | null;
  strut: HTMLElement;
  foot: HTMLElement | null;
  head: HTMLElement | null;
}

function make(tag: string, className: string, parent?: HTMLElement): HTMLElement {
  const el = document.createElement(tag);
  el.className = className;
  parent?.appendChild(el);
  return el;
}

function bandInto(el: HTMLElement | null, band: Band): void {
  if (!el) return;
  const text = [band.left, band.center, band.right];
  el.hidden = !text.some(Boolean);
  [...el.children].forEach((child, i) => {
    if (child.textContent !== text[i]) child.textContent = text[i] ?? '';
  });
}

/** A place where a gap can be put: between two blocks, and not inside a table. */
function between(doc: ProseNode, pos: number): number {
  let at = Math.min(Math.max(pos, 0), doc.content.size);
  let $at = doc.resolve(at);
  if ($at.parent.inlineContent) {
    at = $at.before();
    $at = doc.resolve(at);
  }
  for (let depth = 1; depth <= $at.depth; depth += 1) {
    if ($at.node(depth).type.name === 'table') return $at.before(depth);
  }
  return at;
}

export const Pages = Extension.create<Record<string, never>, PagesStorage>({
  name: 'pages',
  addStorage() {
    return {
      geometry: null,
      bands: () => ({ header: { left: '', center: '', right: '' }, footer: { left: '', center: '', right: '' } }),
      onPages: () => undefined,
      refresh: () => undefined,
      count: 1,
    };
  },
  addProseMirrorPlugins() {
    const storage = this.storage;
    const parts: Part[] = [];
    const cuts: HTMLElement[] = []; // the space put between two rows of a table, one for each page end
    let live: EditorView | null = null;
    // The browser counts heights in 64ths of a pixel, so a line asked to be 18.4 pixels tall is set at 18.39, and a
    // page of such lines ends almost half a pixel higher than its nominal sizes say: room enough to let a line stay
    // that Word, which adds the nominal sizes, sends over. `snap` is the share of its nominal height a line really
    // gets (measured on the page); lib/pages.ts sets the text against the page and its notes by that share.
    let snap = 1;
    // How far below the top of its line the browser draws a line's letters, for each kind of text (font, size,
    // line height, zoom): read off paragraphs whose first line starts where they do, and kept for those whose first
    // line has been carried to the next page.
    const offsets = new Map<string, number>();
    const geometry = (): Geometry | null => {
      const geo = storage.geometry;
      return geo ? { ...geo, snap } : null;
    };

    const part = (i: number): Part => {
      const have = parts[i];
      if (have) return have;
      const flow = make('div', 'pageflow');
      flow.contentEditable = 'false';
      let gap: HTMLElement | null = null;
      let foot: HTMLElement | null = null;
      let head: HTMLElement | null = null;
      if (i > 0) {
        gap = make('div', 'pagegap', flow);
        const sheet = make('div', 'pagegap__sheet', gap);
        const band = (holder: HTMLElement, which: string): HTMLElement => {
          const el = make('div', `sheet__band sheet__band--${which}`, holder);
          el.title = `The ${which} of this page. Double-click to change it in Page setup.`;
          el.append(document.createElement('span'), document.createElement('span'), document.createElement('span'));
          el.addEventListener('dblclick', () => window.dispatchEvent(new CustomEvent('litwik:page-setup')));
          return el;
        };
        foot = band(make('div', 'pagegap__foot', sheet), 'footer');
        make('div', 'pagegap__band', sheet);
        head = band(make('div', 'pagegap__head', sheet), 'header');
        const own = gap;
        // a click between two pages puts the cursor in the nearest line: the end of the page above, or the start of the one below
        own.addEventListener('mousedown', (event) => {
          event.preventDefault();
          const view = live;
          if (!view || event.detail > 1) return;
          const box = own.getBoundingClientRect();
          const upper = event.clientY < (box.top + box.bottom) / 2;
          const at = view.posAtCoords({ left: event.clientX, top: upper ? box.top - 4 : box.bottom + 4 });
          if (!at) return;
          view.dispatch(view.state.tr.setSelection(Selection.near(view.state.doc.resolve(at.pos), upper ? -1 : 1)));
          view.focus();
        });
      }
      const strut = make('div', 'pagestrut', flow);
      const made = { flow, gap, strut, foot, head };
      parts[i] = made;
      return made;
    };
    const cut = (k: number): HTMLElement => {
      let row = cuts[k];
      if (!row) {
        row = make('tr', 'pagecut');
        row.contentEditable = 'false';
        row.appendChild(document.createElement('td'));
        cuts[k] = row;
      }
      return row;
    };

    /** give every spacer and gap the height the plan says */
    const paint = (plan: Plan): void => {
      const geo = geometry();
      if (!geo) return;
      const count = pageCount(plan);
      for (let p = 0; p < count; p += 1) {
        const { gap, strut } = part(p);
        strut.style.height = `${p === count - 1 ? geo.text * snap : textEnd(plan.ends[p], geo)}px`; // the last page stands open to its foot
        const above = plan.ends[p - 1];
        if (gap && above) {
          // from where the text of the page above ends: nothing, then its notes, then the foot of its sheet
          // (on a page without notes the text may run a little below its area: the last line's spacing hangs there,
          // the gap begins that much lower, and the foot of the sheet drawn in it is that much shorter)
          const over = geo.text * snap - textEnd(above, geo);
          gap.style.height = `${over + geo.gap}px`;
          gap.style.setProperty('--over', `${Math.max(0, over)}px`);
          gap.style.setProperty('--hung', `${Math.max(0, -over)}px`);
        }
      }
      plan.ends.forEach((end, k) => {
        if (end.split) (cut(k).firstElementChild as HTMLElement).style.height = `${end.split.height}px`;
      });
    };
    /** Divide a note's row: `kept` of its text stays where the row stands, the rest begins `jump` further down
        (at the head of the next page's notes). Null: the row is whole. */
    const divideRow = (row: HTMLElement, part: { kept: number; jump: number } | null): void => {
      const text = row.querySelector<HTMLElement>(':scope > .fnrow__text');
      let strut = row.querySelector<HTMLElement>(':scope > .fnrow__strut');
      let gap = row.querySelector<HTMLElement>(':scope > .fnrow__gap');
      if (!part || part.jump <= SLACK || !text) {
        strut?.remove();
        gap?.remove();
        delete row.dataset.split;
        if (text) text.style.clipPath = '';
        return;
      }
      // (after the note's number, which is a float too: a float cannot rise above one that comes before it)
      if (!strut) strut = row.insertBefore(make('span', 'fnrow__strut'), text);
      if (!gap) gap = row.insertBefore(make('span', 'fnrow__gap'), text);
      const held = part.kept + SLACK;
      const below = part.kept + part.jump; // where the rest begins, measured down the row
      strut.style.height = `${held}px`;
      gap.style.height = `${below - held}px`;
      row.dataset.split = 'true';
      text.style.clipPath = `polygon(0 0, 100% 0, 100% ${held}px, 0 ${held}px, 0 ${below}px, 100% ${below}px, 100% 100%, 0 100%)`;
    };
    /** put each note's row at the foot of the page its number stands on, in the room kept there */
    let rows: HTMLElement[] = [];
    const placeNotes = (plan: Plan, m: Measure): void => {
      const geo = geometry();
      if (!geo || rows.length !== m.notes.length) return;
      const count = pageCount(plan);
      const reserveOf = (p: number): number => (p === count - 1 ? plan.tail : (plan.ends[p]?.reserve ?? 0));
      /** what the page before left of its last note: it stands first among this page's notes */
      const into = (p: number): number => (p > 0 ? carriedOver(plan.ends[p - 1], m.notes) : 0);
      /** where a page's notes begin, under its rule */
      const head = (p: number): number => (m.struts[p] as Span).top + geo.text * snap - reserveOf(p) + geo.rule;
      // the rule above each page's notes, as Word draws it: short, or as wide as the text above a note that runs on
      // from the page before
      const rules = (live?.dom.closest('.sheet')?.querySelector('.sheet__rules') ?? null) as HTMLElement | null;
      let drawn = 0;
      for (let p = 0; rules && p < count; p += 1) {
        if (reserveOf(p) <= 0) continue;
        const rule = (rules.children[drawn] as HTMLElement | undefined) ?? rules.appendChild(document.createElement('div'));
        rule.style.top = `${head(p) - geo.rule * 0.45}px`;
        rule.classList.toggle('sheet__rule--long', into(p) > 0);
        drawn += 1;
      }
      while (rules && rules.children.length > drawn) rules.lastElementChild?.remove();
      const next: number[] = []; // for each page, where its next note goes
      for (const note of m.notes) {
        let p = 0;
        while (p < count - 1 && note.top >= (m.gaps[p] as Span).bottom - 0.75) p += 1;
        const at = next[p] ?? head(p) + into(p);
        const row = rows[note.index] as HTMLElement;
        row.style.top = `${at}px`;
        row.dataset.placed = 'true';
        const carry = p < count - 1 ? plan.ends[p]?.carry : null;
        const kept = carry && carry.index === note.index ? carry.kept : null;
        divideRow(row, kept === null ? null : { kept, jump: head(p + 1) - (at + kept) });
        next[p] = at + (kept ?? note.height);
      }
    };
    /** write each page's footer and the next page's header into the gap between them */
    const draw = (plan: Plan): void => {
      const count = pageCount(plan);
      for (let k = 0; k < count - 1; k += 1) {
        const { foot, head } = part(k + 1);
        bandInto(foot, storage.bands(k, count).footer);
        bandInto(head, storage.bands(k + 1, count).header);
      }
      if (storage.count !== count) {
        storage.count = count;
        storage.onPages(count);
      }
    };

    const measure = (view: EditorView, plan: Plan): Measure | null => {
      const root = view.dom as HTMLElement;
      const sheet = root.closest<HTMLElement>('.sheet');
      const count = pageCount(plan);
      const used = parts.slice(0, count);
      if (used.length < count || used.some((p) => !p.flow.isConnected)) return null;
      const zoom = Number(sheet ? getComputedStyle(sheet).zoom : 1) || 1;
      const origin = root.getBoundingClientRect().top;
      const span = (el: Element): Span => {
        const box = el.getBoundingClientRect();
        return { top: (box.top - origin) / zoom, bottom: (box.bottom - origin) / zoom };
      };
      // A paragraph's lines, each as the box the browser fits on a page: as tall as the line height, with the
      // letters somewhere inside it. The letters' own boxes come from the text. Where a line begins above them is
      // read off the paragraph's first line (see `offsets`); for text in another size, or before that is known, the
      // letters are taken to stand in the middle of their line.
      const lineCache = new Map<Element, Line[]>();
      const heights = new Map<Element, number>();
      const lineHeight = (el: Element): number => {
        let height = heights.get(el);
        if (height === undefined) {
          height = parseFloat(getComputedStyle(el).lineHeight);
          heights.set(el, height);
        }
        return height;
      };
      const faces = new Map<Element, string>();
      const face = (el: Element): string => {
        let font = faces.get(el);
        if (font === undefined) {
          const style = getComputedStyle(el);
          font = `${style.fontFamily}|${style.fontSize}|${style.fontWeight}|${style.fontStyle}|${style.lineHeight}`;
          faces.set(el, font);
        }
        return font;
      };
      const lines = (el: Element): Line[] => {
        const had = lineCache.get(el);
        if (had) return had;
        const boxes: Span[] = [];
        const own: { top: number; middle: number }[] = []; // the letters set as the paragraph itself is
        const range = document.createRange();
        const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          const parent = node.parentElement;
          if (!parent || !node.nodeValue) continue;
          range.selectNodeContents(node);
          const tall = lineHeight(parent);
          const same = parent === el || face(parent) === face(el);
          for (const box of range.getClientRects()) {
            const top = (box.top - origin) / zoom;
            const bottom = (box.bottom - origin) / zoom;
            const leading = Number.isFinite(tall) ? (tall - (bottom - top)) / 2 : 0;
            boxes.push({ top: top - leading, bottom: bottom + leading });
            if (same && bottom > top) own.push({ top, middle: (top + bottom) / 2 });
          }
        }
        for (const picture of el.querySelectorAll('img')) boxes.push(span(picture));
        const found = linesOf(boxes);
        const tall = lineHeight(el);
        if (found.length && own.length && tall > 0) {
          // the top of each line's letters; the first line's lie this far below the top of the paragraph
          const tops = found.map((line) => own.reduce((least, o) => (o.middle > line.top && o.middle < line.bottom ? Math.min(least, o.top) : least), Infinity));
          const style = getComputedStyle(el);
          const key = `${zoom}|${face(el)}`;
          const first = (tops[0] as number) - (span(el).top + (parseFloat(style.paddingTop) || 0) + (parseFloat(style.borderTopWidth) || 0));
          if (first > -0.5 && first < tall) offsets.set(key, first);
          const offset = offsets.get(key);
          if (offset !== undefined) {
            found.forEach((line, i) => {
              const letters = tops[i] as number;
              if (!Number.isFinite(letters)) return;
              line.top = letters - offset;
              line.bottom = line.top + tall * snap;
            });
          }
        }
        const out = found.length ? found : [span(el)];
        lineCache.set(el, out);
        return out;
      };
      const textblocks = (el: Element): Element[] => (el.matches(TEXTBLOCKS) ? [el] : [...el.querySelectorAll(TEXTBLOCKS)]);
      const margin = (el: Element): number => parseFloat(getComputedStyle(el).marginBottom) || 0;
      /** how much of a paragraph's line is spacing beyond a single line: at 1.5 lines, a third of it */
      const extra = (el: Element): number | undefined => {
        const spacing = parseFloat(getComputedStyle(el).getPropertyValue('--L'));
        const tall = lineHeight(el);
        return spacing >= 1 && tall > 0 ? tall * (1 - 1 / spacing) : undefined;
      };
      /** the space kept after a paragraph (after a list or a quote it is kept by the block around its last paragraph) */
      const spaceAfter = (para: Element): number => {
        let top: Element = para;
        while (top.parentElement && top.parentElement !== root) top = top.parentElement;
        return Math.max(margin(para), top !== para && textblocks(top).pop() === para ? margin(top) : 0);
      };
      const flowTop = (el: Element): number => {
        // where a wrapped picture would stand if nothing held it down: under the block before it
        let prev = el.previousElementSibling;
        while (prev && (prev.classList.contains('pageflow') || prev.matches('figure[data-wrap="left"], figure[data-wrap="right"], div.textbox[data-wrap="left"], div.textbox[data-wrap="right"]'))) prev = prev.previousElementSibling;
        if (!prev) return el.parentElement ? span(el.parentElement).top : 0;
        return span(prev).bottom + (parseFloat(getComputedStyle(prev).marginBottom) || 0);
      };

      const elements = new Map<Block, HTMLElement>();
      const blocks: Block[] = [];
      const floats: Block[] = [];
      const block = (node: ProseNode, pos: number): Block | null => {
        const dom = view.nodeDOM(pos);
        if (!(dom instanceof HTMLElement)) return null;
        const name = node.type.name;
        let wrap: unknown = node.attrs.wrap;
        // A wrapped text box taller than a page's text is paged as a box standing in the text: so the backstop for
        // one taller than a page (lib/pages.ts, `tooTall`) stops it adding pages without end.
        if (name === 'textBox' && floatsOnPage(wrap)) {
          const geo = geometry();
          const drawn = span(dom);
          if (geo && drawn.bottom - drawn.top > geo.text * snap) wrap = null;
        }
        const kind = kindOf(name, wrap);
        const el = kind === 'table' ? (dom.querySelector<HTMLElement>('table') ?? dom) : dom;
        const one: Block = { pos, end: pos + node.nodeSize, kind, heading: name === 'heading', id: String(node.attrs.id ?? ''), ...span(el) };
        if (kind === 'float') {
          const style = getComputedStyle(el);
          one.flow = flowTop(el);
          one.outer = one.bottom - one.top + (parseFloat(style.marginTop) || 0) + (parseFloat(style.marginBottom) || 0);
        }
        elements.set(one, el);
        return one;
      };
      view.state.doc.forEach((node, pos) => {
        const one = block(node, pos);
        if (!one) return;
        blocks.push(one);
        if (one.kind === 'float') floats.push(one);
        else if (node.type.name !== 'table' && !node.isTextblock && node.childCount) {
          // wrapped pictures inside a list or a quote
          node.descendants((inner, offset) => {
            if (inner.type.name === 'table') return false;
            if (inner.type.name !== 'figure' || !floatsOnPage(inner.attrs.wrap)) return true;
            const nested = block(inner, pos + 1 + offset);
            if (nested) floats.push(nested);
            return false;
          });
        }
      });

      // the reference list shown after the text (editor/references.ts) is paged with it: its heading and each entry
      // are blocks like any others, after the document's last
      const listed = root.querySelector<HTMLElement>(':scope > .refs');
      if (listed) {
        const size = view.state.doc.content.size;
        [...listed.children].forEach((el, i) => {
          if (!(el instanceof HTMLElement)) return;
          const one: Block = { pos: size, end: size, kind: 'text', heading: /^H[1-6]$/.test(el.tagName), id: el.dataset.id ?? `refs-${i}`, ...span(el) };
          elements.set(one, el);
          blocks.push(one);
        });
      }

      // the height a line really gets, as a share of the height asked for: read off the first paragraph that has
      // a few lines together on one page
      for (const b of blocks) {
        if (b.kind !== 'text' || b.heading) continue;
        const el = elements.get(b);
        const first = el ? textblocks(el)[0] : undefined;
        const asked = first ? lineHeight(first) : NaN;
        if (!first || !(asked > 0)) continue;
        const tops = lines(first).map((l) => l.top);
        const steps = tops.slice(1).map((y, i) => y - (tops[i] as number)).filter((d) => Math.abs(d - asked) < 0.5);
        if (steps.length < 3) continue;
        const share = steps.reduce((all, d) => all + d, 0) / steps.length / asked;
        if (Number.isFinite(share)) snap = Math.round(Math.min(1.002, Math.max(0.998, share)) * 1e5) / 1e5;
        break;
      }

      // where the content ends: the last line of the text, the lowest picture, the last note
      let bottom = 0;
      const lastFlow = [...blocks].reverse().find((b) => b.kind !== 'float');
      if (lastFlow) {
        const el = elements.get(lastFlow) as HTMLElement;
        const last = lastFlow.kind === 'text' ? textblocks(el).pop() : undefined;
        const lastLines = last ? lines(last) : []; // (read, not taken: the lines are kept for the other questions of this pass)
        bottom = lastLines[lastLines.length - 1]?.bottom ?? lastFlow.bottom;
      }
      for (const f of floats) bottom = Math.max(bottom, f.bottom);

      // the footnotes: the line each number stands on, and how tall its text is (a row of the notes layer)
      const notes: Note[] = [];
      const marks = [...root.querySelectorAll<HTMLElement>('.fnref')];
      const layer = [...(sheet?.querySelector('.sheet__notes')?.children ?? [])] as HTMLElement[];
      rows = marks.length === layer.length ? layer : [];
      if (rows.length) {
        marks.forEach((mark, index) => {
          const holder = mark.closest(TEXTBLOCKS);
          const at = span(mark);
          const middle = (at.top + at.bottom) / 2;
          const all = holder ? lines(holder) : [];
          const i = all.findIndex((l) => l.top <= middle && middle <= l.bottom);
          const line = all[i] ?? at;
          // The lines that go with the number's line from page to page: the first two of a paragraph, its last two,
          // all of three or fewer. (Not inside a table: its rows are not divided; nor inside a text box, which goes
          // to a page whole with its notes.)
          const of = all.length;
          let lead = 0;
          let trail = 0;
          let after = 0;
          if (holder && i >= 0 && !holder.closest('table') && !holder.closest('.textbox')) {
            if (of <= 3) [lead, trail] = [i, of - 1 - i];
            else if (i <= 1) [lead, trail] = [i, 1 - i];
            else if (i >= of - 2) [lead, trail] = [i - (of - 2), of - 1 - i];
            if (i + trail === of - 1) after = spaceAfter(holder);
          }
          // How tall the note's text is: its lines at their nominal height, which is what Word adds up (the browser
          // sets each a hair short, see `snap`). A divided row is as tall as its two parts and the way between
          // them, so there the lines are counted; a row with a taller line in it is taken as it stands.
          const row = rows[index] as HTMLElement;
          const text = row.querySelector<HTMLElement>(':scope > .fnrow__text');
          const each = text ? lineHeight(text) : NaN;
          const divided = !!row.dataset.split && !!text && each > 0;
          const drawn = row.getBoundingClientRect().height / zoom;
          const count = each > 0 ? Math.round(drawn / each) : 0;
          const even = count > 0 && Math.abs(drawn - count * each) < 0.6;
          const height = divided ? lines(text as HTMLElement).length * each : even ? count * each : drawn;
          notes.push({ index, top: line.top, bottom: line.bottom, height, line: each > 0 ? each : undefined, lead, trail, after,
                       block: holder?.getAttribute('data-id') ?? '' });
        });
      }

      const byId = (id: string): Element | null => {
        if (!id) return null;
        const top = blocks.find((b) => b.id === id);
        return top ? (elements.get(top) ?? null) : root.querySelector(`[data-id="${CSS.escape(id)}"]`);
      };
      return {
        struts: used.map((p) => span(p.strut)),
        gaps: used.slice(1).map((p) => span(p.gap as HTMLElement)),
        blocks,
        floats,
        bottom,
        notes,
        lines: (b) => {
          const el = elements.get(b);
          const first = el ? textblocks(el)[0] : undefined;
          return first ? lines(first) : [];
        },
        split: (b, gapTop) => {
          const el = elements.get(b);
          if (!el) return null;
          const all = textblocks(el);
          const index = all.findIndex((t) => span(t).bottom > gapTop + 0.75);
          const found = all[index];
          if (!found) return null;
          return { id: found.getAttribute('data-id') ?? '', top: span(found).top, lines: lines(found), first: index === 0, extra: extra(found) };
        },
        closing: (next, gapTop) => {
          // the paragraph before the first one of `next` that reaches the gap; with no `next`, the document's last
          const flow = blocks.filter((b) => b.kind !== 'float');
          let found: Element | undefined;
          let outer: HTMLElement | undefined;
          const inside = next && next.kind === 'text' ? textblocks(elements.get(next) as HTMLElement) : [];
          const index = inside.findIndex((t) => span(t).bottom > gapTop + 0.75);
          if (index > 0) {
            found = inside[index - 1];
          } else {
            const before = next ? flow[flow.indexOf(next) - 1] : flow[flow.length - 1];
            if (!before || before.kind !== 'text') return null;
            outer = elements.get(before) as HTMLElement;
            found = textblocks(outer).pop();
          }
          if (!found) return null;
          return { id: found.getAttribute('data-id') ?? '', top: span(found).top, lines: lines(found), after: spaceAfter(found), extra: extra(found) };
        },
        rows: (b) => {
          const el = elements.get(b);
          return el ? [...el.querySelectorAll(':scope > tbody > tr:not(.pagecut)')].map(span) : [];
        },
        probe: (id) => {
          const el = byId(id);
          if (!el) return null;
          const rows = el.matches('table') ? el.querySelectorAll(':scope > tbody > tr:not(.pagecut)').length : null;
          const at = blocks.findIndex((b) => b.id === id);
          const next = at < 0 ? undefined : blocks.slice(at + 1).find((b) => b.kind !== 'float')?.id;
          return { top: span(el).top, lines: rows ?? (el.matches(TEXTBLOCKS) ? lines(el).length : 0), next };
        },
      };
    };

    return [
      new Plugin<Plan>({
        key: KEY,
        state: {
          init: () => EMPTY_PLAN,
          apply: (tr, plan) => {
            const next = tr.getMeta(KEY) as Plan | undefined;
            if (next) return next;
            if (!tr.docChanged) return plan;
            const mapped = mapPlan(plan, (pos, side) => {
              const result = tr.mapping.mapResult(pos, side);
              return result.deleted && side === 1 ? null : result.pos;
            });
            return { ...mapped, ends: mapped.ends.map((end) => ({ ...end, anchor: between(tr.doc, end.anchor) })) };
          },
        },
        props: {
          decorations: (state) => {
            const plan = KEY.getState(state) ?? EMPTY_PLAN;
            const doc = state.doc;
            const out: Decoration[] = [Decoration.widget(0, () => part(0).flow, { key: 'page-0', side: -5000, ignoreSelection: true, stopEvent: () => true })];
            plan.ends.forEach((end, k) => {
              const at = Math.min(end.anchor, doc.content.size);
              out.push(Decoration.widget(at, () => part(k + 1).flow, { key: `page-${k + 1}`, side: -4999 + k, ignoreSelection: true, stopEvent: () => true }));
              const table = end.split ? doc.nodeAt(end.split.table) : null;
              if (end.split && table && table.type.name === 'table' && end.split.row < table.childCount) {
                let pos = end.split.table + 1;
                for (let r = 0; r < end.split.row; r += 1) pos += table.child(r).nodeSize;
                let columns = 0;
                table.child(0).forEach((cell) => {
                  columns += Number(cell.attrs.colspan) || 1;
                });
                const row = cut(k);
                (row.firstElementChild as HTMLTableCellElement).colSpan = Math.max(1, columns);
                out.push(Decoration.widget(pos, () => row, { key: `cut-${k}`, side: -1, ignoreSelection: true, stopEvent: () => true }));
              }
            });
            for (const b of plan.breaks) {
              const node = doc.nodeAt(b.pos);
              if (node?.type.name === 'pageBreak') out.push(Decoration.node(b.pos, b.pos + node.nodeSize, { style: `height: ${b.height}px` }));
            }
            for (const t of plan.tables) {
              const node = doc.nodeAt(t.pos);
              if (node?.type.name === 'table') out.push(Decoration.node(t.pos, t.pos + node.nodeSize, { style: `height: ${t.height}px` }));
            }
            return DecorationSet.create(doc, out);
          },
        },
        view: (view) => {
          live = view;
          let queued = false;
          let busy = false;
          let passes = 0;
          let frame = 0;
          let timer = 0;
          const tried = new Set<string>(); // the plans of this run: one that comes back is a circle, and the run stops there
          const settle = (budget = BUDGET_MS): void => {
            frame = 0;
            window.clearTimeout(timer);
            timer = 0;
            if (view.isDestroyed || !storage.geometry) return;
            busy = true;
            let again = false;
            try {
              const began = performance.now();
              for (;;) {
                const plan = KEY.getState(view.state) ?? EMPTY_PLAN;
                const painted = snap;
                paint(plan);
                let measured = measure(view, plan);
                if (measured && snap !== painted) {
                  // the measure found how short the browser sets a line: the pages are drawn again to that
                  paint(plan);
                  measured = measure(view, plan);
                }
                const geo = geometry();
                const next = measured && geo ? revise(plan, measured, geo) : plan;
                if (next === plan) {
                  draw(plan);
                  if (measured) placeNotes(plan, measured);
                  passes = 0;
                  tried.clear();
                  break;
                }
                passes += 1;
                // (with what it was measured against: a plan that comes back after the notes or the blocks
                // changed, as while a page is still loading, is not a circle)
                const seen = measured ? `${measured.blocks.length}:${measured.notes.length}:${Math.round(measured.notes.reduce((all, n) => all + n.height, 0))}` : '';
                const mark = `${JSON.stringify(next)}|${seen}`;
                if (passes > MAX_PASSES || tried.has(mark)) {
                  console.warn('litwik: the pages did not settle', passes, mark); // a layout it cannot decide: stop rather than spin
                  draw(plan);
                  if (measured) placeNotes(plan, measured);
                  break;
                }
                tried.add(mark);
                view.dispatch(view.state.tr.setMeta(KEY, next).setMeta('addToHistory', false));
                if (performance.now() - began > budget) {
                  paint(next);
                  draw(next);
                  const now = measure(view, next);
                  if (now) placeNotes(next, now);
                  again = true;
                  break;
                }
              }
            } finally {
              busy = false;
            }
            if (again) {
              const asked = requestAnimationFrame(() => settle());
              frame = asked;
              timer = window.setTimeout(() => {
                cancelAnimationFrame(asked);
                settle(IDLE_BUDGET_MS);
              }, STARVED_MS);
            }
          };
          const schedule = (): void => {
            if (queued || busy || frame) return;
            queued = true;
            queueMicrotask(() => {
              queued = false;
              settle();
            });
          };
          storage.refresh = () => {
            passes = 0;
            tried.clear();
            const plan = KEY.getState(view.state) ?? EMPTY_PLAN;
            paint(plan);
            // the footers and headers are drawn again even when no page moves
            for (let k = 0; k < pageCount(plan) - 1; k += 1) {
              bandInto(part(k + 1).foot, storage.bands(k, pageCount(plan)).footer);
              bandInto(part(k + 1).head, storage.bands(k + 1, pageCount(plan)).header);
            }
            schedule();
          };
          // pictures that load, fonts that arrive and notes that grow move the text without a change to it
          const watch = new ResizeObserver(schedule);
          watch.observe(view.dom);
          void document.fonts?.ready.then(schedule);
          schedule();
          return {
            update: (_view, previous) => {
              if (!busy) {
                // A new run starts only when the text changed. Other updates (the editor's options set again when
                // the page count reaches the app, a selection) go on with this run, so that a layout that does not
                // settle still meets MAX_PASSES and the circle check, and stops.
                if (view.state.doc !== previous.doc) {
                  passes = 0;
                  tried.clear();
                }
                schedule();
              }
            },
            destroy: () => {
              watch.disconnect();
              if (frame) cancelAnimationFrame(frame);
              window.clearTimeout(timer);
              storage.refresh = () => undefined;
              live = null;
            },
          };
        },
      }),
    ];
  },
});
