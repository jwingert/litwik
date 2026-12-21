/* What the Text box button puts in a box (editor/textbox.ts): the paragraphs and display equations a selection
   touches, when it touches nothing else. */

import type { Node as ProseNode } from '@tiptap/pm/model';

/** the kinds of block a text box holds */
const BOXABLE = new Set(['paragraph', 'mathDisplay']);

/**
 * The range of top-level blocks a selection from `from` to `to` would put in a box: from the start of the first block
 * it touches to the end of the last. Null when the selection is empty or touches a block a box cannot hold (a heading,
 * list, table, picture or another box).
 */
export function boxTargets(doc: ProseNode, from: number, to: number): { from: number; to: number } | null {
  if (!(from < to)) return null;
  let first = -1;
  let last = -1;
  let ok = true;
  doc.forEach((child, start) => {
    const end = start + child.nodeSize;
    if (!(start < to && end > from)) return;
    if (!BOXABLE.has(child.type.name)) ok = false;
    if (first < 0) first = start;
    last = end;
  });
  return ok && first >= 0 ? { from: first, to: last } : null;
}
