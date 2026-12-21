/* What the writer's editor adds to the toolkit's own nodes and marks:

   ParagraphFormat  indents, first-line or hanging indent, space before and after, line spacing and a named style
                    (title, subtitle, caption), as attributes of paragraphs and headings
   BlockId          a `data-id` on every block and footnote that stays with it while it is edited, so a reviewed
                    Word copy can be matched back to the draft paragraph by paragraph
   Citation         an inline citation of one or more works, each with the passage it rests on
   Figure           a picture with its caption: resized by its corner, placed left, centre or right, with text
                    wrapping around it on one side if wanted
   MoveBlock        moves the block under the cursor up or down
   KeptSelection    shows what is selected while the cursor is elsewhere (in the chat's box), as Word's grey selection does
   PageBreak        a forced page break

   Footnotes are in footnote.ts. The HTML these write is the document format the service reads (richdoc.py). */

import { type Editor, Extension, mergeAttributes, Node } from '@tiptap/core';
import type { Node as ProseNode } from '@tiptap/pm/model';
import { NodeSelection, Plugin, PluginKey, TextSelection } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';

import { cropLayout, cropValue, parseCrop } from '../lib/crop';
import { type StyledCitations, styledCitation } from '../lib/draft';
import { parsePoints } from '../lib/page';
import { remoteHost } from '../lib/pictures';

export interface ParagraphAttrs {
  indentLeft?: number | null;
  indentRight?: number | null;
  /** positive: the first line is indented; negative: the others are (a hanging indent) */
  firstLine?: number | null;
  spaceBefore?: number | null;
  spaceAfter?: number | null;
  lineHeight?: number | null;
  pstyle?: string | null;
}

declare module '@tiptap/core' {
  interface Commands<ReturnType> {
    paragraphFormat: {
      setParagraphFormat: (attrs: ParagraphAttrs) => ReturnType;
      /** move the paragraph's left edge by this many points (lists move a level instead) */
      shiftIndent: (points: number) => ReturnType;
    };
    citation: { insertCitation: (cites: string) => ReturnType };
    figure: {
      /** `width`: percent of the text width (the picture's own size within the page, from the service); 100 when not given */
      insertFigure: (src: string, caption: string, width?: number) => ReturnType;
      /** `crop`: what is cut from each side, as lib/crop.ts writes it; null takes the crop back */
      setFigure: (attrs: { width?: number; captionWidth?: number | null; wrap?: FigureWrap; align?: FigureAlign; crop?: string | null }) => ReturnType;
    };
    moveBlock: { moveBlock: (direction: 'up' | 'down') => ReturnType };
    pageBreak: { insertPageBreak: () => ReturnType };
  }
  interface Storage {
    citation: { label: (cites: string) => string; listeners: Set<() => void>; styled: StyledCitations | null };
    figure: { resolve: (src: string) => string };
  }
}

const length = (property: 'marginLeft' | 'marginRight' | 'textIndent' | 'marginTop' | 'marginBottom', css: string, name: keyof ParagraphAttrs) => ({
  default: null,
  parseHTML: (element: HTMLElement) => parsePoints(element.style[property]),
  renderHTML: (attrs: Record<string, unknown>) => (attrs[name] === null || attrs[name] === undefined ? {} : { style: `${css}: ${String(attrs[name])}pt` }),
});

