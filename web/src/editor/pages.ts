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
   - lib/pages.ts decides the rest from the page as measured: the number of pages, those heights, and where a page
     ends early so that no line or heading is left alone. It corrects one thing at a time; `settle` lays out and
     asks again until nothing changes. */

import { Extension } from '@tiptap/core';
import type { Node as ProseNode } from '@tiptap/pm/model';
import { Plugin, PluginKey, Selection } from '@tiptap/pm/state';
import { Decoration, DecorationSet, type EditorView } from '@tiptap/pm/view';

import type { Band } from '../lib/page';
import { type Block, type BlockKind, EMPTY_PLAN, type Geometry, type Line, linesOf, mapPlan, type Measure, pageCount, type Plan, revise, type Span } from '../lib/pages';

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
const TEXT = new Set(['paragraph', 'heading', 'bulletList', 'orderedList', 'blockquote', 'codeBlock']);
const TEXTBLOCKS = 'p, h1, h2, h3, pre';
/** how long one run of corrections may hold the page before it lets the browser draw and goes on */
const BUDGET_MS = 28;
const MAX_PASSES = 1500;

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
      const geo = storage.geometry;
      if (!geo) return;
      const count = pageCount(plan);
      for (let p = 0; p < count; p += 1) {
        const { gap, strut } = part(p);
        const slack = plan.ends[p]?.slack ?? 0;
        strut.style.height = `${geo.text - slack}px`;
        const before = p > 0 ? (plan.ends[p - 1]?.slack ?? 0) : 0;
        if (gap) {
          gap.style.height = `${before + geo.gap}px`;
          gap.style.setProperty('--slack', `${before}px`);
        }
      }
      plan.ends.forEach((end, k) => {
        if (end.split) (cut(k).firstElementChild as HTMLElement).style.height = `${end.split.height}px`;
      });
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
      const lineCache = new Map<Element, Line[]>();
      const lines = (el: Element): Line[] => {
        const had = lineCache.get(el);
        if (had) return had;
        const range = document.createRange();
        range.selectNodeContents(el);
        const boxes = [...range.getClientRects()].map((box) => ({ top: (box.top - origin) / zoom, bottom: (box.bottom - origin) / zoom }));
        const found = linesOf(boxes);
        const out = found.length ? found : [span(el)];
        lineCache.set(el, out);
        return out;
      };
      const textblocks = (el: Element): Element[] => (el.matches(TEXTBLOCKS) ? [el] : [...el.querySelectorAll(TEXTBLOCKS)]);
      const flowTop = (el: Element): number => {
        // where a wrapped picture would stand if nothing held it down: under the block before it
        let prev = el.previousElementSibling;
        while (prev && (prev.classList.contains('pageflow') || prev.matches('figure[data-wrap="left"], figure[data-wrap="right"]'))) prev = prev.previousElementSibling;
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
        const wrapped = name === 'figure' && node.attrs.wrap && node.attrs.wrap !== 'none';
        const kind: BlockKind = name === 'table' ? 'table' : name === 'figure' ? (wrapped ? 'float' : 'figure') : name === 'pageBreak' ? 'break' : TEXT.has(name) ? 'text' : 'other';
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
            if (inner.type.name !== 'figure' || !inner.attrs.wrap || inner.attrs.wrap === 'none') return true;
            const nested = block(inner, pos + 1 + offset);
            if (nested) floats.push(nested);
            return false;
          });
        }
      });

      // where the content ends: the last line of the text, the lowest picture, the last note
      let bottom = 0;
      const lastFlow = [...blocks].reverse().find((b) => b.kind !== 'float');
      if (lastFlow) {
        const el = elements.get(lastFlow) as HTMLElement;
        const last = lastFlow.kind === 'text' ? textblocks(el).pop() : undefined;
        bottom = last ? (lines(last).pop()?.bottom ?? lastFlow.bottom) : lastFlow.bottom;
      }
      for (const f of floats) bottom = Math.max(bottom, f.bottom);
      const lastNote = sheet?.querySelector('.sheet__notes')?.lastElementChild;
      if (lastNote) bottom = Math.max(bottom, span(lastNote).bottom);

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
          return { id: found.getAttribute('data-id') ?? '', top: span(found).top, lines: lines(found), first: index === 0 };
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
          let notes: Element | null = null;
          const tried = new Set<string>(); // the plans of this run: one that comes back is a circle, and the run stops there
          const settle = (): void => {
            frame = 0;
            const geo = storage.geometry;
            if (view.isDestroyed || !geo) return;
            // the notes under the text are part of the content: when they grow, the pages are laid out again
            const under = view.dom.closest('.sheet')?.querySelector('.sheet__notes') ?? null;
            if (under && under !== notes) {
              notes = under;
              watch.observe(under);
            }
            busy = true;
            let again = false;
            try {
              const began = performance.now();
              for (;;) {
                const plan = KEY.getState(view.state) ?? EMPTY_PLAN;
                paint(plan);
                const measured = measure(view, plan);
                const next = measured ? revise(plan, measured, geo) : plan;
                if (next === plan) {
                  draw(plan);
                  passes = 0;
                  tried.clear();
                  break;
                }
                passes += 1;
                const mark = JSON.stringify(next);
                if (passes > MAX_PASSES || tried.has(mark)) {
                  console.warn('litwik: the pages did not settle', passes, mark); // a layout it cannot decide: stop rather than spin
                  draw(plan);
                  break;
                }
                tried.add(mark);
                view.dispatch(view.state.tr.setMeta(KEY, next).setMeta('addToHistory', false));
                if (performance.now() - began > BUDGET_MS) {
                  paint(next);
                  draw(next);
                  again = true;
                  break;
                }
              }
            } finally {
              busy = false;
            }
            if (again) frame = requestAnimationFrame(settle);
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
            update: () => {
              if (!busy) {
                passes = 0;
                tried.clear();
                schedule();
              }
            },
            destroy: () => {
              watch.disconnect();
              if (frame) cancelAnimationFrame(frame);
              storage.refresh = () => undefined;
              live = null;
            },
          };
        },
      }),
    ];
  },
});
