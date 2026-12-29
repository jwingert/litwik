/* A new version of the draft (a reviewer's change taken in, an agent's edit) put in the open editor.

   Only the part that differs is replaced. What stands outside it is left alone: the cursor, the undo history, the
   blocks on screen and with them the scroll position. */

import { createDocument, type Editor } from '@tiptap/core';
import { Fragment, type Node as ProseNode } from '@tiptap/pm/model';
import { closeHistory } from '@tiptap/pm/history';

const blocksOf = (doc: ProseNode): ProseNode[] => Array.from({ length: doc.childCount }, (_, i) => doc.child(i));

/**
 * The document `html` describes. Reading HTML drops some spaces an open document can hold (one just typed at the end
 * of a paragraph), so a block that is the same but for those is taken as it stands in the editor.
 */
function read(editor: Editor, html: string): ProseNode {
  const now = blocksOf(editor.state.doc);
  const shown = blocksOf(createDocument(editor.getHTML(), editor.schema) as ProseNode);
  const next = createDocument(html, editor.schema) as ProseNode;
  if (shown.length !== now.length) return next;
  let from = 0;
  const blocks = blocksOf(next).map((block) => {
    const at = shown.findIndex((one, i) => i >= from && one.eq(block));
    if (at < 0) return block;
    from = at + 1;
    return now[at] ?? block;
  });
  return next.copy(Fragment.fromArray(blocks));
}

/** Show `html` in the editor without reporting it as typing. `undoable`: whether Ctrl+Z takes it back. */
export function replaceDraft(editor: Editor, html: string, undoable: boolean): void {
  const { doc, tr } = editor.state;
  const next = read(editor, html);
  const start = next.content.findDiffStart(doc.content);
  const end = start === null ? null : next.content.findDiffEnd(doc.content);
  if (start === null || !end) return;
  let { a: endNext, b: endDoc } = end;
  const overlap = start - Math.min(endNext, endDoc);
  if (overlap > 0) {
    endNext += overlap;
    endDoc += overlap;
  }
  tr.replace(start, endDoc, next.slice(start, endNext));
  if (!tr.doc.eq(next)) {
    editor.chain().setMeta('addToHistory', undoable).setContent(html, { emitUpdate: false }).run();
    return;
  }
  tr.setMeta('preventUpdate', true).setMeta('addToHistory', undoable);
  editor.view.dispatch(undoable ? closeHistory(tr) : tr); // (an undo step of its own, not joined to what was just typed)
}