export const ParagraphFormat = Extension.create({
  name: 'paragraphFormat',
  addGlobalAttributes() {
    return [
      {
        types: ['paragraph', 'heading'],
        attributes: {
          indentLeft: length('marginLeft', 'margin-left', 'indentLeft'),
          indentRight: length('marginRight', 'margin-right', 'indentRight'),
          firstLine: length('textIndent', 'text-indent', 'firstLine'),
          spaceBefore: length('marginTop', 'margin-top', 'spaceBefore'),
          spaceAfter: length('marginBottom', 'margin-bottom', 'spaceAfter'),
          lineHeight: {
            default: null,
            parseHTML: (element: HTMLElement) => (element.style.lineHeight && !Number.isNaN(Number(element.style.lineHeight)) ? Number(element.style.lineHeight) : null),
            renderHTML: (attrs: Record<string, unknown>) => (attrs.lineHeight ? { style: `line-height: ${String(attrs.lineHeight)}` } : {}),
          },
          pstyle: {
            default: null,
            parseHTML: (element: HTMLElement) => element.getAttribute('data-style'),
            renderHTML: (attrs: Record<string, unknown>) => (attrs.pstyle ? { 'data-style': String(attrs.pstyle) } : {}),
          },
        },
      },
    ];
  },
  addProseMirrorPlugins() {
    // Word counts line spacing in lines of the font. The saved `line-height: 2` says "double"; the page is told the
    // multiple as --L and the style sheet multiplies it by the font's line height (see .sheet in styles.css).
    let seen: ProseNode | null = null;
    let set = DecorationSet.empty;
    return [
      new Plugin({
        key: new PluginKey('lineSpacing'),
        props: {
          decorations: (state) => {
            if (state.doc !== seen) {
              const out: Decoration[] = [];
              state.doc.descendants((node, pos) => {
                if (!node.isTextblock) return true;
                const multiple = Number(node.attrs.lineHeight);
                if (multiple > 0) out.push(Decoration.node(pos, pos + node.nodeSize, { style: `--L: ${multiple}` }));
                // A paragraph with a hanging indent keeps its first words together: alone, a first word narrower than
                // the indent finds room beside the gap between two pages and is left behind there.
                const first = node.firstChild;
                const words = Number(node.attrs.firstLine) < 0 && first?.isText ? /^\s*\S+(?:\s+\S+){0,2}/.exec(first.text ?? '') : null;
                if (words) out.push(Decoration.inline(pos + 1, pos + 1 + words[0].length, { class: 'hang-start' }));
                return false;
              });
              seen = state.doc;
              set = DecorationSet.create(state.doc, out);
            }
            return set;
          },
        },
      }),
    ];
  },
  addCommands() {
    return {
      setParagraphFormat:
        (attrs) =>
        ({ commands }) => {
          const a = commands.updateAttributes('paragraph', attrs);
          const b = commands.updateAttributes('heading', attrs);
          return a || b;
        },
      shiftIndent:
        (points) =>
        ({ editor, commands }) => {
          if (editor.isActive('listItem')) return points > 0 ? commands.sinkListItem('listItem') : commands.liftListItem('listItem');
          const current = Number(editor.getAttributes(editor.isActive('heading') ? 'heading' : 'paragraph').indentLeft ?? 0);
          const next = Math.max(0, current + points);
          return commands.setParagraphFormat({ indentLeft: next === 0 ? null : next });
        },
    };
  },
});

const IDENTIFIED = new Set(['paragraph', 'heading', 'codeBlock', 'figure', 'table', 'footnote', 'mathDisplay', 'textBox']);

export function newBlockId(): string {
  return `b${Math.random().toString(16).slice(2, 10).padEnd(8, '0')}`;
}

export const BlockId = Extension.create({
  name: 'blockId',
  addGlobalAttributes() {
    return [
      {
        types: [...IDENTIFIED],
        attributes: {
          id: {
            default: null,
            keepOnSplit: false, // the new paragraph of a split gets an id of its own
            parseHTML: (element: HTMLElement) => element.getAttribute('data-id'),
            renderHTML: (attrs: Record<string, unknown>) => (attrs.id ? { 'data-id': String(attrs.id) } : {}),
          },
        },
      },
    ];
  },
  addProseMirrorPlugins() {
    const fill = (doc: ProseNode, tr: import('@tiptap/pm/state').Transaction): boolean => {
      const seen = new Set<string>();
      let changed = false;
      doc.descendants((node, pos) => {
        if (!IDENTIFIED.has(node.type.name)) return;
        const id = node.attrs.id as string | null;
        if (!id || seen.has(id)) {
          const fresh = newBlockId();
          tr.setNodeMarkup(pos, undefined, { ...node.attrs, id: fresh });
          seen.add(fresh);
          changed = true;
        } else seen.add(id);
      });
      return changed;
    };
    return [
      new Plugin({
        key: new PluginKey('blockId'),
        view: (view) => {
          // a document opened without ids gets them once it is on screen, from the state as it then stands
          window.setTimeout(() => {
            if (view.isDestroyed) return;
            const tr = view.state.tr.setMeta('addToHistory', false);
            if (fill(view.state.doc, tr)) view.dispatch(tr);
          }, 0);
          return {};
        },
        appendTransaction: (transactions, _old, state) => {
          if (!transactions.some((t) => t.docChanged)) return null;
          const tr = state.tr.setMeta('addToHistory', false);
          return fill(state.doc, tr) ? tr : null;
        },
      }),
    ];
  },
});

