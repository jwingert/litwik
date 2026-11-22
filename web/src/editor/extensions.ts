/* What the writer's editor adds to the toolkit's own nodes and marks:

   ParagraphFormat  indents, first-line or hanging indent, space before and after, line spacing and a named style
                    (title, subtitle, caption), as attributes of paragraphs and headings
   BlockId          a `data-id` on every block that stays with it while it is edited, so a reviewed Word copy can be
                    matched back to the draft paragraph by paragraph
   Citation         an inline citation of one or more works, each with the passage it rests on
   Figure           an image with its caption
   PageBreak        a forced page break

   The HTML these write is the document format the service reads (richdoc.py). */

import { Extension, mergeAttributes, Node } from '@tiptap/core';
import type { Node as ProseNode } from '@tiptap/pm/model';
import { Plugin, PluginKey } from '@tiptap/pm/state';

import { parsePoints } from '../lib/page';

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
    figure: { insertFigure: (src: string, caption: string) => ReturnType };
    pageBreak: { insertPageBreak: () => ReturnType };
  }
  interface Storage {
    citation: { label: (cites: string) => string; listeners: Set<() => void> };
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

const IDENTIFIED = new Set(['paragraph', 'heading', 'codeBlock', 'figure', 'table']);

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

export const Citation = Node.create({
  name: 'citation',
  group: 'inline',
  inline: true,
  atom: true,
  selectable: true,
  addStorage() {
    return { label: (cites: string) => cites, listeners: new Set<() => void>() };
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
    return ({ node, editor }) => {
      const dom = document.createElement('span');
      dom.className = 'cite';
      let cites = String(node.attrs.cites);
      const draw = (): void => {
        dom.setAttribute('data-cite', cites);
        dom.textContent = editor.storage.citation.label(cites);
        dom.title = cites.split(';').join(', ');
      };
      draw();
      editor.storage.citation.listeners.add(draw);
      return {
        dom,
        update: (next) => {
          if (next.type.name !== 'citation') return false;
          cites = String(next.attrs.cites);
          draw();
          return true;
        },
        destroy: () => {
          editor.storage.citation.listeners.delete(draw);
        },
      };
    };
  },
  addCommands() {
    return {
      insertCitation:
        (cites) =>
        ({ commands }) =>
          commands.insertContent({ type: 'citation', attrs: { cites } }),
    };
  },
});

export const Figure = Node.create({
  name: 'figure',
  group: 'block',
  content: 'inline*',
  draggable: true,
  isolating: true,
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
    return ({ node, editor }) => {
      const dom = document.createElement('figure');
      const img = document.createElement('img');
      const caption = document.createElement('figcaption');
      img.contentEditable = 'false';
      img.draggable = false;
      const draw = (n: ProseNode): void => {
        img.src = editor.storage.figure.resolve(String(n.attrs.src));
        img.style.width = `${Number(n.attrs.width) || 100}%`;
        dom.setAttribute('data-id', String(n.attrs.id ?? ''));
      };
      draw(node);
      dom.append(img, caption);
      return {
        dom,
        contentDOM: caption,
        update: (next) => {
          if (next.type.name !== 'figure') return false;
          draw(next);
          return true;
        },
      };
    };
  },
  addCommands() {
    return {
      insertFigure:
        (src, caption) =>
        ({ commands }) =>
          commands.insertContent([
            { type: 'figure', attrs: { src }, content: caption ? [{ type: 'text', text: caption }] : [] },
            { type: 'paragraph' },
          ]),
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

/** Where a run of text sits in the document: positions to select, or null. Inline nodes without text are stepped over. */
export function findText(doc: ProseNode, text: string): { from: number; to: number } | null {
  const wanted = text.trim();
  if (!wanted) return null;
  let found: { from: number; to: number } | null = null;
  doc.descendants((node, pos) => {
    if (found) return false;
    if (!node.isTextblock) return true;
    const map: number[] = []; // for each character of the block's text, its position in the document
    let content = '';
    node.forEach((child, offset) => {
      if (!child.isText) return;
      const value = child.text ?? '';
      for (let i = 0; i < value.length; i += 1) map.push(pos + 1 + offset + i);
      content += value;
    });
    const at = content.indexOf(wanted);
    if (at >= 0) {
      const last = map[at + wanted.length - 1];
      const first = map[at];
      if (first !== undefined && last !== undefined) found = { from: first, to: last + 1 };
    }
    return false;
  });
  return found;
}
