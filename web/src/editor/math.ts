/* Equations, edited in place as Word does.

   MathInline   an equation in a sentence: <span data-math="LATEX"></span>
   MathDisplay  an equation on its own line: <div data-id="…" data-math-display="LATEX"></div>, numbered (n) at the
                right unless it has data-number="none"

   At rest an equation is drawn by MathLive from its LaTeX. A click on it (or a selection of it) opens a MathLive
   field in its place, where it is written built-up, with LaTeX shorthand typed as it is in Word. Each change in the
   field is a change to the document; Enter, Escape or a click elsewhere closes the field, and an equation left
   empty is deleted. Before MathLive has loaded, or when it could not be loaded, the LaTeX stands as it is.

   A new equation comes from `insertEquation` (the toolbar's Equation button, Alt+=, as in Word): on its own line in
   an empty paragraph, in the sentence in text, with its field open.

   The HTML these write is the document format the service reads (richdoc.py). */

import 'mathlive/static.css';

import { mergeAttributes, Node } from '@tiptap/core';
import type { Node as ProseNode } from '@tiptap/pm/model';
import { type Command, type EditorState, NodeSelection, Plugin, PluginKey, TextSelection, type Transaction } from '@tiptap/pm/state';
import type { EditorView, NodeView } from '@tiptap/pm/view';
import type { MathfieldElement } from 'mathlive';

import { cleanLatex, equationNumbers, insertKind, insertWhere, loadMathLive } from '../lib/equations';
import { newBlockId } from './extensions';
import type { FootnoteStorage } from './footnote';

declare module '@tiptap/core' {
  interface Commands<ReturnType> {
    math: {
      /** a new equation where the cursor is, opened for editing: on its own line in an empty paragraph of the
          document, in the sentence in text (after a selection's end), in the footnote being written in; nothing
          elsewhere (a heading, a code block, a selected object) */
      insertEquation: () => ReturnType;
    };
  }
}

type MathLive = Awaited<ReturnType<typeof loadMathLive>>;

const NOT_LOADED = 'Equation editor not loaded: click to try again, or right-click › Edit LaTeX';

const VIEWS = new WeakMap<HTMLElement, MathView>();

/** One equation on screen. `view` is the editor it is in: the document's, or a footnote's own. */
export class MathView implements NodeView {
  dom: HTMLElement;
  node: ProseNode;
  private readonly body: HTMLElement;
  private readonly label: HTMLElement | null;
  private mathlive: MathLive | null = null;
  private field: MathfieldElement | null = null;
  private destroyed = false;

  constructor(
    node: ProseNode,
    readonly view: EditorView,
    private readonly getPos: () => number | undefined,
  ) {
    this.node = node;
    const display = this.display();
    this.dom = document.createElement(display ? 'div' : 'span');
    this.dom.className = display ? 'math math--display' : 'math math--inline';
    this.dom.contentEditable = 'false';
    this.identify();
    this.body = document.createElement('span');
    this.body.className = 'math__body';
    this.dom.append(this.body);
    this.label = display ? document.createElement('span') : null;
    if (this.label) {
      this.label.className = 'math__number';
      this.dom.append(this.label);
    }
    this.dom.addEventListener('click', () => {
      if (!this.field) this.open();
    });
    this.dom.addEventListener('keydown', this.keys, true); // (before the field has them)
    VIEWS.set(this.dom, this);
    this.draw();
    loadMathLive().then(
      (mathlive) => {
        this.mathlive = mathlive;
        if (!this.field) this.draw();
      },
      () => undefined, // the LaTeX stays on screen; a click tries again
    );
  }

  private display(): boolean {
    return this.node.type.name === 'mathDisplay';
  }

  /** a display equation's id on its element, as on every block: a review's card finds its place by it */
  private identify(): void {
    if (this.node.attrs.id) this.dom.dataset.id = String(this.node.attrs.id);
    else delete this.dom.dataset.id;
  }

  private latex(): string {
    return String(this.node.attrs.latex ?? '');
  }

  /** the equation at rest */
  private draw(): void {
    if (this.destroyed) return;
    this.dom.classList.remove('math--open');
    if (this.mathlive) {
      this.body.removeAttribute('title');
      this.body.innerHTML = this.mathlive.convertLatexToMarkup(this.latex(), { defaultMode: this.display() ? 'math' : 'inline-math' });
      return;
    }
    const code = document.createElement('code');
    code.textContent = this.latex();
    code.title = NOT_LOADED;
    this.body.replaceChildren(code);
  }

  /** the number at the right of a display equation, or none */
  number(n: number | null): void {
    if (!this.label) return;
    const text = n === null ? '' : `(${n})`;
    if (this.label.textContent !== text) this.label.textContent = text;
  }

