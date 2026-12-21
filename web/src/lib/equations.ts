/* Equations in the writer.

   An in-line equation is <span data-math="LATEX"></span>; a display equation is a block
   <div data-id="…" data-math-display="LATEX"></div>, numbered unless it has data-number="none" (richdoc.py).
   The editor's nodes are in editor/math.ts; this file holds what they share and what can be tested apart:
   the loading of MathLive (the equation editor), the numbers of display equations, the clean-up of the
   LaTeX MathLive gives, and where a new equation goes and how one is switched between in line and display. */

import { Fragment, type Node as ProseNode } from '@tiptap/pm/model';
import { type EditorState, NodeSelection, type Selection, type Transaction } from '@tiptap/pm/state';

import { newBlockId } from '../editor/extensions';

type MathLive = typeof import('mathlive');

let loading: Promise<MathLive> | null = null;

/** MathLive, imported once. Its fonts come from this app (vite.config.ts serves them), and it makes no sounds:
    nothing is fetched from another site. A failed import is not kept, so the next call tries again. */
export function loadMathLive(): Promise<MathLive> {
  if (!loading) {
    loading = import('mathlive').then(
      (mathlive) => {
        mathlive.MathfieldElement.fontsDirectory = '/mathlive/fonts';
        mathlive.MathfieldElement.soundsDirectory = null;
        return mathlive;
      },
      (error: unknown) => {
        loading = null;
        throw error;
      },
    );
  }
  return loading;
}

/** position → number of each numbered display equation, from 1 in document order */
export function equationNumbers(doc: ProseNode): Map<number, number> {
  const numbers = new Map<number, number>();
  doc.descendants((node, pos) => {
    if (node.type.name !== 'mathDisplay') return true;
    if (node.attrs.number !== 'none') numbers.set(pos, numbers.size + 1);
    return false;
  });
  return numbers;
}

/** the LaTeX of a field as it is kept: the empty boxes a palette insert leaves are written as `{}` */
export function cleanLatex(value: string): string {
  return value.replaceAll('\\placeholder{}', '{}').trim();
}

/** a `$` that is not written `\$` (one after an even run of backslashes) */
const BARE_DOLLAR = /(^|[^\\])(\\\\)*\$/;
/** text that ends in a `\` of its own (an odd run of backslashes) */
const ENDS_ESCAPE = /(^|[^\\])(\\\\)*\\$/;

/** The LaTeX typed in the Edit LaTeX prompt, as it is kept: `cleanLatex` of it, without the `$…$` or `$$…$$` around
    it (the stored LaTeX holds no delimiters). Null when a `$` other than `\$` is still left in it: that text is not
    one equation, and nothing is changed. */
export function promptLatex(given: string): string | null {
  let latex = cleanLatex(given);
  const wrapped = /^\$\$([\s\S]*)\$\$$/.exec(latex) ?? /^\$([\s\S]*)\$$/.exec(latex);
  const inner = wrapped?.[1];
  if (inner !== undefined && !BARE_DOLLAR.test(inner) && !ENDS_ESCAPE.test(inner)) latex = inner.trim();
  return BARE_DOLLAR.test(latex) ? null : latex;
}

interface Leaf {
  type: { name: string };
  attrs: Record<string, unknown>;
}

/** an equation as text, the way an agent reads and writes it: `$LATEX$` in-line, `$$LATEX$$` on its own line;
    '' for any other leaf */
export function equationText(leaf: Leaf): string {
  const latex = String(leaf.attrs.latex ?? '');
  if (leaf.type.name === 'mathInline') return `$${latex}$`;
  if (leaf.type.name === 'mathDisplay') return `$$${latex}$$`;
  return '';
}

/** the text between two positions with each equation written as `$…$`; `other` gives the text of any other leaf */
export function selectionText(doc: ProseNode, from: number, to: number, other: (leaf: Leaf) => string = () => ''): string {
  return doc.textBetween(from, to, ' ', (leaf) => equationText(leaf) || other(leaf)).trim();
}

/** where the cursor is, for a new equation: in an empty paragraph directly in the document, in text, or elsewhere */
export type InsertWhere = 'empty-top' | 'text' | 'other';

