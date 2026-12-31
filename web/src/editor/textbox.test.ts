import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { afterEach, describe, expect, it } from 'vitest';

import { BlockId } from './extensions';
import { MathDisplay } from './math';
import { BoxedDocument, TextBox } from './textbox';

let open: Editor | null = null;

/** `commands`: with block ids, and without the toolkit's trailing paragraph (which StarterKit adds after a box that
    ends the document), so the commands' own result is what is checked */
function make(content: string, commands = false): Editor {
  const kit = StarterKit.configure(commands ? { document: false, trailingNode: false } : { document: false });
  const extensions = [kit, BoxedDocument, TextBox, MathDisplay, ...(commands ? [BlockId] : [])];
  open = new Editor({ element: document.createElement('div'), extensions, content });
  return open;
}

/** where `text` begins in the document (its first character) */
function at(editor: Editor, text: string): number {
  let found = -1;
  editor.state.doc.descendants((node, pos) => {
    if (found < 0 && node.isText && node.text?.includes(text)) found = pos + (node.text.indexOf(text) ?? 0);
    return found < 0;
  });
  return found;
}

afterEach(() => {
  open?.destroy();
  open = null;
});

describe('a text box in the editor', () => {
  it('test_text_box_html_round_trip', () => {
    const html = make('<div data-text-box="true" data-id="t1" data-width="40" data-align="right" data-border="none"><p>a</p><div data-id="e1" data-math-display="x"></div></div>').getHTML();
    expect(html).toContain('data-text-box="true"');
    expect(html).toContain('data-width="40"');
    expect(html).toContain('data-align="right"');
    expect(html).toContain('data-border="none"');
    expect(html).toContain('<p>a</p>');
    expect(html).toContain('data-math-display="x"');
  });

  it('test_only_the_handle_takes_a_press_as_a_move', () => {
    const editor = make('<div data-text-box="true"><p>a</p></div>');
    const taken: string[] = []; // the presses the editor acts on; the others are the browser's, which selects text
    editor.setOptions({ editorProps: { handleDOMEvents: { mousedown: (_view, event) => taken.push((event.target as HTMLElement).className) > 0 } } });
    for (const part of ['.textbox', '.textbox__body', '.textbox__grip', '.textbox__handle']) {
      editor.view.dom.querySelector(part)?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
    }
    expect(taken).toEqual(['textbox__handle']);
  });

  it('test_box_top_level_only', () => {
    const editor = make('<ul><li><div data-text-box="true"><p>a</p></div></li></ul>');
    let inList = false;
    let boxes = 0;
    editor.state.doc.descendants((node, _pos, parent) => {
      if (node.type.name === 'textBox') {
        boxes += 1;
        if (parent?.type.name !== 'doc') inList = true;
      }
      if (node.type.name === 'listItem') {
        node.descendants((inner) => {
          if (inner.type.name === 'textBox') inList = true;
        });
      }
      return true;
    });
    expect(inList).toBe(false);
    expect(boxes).toBeLessThanOrEqual(1);
    expect(editor.state.doc.textContent).toContain('a');
  });

  it('test_new_box_defaults', () => {
    const editor = make('<div data-text-box="true"><p>a</p></div>');
    const box = editor.state.doc.firstChild;
    expect(box?.type.name).toBe('textBox');
    expect(box?.attrs.width).toBe(50);
    expect(box?.attrs.align).toBeNull();
    expect(box?.attrs.wrap).toBeNull();
    expect(box?.attrs.border).toBe(true);
    expect(editor.getHTML()).not.toContain('data-border');
  });
});

describe('the text box commands', () => {
  it('test_insert_box_from_selection', () => {
    const editor = make('<p data-id="p1">a</p><p data-id="p2">b</p><p data-id="p3">c</p>', true);
    editor.commands.setTextSelection({ from: at(editor, 'a'), to: at(editor, 'b') + 1 });
    expect(editor.commands.insertTextBox()).toBe(true);
    const html = editor.getHTML();
    expect(html.match(/data-text-box/g)?.length).toBe(1);
    const box = editor.state.doc.child(0);
    expect(box.type.name).toBe('textBox');
    expect(box.childCount).toBe(2);
    expect(box.child(0).attrs.id).toBe('p1');
    expect(box.child(1).attrs.id).toBe('p2');
    expect(editor.state.doc.child(1).attrs.id).toBe('p3');
    expect(html).toMatch(/^<div data-text-box="true"[^>]*><p data-id="p1">a<\/p><p data-id="p2">b<\/p><\/div><p data-id="p3">c<\/p>$/);
  });

  it('test_insert_empty_box', () => {
    const editor = make('<p data-id="p1">a</p>', true);
    editor.commands.setTextSelection(at(editor, 'a') + 1);
    expect(editor.commands.insertTextBox()).toBe(true);
    const doc = editor.state.doc;
    expect(doc.childCount).toBe(2);
    expect(doc.child(0).attrs.id).toBe('p1');
    const box = doc.child(1);
    expect(box.type.name).toBe('textBox');
    expect(box.childCount).toBe(1);
    expect(box.child(0).type.name).toBe('paragraph');
    expect(box.child(0).content.size).toBe(0);
    const { $from } = editor.state.selection;
    expect($from.node(1).type.name).toBe('textBox');
    expect($from.parent.type.name).toBe('paragraph');
    // in a box, it does nothing
    expect(editor.commands.insertTextBox()).toBe(false);
  });

  it('test_remove_box_keeps_text', () => {
    const editor = make('<div data-text-box="true"><p data-id="x1">x</p><p data-id="y1">y</p></div>', true);
    editor.commands.setTextSelection(at(editor, 'x') + 1);
    expect(editor.commands.removeTextBox()).toBe(true);
    expect(editor.getHTML()).toBe('<p data-id="x1">x</p><p data-id="y1">y</p>');
  });
});