  /** open the field in the equation's place, with the cursor in it */
  open(): void {
    if (this.field || this.destroyed) return;
    if (!this.mathlive) {
      loadMathLive().then(
        (mathlive) => {
          this.mathlive = mathlive;
          this.open();
        },
        () => this.draw(),
      );
      return;
    }
    const field = new this.mathlive.MathfieldElement();
    field.defaultMode = this.display() ? 'math' : 'inline-math';
    field.value = this.latex();
    field.addEventListener('input', () => this.write(cleanLatex(field.getValue('latex'))));
    field.addEventListener('blur', () => this.close(false));
    this.field = field;
    this.dom.classList.add('math--open');
    this.body.replaceChildren(field);
    field.focus();
  }

  /** Enter and Escape close the field before MathLive sees them */
  private readonly keys = (event: KeyboardEvent): void => {
    if (!this.field || (event.key !== 'Enter' && event.key !== 'Escape')) return;
    event.preventDefault();
    event.stopPropagation();
    this.close(true);
  };

  /** a change in the field: the node's LaTeX, in one transaction */
  private write(latex: string): void {
    const pos = this.getPos();
    if (typeof pos !== 'number' || this.view.state.doc.nodeAt(pos) !== this.node) return; // the node is no longer this one
    if (latex === this.latex()) return;
    this.view.dispatch(this.view.state.tr.setNodeMarkup(pos, undefined, { ...this.node.attrs, latex }));
  }

  /** close the field and draw the equation; an empty one is deleted. `back`: put the cursor after it */
  close(back: boolean): void {
    const field = this.field;
    if (!field) return;
    this.field = null;
    const value = cleanLatex(field.getValue('latex'));
    field.remove();
    const pos = this.getPos();
    const here = typeof pos === 'number' && this.view.state.doc.nodeAt(pos) === this.node;
    if (here && value === '') {
      // the cursor stands where the equation was, in text: a selection mapped onto the next equation would open it
      const tr = this.view.state.tr.delete(pos, pos + this.node.nodeSize);
      const at = tr.doc.resolve(Math.min(pos, tr.doc.content.size));
      const selection = TextSelection.findFrom(at, -1, true) ?? TextSelection.findFrom(at, 1, true);
      if (selection) tr.setSelection(selection);
      this.view.dispatch(tr);
      if (back) this.view.focus();
      return;
    }
    this.draw();
    if (back && here) {
      const after = pos + this.node.nodeSize;
      const { doc } = this.view.state;
      const selection = TextSelection.findFrom(doc.resolve(after), 1, true) ?? TextSelection.findFrom(doc.resolve(after), -1, true);
      if (selection) this.view.dispatch(this.view.state.tr.setSelection(selection));
      this.view.focus();
    }
  }

  update(node: ProseNode): boolean {
    if (node.type !== this.node.type) return false;
    const changed = node.attrs.latex !== this.node.attrs.latex;
    this.node = node;
    this.identify();
    if (changed && !this.field) this.draw();
    // a change from outside the field (an agent's edit, a review, an undo) is shown in the open field, silently:
    // the field's next keystroke then starts from it instead of writing the old value back over it
    const latex = this.latex();
    if (this.field && cleanLatex(this.field.getValue('latex')) !== latex) this.field.setValue(latex, { silenceNotifications: true });
    return true;
  }

  selectNode(): void {
    this.dom.classList.add('math--selected');
    this.open();
  }

  deselectNode(): void {
    this.dom.classList.remove('math--selected');
    // a field opened by a selection that has moved on, and that never had the cursor, is closed
    if (this.field && !this.field.contains(document.activeElement) && document.activeElement !== this.field) this.close(false);
  }

  /** what happens in the open field is the field's own */
  stopEvent(): boolean {
    return this.field !== null;
  }

  ignoreMutation(): boolean {
    return true;
  }

  destroy(): void {
    this.destroyed = true;
    this.field?.remove();
    this.field = null;
  }

  /** where the equation is in its editor, or undefined when it is no longer there */
  at(): number | undefined {
    const pos = this.getPos();
    return typeof pos === 'number' && this.view.state.doc.nodeAt(pos) === this.node ? pos : undefined;
  }

  static of(dom: unknown): MathView | undefined {
    return dom instanceof HTMLElement ? VIEWS.get(dom) : undefined;
  }
}

/** a node view for an equation, for an editor's `nodeViews` (the footnote's own editor uses it too) */
export function mathView(node: ProseNode, view: EditorView, getPos: () => number | undefined): MathView {
  return new MathView(node, view, getPos);
}

