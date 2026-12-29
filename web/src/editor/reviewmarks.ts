/* A reviewer's changes and comments drawn over the draft: words taken out are struck, words put in stand beside them.

   Nothing of this is in the document. Each mark is a decoration, so it is in no save, export or undo step, and it
   moves with the text while that is edited. The service says where each mark is (documents.py `marks`), in units of
   its block's text; `unitPositions` counts them as review.py `edges` does. */

import { type Editor, Extension } from '@tiptap/core';
import type { Node as ProseNode } from '@tiptap/pm/model';
import { type EditorState, Plugin, PluginKey } from '@tiptap/pm/state';
import { Decoration, DecorationSet, type EditorView } from '@tiptap/pm/view';

import type { Mark, ReviewItem } from '../documentsApi';
import { withNoteMarks } from '../lib/review';

export interface DrawnMark {
  id: string;
  kind: ReviewItem['kind'];
  untracked: boolean;
  mark: Mark;
  /** the words of an added paragraph */
  text: string;
}

export interface MarksHandle {
  /** draw these in place of what is drawn; returns the ids of those that have no place in the text */
  show: (drawn: DrawnMark[]) => string[];
  /** take these away; the others stay where they are */
  drop: (ids: string[]) => void;
  /** show this one as the active one, or none */
  activate: (id: string | null) => void;
}

export interface ReviewMarksStorage {
  /** a mark was clicked */
  onPick: (id: string) => void;
}

declare module '@tiptap/core' {
  interface Storage {
    reviewMarks: ReviewMarksStorage;
  }
}

interface State {
  set: DecorationSet;
  active: string | null;
}

/** One decoration of an item, made again at another place or with another look. */
type Draw = (from: number, to: number, active: boolean) => Decoration;
interface Piece {
  from: number;
  to: number;
  draw: Draw;
}

const KEY = new PluginKey<State>('reviewMarks');

/** Which of the widgets at one place comes first: words before the first block, a change's new words, a paragraph after
    the block. (Below 0: what is typed there goes after the widget; the new words take the formatting before them.) */
const SIDE = { before: -2, change: -1, after: 1 };
/** The side of a line under a block: before the space at a page's end (pages.ts, from -5000), so it stays with the block. */
const UNDER = -6000;

/**
 * Where each unit of a block starts in its content, and where the last one ends. A character (a code point) is one
 * unit, and so is a run of spaces, tabs and line ends, across formatting too, and each inline node. Such a run counts
 * nothing at the start or end of the block and right after a line break.
 */
export function unitPositions(node: ProseNode): number[] {
  const starts: number[] = [];
  let end = 0;
  let drop = true; // a space here counts nothing
  let last = false; // the last unit counted is a space
  node.forEach((child, offset) => {
    if (!child.isText) {
      starts.push(offset);
      end = offset + child.nodeSize;
      drop = child.type.name === 'hardBreak';
      last = false;
      return;
    }
    let at = offset;
    for (const char of child.text ?? '') {
      const blank = ' \t\r\n'.includes(char);
      if (!(blank && drop)) {
        starts.push(at);
        last = blank;
      }
      at += char.length;
      if (!blank) end = at;
      drop = blank;
    }
  });
  if (last) starts.pop();
  return [...starts, end];
}

interface Found {
  node: ProseNode;
  pos: number;
}

/** Each block and footnote by its id, and the first block. */
function blocksOf(doc: ProseNode): { byId: Map<string, Found>; first: Found | null } {
  const byId = new Map<string, Found>();
  let first: Found | null = null;
  doc.descendants((node, pos) => {
    if (!first && ('id' in node.attrs || node.isTextblock)) first = { node, pos };
    const id = node.attrs.id as string | null | undefined;
    if (id && !byId.has(id)) byId.set(id, { node, pos });
  });
  return { byId, first };
}

/** The decorations of one item, or null when it has no place in the text. `order`: its place in the list. `taken`: the
    blocks that carry the mark of an item themselves. */
