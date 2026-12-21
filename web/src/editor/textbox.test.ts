import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { afterEach, describe, expect, it } from 'vitest';

import { MathDisplay } from './math';
import { BoxedDocument, TextBox } from './textbox';

let open: Editor | null = null;

function make(content: string): Editor {
  open = new Editor({ element: document.createElement('div'), extensions: [StarterKit.configure({ document: false }), BoxedDocument, TextBox, MathDisplay], content });
  return open;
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