/** Put a new, empty equation in `tr` where the state's selection is, selected (which opens its field); false where
    none can go. A display one takes the empty paragraph's place; an in-line one goes at the cursor, or after a
    selection's end. */
function placeEquation(state: EditorState, tr: Transaction): boolean {
  const kind = insertKind(insertWhere(state.selection));
  const type = kind ? state.schema.nodes[kind] : undefined;
  if (!type) return false;
  let at: number;
  if (kind === 'mathDisplay') {
    const { $from } = state.selection;
    at = $from.before();
    tr.replaceWith(at, $from.after(), type.create({ id: newBlockId() }));
  } else {
    at = state.selection.to;
    tr.insert(at, type.create());
  }
  tr.setSelection(NodeSelection.create(tr.doc, at)).scrollIntoView();
  return true;
}

/** `insertEquation` as a ProseMirror command, for an editor of its own (a footnote's) */
export const insertEquationCommand: Command = (state, dispatch) => {
  if (!insertKind(insertWhere(state.selection))) return false;
  if (!dispatch) return true;
  const tr = state.tr;
  if (!placeEquation(state, tr)) return false;
  dispatch(tr);
  return true;
};

export const MathInline = Node.create({
  name: 'mathInline',
  group: 'inline',
  inline: true,
  atom: true,
  selectable: true,
  draggable: false,
  addAttributes() {
    return {
      latex: {
        default: '',
        parseHTML: (element: HTMLElement) => element.getAttribute('data-math') ?? '',
        renderHTML: (attrs: Record<string, unknown>) => ({ 'data-math': String(attrs.latex ?? '') }),
      },
    };
  },
  parseHTML() {
    return [{ tag: 'span[data-math]' }];
  },
  renderHTML({ HTMLAttributes }) {
    return ['span', mergeAttributes(HTMLAttributes)];
  },
  renderText({ node }) {
    return `$${String(node.attrs.latex ?? '')}$`;
  },
  addNodeView() {
    return ({ node, view, getPos }) => mathView(node, view, getPos as () => number | undefined);
  },
  addCommands() {
    return {
      insertEquation:
        () =>
        ({ editor, state, tr, dispatch }) => {
          // while a footnote is written in, the equation goes there, in the footnote's own editor
          const inner = (editor.storage.footnote as FootnoteStorage | undefined)?.active?.inner;
          if (inner) {
            if (!insertEquationCommand(inner.state)) return false;
            if (!dispatch) return true;
            tr.setMeta('preventDispatch', true); // (the document changes through the footnote's editor, not this one's)
            return insertEquationCommand(inner.state, inner.dispatch, inner);
          }
          if (!insertKind(insertWhere(state.selection))) return false;
          return dispatch ? placeEquation(state, tr) : true;
        },
    };
  },
  addKeyboardShortcuts() {
    return { 'Alt-=': () => this.editor.commands.insertEquation() };
  },
});

export const MathDisplay = Node.create({
  name: 'mathDisplay',
  group: 'block',
  atom: true,
  selectable: true,
  draggable: false,
  addAttributes() {
    return {
      latex: {
        default: '',
        parseHTML: (element: HTMLElement) => element.getAttribute('data-math-display') ?? '',
        renderHTML: (attrs: Record<string, unknown>) => ({ 'data-math-display': String(attrs.latex ?? '') }),
      },
      number: {
        default: 'auto',
        parseHTML: (element: HTMLElement) => (element.getAttribute('data-number') === 'none' ? 'none' : 'auto'),
        renderHTML: (attrs: Record<string, unknown>) => (attrs.number === 'none' ? { 'data-number': 'none' } : {}),
      },
    };
  },
  parseHTML() {
    return [{ tag: 'div[data-math-display]' }];
  },
  renderHTML({ HTMLAttributes }) {
    return ['div', mergeAttributes(HTMLAttributes)];
  },
  renderText({ node }) {
    return `$$${String(node.attrs.latex ?? '')}$$`;
  },
  addNodeView() {
    return ({ node, view, getPos }) => mathView(node, view, getPos as () => number | undefined);
  },
  addProseMirrorPlugins() {
    // the numbers of display equations, counted again whenever the document changes
    const count = (view: EditorView): void => {
      const numbers = equationNumbers(view.state.doc);
      view.state.doc.descendants((node, pos) => {
        if (node.type.name !== 'mathDisplay') return true;
        MathView.of(view.nodeDOM(pos))?.number(numbers.get(pos) ?? null);
        return false;
      });
    };
    return [
      new Plugin({
        key: new PluginKey('equationNumbers'),
        view: (view) => {
          count(view);
          return {
            update: (next, previous) => {
              if (next.state.doc !== previous.doc) count(next);
            },
          };
        },
      }),
    ];
  },
});