function piecesOf(item: DrawnMark, order: number, blocks: ReturnType<typeof blocksOf>, taken: Set<unknown>): Piece[] | null {
  const { mark, kind } = item;
  const found = mark.block === null ? (mark.after ? blocks.first : null) : blocks.byId.get(mark.block);
  if (!found) return null;
  const { node, pos } = found;
  const attrs = (name: string, active: boolean): { class: string; 'data-review': string } => ({
    class: `${name}${item.untracked ? ' rv-untracked' : ''}${active ? ' rv-active' : ''}`,
    'data-review': item.id,
  });
  // (`nodeName`: an element of its own. Words or a number with two marks would otherwise carry the id of one only.)
  const inline = (name: string, from: number, to: number): Piece => {
    const draw: Draw = (a, b, active) => Decoration.inline(a, b, { nodeName: 'span', ...attrs(name, active) }, { id: item.id, draw });
    return { from, to, draw };
  };
  const whole = (name: string, { node: one, pos: from }: Found): Piece => {
    const draw: Draw = (a, b, active) => Decoration.node(a, b, { ...(one.isInline ? { nodeName: 'span' } : {}), ...attrs(name, active) }, { id: item.id, draw });
    return { from, to: from + one.nodeSize, draw };
  };
  const widget = (tag: string, name: string, at: number, side: number, lead: string, words: string): Piece => {
    const draw: Draw = (a, _b, active) => {
      const look = attrs(name, active);
      const make = (): HTMLElement => {
        const el = document.createElement(tag);
        el.setAttribute('contenteditable', 'false');
        for (const [key, value] of Object.entries(look)) el.setAttribute(key, value);
        el.append(lead);
        for (const piece of withNoteMarks(words)) {
          if (piece === null) el.appendChild(document.createElement('sup')).textContent = 'note';
          else el.append(piece);
        }
        return el;
      };
      // (the key: the same words with the same look are not drawn again)
      const key = JSON.stringify([look, side, lead, words]);
      return Decoration.widget(a, make, { id: item.id, draw, key, side: side + order / 1e6 });
    };
    return { from: at, to: at, draw };
  };

  if (node.type.name === 'footnote' && !mark.after) {
    // its words are at the foot of the page, in an editor of their own: the number stands for them
    if (!mark.whole && unitPositions(node).length !== mark.size + 1) return null;
    return mark.whole || mark.runs.length ? [whole(mark.whole ? 'rv-note rv-gone' : 'rv-note', found)] : [];
  }
  if (mark.whole) return [whole(kind === 'equation' ? 'rv-gone rv-del' : 'rv-gone', found)];
  if (mark.after) {
    if (!node.inlineContent) {
      // (a block carries the id of one item: the next ones get a line of their own under it)
      if (taken.has(node.attrs.id)) return [widget('ins', 'rv-below', pos + node.nodeSize, UNDER, '', '')];
      taken.add(node.attrs.id);
      return [whole('rv-below', found)];
    }
    const start = mark.block === null;
    return [widget('ins', 'rv-ins rv-added', start ? pos + 1 : pos + 1 + node.content.size, start ? SIDE.before : SIDE.after, '¶ ', item.text)];
  }

  const units = unitPositions(node);
  if (units.length !== mark.size + 1) return null;
  const pieces: Piece[] = [];
  for (const run of mark.runs) {
    const [start, end] = [units[run.from], units[run.to]];
    if (start === undefined || end === undefined) return null;
    const [from, to] = [pos + 1 + start, pos + 1 + end];
    if (kind === 'equation') {
      const equation = node.nodeAt(start);
      if (!equation || equation.isText) return null;
      pieces.push(whole('rv-del', { node: equation, pos: from }));
      continue;
    }
    const name = kind === 'comment' ? 'rv-comment' : 'rv-del';
    if (from < to) {
      pieces.push(inline(name, from, to));
      // a footnote's number does not take the look of the words around it: it gets one of its own
      node.nodesBetween(start, end, (child, offset) => {
        if (child.type.name === 'footnote') pieces.push(whole(name, { node: child, pos: pos + 1 + offset }));
        return false;
      });
    }
    if (kind === 'comment' && from === to) pieces.push(widget('span', 'rv-point', from, SIDE.change, '', ''));
    if (kind !== 'comment' && run.new) pieces.push(widget('ins', 'rv-ins', to, SIDE.change, '', run.new));
  }
  return pieces;
}

