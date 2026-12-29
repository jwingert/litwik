import { cleanup } from '@testing-library/react';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { afterEach, describe, expect, it } from 'vitest';

import { BlockId, Citation } from './extensions';
import { Footnote } from './footnote';
import { MathDisplay, MathInline } from './math';
import { replaceDraft } from './replace';

const DRAFT = '<p data-id="p1">The cat sat.</p><p data-id="p2">Second one.</p><p data-id="p3">Third paragraph here.</p>';
const CHANGED = DRAFT.replace('cat', 'dog');

let open: Editor | null = null;

function make(content: string): Editor {
  const extensions = [StarterKit, BlockId, Citation, MathInline, MathDisplay, Footnote.extend({ content: '(text | citation | mathInline)*' })];
  open = new Editor({ element: document.createElement('div'), extensions, content });
  return open;
}

/** where `text` begins in the document */
function at(editor: Editor, text: string): number {
  let found = -1;
  editor.state.doc.descendants((node, pos) => {
    if (found < 0 && node.isText && node.text?.includes(text)) found = pos + node.text.indexOf(text);
    return found < 0;
  });
  return found;
}

const block = (editor: Editor, id: string): Element | null => editor.view.dom.querySelector(`[data-id="${id}"]`);

afterEach(() => {
  cleanup();
  open?.destroy();
  open = null;
});

describe('a new version of the draft in the editor', () => {
  it('test_replace_only_the_change', () => {
    const editor = make(DRAFT);
    editor.commands.setTextSelection(at(editor, 'paragraph') + 4);
    const third = block(editor, 'p3');
    let updates = 0;
    editor.on('update', () => (updates += 1));
    replaceDraft(editor, CHANGED.replace('The dog', 'The big dog'), false);
    expect(editor.getHTML()).toBe(CHANGED.replace('The dog', 'The big dog'));
    expect(editor.state.selection.from).toBe(at(editor, 'paragraph') + 4);
    expect(third).not.toBeNull();
    expect(block(editor, 'p3')).toBe(third);
    expect(updates).toBe(0);
    // the same text again: nothing is dispatched
    let transactions = 0;
    editor.on('transaction', () => (transactions += 1));
    replaceDraft(editor, editor.getHTML(), false);
    expect(transactions).toBe(0);
  });

  it('test_accept_stays_out_of_undo', () => {
    const editor = make(DRAFT);
    editor.commands.insertContentAt(at(editor, 'Second'), 'abc');
    replaceDraft(editor, editor.getHTML().replace('cat', 'dog'), false);
    expect(editor.getHTML()).toContain('abcSecond');
    editor.commands.undo();
    expect(editor.getHTML()).toBe(CHANGED);

    editor.commands.insertContentAt(at(editor, 'Second'), 'abc');
    replaceDraft(editor, editor.getHTML().replace('dog', 'cow'), true);
    expect(editor.getHTML()).toContain('cow');
    editor.commands.undo();
    expect(editor.getHTML()).toBe(CHANGED.replace('Second', 'abcSecond'));
  });

  it('test_replace_with_footnotes_and_equations', () => {
    const draft =
      '<p data-id="p1">A claim.<span data-id="n1" data-footnote="true">A <em>small</em> note with <span data-math="x^2"></span>.</span> More <span data-math="y"></span> text.</p>' +
      '<div data-id="e1" data-math-display="z"></div><p data-id="p2">The end.</p>';
    const editor = make(draft);
    const next = draft.replace('small', 'long');
    expect(next).toContain('<em>long</em>');
    replaceDraft(editor, next, false);
    expect(editor.getHTML()).toBe(next);
  });

  it('keeps a space typed at the end of a paragraph the change does not touch', () => {
    const editor = make(DRAFT);
    editor.commands.insertContentAt(at(editor, 'one.') + 4, ' ');
    const second = block(editor, 'p2');
    replaceDraft(editor, editor.getHTML().replace('cat', 'dog'), false);
    expect(editor.getHTML()).toBe(CHANGED.replace('one.', 'one. '));
    expect(block(editor, 'p2')).toBe(second);
  });

  it('keeps the spaces of the paragraph the change is in, and takes in a change of spaces', () => {
    const editor = make('<p data-id="p1">The cat sat on</p>');
    editor.commands.insertContentAt(at(editor, ' on') + 3, ' ');
    replaceDraft(editor, '<p data-id="p1">The dog sat on </p>', false);
    editor.commands.insertContentAt(at(editor, ' on') + 4, 'mat');
    expect(editor.getHTML()).toBe('<p data-id="p1">The dog sat on mat</p>');
    replaceDraft(editor, '<p data-id="p1">The dog  sat on mat </p>', false);
    expect(editor.getHTML()).toBe('<p data-id="p1">The dog  sat on mat </p>');
    replaceDraft(editor, '<p data-id="p1">The dog sat on mat</p>', false);
    expect(editor.getHTML()).toBe('<p data-id="p1">The dog sat on mat</p>');
  });

  it('reads a paragraph broken over lines in the file as one line', () => {
    const editor = make(DRAFT);
    replaceDraft(editor, CHANGED.replace('dog sat', 'dog\n   sat'), false);
    expect(editor.getHTML()).toBe(CHANGED);
  });

  it.each([
    ['changed on both sides', (html: string) => html.replace('cat', 'dog').replace('Third', 'Last')],
    ['added before and removed after', (html: string) => `<p data-id="p0">New.</p>${html.slice(0, html.indexOf('<p data-id="p3">'))}`],
  ])('keeps what was typed between two changes in the undo history: %s', (_what, change) => {
    const editor = make(DRAFT);
    editor.commands.insertContentAt(at(editor, 'Second'), 'abc');
    const second = block(editor, 'p2');
    replaceDraft(editor, change(editor.getHTML()), false);
    expect(editor.getHTML()).toBe(change(DRAFT.replace('Second', 'abcSecond')));
    expect(block(editor, 'p2')).toBe(second);
    editor.commands.undo();
    expect(editor.getHTML()).toBe(change(DRAFT));
  });
});
