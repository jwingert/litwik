/* A text box: paragraphs and display equations in a box that stands in the text flow, as Word's text box does.

   It takes a share of the text width (a grip at its corner sizes it), sits left, centred or right, can have text
   wrapping around it on one side, and has a border or none. It is moved by the handle at its top. A box stands at
   the top level of the document only, never in a list, quote or table: the document's content is `(block |
   topBlock)+` and a box is the one `topBlock`.

   Stored as `<div data-text-box="true" data-id="…" data-width="N">` holding `<p>` and `<div data-math-display>`;
   `data-align`, `data-wrap` and `data-border="none"` are written only when they are not the default (richdoc.py
   reads the same). */

import { mergeAttributes, Node } from '@tiptap/core';
import type { Node as ProseNode } from '@tiptap/pm/model';
import { type EditorState, NodeSelection, Plugin, PluginKey, Selection, TextSelection } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';

import { boxTargets } from '../lib/textbox';

export interface TextBoxAttrs {
  /** percent of the text width, 10–100 */
  width?: number;
  /** null: centred */
  align?: 'left' | 'right' | null;
  /** null: none */
  wrap?: 'left' | 'right' | 'both' | null;
  border?: boolean;
}

declare module '@tiptap/core' {
  interface Commands<ReturnType> {
    textBox: {
      /** the selected paragraphs and display equations in a new box; with none selected, an empty box after the block
          the cursor is in, with the cursor in it. Nothing in a box. */
      insertTextBox: () => ReturnType;
      /** change the box the cursor (or the node selection) is in; a wrap drops the box's align */
      setTextBox: (attrs: TextBoxAttrs) => ReturnType;
      /** the box's paragraphs and equations where it stood, ids kept, and no box */
      removeTextBox: () => ReturnType;
    };
  }
}

/** the box the selection is in or is, and where it starts; null when there is none */
function boxAt(state: EditorState): { pos: number; node: ProseNode } | null {
  const selected = state.selection instanceof NodeSelection ? state.selection.node : null;
  if (selected?.type.name === 'textBox') return { pos: state.selection.from, node: selected };
  const { $from } = state.selection;
  for (let depth = $from.depth; depth > 0; depth -= 1) {
    const node = $from.node(depth);
    if (node.type.name === 'textBox') return { pos: $from.before(depth), node };
  }
  return null;
}

/** The document with a place for text boxes: blocks, and at the top level only, boxes. It is TipTap's Document
    (StarterKit's, turned off with `document: false`) with that content, made here, since the Document package is
    only StarterKit's own dependency, not the app's. */
export const BoxedDocument = Node.create({
  name: 'doc',
  topNode: true,
  content: '(block | topBlock)+',
});

/** a width read from HTML: a whole percent of the text width, 10–100; missing or unreadable: 50 */
function readWidth(value: string | null): number {
  const n = Number(value);
  if (value === null || value.trim() === '' || !Number.isFinite(n)) return 50;
  return Math.round(Math.min(100, Math.max(10, n)));
}