const places = new WeakMap<ProseNode, number[]>();

/** The place of the citation at `pos` among the document's citations, in the order of the text (those inside
    footnotes among them); -1 when there is none there. */
export function citationIndex(doc: ProseNode, pos: number): number {
  let all = places.get(doc);
  if (!all) {
    const found: number[] = [];
    doc.descendants((node, at) => {
      if (node.type.name === 'citation') found.push(at);
    });
    all = found;
    places.set(doc, all);
  }
  return all.indexOf(pos);
}

/**
 * A citation as it is drawn, and drawn again when the reference list or the styled citations change. With the
 * document's citation style on show it reads as the export will set it ("(Schneider et al. 2014)", a raised number);
 * otherwise, and until the styled text for it has come, as a short label. `where` gives its position in the document.
 */
export function citationChip(cites: string, editor: Editor, where?: () => number | null): { dom: HTMLElement; set: (cites: string) => void; destroy: () => void } {
  const dom = document.createElement('span');
  dom.className = 'cite';
  let now = cites;
  let styledFor = ''; // the citation the styled text on show was made for
  const draw = (): void => {
    dom.setAttribute('data-cite', now);
    dom.title = now.split(';').join(', ');
    const storage = editor.storage.citation;
    const at = storage.styled && where ? where() : null;
    const html = at === null ? null : styledCitation(storage.styled, citationIndex(editor.state.doc, at), now);
    if (html !== null) {
      dom.innerHTML = html; // (made by the service from a short list of inline tags)
      dom.classList.add('cite--styled');
      styledFor = now;
    } else if (!(storage.styled && styledFor === now && dom.classList.contains('cite--styled'))) {
      // (a citation whose styled text is only out of date keeps it until the new one comes: no flicker while typing)
      dom.textContent = storage.label(now);
      dom.classList.remove('cite--styled');
      styledFor = '';
    }
  };
  draw();
  editor.storage.citation.listeners.add(draw);
  return {
    dom,
    set: (next) => {
      now = next;
      draw();
    },
    destroy: () => {
      editor.storage.citation.listeners.delete(draw);
    },
  };
}

export const Citation = Node.create({
  name: 'citation',
  group: 'inline',
  inline: true,
  atom: true,
  selectable: true,
  addStorage() {
    return { label: (cites: string) => cites, listeners: new Set<() => void>(), styled: null as StyledCitations | null };
  },
  addAttributes() {
    return {
      cites: {
        default: '',
        parseHTML: (element: HTMLElement) => element.getAttribute('data-cite') ?? '',
        renderHTML: (attrs: Record<string, unknown>) => ({ 'data-cite': String(attrs.cites ?? '') }),
      },
    };
  },
  parseHTML() {
    return [{ tag: 'span[data-cite]' }];
  },
  renderHTML({ HTMLAttributes }) {
    return ['span', mergeAttributes(HTMLAttributes)];
  },
  addNodeView() {
    return ({ node, editor, getPos }) => {
      const chip = citationChip(String(node.attrs.cites), editor, () => {
        const pos = getPos();
        return typeof pos === 'number' ? pos : null;
      });
      return {
        dom: chip.dom,
        update: (next) => {
          if (next.type.name !== 'citation') return false;
          chip.set(String(next.attrs.cites));
          return true;
        },
        destroy: chip.destroy,
      };
    };
  },
  addCommands() {
    return {
      insertCitation:
        (cites) =>
        ({ state, commands }) => {
          const selected = (state.selection as { node?: ProseNode }).node;
          if (selected?.type.name === 'citation') {
            const all = [...String(selected.attrs.cites).split(';'), ...cites.split(';')].filter(Boolean);
            const keys = new Set<string>();
            const merged = all.filter((c) => {
              const key = c.split('#')[0] ?? c;
              if (keys.has(key)) return false;
              keys.add(key);
              return true;
            });
            return commands.updateAttributes('citation', { cites: merged.join(';') });
          }
          // with text selected, the citation goes after it: it never takes the text's place
          if (state.selection instanceof TextSelection && !state.selection.empty) {
            return commands.insertContentAt(state.selection.to, { type: 'citation', attrs: { cites } });
          }
          return commands.insertContent({ type: 'citation', attrs: { cites } });
        },
    };
  },
});

