/* Equations in the writer.

   An in-line equation is <span data-math="LATEX"></span>; a display equation is a block
   <div data-id="…" data-math-display="LATEX"></div>, numbered unless it has data-number="none" (richdoc.py).
   The editor's nodes are in editor/math.ts; this file holds what they share and what can be tested apart:
   the loading of MathLive (the equation editor), the numbers of display equations and the clean-up of the
   LaTeX MathLive gives. */

import type { Node as ProseNode } from '@tiptap/pm/model';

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
