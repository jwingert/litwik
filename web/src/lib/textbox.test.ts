import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { afterEach, describe, expect, it } from 'vitest';

import { boxTargets } from './textbox';

let open: Editor | null = null;

afterEach(() => {
  open?.destroy();
  open = null;
});

/** where `text` begins in the document (its first character) */
function at(editor: Editor, text: string): number {
  let found = -1;
  editor.state.doc.descendants((node, pos) => {
    if (found < 0 && node.isText && node.text?.includes(text)) found = pos + (node.text.indexOf(text) ?? 0);
    return found < 0;
  });
  return found;
}

describe('boxTargets', () => {
  it('test_box_targets', () => {
    open = new Editor({ element: document.createElement('div'), extensions: [StarterKit], content: '<p>a</p><p>b</p><ul><li><p>c</p></li></ul>' });
    const doc = open.state.doc;
    const first = doc.child(0);
    const second = doc.child(1);
    expect(boxTargets(doc, at(open, 'a'), at(open, 'b') + 1)).toEqual({ from: 0, to: first.nodeSize + second.nodeSize });
    expect(boxTargets(doc, at(open, 'a'), at(open, 'c') + 1)).toBeNull();
    expect(boxTargets(doc, at(open, 'a'), at(open, 'a'))).toBeNull();
  });
});