const stateOf = (state: EditorState): State => KEY.getState(state) ?? { set: DecorationSet.empty, active: null };

/** The mark a click on `target` is on: the innermost, which is the shortest one there. */
function pickedAt(view: EditorView, target: Element): string | null {
  const ids: string[] = [];
  for (let el = target.closest('[data-review]'); el && view.dom.contains(el); el = el.parentElement?.closest('[data-review]') ?? null) ids.push(el.getAttribute('data-review') ?? '');
  if (ids.length < 2) return ids[0] ?? null;
  const at = view.posAtDOM(target, 0);
  const length = (id: string): number => Math.min(...stateOf(view.state).set.find(at, at, (spec) => spec.id === id).map((one) => one.to - one.from));
  return ids.reduce((best, id) => (length(id) < length(best) ? id : best));
}

export const ReviewMarks = Extension.create<Record<string, never>, ReviewMarksStorage>({
  name: 'reviewMarks',
  addStorage() {
    return { onPick: () => undefined };
  },
  addProseMirrorPlugins() {
    const storage = this.storage;
    return [
      new Plugin<State>({
        key: KEY,
        state: {
          init: () => ({ set: DecorationSet.empty, active: null }),
          apply: (tr, was) => {
            const next = tr.getMeta(KEY) as State | undefined;
            if (next) return next;
            return tr.docChanged ? { ...was, set: was.set.map(tr.mapping, tr.doc) } : was;
          },
        },
        props: {
          decorations: (state) => KEY.getState(state)?.set,
          handleDOMEvents: {
            click: (view, event) => {
              const id = event.target instanceof Element ? pickedAt(view, event.target) : null;
              if (id) storage.onPick(id);
              return false; // (the click still puts the cursor)
            },
          },
        },
      }),
    ];
  },
});

/** The marks of this editor: drawn, taken away, made active. */
export function reviewMarks(editor: Editor): MarksHandle {
  const put = (next: State): void => editor.view.dispatch(editor.state.tr.setMeta(KEY, next).setMeta('addToHistory', false));
  // (the words drawn take room: the pages are laid out again)
  const refresh = (): void => (editor.storage as { pages?: { refresh: () => void } }).pages?.refresh();
  return {
    show: (drawn) => {
      const { doc } = editor.state;
      const { active } = stateOf(editor.state);
      const blocks = blocksOf(doc);
      const taken = new Set<unknown>(drawn.filter((item) => item.mark.whole).map((item) => item.mark.block));
      const lost: string[] = [];
      const out: Decoration[] = [];
      drawn.forEach((item, order) => {
        const pieces = piecesOf(item, order, blocks, taken);
        if (pieces) out.push(...pieces.map((piece) => piece.draw(piece.from, piece.to, item.id === active)));
        else lost.push(item.id);
      });
      put({ set: DecorationSet.create(doc, out), active });
      refresh();
      return lost;
    },
    drop: (ids) => {
      const now = stateOf(editor.state);
      const gone = now.set.find(undefined, undefined, (spec) => ids.includes(spec.id as string));
      put({ set: now.set.remove(gone), active: now.active !== null && ids.includes(now.active) ? null : now.active });
      refresh();
    },
    activate: (id) => {
      const now = stateOf(editor.state);
      if (id === now.active) return;
      const both = now.set.find(undefined, undefined, (spec) => spec.id === id || spec.id === now.active);
      const again = both.map((one) => (one.spec.draw as Draw)(one.from, one.to, one.spec.id === id));
      put({ set: now.set.remove(both).add(editor.state.doc, again), active: id });
    },
  };
}
