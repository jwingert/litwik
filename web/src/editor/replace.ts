/* A new version of the draft (a reviewer's change taken in, an agent's edit) put in the open editor.

   Only the parts that differ are replaced. What stands outside them is left alone: the cursor, the undo history, the
   blocks on screen and with them the scroll position. */

import { createDocument, type Editor } from '@tiptap/core';
import { Fragment, type Node as ProseNode } from '@tiptap/pm/model';
import { closeHistory } from '@tiptap/pm/history';

const blocksOf = (doc: ProseNode): ProseNode[] => Array.from({ length: doc.childCount }, (_, i) => doc.child(i));

/** The nodes in a block that are not text. */
function nodesIn(block: ProseNode): number {
  let count = 0;
  block.descendants((node) => void (count += node.isText ? 0 : 1));
  return count;
}

/**
 * The document `html` describes, with its spaces as they stand: read the usual way, a space just typed at the end of a
 * paragraph is dropped. A block whose source is broken over lines is read the usual way (kept, its line ends would
 * become line breaks).
 */
function read(editor: Editor, html: string): ProseNode {
  const usual = createDocument(html, editor.schema);
  const exact = createDocument(html, editor.schema, { preserveWhitespace: true });
  if (exact.childCount !== usual.childCount) return usual;
  return usual.copy(Fragment.fromArray(blocksOf(usual).map((block, i) => (nodesIn(exact.child(i)) === nodesIn(block) ? exact.child(i) : block))));
}

/** Whether two blocks are the same one, edited or not. */
const same = (a: ProseNode, b: ProseNode): boolean => a.eq(b) || (a.type === b.type && Boolean(a.attrs.id) && a.attrs.id === b.attrs.id);

/** How many blocks to pass over in each list to come to the next block that is in both. */
function toNext(old: ProseNode[], next: ProseNode[]): [number, number] {
  for (let sum = 0; sum <= old.length + next.length; sum += 1) {
    for (let a = Math.max(0, sum - next.length); a <= Math.min(sum, old.length); a += 1) {
      const [one, other] = [old[a], next[sum - a]];
      if (one && other && same(one, other)) return [a, sum - a];
    }
  }
  return [old.length, next.length];
}

interface Change {
  from: number;
  to: number;
  /** the range in the new document that takes its place */
  nextFrom: number;
  nextTo: number;
}

/** The ranges that differ, block by block, so that a block between two changed ones is left alone. */
function changes(doc: ProseNode, next: ProseNode): Change[] {
  const out: Change[] = [];
  let [old, rest] = [blocksOf(doc), blocksOf(next)];
  let [pos, nextPos] = [0, 0];
  while (old.length || rest.length) {
    let [a, b] = toNext(old, rest);
    if (a === b) a = b = 1; // the same block, or one block in the place of another
    const [was, now] = [Fragment.fromArray(old.slice(0, a)), Fragment.fromArray(rest.slice(0, b))];
    const start = now.findDiffStart(was);
    const end = start === null ? null : now.findDiffEnd(was);
    if (start !== null && end) {
      const overlap = Math.max(0, start - Math.min(end.a, end.b));
      out.push({ from: pos + start, to: pos + end.b + overlap, nextFrom: nextPos + start, nextTo: nextPos + end.a + overlap });
    }
    [old, rest] = [old.slice(a), rest.slice(b)];
    [pos, nextPos] = [pos + was.size, nextPos + now.size];
  }
  return out;
}

/** Show `html` in the editor without reporting it as typing. `undoable`: whether Ctrl+Z takes it back. */
export function replaceDraft(editor: Editor, html: string, undoable: boolean): void {
  const { doc, tr } = editor.state;
  const next = read(editor, html);
  const parts = changes(doc, next);
  if (!parts.length) return;
  for (const part of parts.reverse()) tr.replace(part.from, part.to, next.slice(part.nextFrom, part.nextTo)); // (from the end: the positions before stay)
  if (!tr.doc.eq(next)) {
    editor.chain().setMeta('addToHistory', undoable).setContent(next, { emitUpdate: false }).run();
    return;
  }
  tr.setMeta('preventUpdate', true).setMeta('addToHistory', undoable);
  editor.view.dispatch(undoable ? closeHistory(tr) : tr); // (an undo step of its own, not joined to what was just typed)
}
