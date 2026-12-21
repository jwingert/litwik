import { Editor, getSchema } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { afterEach, describe, expect, it } from 'vitest';

import { findText } from '../editor/extensions';
import { MathDisplay, MathInline, MathView } from '../editor/math';
import palette from './equationPalette.json';
import { cleanLatex, equationNumbers, selectionText } from './equations';

let open: Editor | null = null;

afterEach(() => {
  open?.destroy();
  open = null;
});

const schema = getSchema([StarterKit, MathInline, MathDisplay]);

describe('equations', () => {
  it('test numbers skip unnumbered', () => {
    const doc = schema.nodeFromJSON({
      type: 'doc',
      content: [
        { type: 'mathDisplay', attrs: { latex: 'a' } },
        { type: 'mathDisplay', attrs: { latex: 'b', number: 'none' } },
        { type: 'mathDisplay', attrs: { latex: 'c' } },
      ],
    });
    const positions: number[] = [];
    doc.forEach((_node, offset) => positions.push(offset));
    const numbers = equationNumbers(doc);
    expect([...numbers.entries()]).toEqual([
      [positions[0], 1],
      [positions[2], 2],
    ]);
  });

  it('test node html round trip', () => {
    open = new Editor({
      element: document.createElement('div'),
      extensions: [StarterKit, MathInline, MathDisplay],
      content: '<p>a <span data-math="x^2"></span></p><div data-id="b1" data-math-display="y" data-number="none"></div>',
    });
    const html = open.getHTML();
    expect(html).toContain('data-math="x^2"');
    expect(html).toContain('data-number="none"');
  });

  it('test clean latex', () => {
    expect(cleanLatex('\\sqrt{\\placeholder{}}+ ')).toBe('\\sqrt{{}}+');
  });

  it('test palette json shape', () => {
    let count = 0;
    for (const group of palette as { items: unknown }[]) {
      expect(Array.isArray(group.items)).toBe(true);
      for (const item of group.items as Record<string, unknown>[]) {
        expect(typeof item.label).toBe('string');
        expect(typeof item.latex).toBe('string');
        count += 1;
      }
    }
    expect(count).toBe(58);
  });

  it('test selection text', () => {
    const doc = schema.nodeFromJSON({ type: 'doc', content: [{ type: 'paragraph', content: [{ type: 'text', text: 'a ' }, { type: 'mathInline', attrs: { latex: 'x' } }] }] });
    expect(selectionText(doc, 0, doc.content.size)).toBe('a $x$');
  });

  it('test find text over an equation', () => {
    const doc = schema.nodeFromJSON({
      type: 'doc',
      content: [{ type: 'paragraph', content: [{ type: 'text', text: 'so ' }, { type: 'mathInline', attrs: { latex: 'x^2' } }, { type: 'text', text: ' holds.' }] }],
    });
    // the equation is the node at 4 (paragraph opens at 0, "so " is 1–3), size 1
    expect(findText(doc, 'so $x^2$ holds.')).toEqual({ from: 1, to: 12 });
    expect(findText(doc, 'so $x^2$')).toEqual({ from: 1, to: 5 });
    expect(findText(doc, '^2$ holds')).toEqual({ from: 4, to: 11 });
  });

  it('test open field follows an outside change', () => {
    open = new Editor({ element: document.createElement('div'), extensions: [StarterKit, MathInline, MathDisplay], content: '<p>a <span data-math="x"></span></p>' });
    const editor = open;
    const view = MathView.of(editor.view.nodeDOM(3));
    expect(view).toBeDefined();
    // a stand-in for MathLive's field: its value, and an input event as a keystroke gives
    class Field {
      value = '';
      el = document.createElement('span');
      constructor() {
        const el = this.el as HTMLElement & Record<string, unknown>;
        el.getValue = () => this.value;
        el.setValue = (v: string) => {
          this.value = v;
        };
        Object.defineProperty(el, 'value', { get: () => this.value, set: (v: string) => (this.value = v) });
        fields.push(this);
        return el as unknown as Field;
      }
    }
    const fields: Field[] = [];
    (view as unknown as { mathlive: unknown }).mathlive = { MathfieldElement: Field, convertLatexToMarkup: (l: string) => l };
    view!.open();
    const field = fields[0]!;
    expect(field.value).toBe('x');
    editor.commands.setContent('<p>a <span data-math="y"></span></p>', { emitUpdate: false });
    expect(field.value).toBe('y');
    field.value = 'y+1';
    field.el.dispatchEvent(new Event('input'));
    expect(editor.getHTML()).toContain('data-math="y+1"');
  });
});
