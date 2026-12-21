import { Editor, getSchema } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { afterEach, describe, expect, it } from 'vitest';

import { MathDisplay, MathInline } from '../editor/math';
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
});