/** The equation a new one is, as in Word (D16): on its own line in an empty paragraph of the document, in the sentence
    in text, none elsewhere (a heading, a code block, a selected object). */
export function insertKind(where: InsertWhere): 'mathInline' | 'mathDisplay' | null {
  if (where === 'empty-top') return 'mathDisplay';
  if (where === 'text') return 'mathInline';
  return null;
}

/** Where a selection is, for `insertKind`. Text is a paragraph (also one in a list item or a table cell) or a footnote's
    own text; a selection that runs over more than one block is elsewhere. */
export function insertWhere(selection: Selection): InsertWhere {
  if (selection instanceof NodeSelection) return 'other';
  const { $from, $to } = selection;
  if (!$from.sameParent($to)) return 'other';
  const parent = $from.parent;
  if (parent.type.name === 'footnote') return 'text';
  if (parent.type.name !== 'paragraph') return 'other';
  if (selection.empty && parent.content.size === 0 && $from.depth === 1) return 'empty-top';
  return 'text';
}

const SPACE_END = /\s+$/;
const SPACE_START = /^\s+/;

/** Make the in-line equation at `pos` a display equation: its paragraph splits there. The text before stays the
    paragraph (with its id), the equation follows on its own line (a new id, numbered), the text after is a new
    paragraph with the same paragraph attributes. The spaces that stood between the text and the equation go; a part
    left empty is not made. Null when the node at `pos` is not an in-line equation directly in a paragraph. */
export function toDisplay(state: EditorState, pos: number): Transaction | null {
  const node = state.doc.nodeAt(pos);
  const display = state.schema.nodes.mathDisplay;
  if (!node || node.type.name !== 'mathInline' || !display) return null;
  const $pos = state.doc.resolve(pos);
  const para = $pos.parent;
  if (para.type.name !== 'paragraph') return null;
  const start = $pos.start();
  const offset = pos - start;
  let before = para.content.cut(0, offset);
  let after = para.content.cut(offset + node.nodeSize);
  // (Fragment.cut counts in positions, and a text node's positions are its characters)
  const last = before.lastChild?.isText ? (before.lastChild.text ?? '') : '';
  before = before.cut(0, before.size - (last.length - last.replace(SPACE_END, '').length));
  const first = after.firstChild?.isText ? (after.firstChild.text ?? '') : '';
  after = after.cut(first.length - first.replace(SPACE_START, '').length);
  const blocks: ProseNode[] = [];
  if (before.size > 0) blocks.push(para.type.create(para.attrs, before, para.marks));
  blocks.push(display.create({ id: newBlockId(), latex: node.attrs.latex, number: 'auto' }));
  if (after.size > 0) blocks.push(para.type.create({ ...para.attrs, id: null }, after, para.marks));
  // what holds the paragraph must take these blocks there (a list item's first block is a paragraph)
  const holder = $pos.node(-1);
  const index = $pos.index(-1);
  if (!holder.canReplace(index, index + 1, Fragment.from(blocks))) return null;
  const tr = state.tr.replaceWith($pos.before(), $pos.after(), blocks);
  return tr;
}

/** Make the display equation at `pos` an in-line one: it goes at the end of the paragraph just before it, or into a
    new paragraph in its place when the block before is not a paragraph. Its numbering setting is dropped. Null when
    the node at `pos` is not a display equation. */
export function toInline(state: EditorState, pos: number): Transaction | null {
  const node = state.doc.nodeAt(pos);
  const inline = state.schema.nodes.mathInline;
  const paragraph = state.schema.nodes.paragraph;
  if (!node || node.type.name !== 'mathDisplay' || !inline || !paragraph) return null;
  const equation = inline.create({ latex: node.attrs.latex });
  const previous = state.doc.resolve(pos).nodeBefore;
  const tr = state.tr;
  if (previous?.type === paragraph) {
    tr.delete(pos, pos + node.nodeSize);
    tr.insert(pos - 1, equation); // at the end of the paragraph, before it closes
  } else {
    tr.replaceWith(pos, pos + node.nodeSize, paragraph.create(null, equation));
  }
  return tr;
}