/** none: text above and below. left, right: the picture on that side, the text flowing past it on the other. both:
    the picture in the middle and the text on both sides of it, which Word lays out and a browser cannot: on the page
    such a picture stands as with text above and below, and the Word file has the text beside it. */
export type FigureWrap = 'none' | 'left' | 'right' | 'both';
export type FigureAlign = 'left' | 'center' | 'right';

/** A picture with its caption. It takes a share of the text width, sits left, centred or right, and text can wrap
    around it on one side, as with Word's "Square" wrapping. The caption is as wide as the picture (locked) or has a
    width of its own (captionWidth, unlocked); the figure is as wide as the wider of the two. */
export const Figure = Node.create({
  name: 'figure',
  group: 'block',
  content: 'inline*',
  draggable: true,
  isolating: true,
  selectable: true,
  addStorage() {
    return { resolve: (src: string) => src };
  },
  addAttributes() {
    return {
      src: { default: '', renderHTML: () => ({}) },
      /** percent of the text width */
      width: {
        default: 100,
        parseHTML: (element: HTMLElement) => Number(element.getAttribute('data-width')) || 100,
        renderHTML: (attrs: Record<string, unknown>) => ({ 'data-width': String(attrs.width ?? 100) }),
      },
      /** the caption's own share of the text width, in percent; null: as wide as the picture */
      captionWidth: {
        default: null,
        parseHTML: (element: HTMLElement) => Number(element.getAttribute('data-caption-width')) || null,
        renderHTML: (attrs: Record<string, unknown>) => (attrs.captionWidth ? { 'data-caption-width': String(attrs.captionWidth) } : {}),
      },
      /** text flows past the picture on its other side */
      wrap: {
        default: 'none',
        parseHTML: (element: HTMLElement) => (['left', 'right', 'both'].includes(element.getAttribute('data-wrap') ?? '') ? element.getAttribute('data-wrap') : 'none'),
        renderHTML: (attrs: Record<string, unknown>) => (attrs.wrap && attrs.wrap !== 'none' ? { 'data-wrap': String(attrs.wrap) } : {}),
      },
      align: {
        default: 'center',
        parseHTML: (element: HTMLElement) => (['left', 'right'].includes(element.getAttribute('data-align') ?? '') ? element.getAttribute('data-align') : 'center'),
        renderHTML: (attrs: Record<string, unknown>) => (attrs.align && attrs.align !== 'center' ? { 'data-align': String(attrs.align) } : {}),
      },
      /** what is cut from each side of the picture, in percent: "left top right bottom" (lib/crop.ts). The file is whole. */
      crop: {
        default: null,
        parseHTML: (element: HTMLElement) => cropValue(parseCrop(element.getAttribute('data-crop'))) || null,
        renderHTML: (attrs: Record<string, unknown>) => (attrs.crop ? { 'data-crop': String(attrs.crop) } : {}),
      },
    };
  },
  parseHTML() {
    return [
      {
        tag: 'figure',
        contentElement: (element: HTMLElement) => element.querySelector('figcaption') ?? element,
        getAttrs: (element: HTMLElement) => ({ src: element.querySelector('img')?.getAttribute('src') ?? '' }),
      },
    ];
  },
  renderHTML({ node, HTMLAttributes }) {
    return ['figure', mergeAttributes(HTMLAttributes), ['img', { src: String(node.attrs.src) }], ['figcaption', 0]];
  },
  addNodeView() {
    return ({ node, editor, getPos }) => {
      const dom = document.createElement('figure');
      const frame = document.createElement('div');
      const clip = document.createElement('div');
      const img = document.createElement('img');
      const grip = document.createElement('span');
      const capbox = document.createElement('div');
      const capgrip = document.createElement('span');
      const caption = document.createElement('figcaption');
      frame.className = 'figure__frame';
      frame.contentEditable = 'false';
      clip.className = 'figure__clip';
      img.draggable = false;
      grip.className = 'figure__grip';
      grip.title = 'Drag to resize';
      capbox.className = 'figure__capbox';
      capgrip.className = 'figure__grip figure__grip--caption';
      capgrip.contentEditable = 'false';
      capgrip.title = 'Drag to resize the caption';
      clip.append(img);
      frame.append(clip, grip);
      capbox.append(caption, capgrip);
      dom.append(frame, capbox);
      let current = node;
      // a cropped picture shows through a box of the kept part's shape; the shape is known once the picture has loaded
      const cut = (): void => {
        const crop = parseCrop(current.attrs.crop as string | null);
        if (crop && img.naturalWidth && img.naturalHeight) {
          const lay = cropLayout(crop, img.naturalWidth, img.naturalHeight);
          clip.classList.add('figure__clip--on');
          clip.style.aspectRatio = String(lay.ratio);
          clip.style.maxWidth = `calc((var(--page-text, 648pt) - var(--beside, 6em)) * ${lay.ratio})`; // with its caption, it fits on one page (--beside: styles.css)
          Object.assign(img.style, { position: 'absolute', ...lay.picture });
        } else {
          clip.classList.remove('figure__clip--on');
          clip.removeAttribute('style');
          img.removeAttribute('style');
        }
      };
      // The figure is as wide as the wider of picture and caption; each takes its share of that.
      const size = (picture: number, words: number | null): void => {
        const wide = words === null ? picture : Math.max(picture, words);
        dom.style.width = `${wide}%`;
        frame.style.width = `${(picture / wide) * 100}%`;
        capbox.style.width = `${((words ?? picture) / wide) * 100}%`;
        dom.dataset.caption = words === null ? 'locked' : 'own';
      };
      const draw = (n: ProseNode): void => {
        current = n;
        const src = editor.storage.figure.resolve(String(n.attrs.src));
        // a picture kept on another site is not the document's: it is not loaded, and a box says where it is
        const away = remoteHost(String(n.attrs.src), window.location.origin);
        if (away) {
          img.removeAttribute('src');
          frame.dataset.away = away;
        } else {
          delete frame.dataset.away;
          if (img.getAttribute('src') !== src) img.src = src;
        }
        size(Number(n.attrs.width) || 100, n.attrs.captionWidth == null ? null : Number(n.attrs.captionWidth) || null);
        // text on both sides is Word's to lay out: on the page the picture stands in the middle, text above and below
        const both = n.attrs.wrap === 'both';
        dom.dataset.wrap = both ? 'none' : String(n.attrs.wrap ?? 'none');
        dom.dataset.align = both ? 'center' : String(n.attrs.align ?? 'center');
        frame.title = away
          ? 'This picture is kept on another site, not in the document, so the Word file will not have it. Save the picture and drop the file on the page to bring it in.'
          : both
            ? 'In the Word file the text flows on both sides of this picture'
            : '';
        dom.dataset.id = String(n.attrs.id ?? '');
        caption.dataset.empty = n.content.size === 0 ? 'true' : 'false';
        cut();
      };
      img.addEventListener('load', cut);
      // The picture and its caption fit on one page together: a figure taller than a page would be carried below
      // every page end the layout puts before it (editor/pages.ts), and the pages would never settle. The caption's
      // height is kept on the figure (--cap), and styles.css takes it from the room the picture may fill.
      const captionHeight = (): void => {
        const zoom = Number(getComputedStyle(dom.closest('.sheet') ?? dom).zoom) || 1; // (the zoom scales what is measured, not the lengths set)
        const tall = `${Math.round((caption.getBoundingClientRect().height / zoom) * 4) / 4}px`;
        if (dom.style.getPropertyValue('--cap') !== tall) dom.style.setProperty('--cap', tall);
      };
      const watch = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(captionHeight);
      watch?.observe(caption);
      draw(node);
      // Drag a grip to resize the picture or, when it has a width of its own, the caption.
      const drag = (handle: HTMLElement, part: 'width' | 'captionWidth'): void =>
        handle.addEventListener('mousedown', (event) => {
          event.preventDefault();
          event.stopPropagation();
          const text = dom.closest('.sheet__text');
          const box = (part === 'width' ? frame : capbox).getBoundingClientRect();
          const full = text ? text.getBoundingClientRect().width : dom.getBoundingClientRect().width; // both measured on screen, so zoom cancels out
          const middle = current.attrs.wrap === 'both' || (current.attrs.wrap === 'none' && current.attrs.align === 'center');
          const grows = current.attrs.wrap === 'right' || (current.attrs.wrap === 'none' && current.attrs.align === 'right') ? -1 : 1;
          const twice = middle ? 2 : 1; // a centred picture grows on both sides
          const picture = Number(current.attrs.width) || 100;
          const words = current.attrs.captionWidth == null ? null : Number(current.attrs.captionWidth) || picture;
          let width = part === 'width' ? picture : (words ?? picture);
          const move = (e: MouseEvent): void => {
            const wide = box.width + (e.clientX - event.clientX) * grows * twice;
            width = Math.round(Math.min(100, Math.max(10, (wide / full) * 100)));
            if (part === 'width') size(width, words);
            else size(picture, width);
          };
          const up = (): void => {
            document.removeEventListener('mousemove', move);
            document.removeEventListener('mouseup', up);
            const pos = getPos();
            if (typeof pos === 'number' && width !== current.attrs[part]) editor.view.dispatch(editor.state.tr.setNodeMarkup(pos, undefined, { ...current.attrs, [part]: width }));
          };
          document.addEventListener('mousemove', move);
          document.addEventListener('mouseup', up);
        });
      drag(grip, 'width');
      drag(capgrip, 'captionWidth');
      return {
        dom,
        contentDOM: caption,
        update: (next) => {
          if (next.type.name !== 'figure') return false;
          draw(next);
          return true;
        },
        stopEvent: (event) => event.target === grip || event.target === capgrip,
        ignoreMutation: (mutation) => !caption.contains(mutation.target),
        destroy: () => watch?.disconnect(),
      };
    };
  },
  addCommands() {
    return {
      insertFigure:
        (src, caption, width) =>
        ({ commands }) =>
          commands.insertContent([
            { type: 'figure', attrs: width ? { src, width } : { src }, content: caption ? [{ type: 'text', text: caption }] : [] },
            { type: 'paragraph' },
          ]),
      setFigure:
        (attrs) =>
        ({ commands }) =>
          commands.updateAttributes('figure', attrs),
    };
  },
});

