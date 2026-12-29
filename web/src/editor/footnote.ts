/* Footnotes.

   In the document a footnote is an inline node that holds the note's own text, kept where its number stands:
   <span data-footnote="true" data-id="...">the note's text</span> (richdoc.py). On screen that node is drawn as its
   number alone, and its text is written at the foot of the page its number stands on, in a row with a small editor of
   its own. That editor works on the node's content, so what is typed there is a change to the document like any
   other: one undo history, one saved file. Notes are numbered in the order their numbers stand in the text.

   The rows are children of one notes layer that lies over the sheet. editor/pages.ts keeps room for each page's
   notes at its foot and puts every row where its page's room is; here the rows are only made, numbered and kept
   in the order of their numbers. */

import { type Editor, mergeAttributes, Node } from '@tiptap/core';
import { baseKeymap, toggleMark } from '@tiptap/pm/commands';
import { keymap } from '@tiptap/pm/keymap';
import type { Node as ProseNode } from '@tiptap/pm/model';
import { type Command, EditorState, NodeSelection, Plugin, PluginKey, TextSelection, type Transaction } from '@tiptap/pm/state';
import { StepMap } from '@tiptap/pm/transform';
import { EditorView, type NodeView } from '@tiptap/pm/view';

import { selectionText } from '../lib/equations';
import { citationChip, newBlockId } from './extensions';
import { insertEquationCommand, mathView } from './math';

export interface FootnoteStorage {
  /** the element the notes' rows are put in: the notes area of the sheet */
  area: HTMLElement | null;
  /** the note being written in, until the cursor goes back to the text */
  active: FootnoteView | null;
  views: Set<FootnoteView>;
  /** number the notes and put their rows in order */
  layout: () => void;
  /** put the cursor in the note with this id; false when there is none */
  focus: (id: string) => boolean;
}

declare module '@tiptap/core' {
  interface Commands<ReturnType> {
    footnote: {
      /** a new, empty footnote at the cursor, with the cursor put in its text */
      insertFootnote: () => ReturnType;
    };
  }
  interface Storage {
    footnote: FootnoteStorage;
  }
}

const VIEWS = new WeakMap<HTMLElement, FootnoteView>();
const SENTENCE_END = /[.!?]$/;

const mark =
  (name: string): Command =>
  (state, dispatch) => {
    const type = state.schema.marks[name];
    return type ? toggleMark(type)(state, dispatch) : false;
  };

function tool(label: string, text: string, action: () => void): HTMLButtonElement {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'fnrow__tool';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.textContent = text;
  button.addEventListener('mousedown', (event) => event.preventDefault()); // the cursor stays where it is
  button.addEventListener('click', action);
  return button;
}

/** One footnote on screen: its number in the text (`dom`) and its row in the notes area (`row`). */
export class FootnoteView implements NodeView {
  dom: HTMLElement;
  row: HTMLElement;
  node: ProseNode;
  /** the note's own editor */
  readonly inner: EditorView;
  private readonly label: HTMLButtonElement;