export const TextBox = Node.create({
  name: 'textBox',
  group: 'topBlock',
  content: '(paragraph | mathDisplay)+',
  defining: true,
  isolating: true,
  draggable: true,
  addAttributes() {
    return {
      id: {
        default: null,
        keepOnSplit: false,
        parseHTML: (element: HTMLElement) => element.getAttribute('data-id'),
        renderHTML: (attrs: Record<string, unknown>) => (attrs.id ? { 'data-id': String(attrs.id) } : {}),
      },
      /** percent of the text width */
      width: {
        default: 50,
        parseHTML: (element: HTMLElement) => readWidth(element.getAttribute('data-width')),
        renderHTML: (attrs: Record<string, unknown>) => ({ 'data-width': String(attrs.width ?? 50) }),
      },
      /** left or right; null: centred. A wrapped box is not aligned (it stands on the side it wraps). */
      align: {
        default: null,
        parseHTML: (element: HTMLElement) => {
          const align = element.getAttribute('data-align');
          return align === 'left' || align === 'right' ? align : null;
        },
        renderHTML: (attrs: Record<string, unknown>) => (attrs.align && !attrs.wrap ? { 'data-align': String(attrs.align) } : {}),
      },
      /** left, right or both: text flows past the box; null: none */
      wrap: {
        default: null,
        parseHTML: (element: HTMLElement) => {
          const wrap = element.getAttribute('data-wrap');
          return wrap === 'left' || wrap === 'right' || wrap === 'both' ? wrap : null;
        },
        renderHTML: (attrs: Record<string, unknown>) => (attrs.wrap ? { 'data-wrap': String(attrs.wrap) } : {}),
      },
      border: {
        default: true,
        parseHTML: (element: HTMLElement) => element.getAttribute('data-border') !== 'none',
        renderHTML: (attrs: Record<string, unknown>) => (attrs.border === false ? { 'data-border': 'none' } : {}),
      },
    };
  },
  parseHTML() {
    return [{ tag: 'div[data-text-box]' }];
  },
  renderHTML({ HTMLAttributes }) {
    return ['div', mergeAttributes({ 'data-text-box': 'true' }, HTMLAttributes), 0];
  },
  addNodeView() {
    return ({ node, editor, getPos }) => {
      const dom = document.createElement('div');
      const handle = document.createElement('div');
      const body = document.createElement('div');
      const grip = document.createElement('div');
      dom.className = 'textbox';
      handle.className = 'textbox__handle';
      handle.contentEditable = 'false';
      handle.setAttribute('data-drag-handle', '');
      handle.title = 'Drag to move';
      body.className = 'textbox__body';
      grip.className = 'textbox__grip';
      grip.contentEditable = 'false';
      grip.title = 'Drag to resize';
      dom.append(handle, body, grip);
      let current = node;
      const mirror = (name: string, value: unknown): void => {
        if (value === null || value === undefined) dom.removeAttribute(name);
        else dom.setAttribute(name, String(value));
      };
      const draw = (n: ProseNode): void => {
        current = n;
        dom.style.width = `${Number(n.attrs.width) || 50}%`;
        mirror('data-id', n.attrs.id || null);
        mirror('data-wrap', n.attrs.wrap);
        mirror('data-align', n.attrs.wrap ? null : n.attrs.align);
        mirror('data-border', n.attrs.border === false ? 'none' : null);
      };
      draw(node);
      // Drag the grip to size the box, as a picture is sized (extensions.ts, Figure).
      grip.addEventListener('mousedown', (event) => {
        event.preventDefault();
        event.stopPropagation();
        const text = dom.closest('.sheet__text');
        const box = dom.getBoundingClientRect();
        const full = text ? text.getBoundingClientRect().width : box.width; // both measured on screen, so zoom cancels out
        const wrap = current.attrs.wrap as string | null;
        const align = wrap ? null : (current.attrs.align as string | null);
        const middle = wrap === 'both' || (!wrap && !align);
        const grows = wrap === 'right' || (!wrap && align === 'right') ? -1 : 1;
        const twice = middle ? 2 : 1; // a centred box grows on both sides
        let width = Number(current.attrs.width) || 50;
        const move = (e: MouseEvent): void => {
          const wide = box.width + (e.clientX - event.clientX) * grows * twice;
          width = Math.round(Math.min(100, Math.max(10, (wide / full) * 100)));
          dom.style.width = `${width}%`;
        };
        const up = (): void => {
          document.removeEventListener('mousemove', move);
          document.removeEventListener('mouseup', up);
          const pos = getPos();
          if (typeof pos === 'number' && width !== current.attrs.width) editor.view.dispatch(editor.state.tr.setNodeMarkup(pos, undefined, { ...current.attrs, width }));
          else draw(current);
        };
        document.addEventListener('mousemove', move);
        document.addEventListener('mouseup', up);
      });
      return {
        dom,
        contentDOM: body,
        update: (next) => {
          if (next.type.name !== 'textBox') return false;
          draw(next);
          return true;
        },
        // Only the handle moves the box. A press on its edge or margin is the browser's own, which selects text from
        // there; the editor would take it as the start of moving the box, as it does for any draggable node.
        stopEvent: (event) => event.target === grip || (event.type === 'mousedown' && (event.target === dom || event.target === body)),
        ignoreMutation: (mutation) => !body.contains(mutation.target),
      };
    };
  },
  addCommands() {
    return {
      insertTextBox:
        () =>
        ({ state, tr, dispatch }) => {
          const { from, to, $from, $to } = state.selection;
          const inBox = (depth: number, $pos: typeof $from): boolean => depth > 0 && ($pos.node(depth).type.name === 'textBox' || inBox(depth - 1, $pos));
          if (boxAt(state) || inBox($to.depth, $to)) return false;
          const type = state.schema.nodes.textBox;
          const paragraph = state.schema.nodes.paragraph;
          if (!type || !paragraph) return false;
          const targets = boxTargets(state.doc, from, to);
          if (targets) {
            const blocks: ProseNode[] = [];
            state.doc.nodesBetween(targets.from, targets.to, (node) => {
              blocks.push(node);
              return false; // (the top-level blocks only)
            });
            if (dispatch) {
              tr.replaceWith(targets.from, targets.to, type.create(null, blocks));
              // the same text stays selected, now one deeper
              tr.setSelection(TextSelection.between(tr.doc.resolve(from + 1), tr.doc.resolve(to + 1))).scrollIntoView();
            }
            return true;
          }
          // after the top-level block the cursor is in (or that is selected)
          const after = $from.depth > 0 ? $from.after(1) : state.selection instanceof NodeSelection ? state.selection.to : -1;
          if (after < 0) return false;
          if (dispatch) {
            tr.insert(after, type.create(null, paragraph.create()));
            tr.setSelection(TextSelection.create(tr.doc, after + 2)).scrollIntoView();
          }
          return true;
        },
      setTextBox:
        (attrs) =>
        ({ state, tr, dispatch }) => {
          const box = boxAt(state);
          if (!box) return false;
          const next: Record<string, unknown> = { ...box.node.attrs };
          for (const [key, value] of Object.entries(attrs)) if (value !== undefined) next[key] = value;
          if (attrs.wrap) next.align = null;
          if (dispatch) tr.setNodeMarkup(box.pos, undefined, next);
          return true;
        },
      removeTextBox:
        () =>
        ({ state, tr, dispatch }) => {
          const box = boxAt(state);
          if (!box) return false;
          if (dispatch) {
            const { from, to } = state.selection;
            const end = box.pos + box.node.nodeSize;
            tr.replaceWith(box.pos, end, box.node.content);
            // a selection in the box stays on the same text, now one shallower; the box itself selected: its first block
            const inside = from > box.pos && to < end;
            if (inside && state.selection instanceof TextSelection) tr.setSelection(TextSelection.between(tr.doc.resolve(from - 1), tr.doc.resolve(to - 1)));
            else tr.setSelection(Selection.near(tr.doc.resolve(inside ? from - 1 : box.pos)));
            tr.scrollIntoView();
          }
          return true;
        },
    };
  },
  addProseMirrorPlugins() {
    // the box that holds the cursor shows its handle and grip, as one under the mouse does
    return [
      new Plugin({
        key: new PluginKey('textBoxActive'),
        props: {
          decorations: (state) => {
            const { $head } = state.selection;
            for (let depth = $head.depth; depth > 0; depth -= 1) {
              const node = $head.node(depth);
              if (node.type.name === 'textBox') {
                const pos = $head.before(depth);
                return DecorationSet.create(state.doc, [Decoration.node(pos, pos + node.nodeSize, { class: 'textbox--active' })]);
              }
            }
            return null;
          },
        },
      }),
    ];
  },
});