/** Move the block the cursor is in (a paragraph, a picture, a table) one block up or down. */
export const MoveBlock = Extension.create({
  name: 'moveBlock',
  addCommands() {
    return {
      moveBlock:
        (direction) =>
        ({ state, dispatch }) => {
          const { $from } = state.selection;
          if ($from.depth < 1 && !(state.selection as { node?: ProseNode }).node) return false;
          const index = $from.index(0);
          const target = direction === 'up' ? index - 1 : index + 1;
          if (target < 0 || target >= state.doc.childCount) return false;
          if (dispatch) {
            const node = state.doc.child(index);
            let start = 0;
            for (let i = 0; i < index; i += 1) start += state.doc.child(i).nodeSize;
            const other = state.doc.child(target);
            const tr = state.tr.delete(start, start + node.nodeSize);
            const at = direction === 'up' ? start - other.nodeSize : start + other.nodeSize;
            tr.insert(at, node);
            tr.setSelection(NodeSelection.create(tr.doc, at)).scrollIntoView();
            dispatch(tr);
          }
          return true;
        },
    };
  },
  addKeyboardShortcuts() {
    return {
      'Alt-Shift-ArrowUp': () => this.editor.commands.moveBlock('up'),
      'Alt-Shift-ArrowDown': () => this.editor.commands.moveBlock('down'),
    };
  },
});