  constructor(
    node: ProseNode,
    private readonly editor: Editor,
    private readonly getPos: () => number | undefined,
  ) {
    this.node = node;
    this.dom = document.createElement('sup');
    this.dom.className = 'fnref';
    this.identify();
    this.dom.title = 'Footnote: click to go to its text';
    this.dom.addEventListener('mousedown', (event) => {
      event.preventDefault();
      this.focus();
    });

    this.row = document.createElement('div');
    this.row.className = 'fnrow';
    this.label = document.createElement('button');
    this.label.type = 'button';
    this.label.className = 'fnrow__n';
    this.label.title = 'Go to where this note stands in the text';
    this.label.addEventListener('mousedown', (event) => event.preventDefault());
    this.label.addEventListener('click', () => this.back());
    const text = document.createElement('div');
    const tools = document.createElement('span');
    tools.className = 'fnrow__tools';
    tools.append(
      tool('Bold (Ctrl+B)', 'B', () => this.run(mark('bold'))),
      tool('Italic (Ctrl+I)', 'I', () => this.run(mark('italic'))),
      tool('Delete this footnote', '✕', () => this.remove()),
    );
    this.row.append(this.label, text, tools);

    this.inner = new EditorView(
      { mount: text },
      {
        state: EditorState.create({
          doc: node,
          plugins: [
            keymap({
              'Mod-z': () => editor.commands.undo(),
              'Mod-y': () => editor.commands.redo(),
              'Shift-Mod-z': () => editor.commands.redo(),
              'Mod-b': mark('bold'),
              'Mod-i': mark('italic'),
              'Mod-u': mark('underline'),
              'Alt-=': insertEquationCommand, // an equation, as in the text
              // a note is one paragraph: Enter and Escape go back to the text
              Enter: () => (this.back(), true),
              Escape: () => (this.back(), true),
            }),
            keymap(baseKeymap),
          ],
        }),
        dispatchTransaction: (tr) => this.dispatchInner(tr),
        nodeViews: {
          citation: (inside, _view, innerPos) => {
            // (its place in the document: after the note's own position, which holds the note's text)
            const chip = citationChip(String(inside.attrs.cites), editor, () => {
              const outer = this.getPos();
              const inner = innerPos();
              return typeof outer === 'number' && typeof inner === 'number' ? outer + 1 + inner : null;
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
          },
          // an equation in the note is edited in place here as in the text
          mathInline: (inside, view, innerPos) => mathView(inside, view, innerPos),
        },
        handleDOMEvents: {
          focus: () => {
            this.entered();
            return false;
          },
        },
        attributes: { class: 'fnrow__text', spellcheck: 'true', 'aria-label': 'Footnote text', 'data-placeholder': 'Footnote text' },
      },
    );
    this.row.classList.toggle('fnrow--empty', node.content.size === 0);
    VIEWS.set(this.dom, this);
    editor.storage.footnote.views.add(this);
  }

  /** the number this note has, as counted by the layout pass */
  number(n: number): void {
    const text = String(n);
    if (this.dom.textContent !== text) this.dom.textContent = text;
    if (this.label.textContent !== text) this.label.textContent = text;
  }

  /** What is typed in the note is a change to the document: pass each step on, moved to where the note's text is. */
  private dispatchInner(tr: Transaction): void {
    const { state, transactions } = this.inner.state.applyTransaction(tr);
    this.inner.updateState(state);
    if (tr.getMeta('fromOutside')) return;
    const pos = this.getPos();
    if (typeof pos !== 'number') return;
    const outer = this.editor.view;
    const change = outer.state.tr;
    const offset = StepMap.offset(pos + 1);
    for (const one of transactions) {
      for (const step of one.steps) {
        const moved = step.map(offset);
        if (moved) change.step(moved);
      }
    }
    if (change.docChanged) outer.dispatch(change);
  }

  /** the note's id on its number: a review's card finds its place by it */
  private identify(): void {
    if (this.node.attrs.id) this.dom.dataset.id = String(this.node.attrs.id);
    else delete this.dom.dataset.id;
  }

  /** The document changed (typing here, undo, an agent's edit): bring the note's own editor in line with it. */
  update(node: ProseNode): boolean {
    if (node.type !== this.node.type) return false;
    this.node = node;
    this.identify();
    const state = this.inner.state;
    const start = node.content.findDiffStart(state.doc.content);
    const end = start === null ? null : node.content.findDiffEnd(state.doc.content);
    if (start !== null && end) {
      let { a: endA, b: endB } = end;
      const overlap = start - Math.min(endA, endB);
      if (overlap > 0) {
        endA += overlap;
        endB += overlap;
      }
      this.inner.dispatch(state.tr.replace(start, endB, node.slice(start, endA)).setMeta('fromOutside', true));
    }
    this.row.classList.toggle('fnrow--empty', node.content.size === 0);
    return true;
  }

  private entered(): void {
    this.editor.storage.footnote.active = this;
    const pos = this.getPos();
    if (typeof pos !== 'number') return;
    const outer = this.editor.view;
    const selection = outer.state.selection;
    // the note's number is what is selected in the text while the note is written in
    if (!(selection instanceof NodeSelection && selection.from === pos)) outer.dispatch(outer.state.tr.setSelection(NodeSelection.create(outer.state.doc, pos)));
  }

  private run(command: Command): void {
    command(this.inner.state, this.inner.dispatch);
    this.inner.focus();
  }

  /** put the cursor at the end of the note's text, and bring it into view (a divided note ends on the next page) */
  focus(): void {
    const state = this.inner.state;
    this.inner.dispatch(state.tr.setSelection(TextSelection.create(state.doc, state.doc.content.size)).scrollIntoView());
    this.inner.focus();
  }

  /** put the cursor back in the text, after the note's number */
  back(): void {
    const pos = this.getPos();
    if (typeof pos !== 'number') return;
    const outer = this.editor.view;
    outer.dispatch(outer.state.tr.setSelection(TextSelection.create(outer.state.doc, pos + this.node.nodeSize)).scrollIntoView());
    outer.focus(); // at once, not on the next frame: what is typed next belongs in the text
  }

  remove(): void {
    const pos = this.getPos();
    if (typeof pos !== 'number') return;
    const outer = this.editor.view;
    outer.dispatch(outer.state.tr.delete(pos, pos + this.node.nodeSize).scrollIntoView());
    outer.focus();
  }

  /** the text selected in the note, or '', with each equation written as `$LATEX$` */
  selected(): string {
    const { from, to } = this.inner.state.selection;
    return from === to ? '' : selectionText(this.inner.state.doc, from, to);
  }

  /** put a citation in the note: at the end of the selected claim, before its full stop, or at the cursor */
  cite(cites: string): void {
    const state = this.inner.state;
    const type = state.schema.nodes.citation;
    if (!type) return;
    let at = state.selection.to;
    if (SENTENCE_END.test(this.selected())) at -= 1;
    const before = at > 0 ? state.doc.textBetween(at - 1, at, ' ', ' ') : '';
    const tr = state.tr.insert(at, type.create({ cites }));
    if (before && before !== ' ') tr.insertText(' ', at);
    this.inner.dispatch(tr);
    this.inner.focus();
  }

  selectNode(): void {
    this.dom.classList.add('fnref--on');
    this.row.classList.add('fnrow--on');
  }

  deselectNode(): void {
    this.dom.classList.remove('fnref--on');
    this.row.classList.remove('fnrow--on');
  }

  stopEvent(event: Event): boolean {
    return event.type === 'mousedown';
  }

  ignoreMutation(): boolean {
    return true;
  }

  destroy(): void {
    const storage = this.editor.storage.footnote;
    storage.views.delete(this);
    if (storage.active === this) storage.active = null;
    this.inner.destroy();
    this.row.remove();
  }
}

/** Number the notes in the order their numbers stand in the text, and put their rows in that order. */
function layout(view: EditorView, storage: FootnoteStorage): void {
  const found: FootnoteView[] = [];
  view.state.doc.descendants((node, pos) => {
    if (node.type.name !== 'footnote') return true;
    const dom = view.nodeDOM(pos);
    const one = dom instanceof HTMLElement ? VIEWS.get(dom) : undefined;
    if (one) found.push(one);
    return false;
  });
  found.forEach((one, i) => one.number(i + 1));
  const area = storage.area;
  if (!area) return;
  found.forEach((one, i) => {
    if (area.children[i] !== one.row) area.insertBefore(one.row, area.children[i] ?? null); // a row already in place is left alone, so typing in it is not disturbed
  });
  while (area.children.length > found.length) area.lastElementChild?.remove();
  area.dataset.count = String(found.length);
}

export const Footnote = Node.create({
  name: 'footnote',
  group: 'inline',
  inline: true,
  content: '(text | citation)*',
  atom: true,
  selectable: true,
  draggable: false,
  isolating: true,
  addStorage(): FootnoteStorage {
    const views = new Set<FootnoteView>();
    return {
      area: null,
      active: null,
      views,
      layout: () => undefined,
      focus: (id) => {
        for (const one of views) {
          if (one.node.attrs.id === id) {
            one.focus();
            return true;
          }
        }
        return false;
      },
    };
  },
  parseHTML() {
    return [{ tag: 'span[data-footnote]' }];
  },
  renderHTML({ HTMLAttributes }) {
    return ['span', mergeAttributes(HTMLAttributes, { 'data-footnote': 'true' }), 0];
  },
  addNodeView() {
    return ({ node, editor, getPos }) => new FootnoteView(node, editor, getPos as () => number | undefined);
  },
  onFocus() {
    this.storage.active = null; // the cursor is in the text again
  },
  addCommands() {
    return {
      insertFootnote:
        () =>
        ({ state, tr, dispatch, editor }) => {
          const type = state.schema.nodes.footnote;
          const { $to } = state.selection;
          if (!type || (state.selection as { node?: ProseNode }).node || !$to.parent.inlineContent || !$to.parent.canReplaceWith($to.index(), $to.index(), type)) return false;
          if (dispatch) {
            const id = newBlockId();
            const at = state.selection.to;
            tr.insert(at, type.create({ id }));
            tr.setSelection(TextSelection.create(tr.doc, at + 2)); // after the note's number
            // once the change is made and the note's row is on the page, the cursor goes into it
            window.setTimeout(() => {
              if (!editor.isDestroyed) editor.storage.footnote.focus(id);
            }, 0);
          }
          return true;
        },
    };
  },
  addKeyboardShortcuts() {
    // Backspace or Delete next to a note's number selects the note first, as Word does: a second press deletes it.
    // One press would otherwise take the note's whole text with the number.
    const select =
      (side: 'before' | 'after') =>
      (): boolean => {
        const { state, view } = this.editor;
        const { empty, $from } = state.selection;
        const beside = side === 'before' ? $from.nodeBefore : $from.nodeAfter;
        if (!empty || beside?.type.name !== 'footnote') return false;
        view.dispatch(state.tr.setSelection(NodeSelection.create(state.doc, side === 'before' ? $from.pos - beside.nodeSize : $from.pos)));
        return true;
      };
    return { 'Mod-Alt-f': () => this.editor.commands.insertFootnote(), Backspace: select('before'), Delete: select('after') };
  },
  addProseMirrorPlugins() {
    const storage = this.storage as FootnoteStorage;
    return [
      new Plugin({
        key: new PluginKey('footnotes'),
        view: (view) => {
          const run = (): void => layout(view, storage);
          storage.layout = run;
          run();
          return {
            update: run,
            destroy: () => {
              storage.layout = () => undefined;
            },
          };
        },
      }),
    ];
  },
});
