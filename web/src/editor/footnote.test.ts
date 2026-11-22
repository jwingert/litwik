import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { afterEach, describe, expect, it } from 'vitest';

import { BlockId, Citation } from './extensions';
import { Footnote, type FootnoteView } from './footnote';

const DRAFT =
  '<p data-id="a1">First claim.<span data-footnote="true" data-id="n1">A <em>note</em> with <span data-cite="k1#p3"></span>.</span> More text.</p>' +
  '<p data-id="a2">Second claim.<span data-footnote="true" data-id="n2">Another note.</span></p>';

let open: Editor | null = null;

function make(content: string): { editor: Editor; area: HTMLElement } {
  const editor = new Editor({ element: document.createElement('div'), extensions: [StarterKit, BlockId, Citation, Footnote], content });
  const area = document.createElement('div');
  editor.storage.footnote.area = area;
  editor.storage.footnote.layout();
  open = editor;
  return { editor, area };
}

/** the notes on screen, in the order of their numbers */
function views(editor: Editor): FootnoteView[] {
  return [...editor.storage.footnote.views].sort((a, b) => Number(a.dom.textContent) - Number(b.dom.textContent));
}

function noteStart(editor: Editor, id: string): number {
  let at = -1;
  editor.state.doc.descendants((node, pos) => {
    if (node.type.name === 'footnote' && node.attrs.id === id) at = pos;
    return true;
  });
  return at;
}

afterEach(() => {
  open?.destroy();
  open = null;
});

describe('footnotes in the editor', () => {
  it('keeps a footnote where its number stands, with its text, marks and citations', () => {
    const { editor } = make(DRAFT);
    const html = editor.getHTML();
    expect(html).toContain('First claim.<span data-id="n1" data-footnote="true">A <em>note</em> with <span data-cite="k1#p3"></span>.</span> More text.');
    expect(html).toContain('<span data-id="n2" data-footnote="true">Another note.</span>');
  });

  it('numbers the notes in the order they come and lists their text at the foot', () => {
    const { editor, area } = make(DRAFT);
    expect(area.children).toHaveLength(2);
    expect(views(editor).map((v) => v.dom.textContent)).toEqual(['1', '2']);
    expect(area.children[0]?.textContent).toContain('A note with');
    expect(area.children[1]?.textContent).toContain('Another note.');
    // the text shows the number, not the note's words
    expect(editor.view.dom.textContent).not.toContain('Another note.');
  });

  it('renumbers when a note is put in before the others', () => {
    const { editor, area } = make(DRAFT);
    editor.commands.setTextSelection(3);
    expect(editor.commands.insertFootnote()).toBe(true);
    expect(area.children).toHaveLength(3);
    const shown = views(editor);
    expect(shown.map((v) => v.dom.textContent)).toEqual(['1', '2', '3']);
    expect(shown[0]?.node.content.size).toBe(0);
    expect(shown[0]?.node.attrs.id).toMatch(/^b[0-9a-f]{8}$/);
    expect(shown[1]?.node.attrs.id).toBe('n1');
    expect([...area.children].map((row) => row.querySelector('.fnrow__n')?.textContent)).toEqual(['1', '2', '3']);
  });

  it('writes what is put in a note into the document', () => {
    const { editor } = make(DRAFT);
    const second = views(editor)[1];
    second?.focus();
    second?.cite('zhou-2014-scaling-down');
    expect(editor.getHTML()).toContain('<span data-id="n2" data-footnote="true">Another note. <span data-cite="zhou-2014-scaling-down"></span></span>');
  });

  it("shows in the note's row what changed in the document", () => {
    const { editor, area } = make(DRAFT);
    editor.commands.insertContentAt(noteStart(editor, 'n2') + 1, 'Added words. ');
    expect(area.children[1]?.textContent).toContain('Added words. Another note.');
    editor.commands.undo();
    expect(area.children[1]?.textContent).not.toContain('Added words.');
  });

  it('takes the row away with the note', () => {
    const { editor, area } = make(DRAFT);
    views(editor)[0]?.remove();
    expect(area.children).toHaveLength(1);
    expect(views(editor).map((v) => v.dom.textContent)).toEqual(['1']);
    expect(editor.getHTML()).not.toContain('data-id="n1"');
  });

  it('selects a note on the first Backspace after its number, and deletes it on the second', () => {
    const { editor, area } = make(DRAFT);
    const first = views(editor)[0];
    editor.commands.setTextSelection(noteStart(editor, 'n1') + (first?.node.nodeSize ?? 0));
    const press = (key: string): boolean => editor.view.someProp('handleKeyDown', (handle) => handle(editor.view, new KeyboardEvent('keydown', { key }))) ?? false;
    expect(press('Backspace')).toBe(true);
    expect((editor.state.selection as { node?: { type: { name: string } } }).node?.type.name).toBe('footnote');
    expect(area.children).toHaveLength(2);
    expect(press('Backspace')).toBe(true);
    expect(area.children).toHaveLength(1);
    expect(editor.getHTML()).toContain('<p data-id="a1">First claim. More text.</p>');
  });

  it('does not put a footnote inside a footnote', () => {
    const { editor } = make(DRAFT);
    // the cursor goes into the first note: its number is then what is selected in the text
    views(editor)[0]?.row.querySelector('.fnrow__text')?.dispatchEvent(new FocusEvent('focus'));
    expect(editor.storage.footnote.active).toBe(views(editor)[0]);
    expect(editor.commands.insertFootnote()).toBe(false);
  });
});