export const PageBreak = Node.create({
  name: 'pageBreak',
  group: 'block',
  atom: true,
  selectable: true,
  parseHTML() {
    return [{ tag: 'div[data-page-break]' }];
  },
  renderHTML() {
    return ['div', { 'data-page-break': 'true', class: 'pagebreak' }];
  },
  addKeyboardShortcuts() {
    return { 'Mod-Enter': () => this.editor.commands.insertPageBreak() };
  },
  addCommands() {
    return {
      insertPageBreak:
        () =>
        ({ commands }) =>
          commands.insertContent([{ type: 'pageBreak' }, { type: 'paragraph' }]),
    };
  },
});

/** Where a run of text sits in the document: positions to select, or null. An in-line equation is read as `$LATEX$`,
    the way an agent writes it, and is found whole; other inline nodes without text are stepped over. */
export function findText(doc: ProseNode, text: string): { from: number; to: number } | null {
  const wanted = text.trim();
  if (!wanted) return null;
  let found: { from: number; to: number } | null = null;
  doc.descendants((node, pos) => {
    if (found) return false;
    if (!node.isTextblock) return true;
    // for each character of the block's text, where it starts and ends in the document (each character of an
    // equation starts and ends where the equation does)
    const starts: number[] = [];
    const ends: number[] = [];
    let content = '';
    node.forEach((child, offset) => {
      const at = pos + 1 + offset;
      let value = '';
      if (child.type.name === 'mathInline') value = `$${String(child.attrs.latex ?? '')}$`;
      else if (child.isText) value = child.text ?? '';
      else return;
      for (let i = 0; i < value.length; i += 1) {
        starts.push(child.isText ? at + i : at);
        ends.push(child.isText ? at + i + 1 : at + child.nodeSize);
      }
      content += value;
    });
    const at = content.indexOf(wanted);
    if (at >= 0) {
      const first = starts[at];
      const last = ends[at + wanted.length - 1];
      if (first !== undefined && last !== undefined) found = { from: first, to: last };
    }
    return false;
  });
  return found;
}

const KEPT = new PluginKey<boolean>('keptSelection');

/**
 * While the editor does not have the cursor, the browser stops drawing its selection. The chat is told what is
 * selected, so the page goes on showing it: the selected text is marked until the cursor comes back.
 */
export const KeptSelection = Extension.create({
  name: 'keptSelection',
  addProseMirrorPlugins() {
    const away = (view: import('@tiptap/pm/view').EditorView, is: boolean): boolean => {
      if (KEPT.getState(view.state) !== is) view.dispatch(view.state.tr.setMeta(KEPT, is).setMeta('addToHistory', false));
      return false;
    };
    return [
      new Plugin<boolean>({
        key: KEPT,
        state: {
          init: () => false,
          apply: (tr, was) => {
            const now = tr.getMeta(KEPT) as boolean | undefined;
            return typeof now === 'boolean' ? now : was;
          },
        },
        props: {
          decorations: (state) => {
            const { from, to, empty } = state.selection;
            if (!KEPT.getState(state) || empty || state.selection instanceof NodeSelection) return null;
            return DecorationSet.create(state.doc, [Decoration.inline(from, to, { class: 'kept-selection' })]);
          },
          handleDOMEvents: {
            blur: (view) => away(view, true),
            focus: (view) => away(view, false),
          },
        },
      }),
    ];
  },
});
